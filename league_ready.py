"""boards-1223 (SCOUT_LEAGUES_READY, default on; "0" = every read as before): the finished board answer of every league beside NBA / NFL,
kept ready the way workspace_ready keeps those two.

What is kept per league: the compressed answer, its ETag and a few numbers. No text, no records, no old board (a body under 1 KB, which
does not travel compressed, is the one exception). All leagues together stay under MAX_BYTES and leave after ASKED_S without a reader.

When a kept answer may be served, else the reader waits for a new one:
  - the board under it is no older than the board layer itself serves: 80 s (20 s + the 60 s stale window), CS2 and LoL LIVE_S;
  - no price row inside it has ended, no hold or switch changed, no price source was withdrawn (workspace_ready's own comparison).
A price that ended moments ago follows workspace_ready's own rule (SCOUT_BOARD_GRACE): that answer is still served for at most 45 s
while the next one is made, never after a hold or a switch changed and never past the age of the sports service's document.
For NHL an expired comparison leaves at once. At most one compressed copy of the surviving rows shares the same memory budget.
Readers of one league share one build. Scheduled league reads can use one spare assembly beside workspace_ready.ONE
when measured headroom permits. A confirmed unchanged board needs only its own lock.

Who counts as a reader: a league's own board read keeps that league ready. Opening the app (/me) or any board keeps the leagues of the
sports service ready too, so the first tap on a league does not pay for its whole build. CS2 and LoL change every few seconds and stay
ready only for their own readers. A pass reads our own sports service and memory; it never asks an app or a sportsbook: a CS2 feed that
is due is left to the board loop, and Dota (whose build may read a provider) is not in here at all."""
import contextvars
from contextlib import contextmanager, nullcontext
import gzip
import os
import threading
import time

import background_turn
import league_cut
import membudget
import workspace_ready as wr

LEAGUES = ("cfb", "soccer", "cbb", "nhl", "wnba", "mlb", "valorant", "cod", "tennis")     # the biggest first
LIVE = ("cs2", "lol")
SPORTS = LEAGUES + LIVE
BOARD_S, WARM_S = 80.0, 45.0        # served until its board is this old; made again behind the readers from this age
FRESH_S = 15.0                      # a read of an answer older than this asks for the next one
LIVE_S, LIVE_FRESH_S = 20.0, 5.0    # CS2 and LoL (their boards are built every 5 s while somebody reads them)
ASKED_S = 1800.0
MAX_BYTES = 60 * 1024 * 1024
UNKNOWN_S = 2.0                     # rows whose end is not known here (their build ran beside this one): again after this long
WAIT_NEW_S = 15.0
FAIL_S = 2.0
_YIELDED = set()             # at most one short wait before this league gets a full renewal turn
_YIELD_LEAGUE = object()     # local contention, not a process-wide memory refusal
_READY, _ASKED, _FAILED, _LATER, _DUE = {}, {}, {}, {}, set()      # _FAILED: when a reader's build failed; _LATER: the worker's pause
WAITED = {}                         # why a reader had to wait for a board -> how often (admin page)
_USED = [0.0]
_GUARD, _WAKE = threading.Lock(), threading.Event()
_LOCKS = {s: threading.Lock() for s in SPORTS}
_SPARE = threading.Lock()  # at most one extra league assembly alongside NBA/NFL, never a second of the same league
_EXTRA_ROOM_MB = 350 + 650  # the normal reservation and headroom for the largest foreground read
_RUNS = {}                          # first pass or a demanded replacement, one event per sport
STATS = {"served": 0, "late": 0, "inline": 0, "refreshed": 0, "unchanged": 0, "dropped": 0, "errors": 0, "last_s": None}


def on():
    return os.environ.get("SCOUT_LEAGUES_READY", "1").strip().lower() not in ("0", "false", "off", "no")


def warm_on():
    """SCOUT_LEAGUES_READY_WARM=0: nothing is made behind the readers (the first open after 80 quiet seconds waits)."""
    return on() and os.environ.get("SCOUT_LEAGUES_READY_WARM", "1").strip().lower() not in ("0", "false", "off", "no")


def follow_pub_on(sport="nhl"):
    """G1 (SCOUT_NHL_FOLLOW_PUB_0101, default on; "0" = age-only behavior of before):
    remake the prepared hockey board at once when a newer sports publication exists,
    triggered by the existing SNAP_TTL (20 s) shared read while somebody is reading."""
    return (sport == "nhl" and on()
            and os.environ.get("SCOUT_NHL_FOLLOW_PUB_0101", "1").strip().lower() not in ("0", "false", "off", "no"))


def restart_boards_on():
    """G8 (SCOUT_RESTART_BOARDS_0101, default on; "0" = prior behavior): during a sports service
    restart/outage, keep serving the last prepared board strictly inside its existing deadlines
    while the warmer retries in the background instead of stalling readers into 503."""
    return on() and os.environ.get("SCOUT_RESTART_BOARDS_0101", "1").strip().lower() not in ("0", "false", "off", "no")


def _pub_changed(e, snap):
    """True when `snap` carries a newer NHL publication than prepared answer `e`."""
    if not e or not snap or snap.get("body") is None or snap.get("at", 0) < e["snap_at"]:
        return False
    # Same bytes under a newer time stamp are no new board: the unchanged path renews its clocks.
    return snap.get("hold_rev", 0) != e.get("hold_rev", 0) or hash(snap["body"]) != e["src"]


def reset():
    try:
        import boot_boards
        boot_boards.reset()
    except Exception:
        pass
    with _GUARD:
        for d in (_READY, _ASKED, _FAILED, _LATER, _DUE, _YIELDED, WAITED):
            d.clear()
        _USED[0] = 0.0
        _WAKE.clear()


def used(now=None):
    """The app was opened or a board was read: the worker starts at once when it was quiet."""
    now = time.time() if now is None else now
    quiet, _USED[0] = now - _USED[0] > WARM_S, now
    if quiet and warm_on():
        _WAKE.set()


def _limits(sport):
    return (LIVE_S, LIVE_FRESH_S, LIVE_S / 2) if sport in LIVE else (BOARD_S, FRESH_S, WARM_S)


def _number(generation):
    """A price publication as numbers (its time and its length), so a kept answer never holds the prices themselves."""
    if not generation:
        return None
    if isinstance(generation[0], tuple) or generation[0] is None:                # (the board's own rows, the panel beside it)
        return tuple(_number(g) for g in generation)
    return generation[0], len(generation[1])


def _sources(sport, now):
    import novig_quotes
    same, have, (pickem, secondary, sleeper) = wr._sources(sport, now)
    novig = novig_quotes.snapshot(sport, now)
    return same, have, (tuple((b, at, len(rows)) for b, at, rows in pickem or ()), _number(secondary), sleeper,
                        (novig["at"], len(novig["quotes"])) if novig else None)


def _slot(sport):
    """The board layer's current snapshot of a league, read without asking for a new one."""
    import workspace_api as api
    got = api._SNAP if sport == "cs2" else api._adapter(sport)._SNAP
    return got if sport in LIVE else got.get(sport)


def _why_not(sport, e, now):
    """None while the kept answer may be served, else why a reader waits for a new one (the words of workspace_ready.SOFT)."""
    if e is None:
        return "none yet"
    snap = _slot(sport)
    if not snap or snap.get("body") is None or snap["at"] < e["snap_at"] or now < e["at"]:
        return "board replaced"
    if snap.get("hold_rev", 0) != e.get("hold_rev", 0) or e.get("nhl_retired"):
        return "switch or hold changed"
    if now >= e["hard"]:
        return "document too old"
    if e.get("quote_only") and not snap.get("quote_only"):
        return "research ready"                       # Another reader already recovered the full board.
    if now >= e["until"] or now - e["snap_at"] >= _limits(sport)[0]:
        return "price or list ended" if now >= e["until"] else "board too old"
    same, have, prices = _sources(sport, now)
    if same != e["same"]:
        return "switch or hold changed"
    if not e["have"] <= have:
        return "price source gone"
    price_at = e.get("price_at", e["at"]) if follow_pub_on(sport) else e["at"]
    if now - price_at >= wr.PRICES_S and prices != e["prices"]:
        return "newer prices"
    # The browser asks again after 20 seconds. Only that first demand can
    # renew a price-only answer early. Never schedule another background job.
    if e.get("retry_research") and now - e["at"] >= 20:
        import workspace_expansion
        if workspace_expansion.research_due(sport, snap, now):
            return "research retry"
    return None


def _late_ok(sport, e, why, now):
    """workspace_ready's rule, while there is a worker to make the next one. CS2 and LoL never on a board older than LIVE_S."""
    return bool(why and e and warm_on() and wr._late_ok(e, why, now) and (sport not in LIVE or now - e["snap_at"] < LIVE_S)
                and _sources(sport, now)[0] == e["same"])


def answer(srv, sport, make):
    """-> the kept answer (send() sends it), or None = there is no board. make(srv, sport) -> (body, snapshot).
    cut-1231: where that would be "board_starting" or no board at all, the finished answer without what changed since (league_cut)."""
    if not league_cut.on(sport):
        return _answer(srv, sport, make)
    import board_handoff
    before, t0 = _READY.get(sport), time.monotonic()
    try:
        got, pending = _answer(srv, sport, make), None
    except board_handoff.NotYet as e:
        # Only what it says. The error itself holds every step of this request and with them the board it asked about; kept beside them in
        # a variable that was a ring, and one that waited (up to 15 s) over the collector's minute kept its old board for many minutes.
        got, pending = None, board_handoff.NotYet(*e.args)
    try:
        if got is None:
            try:
                got = _instead(srv, sport, make, before, pending, t0)
            except board_handoff.NotYet:
                pass
            except Exception:                                       # noqa: BLE001 - never the member's problem
                league_cut.failed(sport)
            if got is None and pending is not None and sport != "nhl" and not league_cut.on(sport):
                return _answer(srv, sport, make)                    # given up meanwhile: this reader too goes by the rules of before
        if got is None and pending is not None:
            raise pending
        return got
    finally:
        pending = before = None


def _finish_first_nhl(srv, run, stop):
    """Join the active first snapshot only within the existing 13 second limit."""
    import board_nowait
    if (os.environ.get("SCOUT_NHL_FIRST_JOIN_0101") == "0"
            or not getattr(run, "primary", None) or run.primary[0] != id(srv)
            or getattr(run, "stage", None) not in ("snapshot", "grades", "comparison", "tail", "publication")):
        return None
    left = board_nowait.time_left(min(league_cut.MORE_S, stop - time.monotonic()))
    if left <= 0:
        return None
    # The page can be published just before the worker signals completion.
    run.wait(left)
    current, snap = _READY.get("nhl"), _slot("nhl")
    if not current or current.get("unknown_prices") or not snap or not snap.get("price_due"):
        return None
    stamp = _nhl_stamp(snap)
    if (current["src"] == stamp[3] and not _why_not("nhl", current, time.time())
            and _nhl_matches(current, stamp) and not current.get("nhl_retired")
            and time.time() < current.get("comparisons_end", float("inf"))):
        return current
    return None


def _instead(srv, sport, make, before, pending, t0):
    """What a reader gets in place of "board_starting", or None."""
    import board_handoff
    import board_nowait
    got = _overtaken(srv, sport, before) or league_cut.serve(srv, sport, (before,))
    if got is not None and before is None and pending is not None and sport not in _RUNS:
        # The first board after a start goes out short: the complete one is begun now, not when the next reader comes.
        try:
            with board_nowait.within(0):
                _first(srv, sport, make, time.time(), repair=True)
        except board_handoff.NotYet:
            pass
        except Exception:                                           # noqa: BLE001 - this reader has his board
            STATS["errors"] += 1
    if got is not None or pending is None:
        return got
    # Nothing of it can be sent. The page waits 15 s: so does its reader, nearly, for the board that is being made.
    stop = t0 + board_handoff.FIRST_WAIT_S + league_cut.MORE_S
    if before is None:
        if sport == "nhl" and _READY.get(sport) is None:
            return _finish_first_nhl(srv, _RUNS.get(sport), stop)
        # A start: the first board was made and a hold, a switch or a price source changed under it (they arrive one after the other in the
        # first minute). The next one is made at once, not two seconds later when the page asks again.
        left = stop - time.monotonic()
        if _READY.get(sport) is None or left < 1:
            return None
        try:
            with board_nowait.within(left):
                got = _first(srv, sport, make, time.time(), repair=True)
        except board_handoff.NotYet:
            pass
        return got or _overtaken(srv, sport, before, time.monotonic() + 1)
    if before.get("pub"):
        run = _RUNS.get(sport)
        if run is not None:
            run.wait(max(0.0, stop - time.monotonic()))
        current = _READY.get(sport)
        if current is not None and current is not before:
            return (current if _repair_deliverable(sport, current, before, run)
                    else _overtaken(srv, sport, before, max(stop, time.monotonic()) + 1))
    return None


def _overtaken(srv, sport, before, stop=None):
    """The board made while this reader waited, when it may not go out as it is: without what changed since, else (not hockey, which has
    its own rule) under the grace the next reader gets."""
    e = _READY.get(sport)
    if e is None or e is before:
        return None
    got = league_cut.serve(srv, sport, (e,), stop)
    if got is None and sport != "nhl":
        now = time.time()
        why = _why_not(sport, e, now)
        if not why or _late_ok(sport, e, why, now):
            return e
    return got


def _still_valid_on_outage(sport, e, now, *, fresh_only=True):
    """True when `e` was already rebuilt/verified during an outage past BOARD_S (and within FRESH_S
    when `fresh_only=True`) and is still backed by the exact unchanged snapshot inside every existing
    deadline (no clock extended, no new publication missed, no hold/switch/source changed).
    NHL keeps its own 110 s limit; quote-only expansion fallbacks keep their own recovery path."""
    if (not restart_boards_on() or e is None or sport not in LEAGUES or sport == "nhl"
            or not warm_on() or e.get("nhl_retired") or e.get("unknown_prices") or e.get("quote_only")
            or os.environ.get("SCOUT_BOARD_GRACE", "1").strip().lower() in ("0", "false", "off", "no")):
        return False
    if fresh_only and not (e["at"] - e["snap_at"] >= BOARD_S and 0 <= now - e["at"] < FRESH_S):
        return False
    try:
        snap = _slot(sport)
        if (not snap or snap.get("body") is None or snap["at"] < e["snap_at"]
                or hash(snap["body"]) != e["src"]
                or snap.get("hold_rev", 0) != e.get("hold_rev", 0)
                or not e["at"] <= now < min(e["hard"], e["until"], _hard(sport, snap))
                or (e.get("proof_until") is not None and now >= e["proof_until"])):
            return False
        if sport in ("soccer", "tennis"):
            import workspace_expansion as we
            policy = we.units_all.key()
            max_age = we.OUTAGE_MAX_AGE_S if snap.get("price_due") is not None else we.KEEP_S
            if (snap.get("quote_only") or snap.get("ua") != policy
                    or we._refresh_required(snap, policy, now)
                    or not 0 <= now - snap.get("at", 0) <= max_age):
                return False
        else:
            import workspace_newsports as wn
            if (sport not in wn.enabled() or snap.get("price_flags") != wn._price_flags(sport)
                    or not snap.get("built_at") or not 0 <= now - snap["built_at"] <= wn.SNAPSHOT_MAX_AGE_S
                    or now >= snap.get("price_due", float("inf"))):
                return False
            if sport == "cbb" and now >= snap.get("dfs_until", float("inf")):
                return False
        same, have, prices = _sources(sport, now)
        if same != e["same"] or not e["have"] <= have:
            return False
        if now - e["at"] >= wr.PRICES_S and prices != e["prices"]:
            return False
        return _READY.get(sport) is e and _slot(sport) is snap
    except Exception:                                               # noqa: BLE001 - fail closed to normal path
        return False


def _expansion_confirmed(sport, e, now):
    """A soccer/tennis poll confirmed the identical body while the warmer was busy.
    Accept that confirmation only for a full board inside every original limit.
    A fresh timestamp alone never proves the prices or the grade are still valid.
    """
    snap = _slot(sport)
    return bool(snap and snap.get("at", 0) > e["snap_at"] and 0 <= now - snap["at"] < BOARD_S
                and _still_valid_on_outage(sport, e, now, fresh_only=False)
                and _slot(sport) is snap and _READY.get(sport) is e)


def _just_made(sport, e, prior, why):
    """A board made for this reader of a document that is old itself: the sports service does not answer (it starts again), or the build
    was long. The last good document is read until it is workspace_newsports.SNAPSHOT_MAX_AGE_S old (bugfix-1216). Only the age of 80 s may
    be against it; the board of this moment, holds, switches, price sources and every clock are asked again. Hockey has its own rule."""
    if e is None or e is prior or why != "board too old" or sport == "nhl":
        return False
    if sport in ("soccer", "tennis"):
        return _still_valid_on_outage(sport, e, time.time(), fresh_only=False)
    if not league_cut.on(sport):
        return False
    try:
        import workspace_newsports as wn
        same, have, _ = _sources(sport, time.time())                # _why_not stops at the age, before it looks at these
        snap, now = _slot(sport), time.time()
        return bool(snap and snap.get("body") is not None and snap["at"] >= e["snap_at"] and hash(snap["body"]) == e["src"]
                    and snap.get("hold_rev", 0) == e.get("hold_rev", 0) and same == e["same"] and e["have"] <= have
                    and sport in wn.enabled() and snap.get("price_flags") == wn._price_flags(sport)
                    and e["at"] <= now < min(e["hard"], e["until"], _hard(sport, snap))
                    and _READY.get(sport) is e and _slot(sport) is snap)
    except Exception:                                               # noqa: BLE001 - answer() goes by the rules of before
        league_cut.failed(sport)
        return False


def withdrawn(sport, e, now):
    """May this answer not be handed to the next process? What _why_not asks besides the age: a changed line or hold, a switch, a source."""
    snap = _slot(sport)
    if (not snap or snap.get("body") is None or snap["at"] < e["snap_at"] or snap.get("hold_rev", 0) != e.get("hold_rev", 0)
            or e.get("nhl_retired")):
        return True
    same, have, _ = _sources(sport, now)
    return same != e["same"] or not e["have"] <= have


def _answer(srv, sport, make):
    now = time.time()
    used(now)
    _ASKED[sport] = now
    e = _READY.get(sport)
    empty = e is None
    # CS2 and LoL can only use this process's own live publication. A slow
    # first provider read must not hold the request (or the next N readers).
    # Leave optional inventory work in its original, lower-priority lane.
    live_read = (sport in LIVE and os.getenv("SCOUT_LIVE_WAIT_0102", "1") == "1"
                 and not background_turn.discovering())
    if empty and not live_read:                                     # start-1223: the first minute after a start
        import board_handoff
        import board_nowait
        # Charge a saved read and a fresh build to the same browser request.
        with board_nowait.within(board_handoff.FIRST_WAIT_S):
            first = _first(srv, sport, make, now)
            if first is not None:
                return first
            e = _READY.get(sport)
            if e is None:
                import boot_boards
                boot = boot_boards.first_league(srv, sport, time.time())
                if boot is not None:
                    if warm_on() and sport not in _DUE:
                        _DUE.add(sport)
                        _WAKE.set()
                    return {"etag": boot["etag"], "br": boot["br"], "gz": None,
                            "raw": boot["body"] if len(boot["body"]) < srv.GZIP_MIN else None,
                            "size": len(boot["body"]), "lock": threading.Lock()}
        now = time.time()
    why = _why_not(sport, e, now if e is None else max(now, e["at"]))
    late = why and _late_ok(sport, e, why, now)
    if why == "document too old" and league_cut.on(sport):
        league_cut.ended(sport, e, now)
    if sport == "nhl" and e and e.get("comparisons_end", float("inf")) <= time.time():
        # Reading sources can span the last instant of a comparison.
        remainder = _nhl_comparisons(srv, e)
        if remainder:
            return remainder
        why, late = "document too old", False
    if late or (why == "board too old" and _still_valid_on_outage(sport, e, now)):
        STATS["late"] += 1
        _DUE.add(sport)
        _WAKE.set()
        return e
    if (why and sport in ("soccer", "tennis") and e is not None and not e.get("quote_only")
            and restart_boards_on() and os.getenv("SCOUT_EXPANSION_WAIT_0102", "1") == "1"
            and not background_turn.discovering()):
        if why == "board too old" and _expansion_confirmed(sport, e, time.time()):
            STATS["confirmed_expansion"] = STATS.get("confirmed_expansion", 0) + 1
            _DUE.add(sport)
            _WAKE.set()
            return e
        # Full repairs include a feed read and grading. A slow or replaced
        # board must not hold every reader behind that work indefinitely.
        # Keep the independent quote-only research recovery path below.
        import board_handoff
        if empty:
            raise board_handoff.NotYet("changed during build")
        try:
            return _first(srv, sport, make, now, repair=True)
        except board_handoff.NotYet:
            raise board_handoff.NotYet(why) from None
    if why and live_read:
        import board_handoff
        if now <= _FAILED.get(sport, -float("inf")) + FAIL_S:
            raise board_handoff.NotYet(why)
        # Repair mode joins one in-process build, never a handoff or boot
        # copy. It rechecks the live age, price sources and holds on return.
        try:
            result = _first(srv, sport, make, now, repair=True)
        except board_handoff.NotYet:
            raise board_handoff.NotYet(why) from None
        if result is None:
            raise board_handoff.NotYet(why)
        return result
    if why and e is not None and (sport == "nhl" or league_cut.on(sport)):
        # A changed NHL research publication can retire even a two-second-old
        # board. Bound that repair before the browser's own 15-second abort.
        # cut-1231: the other leagues wait the same way, not in a queue for the lock.
        import board_handoff
        if empty:                         # a first pass already used this request's wait budget
            raise board_handoff.NotYet("changed during build")
        try:
            return _first(srv, sport, make, now, repair=True)
        except board_handoff.NotYet:
            raise board_handoff.NotYet(why) from None
    if why:
        with _LOCKS[sport]:                                         # 700 first readers: one build, everybody gets the whole answer
            e = _READY.get(sport)
            reason = _why_not(sport, e, time.time())
            if reason:
                if _FAILED.get(sport, 0) >= now:                    # the build this reader waited for found no board
                    return None
                if e is not None and league_cut.on(sport):          # cut-1231: made while this reader waited, and overtaken
                    if _late_ok(sport, e, reason, time.time()) or _just_made(sport, e, None, reason):
                        return e
                    import board_handoff
                    raise board_handoff.NotYet(reason)
                STATS["inline"] += 1
                WAITED[reason] = WAITED.get(reason, 0) + 1
                recovering = bool(e and e.get("quote_only"))
                fallback = e if reason == "research retry" else None
                e = None
                try:
                    e = _make(srv, sport, make)
                    if e is None and fallback is not None and _READY.get(sport) is fallback:
                        # Neither document arrived. Spend the optional retry once.
                        fallback["retry_research"] = False
                        e = fallback
                    # The read and grading can cross a kickoff or a hold change.
                    # Recheck both a new repair and any surviving price-only copy.
                    if recovering and e is not None and _why_not(sport, e, time.time()):
                        e = None
                    elif (restart_boards_on() and sport in ("soccer", "tennis")
                          and e is not None and not recovering):
                        check_now = time.time()
                        check_why = _why_not(sport, e, check_now)
                        if check_why and not _late_ok(sport, e, check_why, check_now) and not (
                                check_why == "board too old" and _still_valid_on_outage(sport, e, check_now, fresh_only=False)):
                            e = None
                finally:
                    if e is None:                                   # those who waited hear the same, they do not all try again
                        _FAILED[sport] = time.time()
                # cut-1231: nor may a first board go out that lost a line or met a hold while it was graded.
                again = _why_not(sport, e, time.time()) if e is not None and league_cut.on(sport) else None
                if again and not _late_ok(sport, e, again, time.time()) and not _just_made(sport, e, None, again):
                    import board_handoff
                    raise board_handoff.NotYet(again)
        return e
    STATS["served"] += 1
    if follow_pub_on(sport):
        if (warm_on() and sport not in _DUE
                and now >= max(_LATER.get(sport, 0), e["at"] + wr.LEAST_S)
                and (_new_hockey_read(sport, e, now) or now - e["at"] >= _limits(sport)[1])):
            _DUE.add(sport)
            _WAKE.set()
    elif now - e["at"] >= _limits(sport)[1] and sport not in _DUE and warm_on():
        _DUE.add(sport)
        _WAKE.set()
    return e


def _repair_deliverable(sport, current, prior, run=None):
    """The waiting reader may use the new copy under the next reader's age rule.

    Only the soft board refresh threshold can have passed. Neither the old
    copy nor any retired quote, history, source or hold can use this path.
    """
    if current is None:
        return False
    now = time.time()
    why = _why_not(sport, current, now)
    followed = getattr(run, "nhl_follow", None)
    if followed:
        # Check the exact publication again after the reader's price check.
        # A different hold, a switch or a crossed clock cannot reuse this pass.
        identity, published, stamp = followed
        if id(current) != identity:
            return False
        if (not why and _sources(sport, time.time()) == (current["same"], current["have"], current["prices"])
                and _nhl_matches(current, stamp) and not current.get("nhl_retired")):
            return True
        # A rejected follow-up must not return through ordinary price grace.
        # Leave ended comparisons to the separately verified row filter.
        if (_READY.get(sport) is current and current["at"] == published
                and time.time() < current.get("comparisons_end", float("inf"))):
            current["nhl_retired"] = True
        return False
    if not why:
        return (_READY.get(sport) is current
                and (sport != "nhl" or time.time() < current.get("comparisons_end", float("inf"))))
    if sport != "nhl":
        return _just_made(sport, current, prior, why)
    if (current is prior or why != "board too old" or not warm_on()
            or current.get("unknown_prices") or not wr._late_ok(current, why, now)):
        return False
    return _nhl_current(current, why)


def _nhl_clock(snap):
    return id(snap), snap.get("built_at"), snap.get("price_due"), snap.get("history_until"), snap.get("price_flags")


def _nhl_current(current, why, remainder=None):
    """The same checked publication must still own the answer after any work."""
    sport, now = "nhl", time.time()
    snap = _slot(sport)
    if not snap or _sources(sport, now) != (current["same"], current["have"], current["prices"]):
        return False
    if "price_flags" in snap:
        import workspace_newsports
        if snap["price_flags"] != workspace_newsports._price_flags(sport):
            return False
    # The full source read may block. Check the exact clocks and identities
    # after it without issuing another read of a partial source generation.
    now = time.time()
    if remainder is None:
        stop = min(current["hard"], current["until"])
    else:
        import supplemental_quotes as sq
        if (not sq.keep_on() or current.get("unknown_prices") or _nhl_clock(snap) != current["comparison_snap"]
                or current["hard"] != current["comparisons_end"] or now < remainder["checked"]):
            return False
        stop = min(remainder["hard"], current["board_end"])
    if (current.get("nhl_retired") or not snap.get("built_at") or snap["built_at"] > now or snap.get("body") is None
            or hash(snap["body"]) != current["src"] or snap.get("hold_rev", 0) != current.get("hold_rev", 0)
            or not current["snap_at"] <= current["at"] <= now
            or now >= min(stop, _hard(sport, snap))
            or not warm_on() or not wr._late_ok(current, why, now)
            or _READY.get(sport) is not current or _slot(sport) is not snap
            or snap["at"] != current["snap_at"]):
        return False
    STATS["late"] += 1
    _DUE.add(sport)
    _WAKE.set()
    return True


def _nhl_comparisons(srv, e):
    """Only expired comparisons leave during the original grace window.

    Keep the published answer's hard deadline for pages, handoff and the warmer.
    Share one compressed remainder per expiry, with no grades or clocks renewed.
    """
    import supplemental_quotes as sq
    now, why = time.time(), "price or list ended"
    if (not e or e.get("nhl_retired") or not e.get("comparison_cut") or e.get("unknown_prices")
            or not e["hard"] == e["comparisons_end"] <= now < e["board_end"]
            or not warm_on() or not sq.keep_on() or not wr._late_ok(e, why, now)):
        return
    snap = _slot("nhl")
    if not snap or _nhl_clock(snap) != e["comparison_snap"]:
        return
    with e["lock"]:
        now = time.time()
        stop = min(e["board_end"], e["comparisons_end"] + wr.GRACE_S, _hard("nhl", snap))
        if (not e["comparisons_end"] <= now < stop or _READY.get("nhl") is not e
                or _slot("nhl") is not snap or not wr._late_ok(e, why, now)):
            return
        kept = e.get("remainder")
        if not kept or now >= kept["hard"]:
            try:
                # Budget for unpacking, the suffix, joining and compression.
                with membudget.optional_turn(max(64, 6 * (1 + e["size"] // (1024 * 1024)))) as allowed:
                    if not allowed:
                        return
                    kept = _nhl_remainder(srv, e, now, stop)
            except Exception:  # Malformed or unavailable bytes take the ordinary repair path.
                e.pop("comparison_cut", None)
                return
            kept["checked"] = now
            e["remainder"] = kept
            _trim()
    if _nhl_current(e, why, kept):
        return kept


def _nhl_remainder(srv, e, now, stop):
    """Read only the appended arrays. Keep each surviving graded row byte for byte."""
    import json
    import workspace_newsports as wn
    body, cut = _text(srv, e), e["comparison_cut"]
    text = str(memoryview(body)[cut:], "ascii")
    read = json.JSONDecoder().raw_decode
    parts, i, expired = [], 0, False
    for field in (',"novig_rows":[', ',"comparison_rows":['):
        if not text.startswith(field, i):
            continue
        i += len(field)
        live = []
        while True:
            row, j = read(text, i)
            seen = wn._ts(row["offer"]["seen_at"])
            end = wn._ts(row["offer"]["expires_at"])
            if (not seen or not end or seen > now or seen >= end or row["sport"] != "nhl"
                    or row["comparison_only"] is not True or row["slip_ok"] is not False):
                raise ValueError("unknown comparison")
            if now < end:
                # Keep the grade's own proof bound even if the grader's
                # transient cache changed before publication.
                for key in ("donor_until", "stake_until", "exchange_until", "alternate_until"):
                    due = (row.get("scout") or {}).get(key)
                    if due is not None:
                        if not now < due:
                            raise ValueError("ended comparison proof")
                        stop = min(stop, due)
                live.append(text[i:j])
                stop = min(stop, end)
            else:
                expired = True
            i = j + 1
            if text[j:j+1] == "]":
                break
            if text[j:j+1] != ",":
                raise ValueError("invalid comparison")
        if live:
            parts.extend((field, ",".join(live), "]"))
    if not i or text[i:] != "}":
        raise ValueError("unexpected comparison suffix")
    if not expired:  # the earliest price was on a card only
        kept = {k: e[k] for k in ("etag", "br", "gz", "raw", "size", "lock")}
        kept["hard"] = stop
        return kept
    body = b"".join((memoryview(body)[:cut], "".join(parts).encode("ascii"), b"}"))
    etag, br = srv.compress_br(body, "application/json")
    raw = body if len(body) < srv.GZIP_MIN else None
    gz = gzip.compress(body, 6, mtime=0) if not br and raw is None else None
    return dict(etag=etag, br=br, gz=gz, raw=raw, size=len(body), lock=threading.Lock(), hard=stop)


def _first(srv, sport, make, now, *, repair=False):
    """Nothing is kept of this league (a start, or thirty quiet minutes): one pass makes it behind the readers. They get the finished
    answer of the process before this one, by board_handoff's own rules, else they wait for that pass FIRST_WAIT_S at most
    (board_handoff.NotYet: the page asks again by itself). None = that pass is over, or the switch is off: answer() goes on.
    Repairs share the same event and deadline but can never use a restart copy or mark a cold primary."""
    import board_handoff
    if not repair and (sport in LIVE or not board_handoff.on() or now <= _FAILED.get(sport, 0) + FAIL_S):
        return None
    prior = _READY.get(sport) if repair else None
    deadline = time.monotonic() + board_handoff.FIRST_WAIT_S if repair else None
    with _GUARD:
        run, mine = _RUNS.get(sport), sport not in _RUNS
        if mine:
            run = _RUNS[sport] = threading.Event()

    def work():
        try:
            if not repair:
                board_handoff.mark_primary(srv, sport, run)
            with (background_turn.first_board(run, board_handoff.FIRST_WAIT_S),
                  wr.reporting(run, "league queue"), _LOCKS[sport]):
                # A concurrent warmer may have finished while we waited for the lock.
                latest = _READY.get(sport)
                reason = _why_not(sport, latest, time.time()) if repair else ("none yet" if latest is None else None)
                if reason and (not repair or _FAILED.get(sport, 0) < now):
                    STATS["inline"] += 1
                    WAITED[reason] = WAITED.get(reason, 0) + 1
                    made = _make(srv, sport, make)
                    if made is None:
                        _FAILED[sport] = time.time()
                    elif repair and sport == "nhl":
                        try:
                            _follow_nhl(srv, made, run, deadline)
                        except Exception:  # Keep the original retry response if the optional assembly failed.
                            STATS["errors"] += 1
        except Exception:                                           # noqa: BLE001 - the reader's own path says what is wrong
            _FAILED[sport] = time.time()
        finally:
            with _GUARD:
                _RUNS.pop(sport, None)
            run.set()
    if mine:
        try:
            if repair:
                ctx = contextvars.copy_context()
                threading.Thread(target=ctx.run, args=(work,), name="board-repair-" + sport, daemon=True).start()
            else:
                threading.Thread(target=work, name="first-board", daemon=True).start()
        except BaseException:                                       # noqa: BLE001 - no thread: the reader makes it itself
            with _GUARD:
                _RUNS.pop(sport, None)
            run.set()
            if repair:
                raise board_handoff.NotYet()
            return None
    got = None if repair else board_handoff.first(sport, now)
    if got is None and not repair:
        import boot_boards
        got = boot_boards.first_league(srv, sport, time.time())
    if got is None:
        try:
            if repair and league_cut.on(sport):
                league_cut.wait(srv, sport, prior, run)
            else:
                board_handoff.wait_first(run)
        except board_handoff.NotYet:
            # A new verified answer can publish before the worker has
            # finished preparing the small first page and signaled the event.
            current = _READY.get(sport)
            if (repair and _repair_deliverable(sport, current, prior, run)) or (
                    not repair and current is not None and not _why_not(sport, current, time.time())
                    and _READY.get(sport) is current
                    and (sport != "nhl" or time.time() < current.get("comparisons_end", float("inf")))):
                return current
            if sport == "nhl" and current is not prior and (kept := _nhl_comparisons(srv, current)):
                return kept
            raise
        if not repair:
            return None
        current = _READY.get(sport)
        if current is None:
            return None
        if not _repair_deliverable(sport, current, prior, run):
            if sport == "nhl" and current is not prior and (kept := _nhl_comparisons(srv, current)):
                return kept
            if _FAILED.get(sport, 0) >= now:
                return None
            # The shared worker has finished. No reader can reuse rejected
            # bytes or start another pass here.
            raise board_handoff.NotYet()
        return current
    return {"etag": got["etag"], "br": got["br"], "gz": None, "raw": got["body"] if len(got["body"]) < srv.GZIP_MIN else None,
            "size": len(got["body"]), "lock": threading.Lock()}


def _make(srv, sport, make):
    """(the league's lock is held)"""
    src = _sources(sport, time.time())                              # read before the build: a change meanwhile is a mismatch later
    t0 = time.time()
    body, snap = make(srv, sport)
    wr.phase("publication")
    e = None if body is None else _keep(srv, sport, body, snap, src)
    if e is not None and league_cut.on(sport):
        league_cut.built(sport, time.time() - t0)
    return e


def _hard(sport, snap):
    """End the compressed answer at the first quote expiry or service deadline."""
    if sport in ("soccer", "tennis") and snap.get("price_due") is not None:
        return snap["price_due"]
    if sport not in LEAGUES or not snap.get("built_at"):
        return float("inf")
    import workspace_newsports as wn
    return min(snap["built_at"] + wn.SNAPSHOT_MAX_AGE_S, snap.get("history_until", float("inf")),
               snap.get("price_due", float("inf")))


def _nhl_stamp(snap):
    return _nhl_clock(snap), snap.get("at"), snap.get("hold_rev"), hash(snap.get("body"))


def _nhl_matches(owner, stamp):
    import workspace_newsports as wn
    snap = _slot("nhl")
    if not snap or not on() or "nhl" not in wn.enabled() or snap.get("price_flags") != wn._price_flags("nhl"):
        return False
    now = time.time()
    return (_READY.get("nhl") is owner and _slot("nhl") is snap and _nhl_stamp(snap) == stamp
            and owner["at"] <= now < min(owner["hard"], owner["until"], _hard("nhl", snap))
            and (owner.get("proof_until") is None or now < owner["proof_until"])
            and 0 <= now - snap["at"] < wn.SNAP_TTL)


def _follow_nhl(srv, made, run, deadline):
    """A stale snapshot read can start a renewal which retires this very repair.
    Use its completed publication once, under the original event and league lock.
    No further snapshot request, wait or attempt on a moving publication.
    """
    snap = _slot("nhl")
    if (not snap or not snap.get("body") or not snap.get("price_due")
            or not 0 < made["hold_rev"] < snap.get("hold_rev", 0)
            or not made["snap_at"] < snap.get("built_at", 0) <= snap["at"]
            or hash(snap["body"]) == made["src"] or time.monotonic() >= deadline):
        return
    import workspace_api as api
    original = _nhl_stamp(snap)
    src = _sources("nhl", time.time())
    if (src[0] != made["same"] or not made["have"] <= src[1]
            or not _nhl_matches(made, original) or time.monotonic() >= deadline):
        return
    # This revision lost ownership. A failed follow-up or slot rollback
    # cannot revive it, including through the ordinary refresh shortcut.
    made["nhl_retired"] = True
    body = api._assemble_ready_board("nhl", snap)
    wr.phase("publication")

    def checked(e):
        # Compression, grading and even the source check can cross a deadline.
        if (e["unknown_prices"] or e["etag"] == made["etag"] or _sources("nhl", time.time()) != src
                or not _nhl_matches(made, original) or not e["at"] <= time.time() < min(e["hard"], e["until"])):
            return False
        run.nhl_follow = (id(e), e["at"], original)
        return True

    if body is not None and _nhl_matches(made, original):
        _keep(srv, "nhl", body, snap, src, checked)


def _keep(srv, sport, body, snap, src, checked=None):
    import grade_every
    import supplemental_quotes as sq
    now, until = time.time(), float("inf")
    rows, cur = grade_every.origin(sport, body), sq.CACHE.get(sport)
    comparisons_end, unknown_prices = float("inf"), False
    if cur and cur[5] is rows:
        until = cur[6]                                              # the end of the first price row on the board or on its cards
        if sport == "nhl" and cur[0] is not cur[5]:
            comparisons_end = until                                 # no one-second floor on an actual attached quote
    elif cur or b'"novig_rows":' in body or b'"comparison_rows":' in body:
        until = now + UNKNOWN_S
        # A contended attach can return the unmodified published NHL board
        # while the comparison cache still belongs to a different document.
        # Keep the prompt retry. Only the original bytes have native deadlines
        # we can prove without that cache, including at process handoff.
        native = (sport == "nhl" and cur and cur[0] is not body and body is rows is snap.get("body")
                  and snap.get("pub") and snap.get("built_at") and now < (snap.get("price_due") or 0) < float("inf")
                  and all(key not in body for key in (b'"novig_rows"', b'"comparison_rows"', b'"exchange_rows"')))
        unknown_prices = not native
    price_rows_until = until
    import member_coverage
    base = cur[0] if cur and cur[5] is rows else None
    retry, proof_until = grade_every.cache_limits(sport, body, base, snap.get("history_until"))
    coverage = member_coverage.bind(sport, snap, None, base or body, now, grade_every)
    board_end = min(_hard(sport, snap), retry)
    hard = min(board_end, comparisons_end)
    comparison_snap = _nhl_clock(snap) if comparisons_end < board_end else None
    until = min(until, hard, retry)
    del rows, cur
    grade_every.forget_tail(sport)                                  # the graded copy with the price rows: compressed now, not needed as text
    etag, br = srv.compress_br(body, "application/json")
    old = _READY.get(sport)
    e = {"etag": etag, "br": br, "gz": None, "raw": body if len(body) < srv.GZIP_MIN else None, "size": len(body), "lock": threading.Lock(),
         "at": now, "snap_at": snap["at"], "src": hash(snap["body"]), "until": max(until, now + 1), "hard": hard, "same": src[0], "have": src[1],
         "prices": src[2], "coverage": coverage, "hold_rev": snap.get("hold_rev", 0),
         "proof_until": proof_until, **league_cut.made(sport, snap, retry, proof_until, price_rows_until)}
    if sport == "nhl":
        e.update(comparisons_end=comparisons_end, unknown_prices=unknown_prices)
        if follow_pub_on(sport):
            e.update(price_at=now)
        if (comparison_snap and snap.get("price_due") and base
                and base.endswith(b"}") and body.startswith(memoryview(base)[:-1])
                and body[len(base)-1:len(base)+1] == b',"'):
            e.update(comparison_cut=len(base)-1, board_end=board_end, comparison_snap=comparison_snap)
    if sport in ("soccer", "tennis") and snap.get("quote_only"):
        e.update(quote_only=True, retry_research=bool(snap.get("retry_research")))
    if old and old["etag"] == etag:
        e.update(br=old["br"], gz=old["gz"])
    elif br is None and e["raw"] is None:                           # no brotli on this machine
        e["gz"] = gzip.compress(body, 6, mtime=0)
    if checked is not None and not checked(e):
        return None
    with _GUARD:
        try:
            import boot_boards
            boot_boards.mark_live(sport)
        except Exception:
            pass
        _READY[sport] = e
    import board_handoff
    board_handoff.drop(sport)                                       # this process has its own answer now
    _first_page(srv, sport, body, snap, src, hard)
    _DUE.discard(sport)
    _trim()
    return e


def _first_page(srv, sport, body, snap, src, hard):
    """board-instant 1222: the small first page is cut from these same bytes (board_first, its own switch and its own thread). body None =
    the kept answer stands for a board read just now: its text is unpacked only when that page is about to end."""
    try:
        import board_first
        if body is None:
            if not board_first.wants(sport):
                return
            body = _text(srv, _READY[sport])
        board_first.note(srv, sport, body, snap, src, hard if hard < float("inf") else None)
    except Exception:                                               # noqa: BLE001 - never the board's problem
        STATS["errors"] += 1


def _weight(e):
    later = e.get("remainder") or {}
    fields = ("br", "gz", "raw")
    size = sum(len(x[k] or b"") for x in (e, e.get("cut")) if x for k in fields)
    return size + sum(len(later[k] or b"") for k in fields if later and later[k] is not e[k])


def _trim(now=None):
    """Answers nobody read for ASKED_S leave; over MAX_BYTES the longest unread one leaves first."""
    now = time.time() if now is None else now
    with _GUARD:
        gone = [s for s in _READY if not _wanted(s, now)]
        left = sorted((s for s in _READY if s not in gone), key=lambda s: _ASKED.get(s, 0))
        while left and sum(_weight(_READY[s]) for s in left) > MAX_BYTES:
            gone.append(left.pop(0))
        for s in gone:
            del _READY[s]
        STATS["dropped"] += len(gone)


def _wanted(sport, now):
    return now - _ASKED.get(sport, 0) < ASKED_S or (sport in LEAGUES and now - _USED[0] < ASKED_S)


def send(h, srv, e):
    """The kept answer with exactly the headers send_shared gives the same bytes."""
    accept = h.headers.get("Accept-Encoding")
    coding = None
    if e["raw"] is None:
        if e["br"] and h._br_body() and srv.fast_pages_on() and srv.accepts_brotli(accept):
            coding = "br"
        elif srv.accepts_gzip(accept):
            coding = "gzip"
    head = {"Cache-Control": srv.MEMBER_CACHE, "Vary": "Accept-Encoding",
            "ETag": e["etag"][:-1] + {"br": '-br"', "gzip": '-gz"', None: '"'}[coding]}
    if srv.etag_matches(h.headers.get("If-None-Match"), e["etag"]):
        srv.STATS["not_modified"] = srv.STATS.get("not_modified", 0) + 1
        return h.send(304, b"", "application/json", head)
    if coding:
        head["Content-Encoding"] = coding
    return h.send(200, e["br"] if coding == "br" else _gz(srv, e) if coding else _text(srv, e), "application/json", head)


def _text(srv, e):
    if e["raw"] is not None:
        return e["raw"]
    return srv.brotli.decompress(e["br"]) if e["br"] else gzip.decompress(e["gz"])


def _gz(srv, e):
    """The gzip copy, made for the first reader who needs one (our own tools; browsers take brotli)."""
    if e["gz"] is None:
        with e["lock"]:
            if e["gz"] is None:
                e["gz"] = gzip.compress(_text(srv, e), 6, mtime=0)
    return e["gz"]


# ------------------------------------------------------------------------------------------------ behind the readers

def _feeds_due(srv):
    """CS2: building the board now would start a read of Underdog or PrizePicks. The board loop does that at its own pace."""
    now = time.time()
    u, p = srv.underdog, srv.prizepicks
    return (now - max(u._BOARD["at"], u._BOARD.get("tried", 0)) > u.next_wait(now) - 1
            or now - max(p._S["at"], p._S["tried"]) >= p.next_wait(now) - 1)


def _nhl_replacement(e, now):
    """A foreground answer overtook this warmer. Verify it without renewing any clock."""
    snap = _slot("nhl")
    if (not snap or not snap.get("built_at") or snap["built_at"] > now
            or not now - WARM_S < e["snap_at"] <= e["at"] <= now
            or snap["at"] != e["snap_at"] or snap.get("hold_rev", 0) != e.get("hold_rev", 0)
            or snap.get("body") is None or hash(snap["body"]) != e["src"]):
        return None
    hard = min(_hard("nhl", snap), e.get("comparisons_end", float("inf")))
    if e.get("proof_until") is not None:
        hard = min(hard, e["proof_until"])
    if (hard != e["hard"] or min(hard, e["until"]) <= now + wr.LEAD_S
            or _why_not("nhl", e, now) or _sources("nhl", now) != (e["same"], e["have"], e["prices"])
            or _READY.get("nhl") is not e or _slot("nhl") is not snap or snap["at"] != e["snap_at"]):
        return None
    return snap


def _renewal(srv, sport):
    """Observe only this board's existing flight or optional cooldown. Never start one."""
    import board_handoff
    if not hasattr(srv, "_RG"):
        return None, 0
    key = board_handoff.primary_key(sport)
    with srv._RG:
        run = srv._INFLIGHT.get(key)
        fail = srv._RESULTS.get(("!fail", key))
        if run is None and fail and fail[1] is srv._REFRESH_SKIPPED and time.time() < fail[3]:
            return None, fail[3]
        return run, 0


def _overlap(scheduled):
    return (scheduled and _parallel_on() and os.getenv("SCOUT_LEAGUE_SPARE_0102", "1") == "1"
            and getattr(wr.ONE, "locked", lambda: False)())


def _spare_room():
    if background_turn.slots_busy():
        return False
    measured = membudget.process_memory()
    return bool(measured.get("container_limit_mb") and measured.get("container_mb") is not None
                and membudget.held_mb(measured) is not None and membudget.optional_room(_EXTRA_ROOM_MB))


@contextmanager
def _lane(scheduled):
    """No reservation while queued. The extra discovery reader can always rotate to another due poll."""
    if _overlap(scheduled):
        if _SPARE.acquire(blocking=False):
            try:
                if _spare_room():
                    yield _SPARE
                    return
            finally:
                _SPARE.release()
        if background_turn.discovering():
            yield None
            return
    with wr.ONE:
        yield wr.ONE


@contextmanager
def _assembly(sport, scheduled, claim):
    """A first reader already building this league must not park every other warmer."""
    lock = _LOCKS[sport]
    with _lane(scheduled) as lane:
        if lane is None:
            yield _YIELD_LEAGUE
            return
        acquire = getattr(lock, "acquire", None) if scheduled else None
        if acquire is None:
            with lock, claim() as allowed:
                yield allowed
        elif acquire(blocking=False):
            try:
                with claim() as allowed:
                    if lane is _SPARE:
                        # Another reader could have taken the free room before our reservation.
                        if not allowed or not _spare_room():
                            yield _YIELD_LEAGUE
                            return
                        STATS["spare"] = STATS.get("spare", 0) + 1
                    yield allowed
            finally:
                lock.release()
        else:
            yield _YIELD_LEAGUE  # keep the due date, let this reader finish


def _sources_unchanged(sport, e, now):
    """True when sources match `e`. With G1 on, an unchanged NHL publication with
    only newer quote timestamps waits for WARM_S since the last full build."""
    src = _sources(sport, now)
    if src == (e["same"], e["have"], e["prices"]):
        return True
    return (follow_pub_on(sport)
            and src[0] == e["same"] and src[1] == e["have"]
            and now - e.get("price_at", e["at"]) < WARM_S)


def _reconfirm(srv, sport, snap, e, now):
    """The league lock is held. Confirm identical bytes, holds, sources and all original cutoffs."""
    if not (e and not e.get("nhl_retired") and now < e["until"] - wr.LEAD_S
            and e.get("hold_rev", 0) == snap.get("hold_rev", 0)
            and (not follow_pub_on(sport) or not _pub_changed(e, snap))
            and e["src"] == hash(snap["body"]) and _sources_unchanged(sport, e, now)):
        return False
    hard = min(_hard(sport, snap), e.get("comparisons_end", float("inf")))
    if e.get("proof_until") is not None:
        hard = min(hard, e["proof_until"])
    e.update(at=now, snap_at=snap["at"], hard=hard)
    _first_page(srv, sport, None, snap, (e["same"], e["have"]), hard)
    STATS["unchanged"] += 1
    return True


def _fast_poll(srv, sport, snap, claim):
    """A fresh conditional response can extend the read clock during a long grade elsewhere."""
    lock = _LOCKS[sport]
    if (sport not in LEAGUES or not snap.get("body") or not hasattr(lock, "acquire")
            or not lock.acquire(blocking=False)):
        return False
    try:
        now, e = time.time(), _READY.get(sport)
        if (not e or snap["at"] <= e["snap_at"] or not 0 <= now - snap["at"] < WARM_S
                or _slot(sport) is not snap or e.get("quote_only") or snap.get("quote_only")
                or now + wr.LEAD_S >= min(e["hard"], _hard(sport, snap))):
            return False
        with claim() as allowed:
            if allowed and membudget.optional_room() and _reconfirm(srv, sport, snap, e, now):
                STATS["parallel_confirmed"] = STATS.get("parallel_confirmed", 0) + 1
                return True
        return False
    finally:
        lock.release()


def _renewed_while_waiting(sport, snap, now):
    """The last pass yielded to a publisher. It already delivered this same
    board. Do not wait for a second poll before checking the first one.
    All source, grade and clock checks still run under the assembly lock.
    """
    if sport not in _YIELDED or sport not in LEAGUES or not 20 <= now - snap["at"] < WARM_S:
        return False
    old = _READY.get(sport)
    return bool(old and old["snap_at"] < snap["at"] and _slot(sport) is snap
                and not old.get("nhl_retired") and not (old.get("quote_only") or snap.get("quote_only"))
                and snap.get("hold_rev", 0) == old.get("hold_rev", 0)
                and snap.get("body") is not None and hash(snap["body"]) == old["src"]
                and now + wr.LEAD_S < min(old["until"], old["hard"], _hard(sport, snap)))


def _supply_preview(srv, sport):
    """Off the request thread. Feed a missing preview from the already graded, current league.
    The pack uses the original observation and original cutoffs. Never move a due date here.
    """
    if sport not in LEAGUES or os.getenv("SCOUT_PREVIEW_RECHECK_0102", "1") != "1":
        return False
    snap, e = _slot(sport), _READY.get(sport)
    if (not e or e.get("quote_only") or e.get("unknown_prices") or not snap
            or snap.get("quote_only") or not snap.get("body")):
        return False
    at = e["snap_at"]

    def valid(now):
        if (_READY.get(sport) is not e or _slot(sport) is not snap or snap["at"] != at or e["snap_at"] != at
                or not 0 <= now - at < FRESH_S or hash(snap["body"]) != e["src"]
                or _why_not(sport, e, now) or not _sources_unchanged(sport, e, now)):
            return False
        until = min(e["until"], e["hard"], _hard(sport, snap), e.get("comparisons_end", float("inf")))
        if e.get("proof_until") is not None:
            until = min(until, e["proof_until"])
        return until if until > now + wr.LEAD_S else False

    if not valid(time.time()):
        return False
    import board_first
    if board_first.get(srv, sport) is not None and not board_first.wants(sport):
        STATS["unchanged"] += 1
        return True
    with membudget.optional_turn(max(64, 3 * (1 + e["size"] // 2**20))) as allowed:
        if not allowed:
            return False
        body = _text(srv, e)
        source = dict(snap, at=at)  # a parallel poll must not lend its clock to these bytes
        until = valid(time.time())
        if until and board_first.note(srv, sport, body, source, (e["same"], e["have"]), until):
            STATS["preview_reuse"] = STATS.get("preview_reuse", 0) + 1
            return True
    return False


def _deadline(sport):
    """Within a priority group the first board to run out gets first turn."""
    current = _READY.get(sport)
    if not current:
        return 0.
    return min(current["hard"], current["until"], current["snap_at"] + _limits(sport)[0])


def refresh(srv, sport, make, snapshot, *, scheduled=False, peers=False):
    """One pass for one league: its board (a build that is due is waited for here, not by a member), then the finished answer. Nothing
    changed = only the time moves on. A failure keeps the last answer until its own limits end."""
    t0 = time.time()
    wr._BEHIND.on = True                                            # workspace_ready.behind(): work a reader never waits for
    deferred = False
    # The scheduler owns this claim. A caller preparing a first page owns its
    # own outer turn. Never keep the scheduler's 350 MB while waiting for an
    # existing renewal, the grading lane, or a reader holding this league's lock.
    rotate = scheduled and peers and os.getenv("SCOUT_LEAGUE_ROTATE_0102", "1") == "1"
    # In a permanently busy queue even a newer publication can already
    # need another renewal on our next visit. Never yield two waits in a row.
    short_wait = rotate and sport not in _YIELDED
    claim = membudget.optional_turn if scheduled else lambda: nullcontext(True)
    try:
        if sport == "cs2" and _feeds_due(srv):
            return False
        if not scheduled:
            try:
                if _supply_preview(srv, sport):
                    deferred = True  # a page is ready but the league may still need a poll
                    return True
            except Exception:
                pass  # a preview miss uses the normal shared read below
        with claim() as allowed:
            if not allowed:
                deferred = True
                return None
            snap = snapshot(srv, sport)
        if background_turn.discovery_deferred():
            return None
        if snap is None:
            raise ValueError("no board")
        seen, stop = snap["at"], time.monotonic() + WAIT_NEW_S
        renewed = rotate and os.getenv("SCOUT_LEAGUE_DUE_0102", "1") == "1" and _renewed_while_waiting(sport, snap, time.time())
        if sport in LEAGUES and not renewed and time.time() - seen >= 20:  # served stale: its replacement is being built
            while time.monotonic() < stop and snap["at"] <= seen:
                flight, retry = _renewal(srv, sport) if scheduled else (None, 0)
                if retry:
                    # No replacement exists. Leave the due time intact, yield
                    # the worker and respect the shared loader's own backoff.
                    deferred = True
                    _LATER[sport] = retry
                    STATS["renewal_backoffs"] = STATS.get("renewal_backoffs", 0) + 1
                    return _YIELD_LEAGUE if rotate else None
                if flight is not None:
                    # An independent publisher is already working. Leave the
                    # due date intact and recheck on the next pass rather
                    # than parking everyone behind its 15 second timeout.
                    left = max(0, stop - time.monotonic())
                    if not flight.wait(min(.05, left) if short_wait else left) and short_wait:
                        _YIELDED.add(sport)
                        deferred = True
                        return _YIELD_LEAGUE
                    flight = None
                elif restart_boards_on() and scheduled and time.time() - seen >= BOARD_S:
                    # Sports service is restarting/down and no shared renewal is in flight;
                    # do not block the serial warmer thread for WAIT_NEW_S (15 s) per league.
                    return False
                else:
                    time.sleep(0.05)
                with claim() as allowed:
                    if not allowed:
                        deferred = True
                        return None
                    snap = snapshot(srv, sport) or snap
                if background_turn.discovery_deferred():
                    return None
                if short_wait and snap["at"] <= seen:
                    # An absent or failed renewal used to re-read the same
                    # stale snapshot every 50 ms while all peers waited.
                    _YIELDED.add(sport)
                    deferred = True
                    return _YIELD_LEAGUE
        if _overlap(scheduled) and _fast_poll(srv, sport, snap, claim):
            STATS["last_s"] = round(time.time() - t0, 2)
            return True
        with _assembly(sport, scheduled, claim) as allowed:
            if allowed is _YIELD_LEAGUE:
                deferred = True
                return _YIELD_LEAGUE if rotate else None
            if not allowed or not membudget.optional_room():
                deferred = True                 # the snapshot or shared lock took time, keep the original due date
                return None
            now, e = time.time(), _READY.get(sport)
            # A member can finish newer hockey research while this warmer waits
            # for ONE. Never stamp the earlier snapshot onto that answer.
            older = sport == "nhl" and e is not None and snap["at"] < e["snap_at"]
            covered = _nhl_replacement(e, now) if older and e["at"] >= t0 else None
            if covered is not None:
                _first_page(srv, sport, None, covered, (e["same"], e["have"]), e["hard"])
                STATS["unchanged"] += 1
            elif not older and _reconfirm(srv, sport, snap, e, now):
                pass
            elif _make(srv, sport, make) is None:
                if background_turn.discovery_deferred():
                    return None
                raise ValueError("no board")
            else:
                STATS["refreshed"] += 1
        STATS["last_s"] = round(time.time() - t0, 2)
        return True
    except Exception:                                               # noqa: BLE001
        STATS["errors"] += 1
        return False
    finally:
        wr._BEHIND.on = False
        if not deferred and not background_turn.discovery_deferred():
            if scheduled:
                _YIELDED.discard(sport)
            _DUE.discard(sport)


def _open(sport):
    """Does the site show this league at all?"""
    if sport in LIVE:
        return True
    if sport in ("soccer", "tennis"):
        return os.environ.get(f"SCOUT_{sport.upper()}_ENABLED") == "1"
    import workspace_newsports as wn
    return sport in wn.enabled()


def hockey_published(snap):
    """Wake the existing serial warmer. Never fetch, grade or wait on the publisher."""
    current = _READY.get("nhl")
    if (current is None or not warm_on() or os.getenv("SCOUT_NHL_WAKE_1231", "1") != "1"
            or snap.get("body") is None or time.time() - _ASKED.get("nhl", 0) >= ASKED_S):
        return
    if follow_pub_on("nhl"):
        if _pub_changed(current, snap):
            _WAKE.set()
        return
    if (snap.get("at", 0) >= current["snap_at"]
            and snap.get("hold_rev", 0) != current.get("hold_rev", 0)):
        _WAKE.set()


def _new_hockey_read(sport, e, now):
    # A line or card can publish verified research long before the scheduled
    # remake. The old compressed answer cannot be served after this change.
    if sport != "nhl" or not e or now - _ASKED.get(sport, 0) >= ASKED_S:
        return False
    snap = _slot(sport)
    if follow_pub_on(sport):
        return bool(snap and snap.get("body") is not None and e["snap_at"] <= snap["at"] <= now and _pub_changed(e, snap))
    return bool(snap and snap.get("body") is not None and e["snap_at"] <= snap["at"] <= now
                and snap.get("hold_rev", 0) != e.get("hold_rev", 0))


def _next(sport, now):
    """When this league's answer should be made again."""
    e = _READY.get(sport)
    if e is None or sport in _DUE:
        return now
    if _new_hockey_read(sport, e, now):
        due = e["at"] + wr.LEAST_S
        return max(due, _LATER.get(sport, 0)) if follow_pub_on(sport) else due
    # An unchanged compressed body may have acquired a shorter service deadline.
    # It cannot be offered past either clock, even in the usual grace period.
    end = min(e["until"], e["hard"])
    due = max(e["at"] + wr.LEAST_S, min(e["snap_at"] + _limits(sport)[2], end - wr.LEAD_S))
    return max(due, _LATER.get(sport, 0)) if follow_pub_on(sport) else due


def _parallel_on():
    return os.getenv("SCOUT_PARALLEL_LEAGUES_0102", "1") == "1"


class _WarmPool:
    """One regular reader and one spare, optional reader. No job queue.
    A slow read must not hold the recurring clock for every other league.
    Both reserve memory. Only one may take the extra assembly turn.
    """
    def __init__(self):
        self.lock = threading.Lock()
        self.active, self.retry, self.seen = {}, {}, set()

    def _run(self, sport, srv, make, snapshot, peers, extra):
        wait = 1.0
        try:
            if not warm_on() or not _open(sport):
                return
            with (background_turn.discovery() if extra else nullcontext()):
                result = refresh(srv, sport, make, snapshot, scheduled=True, peers=peers)
            if result is _YIELD_LEAGUE:
                STATS["local_yields"] = STATS.get("local_yields", 0) + 1
            elif result is False:
                own = time.time() - _ASKED.get(sport, 0) < ASKED_S
                wait = max(FAIL_S, wr.LEAST_S) if follow_pub_on(sport) and own else FAIL_S * (1 if own else 15)
                _LATER[sport] = time.time() + wait
            elif result is True:
                wait = wr.LEAST_S
            elif result is None:
                wait = 2.0
        except Exception:
            STATS["errors"] += 1
            wait = FAIL_S
        finally:
            with self.lock:
                self.active.pop(sport, None)
                self.retry[sport] = time.monotonic() + wait
            _WAKE.set()

    def submit(self, srv, make, snapshot, todo):
        """Recompute the due list on every wake, choosing untouched peers before retries."""
        launched = []
        now = time.monotonic()
        with self.lock:
            todo = [s for s in todo if s not in self.active and now >= self.retry.get(s, 0)]
            if not todo or len(self.active) >= 2:
                return []
            if all(s in self.seen for s in todo):
                self.seen.clear()
            todo.sort(key=lambda sport: sport in self.seen)
            for sport in todo:
                if len(self.active) >= 2 or not membudget.optional_room():
                    break
                extra = any(not v[1] for v in self.active.values())
                peers = bool(self.active) or len(todo) > 1
                self.active[sport] = (now, extra)
                try:
                    ctx = contextvars.copy_context()
                    threading.Thread(target=ctx.run, name="league-warm-" + sport, daemon=True,
                                     args=(self._run, sport, srv, make, snapshot, peers, extra)).start()
                except Exception:
                    self.active.pop(sport, None)
                    self.retry[sport] = now + FAIL_S
                    STATS["errors"] += 1
                    continue
                self.seen.add(sport)
                launched.append(sport)
        return launched

    def status(self):
        with self.lock:
            return {s: round(time.monotonic() - r[0], 1) for s, r in self.active.items()}


_POOL = _WarmPool()


def warm_once(srv, make, snapshot, ready=lambda: True, now=None, *, parallel=False):
    """One round, one league after the other: the leagues with their own readers first. -> the leagues looked at."""
    _trim(now)
    now = time.time() if now is None else now
    own = lambda s: now - _ASKED.get(s, 0) < ASKED_S
    todo = [s for s in SPORTS if _wanted(s, now) and _open(s) and _next(s, now) <= now and now >= _LATER.get(s, 0) and (own(s) or ready())]
    def priority(s, at=now):
        # Keep the same single pass. Don't put a requested league which is
        # about to go blank behind routine work on a usable board.
        current = _READY.get(s)
        return (not own(s), bool(current and current["hard"] > at + wr.LEAD_S and not _new_hockey_read(s, current, at)))

    if os.getenv("SCOUT_LEAGUE_DUE_0102", "1") == "1":
        todo.sort(key=_deadline)  # stable sort below preserves this order only on equal priority
    todo.sort(key=priority)
    if parallel:
        return _POOL.submit(srv, make, snapshot, todo)
    done = []
    while todo:
        # A card or independent price read can replace the hockey board
        # during another league's turn. Don't leave that now-unservable
        # board behind the whole background queue. Keep the usual spacing,
        # one turn per sport, active reader priority and pressure checks.
        if (done and "nhl" not in done and todo[0] != "nhl" and _WAKE.is_set()
                and warm_on() and os.getenv("SCOUT_NHL_WAKE_1231", "1") == "1"):
            tick = time.time()
            current = _READY.get("nhl")
            if (_new_hockey_read("nhl", current, tick) and _open("nhl")
                    and tick >= max(_LATER.get("nhl", 0), current["at"] + wr.LEAST_S)
                    and priority(todo[0], tick) != (False, False)):
                if "nhl" in todo:
                    todo.remove("nhl")
                todo.insert(0, "nhl")
        sport = todo.pop(0)
        result = refresh(srv, sport, make, snapshot, scheduled=True, peers=bool(todo))
        if result is _YIELD_LEAGUE:
            STATS["local_yields"] = STATS.get("local_yields", 0) + 1
            continue
        if result is None:
            return done                             # next normal pass, no failure penalty
        done.append(sport)
        if not result:
            wait = max(FAIL_S, wr.LEAST_S) if follow_pub_on(sport) and own(sport) else FAIL_S * (1 if own(sport) else 15)
            _LATER[sport] = time.time() + wait
    return done


def warm_forever(srv, make, snapshot, ready=lambda: True):
    pause = 5.0
    while True:
        _WAKE.wait(pause)
        _WAKE.clear()
        try:
            if warm_on():
                if _parallel_on():
                    warm_once(srv, make, snapshot, ready, parallel=True)
                else:
                    warm_once(srv, make, snapshot, ready)
            elif _READY and not on():
                reset()
            now = time.time()
            pause = min([10.0] + [max(1.0, _next(s, now) - now) for s in list(_READY)])
        except Exception:                                           # noqa: BLE001 - the next round tries again
            STATS["errors"] += 1
            pause = 10.0


def state():
    """For the admin page: what is kept and how much memory it takes."""
    now = time.time()
    return {"on": on(), "warm": warm_on(), **STATS, "warming_s": _POOL.status(), "cut": league_cut.state(), "waited": dict(WAITED), "mb": round(sum(_weight(e) for e in list(_READY.values())) / 2**20, 2),
            "leagues": {s: {"age_s": round(now - e["at"]), "board_age_s": round(now - e["snap_at"]), "kb": round(_weight(e) / 1024),
                            "text_kb": round(e["size"] / 1024), "servable": _why_not(s, e, now) or "yes"} for s, e in list(_READY.items())}}
