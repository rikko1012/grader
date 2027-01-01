"""Team odds without a full-board slot (SCOUT_TEAM_TURN_0101, default on; "0" = as before).

A team-odds answer is a small join of two things that are mostly there already: a sport's board and a short price list. It used to take
one of the three full-board slots for it, and kept that slot while the prices were read or while somebody else built the board. In the
first minutes after a restart those slots are full, and the card was told "busy" after three seconds.

  - Slots full: the reader keeps its place in the ordinary queue. While it stands there the price list is read on its own thread, and
    the join is made the moment both inputs are in memory. After the ordinary wait it is refused as before. The read goes on, and fills
    the memory for the next reader.
  - A slot is free, but the board or the prices are still on their way: the slot goes back, and the reader waits for that input exactly
    as it did with the slot in its hand.

Limits: one price read per sport, READS in all (a reader waiting for another's board keeps one of them), each with its own memory room. Nothing starts here unless a full board still fits into
memory beside it. A provider's own limits (team_odds.poly_read, feedgate) are the same: this module only calls the same readers."""
import contextlib
import contextvars
import json
import os
import threading
import time
from datetime import datetime, timezone

READS = 3                  # price reads without a slot at one time, over all sports (as many as could run in the three slots)
SMALL_MB = 32              # a price read, or a join: each proven under this with the largest saved board and a 4.8 MB price file
BOARD_MB = 440             # the largest board turn: this much must stay free beside ours
HOLD_S = 900               # server.shared's own longest wait for somebody else's build
READ_MAX_S = 60.0          # upper bound waiting on a hung provider read (never hold a slot or 32 MB forever)
_PERMITS = threading.BoundedSemaphore(READS)
_LOCK = threading.Lock()
_READS = {}                # sport -> its running or just finished read
UNAVAILABLE = (503, b'{"error":"team_odds_unavailable"}')
OWN_JOIN = ("dota", "valorant", "cod", "nhl", "cbb", "cfb", "mlb", "wnba", "lol")      # the others have team_odds._local_cs2 / _local_games


def on():
    return os.environ.get("SCOUT_TEAM_TURN_0101", "1").strip().lower() not in ("0", "false", "off", "no")


class _Read:
    """One price read. `begun` tells whether it got its room, `done` is set whatever happens to it."""
    def __init__(self):
        self.begun, self.done = threading.Event(), threading.Event()
        self.result, self.failed, self.declined, self.ended = None, False, False, 0.


def _load(srv, sport):
    import team_odds
    if sport in team_odds.POLY:
        return team_odds.poly_read(sport, datetime.now(timezone.utc))
    got = team_odds.price_body(srv, sport)
    if got[0] != 200:
        raise RuntimeError("team prices unavailable")
    return got


def _run(srv, sport, read, room=None):
    """`room`: the caller's own, already counted; None: this read takes its own."""
    import membudget
    try:
        with (room or membudget.optional_turn(SMALL_MB)) as allowed:
            read.declined = not allowed
            read.begun.set()
            if allowed:
                read.result = _load(srv, sport)
    except BaseException:                    # noqa: BLE001 - whoever waits is told, whatever it was
        read.failed = True
    finally:
        read.ended = time.monotonic()
        _PERMITS.release()
        read.begun.set()
        read.done.set()


def _start(srv, sport, permit=False):
    """-> the one read of this sport (running, just over, or new), or None when none may start. `permit`: the caller has one, and its
    own room, for this read; it belongs to this call from here on, and the read is made on the caller's thread."""
    import membudget
    with _LOCK:
        read = _READS.get(sport)
        if read and not read.declined and (not read.done.is_set() or time.monotonic() - read.ended < srv.FAIL_KEEP):
            if permit:
                _PERMITS.release()
            return read
        if not permit and not _PERMITS.acquire(False):
            return None
        try:
            if not permit and not membudget.optional_room(BOARD_MB + SMALL_MB):
                _PERMITS.release()
                return None
            read = _READS[sport] = _Read()
            if not permit:
                threading.Thread(target=contextvars.copy_context().run, args=(_run, srv, sport, read), name="team-prices", daemon=True).start()
        except BaseException:                # no thread to be had: nobody may wait for it
            _READS.pop(sport, None)
            _PERMITS.release()
            return None
    if permit:
        _run(srv, sport, read, contextlib.nullcontext(True))
    read.begun.wait(1)
    return None if read.declined else read


def prices_in_memory(srv, sport):
    """The price list this answer may use as it is, or None. Never reads."""
    import team_odds
    now = time.time()
    if sport in team_odds.POLY:
        hit = team_odds._POLY.get(sport)
        if hit and 0 <= now - hit[0] < team_odds.POLY_EVERY_S:
            return hit
        read = _READS.get(sport)             # a read that failed hands out the last list: as good as an answer made of it, for as long
        return read.result if read and read.result and time.monotonic() - read.ended < team_odds.TTL else None
    with srv._RG:
        hit = srv._RESULTS.get(team_odds.price_key(sport))
    return (200, hit[2]) if hit and hit[1] == 200 and 0 <= now - hit[0] < 30 and now < hit[3] else None


def prices_for(srv, sport):
    """For a build that has its slot: the prices of a read that is running or was just made, never a second one. None: read as before."""
    with _LOCK:
        read = _READS.get(sport)
        if not read or read.declined or (read.done.is_set() and time.monotonic() - read.ended >= srv.FAIL_KEEP):
            return None
    if not read.done.wait(READ_MAX_S) or read.failed:
        raise RuntimeError("team prices unavailable")
    return None if read.declined else read.result


def board_key(sport):
    import units_all
    if sport == "cs2":
        return ("ws_board", units_all.key())
    if sport == "lol":
        return ("ws_lol", units_all.key())
    if sport == "dota":
        return ("ws_dota",)
    import board_handoff
    return board_handoff.primary_key(sport)


def own_reader(sport, record):
    """Only the site's own route: a caller with a reader of its own gets the ordinary turn."""
    import team_odds
    if sport == "cs2":
        import workspace_api
        return record is workspace_api.record_of
    return sport == "dota" or record is team_odds.index_record


class Job:
    """One cold team-odds answer and what it is still waiting for."""
    def __init__(self, srv, sport, snapshot, record, local=None):
        self.srv, self.sport, self.snapshot, self.record, self.local = srv, sport, snapshot, record, local
        self.key, self.answer, self.read, self.permit, self.tried, self.prices = board_key(sport), None, None, False, {}, None

    def _board(self):
        """-> ("ready", entry) when snapshot() would hand out the board at once, ("building", its event), or (None, None)."""
        now = time.time()
        with self.srv._RG:
            hit, event = self.srv._RESULTS.get(self.key), self.srv._INFLIGHT.get(self.key)
        if hit and hit[1] == 200 and len(hit) > 3 and now < hit[3] - 1:
            if self.sport in ("soccer", "tennis"):
                import units_all
                import workspace_expansion as we
                if we._refresh_required(we._SNAP.get(self.sport), units_all.key(), now + 1):
                    return ("building", event) if event else (None, None)
            return "ready", hit
        return ("building", event) if event else (None, None)

    def _matches(self):
        import team_odds
        import workspace_api as api
        snap = api._SNAP if self.sport == "cs2" else api._adapter(self.sport)._SNAP
        if self.sport not in ("cs2", "lol", "dota"):
            snap = (snap or {}).get(self.sport)
        return bool(snap and team_odds.events_of(self.sport, snap, self.record))

    # ------------------------------------------------------------------------------------------ in the queue (slots full)

    def poll(self):
        """Called between the looks at the queue: True once the answer is there. Starts the price read, never waits for it."""
        if self.answer is not None:
            return True
        try:
            state, entry = self._board()
            if state != "ready" or not self._matches():
                return False                                   # a board without matches never asked for prices
            prices = prices_in_memory(self.srv, self.sport)
            if prices is None:
                if self.read is None:
                    self.read = _start(self.srv, self.sport)
                return False
            seen = id(entry), id(prices[1])
            if self.tried.get(seen, 0) >= 3:
                return False
            self.tried[seen] = self.tried.get(seen, 0) + 1
            self.answer = small_join(self.srv, self.sport, self.record, entry, prices) if self.sport in OWN_JOIN else self.local()
        except Exception:                    # noqa: BLE001 - the ordinary turn answers
            return False
        return self.answer is not None

    # ------------------------------------------------------------------------------------------ with a slot in the hand

    def waiting(self):
        """May the slot go back? Only while an input is surely being made elsewhere, or when nothing but the small join is left."""
        try:
            state, got = self._board()
            if state == "building":
                # A board that is still queueing can be refused, and then it is our turn to build it: the slot stays.
                self.permit = bool(getattr(got, "admitted", False)) and _PERMITS.acquire(False)      # for the read that follows
                return self.permit
            if state != "ready" or not self._matches():
                return False
            self.prices = prices_in_memory(self.srv, self.sport)
            if self.prices is None:
                if self.read is not None and not self.read.declined and not self.read.done.is_set():
                    return True
                with _LOCK:
                    existing = _READS.get(self.sport)
                    if existing and not existing.declined and (
                            not existing.done.is_set() or time.monotonic() - existing.ended < self.srv.FAIL_KEEP):
                        self.read = existing
                        return True
                self.permit = _PERMITS.acquire(False)
                return self.permit
            return True
        except Exception:                    # noqa: BLE001
            return False

    def finish(self):
        """The slot is back. The same steps in the same order as with the slot in the hand: the board, then the prices, then the join."""
        import membudget
        import team_odds
        end = time.monotonic() + HOLD_S
        try:
            with membudget.held_room(SMALL_MB):
                while True:
                    state, got = self._board()
                    if state != "building" or time.monotonic() >= end:
                        break
                    got.wait(.25)
                snap = self.snapshot()           # there at once; after a failed build it is the last good one, or none
                prices = None
                if snap and team_odds.events_of(self.sport, snap, self.record):
                    prices = self.prices or prices_in_memory(self.srv, self.sport)
                    if prices is None:
                        if self.read is None or (self.read.done.is_set() and time.monotonic() - self.read.ended >= self.srv.FAIL_KEEP):
                            permit, self.permit = self.permit, False
                            self.read = _start(self.srv, self.sport, permit)
                        wait_s = min(READ_MAX_S, max(0., end - time.monotonic()))
                        if (self.read is None or not self.read.done.wait(wait_s)
                                or self.read.failed or self.read.declined or self.read.result is None):
                            return UNAVAILABLE
                        prices = self.read.result
                return 200, team_odds.encode(team_odds.payload(self.srv, self.sport, snap, self.record, prices=prices))
        except Exception:                        # noqa: BLE001 - what the build itself says of any error
            return UNAVAILABLE
        finally:
            self.close()

    def close(self):
        if self.permit:
            self.permit = False
            _PERMITS.release()


def small_join(srv, sport, record, entry, prices):
    """team_odds._local_games for the sports it does not cover: only a fresh pair that nobody is replacing, never an empty answer."""
    import membudget
    import smoke_ns
    import team_odds
    import units_all
    import workspace_api as api
    if smoke_ns.active():
        return None
    adapter, key = api._adapter(sport), board_key(sport)
    keep = {"lol": 5, "dota": 60}.get(sport, 20)
    whole = sport in ("lol", "dota")
    snap = adapter._SNAP if whole else adapter._SNAP.get(sport)
    if not snap or not 0 < len(snap["index"]) <= 16000:
        return None
    index, body, ua = snap["index"], snap["body"], units_all.key()

    def current():
        now = time.time()
        if ((adapter._SNAP if whole else adapter._SNAP.get(sport)) is not snap or snap["index"] is not index or snap["body"] is not body
                or units_all.key() != ua or (sport == "lol" and snap.get("ua") != ua)
                or any(snap.get(k) is not None and snap[k] <= now for k in ("price_due", "quote_until"))
                or (snap.get("built_at") is not None and sport != "dota" and sport != "lol"
                    and not 0 <= now - snap["built_at"] <= adapter.SNAPSHOT_MAX_AGE_S)):
            return False
        with srv._RG:
            return (srv._RESULTS.get(key) is entry and entry[2] is body and 0 <= now - entry[0] < keep and now < entry[3]
                    and key not in srv._INFLIGHT and ("!fail", key) not in srv._RESULTS)

    if not current() or (sport == "lol" and len(prices[1]) > team_odds._MAX_PRICES):
        return None
    with membudget.optional_turn(SMALL_MB) as room:
        if not room or not membudget.optional_room(BOARD_MB + SMALL_MB):
            return None
        chosen = {}
        events = team_odds.board_events(snap, record, selected=chosen)
        doc = team_odds.payload(srv, sport, snap, record, prices=prices, events=events)
        now = datetime.now(timezone.utc)
        for eid, quote in doc["events"].items():
            event = chosen[eid]
            lock = team_odds._ts(event.get("lock_utc"))
            if (event.get("status") not in (None, "scheduled") or team_odds._ts(event["start_utc"]) <= now or (lock and lock <= now)
                    or not team_odds._ts(quote["seen_at"]) <= now < team_odds._ts(quote["expires_at"])):
                return None
        out = team_odds.encode(doc) if doc["events"] else None
        return (200, out) if out and current() else None


def reset():
    with _LOCK:
        _READS.clear()
