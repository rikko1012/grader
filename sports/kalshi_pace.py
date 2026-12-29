"""A single host budget across Kalshi prop, game, soccer and tennis workers.

A slot is reserved in the existing transport DB. No locks survive a sleep or
request. A second worker can publish a Retry-After while another waits. A
scheduled poll skips if its turn is too far away. No quote or player data.
"""
import math
import os
import sqlite3
import threading
import time
from contextlib import closing, contextmanager
from contextvars import ContextVar

from . import net

HOST = net.KALSHI_HOST
HOSTS = net.KALSHI_HOSTS
GAP = 2.0
MAX_WAIT = 6.0
TURN_S = 15.0
TURN_GAP_S = 60.0
_expansion = ContextVar("kalshi_expansion", default=None)
_TURN = """CREATE TABLE IF NOT EXISTS kalshi_player_turn (
    id INTEGER PRIMARY KEY CHECK(id=1), owner TEXT NOT NULL, started REAL NOT NULL, expires REAL NOT NULL)"""
TABLE = """CREATE TABLE IF NOT EXISTS kalshi_gate (
    id INTEGER PRIMARY KEY CHECK(id=1), slot REAL NOT NULL DEFAULT 0, sent_at REAL NOT NULL DEFAULT 0,
    last_limit REAL NOT NULL DEFAULT 0, streak INTEGER NOT NULL DEFAULT 0,
    answers_429 INTEGER NOT NULL DEFAULT 0, admitted INTEGER NOT NULL DEFAULT 0,
    deferred INTEGER NOT NULL DEFAULT 0)"""


def enabled():
    return os.environ.get('SPORTS_KALSHI_SHARED_PACE', '1').strip().lower() in ('1', 'yes', 'on', 'true')


def player_window():
    return (enabled() and os.getenv("SPORTS_KALSHI_RECOVERY", "1") != "0"
            and os.getenv("SPORTS_KALSHI_WINDOW_1215", "1") == "1"
            and os.getenv("SPORTS_KALSHI_PLAYERS_1221", "1") == "1")


def _owner():
    return f"{os.getpid()}:{threading.get_ident()}"


@contextmanager
def expansion_read(sport):
    """Identify a soccer/tennis research read at the shared dispatch gate."""
    token = _expansion.set(sport)
    try:
        yield
    finally:
        _expansion.reset(token)


@contextmanager
def player_turn():
    """Brief preference for an actual player read. Never claimed by a queued job or during a provider hold.

    No DB transaction survives the reservation. An exiting worker releases it immediately. Crash recovery and a
    minute between reservations leave other sports their turns even if several player jobs launch together.
    """
    token = None
    if player_window():
        try:
            with closing(_open()) as c, c:
                now = time.time()
                last = c.execute("SELECT started FROM kalshi_player_turn WHERE id=1").fetchone()
                if ((not last or now - last[0] >= TURN_GAP_S) and _until(c) <= now and _window(c, now) <= now):
                    token = _owner()
                    c.execute("INSERT OR REPLACE INTO kalshi_player_turn VALUES(1,?,?,?)", (token, now, now + TURN_S))
        except (sqlite3.Error, OSError, TypeError):
            token = None  # The mandatory transport check still runs.
    try:
        yield
    finally:
        if token:
            try:
                with closing(_open()) as c, c:
                    c.execute("UPDATE kalshi_player_turn SET expires=0 WHERE id=1 AND owner=? AND started=?", (token, now))
            except (sqlite3.Error, OSError):
                pass  # The bounded reservation expires on its own.


def _peer_turn(c, now):
    if player_window():
        row = c.execute("SELECT owner,started,expires FROM kalshi_player_turn WHERE id=1").fetchone()
        if row and row[0] != _owner() and row[1] <= now < row[2] <= row[1] + TURN_S:
            return row[2]
    return 0


def _path():
    from pathlib import Path
    from . import config
    return Path(os.environ.get("SCOUT_EXPANSION_DATA_DIR") or config.DATA_DIR / "expansion") / "request-holds.db"


def _open():
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(path, timeout=.25, isolation_level=None)
    try:
        c.execute(TABLE)
        if player_window():
            c.execute(_TURN)
        c.execute("CREATE TABLE IF NOT EXISTS holds (host TEXT PRIMARY KEY, until REAL NOT NULL)")
        c.execute("BEGIN IMMEDIATE")
        c.execute("INSERT OR IGNORE INTO kalshi_gate(id) VALUES(1)")
        return c
    except Exception:
        c.close()
        raise


def _until(c):
    marks = ",".join("?" for _ in HOSTS)
    row = c.execute(f"SELECT MAX(until) FROM holds WHERE host IN ({marks})", HOSTS).fetchone()
    return max((row[0] or 0) if row else 0, net.holds().get(HOST, 0))


def resume_enabled():
    return os.getenv("SPORTS_KALSHI_RESUME_1222", "1") == "1"


def recovery_seconds(streak):
    # Repeated throttles were followed by a fresh burst at the next 10-minute
    # hot sweep. Keep the existing four-per-minute ceiling for two more hot
    # cycles after a third rejection. Never shorten a provider hold.
    return 1800 if streak >= 3 and resume_enabled() else 600


def recovering(c, now, last, streak, *, spacing=False):
    """Keep a prior severe window's deadline independent of the short 429 streak."""
    if not 0 < last <= now:
        return False
    if (spacing or streak >= 2) and now - last < recovery_seconds(streak):
        return True
    if (now - last >= 1800 or not resume_enabled() or os.getenv("SCOUT_KALSHI_RECOVERY_1214", "1") != "1"
            or not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='kalshi_recovery'").fetchone()):
        return False
    row = c.execute("SELECT until FROM kalshi_recovery WHERE id=1").fetchone()
    return bool(row and type(row[0]) in (int, float) and now < row[0] <= last + 1800)


def _archive():
    return os.getenv("GITHUB_ACTIONS") == "true" and os.getenv("SCOUT_HISTORY_PACE_1214") == "1"


def expansion_recovering():
    """Read-only rotation hint. The gate rechecks every actual send."""
    if not player_window() or _archive() or os.getenv("SCOUT_KALSHI_RECOVERY_1214", "1") != "1":
        return False
    try:
        path = _path()
        if path.is_file():
            with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=.025)) as c:
                last, streak = c.execute("SELECT last_limit,streak FROM kalshi_gate WHERE id=1").fetchone()
                return recovering(c, time.time(), last, streak)
    except (OSError, ValueError, TypeError, sqlite3.Error):
        pass  # Unknown timing keeps the ordinary order, never permission to send.
    return False


def _window(c, now, sent=False):
    """After repeated limits, share four sends per minute across all workers.

    Isolated archive workers start with this budget. Serving workers use
    it only after repeated limits and space requests after a single limit.
    Recheck before sending, inside the same transaction as the dispatch. Holds
    remain authoritative even when this extra local budget is switched off.
    """
    if os.getenv("SCOUT_KALSHI_RECOVERY_1214", "1") != "1":
        return 0
    last, streak = c.execute("SELECT last_limit, streak FROM kalshi_gate WHERE id=1").fetchone()
    archive = _archive()
    capped = archive or recovering(c, now, last, streak)
    if not (capped or sent):
        return 0
    c.execute("CREATE TABLE IF NOT EXISTS kalshi_recent(at REAL PRIMARY KEY)")
    stop = 0
    if capped:
        row = c.execute("SELECT at FROM kalshi_recent ORDER BY at DESC LIMIT 1 OFFSET 3").fetchone()
        if row:
            stop = row[0] + 60.

    # In live recovery allow one dispatch each for soccer and tennis, leaving
    # room for player/game reads. No such split on isolated history workers.
    sport = _expansion.get()
    optional = sport in ("soccer", "tennis") and not archive and player_window()
    if optional:
        c.execute("CREATE TABLE IF NOT EXISTS kalshi_expansion_recent(sport TEXT PRIMARY KEY, at REAL NOT NULL)")
        if capped:
            row = c.execute("SELECT at FROM kalshi_expansion_recent WHERE sport=?", (sport,)).fetchone()
            if row:
                stop = max(stop, row[0] + 60.)
    if stop > now:
        return stop
    if sent:
        # Count the requests that triggered recovery too. Only the last four
        # actual dispatches matter, even after a faster healthy minute.
        c.execute("INSERT INTO kalshi_recent(at) VALUES (?)", (now,))
        c.execute("DELETE FROM kalshi_recent WHERE at <= ? OR at NOT IN "
                  "(SELECT at FROM kalshi_recent ORDER BY at DESC LIMIT 4)", (now - 60.,))
        if optional:
            c.execute("INSERT OR REPLACE INTO kalshi_expansion_recent(sport,at) VALUES(?,?)", (sport, now))
    return 0


def before(url):
    """Claim a slot only when one is available within a short bounded wait."""
    try:
        with closing(_open()) as c, c:
            now = time.time()
            stop = max(_until(c), _window(c, now), _peer_turn(c, now))
            slot, last, streak = c.execute("SELECT slot,last_limit,streak FROM kalshi_gate WHERE id=1").fetchone()
            # Keep the source's gap in recovery even for overlapping workers.
            gap = max(net._GAPS.get(HOST, 0), GAP, 5 if recovering(c, now, last, streak, spacing=True) else 0)
            when = max(now, slot + gap) if slot and slot <= now + 30 else now
            if stop > now or when - now > MAX_WAIT:
                c.execute("UPDATE kalshi_gate SET deferred=deferred+1 WHERE id=1")
                blocked = max(stop, when)
            else:
                c.execute("UPDATE kalshi_gate SET slot=? WHERE id=1", (when,))
                blocked = None
        if blocked:
            raise net.HttpError(429, url, not_before=blocked, held=True)
        if when > now:
            time.sleep(when - now)
        with closing(_open()) as c, c:
            now = time.time()
            stop = max(_until(c), _peer_turn(c, now))
            # A process suspended past its ticket must not send alongside
            # the next caller when it wakes. A missed turn is not an HTTP error.
            last_sent, last, streak = c.execute("SELECT sent_at,last_limit,streak FROM kalshi_gate WHERE id=1").fetchone()
            if last_sent and last_sent <= now + 30:
                # A short Retry-After can expire during the original slot wait.
                if gap < 5 and recovering(c, now, last, streak, spacing=True):
                    gap = 5
                stop = max(stop, last_sent + gap)
            if stop <= now:
                stop = max(stop, _window(c, now, sent=True))
            if stop > now:
                c.execute("UPDATE kalshi_gate SET deferred=deferred+1 WHERE id=1")
            else:
                c.execute("UPDATE kalshi_gate SET slot=max(slot,?), sent_at=?, admitted=admitted+1 WHERE id=1",
                          (now, now))
        if stop > now:
            raise net.HttpError(429, url, not_before=stop, held=True)
    except (sqlite3.Error, OSError) as exc:
        # Avoid a burst when the shared transport state cannot be checked.
        raise net.HttpError(None, url, "exchange timing unavailable", not_before=time.time()+GAP, held=True) from exc


def limited(retry_after, status=429):
    """Count actual rejections only. Use a bounded local recovery if the server gave no interval."""
    now = time.time()
    until = now + max(GAP, retry_after if retry_after is not None else 60)
    try:
        with closing(_open()) as c, c:
            last, streak = c.execute("SELECT last_limit,streak FROM kalshi_gate WHERE id=1").fetchone()
            # After ten quiet minutes the no-header hold goes back to 60s.
            # That must not erase an existing 30-minute four/minute ceiling.
            if (status == 429 and last > 0 and 600 < now - last < recovery_seconds(streak)
                    and os.getenv("SCOUT_KALSHI_RECOVERY_1214", "1") == "1"):
                try:
                    c.execute("CREATE TABLE IF NOT EXISTS kalshi_recovery "
                              "(id INTEGER PRIMARY KEY CHECK(id=1), until REAL NOT NULL)")
                    c.execute("INSERT OR REPLACE INTO kalshi_recovery VALUES(1,?)", (last + recovery_seconds(streak),))
                except sqlite3.Error:
                    pass  # still persist both provider holds below
            streak = min(3, streak+1) if 0 <= now-last <= 600 else 1
            if retry_after is None:
                until = now + 60 * 2**(streak-1)
            until = max(_until(c), until)
            if status == 429:
                c.execute("UPDATE kalshi_gate SET last_limit=?, streak=?, answers_429=answers_429+1 WHERE id=1",
                          (now, streak))
            c.executemany("INSERT INTO holds(host,until) VALUES(?,?) ON CONFLICT(host) DO UPDATE SET "
                          "until=max(holds.until,excluded.until)", [(host, until) for host in HOSTS])
    except (sqlite3.Error, OSError):
        pass
    net.hold(HOST, until)
    return until


def _series_coverage(c, props, now):
    """Admin only. The newest one series or price cannot confirm all ten markets."""
    sports = props.get("sports") or {}
    if not sports:
        return
    from .kalshi import SERIES
    try:
        rows = c.execute("SELECT league,series,complete FROM prop_series_progress "
                         "WHERE league IN ('nba','nfl') LIMIT 65").fetchall()
    except sqlite3.Error:
        return
    if len(rows) > 64:
        return
    for lg in ("nba", "nfl"):
        active = SERIES.get(lg) or {}
        if lg not in sports or not active:
            continue
        recent = {key for league, key, completed in rows
                  if league == lg and key in active and type(completed) in (float, int)
                  and 0 < completed <= now and now - completed <= 6 * 3600}
        sports[lg]["series_6h"] = dict(at=now, read=len(recent), expected=len(active))


def _dispatch_status(c, gate, props, now, until):
    """Admin evidence only. Neither a player reservation nor a 429 identifies who sent a request.

    Match an expansion send only by the exact timestamp written in the same transaction
    as sent_at. The retry floor describes scheduler eligibility, never a launch estimate.
    """
    def valid(at):
        return type(at) in (int, float) and 0 < at <= now

    info = {"expansion_sent_at": {}, "last_expansion": None, "player_turn_at": None}
    try:
        rows = c.execute("SELECT sport,at FROM kalshi_expansion_recent "
                         "WHERE sport IN ('soccer','tennis') LIMIT 3").fetchall()
        if len(rows) == len({sport for sport, _ in rows}):
            sent = {sport: at for sport, at in rows if valid(at)}
            info["expansion_sent_at"] = sent
            latest = [sport for sport, at in sent.items() if at == gate["sent_at"]]
            if len(latest) == 1:
                info["last_expansion"] = latest[0]
    except sqlite3.Error:
        pass  # Legacy gates may have no expansion or reservation table.
    try:
        row = c.execute("SELECT started FROM kalshi_player_turn WHERE id=1").fetchone()
        if row and valid(row[0]):
            info["player_turn_at"] = row[0]
    except sqlite3.Error:
        pass
    retry = props.get("next_retry")
    if (props.get("state") == "deferred" and type(retry) in (int, float)
            and math.isfinite(retry) and retry > 0):
        floor = max(retry, until)
        try:
            # Same read-only minute gate as kalshi_window.waiting. Never call
            # _window, which can create tables or record a provider request.
            if (os.getenv("SCOUT_KALSHI_RECOVERY_1214", "1") == "1"
                    and recovering(c, now, gate["last_limit"], gate["streak"])):
                row = c.execute("SELECT at FROM kalshi_recent ORDER BY at DESC LIMIT 1 OFFSET 3").fetchone()
                if row and valid(row[0]):
                    floor = max(floor, row[0] + 60)
        except (TypeError, sqlite3.Error):
            pass
        info.update(retry_not_before=floor, retry_wait_s=max(0, math.ceil(floor - now)))
    return info


def status():
    try:
        if not enabled():
            return {"state": "disabled"}
        path = _path()
        if path.exists():
            with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True, timeout=.05)) as c:
                if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='kalshi_gate'").fetchone():
                    c.row_factory = sqlite3.Row
                    row = c.execute("SELECT * FROM kalshi_gate WHERE id=1").fetchone()
                    if row:
                        from . import kalshi_cycle
                        props = kalshi_cycle.summary()
                        now, until = time.time(), _until(c)
                        _series_coverage(c, props, now)
                        return dict(row, state="observed", host=HOST, hold_s=round(max(0, until-now), 1),
                                    props=props, dispatch=_dispatch_status(c, row, props, now, until))
        return {"state": "pending"}
    except Exception as exc:
        return {"state": "unavailable", "error": type(exc).__name__}
