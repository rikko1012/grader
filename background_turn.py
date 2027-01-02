"""mem-1223 (SCOUT_ONE_HEAVY, default on; "0" = as before): one large background remake at a time over all sports.

A board answer, its picture list and the cards' price index each lay 60 to 150 MB of rows and texts side by side while they are made.
The NBA and the NFL pass, and the card index behind them, used to run at the same moment, so the peaks added up.

turn(most) lets the running one finish first, for at most `most` seconds, then goes on beside it: nothing is ever skipped and nothing can
wait for ever. Only a background thread calls it, as its first step and with no lock in its hand. A member's request never does."""
import os
import threading
import time
from contextlib import contextmanager

_ONE = threading.Lock()
STATS = {"turns": 0, "waited": 0, "beside": 0, "longest_s": 0.0}
_REFRESH = threading.Lock()
REFRESH_S = 8.0
REFRESHED = {"turns": 0, "waited": 0, "beside": 0, "longest_s": 0.0}


def on():
    return os.environ.get("SCOUT_ONE_HEAVY", "1").strip().lower() not in ("0", "false", "off", "no")


@contextmanager
def turn(most, *, demand=None):
    """-> True while this pass runs alone, False when it goes on beside another one."""
    with _alone(_ONE, STATS, most, demand=demand) as mine:
        yield mine


@contextmanager
def refresh():
    """mem-1224: the same for the shared answers server.shared remakes behind a reader who already has the last one. Several of them used
    to run at once (a board, its price sheet and +EV in the same minute: 2.2 to 3.5 GB, Dec 24), and the room they took stayed with the
    process. A lock of its own, because a refresh may start a pass that asks for turn(). Waits at most REFRESH_S, then goes on beside."""
    with _alone(_REFRESH, REFRESHED, REFRESH_S) as mine:
        yield mine


@contextmanager
def _alone(lock, stats, most, *, demand=None):
    if not on():
        yield False
        return
    t = time.monotonic()
    mine = lock.acquire(blocking=False)
    if not mine:
        stats["waited"] += 1
        if demand is None:
            mine = lock.acquire(timeout=max(0.0, most))
        else:
            # The board was safe to serve when it queued. A withdrawal can
            # change that before we get the turn. Use the ordinary zero-wait
            # policy once a real reader has joined this exact replacement.
            end = t + most
            while not mine and not getattr(demand, "demanded", False):
                left = end - time.monotonic()
                if left <= 0:
                    break
                mine = lock.acquire(timeout=min(RECHECK_S, left))
        stats["longest_s"] = max(stats["longest_s"], round(time.monotonic() - t, 2))
    stats["turns" if mine else "beside"] += 1
    try:
        yield mine
    finally:
        if mine:
            lock.release()


# mem-1226. A timeout on _ONE or _REFRESH used to let *every* waiter
# allocate at once. Check real process headroom after those waits. Never
# hold a lock while a caller waits for a related key, and never queue hits.
# A tab and the snapshots it calls share one reservation on the same thread.
LOCAL = threading.local()
COLD_WAIT_S = 3.0
RECHECK_S = .10
MAX_LEADERS = 3
_HEAVY = threading.BoundedSemaphore(MAX_LEADERS)
# The next board, card or price read can arrive just after a burst of warmers.
# A full set of optional leaders would otherwise block it before _WAITING sees it.
_OPTIONAL = threading.BoundedSemaphore(MAX_LEADERS - 1)
COUNTS = {"running": 0, "high": 0, "delayed": 0, "admitted": 0, "deferred": 0}
_WAITING = 0
_BOARD_WAITING = 0
_COUNTER_LOCK = threading.Lock()
_CAPACITY = []  # A primitive wake latch per blocked leader only. No request or result references.
_LOCK_CLOCK = time.monotonic
_HINT_ROOM = threading.Condition(_COUNTER_LOCK)
_HINT_WAITING = 0
HINT_WAIT_S = .35
_RESUME_CV = threading.Condition(_COUNTER_LOCK)
_RESUMING = 0
_YIELD_COUNT = 0
_BY_KIND = {"cold": {}, "optional": {}}
_COLD_FAILURES = {}
# These labels describe shared builds. A board may also be requested by another view.
_ROUTES = {"ws_sports": "board", "ws_expansion": "board", "ws_newsports": "board",
           "ws_period_listings": "period-listings", "ws_market_edge": "market-edge",
           "ws_market_sheet": "market-tools", "ws_pickem_ev": "pickem-ev",
           "ws_team_odds": "team-odds", "ws_card_books": "card-lines",
           "ws_more_props": "more-props", "ws_books": "book-board", "ws_books_cut": "book-board"}
_SPORTS = ("cs2", "lol", "dota", "valorant", "cod", "nba", "nfl", "nhl",
           "cbb", "cfb", "wnba", "mlb", "soccer", "tennis")
_KINDS = ("boards", "edge", "sheet", "cut", "ev", "cards", "grade", "prices")


def _row(kind, optional):
    # Called under _COUNTER_LOCK. Never retain request keys, routes or caller-supplied labels.
    group = _BY_KIND["optional" if optional else "cold"]
    label = kind if type(kind) is str and kind in _KINDS else "other"
    return group.setdefault(label, {})


def _add(row, event):
    row[event] = row.get(event, 0) + 1


def _wait_peak(row, started):
    row["max_wait_ms"] = max(row.get("max_wait_ms", 0), round(1000 * (time.monotonic() - started)))


def _failure_labels(key):
    # Read only the two fixed fields. Do not inspect filters, providers, players or revisions.
    if type(key) is not tuple or not key:
        return "other", "other"
    i = int(type(key[0]) is str and key[0] == "test_ns")
    if len(key) <= i or type(key[i]) is not str or len(key[i]) > 32 or key[i] not in _ROUTES:
        return "other", "other"
    route = _ROUTES[key[i]]
    if route in ("market-tools", "pickem-ev"):
        return route, "multi"
    sport = key[i + 1] if len(key) > i + 1 else None
    return route, sport if type(sport) is str and sport in _SPORTS else "other"


def cold_failure(kind, event, *, admission=False, key=None, reason=None):
    """One outer shared() result. A child used to build another answer isn't a second reader."""
    if (getattr(LOCAL, "building", False) or type(event) is not str or
            event not in ("leader_503", "joined_503", "cached_503", "wait_timeouts")):
        return
    route, sport = _failure_labels(key)
    cause = "wait" if event == "wait_timeouts" else "read_503"
    if admission:
        cause = reason if type(reason) is str and reason in ("capacity", "memory") else "admission_unknown"
    with _COUNTER_LOCK:
        row = _row(kind, False)
        _add(row, event)
        if admission:
            _add(row, "admission_503")
        if not getattr(LOCAL, "discovery", False):
            reasons = _COLD_FAILURES.setdefault(route, {}).setdefault(sport, {})
            _add(reasons.setdefault(cause, {}), event)


def more_retry():
    """Count exact attachment holds delivered separately from shared read failures."""
    with _COUNTER_LOCK:
        _add(_row("prices", False), "more_attachment_retry")


def sheet_delivery(event):
    """Fixed page outcomes alongside raw shared-build errors, never request or price details."""
    if type(event) is str and event in ("sheet_expired", "cut_expired", "revision_reused", "revision_unavailable", "partial_expiry"):
        with _COUNTER_LOCK:
            _add(_row("sheet", False), event)


def report():
    """Private counters since this process started. No per-request storage."""
    import build_mem
    measured = build_mem.report()
    with _COUNTER_LOCK:
        detail = {mode: {kind: dict(row) for kind, row in rows.items()} for mode, rows in _BY_KIND.items()}
        failures = {route: {sport: {cause: dict(counts) for cause, counts in reasons.items()}
                            for sport, reasons in sports.items()} for route, sports in _COLD_FAILURES.items()}
        return dict(COUNTS, cap=MAX_LEADERS, enabled=pressure_on(), by_class=detail,
                    cold_failures=failures, waiting_capacity=_WAITING, slot_yields=_YIELD_COUNT, measured=measured)


def _yield_on():
    return os.environ.get("SCOUT_RESTART_BOARDS_0101", "1").strip().lower() not in ("0", "false", "off", "no")


def slots_busy():
    """True when all heavy slots are occupied or another build is queued for one."""
    with _COUNTER_LOCK:
        return bool(_WAITING or COUNTS["running"] >= MAX_LEADERS)


def _reacquire_slot(optional):
    global _RESUMING
    with _COUNTER_LOCK:
        _RESUMING += 1
        try:
            while True:
                if _HEAVY.acquire(False):
                    if not optional or _OPTIONAL.acquire(False):
                        COUNTS["running"] += 1
                        COUNTS["high"] = max(COUNTS["running"], COUNTS["high"])
                        return
                    _HEAVY.release()
                    if _WAITING:
                        _wake_first()
                _RESUME_CV.wait(RECHECK_S)
        finally:
            _RESUMING -= 1


@contextmanager
def wait_turn():
    """Yield this thread's concurrency slot while sleeping on another flight or slow
    sports HTTP I/O, keeping its memory reservation intact. Re-acquires before resuming
    CPU/JSON work so peak concurrent builds stay capped at MAX_LEADERS."""
    global _YIELD_COUNT
    if (not pressure_on() or not _yield_on()
            or not getattr(LOCAL, "building", False)
            or getattr(LOCAL, "yielded", False)):
        yield
        return
    optional = bool(getattr(LOCAL, "optional", False))
    with _COUNTER_LOCK:
        COUNTS["running"] -= 1
        _YIELD_COUNT += 1
        if optional:
            _OPTIONAL.release()
        _HEAVY.release()
        if _WAITING:
            _wake_first()
        if _RESUMING:
            _RESUME_CV.notify_all()
        if _HINT_WAITING:
            _HINT_ROOM.notify_all()
    LOCAL.yielded = True
    try:
        yield
    finally:
        try:
            _reacquire_slot(optional)
        finally:
            LOCAL.yielded = False


def pressure_on():
    return on() and os.environ.get("SCOUT_WEB_HEADROOM", "1").strip().lower() not in ("0", "false", "off", "no")


@contextmanager
def discovery(*, first_hint=None):
    """Inventory reads can help populate the cache but never take its last build slot."""
    prior = getattr(LOCAL, "discovery", False)
    if not prior:
        LOCAL.discovery_deferred = False
        LOCAL.discovery_until = 0
        LOCAL.first_hint = first_hint
    LOCAL.discovery = True
    try:
        yield
    finally:
        LOCAL.discovery = prior
        if not prior:
            LOCAL.discovery_deferred = False
            LOCAL.discovery_until = 0
            LOCAL.first_hint = None


def hint_primary(key, flights, *, joining=False):
    first = getattr(LOCAL, "first_hint", None)
    return first and discovering() and first(key, flights, joining)


def hint_room(key, flights):
    """No shared event, memory reservation or permit is held while the tab waits."""
    global _HINT_WAITING
    if not hint_primary(key, flights):
        return False
    with _HINT_ROOM:
        _HINT_WAITING += 1
        try:
            _HINT_ROOM.wait_for(lambda: _WAITING or COUNTS["running"] < MAX_LEADERS - 1, HINT_WAIT_S)
        finally:
            _HINT_WAITING -= 1
        if _WAITING or COUNTS["running"] >= MAX_LEADERS - 1:
            return False
    return hint_primary(key, flights)


def discovered_busy(stale_until=0):
    if discovering():
        LOCAL.discovery_deferred = True
        LOCAL.discovery_until = stale_until


def discovery_stale():
    """A prior 200 is inside its original stale window on this thread."""
    return discovering() and time.time() < getattr(LOCAL, "discovery_until", 0)


def discovery_deferred():
    return discovering() and getattr(LOCAL, "discovery_deferred", False)


def discovering():
    return getattr(LOCAL, "discovery", False) and pressure_on()


def _take_slot(optional, kind):
    inventory = optional and discovering()
    with _COUNTER_LOCK:
        # New work can use a spare, never a slot due to an older member.
        # A selected board still comes ahead of prices, in board arrival order.
        ahead = _WAITING if optional or kind != "boards" else _BOARD_WAITING
        if ahead >= MAX_LEADERS or not _HEAVY.acquire(False):
            return False
        keep = ahead or inventory
        if keep:
            held = 0
            try:
                while held < keep:
                    if not _HEAVY.acquire(False):
                        _HEAVY.release()
                        return False
                    held += 1
            finally:
                for _ in range(held):
                    _HEAVY.release()
        if optional and not _OPTIONAL.acquire(False):
            _HEAVY.release()
            return False
        return True


def _wake_first():
    # Under _COUNTER_LOCK. The latch remembers a return even just before
    # the waiter parks. Coalesce returns, never wake the entire queue.
    if _CAPACITY and _CAPACITY[0].locked():
        _CAPACITY[0].release()


# keep-place-0102. Live 2027-01-02 01:42:41-01:43:43Z: one page asked for a first Market Edge answer a dozen times. Every try waited
# its 3 s, was refused and came back behind readers who had asked later. A refused answer now keeps the time it first asked:
# no longer wait, no extra slot, no extra memory, and boards still go first. SCOUT_KEEP_PLACE_0102=0: every try starts at the end.
PLACE_S, MAX_PLACES = 20., 200
_PLACES = {}    # answer key -> (when it first asked, its last refusal)
_ARRIVED = {}   # wake latch -> when that reader first asked, only while it waits


def _place(seat, now):
    """Under _COUNTER_LOCK. When this answer was first asked for, or now."""
    held = _PLACES.get(seat) if seat is not None else None
    return held[0] if held and now - held[1] < PLACE_S else now


def _keep_place(seat, since, now):
    """Under _COUNTER_LOCK, after a refusal for lack of a slot."""
    if seat is None or os.environ.get("SCOUT_KEEP_PLACE_0102", "1").strip().lower() in ("0", "false", "off", "no"):
        return
    if len(_PLACES) >= MAX_PLACES:
        for old in [k for k, v in _PLACES.items() if now - v[1] >= PLACE_S]:
            del _PLACES[old]
    if seat in _PLACES or len(_PLACES) < MAX_PLACES:
        _PLACES[seat] = (since, now)


def _wait_slot(kind, end, first):
    """One FIFO position through all rechecks. Never wait with a permit or a lock held."""
    global _WAITING, _BOARD_WAITING
    gate = threading.Lock()
    gate.acquire()
    board = kind == "boards"
    job = getattr(LOCAL, "job", None)
    progress = None
    with _COUNTER_LOCK:
        if first:
            COUNTS["delayed"] += 1
            _add(_row(kind, False), "delayed_capacity")
            if kind in ("cards", "edge") or (kind == "sheet" and getattr(LOCAL, "sheet_view", False)):
                progress = COUNTS["admitted"] - COUNTS["running"]
        since = getattr(LOCAL, "since", None)
        since = time.monotonic() if since is None else since
        at = _BOARD_WAITING if board else _WAITING
        while at > (0 if board else _BOARD_WAITING) and _ARRIVED.get(_CAPACITY[at - 1], since) > since:
            at -= 1
        _CAPACITY.insert(at, gate)
        _ARRIVED[gate] = since
        _WAITING += 1
        _BOARD_WAITING += int(board)
    try:
        while True:
            # Recheck immediately to cover a return before registration.
            with _COUNTER_LOCK:
                if _CAPACITY[0] is gate and _HEAVY.acquire(False):
                    return True
            left = end - time.monotonic()
            if left > 0 and job and job.poll():
                return False
            if left <= 0 and progress is not None:
                with _COUNTER_LOCK:
                    if COUNTS["admitted"] - COUNTS["running"] > progress:
                        # Keep the original single grace for real progress only.
                        grace = min(1.5, COLD_WAIT_S / 2)
                        end += grace
                        left += grace
                        if left > 0:
                            _add(_row(kind, False), "capacity_grace")
                progress = None
            if left <= 0:
                return False
            delay = min(RECHECK_S, left)
            if time.monotonic is _LOCK_CLOCK:
                gate.acquire(timeout=delay)
            else:
                # A simulated clock cannot advance inside a native lock wait.
                time.sleep(delay)
    finally:
        with _COUNTER_LOCK:
            head = _CAPACITY[0] is gate
            _CAPACITY.remove(gate)
            _ARRIVED.pop(gate, None)
            _WAITING -= 1
            _BOARD_WAITING -= int(board)
            # Two leaders can finish before the first waiter gets the CPU.
            if head and _CAPACITY and _HEAVY.acquire(False):
                _HEAVY.release()
                _wake_first()


def _small_turn(kind, started, waited):
    with _COUNTER_LOCK:
        row = _row(kind, False)
        _add(row, "answered_without_slot")
        if waited:
            _wait_peak(row, started)


@contextmanager
def first_board(run, seconds):
    """Only a detached first read has an independent reader deadline.
    Keep its place for that exact shared key while the page is still waiting.
    Never reserve a slot, borrow memory or restart the budget for another key.
    """
    mark = getattr(run, "primary", None)
    if not mark or os.getenv("SCOUT_FIRST_BOARD_ROOM_0102", "1") != "1":
        yield
        return
    before = getattr(LOCAL, "first_board", None)
    LOCAL.first_board = (mark[1], time.monotonic() + seconds - min(1., seconds / 4))
    try:
        yield
    finally:
        LOCAL.first_board = before


@contextmanager
def allocation(reserve_mb, *, optional=False, kind="other", failure_event=None, seat=None):
    """Limit only allocation *leaders*. Cache hits and coalesced readers take no permit.

    An optional refresh already handed back the current copy. A cold request
    gets a short chance for an earlier build to finish. A nested input must
    never queue behind its own caller. All limits are released on failure.
    LOCAL.job (team_turn.py): a reader whose answer may be made without a slot while it queues. It then leaves with no slot.
    """
    if not pressure_on():
        yield True
        return
    import membudget
    if getattr(LOCAL, "building", False):
        # A small parent can need a larger child. Increase only by the
        # difference, without competing with this thread for another slot.
        with membudget.optional_turn(reserve_mb) as allowed:
            if not allowed:
                with _COUNTER_LOCK:
                    COUNTS["deferred"] += 1
                    _add(_row(kind, optional or getattr(LOCAL, "optional", False)), "nested_memory")
                if failure_event is not None:
                    failure_event.refused = "memory"
            yield allowed
        return
    started = time.monotonic()
    end = started + (0 if optional else COLD_WAIT_S)
    capacity_end = end
    if not optional and kind == "boards" and seat is not None and COLD_WAIT_S > 0:
        first = getattr(LOCAL, "first_board", None)
        if first and first[0] == seat:
            capacity_end = max(end, first[1])
    waited = False
    job = None if optional else getattr(LOCAL, "job", None)
    seat = None if optional else seat
    with _COUNTER_LOCK:
        since = _place(seat, started)
    while True:
        if job and time.monotonic() <= end and job.poll():
            _small_turn(kind, started, waited)
            yield False
            return
        reason = "capacity"
        acquired = _take_slot(optional, kind)
        if not acquired and not optional and time.monotonic() < capacity_end:
            LOCAL.since = since
            try:
                acquired = _wait_slot(kind, capacity_end, not waited)
            finally:
                LOCAL.since = None
            waited = True
            if not acquired and job and job.answer is not None:
                _small_turn(kind, started, waited)
                yield False
                return
        if acquired:
            # Memory refusals always honor the original short backoff.
            capacity_end = end
            reason = "memory"
            admitted = False
            try:
                with membudget.optional_turn(reserve_mb) as allowed:
                    if allowed:
                        LOCAL.building = True
                        LOCAL.optional = optional
                        with _COUNTER_LOCK:
                            COUNTS["running"] += 1
                            COUNTS["high"] = max(COUNTS["running"], COUNTS["high"])
                            COUNTS["admitted"] += 1
                            admitted = True
                            _PLACES.pop(seat, None)
                            row = _row(kind, optional)
                            _add(row, "admitted")
                            if waited:
                                _wait_peak(row, started)
                        import build_mem
                        measured = build_mem.start(kind if type(kind) is str and kind in _KINDS else "other", reserve_mb)
                        try:
                            yield True
                        finally:
                            build_mem.end(measured)
                            LOCAL.building = LOCAL.optional = False
                        return
            finally:
                with _COUNTER_LOCK:
                    if admitted:
                        COUNTS["running"] -= 1
                    if optional:
                        _OPTIONAL.release()
                    _HEAVY.release()
                    if admitted and _WAITING:
                        _wake_first()
                    if _RESUMING:
                        _RESUME_CV.notify_all()
                    if _HINT_WAITING:
                        _HINT_ROOM.notify_all()
        left = end - time.monotonic()
        if left <= 0:
            with _COUNTER_LOCK:
                COUNTS["deferred"] += 1
                row = _row(kind, optional)
                _add(row, "deferred_" + reason)
                if reason == "capacity":
                    _keep_place(seat, since, time.monotonic())
                if (optional and kind == "boards" and reason == "capacity" and failure_event is not None
                        and getattr(LOCAL, "first_hint", None) and not _WAITING and COUNTS["running"] >= MAX_LEADERS - 1):
                    failure_event.hint_capacity = True
                if not optional:
                    _wait_peak(row, started)
            if failure_event is not None and not optional:
                failure_event.refused = reason
            yield False
            return
        if not waited:
            with _COUNTER_LOCK:
                COUNTS["delayed"] += 1
                _add(_row(kind, optional), "delayed_" + reason)
            waited = True
        time.sleep(min(RECHECK_S, left))
