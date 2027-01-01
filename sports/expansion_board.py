"""Isolated soccer and tennis quote collection, snapshots and member API.

One process per sport. No writes to existing NBA/NFL data, models or settlement.
Quotes are source-native research offers until sport-specific identity, historical
features, model validation and house-rule settlement have been connected.
"""
import argparse
from contextlib import contextmanager
import hashlib
import heapq
from datetime import datetime, timedelta, timezone
import json
import math
import os
import sys
from pathlib import Path
import sqlite3
import tempfile
import threading
import time

from . import expansion_wire as wire
from .contracts import now_utc, parse_utc
from . import expansion_offers as adapters

MAX_AGE = 300
SPORTS = ("soccer", "tennis")
_SNAPSHOT_LOCK = threading.Lock()
_PREPARED = {}  # At most two eligible, encoded boards; shared by concurrent members.


@contextmanager
def _snapshot_guard():
    from . import web
    if not _SNAPSHOT_LOCK.acquire(timeout=web.REQUEST_BUDGET_S):
        raise web.Busy("expansion snapshot is being prepared")
    try:
        yield
    finally:
        _SNAPSHOT_LOCK.release()


class _Replaced(ValueError):
    """The publisher replaced the file between stat and open."""


@wire.latest
def _read_snapshot(path, stamp, size):
    # At most one parsed snapshot per new sport, rather than per member request.
    return read_board(path, expected=(stamp, size))


def read_board(path, *, expected=None):
    """Decode the active offers once, with the same guards for every consumer."""
    from .expansion_inventory import expand
    if expected is None:
        return expand(json.loads(Path(path).read_text(encoding="utf-8")))
    with Path(path).open("rb") as stream:
        st = os.fstat(stream.fileno())
        if (st.st_mtime_ns, st.st_size) != expected:
            raise _Replaced()
        raw = stream.read(st.st_size + 1)
        if len(raw) != st.st_size:
            raise _Replaced()
    text = raw.decode("utf-8")
    del raw
    return expand(json.loads(text))


def _current_rows(candidates, sport, instant, deadlines):
    """One invalid game or offer must not turn a complete slate into a 503."""
    if not isinstance(candidates, list):
        raise ValueError('invalid inventory')
    rows, damaged = [], 0
    for row in candidates:
        if not isinstance(row, dict) or row.get('sport') != sport:
            damaged += 1
            continue
        try:
            if not all(isinstance(row.get(k), str) and row[k] for k in ('platform','offer_id','revision')):
                raise ValueError('missing offer key')
            start = parse_utc(row['start']).timestamp()
            observed = parse_utc(row['observed_at']).timestamp()
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError, OSError):
            damaged += 1
            continue
        if start > instant and 0 <= instant-observed <= MAX_AGE:
            rows.append(row)
            deadlines.extend((start, observed+MAX_AGE))
        elif observed > instant:
            deadlines.append(observed)
    if damaged and damaged == len(candidates):
        raise ValueError('unreadable inventory')
    return rows, damaged


def _prepared(path, st, now, sport):
    from . import tennis_current
    with _snapshot_guard():
        # A waiting reader must sample both the file and clock after the wait.
        # Explicit signatures and times are for callers replaying a fixed snapshot.
        for attempt in range(2):
            current = path.stat() if st is None else st
            if current.st_size > board_limit(sport):
                raise ValueError("oversize")
            source = (str(path), current.st_mtime_ns, current.st_size)
            partition = tennis_current.partition(sport)
            key = (*source, partition)
            instant = (now or datetime.now(timezone.utc)).timestamp()
            hit = _PREPARED.get(key)
            if hit and hit['checked'] <= instant < hit['expires']:
                return hit['data']
            # Release the previous generation before loading its replacement.
            if wire.bounded():
                for old in tuple(_PREPARED):
                    if old[0] == key[0]:
                        del _PREPARED[old]
                hit = None
            try:
                data = dict(_read_snapshot(*source))
                if st is None and _signature(path) != source[1:]:
                    del data
                    raise _Replaced()
                break
            except _Replaced:
                if attempt or st is not None:
                    raise
        if now is None:
            instant = datetime.now(timezone.utc).timestamp()
        built = parse_utc(data['built_at']).timestamp()
        if not 0 <= instant - built <= MAX_AGE:
            raise ValueError('prices_stale')
        data, ladder = tennis_current.apply(data, partition, instant, pp_reduce, board_limit(sport), MAX_AGE)
        rows, deadlines = [], [built + MAX_AGE]
        sources = data.get("sources")
        pp = sources.get("prizepicks") if isinstance(sources, dict) else None
        if partition and isinstance(pp, dict) and pp.get("partition_error"):
            deadlines.append(instant + 5)
        rows, bad = _current_rows(data['offers'], sport, instant, deadlines)
        data['offers'] = rows
        prices = data.get('game_odds', [])
        try:
            odds, bad_prices = _current_rows(prices, sport, instant, deadlines)
        except ValueError:
            odds, bad_prices = [], len(prices) if isinstance(prices, list) else 1
        data['game_odds'] = odds
        if bad or bad_prices:
            data['invalid_rows'] = dict(offers=bad, odds=bad_prices)
        data['version'] = hashlib.sha256(json.dumps(sorted(
            [(r['platform'],r['offer_id'],r['revision']) for r in rows]+
            [('odds:'+r['platform'],r['offer_id'],r['revision']) for r in odds]),separators=(',',':')).encode()).hexdigest()
        # Serialize once per snapshot/eligibility boundary, not per member.
        encoded = wire.encode(data)
        _PREPARED.pop(key, None)
        while len(_PREPARED) >= 2:
            _PREPARED.pop(next(iter(_PREPARED)))
        # A source whose rows carry more than one observed_at (PrizePicks soccer tabs read at different times,
        # 2026-11-19) cannot be re-stamped with one checked_at: no 'unchanged' shortcut for that snapshot.
        stamps = {}
        for r in rows:
            stamps.setdefault(r['platform'], set()).add(r['observed_at'])
        for r in odds:
            stamps.setdefault('odds:' + r['platform'], set()).add(r['observed_at'])
        restamp = not (bad or bad_prices) and all(len(v) <= 1 for v in stamps.values())
        # A source whose read failed and whose last good rows are carried (_carry): its checked_at is the failed
        # read's time, so it must never re-stamp those rows as fresh - no 'unchanged' shortcut for that snapshot.
        if not isinstance(sources, dict) or any(isinstance(s, dict) and s.get('carried') for s in sources.values()):
            restamp = False
        _PREPARED[key] = {'data':data, 'body':encoded, 'checked':instant, 'expires':min(deadlines),
                          'restamp':restamp, 'ladder':ladder}
        return data


_RESEARCH_BODIES = {}  # (sport, board version/built_at, research.json + forecasts.json signatures) -> encoded answer


def _signature(path):
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return (0, 0)


def research_body(sport, data):
    """The research=1 answer encoded ONCE per board / research / forecast file version and shared by every caller
    (2026-11-18: it was rebuilt and json-encoded inside the service on every request). Bytes are identical to the
    former per-request encoding (web._json: json.dumps(obj, default=str))."""
    from .expansion_research import attach
    from offer_contracts import expansion_reliability as reliability
    from . import expansion_ladder
    directory = root(sport)
    sources = data.get("sources")
    pp = sources.get('prizepicks') if isinstance(sources, dict) else None
    key = (sport, data.get('version'), data.get('built_at'), pp.get('checked_at') if isinstance(pp, dict) else None,
           reliability.enabled(), _signature(directory / 'research.json'),
           _signature(directory / 'forecasts.json'), _signature(directory / 'images.json'),
           _signature(directory / expansion_ladder.FILE) if expansion_ladder.enabled() else None,
           _signature(directory / expansion_ladder.SECOND) if sport == "soccer" and expansion_ladder.enabled() else None)
    with _snapshot_guard():
        instant = datetime.now(timezone.utc).timestamp()
        hit = _RESEARCH_BODIES.get(key)
        if hit and hit.get("checked", instant) <= instant < hit['expires']:
            return hit['body']
        if wire.bounded():
            for old in tuple(_RESEARCH_BODIES):
                if old[0] == sport:
                    del _RESEARCH_BODIES[old]
            hit = None
        prepared = next((v for v in _PREPARED.values() if v['data'] is data), {})
        expires = prepared.get("expires", instant + 30)
        current_ladder = prepared.get("ladder")
    # Filter the member copy after the research joins. Settlement, calibration
    # and historical review continue to consume the original forecast files.
    out = reliability.publication(attach(sport, data))
    recheck_due = None
    if sport == "tennis":
        from . import tennis_challenger_recheck
        recheck_due = tennis_challenger_recheck.deadline(out)
    from .expansion_images import for_board
    images = for_board(directory, out.get('offers') if isinstance(out, dict) else None)
    if images:                         # v3 card pictures (expansion_images.py); no file / no match = the same bytes as before
        out = {**out, 'images': images}
    body = wire.encode(out, research=True, sport=sport)
    body = expansion_ladder.append(body, directory, sport, out, instant, current=current_ladder)
    with _snapshot_guard():
        _RESEARCH_BODIES.pop(key, None)
        while len(_RESEARCH_BODIES) >= 2:
            _RESEARCH_BODIES.pop(next(iter(_RESEARCH_BODIES)))
        _RESEARCH_BODIES[key] = {'body': body, 'expires': expires}
        if recheck_due is not None:
            _RESEARCH_BODIES[key].update(checked=instant, expires=min(expires, recheck_due))
    return body


_RESEARCH_LOCKS = {s: threading.Lock() for s in SPORTS}


def _research_response(req, sport):
    from types import SimpleNamespace
    # A quote-only version must never suppress new history.
    code, data = board(SimpleNamespace(query={k:v for k,v in req.query.items() if k != 'version'}))
    if code != 200:
        return code, data
    return code, research_body(sport, data), 'application/json'


def http_board(req):
    if req.query.get('research') == '1':
        sport = req.query.get('sport', 'soccer')
        if wire.bounded() and sport in SPORTS:
            # Serialize same-sport builds, including cold misses. Waiters must
            # check the current offers, deadlines and signatures after waiting.
            from . import web
            lock = _RESEARCH_LOCKS[sport]
            if not lock.acquire(timeout=web.REQUEST_BUDGET_S):
                raise web.Busy("expansion research is being built")
            try:
                return _research_response(req, sport)
            finally:
                lock.release()
        return _research_response(req, sport)
    code, data = board(req)
    if code == 200 and not data.get('unchanged'):
        with _snapshot_guard():
            body = next((v['body'] for v in _PREPARED.values() if v['data'] is data), None)
        if body is not None:
            return code, body, 'application/json'
    return code, data


def root(sport):
    if sport not in SPORTS:
        raise ValueError("unknown sport")
    from . import config
    return Path(os.environ.get("SCOUT_EXPANSION_DATA_DIR") or config.DATA_DIR / "expansion") / sport


def enabled(sport):
    return sport in SPORTS and os.environ.get(f"SCOUT_{sport.upper()}_ENABLED") == "1"


SNAPSHOT_BYTES = 2_850_000


# The 12 Dec FIFA slate alone was 2.84 MB for 3,238 rows. One limit for
# publication, carry-forward, member reads, roster discovery and learning.
# 4.5 MB + 4 MB research + 4 MB forecasts stays inside the 16 MiB proxy limit.
def board_limit(sport):
    return 4_500_000 if sport == "soccer" else 3_000_000


def fit(rows, limit=SNAPSHOT_BYTES):
    """Keep the board under the member size limit: when too large, leave out PrizePicks demon / goblin rows (never
    shown on the board), latest start first, until it fits; then, only if still too large, the latest starts of any
    row (never the whole sport)."""
    if not rows:
        return rows
    if os.environ.get("SPORTS_CPU_TRIM_0101", "1").strip().lower() not in ("0", "false", "off", "no"):
        # Fast single C-level encode check: avoids 2,000 Python-level json.dumps calls on the common under-limit path.
        if len(json.dumps(rows, separators=(",", ":"))) - 1 <= limit:
            return rows
    sizes = [len(json.dumps(r, separators=(",", ":"))) + 1 for r in rows]
    total = sum(sizes)
    if total <= limit:
        return rows
    drop = set()
    for i in sorted((i for i, r in enumerate(rows) if r.get("platform") == "prizepicks"
                     and r.get("variant") not in ("standard",)), key=lambda i: rows[i].get("start") or "", reverse=True):
        if total <= limit:
            break
        drop.add(i)
        total -= sizes[i]
    # sg-stability 2026-11-20: still over (standard / Underdog lines alone - e.g. every league tab read at once):
    # leave out the furthest-out starts of any row until it fits. Before, board.json passed 3,000,000 bytes and board()
    # answered 503 for the WHOLE sport. Nearest matches stay; under the limit nothing changes.
    if total > limit:
        for i in sorted((i for i in range(len(rows)) if i not in drop),
                        key=lambda i: (rows[i].get("start") or "", i), reverse=True):
            if total <= limit:
                break
            drop.add(i)
            total -= sizes[i]
    return [r for i, r in enumerate(rows) if i not in drop]


def ensure_quote_history(directory, sport):
    """Initialize the shared quote archive contract without publishing a board."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    db = directory / "quotes.db"
    try:
        con = sqlite3.connect(db, timeout=10)
        try:
            with con:
                con.execute("CREATE TABLE IF NOT EXISTS ownership (sport TEXT NOT NULL UNIQUE)")
                owners = con.execute("SELECT sport FROM ownership").fetchall()
                if owners and owners != [(sport,)]:
                    raise ValueError("database belongs to another sport")
                con.execute("INSERT OR IGNORE INTO ownership VALUES (?)", (sport,))
                con.execute("CREATE TABLE IF NOT EXISTS revisions (id INTEGER PRIMARY KEY, platform TEXT, offer_id TEXT, revision TEXT, observed_at TEXT, payload TEXT)")
                con.execute("CREATE INDEX IF NOT EXISTS quote_latest ON revisions(platform, offer_id, id DESC)")
        finally:
            con.close()
    except sqlite3.Error:
        pass        # record_quote_history records the database failure


def save(sport, rows, sources, observed_at, directory=None, game_odds=None, *, ud_portraits=None):
    directory = Path(directory) if directory else root(sport)
    game_odds=game_odds or []
    if any(r.get("sport") != sport for r in rows+game_odds):
        raise ValueError("mixed sport batch refused")
    ensure_quote_history(directory, sport)
    history_rows = rows+[dict(r,platform='odds:'+r['platform']) for r in game_odds]
    snapshot = {"sport": sport, "built_at": observed_at, "sources": sources, "offers": rows,
                "mode": "lines", "grading_ready": False, "game_odds":game_odds}
    limit = board_limit(sport)
    overhead = len(json.dumps({**snapshot, "offers": []}, separators=(",", ":")))
    # Reserve room for source reports and the omission count. Retain the full
    # quote history independently of the bounded public snapshot.
    if overhead + 64 > limit:
        raise ValueError("board metadata exceeds size budget")
    odds_size = len(json.dumps(game_odds, separators=(",", ":")))
    allowance = min(limit - overhead - 64, limit - 150_000 - odds_size)
    kept = fit(rows, max(0, allowance))
    if len(kept) < len(rows):
        snapshot["omitted_offers"] = len(rows) - len(kept)
    snapshot["offers"] = kept
    from .expansion_inventory import include
    stored, snapshot = include(snapshot, rows, limit)
    # sg-stability 2026-11-20: the member board is written FIRST. Before, the quote history's 250 MB cap raised ahead of
    # this write and the whole sport went dark (503 prices_stale) - the history can never take the board down now.
    fd, temporary = tempfile.mkstemp(prefix="board-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(stored, f, separators=(",", ":"))
        os.replace(temporary, directory / "board.json")
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    record_quote_history(directory, history_rows, observed_at, ud_portraits=ud_portraits)
    return snapshot


QUOTES_CAP_MB = 250             # quote revision history: live pages + WAL (expansion_archive.live_bytes)
QUOTE_STATUS = "quotes-history.json"
QUOTE_COLD_H = 72               # a revision first seen this long ago may move to the verified archive ...
QUOTE_PRESSURE_COLD_H = 24      # near the cap, archive superseded revisions sooner; never discard them
QUOTE_KEEP_START_H = 24         # ... unless it is an offer's LATEST revision and that offer is on the board now, or
                                # its start is less than this long ago / unknown (it may still be offered: the dedupe
                                # lookup needs its latest revision hot)
QUOTE_ARCHIVE_EVERY_S = 3600    # an archive pass at most hourly while nothing is pending ...
QUOTE_ARCHIVE_BUDGET_S = 15     # ... and at most this long per quotes run (the board is already written)
QUOTE_PART_ROWS = 4000
QUOTE_SAMPLES_H = 48
QUOTE_ALT_ROOM = 0.8            # share of the cap past which demon / goblin revisions are not recorded (soccer-board-1125)


def _history_connect(db):
    return sqlite3.connect(db, timeout=10)


def _read_status(directory):
    try:
        path = Path(directory) / QUOTE_STATUS
        if path.stat().st_size <= 262144:
            v = json.loads(path.read_text(encoding="utf-8"))
            return v if isinstance(v, dict) else {}
    except (OSError, ValueError):
        pass
    return {}


def _write_status(directory, value):
    fd, temporary = tempfile.mkstemp(prefix="quotes-history-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(value, f, separators=(",", ":"))
        os.replace(temporary, Path(directory) / QUOTE_STATUS)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _scheduled_archive(directory, status, history_rows, live, cap, budget_s, now):
    """One bounded pass per update. Use the shorter retention before the alternate skip threshold."""
    arch = dict(status.get("archive") or {})
    try:
        t = time.time()
        pressed = live > 0.6 * cap
        early = os.environ.get("SPORTS_EARLY_QUOTE_ARCHIVE", "1") == "1"
        hours = QUOTE_PRESSURE_COLD_H if (pressed and early) or live > QUOTE_ALT_ROOM * cap else QUOTE_COLD_H
        # On crossing the threshold, one pass can free space before dropping
        # any revisions. Do not spin or reset the cursor when an archive fails.
        entered = (early and pressed and arch.get("cold_h") != hours and not arch.get("error"))
        interval = 300 if pressed or arch.get("error") else QUOTE_ARCHIVE_EVERY_S
        if entered or arch.get("pending") or t - float(arch.get("ran_at_epoch") or 0) >= interval:
            arch = archive_quotes(directory, {(r["platform"], r["offer_id"]) for r in history_rows},
                                  now=now, budget_s=QUOTE_ARCHIVE_BUDGET_S if budget_s is None else budget_s,
                                  cold_h=hours, cursor=int(arch.get("cursor") or 0) if arch.get("pending") else 0)
            arch.update(ran_at_epoch=round(t, 1), cold_h=hours)
    except Exception as e:                              # noqa: BLE001 - the archive never fails the quotes run
        arch = {**arch, "error": f"{type(e).__name__}: {str(e)[:160]}", "ran_at_epoch": round(time.time(), 1)}
    return arch


def record_quote_history(directory, history_rows, observed_at, now=None, budget_s=None, *, ud_portraits=None):
    """Append changed quote revisions, then (when due) move cold revisions to verified archive files. Never raises:
    at the cap the revisions are skipped (state 'paused_at_cap', ops alerts), a database error is recorded - the board
    is already written. -> the status dict (also saved as quotes-history.json for ops)."""
    from . import expansion_archive as xa
    directory = Path(directory)
    db = directory / "quotes.db"
    status = _read_status(directory)
    out = {"at": observed_at, "state": "ok", "written": 0, "cap_mb": QUOTES_CAP_MB}
    if ud_portraits is not None:
        from .expansion_images import checked_counts
        if checked_counts(ud_portraits):
            out["underdog_portraits"] = ud_portraits
    cap = QUOTES_CAP_MB * 1024 * 1024
    live = xa.live_bytes(db)
    # The board is written before this function runs. On a busy store,
    # verify and archive eligible history first and remeasure before deciding
    # what can fit. Current and recent offers remain in the hot store.
    preflight = live > QUOTE_ALT_ROOM * cap and os.environ.get("SPORTS_EARLY_QUOTE_ARCHIVE", "1") == "1"
    if preflight:
        out["archive"] = _scheduled_archive(directory, status, history_rows, live, cap, budget_s, now)
        live = xa.live_bytes(db)
    try:
        if live > cap:
            out["state"] = "paused_at_cap"
        else:
            if live > QUOTE_ALT_ROOM * cap:
                # soccer-board-1125: past 80% of the cap the PrizePicks demon / goblin revisions are left out (counted
                # here and in ops) - at the cap EVERY revision is skipped, and a flood of alt lines must never be what
                # stops the history of the lines members see. They are recorded again once the archive has made room.
                kept = [r for r in history_rows
                        if not (r.get("platform") == "prizepicks" and r.get("variant") in PP_ALT)]
                out["alt_skipped"] = len(history_rows) - len(kept)
            else:
                kept = history_rows
            con = _history_connect(db)
            inserted = 0
            try:
                with con:
                    # Namespace native sportsbook markets so their IDs cannot collide
                    # with player-prop quotes from a future book adapter.
                    for row in kept:
                        previous = con.execute("SELECT revision FROM revisions WHERE platform=? AND offer_id=? ORDER BY id DESC LIMIT 1",
                                               (row['platform'], row['offer_id'])).fetchone()
                        if not previous or previous[0] != row['revision']:
                            con.execute("INSERT INTO revisions(platform,offer_id,revision,observed_at,payload) VALUES (?,?,?,?,?)",
                                        (row['platform'], row['offer_id'], row['revision'], observed_at, json.dumps(row)))
                            inserted += 1
                out["written"] = inserted
            finally:
                con.close()
    except sqlite3.Error as e:
        out["state"] = "error"
        out["error"] = f"{type(e).__name__}: {str(e)[:160]}"
    if not preflight:
        out["archive"] = _scheduled_archive(directory, status, history_rows, live, cap, budget_s, now)
    live = xa.live_bytes(db)
    out["live_mb"] = round(live / 1048576, 1)
    try:
        out["file_mb"] = round(sum(p.stat().st_size for p in directory.glob("quotes.db*")) / 1048576, 1)
    except OSError:
        pass
    samples = [s for s in status.get("samples") or [] if isinstance(s, list) and len(s) == 2]
    try:
        ref = parse_utc(observed_at).timestamp()
        samples = [s for s in samples if 0 <= ref - parse_utc(s[0]).timestamp() <= QUOTE_SAMPLES_H * 3600]
        if not samples or ref - parse_utc(samples[-1][0]).timestamp() >= 1800:
            samples.append([observed_at, out["live_mb"]])
    except (TypeError, ValueError):
        pass
    out["samples"] = samples[-200:]
    try:
        _write_status(directory, out)
    except OSError:
        pass
    return out


def archive_quotes(directory, current, now=None, budget_s=QUOTE_ARCHIVE_BUDGET_S, cold_h=QUOTE_COLD_H, cursor=0):
    """Move cold quote revisions into <dir>/archive/quotes/quotes-<seq>.jsonl.xz (expansion_archive: verified before
    anything is removed). `current` = {(platform, offer_id)} written this run; `cursor` = the revision id a pass stopped
    at on its time budget (the next run resumes there). -> {"rows", "parts", "pending", "cursor", ...}."""
    from . import expansion_archive as xa
    directory = Path(directory)
    db = directory / "quotes.db"
    out = {"rows": 0, "parts": 0, "pending": False}
    if not db.exists():
        return out
    t0 = _monotonic()
    now_dt = parse_utc(now) if isinstance(now, str) else (now or datetime.now(timezone.utc))
    cutoff = (now_dt - timedelta(hours=cold_h)).strftime("%Y-%m-%dT%H:%M:%SZ")
    keep_start = (now_dt - timedelta(hours=QUOTE_KEEP_START_H)).strftime("%Y-%m-%dT%H:%M:%SZ")
    adir = directory / "archive" / "quotes"
    con = sqlite3.connect(db, timeout=10)
    try:
        xa.ensure(con)
        con.commit()
        out["leftovers_removed"] = xa.remove_leftovers(con, adir, "quotes")
        cols = ("id", "platform", "offer_id", "revision", "observed_at", "payload")
        last_id = int(cursor or 0)
        latest = {}
        slowest = 0.0
        while True:
            if _monotonic() - t0 + slowest > budget_s:
                out["pending"] = True
                out["stopped"] = "time budget"
                out["cursor"] = last_id
                break
            tp = _monotonic()
            # rowid order: old revisions come first, so the scan stops early on a store whose head is already cold
            cand = con.execute("SELECT id, platform, offer_id, observed_at FROM revisions WHERE id > ? ORDER BY id LIMIT ?",
                               (last_id, QUOTE_PART_ROWS * 2)).fetchall()
            if not cand:
                break
            last_id = cand[-1][0]
            ids, hot_seen = [], False
            for rid, plat, oid, seen in cand:
                if (seen or "") >= cutoff:
                    hot_seen = True
                    continue
                key = (plat, oid)
                if key not in latest:
                    latest[key] = con.execute("SELECT MAX(id) FROM revisions WHERE platform=? AND offer_id=?",
                                              key).fetchone()[0]
                if latest[key] == rid:
                    if key in current:
                        continue
                    start = con.execute("SELECT json_extract(payload, '$.start') FROM revisions WHERE id=?",
                                        (rid,)).fetchone()[0]
                    if not isinstance(start, str) or start >= keep_start:
                        continue
                ids.append(rid)
            for i in range(0, len(ids), QUOTE_PART_ROWS):
                chunk = ids[i:i + QUOTE_PART_ROWS]
                marks = ",".join("?" * len(chunk))
                rows = con.execute(f"SELECT {', '.join(cols)} FROM revisions WHERE id IN ({marks}) ORDER BY id",
                                   chunk).fetchall()
                r = xa.archive_part(con, adir, "quotes", "revisions", cols, rows, "DELETE FROM revisions WHERE id = ?",
                                    [(x[0],) for x in rows], key_col="id")
                out["rows"] += r["rows"]
                out["parts"] += 1
            slowest = max(slowest, _monotonic() - tp)
            if hot_seen and not ids and all((c[3] or "") >= cutoff for c in cand[-50:]):
                break                                   # reached the warm tail of the store
        out["archived"] = xa.stats(con)
    finally:
        con.close()
    out["seconds"] = round(_monotonic() - t0, 2)
    return out


PP_URL = "https://partner-api.prizepicks.com/projections"
PP_LEAGUES_URL = "https://partner-api.prizepicks.com/leagues"
PP_STATE = "pp-soccer-state.json"      # per-league last good rows + the cached league list + AIMD level (worker-only)
PP_STATUS = "pp-soccer-status.json"    # small per-league counts for admin ops (GET only)
PP_WATCH = "pp-soccer-watch.json"      # soccer-collapse-1201: last run's member lines per source + drop events (worker-only)
LEAGUES_TTL_S = 3600                   # /leagues at most hourly
LEAGUES_MAX_AGE_S = 86400              # an older cached list is not trusted: every mapped tab is tried instead
LEAGUES_REFRESH_MIN_S = 600            # an empty answer from a listed tab re-reads /leagues at most every 10 min; a
                                       # FAILED list read waits 600 s, then 1200, 2400, capped at LEAGUES_TTL_S
DISCOVERY_S = 1800                     # a listed tab whose last read had no standard line is re-read every 30 min
ODDS_EVERY_S = 170                     # soccer book markets keep the 180 s cadence while quotes run every 90 s
REREAD_MIN_S = 170                     # no source is asked again sooner (tab 82: its old 180 s rate)
REFRESH_TARGET_S = 180                 # full coverage = every source re-read every 180 s (tab 82's 5036ce4 rate)
LEVEL_UNIT_S = 90                      # AIMD level = PrizePicks soccer requests per 90 s (spread over the 45 s runs)
GROW_S = 600                           # AIMD: 10 min with no PrizePicks 429 anywhere -> one more request a run
CEILING_S = 3600                       # AIMD: the level that drew a 429 is not tried again for an hour
COOL_S = 60                            # another consumer's 429 this recently: no soccer request this run
RUN_BUDGET_S = 30                      # no new request starts after this many seconds (job timeout_s 90)
SPACE_S = 4                            # seconds between two PrizePicks requests of one soccer run
# soccer-epl (owner 2026-11-20: "add EPL league for soccer"): the EPL tab goes right after tab 82 whenever it is due,
# has standard lines (or was never read) and its first kick-off is inside PRIORITY_H. Fairness guard: after
# PRIORITY_STREAK priority reads in a row, the next non-82 slot goes to the least-recently-attempted other tab with
# lines, so other leagues still rotate at level 1. Request count, level, spacing and back-off are unchanged.
# SCOUT_SOCCER_PP_PRIORITY="" (or "0") = the plain least-recently-attempted rotation as before.
PRIORITY_DEFAULT = "14"
PRIORITY_H = 48
PRIORITY_STREAK = 2
_sleep, _monotonic = time.sleep, time.monotonic     # tests replace them


# soccer-board-1125 (owner 2026-11-25: "fix soccer it keeps removing props off the board"). PrizePicks' SOCCER tab went
# from ~3,000 to 15,491 projections in a day (18.7 MB; 12,920 demon + 2,381 goblin + 190 standard). Parsed whole it took
# 160-195 MB, the capped quotes job was killed on every read of the tab (21 times in 84 min), the failure back-off
# pushed runs up to 12 min apart and every soccer line left the board by the 300 s rule. Now an answer is read from its
# chunks (sports/jsonstream.py) and only these projections are ever built into rows:
#   - every standard line (the only PrizePicks lines members are shown), and any type that is not demon / goblin;
#   - of the demon / goblin lines: one line of every match (its lowest projection id), so each offered fixture still
#     reaches the history job, research and forecasts; then the PP_ALT_MAX with the soonest starts (the board's own
#     fit() rule: latest start leaves first). 1,000 keeps the tab at the size it had on 2026-11-19/20 (885 and 995 rows,
#     776 and 920 of them demon / goblin): the volume at which research, forecasts and learning reach every member
#     line inside their time budgets - forecasts are issued in start order with no standard-first rule, so thousands
#     of soonest-start alt lines ahead of a later match's standard lines could cost those lines their letter. Under
#     the bound nothing changes at all (same rows, same order, same revisions). A per-league tab keeps standard lines
#     only, as it always has.
# Memory is then one chunk + the kept projections, whatever the tab's size.
PP_ALT = ("demon", "goblin")
PP_ALT_MAX = 1000
PP_ALT_GAMES = 2000             # matches that keep a line of their own (far above any real tab: a bound, not a setting)
PP_INFO = "_pp"                 # the selection's counts, set on a body that has been through it (never a PrizePicks key)
STATE_ROWS_BYTES = 5_000_000    # rows kept in pp-soccer-state.json: _read_json refuses a file over 8,000,000 bytes, and a
                                # collector that cannot read its state starts from nothing EVERY run (tab 82 + /leagues
                                # each 45 s, no rotation, no back-off memory)
DIED_WAIT_MAX_S = 1800          # a tab whose read ended the run twice in a row is retried at 2x, 4x ... its normal
                                # pace, at most this far apart, until one read comes back
RETRY_SOON_S = 45               # tab 82 after ONE failed read that was not a rate limit (timeout, 5xx, cut / bad answer):
                                # asked again on the next run that has a request to spend, not 170 s later - its rows
                                # live 300 s and are re-read every ~180 s, so waiting the full pace after one failure
                                # always took every tab-82 line off the board for a minute or more. Never after a 429 /
                                # Retry-After, never twice in a row, never more requests (the level's credit still pays)


def pp_alt_max():
    """Demon / goblin rows carried from one PrizePicks answer besides one per match (SCOUT_SOCCER_PP_ALT_MAX, default
    1,000; 0 = standard lines only). Soccer only: tennis answers are never bounded."""
    try:
        return max(0, int(float(os.environ.get("SCOUT_SOCCER_PP_ALT_MAX", PP_ALT_MAX))))
    except (ValueError, OverflowError):
        return PP_ALT_MAX


class _Latest:
    """Heap entry ordered latest start first, so the heap's top is the first one to give up its place."""
    __slots__ = ("key", "seq", "item")

    def __init__(self, key, seq, item):
        self.key, self.seq, self.item = key, seq, item

    def __lt__(self, other):
        return self.key > other.key


class PPSelect:
    """Which projections of ONE PrizePicks answer are kept, decided one projection at a time (they are never all in
    memory): everything that is not a demon / goblin line; of those, never one that has started or has no start (the
    adapter leaves those out anyway) - one per match (the lowest projection id), and of the rest the `alt_max` with the
    soonest start (ties: the lower id). alt_max 0 keeps no demon / goblin line at all. The choice does not depend on
    the answer's order; result() is in it."""

    def __init__(self, alt_max, now):
        self.alt_max, self.now = max(0, int(alt_max)), adapters.timestamp(now)
        self.seen = self.alt_seen = 0
        self._kept, self._games, self._soon = [], {}, []

    def add(self, item):
        seq = self.seen
        self.seen += 1
        a = item.get("attributes") if isinstance(item, dict) else None
        if not isinstance(a, dict) or a.get("odds_type") not in PP_ALT:
            self._kept.append((seq, item))
            return
        self.alt_seen += 1
        start = adapters.timestamp(a.get("start_time")) if self.alt_max else None
        if not start or (self.now and start <= self.now):
            return
        pid = str(item.get("id"))
        mine = ((len(pid), pid), start, seq, item)
        try:
            game = str(item["relationships"]["game"]["data"]["id"])
        except (KeyError, TypeError):
            game = None
        if game is not None:
            held = self._games.get(game)
            if held is None:
                if len(self._games) < PP_ALT_GAMES:
                    self._games[game] = mine
                    return
            elif mine[0] < held[0]:
                self._games[game], mine = mine, held    # the match's line is its lowest id; the other competes on
        ident, start, seq, item = mine                  # its start like any line
        key = (start,) + ident
        if len(self._soon) < self.alt_max:
            heapq.heappush(self._soon, _Latest(key, seq, item))
        elif key < self._soon[0].key:
            heapq.heapreplace(self._soon, _Latest(key, seq, item))

    def result(self):
        rows = self._kept + [(x[2], x[3]) for x in self._games.values()] + [(x.seq, x.item) for x in self._soon]
        rows.sort(key=lambda r: r[0])
        return [item for _, item in rows]

    def info(self):
        return {"seen": self.seen, "alt_seen": self.alt_seen, "alt_kept": len(self._games) + len(self._soon),
                "alt_games": len(self._games)}


def pp_reader(alt_max, now):
    """-> reader(chunks) for expansion_sources.get_json(reader=...): one PrizePicks /projections answer read from its
    byte chunks, "data" reduced by PPSelect while it streams, every other member whole. The answer comes back as the
    body the adapter has always been given, with the selection's counts under PP_INFO."""
    def reader(chunks):
        from . import jsonstream
        body, select = {}, None
        for key, in_array, value in jsonstream.members(chunks):
            if not in_array:
                body[key] = value
                if key == "data":
                    select = None
            elif value is jsonstream.START:
                body[key] = []
                if key == "data":
                    select = PPSelect(alt_max, now)
            elif key == "data":
                select.add(value)
            else:
                body[key].append(value)
        if select is not None:
            body["data"], body[PP_INFO] = select.result(), select.info()
        return body
    return reader


def pp_reduce(body, alt_max, now):
    """The same selection on a body that arrived whole (the kill-switch path's fallback, tests' fakes); a body the
    reader already reduced is left as it is. -> the selection's counts."""
    info = body.get(PP_INFO)
    if isinstance(info, dict):
        return info
    data = body.get("data")
    if not isinstance(data, list):
        return {"seen": 0, "alt_seen": 0, "alt_kept": 0, "alt_games": 0}
    select = PPSelect(alt_max, now)
    for item in data:
        select.add(item)
    body["data"], body[PP_INFO] = select.result(), select.info()
    return body[PP_INFO]


def _state_fit(per):
    """The rows kept in the state file stay under STATE_ROWS_BYTES: over it, the largest tab gives up demon / goblin
    rows first, then its furthest starts (fit()). -> rows left out (0 in normal running: PP_ALT_MAX bounds a tab)."""
    def size(rows):
        return sum(len(json.dumps(r, separators=(",", ":"))) + 1 for r in rows)
    for e in per.values():
        if isinstance(e, dict) and not isinstance(e.get("rows") or [], list):
            e["rows"] = []                             # a damaged value: nothing to carry, never a crash
    if os.environ.get("SPORTS_CPU_TRIM_0101", "1").strip().lower() not in ("0", "false", "off", "no"):
        if len(json.dumps(per, separators=(",", ":"))) <= STATE_ROWS_BYTES:
            return 0
    sizes = {sid: size(e.get("rows") or []) for sid, e in per.items() if isinstance(e, dict)}
    over, dropped = sum(sizes.values()) - STATE_ROWS_BYTES, 0
    for sid in sorted(sizes, key=lambda k: (-sizes[k], k)):
        if over <= 0:
            break
        rows = per[sid].get("rows") or []
        kept = fit(rows, max(0, sizes[sid] - over))
        dropped += len(rows) - len(kept)
        over -= sizes[sid] - size(kept)
        per[sid]["rows"] = kept
    return dropped


def pp_leagues_on():
    """Kill switch (2026-11-19): SCOUT_SOCCER_PP_LEAGUES=0 puts soccer back on the single tab-82 request exactly as
    at 5036ce4 (SCOUT_SOCCER_PP_MLS then works as before). Default on."""
    return os.environ.get("SCOUT_SOCCER_PP_LEAGUES", "1") != "0"


CARRY_MAX = 0.999                      # keep-alive: credit kept past one run's share is always under one request
KEEP_SLACK_S = 15                      # keep-alive: a request's own time + the board write, inside a row's 300 s
CARRY_SPACING_S = 46                   # carry: two coverage requests at least this / level s apart (never consecutive 45 s runs)
RUN_GAPS_N = 20                        # keep-alive: run gaps remembered; the kept set is sized from the second longest


def pp_keepalive_on():
    """boardfix-1130 keep-alive order (default on). SCOUT_SOCCER_PP_KEEPALIVE=0: the previous order exactly (tab 82 first
    whenever due, then priority / streak guard / least-recently-attempted rotation)."""
    return os.environ.get("SCOUT_SOCCER_PP_KEEPALIVE", "1") != "0"


def keep_capacity(level, every, run_gap=None):
    """Sources the level can re-read before their rows pass MAX_AGE, run after run. A request comes at best every
    LEVEL_UNIT_S / level s, and no faster than a run's own cap allows (burst requests per run, runs up to `run_gap` s apart -
    the job's measured spacing near its longest, at least `every`); a source is read at most one run late, with KEEP_SLACK_S
    for the read itself. Level 1 at 45 s runs: 2; level 1 with runs up to 90 s apart: 2; level 2 with runs up to 90 s: 2."""
    level = max(1, level)
    run = max(float(every), float(run_gap or every))
    burst = max(1, math.ceil(level * every / LEVEL_UNIT_S))
    interval = max(LEVEL_UNIT_S / level, run / burst)
    return max(1, int((MAX_AGE - run - KEEP_SLACK_S) // interval))


def pp_credit_carry_on():
    """boardfix-1130 credit carry (default on, and only with the keep-alive order): SCOUT_SOCCER_PP_CREDIT_CARRY=0 keeps the
    keep-alive order with the previous per-run credit cap (the fraction earned past one run's share is dropped)."""
    return pp_keepalive_on() and os.environ.get("SCOUT_SOCCER_PP_CREDIT_CARRY", "1") != "0"


# soccer-collapse-1201 (owner 2026-12-01: "Investigate the soccer collapse from 78 lines to 1 ... Add appropriate detection and
# recovery. Preserve historical data, but never keep withdrawn offers actionable simply to maintain counts"). 04:39Z the member
# board held 97 current offers; 04:50Z 20 (tab 82 only, 1 with history); 04:55Z 97 again. Ops at 05:11Z: the EPL tab's read
# drew soccer's own second 429 in 15 min at 04:42:49Z and the 600 s back-off (until 04:52:50Z) read tab 82 only; at 05:11-05:15Z
# EPL held 75 of 76 with-history lines and tab 82 19 standard lines. Inferred (no per-row log of 04:39-04:55Z exists): the 77
# missing lines were the EPL tab's, which passed their own 300 s at about 04:43 - a rate limit, not withdrawals (the sports
# service did not restart; the esports deploy at 04:36Z does not feed this board). Now:
#   - every run compares each source's member (standard) lines on the board with the run before; a drop of COLLAPSE_DROP or
#     more (from at least COLLAPSE_MIN lines) is logged with its cause class (collapse_cause) to stderr and to the ops status,
#     with counters by class. Lines that left are classed one by one: started, withdrawn (a complete read this run came back
#     without them - removed at once, as before), or not confirmed: rate_limited / read_failed / partial_response /
#     not_reread / unmapped / state_lost (their source was not read back in time; they left by the 300 s rule, unchanged).
#   - a cut answer (_cut_answer: under PARTIAL_RATIO both of the tab's unstarted member lines still on the board and of what
#     /leagues lists) is taken whole, as before (lines it leaves out leave at once - a withdrawn offer is never kept actionable;
#     the lines it holds stay fresh), but it is "not confirmed": the detector classes it partial_response (never withdrawn),
#     /leagues is re-read and the tab gets the quick retry, so lines a truly cut answer left out come back on the retry. A
#     kick-off never counts as a cut (started lines are left out).
#   - a kept league tab's one failed read that is not a rate limit is retried on the next run that has a request to spend
#     (as tab 82 already was); never after a 429 / Retry-After, never more requests (the level's credit still pays).
#   - the back-off's one request per REREAD_MIN_S (opened exactly when tab 82 is due, as before) goes to the source (tab 82 or a
#     priority tab kicking off soon) whose last good read holds the most member lines - tab 82 on a tie, so the back-off is
#     exactly as before when tab 82 holds as many. A priority tab whose latest read was the rate limit gets one try per 30 min
#     (BACKOFF_TRY_S), never while tab 82's own latest read failed; a tab failing otherwise is never tried. Trade: while the priority tab is kept on, tab 82's lines leave at their 300 s
#     until the back-off ends. Same request count and pace; the cool-off branch is unchanged.
# MAX_AGE (300 s) is never extended and no row is re-stamped. SCOUT_SOCCER_PP_RECOVER=0: the three behaviour changes off (the
# detector still reports).
PARTIAL_MIN_LISTED = 100
PARTIAL_RATIO = 0.5
COLLAPSE_MIN = 10
COLLAPSE_DROP = 0.5
COLLAPSE_EVENTS = 30
BACKOFF_TRY_S = 1800       # a tab whose latest read failed (rate limit) gets one back-off try per this long
COLLAPSE_CLASSES = ("started", "withdrawn", "rate_limited", "read_failed", "partial_response", "not_reread", "unmapped",
                    "state_lost")


def _cut_answer(entry, found, seen, listed, observed):
    """A cut answer (soccer-collapse-1201): BOTH under PARTIAL_RATIO of the member lines of this tab's last good read that are
    still inside their 300 s and not started (at least COLLAPSE_MIN of them - so a kick-off, which takes its lines off
    PrizePicks, is never one) AND under PARTIAL_RATIO of what /leagues lists for the tab (at least PARTIAL_MIN_LISTED). A real
    mass withdrawal of unstarted lines looks the same, so the answer is still taken whole (its absent lines leave at once);
    only the class (partial_response, not withdrawn) and the sooner re-read differ."""
    if not isinstance(listed, int) or listed < PARTIAL_MIN_LISTED or seen >= PARTIAL_RATIO * listed:
        return False
    now_dt = parse_utc(observed)
    before = set()
    for r in entry.get("rows") or []:
        try:
            age = (now_dt - parse_utc(r["observed_at"])).total_seconds()
            if r.get("variant") == "standard" and parse_utc(r["start"]) > now_dt and 0 <= age <= MAX_AGE:
                before.add(r["offer_id"])
        except (KeyError, TypeError, ValueError):
            continue
    if len(before) < COLLAPSE_MIN:
        return False
    still = sum(1 for r in found if r.get("variant") == "standard" and r["offer_id"] in before)
    return still < PARTIAL_RATIO * len(before)


def pp_recover_on():
    return os.environ.get("SCOUT_SOCCER_PP_RECOVER", "1") != "0"


# repairs-1204 R8 (live ops 2026-12-04 06:19-06:45Z: 7 sources with member lines, capacity 1-2, kept [82] / [82, Serie A];
# EPL - the priority tab, /leagues listing 3,598 projections - last read 2026-12-03 19:56:08Z, four minutes before its
# 20:00 kick-off; MLS last read 2026-12-02 22:48Z). Three changes to WHICH sources are read; the pace is unchanged (level,
# credit, spacing, back-off, cool-off, the 170 s floor and MAX_AGE; only the opt-in third spends credit that went unspent):
#   - a stale tab: a known tab with no line on the board whose last known kick-off has passed, last attempted at least
#     DISCOVERY_S ago, while /leagues still lists it. Its rows all started and left the board, so it ranked last ("~") and was
#     never read again - its new matchday never reached the board. Its lines are unknown again: like a never-read tab, a
#     priority tab (EPL) counts as kicking off soon (read as a kept source), any other takes spare credit only. A refresh read
#     only learns the new matchday: its rows reach the board only for a priority tab kicking off inside PRIORITY_H (kept from
#     the next run on); any other's wait for its next read as a kept source (R8 review: no one-window flash, no not_reread).
#   - the kept slots go, after the priority tabs and the leagues the last run held that are still on the board (no swap of a
#     held league that is on), to the leagues kicking off inside PRIORITY_H with the most member lines (was: the soonest
#     kick-off - Serie A's 22 lines held the slot while La Liga's 64 were dark).
#   - OPT-IN (SCOUT_SOCCER_PP_BEST_EXTRA=1, default off since the R8 review): the one slot past the measured capacity that
#     the priority tab already had (fix-1130 review) goes to the best league of the nominal kept set when no priority tab
#     needs it. It spends credit the order leaves unspent: in the shared-IP replay (live gaps, EPL 54 h away) member lines
#     52.1 -> 91.1, but soccer requests 100 -> 160 and 429s per 5.8 h soccer 14 -> 20, NBA / NFL ingest 22 -> 33 - a cost
#     on the shared IP (owner call), so it is off by default.
# Budget: keeping all five live sources with unstarted lines inside their 300 s needs one soccer request every 36-44 s; the
# limit fitted to this IP's calls (ppsoccer-1119: a bucket of 2, one token per 45 s, for the WHOLE IP; Render's not measured,
# the live 06:26Z own 429 at level 3 agrees) leaves soccer about one per 90 s next to tennis (180 s) and the NBA (300 s) / NFL (600 s) ingest. Full
# coverage at the live 67-110 s run gaps is out of reach for any order; these changes spend the level's own requests on more
# member lines (replay: sports/tests/test_pp_soccer_coverage_r8_1204.py, which also shows full coverage at 45 s runs).
# SCOUT_SOCCER_PP_KEPT_LINES=0: all R8 changes off, the previous order exactly.
def pp_kept_lines_on():
    return pp_keepalive_on() and os.environ.get("SCOUT_SOCCER_PP_KEPT_LINES", "1") != "0"


def pp_best_extra_on():
    """R8 third change, opt-in (SCOUT_SOCCER_PP_BEST_EXTRA=1; default off since the R8 review): it spends credit the order
    leaves unspent, so more soccer requests reach the shared IP (up to the level's own rate)."""
    return pp_kept_lines_on() and os.environ.get("SCOUT_SOCCER_PP_BEST_EXTRA", "0") == "1"


def _std_on(rows):
    """{league id: {offer_id: start}} of the member (standard) lines in composed board rows (tab 82 rows carry no pp_league)."""
    ids = {name: lid for lid, (name, _code) in adapters.PP_SOCCER_LEAGUES.items()}
    out = {}
    for r in rows:
        if r.get("variant") != "standard":
            continue
        lid = 82 if not r.get("pp_league") else ids.get(r.get("pp_league"), r.get("pp_league"))
        out.setdefault(str(lid), {})[r["offer_id"]] = r.get("start")
    return out


def collapse_cause(entry, read_ok, constrained, stopped, backoff_on, excluded, state_lost):
    """The class of a still-unstarted line that left the board from one source this run.
    read_ok: the source was read back WHOLE this run (so an absent offer is a confirmed withdrawal).
    excluded: None for a source the board still composes, else the class of its exclusion ("withdrawn": /leagues lists no
    line on the tab; "unmapped": the tab was renamed or is no longer listed)."""
    if read_ok:
        return "withdrawn"
    if state_lost:
        return "state_lost"
    if entry.get("unconfirmed_at") and entry.get("unconfirmed_at") == entry.get("ok_at"):
        return "partial_response"                  # this tab's latest read was a cut answer (taken whole, not confirmed)
    if excluded:
        return excluded
    err = str(entry.get("error") or "")
    failed_last = (entry.get("error_at") or "") > (entry.get("ok_at") or "")
    if failed_last and err == "empty_listed_tab":
        return "partial_response"
    if (failed_last and err == "HttpError" and entry.get("limited")) or backoff_on or \
            constrained in ("backoff", "cool_off", "retry_after_hold") or stopped in ("http_429", "retry_after_hold",
                                                                                     "recent_429_other_consumer"):
        return "rate_limited"
    if failed_last and err:
        return "read_failed"
    return "not_reread"


def board_watch(watch, now_on, per, now, read_ok, run, excluded, names):
    """Compare this run's member lines per source with the last run's. -> (watch, [events]). Pure (tested)."""
    watch = dict(watch) if isinstance(watch, dict) else {}
    prev = watch.get("on") if isinstance(watch.get("on"), dict) else {}
    counts = dict(watch.get("counts") or {})
    lost_rows = dict(watch.get("rows_lost") or {})
    events = list(watch.get("events") or [])[-COLLAPSE_EVENTS:]
    now_dt = parse_utc(now)
    new = []
    total = {"before": 0, "after": 0, "lost": {}}
    for sid in sorted(set(prev) | set(now_on)):
        before, after = prev.get(sid) or {}, now_on.get(sid) or {}
        if not isinstance(before, dict):
            continue
        lost = {}
        entry = per.get(sid) or {}
        for oid, start in before.items():
            if oid in after:
                continue
            try:
                gone = parse_utc(start) <= now_dt
            except (TypeError, ValueError, AttributeError):
                gone = False
            cls = "started" if gone else collapse_cause(entry, sid in read_ok, run.get("constrained"), run.get("stopped"),
                                                         run.get("backoff_on"), excluded.get(sid), run.get("state_lost"))
            lost[cls] = lost.get(cls, 0) + 1
            lost_rows[cls] = lost_rows.get(cls, 0) + 1
        total["before"] += len(before)
        total["after"] += len(after)
        for k, v in lost.items():
            total["lost"][k] = total["lost"].get(k, 0) + v
        if len(before) >= COLLAPSE_MIN and len(after) <= len(before) * (1 - COLLAPSE_DROP):
            cause = max(lost, key=lambda k: (lost[k], -COLLAPSE_CLASSES.index(k))) if lost else "not_reread"
            new.append({"at": now, "source": sid, "name": names.get(sid, sid), "before": len(before), "after": len(after),
                        "cause": cause, "lost": lost, "last_ok_at": entry.get("ok_at"), "last_error": entry.get("error"),
                        "last_error_at": entry.get("error_at"), "constrained": run.get("constrained"),
                        "stopped": run.get("stopped"), "backoff_until": run.get("backoff_until")})
    if total["before"] >= COLLAPSE_MIN and total["after"] <= total["before"] * (1 - COLLAPSE_DROP):
        lost = total["lost"]
        cause = max(lost, key=lambda k: (lost[k], -COLLAPSE_CLASSES.index(k))) if lost else "not_reread"
        new.append({"at": now, "source": "all", "name": "all PrizePicks soccer", "before": total["before"],
                    "after": total["after"], "cause": cause, "lost": lost, "constrained": run.get("constrained"),
                    "stopped": run.get("stopped"), "backoff_until": run.get("backoff_until")})
    for e in new:
        counts[e["cause"]] = counts.get(e["cause"], 0) + 1
    watch.update(at=now, on=now_on, counts=counts, rows_lost=lost_rows, events=(events + new)[-COLLAPSE_EVENTS:])
    return watch, new


def priority_tabs():
    """PrizePicks soccer tab ids read first after tab 82 (SCOUT_SOCCER_PP_PRIORITY, comma list; default EPL 14). Only
    mapped league tabs count; "" / "0" switches priority off."""
    raw = os.environ.get("SCOUT_SOCCER_PP_PRIORITY", PRIORITY_DEFAULT)
    out = []
    for x in str(raw).split(","):
        x = x.strip()
        if x.isdigit() and int(x) in adapters.PP_SOCCER_LEAGUES and int(x) != 82 and int(x) not in out:
            out.append(int(x))
    return out


def _env_num(name, default):
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return float(default)


def _read_json(path, default):
    try:
        if path.stat().st_size > 8_000_000:
            return default
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _age_s(stamp, now):
    try:
        return (parse_utc(now) - parse_utc(stamp)).total_seconds()
    except (TypeError, ValueError, KeyError, AttributeError):
        return None


def _iso_plus(now, seconds):
    return (parse_utc(now) + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def league_list(body):
    """/leagues -> {id: {name, display_name, count, parent, icon, active}} for every row (the caller decides)."""
    if not isinstance(body, dict) or not isinstance(body.get("data") or [], list):
        raise ValueError("bad_body")
    out = {}
    for x in body.get("data") or []:
        if not isinstance(x, dict):
            continue
        a = x.get("attributes") or {}
        if not isinstance(a, dict):
            continue
        try:
            lid = int(x.get("id"))
        except (TypeError, ValueError):
            continue
        count = a.get("projections_count")
        out[str(lid)] = {"name": a.get("name"), "display_name": a.get("display_name"),
                         "count": count if isinstance(count, int) and not isinstance(count, bool) else None,
                         "parent": a.get("parent_id"), "icon": a.get("icon"), "active": a.get("active")}
    return out


def plan_leagues(listing):
    """-> (mapped tabs to read besides 82, unmapped soccer tabs with lines, renamed tabs). A listed tab is read only
    when its id AND name equal PP_SOCCER_LEAGUES and it lists projections; with no trusted list every mapped tab is.
    An unmapped tab is never read (PrizePicks' "soccer" icon also marks HANDBALL): ops lists it for a person to add."""
    mapped = {k: v for k, v in adapters.PP_SOCCER_LEAGUES.items() if k != 82}
    if not listing:
        return sorted(mapped), [], []
    use, unmapped, renamed = [], [], []
    for sid, row in listing.items():
        lid = int(sid)
        if lid in mapped:
            if row.get("name") != mapped[lid][0]:
                renamed.append({"id": lid, "expected": mapped[lid][0], "listed": row.get("name")})
            elif (row.get("count") or 0) > 0:
                use.append(lid)
        elif (lid != 82 and row.get("icon") == "soccer" and row.get("parent") is None and (row.get("count") or 0) > 0
              and lid not in adapters.PP_SOCCER_NOT_MATCH):
            unmapped.append({"id": lid, "name": row.get("name"), "count": row.get("count")})
    return sorted(use), unmapped, renamed


def quotes_every_s(sport="soccer"):
    """Seconds between soccer quotes runs: SPORTS_JOB_SOCCER_QUOTES_EVERY_S (the scheduler's own override, clamped
    to >= 30 s there too), else 45 with the per-league tabs on and 180 (as at 5036ce4) with them off. Short, frequent
    runs (a few requests each) instead of long ones: the scheduler replay keeps base timing with 6-14 s runs every
    45 s, not with 15-25 s runs every 90 s (logs/ppsoccer_1119/adaptive/replay_sweep_*)."""
    default = 45 if (sport == "soccer" and pp_leagues_on()) else 180
    return max(30.0, _env_num("SPORTS_JOB_" + sport.upper() + "_QUOTES_EVERY_S", default))


def max_level(n_sources):
    """Requests per LEVEL_UNIT_S (90 s) that re-read every source (tab 82 + the tabs with standard lines) every
    REFRESH_TARGET_S s, capped by SCOUT_SOCCER_PP_MAX_LEVEL (default 5; 1 = one request per 90 s, the start level and
    the most conservative setting)."""
    need = math.ceil(max(1, n_sources) * LEVEL_UNIT_S / REFRESH_TARGET_S)
    return max(1, min(need, int(_env_num("SCOUT_SOCCER_PP_MAX_LEVEL", 5))))


def leagues_wait_s(fails):
    """Seconds a failed /leagues read (any failure: 429, 5xx, timeout, bad JSON, empty list) waits before the next
    try: 600, 1200, 2400, then hourly - never a retry every run."""
    if not fails:
        return 0
    return min(LEAGUES_TTL_S, LEAGUES_REFRESH_MIN_S * 2 ** min(10, max(0, int(fails) - 1)))


def _soccer_prizepicks(get_json, directory, started=None, clock=None):
    """Every PrizePicks soccer tab (2026-11-19), with ADAPTIVE coverage driven by real 429s (AIMD).

    PrizePicks limits requests per IP (measured locally: ~1 request every 40-45 s sustained; Render's limit is not
    known) and the IP is shared with tennis and the NBA / NFL lines ingest. So the number of soccer requests per 90 s
    (`level`, paid out over the short 45 s runs as credit) is learned: it starts at 1 (tab 82 every 180 s plus one tab
    in rotation, the review's "82 + 1 tab per 90 s run"), grows by one after GROW_S with
    no 429 on ANY PrizePicks consumer (soccer, tennis, NBA / NFL - expansion_sources.record_429), and halves at once on
    any 429 (the level that drew it is not tried again for CEILING_S). It never exceeds what re-reads every source
    every 180 s (max_level). A Retry-After hold (any consumer) means no request at all until it ends; another
    consumer's 429 in the last COOL_S skips this run. Two own 429s within 15 min back off to one request every 180 s
    (soccer-collapse-1201: to tab 82, or to the priority tab holding more member lines - see backoff_pick),
    for SCOUT_SOCCER_PP_BACKOFF_S (600 s). Requests of one run are SPACE_S apart (and the shared pace applies), and no
    request starts after RUN_BUDGET_S, so a run stays short.

    Rotation is fair: tab 82 whenever it is due (>= REREAD_MIN_S since its last attempt), then the due tabs with
    standard lines (or never read) least-recently-attempted first. By last ATTEMPT, so a failing tab never starves
    the others. Every source's last good rows stay on the board with their OWN observed_at until the 300 s rule hides
    them; below full coverage leagues therefore took turns on the board (on for 300 s, off until their next turn): since
    boardfix-1130 the level keeps keep_capacity() sources on for good and the others wait (SCOUT_SOCCER_PP_KEEPALIVE=0: the
    turns). A failed read never moves or invents a line.
    Per-league rows are standard lines only, and tab 82 wins a projection id listed in two tabs. Every answer is read
    in bounded memory (pp_reader): tab 82 keeps its standard lines plus at most PP_ALT_MAX demon / goblin lines, soonest
    start first. A tab whose read ended the run (killed / timed out mid-read) twice in a row is retried at a growing
    pace, so one answer the job cannot survive never takes the other tabs' turns or the whole board with it.
    The member-facing 'prizepicks' source follows tab 82 alone (a failing league tab only shows in ops).
    -> (rows, the 'prizepicks' source entry, status for ops)."""
    from . import net
    from .expansion_sources import held_until, pace_gap_s, PP_HOST, pp_events_since, pp_429_counts
    from .expansion_history import atomic_json
    t0 = _monotonic()
    every = quotes_every_s()
    state, state_lost = _read_json(directory / PP_STATE, None), None
    if not isinstance(state, dict):
        try:                                       # a state file that is there but cannot be read back: ops must see it
            size = (directory / PP_STATE).stat().st_size
            state_lost = "too_large" if size > 8_000_000 else "unreadable"
        except OSError:
            state_lost = None                      # no file yet: a first run
        state = {}
    for k in ("per", "leagues", "aimd"):
        if not isinstance(state.get(k), dict):
            state[k] = {}
    per, leagues, aimd = state["per"], state["leagues"], state["aimd"]
    for sid in list(per):
        if not isinstance(per[sid], dict):
            per.pop(sid)
    hard_cap = os.environ.get("SCOUT_SOCCER_PP_MAX_CALLS")
    calls, stopped, run_errors, roles = 0, None, {}, {}
    unconfirmed = set()                                # soccer-collapse-1201: tabs whose answer this run was a cut answer
    refresh_ids, refreshed = set(), []                 # R8 review: stale tabs at this run's start / read as refresh only
    constrained, halved = None, None
    now = now_utc()
    # soccer-board-1125: the last run ended INSIDE a tab read (memory cap, timeout, restart): the marker it left names
    # the tab. Counted per tab and cleared by that tab's next read that comes back (good or failed).
    reading = state.pop("reading", None)
    if isinstance(reading, dict) and str(reading.get("lid")) in per:
        dead = per[str(reading.get("lid"))]
        try:
            dead["died"] = max(0, int(dead.get("died") or 0)) + 1
        except (TypeError, ValueError):
            dead["died"] = 1
        dead.update(died_at=reading.get("at"), error="run_ended_mid_read", error_at=now)
    try:
        level = max(1, int(aimd.get("level") or _env_num("SCOUT_SOCCER_PP_START_LEVEL", 1)))
    except (TypeError, ValueError):
        level = 1

    def halve(why, own=False):
        nonlocal level, halved
        if halved:
            return                                     # at most one halving a run
        old = level
        level = max(1, old // 2)
        halved = why
        stamp = now_utc()
        if own and old >= 2:
            # the level SOCCER's own request drew a 429 at is not tried again for CEILING_S. Not for another
            # consumer's 429 (soccer may not have caused it) and not from level 1 (that would freeze coverage).
            aimd.update(ceiling=old, ceiling_until=_iso_plus(stamp, _env_num("SCOUT_SOCCER_PP_CEILING_S", CEILING_S)))
        aimd.update(clean_since=stamp, last_change=stamp, last_halving={"at": stamp, "why": why, "from": old,
                                                                        "to": level},
                    halvings=int(aimd.get("halvings") or 0) + 1)

    # 0. 429s seen by the OTHER PrizePicks consumers since the last run (tennis, NBA / NFL). Soccer's own 429s are
    #    handled where they happen (fetch), so they are never counted twice.
    try:
        cursor = int(aimd.get("cursor") or 0)
    except (TypeError, ValueError):
        cursor = 0
    events = pp_events_since(cursor)
    if events:
        aimd["cursor"] = max(e["id"] for e in events)
    other = [e for e in events if e["consumer"] != "soccer"]
    if other:
        halve("429:" + ",".join(sorted({e["consumer"] for e in other})))
    cool = any(e["at"] > time.time() - COOL_S for e in other)

    def can_call():
        nonlocal stopped
        if stopped:
            return False
        if hard_cap and calls >= max(1, int(_env_num("SCOUT_SOCCER_PP_MAX_CALLS", 1))):
            stopped = "call_cap"
        elif held_until("soccer", PP_URL):
            stopped = "retry_after_hold"
        return not stopped

    def gap():
        return max(pace_gap_s(PP_HOST), _env_num("SCOUT_SOCCER_PP_SPACE_S", SPACE_S)) if calls else 0.0

    def fits():
        """A next request may start only if, after its spacing, the run is still inside RUN_BUDGET_S."""
        return _monotonic() - t0 + gap() <= RUN_BUDGET_S

    def space():
        """SPACE_S between this run's requests (the shared cross-process pace still applies inside get_json)."""
        if gap():
            _sleep(gap())

    def fetch(url, params, **how):
        nonlocal calls, stopped
        calls += 1
        try:
            body = get_json("soccer", url, params=params, timeout=15, tries=1, **how)
        except net.HttpError as e:
            if e.held:
                calls -= 1
                stopped = "retry_after_hold"
                raise
            stopped = "http_429" if e.status == 429 else "request_failed"
            if e.status == 429 and not getattr(e, "held", False):
                state["recent_429"] = [t for t in state.get("recent_429") or []
                                       if 0 <= (_age_s(t, now_utc()) or 10 ** 9) <= 900] + [now_utc()]
                halve("429:soccer", own=True)
            raise
        if not isinstance(body, dict):
            raise ValueError("bad_body")
        return body

    state_dropped = 0

    def persist():
        """Every write of the state file goes through the size guard: a state the next run cannot read back is the
        worst case (it would start from nothing every 45 s)."""
        nonlocal state_dropped
        state_dropped += _state_fit(per)
        atomic_json(directory / PP_STATE, state)

    def read(lid, role):
        entry = per.setdefault(str(lid), {})
        prior = entry.copy()
        entry.pop("rate_retry", None)
        entry["attempt_at"] = now_utc()
        entry.pop("retry_soon", None)                  # spent by this attempt
        roles[lid] = role
        state["aimd"] = dict(aimd, level=level)
        state["reading"] = {"lid": lid, "at": entry["attempt_at"]}
        # persisted BEFORE the request: a run killed mid-read (memory cap / timeout) still moves the rotation on, and
        # the next run knows which tab it died in
        persist()
        alt_max = pp_alt_max() if lid == 82 else 0     # a league tab's rows are standard lines only (below)
        try:
            try:
                body = fetch(PP_URL, {"league_id": lid, "per_page": 1000, "single_stat": "true", "game_mode": "pickem"},
                             reader=pp_reader(alt_max, entry["attempt_at"]))
            finally:
                state.pop("reading", None)             # the read came back (good or failed): the run is alive
            entry.pop("died", None)                    # an answer came back whole: the tab is not what kills runs
            entry.pop("died_at", None)
            observed = now_utc()
            picked = pp_reduce(body, alt_max, entry["attempt_at"])
            listed = ((leagues.get("listing") or {}).get(str(lid)) or {}).get("count")
            if not picked["seen"] and listed:
                # A tab /leagues lists with lines answered empty (the comma-list answer looked exactly like this):
                # a failed read, never "no lines". /leagues is re-read (at most every LEAGUES_REFRESH_MIN_S).
                leagues["refresh"] = True
                raise ValueError("empty_listed_tab")
            found = adapters.prizepicks(body, "soccer", observed, None if lid == 82 else lid)
            from .expansion_images import remember
            remember(body, "soccer", directory)          # v3 card pictures only; never fails the read
            del body
            parsed = len(found)
            if lid != 82:
                found = [r for r in found if r["variant"] == "standard"]
            starts = sorted(r["start"] for r in found if r["variant"] == "standard")
            cut = pp_recover_on() and _cut_answer(entry, found, picked["seen"],
                                                  ((trusted or {}).get(str(lid)) or {}).get("count"), observed)
            entry.pop("limited", None)
            entry.update(ok_at=observed, rows=found, parsed=parsed, kept=len(found), error=None,
                         std=sum(1 for r in found if r.get("variant") == "standard"),
                         first_start=starts[0] if starts else None, seen=picked["seen"],
                         alt_seen=picked["alt_seen"], alt_kept=picked["alt_kept"], fails=0)
            entry.pop("refresh_only_at", None)
            if lid in refresh_ids and not (lid in prio_ids and starts and 0 <= (_age_s(observed, starts[0]) or -1)
                                           <= _env_num("SCOUT_SOCCER_PP_PRIORITY_H", PRIORITY_H) * 3600):
                # R8 review: a stale tab's refresh read only learns its new matchday (first_start, member-line count). Its
                # rows are not carried to the board: no slot holds the tab, so they would be on for one 300 s window and
                # leave as not_reread (a flash). It comes on at its next read as a kept source. Exception: a priority tab
                # kicking off inside PRIORITY_H is kept from the next run on (rank first, or the slot past capacity).
                entry["rows"] = []
                entry["refresh_only_at"] = observed
                refreshed.append(lid)
            if cut:
                # soccer-collapse-1201: a 200 answer far under what this tab had and what /leagues lists is taken whole, as
                # before - lines it leaves out are never kept on the board (withdrawn offers are never kept actionable) and
                # the lines it holds stay fresh. It is "not confirmed", never "withdrawn": the detector classes it
                # partial_response, /leagues is re-read and the tab gets the quick retry, so a cut answer's lines come back
                # on the retry
                entry["unconfirmed_at"] = observed
                unconfirmed.add(lid)
                leagues["refresh"] = True
                if lid == 82 or lid in kept:
                    entry["retry_soon"] = True
            else:
                entry.pop("unconfirmed_at", None)
        except (net.HttpError, ValueError, OSError, KeyError, TypeError, AttributeError) as e:
            if isinstance(e, net.HttpError) and e.held:
                # No request left this worker. Preserve the league's place
                # in rotation and the original observation/error times.
                per[str(lid)] = prior
                roles.pop(lid, None)
                persist()
                return
            entry["error"] = str(e)[:60] if type(e) is ValueError else type(e).__name__
            entry["error_at"] = now_utc()
            run_errors[lid] = entry["error"]
            try:
                entry["fails"] = max(0, int(entry.get("fails") or 0)) + 1
            except (TypeError, ValueError):
                entry["fails"] = 1
            limited = isinstance(e, net.HttpError) and (e.status == 429 or getattr(e, "held", False)
                                                        or getattr(e, "not_before", None))
            entry["limited"] = bool(limited)
            if (lid == 82 and isinstance(e, net.HttpError) and e.status == 429
                    and entry["fails"] == 1 and entry.get("std") and not entry.get("died")):
                if e.not_before and e.not_before > time.time():
                    entry["rate_retry"] = e.not_before
            # soccer-collapse-1201: a kept league tab gets the same one quick retry as tab 82 (never after a rate limit)
            if ((lid == 82 or (pp_recover_on() and lid in kept)) and entry["fails"] == 1 and not limited
                    and not entry.get("died")):
                entry["retry_soon"] = True
        # the read is over: its rows are saved and the marker is gone before anything else can end the run (the quote
        # history's archive pass, the job's own timeout), so only a death INSIDE a read is ever counted against a tab
        state["aimd"] = dict(aimd, level=level)
        persist()

    list_age = _age_s(leagues.get("fetched_at"), now)
    trusted = leagues.get("listing") if list_age is not None and list_age < LEAGUES_MAX_AGE_S else None
    if not isinstance(trusted, dict):
        trusted = None
    use, unmapped, renamed = plan_leagues(trusted)

    def attempt_age(lid):
        return _age_s((per.get(str(lid)) or {}).get("attempt_at"), now)

    def with_lines(lid):
        e = per.get(str(lid)) or {}
        return (e.get("kept") or 0) > 0 or not e.get("ok_at")

    def due(lid, soon=True):
        """soon=False: the back-off / cool-off branches, which ask tab 82 without spending the level's credit - there
        the quick retry never applies, so tab 82 is never asked sooner than its normal pace while a rate limit is on."""
        a = attempt_age(lid)
        if a is None or a < 0:
            return True
        wait = REREAD_MIN_S if lid == 82 or with_lines(lid) else DISCOVERY_S   # DISCOVERY_S: listed, but its last read
        if soon and (lid == 82 or pp_recover_on()) and (per.get(str(lid)) or {}).get("retry_soon"):   # had no standard line
            wait = min(wait, _env_num("SCOUT_SOCCER_PP_RETRY_SOON_S", RETRY_SOON_S))
        try:
            died = max(0, int((per.get(str(lid)) or {}).get("died") or 0))
        except (TypeError, ValueError):
            died = 0
        if died >= 2:                              # its read ended the run twice running: 2x, 4x ... the pace
            wait = max(wait, min(DIED_WAIT_MAX_S, REREAD_MIN_S * 2 ** min(died - 1, 6)))
        return a >= wait

    order_ix = {lid: i for i, lid in enumerate(adapters.PP_SOCCER_LEAGUES)}
    sources_n = 1 + sum(1 for lid in use if with_lines(lid))
    top = max_level(sources_n)
    ceiling_on = (_age_s(aimd.get("ceiling_until"), now) or 0) < 0
    cap = min(top, max(1, int(aimd.get("ceiling") or 1) - 1)) if ceiling_on else top
    level = min(level, top)                        # never more requests than every source needs
    # level = requests per 90 s, paid out per run as credit (time since the last run x level / 90 s), capped at one
    # run's share so a pause (held, skipped, restarted) never turns into a burst
    elapsed = _age_s(aimd.get("credit_at"), now)
    burst = max(1, math.ceil(level * every / LEVEL_UNIT_S))
    if elapsed is None or elapsed < 0:
        elapsed = 10 ** 6                          # first run (or a lost state): a full run's share, tab 82 first
    try:
        credit = float(aimd.get("credit") or 0)
    except (TypeError, ValueError):
        credit = 0.0
    # boardfix-1130: with keep-alive on, the fraction of a request earned past one run's share is carried (never a whole extra
    # request in one run: allowed below stays <= burst; never more than `level` requests per 90 s over time). The live runs come
    # later than every 45 s and the cap threw that fraction away: at level 1 the requests were 97-174 s apart (2026-11-30
    # 20:26-20:41Z) instead of 90, too slow to re-read two sources inside their 300 s.
    # fix-1130 review (the carry banked to burst + 0.999 while nothing was read - back-off, hold, pause, both kept tabs inside
    # their 170 s - and then sent requests in consecutive runs, right after a 429): the fraction is carried only into the run
    # after a normal run (no 429, no hold, no back-off / cool-off) and only across a run gap (elapsed <= 4 x every, never a
    # pause); otherwise the cap is one run's share exactly as before, so nothing banks through a back-off, hold or pause and the
    # first runs after one are the same as without the carry. The spacing below keeps two requests more than one 45 s run apart
    # (CARRY_SPACING_S / level), so a carried fraction never sends requests in consecutive 45 s runs.
    carry_on = pp_credit_carry_on()
    carry = carry_on and aimd.get("steady") is True and 0 < elapsed <= 4 * every
    credit = min(float(burst) + (CARRY_MAX if carry else 0.0), max(0.0, credit) + level * elapsed / LEVEL_UNIT_S)
    # the job's run spacing near its longest (keep_capacity): the second longest of the last RUN_GAPS_N gaps, so one late run
    # never shrinks the kept set on its own (fix-1130 review: a single 110-170 s gap took EPL out of `kept` for 4-10 minutes);
    # a pause (held, restarted) is not a run gap
    gaps = aimd.get("run_gaps") if isinstance(aimd.get("run_gaps"), list) else []
    gaps = [g for g in gaps if isinstance(g, (int, float)) and not isinstance(g, bool) and 0 < g <= 4 * every]
    if 0 < elapsed <= 4 * every:
        gaps.append(round(float(elapsed), 1))
    gaps = gaps[-RUN_GAPS_N:]
    aimd["run_gaps"] = gaps
    run_gap = float(sorted(gaps)[-2]) if len(gaps) >= 2 else float(every)
    run_gap = max(float(every), run_gap)
    aimd["run_gap"] = run_gap
    aimd["credit_at"] = now
    allowed = int(credit + 1e-9)
    since_req = _age_s(aimd.get("req_at"), now)
    spacing = CARRY_SPACING_S / level
    spaced_out = carry_on and allowed > 0 and since_req is not None and 0 <= since_req < spacing
    if spaced_out:
        allowed = 0                                # the carried fraction waits for the next run (never consecutive runs)
    due_tabs = sorted((lid for lid in use if due(lid)),
                      key=lambda lid: ((per.get(str(lid)) or {}).get("attempt_at") or "", order_ix.get(lid, 99)))
    prio = state.get("priority") if isinstance(state.get("priority"), dict) else {}
    try:
        streak = max(0, int(prio.get("streak") or 0))
    except (TypeError, ValueError):
        streak = 0
    max_streak = max(1, int(_env_num("SCOUT_SOCCER_PP_PRIORITY_STREAK", PRIORITY_STREAK)))
    prio_ids = priority_tabs()

    lines_on = pp_kept_lines_on()

    def stale(lid):
        """R8: a known tab (a standard line at its last good read) none of whose rows are on the board, whose last known
        kick-off has passed and whose last attempt is DISCOVERY_S or more ago; `use` holds it, so /leagues still lists it."""
        e = per.get(str(lid)) or {}
        if not lines_on or lid == 82 or lid not in use or not e.get("ok_at") or not (e.get("kept") or 0) > 0:
            return False
        a = attempt_age(lid)
        start_in = _age_s(now, e.get("first_start")) if e.get("first_start") else None
        if a is None or a < DISCOVERY_S or start_in is None or start_in > 0:
            return False
        age = _age_s(e.get("ok_at"), now)
        if age is not None and 0 <= age <= MAX_AGE:
            for r in e.get("rows") or []:
                try:
                    if parse_utc(r["start"]) > parse_utc(now):
                        return False                   # a later match of its last read is still on the board
                except (KeyError, TypeError, ValueError):
                    continue
        return True

    def soon(lid):
        e = per.get(str(lid)) or {}
        if not e.get("ok_at") or stale(lid):
            return True                                # never read / stale: its lines are unknown, read it first
        first = _age_s(now, e.get("first_start")) if e.get("first_start") else None
        return first is not None and 0 <= first <= _env_num("SCOUT_SOCCER_PP_PRIORITY_H", PRIORITY_H) * 3600

    promoted = [lid for lid in prio_ids if lid in due_tabs and with_lines(lid) and soon(lid)]
    others_due = [lid for lid in due_tabs if lid not in promoted and with_lines(lid)]
    if promoted and streak >= max_streak and others_due:
        promoted = []                                  # fairness: this slot goes to the other leagues' rotation
    due_tabs = promoted + [lid for lid in due_tabs if lid not in promoted]
    # the quick retry (retry_soon) only takes a slot a due league tab would have used this run - with fewer due tabs
    # than requests to spend, it would be an extra request, and tab 82 waits for its normal pace instead
    soon82 = due(82) and not due(82, soon=False) and len(due_tabs) >= int(credit + 1e-9)
    picks = ([82] if due(82, soon=False) or soon82 else []) + due_tabs
    # boardfix-1130 keep-alive (owner 2026-11-25 "it keeps removing props off the board"; live 2026-11-30 20:39:57Z: tab 82 went
    # first once due while the EPL rows were 10 s from their 300 s - 42 rows to 1 for a minute, no 429). The level keeps
    # keep_capacity() sources on the board for good: tab 82, then the priority tabs kicking off soon, then the leagues already
    # on the board, then the soonest kick-off. Each request goes to the kept source whose rows leave the board soonest; a league
    # the level cannot keep on is not flashed on for one 300 s window and off again. The level (requests per 90 s), the per-run
    # cap, spacing, back-off / cool-off (one request per 180 s; soccer-collapse-1201: the back-off's goes to backoff_pick()), the
    # 170 s floor (due()) and MAX_AGE are unchanged.
    # SCOUT_SOCCER_PP_KEEPALIVE=0: the order above and the credit cap, exactly as before.
    ka_on, cap_k, kept, order = pp_keepalive_on(), keep_capacity(level, every, run_gap), [], []
    if ka_on:
        now_dt = parse_utc(now)

        def life(lid):
            """Seconds before this source's last good rows leave the board (their own 300 s), None when none is on it now."""
            e = per.get(str(lid)) or {}
            age = _age_s(e.get("ok_at"), now)
            if age is None or not 0 <= age <= MAX_AGE:
                return None
            for r in e.get("rows") or []:
                try:
                    if parse_utc(r["start"]) > now_dt:
                        return MAX_AGE - age
                except (KeyError, TypeError, ValueError):
                    continue
            return None

        def known(lid):
            e = per.get(str(lid)) or {}
            return bool(e.get("ok_at")) and (e.get("kept") or 0) > 0

        def failing(lid):
            e = per.get(str(lid)) or {}
            return (e.get("error_at") or "") > (e.get("ok_at") or "")

        window_s = _env_num("SCOUT_SOCCER_PP_PRIORITY_H", PRIORITY_H) * 3600
        held = set(aimd.get("held") or []) if isinstance(aimd.get("held"), list) else set()   # R8: last run's kept order

        def member_lines(lid):
            """R8 -> (member lines, kicks off inside PRIORITY_H): its unstarted standard rows on the board, else the count
            saved with its last good read while that read's first kick-off is still ahead (0 once it has passed)."""
            e = per.get(str(lid)) or {}
            if life(lid) is not None:
                starts = []
                for r in e.get("rows") or []:
                    try:
                        if r.get("variant") == "standard" and parse_utc(r["start"]) > now_dt:
                            starts.append((parse_utc(r["start"]) - now_dt).total_seconds())
                    except (KeyError, TypeError, ValueError):
                        continue
                return len(starts), bool(starts) and min(starts) <= window_s
            ahead = _age_s(now, e.get("first_start")) if e.get("first_start") else None
            if ahead is None or ahead <= 0:
                return 0, False
            try:
                return max(0, int(e.get("std") or 0)), ahead <= window_s
            except (TypeError, ValueError):
                return 0, ahead <= window_s

        def rank(lid):
            """Kept-slot order: a tab whose last two reads or more failed goes last (it never holds a slot from the others),
            then the priority tabs kicking off soon, the leagues on the board, the soonest kick-off still ahead."""
            e = per.get(str(lid)) or {}
            first = lid in prio_ids and soon(lid)
            try:
                broken = int(e.get("fails") or 0) >= 2 or int(e.get("died") or 0) >= 2
            except (TypeError, ValueError):
                broken = True
            start = e.get("first_start") or "~"
            if start != "~" and (_age_s(now, start) or -1) < 0:
                start = "~"                            # its first kick-off has passed: not a reason to go first
            if lines_on:
                # R8: after the priority tabs, the leagues the last run held that are still on the board (a league read
                # with spare credit never swaps one out), then the leagues kicking off inside PRIORITY_H, those on the board
                # first, the most member lines first, then the soonest kick-off as before
                n, near = member_lines(lid)
                on = life(lid) is not None
                return (1 if broken else 0, 0 if first else 1, prio_ids.index(lid) if first else 0,
                        0 if on and lid in held else 1, 0 if near else 1, 0 if on else 1, -n, start, order_ix.get(lid, 99))
            return (1 if broken else 0, 0 if first else 1, prio_ids.index(lid) if first else 0,
                    0 if life(lid) is not None else 1, start, order_ix.get(lid, 99))
        kept = [82] + sorted((lid for lid in use if known(lid)), key=rank)[:max(0, cap_k - 1)]
        # a priority tab kicking off soon (EPL) that the kept set holds at 45 s runs is read as a kept source even when the
        # measured spacing shrinks the kept set (fix-1130 review: live gaps of 97-110 s put capacity at 1, `kept` = [82],
        # and four never-read leagues' discovery reads went ahead of EPL while its rows ran out - 698 s off on the replayed
        # live gaps). At the nominal spacing nothing changes; other leagues the level cannot keep on are never flashed on.
        nominal = [82] + sorted((lid for lid in use if known(lid)), key=rank)[:max(0, keep_capacity(level, every) - 1)]
        extra = [lid for lid in nominal if lid not in kept and lid in prio_ids and soon(lid) and not failing(lid)]
        if lines_on and not extra and pp_best_extra_on():
            # R8: with no priority tab in it, that one slot goes to the best league of the nominal kept set (live 06:19Z:
            # capacity 1 at 104 s gaps, kept [82]; tab 82 is due every second run, so every other run's request went unspent
            # while five leagues with member lines were dark). It is read only as the priority tab is: in kept order, after
            # the sources whose rows leave sooner; never a stale tab or one without a member line ahead.
            extra = [lid for lid in nominal if lid not in kept and not failing(lid) and not stale(lid)
                     and member_lines(lid)[0] > 0][:1]
        order = kept + extra
        if lines_on:
            aimd["held"] = [lid for lid in order if not stale(lid)]    # a stale tab's refresh read holds no slot
        else:
            aimd.pop("held", None)
        ready = [lid for lid in order if (due(82, soon=False) or soon82 if lid == 82 else due(lid))]
        def urgency(lid):
            """Kept-source read order (fix-1130 review: an off source went first even ahead of tab 82 10 s from its 300 s
            after a late run): first the rows that would leave the board before the next run (one run gap + KEEP_SLACK_S),
            soonest first, with tab 82 or a priority tab kicking off soon that is already off the board at the head; then
            the other kept sources already off the board, in kept order; then the rest, soonest to leave first."""
            left = life(lid)
            if left is None:
                return (0, -1.0, order.index(lid)) if lid == 82 or (lid in prio_ids and soon(lid)) else (1, 0.0, order.index(lid))
            return (0 if left - run_gap - KEEP_SLACK_S <= 0 else 2, left, order.index(lid))
        ready.sort(key=urgency)
        # spare slots: a tab whose lines are not known (never read, no standard line at its last read) or whose latest read
        # failed (so a failure never stands for good); then (fix-1130 review: one late run shrank the capacity, EPL left
        # `kept` and its rows ran out while the credit went unspent) a known league whose rows are still on the board, the
        # soonest to leave first; a known league off the board waits for a kept slot (not flashed on)
        spare = [lid for lid in picks if lid not in order and (not known(lid) or failing(lid) or stale(lid))]
        still_on = sorted((lid for lid in picks if lid not in order and lid not in spare and life(lid) is not None),
                          key=lambda lid: (life(lid), order_ix.get(lid, 99)))
        # a free kept slot is filled: while the kept set is under capacity and the most urgent kept source can wait one more
        # run (its rows stay inside their 300 s), a league tab never read yet goes first, so it can join the kept set
        # (fix-1130 review: at level 2 the fifth slot stayed empty and two leagues were never read)
        new = [lid for lid in spare if not (per.get(str(lid)) or {}).get("ok_at") and not failing(lid)]
        head_life = life(ready[0]) if ready else None
        if new and len(kept) < cap_k and (not ready or (head_life is not None and head_life - run_gap - KEEP_SLACK_S > 0)):
            ready = new[:1] + ready
            spare = [lid for lid in spare if lid != new[0]]
        # a request outside the kept sources never takes the credit a kept source needs: only while every kept source on the
        # board can wait for the next request after this one (90 s / level, plus a run and KEEP_SLACK_S) - fix-1130 review: a
        # discovery read 156 s after tab 82's read left no credit for it before a 97 s run, and its rows ran out
        wait = LEVEL_UNIT_S / level + run_gap + KEEP_SLACK_S
        if any(life(lid) is not None and life(lid) - wait <= 0 for lid in order):
            spare, still_on = [], []
        picks = ready + spare + still_on
        # Only use an otherwise idle credit when the provider supplied
        # a retry time, it has elapsed, and no other league needs a slot.
        # Never bypass backoff, the shared hold, or a second failure.
        retry_at = (per.get("82") or {}).get("rate_retry")
        if (not picks and order == [82] and pp_recover_on()
                and isinstance(retry_at, (float, int)) and time.time() >= retry_at
                and (attempt_age(82) or 0) >= COOL_S):
            picks = [82]
    backoff_left = -(_age_s(state.get("backoff_until"), now) or 0)

    def failing_now(lid):
        e = per.get(str(lid)) or {}
        return (e.get("error_at") or "") > (e.get("ok_at") or "")

    def backoff_pick():
        """soccer-collapse-1201: the back-off's one request (as before: never sooner than REREAD_MIN_S after the last one) goes
        to the kept source whose last good read holds the most member (standard, not started) lines: tab 82, or a priority
        tab kicking off soon that is known and not failing. Tab 82 on a tie - exactly the previous back-off then. One request
        per REREAD_MIN_S cannot keep two sources inside their 300 s; this keeps the larger one on instead of the smaller."""
        if not (pp_recover_on() and ka_on):
            return 82 if due(82, soon=False) else None
        slow = _age_s(aimd.get("slow_at"), now)
        if slow is not None and 0 <= slow < REREAD_MIN_S:
            return None
        now_dt = parse_utc(now)

        def member(lid):
            """Member lines at the source's last good read (the state keeps rows only inside their 300 s, so the count
            saved with the read is used when they have left), 0 once its first kick-off has passed with no rows left."""
            e = per.get(str(lid)) or {}
            n = 0
            for r in e.get("rows") or []:
                try:
                    n += r.get("variant") == "standard" and parse_utc(r["start"]) > now_dt
                except (KeyError, TypeError, ValueError):
                    continue
            if n:
                return n
            try:
                return int(e.get("std") or 0) if (_age_s(now, e.get("first_start")) or -1) > 0 else 0   # seconds to kick-off
            except (TypeError, ValueError):
                return 0

        def healthy(lid):
            """Not a broken tab: its reads did not end the run twice, and its failures are not two or more that were not rate
            limits (a 429 is the shared IP's limit, not the tab's fault - the back-off itself paces it)."""
            e = per.get(str(lid)) or {}
            try:
                return int(e.get("died") or 0) < 2 and (int(e.get("fails") or 0) < 2 or bool(e.get("limited")))
            except (TypeError, ValueError):
                return False
        # a candidate whose latest read failed gets one back-off try, and only when that failure was a rate limit (the 429 that
        # started the back-off is the shared IP's, not the tab's); a tab failing otherwise, or failing again, is not tried
        tries = state.get("backoff_tries") if isinstance(state.get("backoff_tries"), dict) else {}

        def once(lid):
            e = per.get(str(lid)) or {}
            if not failing(lid):
                return True
            last = _age_s(tries.get(str(lid)), now)
            # not while tab 82's own latest read failed too: then tab 82 (whose rows are leaving) is asked first, as before
            return (bool(e.get("limited")) and not failing(82)
                    and (last is None or not 0 <= last < BACKOFF_TRY_S))
        others = [lid for lid in order if lid != 82 and lid in prio_ids and soon(lid) and known(lid) and healthy(lid)
                  and once(lid)]
        # the slot opens exactly when the previous back-off would have read (tab 82 due, at its own pace), and slow_at holds
        # the next one REREAD_MIN_S away, so the request count and pace are those of the previous back-off
        if not due(82, soon=False):
            return None
        return max([82] + others, key=lambda lid: (member(lid), lid == 82))

    refresh_ids = {lid for lid in use if stale(lid)}  # R8 review: taken before any read moves attempt_at

    # 1. coverage requests
    steady = False                                 # a normal run: no back-off / cool-off / hold / 429 (the next run may carry)
    if backoff_left > 0:
        pick = backoff_pick()
        if pick is not None and can_call():
            aimd["slow_at"] = now
            if pick != 82 and failing_now(pick):
                # one try per BACKOFF_TRY_S for a tab whose latest read failed (across back-off episodes: a tab that keeps
                # failing costs tab 82 one slot per 30 min at most)
                tries = state.get("backoff_tries") if isinstance(state.get("backoff_tries"), dict) else {}
                state["backoff_tries"] = {k: v for k, v in tries.items()
                                          if 0 <= (_age_s(v, now) or 10 ** 9) < BACKOFF_TRY_S} | {str(pick): now}
            read(pick, "coverage")
        stopped = stopped or "backoff"
        constrained = "backoff"
    elif cool:
        # another consumer's recent 429: like a back-off, tab 82 is still read when due (its pre-tab 180 s rate, so the
        # base board never goes dark); Retry-After holds still apply via can_call(); the other tabs wait
        if due(82, soon=False) and can_call():
            read(82, "coverage")
        stopped = stopped or "recent_429_other_consumer"
        constrained = "cool_off"
    elif not can_call():
        constrained = stopped                      # held (Retry-After): no request at all this run
    else:
        for lid in picks[:allowed]:
            if not fits():
                constrained = "run_budget"
                break
            space()
            if not can_call():
                constrained = stopped
                break
            read(lid, "coverage")
            if stopped:
                break
        steady = not stopped
        if not picks:
            roles["coverage"] = "recently_read"
        elif spaced_out:
            roles["coverage"] = "spacing"          # the last request was under CARRY_SPACING_S / level ago: next run
        elif not allowed:
            roles["coverage"] = "credit"           # level x 45 s / 90 s < 1: this run's request comes next run
    spent = sum(1 for k, r in roles.items() if k != "coverage" and r == "coverage")
    credit -= spent
    aimd["credit"] = round(max(0.0, credit), 4)
    aimd["steady"] = steady                        # the next run may carry (above): never after a held, back-off or 429 run
    if spent:
        aimd["req_at"] = now
    for k, r in roles.items():                         # read order: a priority read extends the streak, any other
        if k in ("coverage", 82) or r != "coverage":   # league tab read ends it
            continue
        streak = streak + 1 if k in prio_ids else 0
    state["priority"] = {"streak": streak}
    # 2. housekeeping, only after clean requests: the hourly league list (a failed read backs off, never every run)
    forced = leagues.get("refresh") and (list_age is None or list_age >= LEAGUES_REFRESH_MIN_S)
    try:
        fails = max(0, int(leagues.get("fails") or 0))
    except (TypeError, ValueError):
        fails = 0
    err_age = _age_s(leagues.get("error_at"), now)
    list_due = ((list_age is None or list_age >= LEAGUES_TTL_S or forced)
                and (not fails or err_age is None or err_age < 0 or err_age >= leagues_wait_s(fails)))
    if list_due and not stopped and backoff_left <= 0 and not cool and fits():
        space()
        if can_call():
            roles["leagues"] = "housekeeping"
            try:
                listing = league_list(fetch(PP_LEAGUES_URL, None))
                if not listing:
                    raise ValueError("empty league list")
                leagues.update(listing=listing, fetched_at=now_utc(), refresh=False, error=None, fails=0)
            except (net.HttpError, ValueError, OSError, KeyError, TypeError, AttributeError) as e:
                if isinstance(e, net.HttpError) and e.held:
                    roles.pop("leagues", None)
                else:
                    leagues["error"] = type(e).__name__
                    leagues["error_at"] = now_utc()
                    leagues["fails"] = fails + 1
    if len(state.get("recent_429") or []) >= 2 and stopped == "http_429":
        state["backoff_until"] = _iso_plus(now_utc(), _env_num("SCOUT_SOCCER_PP_BACKOFF_S", 600))
        state["recent_429"] = []

    # 3. AIMD: grow by one after GROW_S of clean, unconstrained runs at the full level (a hold, a back-off, a cool-off
    #    or a cut run restarts the clock, so waiting out a hold never counts as "no 429s")
    now = now_utc()
    if halved or constrained:
        aimd["clean_since"] = now
    elif stopped == "request_failed" or run_errors or not any(
            r == "coverage" for k, r in roles.items() if k != "coverage"):
        pass                                       # growth only on a run with good reads and no failed request
                                                   # (5xx, timeout, 403, bad answer); one broken tab never blocks
                                                   # it for good, a full outage never grows the level
    elif level < cap:
        clean = _age_s(aimd.get("clean_since"), now)
        if clean is None or clean < 0:
            aimd["clean_since"] = now
        elif clean >= _env_num("SCOUT_SOCCER_PP_GROW_S", GROW_S):
            level += 1
            aimd.update(clean_since=now, last_change=now, last_growth=now)
    aimd["level"] = level

    # Compose: tab 82 first (it wins a shared projection id), then every tab in table order. Only rows still inside
    # the board's own age rule and not started are carried; observed_at is never re-stamped.
    rows, seen, counts = [], set(), {}
    for lid in adapters.PP_SOCCER_LEAGUES:
        if lid != 82 and lid not in use:
            continue
        n = 0
        for r in (per.get(str(lid)) or {}).get("rows") or []:
            age = _age_s(r.get("observed_at"), now)
            if age is None or not 0 <= age <= MAX_AGE or parse_utc(r["start"]) <= parse_utc(now):
                continue
            if r["offer_id"] in seen:
                continue
            seen.add(r["offer_id"])
            rows.append(r)
            n += 1
        counts[lid] = n
    for sid in list(per):                      # the state file only holds what can still be carried
        if not sid.isdigit() or int(sid) not in adapters.PP_SOCCER_LEAGUES:
            per.pop(sid)
            continue
        per[sid]["rows"] = [r for r in per[sid].get("rows") or []
                            if _age_s(r.get("observed_at"), now) is not None
                            and 0 <= _age_s(r.get("observed_at"), now) <= MAX_AGE]
    state["aimd"] = aimd
    persist()

    # soccer-collapse-1201: the board's member lines per source against the last run, any sharp drop logged with its cause
    composed = {"82"} | {str(lid) for lid in use}
    renamed_ids = {str(r.get("id")) for r in renamed if isinstance(r, dict)}
    excluded = {}
    for sid in adapters.PP_SOCCER_LEAGUES:
        sid = str(sid)
        if sid in composed:
            continue
        count = ((trusted or {}).get(sid) or {}).get("count")
        excluded[sid] = "withdrawn" if (sid not in renamed_ids and trusted is not None and sid in trusted
                                        and not count) else "unmapped"
    names = {str(lid): name for lid, (name, _c) in adapters.PP_SOCCER_LEAGUES.items()}
    read_ok = {str(k) for k, r in roles.items() if isinstance(k, int) and r == "coverage" and k not in run_errors
               and k not in unconfirmed}
    watch_path = directory / PP_WATCH
    watch, drops = board_watch(_read_json(watch_path, {}), _std_on(rows), per, now, read_ok,
                               {"constrained": constrained, "stopped": stopped, "backoff_on": backoff_left > 0,
                                "backoff_until": state.get("backoff_until"), "state_lost": state_lost},
                               excluded, names)
    try:
        atomic_json(watch_path, watch)
    except OSError:
        pass                                       # the detector never fails the quotes run
    for e in drops:
        sys.stderr.write("soccer-pp board drop: " + json.dumps(e, separators=(",", ":")) + "\n")

    # Member-facing source: the one 'prizepicks' key. The member page hides EVERY PrizePicks soccer line while it is
    # not ok, so (soccer-board-1125) it is ok whenever the board holds lines that are still inside their own 300 s:
    # tab 82 read OK within MAX_AGE (before: MAX_AGE - every, which hid 45 s of valid lines), or any league tab with
    # rows on the board (before: tab 82 alone - one missed tab-82 read hid the fresh league lines too). A line is
    # still shown only inside ITS OWN 300 s at every layer; nothing is re-stamped. Tab 82's own state is `tab82` in
    # the ops status below. checked_at = the OLDEST good read among the sources with rows on the board (the soccer
    # page re-stamps rows with it on an 'unchanged' answer, so it must never look fresher than any row it covers).
    e82 = per.get("82") or {}
    ok82 = e82.get("ok_at")
    on_board = [(per.get(str(lid)) or {}).get("ok_at") for lid, n in counts.items() if n]
    on_board = [x for x in on_board if x]
    checked = min(on_board) if on_board else (ok82 or now)
    fresh82 = bool(ok82 and _age_s(ok82, now) is not None and 0 <= _age_s(ok82, now) <= MAX_AGE)
    error82 = None if fresh82 else (run_errors.get(82) or e82.get("error") or "not_read_recently")
    if fresh82 or any(n for lid, n in counts.items() if lid != 82):
        source = {"ok": True, "checked_at": checked, "offers": len(rows)}
    else:
        source = {"ok": False, "checked_at": checked if on_board else (ok82 or now), "error": error82,
                  "offers": len(rows)}
    listing = leagues.get("listing") or {}
    grow_left = None
    if level < cap and not (halved or constrained or run_errors):
        c = _age_s(aimd.get("clean_since"), now)
        grow_left = max(0, round(_env_num("SCOUT_SOCCER_PP_GROW_S", GROW_S) - (c or 0)))
    status = {"at": now, "mode": "leagues", "calls": calls, "every_s": every, "stopped": stopped,
              "gap_s": pace_gap_s(PP_HOST), "space_s": max(pace_gap_s(PP_HOST), _env_num("SCOUT_SOCCER_PP_SPACE_S",
                                                                                             SPACE_S)),
              "coverage": {"level": level, "unit_s": LEVEL_UNIT_S, "max_level": top, "cap": cap,
                           "sources_with_lines": sources_n, "credit": aimd.get("credit"),
                           "full": level >= top, "constrained": constrained, "halved_this_run": halved,
                           "ceiling": aimd.get("ceiling") if (halved or ceiling_on) else None,
                           "ceiling_until": aimd.get("ceiling_until") if (halved or ceiling_on) else None,
                           "clean_since": aimd.get("clean_since"), "grow_in_s": grow_left,
                           "last_growth": aimd.get("last_growth"), "last_halving": aimd.get("last_halving"),
                           "halvings": aimd.get("halvings") or 0},
              "keepalive": {"on": ka_on, "capacity": cap_k, "kept": kept, "priority_held": [l for l in order if l not in kept] if ka_on else [], "run_gap_s": run_gap,
                            "refresh_only": refreshed,
                            "credit_carry": pp_credit_carry_on()},
              "priority": {"tabs": prio_ids, "streak": streak, "max_streak": max_streak,
                           "window_h": _env_num("SCOUT_SOCCER_PP_PRIORITY_H", PRIORITY_H),
                           "promoted_this_run": promoted},
              "pp_429": pp_429_counts(),
              "covered": [lid for lid in counts if counts[lid]], "not_covered": [
                  lid for lid in use if not counts.get(lid) and (per.get(str(lid)) or {}).get("kept", 0) > 0],
              "source": source, "tab82": {"fresh": fresh82, "error": error82, "retry_soon": bool(e82.get("retry_soon")),
                                          "fails": e82.get("fails") or 0},
              "state_lost": state_lost, "backoff_until": state.get("backoff_until"),
              "recent_429": state.get("recent_429") or [],
              "league_list": {"fetched_at": leagues.get("fetched_at"), "trusted": trusted is not None,
                              "error": leagues.get("error"), "error_at": leagues.get("error_at"),
                              "fails": leagues.get("fails") or 0,
                              "next_try_after_error_s": leagues_wait_s(leagues.get("fails") or 0) or None},
              "leagues": [], "unmapped_with_lines": unmapped, "renamed": renamed,
              "alt_max": pp_alt_max(), "state_rows_dropped": state_dropped,
              "collapse": {"min_lines": COLLAPSE_MIN, "drop": COLLAPSE_DROP, "recover": pp_recover_on(),
                           "counts": watch.get("counts") or {}, "rows_lost": watch.get("rows_lost") or {},
                           "events": (watch.get("events") or [])[-10:], "this_run": drops}}
    for lid, (name, code) in adapters.PP_SOCCER_LEAGUES.items():
        e = per.get(str(lid)) or {}
        ok_age = _age_s(e.get("ok_at"), now)
        status["leagues"].append({
            "id": lid, "name": name, "competition": code, "listed": (listing.get(str(lid)) or {}).get("count"),
            "priority": lid in prio_ids,
            "fetched": lid == 82 or lid in use, "covered": bool(counts.get(lid)),
            "ok": bool(ok_age is not None and 0 <= ok_age <= MAX_AGE and not (
                e.get("error_at") and (e.get("error_at") or "") > (e.get("ok_at") or ""))),
            "read_this_run": roles.get(lid), "last_ok_at": e.get("ok_at"),
            "refresh_age_s": round(ok_age) if ok_age is not None else None,
            "last_attempt_at": e.get("attempt_at"), "last_error": e.get("error"),
            "last_error_at": e.get("error_at"), "parsed": e.get("parsed"),
            "kept": e.get("kept"), "first_start": e.get("first_start"), "on_board": counts.get(lid, 0),
            "seen": e.get("seen"), "alt_seen": e.get("alt_seen"), "alt_kept": e.get("alt_kept"),
            "died": e.get("died") or 0, "died_at": e.get("died_at")})
    atomic_json(directory / PP_STATUS, status)
    return rows, source, status


def _soccer_odds(get_json, directory):
    """Book markets keep their own 180 s cadence while soccer quotes run every 90 s: between reads the last rows and
    source entries are carried with their own observed / checked times (the 300 s rule still applies to the rows)."""
    from .expansion_odds import collect as collect_odds
    path = directory / "odds-carry.json"
    saved = _read_json(path, {})
    now = now_utc()
    age = _age_s(saved.get("at"), now) if isinstance(saved, dict) else None
    if age is not None and 0 <= age < ODDS_EVERY_S:
        rows = [r for r in saved.get("rows") or []
                if _age_s(r.get("observed_at"), now) is not None and 0 <= _age_s(r.get("observed_at"), now) <= MAX_AGE]
        return rows, saved.get("sources") or {}
    odds, sources = collect_odds("soccer", lambda url, **kw: get_json("soccer", url, **kw), directory)
    from .expansion_history import atomic_json
    atomic_json(path, {"at": now, "rows": odds, "sources": sources})
    return odds, sources


def pp_soccer_status():
    """Admin ops (GET only): the soccer quotes job's own per-league status file, or None."""
    if not enabled("soccer"):
        return None
    status = _read_json(root("soccer") / PP_STATUS, None)
    if not isinstance(status, dict):
        return None
    status["kill_switch_off"] = not pp_leagues_on()
    status["age_s"] = _age_s(status.get("at"), now_utc())
    return status


def _carry(sport, platform, seen, now=None):
    """soccer-grades-1120 (fault injection: one 429 / outage on the tennis PrizePicks or Underdog read emptied that
    source's rows from the board for the whole run, 253 -> 0 tennis offers): the previous board's rows of a source
    whose read failed are carried, unchanged (observed_at is never re-stamped), while they are inside the board's own
    MAX_AGE and not started - exactly what _prepared() would still show. Past MAX_AGE they drop as before (stale lines
    are hidden, never shown as fresh). Nothing changes when every read succeeds."""
    now = now or now_utc()
    try:
        path = root(sport) / "board.json"
        if path.stat().st_size > board_limit(sport):
            return []
        prev = read_board(path)
    except (OSError, ValueError):
        return []
    out = []
    for r in prev.get("offers") or []:
        try:
            if r.get("sport") != sport or r.get("platform") != platform or (r["platform"], r["offer_id"]) in seen:
                continue
            age = _age_s(r.get("observed_at"), now)
            if age is None or not 0 <= age <= MAX_AGE or parse_utc(r["start"]) <= parse_utc(now):
                continue
        except (KeyError, TypeError, ValueError):
            continue
        out.append(r)
    return out


def soccer_underdog_on():
    """bc-1212 (owner 2026-12-12 "we should have all lines for all sports"): Underdog soccer (sport_id FIFA) is read with the
    soccer quotes, default ON. Before, OFF until SCOUT_SOCCER_UNDERDOG=1 (2026-11-18: parked for an owner preview of the board
    size; board.json's fit() now keeps every sport under its read limit). Rollback SCOUT_SOCCER_UNDERDOG=0."""
    return os.environ.get("SCOUT_SOCCER_UNDERDOG", "1").strip() != "0"


def _shared_pp(sport):
    """Consume a complete, fresh slate with the original check time. A single
    exact league mismatch or a broken cache returns control to the backed-off
    targeted collector, which can carry only still-valid rows.
    """
    from . import pp_slate, expansion_ladder
    from .expansion_images import remember
    from .expansion_history import atomic_json
    if not pp_slate.enabled() or (sport=="soccer" and not pp_leagues_on()):
        return None
    directory=root(sport)
    tabs=adapters.PP_SOCCER_LEAGUES if sport=="soccer" else {5:("TENNIS",None)}
    try:
        with pp_slate.Current() as snap:
            at=snap.observed
            preserve = None
            path=directory/"board.json"
            if path.is_file() and path.stat().st_size<=board_limit(sport):
                previous=_read_json(path,{})
                old=((previous.get("sources") or {}).get("prizepicks") or {}) if isinstance(previous,dict) else {}
                if old.get("ok") and old.get("checked_at") and parse_utc(old["checked_at"])>parse_utc(at):
                    return None
                if old.get("ok") and old.get("combined") and not old.get("carried"):
                    preserve = old.get("checked_at")
                del previous
            directory.mkdir(parents=True,exist_ok=True)
            rows,seen,status=[],set(),[]
            ladder = expansion_ladder.Capture(sport, at) if expansion_ladder.enabled() else None
            for lid,(name,code) in tabs.items():
                body=snap.league(lid)
                names=[v["attributes"]["name"] for v in body["included"]
                       if v["type"]=="league" and str(v["id"])==str(lid)]
                if body["data"] and names!=[name]:
                    return None
                if ladder is not None:
                    try:
                        ladder.add(body, lid)
                    except (OSError, TypeError, ValueError, KeyError, AttributeError, IndexError, OverflowError):
                        ladder = None  # a failed research pass cannot affect quote collection
                picked=pp_reduce(body,pp_alt_max() if lid==82 else 10**9 if lid==5 else 0,at)
                found=adapters.prizepicks(body,sport,at,None if lid in (82,5) else lid)
                remember(body,sport,directory)
                del body
                count=0
                for row in found:
                    if row["offer_id"] in seen or (lid not in (82,5) and row["variant"]!="standard"):
                        continue
                    seen.add(row["offer_id"])
                    rows.append(row)
                    count+=1
                status.append(dict(id=lid,name=name,competition=code,listed=picked["seen"],ok=True,
                    fetched=True,read_this_run="combined",covered=bool(count),last_ok_at=at,last_attempt_at=at,
                    refresh_age_s=_age_s(at,now_utc()),parsed=len(found),kept=count,on_board=count,
                    seen=picked["seen"],alt_seen=picked["alt_seen"],alt_kept=picked["alt_kept"]))
            source=dict(ok=True,checked_at=at,offers=len(rows),received=sum(x["seen"] for x in status),combined=True)
            if sport == "soccer" and expansion_ladder.enabled():
                source["ladder"] = dict(state="unread", at=at)
            if ladder is not None:
                try:
                    receipt = ladder.save(directory, preserve=preserve)
                    if receipt and sport == "soccer":
                        source["ladder"] = receipt
                except (OSError, TypeError, ValueError):
                    pass
            if sport=="soccer":
                doc=dict(at=at,mode="combined",calls=0,every_s=pp_slate.REFRESH,source=source,leagues=status,
                         coverage={"full":True,"sources_with_lines":sum(x["covered"] for x in status)})
                try:
                    atomic_json(directory/PP_STATUS,doc)
                except OSError:
                    pass
            return rows,source
    except Exception:
        return None


def collect(sport):
    from . import net
    from .expansion_sources import get_json
    rows, sources = [], {}
    private_terms = None
    ud_portraits = None
    pp = lambda league: (PP_URL, {"league_id": league, "per_page": 1000, "single_stat": "true", "game_mode": "pickem"})
    leagues_path = sport == "soccer" and pp_leagues_on()
    shared = _shared_pp(sport)
    if shared is not None:
        found, sources["prizepicks"] = shared
        rows.extend(found)
        jobs = []
    elif leagues_path:
        directory = root(sport)
        directory.mkdir(parents=True, exist_ok=True)
        found, sources["prizepicks"], _ = _soccer_prizepicks(get_json, directory)
        rows.extend(found)
        jobs = []      # SCOUT_SOCCER_PP_MLS is retired on this path: MLS (league 6) is one of the per-league tabs
    else:
        # (source, provider, request): one serial request each, through the shared Retry-After holds.
        jobs = [("prizepicks", "prizepicks", pp(82 if sport == "soccer" else 5))]
    if sport == "soccer" and not pp_leagues_on() and os.environ.get("SCOUT_SOCCER_PP_MLS") == "1":
        # MLS is its own PrizePicks league. Off by default: a third PrizePicks call in the same few seconds as the
        # soccer and tennis calls drew HTTP 429 locally (2026-11-18), and a failed source drops its rows that run.
        jobs.append(("prizepicks_mls", "prizepicks", pp(6)))
    if sport == "tennis":
        jobs.append(("underdog", "underdog", ("https://api.underdogfantasy.com/v1/over_under_lines", {"sport_id": "TENNIS"})))
    if sport == "soccer" and soccer_underdog_on():
        # Always filtered by sport_id: the unfiltered answer is ~26 MB.
        jobs.append(("underdog", "underdog", ("https://api.underdogfantasy.com/v1/over_under_lines", {"sport_id": "FIFA"})))
    seen = {(r["platform"], r["offer_id"]) for r in rows}
    for source, provider, (url, params) in jobs:
        try:
            if provider == "prizepicks":
                asked = now_utc()
                bound = pp_alt_max() if sport == "soccer" else 10 ** 9      # tennis answers are never bounded
                body = get_json(sport, url, params=params, timeout=25, tries=1, reader=pp_reader(bound, asked))
                picked = pp_reduce(body, bound, asked)
            else:
                body = get_json(sport, url, params=params, timeout=25, tries=1)
                # bc-1212 report-only: how many lines the provider listed (beside 'offers', what the adapter kept)
                received = len(body.get("over_under_lines") or []) if isinstance(body, dict) else 0
            observed = now_utc()
            if provider == "prizepicks":
                found = adapters.prizepicks(body, sport, observed)
                from .expansion_images import remember
                remember(body, sport, root(sport))      # v3 card pictures only; never fails the read
            else:
                found = adapters.underdog(body, observed) if sport == "tennis" else adapters.underdog_soccer(body, observed)
                from .expansion_images import remember
                if sport == "soccer":
                    ud_portraits = {}
                    remember(body, sport, root(sport), offers=found, report=ud_portraits)
                else:
                    remember(body, sport, root(sport))
                if sport == "tennis" and os.getenv("SCOUT_TENNIS_BO3_RECONCILE", "1") == "1":
                    try:
                        from . import tennis_bo3_terms_1215
                        private_terms = tennis_bo3_terms_1215.prepare(body, found, observed)
                    except Exception:
                        private_terms = None  # private proof must never affect the board read
            del body
            if source == "prizepicks_mls":
                found = [r for r in found if r["variant"] == "standard"]   # members see standard lines only
            found = [r for r in found if (r["platform"], r["offer_id"]) not in seen]   # one projection id once
            seen.update((r["platform"], r["offer_id"]) for r in found)
            rows.extend(found)
            sources[source] = {"ok": True, "checked_at": observed, "offers": len(found),
                               # bc-1212 report-only: what the provider listed in this answer (PrizePicks: projections in
                               # the league's body; Underdog: lines for the sport), so "the book offers none" and "the
                               # adapter kept none" are told apart in ops. No request, no row and no member field changes.
                               "received": picked.get("seen", 0) if provider == "prizepicks" else received}
            if provider == "prizepicks" and picked.get("alt_kept", 0) < picked.get("alt_seen", 0):
                sources[source].update(seen=picked["seen"], alt_seen=picked["alt_seen"], alt_kept=picked["alt_kept"])
        except (net.HttpError, ValueError, OSError) as e:
            sources[source] = {"ok": False, "checked_at": now_utc(), "error": type(e).__name__}
            if source in ("prizepicks", "underdog"):
                carried = _carry(sport, provider, seen)
                if carried:
                    seen.update((r["platform"], r["offer_id"]) for r in carried)
                    rows.extend(carried)
                    sources[source]["carried"] = len(carried)
    from .expansion_odds import collect as collect_odds
    directory=root(sport);directory.mkdir(parents=True,exist_ok=True)
    if leagues_path:
        odds, odds_sources = _soccer_odds(get_json, directory)
    else:
        odds, odds_sources=collect_odds(sport,lambda url,**kw:get_json(sport,url,**kw),directory)
    sources.update(odds_sources)
    snapshot = save(sport, rows, sources, now_utc(), game_odds=odds, ud_portraits=ud_portraits)
    if private_terms is not None:
        try:
            tennis_bo3_terms_1215.save(directory, private_terms)
        except Exception:
            pass  # the optional comparison will skip a missing or stale proof
    return snapshot


def board(req):
    from . import web
    sport = req.query.get("sport", "soccer")
    if sport not in SPORTS:
        return 400, {"error": "sport must be soccer or tennis"}
    if not enabled(sport):
        return 404, {"error": "not_found"}
    path = root(sport) / "board.json"
    try:
        data = _prepared(path, None, None, sport)
        version = data['version']
        if req.query.get('version') != version:
            return 200, data
        with _snapshot_guard():
            # audit-1215 #44: an entry evicted since _prepared returned fails closed (full board, no shortcut)
            restamp = next((v.get('restamp', True) for v in _PREPARED.values() if v['data'] is data), False)
        if restamp:
            # The soccer page (web/sports/expansion.js) DOES use this shortcut: it keeps
            # its rows and re-stamps each one's observed_at with its source's checked_at
            # (and hides a row 300 s after that stamp). That is only right when every
            # row of a source was seen at one time. Since 2026-11-19 the PrizePicks
            # soccer tabs carry each tab's last good rows with their own observed_at,
            # so a snapshot holding rows from several reads (restamp False) always
            # gets the full board instead. Started/removed/changed offers change the
            # version and force a full replacement too.
            # (workspace_expansion asks with research=1 and never sends a version.)
            return 200, {k:data[k] for k in ('sport','built_at','sources','version')} | {'unchanged':True}
        return 200, data
    except web.Busy:
        return 503, {"error": "sports_busy"}
    except (OSError, ValueError, KeyError, TypeError):
        return 503, {"error": "board_not_ready", "sport": sport}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("sport", choices=SPORTS)
    args = p.parse_args()
    if not enabled(args.sport):
        raise SystemExit("sport collector disabled")
    result = collect(args.sport)
    print(json.dumps({"sport": args.sport, "offers": len(result["offers"]), "sources": result["sources"]}))
    if not any(s["ok"] for s in result["sources"].values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
