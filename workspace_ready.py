"""speed-1222 (SCOUT_BOARD_READY, default on; "0" = every read as before): the NBA / NFL board answer, kept ready.

The board snapshot is already served while one background build replaces it (server.shared, STALE_BOARDS). What came after it was not:
the period listings, the held-line copy, the price-only comparison rows, the hash and the compression were made on the request that
asked first after every new board, and everyone else waited for that request. Here the finished answer (bytes, ETag, brotli copy) is
kept as well: a reader gets it at once and ONE background pass per sport makes the next one through exactly the same functions.

A kept answer is served only while all of these hold, else the reader takes the path of before and waits:
  - the board under it is no older than the snapshot layer itself would serve (BOARD_TTL + the 60 s stale window; a slip check refuses a
    board at 120 s);
  - no deadline inside it has passed: a listing's stop, an exchange quote's expiry, the price-age hold, a comparison row's expiry;
  - the self-audit holds are the same generation, no switch changed and no price source was withdrawn since it was made.
Nothing is computed differently and nothing is added per request: two small comparisons and one dict read.

warm_forever: a sport a member asked for within ASKED_S keeps its answer (and its picture list) made in the background, so the first
open after a quiet minute does not pay for the whole build. Both sports count as asked for at a start, so the first member after a
release does not wait either. No read for a sport nobody opened."""
import contextvars
import os
import threading
import time

SPORTS = ("nba", "nfl")
FRESH_S = 15.0           # an answer older than this is served and made again behind it (5 s kept one of the two processors busy, Dec 23)
ASKED_S = 1800           # how long after the last ask a sport stays warm
WARM_AGE_S = 45.0        # the warm pass makes an answer again at this age (the snapshot may be served until 80 s)
WARM_EVERY_S = 10.0
PRICES_S = 45.0          # an answer whose price sources published again is served no longer than this (attach's own refresh window)
WAIT_NEW_S = 15.0        # a pass waits at most this long for the running board build
FAIL_S = 5.0
_READY, _RUNNING, _ASKED, _FAILED = {}, {}, {}, {}
_GUARD = threading.Lock()
_KEEP = {s: threading.Lock() for s in SPORTS}    # one hash + compression per new answer, however many readers made it at once
STATS = {"served": 0, "inline": 0, "refreshed": 0, "same": 0, "errors": 0, "last_s": None}


def on():
    return os.environ.get("SCOUT_BOARD_READY", "1").strip().lower() not in ("0", "false", "off", "no")


def warm_on():
    """SCOUT_BOARD_READY_WARM=0: no background pass for a quiet board (the first open after a quiet minute waits, as before)."""
    return on() and os.environ.get("SCOUT_BOARD_READY_WARM", "1").strip().lower() not in ("0", "false", "off", "no")


def reset():
    with _GUARD:
        for d in (_READY, _RUNNING, _ASKED, _FAILED):
            d.clear()


def _sources(sport, now):
    """(everything that must be equal, the price sources that have prices, their publications). A newer publication of the same source is
    an ordinary refresh (PRICES_S); a source that is gone (withdrawn, expired, switched off) is not."""
    import self_audit
    import supplemental_quotes as sq
    import units_all
    switches, pickem, secondary, member, sleeper = sq._inputs(sport, now)
    env = tuple(os.environ.get(k) for k in ("SCOUT_RESEARCH_1220", "SCOUT_PRICE_COMPARISON", "SCOUT_PERIOD_LISTINGS", "SCOUT_MARKET_COLUMN",
                                            "SCOUT_GRADE_EVERY"))
    have = {x[0] for x in pickem or ()} | ({"secondary"} if secondary else set()) | ({"sleeper"} if sleeper else set())
    return (switches, member, env, units_all.key(), self_audit.enabled(), self_audit._STATE["gen"]), have, (pickem, secondary, sleeper)


def _usable(srv, sport, e, now):
    import workspace_sports as ws
    snap = ws._SNAP.get(sport) or {}
    if snap.get("body") is None or snap["gen"] < e["gen"] or now >= e["until"] or now < e["at"]:
        return False
    if now - e["snap_at"] >= ws.BOARD_TTL + (srv._board_stale(("ws_sports",)) or 0):
        return False
    same, have, prices = _sources(sport, now)
    return same == e["same"] and e["have"] <= have and (now - e["at"] < PRICES_S or prices == e["prices"])


def answer(srv, sport, make):
    """-> {"body", "etag", "br"} to send ("br" None = not made here), or None = there is no board."""
    now = time.time()
    _ASKED[sport] = now
    _cards(srv, sport)
    e = _READY.get(sport)
    if e is None or not _usable(srv, sport, e, now):
        STATS["inline"] += 1
        src = _sources(sport, now)
        body, snap, listing = make(srv, sport)
        if body is None:
            return None
        return keep(srv, sport, body, snap, listing, src) or {"body": body, "etag": None, "br": None}
    if now - e["at"] >= FRESH_S and now >= _FAILED.get(sport, 0):
        _start(srv, sport, make)
    STATS["served"] += 1
    return e


def _cards(srv, sport):
    """ready-1223: whoever opens a board opens a card next, so its Lines block is made ready with it (card_books, own switch and own
    thread: neither the board's answer nor the next pass waits for it)."""
    try:
        import card_books
        card_books.prepare(srv, sport, card_books.WARM_S)
    except Exception:                                               # noqa: BLE001 - the card makes it itself, as before
        pass


def keep(srv, sport, body, snap, listing, src):
    """Store a finished answer with the deadlines of what is inside it. Same bytes = the same object, ETag and compressed copy."""
    import grade_every
    import supplemental_quotes as sq
    now = time.time()
    if not isinstance(body, bytes) or not snap or not snap.get("at"):
        return None
    due = snap.get("price_due")                         # already passed: a board kept through a failed read, served as before
    ends = [x for x in (snap.get("exchange_due"), due if due and due > now else None, (listing or {}).get("stop")) if x is not None]
    cur = sq.CACHE.get(sport)
    if cur and cur[5] is grade_every.origin(sport, body):        # the price-only rows' own deadline, also where their grades were added
        ends.append(cur[6])
    elif b'"novig_rows":' in body[-sq.MAX_BYTES:] or b'"comparison_rows":' in body[-sq.MAX_BYTES:]:
        return None                                     # rows whose deadline is no longer known: never kept
    until = min(ends, default=float("inf"))
    same, have, prices = src
    with _KEEP[sport]:
        old = _READY.get(sport)
        if old and (old["body"] is body or old["body"] == body):
            body, etag, br = old["body"], old["etag"], old["br"]
            STATS["same"] += 1
        else:
            etag, br = srv.compress_br(body, "application/json")
        e = {"body": body, "etag": etag, "br": br, "at": now, "snap_at": snap["at"], "gen": snap["gen"], "until": until, "same": same,
             "have": have, "prices": prices}
        if old is None or (old["gen"], old["at"]) <= (e["gen"], now):   # a slower pass never replaces a newer board
            _READY[sport] = e
    try:                                                # board-instant 1222: the small first page is cut from these same bytes
        import board_first
        board_first.note(srv, sport, body, snap, src, until)
        __import__("live_lines").note(sport, body, etag)      # live-1223: what changed since the last one, for the pages that hold it
    except Exception:                                   # noqa: BLE001 - never the board's problem
        STATS["errors"] += 1
    return e


def _start(srv, sport, make):
    with _GUARD:
        if sport in _RUNNING:
            return False
        _RUNNING[sport] = token = object()
    try:
        ctx = contextvars.copy_context()
        threading.Thread(target=ctx.run, args=(_run, srv, sport, make, token), name="board-ready", daemon=True).start()
    except BaseException:                               # no thread under load: the kept answer stands, the next reader tries again
        with _GUARD:
            _RUNNING.pop(sport, None)
        return False
    return True


def _run(srv, sport, make, token):
    try:
        refresh(srv, sport, make)
    finally:
        with _GUARD:
            if _RUNNING.get(sport) is token:
                _RUNNING.pop(sport, None)


def refresh(srv, sport, make):
    """One pass: the current board (a build that is due is waited for here, not by a member), then the answer. A failure keeps the
    last answer until its own limits end (transient-failure rule)."""
    import workspace_sports as ws
    t0 = time.time()
    try:
        snap = ws.snapshot(srv, sport)
        seen = snap["at"] if snap else 0                            # a number: an unchanged board's own dict gets its new time in place
        if snap and time.time() - seen >= ws.BOARD_TTL:             # served stale: its replacement is being built
            stop = time.time() + WAIT_NEW_S
            while time.time() < stop and ws._SNAP[sport]["at"] <= seen:
                time.sleep(0.05)
        src = _sources(sport, time.time())                    # read before the build: a change meanwhile is a mismatch later
        body, snap, listing = make(srv, sport)
        if body is None:
            raise ValueError("no board")
        keep(srv, sport, body, snap, listing, src)
        STATS["refreshed"] += 1
        STATS["last_s"] = round(time.time() - t0, 2)
        return True
    except Exception:                                               # noqa: BLE001
        STATS["errors"] += 1
        _FAILED[sport] = time.time() + FAIL_S
        return False


def warm_once(srv, make, now=None):
    now = time.time() if now is None else now
    done = []
    for sport in SPORTS:
        e = _READY.get(sport)
        if now - _ASKED.get(sport, -ASKED_S) >= ASKED_S or (e and now - e["at"] < WARM_AGE_S):
            continue
        with _GUARD:
            if sport in _RUNNING:
                continue
            _RUNNING[sport] = token = object()
        _run(srv, sport, make, token)
        try:
            import img_index
            img_index.index(srv, sport, wait=True)
        except Exception:                                           # noqa: BLE001 - pictures are optional
            pass
        done.append(sport)
    for sport in done:                                              # after every board: a card is opened from one
        _cards(srv, sport)
    return done


def warm_forever(srv, make, sleep=time.sleep):
    if warm_on():
        for sport in SPORTS:
            _ASKED.setdefault(sport, time.time())
    pause = 1.0                                         # a start: made at once, not after the first full pause
    while True:
        sleep(pause)
        pause = WARM_EVERY_S
        if warm_on():
            try:
                warm_once(srv, make)
            except Exception:                                       # noqa: BLE001 - the next pass tries again
                STATS["errors"] += 1
