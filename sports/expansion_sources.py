"""Persist provider Retry-After across the separate new-sport job processes.

Only transport cooldowns are shared; no player, result, quote or model data.
"""
import os
import sqlite3
import time
from contextlib import closing
from urllib.parse import urlsplit

from . import net

PP_HOST = 'partner-api.prizepicks.com'


def pace_gap_s(host):
    """Minimum seconds between two requests to `host` from ANY new-sport job process (soccer and tennis quotes).
    PrizePicks only (2026-11-19, per-league soccer tabs): SCOUT_PP_GAP_S, default 3; 0 turns it off. Off as well
    when the soccer per-league tabs are switched off (SCOUT_SOCCER_PP_LEAGUES=0): requests exactly as at 5036ce4."""
    if host != PP_HOST or os.environ.get('SCOUT_SOCCER_PP_LEAGUES', '1') == '0':
        return 0.0
    try:
        return max(0.0, float(os.environ.get('SCOUT_PP_GAP_S', '3')))
    except ValueError:
        return 3.0


def _path(sport):
    from .expansion_board import root
    path = root(sport).parent / 'request-holds.db'
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def held_until(sport, url):
    """Epoch seconds of a shared Retry-After hold still in force on url's host, else None. No request, no wait."""
    host = urlsplit(url).hostname
    try:
        with sqlite3.connect(_path(sport), timeout=3) as con:
            con.execute('CREATE TABLE IF NOT EXISTS holds (host TEXT PRIMARY KEY, until REAL NOT NULL)')
            row = con.execute('SELECT until FROM holds WHERE host=?', (host,)).fetchone()
    except sqlite3.Error:
        return None
    until = max(row[0] if row else 0.0, net.holds().get(host, 0.0))
    return until if until > time.time() else None


def _adaptive_gap(con, host, base, now):
    """Only actual HTTP rejections count. Relax automatically after a clean window."""
    if (host != PP_HOST or not base or not _events_on() or
            os.environ.get("SCOUT_PP_ADAPTIVE_PACING", "1") == "0"):
        return base
    _events_table(con)
    hits = con.execute("SELECT COALESCE(SUM(n),0) FROM pp_events WHERE at>? AND at<=?",
                       (now - 600, now)).fetchone()[0]
    return max(base, 20 if hits >= 4 else 12 if hits >= 2 else 0)


def _pace(con, host, *, adaptive=False, wait_limit=0):
    """Reserve the next send slot for host across processes (same idea as net._wait, but shared through the holds
    db): read the last reserved slot, take max(now, last + gap), store it, then sleep until it."""
    gap = pace_gap_s(host)
    if not gap:
        return
    con.execute('CREATE TABLE IF NOT EXISTS pace (host TEXT PRIMARY KEY, at REAL NOT NULL)')
    con.execute('BEGIN IMMEDIATE')
    row = con.execute('SELECT at FROM pace WHERE host=?', (host,)).fetchone()
    now = time.time()
    base = gap
    if adaptive:
        gap = _adaptive_gap(con, host, base, now)
    # A longer reservation can survive the switch back to normal spacing.
    horizon = max(4 * gap, 90) if adaptive else 4 * gap
    last = row[0] if row and row[0] <= now + horizon else None     # a slot far ahead = a clock jump: start afresh
    at = max(now, last + gap) if last is not None else now
    if adaptive and gap > base and at - now > max(6.0, min(wait_limit, 22.0)):
        # A short collector defers to its own scheduler. Leave no phantom
        # reservation behind and do not register an HTTP 429 for this wait.
        con.execute("COMMIT")
        return at
    con.execute('INSERT INTO pace(host,at) VALUES(?,?) ON CONFLICT(host) DO UPDATE SET at=excluded.at', (host, at))
    con.execute('COMMIT')
    if at > now:
        time.sleep(at - now)


EVENTS_KEEP_S = 2 * 86400


def _events_on():
    """The 429 log only exists for the soccer per-league AIMD (its only reader): soccer on, kill switch off."""
    return os.environ.get('SCOUT_SOCCER_ENABLED') == '1' and os.environ.get('SCOUT_SOCCER_PP_LEAGUES', '1') != '0'


def _events_table(con):
    con.execute('CREATE TABLE IF NOT EXISTS holds (host TEXT PRIMARY KEY, until REAL NOT NULL)')
    con.execute('CREATE TABLE IF NOT EXISTS pp_events (id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, '
                'consumer TEXT NOT NULL, n INTEGER NOT NULL, until REAL)')


def record_429(consumer, n=1):
    """A PrizePicks consumer (soccer / tennis quotes, NBA / NFL lines ingest) got `n` HTTP 429 answers: log it, and
    copy this process's PrizePicks Retry-After hold (if any) into the shared holds so the soccer and tennis jobs honour
    it. Never raises, never waits more than ~1 s, never sends a request; a no-op unless the soccer AIMD is on."""
    if not _events_on() or n <= 0:
        return False
    try:
        until = net.holds().get(PP_HOST)
        with closing(sqlite3.connect(_path('soccer'), timeout=1)) as con, con:
            _events_table(con)
            con.execute('INSERT INTO pp_events(at, consumer, n, until) VALUES (?,?,?,?)',
                        (time.time(), str(consumer)[:20], int(n), until))
            if until:
                con.execute('INSERT INTO holds(host,until) VALUES(?,?) ON CONFLICT(host) DO UPDATE SET '
                            'until=max(holds.until,excluded.until)', (PP_HOST, until))
        return True
    except Exception:                                   # noqa: BLE001 - reporting never breaks a caller
        return False


def pp_events_since(cursor):
    """-> [{id, at (epoch), consumer, n, until}] logged after row id `cursor` (oldest first; at most 500). Prunes rows
    older than two days. [] when the log is off or unreadable."""
    if not _events_on():
        return []
    try:
        with closing(sqlite3.connect(_path('soccer'), timeout=1)) as con, con:
            _events_table(con)
            con.execute('DELETE FROM pp_events WHERE at < ?', (time.time() - EVENTS_KEEP_S,))
            rows = con.execute('SELECT id, at, consumer, n, until FROM pp_events WHERE id > ? ORDER BY id LIMIT 500',
                               (int(cursor),)).fetchall()
    except (sqlite3.Error, OSError, ValueError, TypeError):
        return []
    return [{'id': r[0], 'at': r[1], 'consumer': r[2], 'n': r[3], 'until': r[4]} for r in rows]


def pp_429_counts():
    """Ops: PrizePicks 429 answers per consumer in the last hour / day, and the latest one (UTC)."""
    if not _events_on():
        return {}
    try:
        with closing(sqlite3.connect(_path('soccer'), timeout=1)) as con, con:
            _events_table(con)
            now = time.time()
            rows = con.execute('SELECT consumer, SUM(CASE WHEN at >= ? THEN n ELSE 0 END), SUM(n), MAX(at) '
                               'FROM pp_events WHERE at >= ? GROUP BY consumer', (now - 3600, now - 86400)).fetchall()
    except (sqlite3.Error, OSError):
        return {}
    return {c: {'last_1h': int(h or 0), 'last_24h': int(d or 0),
                'last_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(t)) if t else None} for c, h, d, t in rows}


def _held(sport, url, send):
    path = _path(sport)
    host = urlsplit(url).hostname
    if host == PP_HOST and sport in ('soccer', 'tennis'):
        # These are short scheduled jobs. Defer a hold to the next cycle
        # instead of sleeping through the remaining board build budget.
        return pp_consumer_read(sport, url, send, budget=[0.0])
    before = net.count_429(urlsplit(url).netloc) if host == PP_HOST else 0
    with sqlite3.connect(path, timeout=3) as con:
        con.execute('CREATE TABLE IF NOT EXISTS holds (host TEXT PRIMARY KEY, until REAL NOT NULL)')
        row = con.execute('SELECT until FROM holds WHERE host=?', (host,)).fetchone()
        if row:
            net.hold(host, row[0])
    if pace_gap_s(host):
        try:                                    # fails open: a locked / broken holds db never stops the request
            con = sqlite3.connect(path, timeout=10, isolation_level=None)
            try:
                _pace(con, host)
            finally:
                con.close()
        except sqlite3.Error:
            pass
    try:
        return send()
    finally:
        try:                                    # audit-1215 #56: bookkeeping never replaces the request's answer
            with sqlite3.connect(path, timeout=3) as con:
                for name, until in net.holds().items():
                    con.execute('INSERT INTO holds(host,until) VALUES(?,?) ON CONFLICT(host) DO UPDATE SET until=max(holds.until,excluded.until)',
                                (name, until))
        except (sqlite3.Error, OSError):
            pass
        if host == PP_HOST:
            record_429(sport, net.count_429(urlsplit(url).netloc) - before)


MAX_JSON_BYTES = 32_000_000    # sg-stability: the largest answers seen are ~7 MB (Underdog FIFA) and ~2.3 MB (ESPN
                               # soccer scoreboard, a busy Saturday): an answer over this fails cleanly as ValueError


def get_json(sport, url, max_bytes=MAX_JSON_BYTES, reader=None, **kwargs):
    """reader (soccer-board-1125): the answer is NOT held whole - `reader(chunks)` is given the body's byte chunks as they
    arrive and its return value is the answer (get_json_stream). Without it: the whole body, at most max_bytes."""
    if sport in ('soccer', 'tennis') and urlsplit(url).hostname == PP_HOST:
        from .lines import PP_HEADERS
        kwargs.setdefault('headers', PP_HEADERS)
    if reader is not None:
        return get_json_stream(sport, url, reader, **kwargs)
    return _held(sport, url, lambda: net.get_json(url, max_bytes=max_bytes, **kwargs))


STREAM_MAX_BYTES = 256_000_000  # soccer-board-1125: a streamed answer is never held whole, so its limit is about time,
                                # not memory (18.7 MB parses in ~0.4 s); over it the read fails cleanly as ValueError


def get_json_stream(sport, url, reader, max_bytes=STREAM_MAX_BYTES, **kwargs):
    """One large answer in bounded memory, through the same shared holds / pacing / 429 record as get_json:
    -> reader(chunks), where chunks are the decoded body's byte chunks as they arrive (never the whole body). The reader
    parses them itself (sports/jsonstream). A cut, malformed or over-limit answer raises ValueError, a connection that
    drops mid-body net.HttpError - never a partial answer."""
    import requests

    def send():
        r = net.get_stream(url, **kwargs)
        try:
            def chunks():
                n = 0
                for chunk in r.iter_content(65536):
                    n += len(chunk)
                    if n > max_bytes:
                        raise ValueError('response too large')
                    yield chunk
            return reader(chunks())
        except requests.RequestException as e:      # the connection dropped mid-body: a failed request, as in net.get
            raise net.HttpError(None, url, str(e)[:300])
        finally:
            r.close()
    return _held(sport, url, send)


def get_page(sport, url, extract, max_bytes=6_000_000, **kwargs):
    """R7 fm-pages-1204: a public HTML page through the same shared holds -> extract(html). Only the extracted slice is
    returned (the page text is dropped here); an answer over max_bytes fails as ValueError, never a partial page."""
    def send():
        try:
            r = net.get(url, max_bytes=max_bytes, headers={'Accept': 'text/html'}, **kwargs)
        except ValueError as e:                      # net.get's 'response too large' (the only ValueError it raises)
            raise net.PageError(url, 'too-large') from e
        return extract(r.content.decode('utf-8', errors='replace'))
    return _held(sport, url, send)


def get_text(sport, url, max_bytes=2_000_000, **kwargs):
    """A text file (CSV) through the same shared holds; refuses an answer over max_bytes."""
    def send():
        r = net.get(url, **kwargs)
        if len(r.content) > max_bytes:
            raise ValueError('response too large')
        return r.content.decode('utf-8-sig', errors='replace')
    return _held(sport, url, send)


COOL_S = 60                     # lines-holds-1204: a PrizePicks 429 with NO Retry-After (any consumer, any process)
                                # pauses the NBA / NFL read this long - the soccer job's COOL_S for another consumer


def _pp_shared_until(path, host):
    """Epoch seconds before which a PrizePicks read must not send to `host`, from the shared store, else 0.0:
    the shared Retry-After hold (copied into this process's net hold too) and, for PrizePicks with the 429 log on,
    the latest 429 logged WITHOUT a Retry-After by any consumer (soccer, tennis, nba_nfl - another ingest process
    included) + COOL_S. A 429 that carried a Retry-After is governed by its hold only. Fails open: a missing / locked /
    broken store = no hold. The connection is closed before the caller sleeps."""
    if path is None:
        return 0.0
    until = 0.0
    try:
        with closing(sqlite3.connect(path, timeout=3)) as con, con:
            con.execute('CREATE TABLE IF NOT EXISTS holds (host TEXT PRIMARY KEY, until REAL NOT NULL)')
            row = con.execute('SELECT until FROM holds WHERE host=?', (host,)).fetchone()
            if row and row[0]:
                net.hold(host, row[0])
                until = float(row[0])
            if host == PP_HOST and _events_on():
                _events_table(con)
                last = con.execute('SELECT MAX(at) FROM pp_events WHERE at > ? AND until IS NULL',
                                   (time.time() - COOL_S,)).fetchone()
                if last and last[0]:
                    until = max(until, float(last[0]) + COOL_S)
    except (sqlite3.Error, OSError, TypeError, ValueError):
        return 0.0
    return until


def pp_consumer_read(consumer, url, send, budget=None, not_before=0.0):
    """lines-holds-1204 (R9): one PrizePicks request of a consumer OUTSIDE the expansion jobs (the NBA / NFL lines ingest)
    through the same shared request holds and cross-process pacing as soccer and tennis, recorded under `consumer`.
    Order: the shared hold / 429 pause (and the caller's own `not_before`) is checked first: one still in force is
    WAITED OUT when it fits budget[0] (seconds left for this read's waits; default net.MAX_SLEEP_S, as net._request and
    the soccer / tennis _held), else the read fails at once with HttpError(held=True): no request, no pace slot, no 429
    event. Then the shared 3 s pace, then the hold is read AGAIN (one written while this read waited for its slot is
    honoured the same way), then send(). This process's PrizePicks hold (a Retry-After the answer set) is copied to the
    shared holds right after the send, and the 429s it drew are logged under `consumer`. Nothing is written to the
    shared holds except a real Retry-After, so the soccer / tennis jobs behave exactly as before.
    Fails open: a missing / locked / broken holds db never stops or changes the request, and never raises anything but
    what send() raises (or held for a hold actually read). Only the PrizePicks host's hold is shared."""
    host = urlsplit(url).hostname
    budget = budget if budget is not None else [net.MAX_SLEEP_S]
    try:
        path = _path('soccer')                  # the one shared holds db (record_429 / pp_events live here too)
    except (OSError, ValueError):
        path = None
    for _ in range(3):                          # bounded: hold -> pace -> hold again (a hold that keeps appearing)
        for _ in range(3):
            until = max(_pp_shared_until(path, host), net.holds().get(host, 0.0), float(not_before or 0.0))
            remaining = until - time.time()
            if remaining <= 0:
                break
            if remaining > budget[0]:
                raise net.HttpError(429, url, '', not_before=until, held=True)
            time.sleep(remaining + 0.05)        # in full, plus a margin: never send a moment early
            budget[0] -= remaining + 0.05
        else:
            raise net.HttpError(429, url, '', not_before=until, held=True)
        if path is None or not pace_gap_s(host):
            break
        try:
            con = sqlite3.connect(path, timeout=10, isolation_level=None)
            try:
                deferred = _pace(con, host, adaptive=True, wait_limit=budget[0])
                if deferred is not None:
                    raise net.HttpError(429, url, "", not_before=deferred, held=True)
            finally:
                con.close()
        except (sqlite3.Error, OSError):
            break
        until = max(_pp_shared_until(path, host), net.holds().get(host, 0.0))
        if until <= time.time():
            break
    else:
        raise net.HttpError(429, url, '', not_before=until, held=True)
    before = net.count_429(urlsplit(url).netloc)
    try:
        return send()
    finally:
        mine = net.holds().get(host)
        if path is not None and mine:
            try:
                with closing(sqlite3.connect(path, timeout=3)) as con, con:
                    con.execute('CREATE TABLE IF NOT EXISTS holds (host TEXT PRIMARY KEY, until REAL NOT NULL)')
                    con.execute('INSERT INTO holds(host,until) VALUES(?,?) ON CONFLICT(host) DO UPDATE SET '
                                'until=max(holds.until,excluded.until)', (host, mine))
            except (sqlite3.Error, OSError):
                pass
        if host == PP_HOST:
            try:
                record_429(consumer, net.count_429(urlsplit(url).netloc) - before)
            except Exception:                   # noqa: BLE001 - reporting never replaces the answer or its exception
                pass
