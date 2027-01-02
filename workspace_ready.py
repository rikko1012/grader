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
The withdrawal check reads only published listing metadata. No board body is opened to decide whether to serve it.

warm_forever: a sport a member asked for within ASKED_S keeps its answer (and its picture list) made in the background, so the first
open after a quiet minute does not pay for the whole build. Both sports count as asked for at a start, so the first member after a
release does not wait either. No read for a sport nobody opened."""
import contextvars
from contextlib import contextmanager, nullcontext
import os
import threading
import time
from typing import NamedTuple

import background_turn
import board_nowait
import membudget

SPORTS = ("nba", "nfl")
FRESH_S = 15.0           # an answer older than this is served and made again behind it (5 s kept one of the two processors busy, Dec 23)
ASKED_S = 1800           # how long after the last ask a sport stays warm
LEAD_S, LEAST_S = 12.0, 5.0   # an answer that ends within LEAD_S is made again before it ends, never sooner than LEAST_S after the last
WARM_AGE_S = 35.0        # the warm pass makes an answer again at this age (the snapshot may be served until 80 s)
WARM_EVERY_S = 5.0
AGAIN_S = 15.0           # an answer that cannot be served although a pass just made it: the warm pass tries again after this long
PRICES_S = 90.0          # an answer whose price sources published again is served no longer than this. 45 s (Dec 22) ended it before the
#                          warm pass had made the next one, and whoever opened a quiet board just then waited for the whole build
CUT_FIRST_S = 10.0       # the small first page is cut from a corrected board at most this often without being asked for (0.4 to 0.9 s each)
GRACE_S = 45.0           # an answer that ended this recently is still served while the next one is made (SCOUT_BOARD_GRACE=0: never), ...
BOARD_S = 110.0          # ... never on a board older than this (a slip check refuses a board at 120 s)
SOFT = ("price or list ended", "board too old", "price source gone", "newer prices")   # a switch or a hold counts at once
WAIT_NEW_S = 15.0        # a pass waits at most this long for the running board build
FAIL_S = 5.0
TURN_S = 4.0             # the picture list lets another sport's pass finish first for at most this long, then it goes on beside it
TURN_MAX_S = 30.0        # ... and a board pass this long, while its kept answer is still good (_patience)
_READY, _RUNNING, _ASKED, _FAILED, _ENDED = {}, {}, {}, {}, {}
_TRIED = {}              # when the first pass a reader asked for was over (start-1223)
_CARD_READ = {}          # at most one (generation, analysis timestamp) per league, never a card or a board
WAITED = {}              # why a reader had to wait for a board -> how often (admin page)
_GUARD = threading.Lock()
ONE = threading.Lock()   # boards-1223: one remake at a time over all sports (league_ready's thread takes it too); no reader waits for it
_BEHIND = threading.local()
_PANELS = {}       # sport -> (last observation, token hash, changed at, count, last interval)
_PANEL_LOCK = threading.Lock()
_PANEL_WAKE = threading.Event()
_NO_BOARD = object()
_CUT_AT = {}       # sport -> when the first page was last made from a corrected board
_KEEP = {s: threading.Lock() for s in SPORTS}    # one hash + compression per new answer, however many readers made it at once
STATS = {"served": 0, "late": 0, "carried": 0, "inline": 0, "refreshed": 0, "same": 0, "errors": 0, "last_s": None,
         "joined": 0, "deferred": 0, "superseded": 0, "unkept": 0, "early_pulls": 0,
         "panel_stops": 0, "hold_stops": 0}


@contextmanager
def reporting(run, stage):
    """Only the owner of this particular event can advance its stage."""
    previous = getattr(_BEHIND, "flight", None)
    _BEHIND.flight = run
    try:
        phase(stage)
        yield
    finally:
        _BEHIND.flight = previous


def phase(name):
    run = getattr(_BEHIND, "flight", None)
    if run is not None:
        run.stage = name


def _observe_panel(sport, token, now):
    # Admin-only measurements. Do not retain the prices or use these
    # observations to decide whether a board is safe to send.
    try:
        sig = hash(token)
    except TypeError:
        return
    with _PANEL_LOCK:
        last, prev, at, changes, gap = _PANELS.get(sport, (now, sig, None, 0, None))
        if now >= last:
            if sig != prev:
                gap = round(now - at, 2) if at is not None else None
                at, changes = now, changes + 1
            _PANELS[sport] = now, sig, at, changes, gap


def on():
    return os.environ.get("SCOUT_BOARD_READY", "1").strip().lower() not in ("0", "false", "off", "no")


def warm_on():
    """SCOUT_BOARD_READY_WARM=0: no background pass for a quiet board (the first open after a quiet minute waits, as before)."""
    return on() and os.environ.get("SCOUT_BOARD_READY_WARM", "1").strip().lower() not in ("0", "false", "off", "no")


def reset():
    _PANEL_WAKE.clear()
    board_nowait.reset()
    try:
        import boot_boards
        boot_boards.reset()
    except Exception:
        pass
    with _PANEL_LOCK:
        _PANELS.clear()
    with _GUARD:
        for d in (_READY, _RUNNING, _ASKED, _FAILED, _ENDED, _TRIED, _CARD_READ, _CUT_AT, WAITED):
            d.clear()


def _sources(sport, now):
    """(everything that must be equal, the price sources that have prices, their publications). A newer publication of the same source is
    an ordinary refresh (PRICES_S); a source that is gone (withdrawn, expired, switched off) is not."""
    import self_audit
    import supplemental_quotes as sq
    import units_all
    switches, pickem, secondary, member, sleeper = sq._inputs(sport, now)
    env = tuple(os.environ.get(k) for k in ("SCOUT_RESEARCH_1220", "SCOUT_PRICE_COMPARISON", "SCOUT_PERIOD_LISTINGS", "SCOUT_MARKET_COLUMN",
                                            "SCOUT_GRADE_EVERY", "SCOUT_ZERO_UNSUPPORTED_HISTORY"))
    if sport == "cbb":
        env += (os.getenv("SPORTS_CBB_DFS_BOXES_0101", "1") == "1",)
    if sport in ("nfl", "nba"):
        import nfl_listing_prices as lp
        token = lp.token(now, sport)
        _observe_panel(sport, token, now)
        env += (token,)
    have = {x[0] for x in pickem or ()} | ({"secondary"} if secondary else set()) | ({"sleeper"} if sleeper else set())
    auditing = self_audit.enabled()
    if auditing and not self_audit._STATE["loaded"]:
        # The first board also reads the persisted holds. Load them before
        # stamping its generation, or even an empty file retires that board.
        self_audit.holds_of(sport)
    return (switches, member, env, units_all.key(), auditing, self_audit._STATE["gen"]), have, (pickem, secondary, sleeper)


def _end(srv, e):
    """When the kept answer stops being served: its own deadlines or the age limit of the board under it."""
    import workspace_sports as ws
    return min(e["until"], e["snap_at"] + ws.BOARD_TTL + (srv._board_stale(("ws_sports",)) or 0))


class _ListingBasis(NamedTuple):
    gen: int
    at: float
    omitted: frozenset
    pending: frozenset
    analysis: float = 0.0


def _analysis(snap):
    """The worker's projection instant. A listing poll or a local cache renewal is not a new forecast."""
    import workspace_sports as ws
    stamp = ws._ts(snap.get("as_of"))
    return stamp.timestamp() if stamp else 0.0


def opened(sport, published):
    """Called only after the card was rechecked against both publications. A board re-read must
    not return the earlier forecast for an unchanged price. Share the ordinary bounded repair
    with any in-progress renewal. No work is scheduled by the card itself."""
    import workspace_sports as ws
    import workspace_listings as wl
    snap, view = published
    if (sport not in SPORTS or ws._SNAP.get(sport) is not snap or wl.LIVE.get(sport) is not view
            or not snap.get("gen") or snap["gen"] != view.get("gen")):
        return
    stamp = _analysis(snap)
    if 0 < stamp <= time.time():
        with _GUARD:
            if ws._SNAP.get(sport) is snap and wl.LIVE.get(sport) is view:
                _CARD_READ[sport] = (snap["gen"], stamp)


def promoted(sport, book, rid, wait_for_merge=None):
    """An exact old listing has become a primary. Retire the older board, never substitute a card."""
    if (sport != "nba" or book != "prizepicks" or not on()
            or os.environ.get("SCOUT_PP_PROMOTION_1229", "1") == "0"):
        return
    old = _READY.get(sport)
    proof = (old or {}).get("pp_sources", {}).get(rid)
    if not proof:
        return
    import json
    import self_audit
    import workspace_listings as wl
    import workspace_sports as ws
    try:
        basis, now = old["listing_basis"], time.time()
        primary, seen, terms = proof
        if not basis or _earlier(sport, basis, now) or not 0 <= now - seen < wl.FRESH:
            return
        snap, key = ws._SNAP.get(sport), (book, primary)
        if (not snap or not basis.gen < snap["gen"] or not 0 < basis.analysis < _analysis(snap) <= now
                or not 0 <= now - snap["at"] < ws.BOARD_TTL or key not in snap["index"]):
            return
        x = snap["index"][key]
        record = json.loads(x["rec"])
        if ws.row_id_of(book, x["r"]) != primary or wl.promotion_terms(record) != terms:
            return
        pending = wl.LIVE.get(sport)
        if wait_for_merge and (not pending or pending.get("gen") != snap["gen"]):
            wait_for_merge(snap["gen"])  # once, only an already active merge
        now = time.time()
        pin = ws.current_line(sport, book, primary)
        if not pin or pin[0] is not snap:
            return
        view = pin[1]
        if (not 0 <= now - seen < wl.FRESH or not basis.at <= view["at"] <= now or (book, rid) in view["cards"]
                or self_audit.held_key(sport, book, primary) or self_audit.held_key(sport, book, rid)):
            return
        rec = wl.confirm(sport, book, primary, {"record": record}, view=view)["record"]
        stamp = wl._ts(rec["offer"]["seen_at"])
        if (not seen < stamp <= now or now - stamp >= wl.FRESH or wl.promotion_terms(rec) != terms
                or len(old["body"]) > 2 * wl.MAX_BYTES or b'"offer_id":"' + rid.encode("ascii") + b'"' not in old["body"]):
            return
        # A miss is never proof. Only this independent, still current primary
        # advances the ordinary board cutoff. No read is started here.
        live = ws.current_line(sport, book, primary)
        if _READY.get(sport) is old and live and live[0] is snap and live[1] is view:
            opened(sport, pin)
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError):
        return


def _earlier(sport, basis, now):
    seen = _CARD_READ.get(sport)
    if not (basis and seen and basis.gen < seen[0] and 0 < basis.analysis < seen[1] <= now):
        return False
    import workspace_sports as ws
    snap = ws._SNAP.get(sport) or {}
    # A service reset or an explicit older publication must not poison subsequent generations.
    return (snap.get("gen") or 0) >= seen[0] and _analysis(snap) >= seen[1]


def _basis(snap, listing):
    """Remember which exact (app, id) removals the board already incorporates. Never retain the listing or its body."""
    if not snap or snap.get("gen") is None:
        return None
    v = listing or {}
    omitted = frozenset(v.get("omit") or ())
    return _ListingBasis(snap["gen"], v.get("at", 0), omitted, frozenset(v.get("missing") or ()) - omitted, _analysis(snap))


def withdrawn(sport, basis, now):
    """A retired primary or forecast can also supply the projection on a different row."""
    if _earlier(sport, basis, now):
        return True
    if basis is None:
        return False
    import workspace_listings as wl
    v = wl.LIVE.get(sport)
    if not v or not v.get("omit") or basis.omitted.issuperset(v["omit"]):
        return False
    gen = v.get("gen")
    if (gen is None or gen < basis.gen or not basis.at <= v.get("at", -1) <= now < v.get("stop", 0)
            or now - v["at"] >= wl.NOW_S or not wl.enabled()):
        return False
    if gen == basis.gen:
        return True    # 'omit' only contains primary keys from this same index. A first absence or payout edit never enters it.
    # A newer primary may carry unrelated offers. Only a pending exact key on the retained board proves an overlap.
    import workspace_sports as ws
    return (ws._SNAP.get(sport) or {}).get("gen") == gen and not basis.pending.isdisjoint(v["omit"])


class Superseded(Exception):
    """A confirmed removal, funding price or hold retired a build in progress."""


class _PanelRead:
    """One assembly only. No cross-request proof or extra board copies."""
    guard = grade = tail = None

    def __init__(self, sport, src, retry=False):
        self.sport, self.src, self.retry = sport, src, retry
        self.previous = id(_READY.get(sport))

    def start(self, guard, panel, snap, listing):
        # The snapshot can start a price refresh. Only the panel captured
        # BEFORE grading may differ from the original switch/hold receipt.
        same, have, prices = self.src
        # A missing panel can mean a disabled source or a withdrawal.
        if (not panel or not listing or len(same) != 6 or not same[2][-1]
                or (not self.retry and same[2][-1] == panel)):
            return
        # Joined readers must check their own delivery even on a timed-out
        # wait. Keep no board or price data on the event.
        flight = getattr(_BEHIND, "flight", None)
        if flight is not None:
            flight.panel_changed = True
        import grade_every
        self.guard, self.panel = guard, panel
        self.snap, self.listing = snap, listing
        self.raw = id(snap.get("body")), id(listing.get("body"))
        self.stamp = grade_every._proof_stamp(self.sport)
        self.src = (same[:2] + (same[2][:-1] + (panel,),) + same[3:], have, prices)

    def check(self, snap, listing, base, body, now):
        import grade_every
        import supplemental_quotes as sq
        import workspace_listings as wl
        import workspace_sports as ws
        key = self.sport, None
        hit = grade_every._OUT.get(key)
        if (not self.grade or not hit or self.grade != (id(hit), hit.get("id"), id(hit.get("src")), id(base))
                or hit.get("body") is not base or hit.get("failures") or hit.get("listing_panel") != self.panel
                or hit.get("listing_sport") != self.sport
                or snap is not self.snap or ws._SNAP.get(self.sport) is not snap
                or listing is not self.listing or wl.LIVE.get(self.sport) is not listing
                or self.raw != (id(snap.get("body")), id(listing.get("body")))
                or not wl.enabled() or listing.get("gen") != snap.get("gen") or now >= listing["stop"]
                or not 0 <= now - listing["at"] < wl.READ_TTL
                or not 0 <= now - snap["at"] < ws.BOARD_TTL
                or any(d is not None and now >= d for d in (listing.get("hold"), listing.get("proof_until"),
                                                            snap.get("price_due"), snap.get("exchange_due")))
                or not self.guard() or self.stamp != grade_every._proof_stamp(self.sport)
                or not grade_every.enabled() or not grade_every._made(hit, hit["src"], key)
                or grade_every._OUT.get(key) is not hit):
            raise Superseded()
        if body is not base:
            cur, tail = sq.CACHE.get(self.sport), grade_every._OUT.get((self.sport, "+"))
            if (not cur or cur[0] is not base or cur[5] is not grade_every.origin(self.sport, body)
                    or not tail or tail.get("id") is None or tail.get("body") is not body
                    or tail.get("failures") or not grade_every._proof_fresh(tail)):
                raise Superseded()
            receipt = id(tail), tail.get("id"), id(tail.get("src"))
            if self.tail is not None and self.tail != receipt:
                raise Superseded()
            self.tail = receipt


def panel_grade(guard, held, body):
    """Pin the exact successful grade before comparison work starts."""
    read = getattr(_BEHIND, "check_listing", None)
    if not isinstance(read, _PanelRead) or read.guard is not guard:
        return
    import grade_every
    hit = grade_every._OUT.get((read.sport, None))
    if (not hit or hit.get("failures") or hit.get("id") is None or hit.get("src") is not held
            or hit.get("body") is not body or hit.get("listing_panel") != read.panel
            or hit.get("listing_sport") != read.sport):
        raise Superseded()
    read.grade = id(hit), hit["id"], id(held), id(body)


def listing_guard(sport, listing, snap):
    """Only the ready-board path can abandon an obsolete pass and retry.

    Freeze the exact inputs after the snapshot and its inventory arrive. The
    ordinary comparison feeds may update without invalidating a grade. A
    changed period price receipt or a new hold retires the whole answer.
    """
    if not getattr(_BEHIND, "check_listing", False):
        return lambda: True
    import nfl_listing_prices as lp
    import self_audit
    basis = _basis(snap, listing)
    if board_nowait.on(sport):
        # A withdrawal, a hold or a new price panel is worked into the finished bytes (board_nowait). Only an older forecast is not.
        return lambda: not _earlier(sport, basis, time.time())
    holds, panel = self_audit.gen(), lp.token(time.time(), sport)

    def current():
        now = time.time()
        if withdrawn(sport, basis, now):
            return False
        if self_audit.gen() != holds:
            STATS["hold_stops"] += 1
            return False
        if lp.token(now, sport) != panel:
            STATS["panel_stops"] += 1
            return False
        return True

    read = _BEHIND.check_listing
    if isinstance(read, _PanelRead) and read.sport == sport:
        read.start(current, panel, snap, listing)
    return current


def _make_checked(srv, sport, make, read=True):
    previous = getattr(_BEHIND, "check_listing", False)
    _BEHIND.check_listing = read
    try:
        return make(srv, sport)
    finally:
        _BEHIND.check_listing = previous


def _assembly(srv, sport, make, panel_retry=False):
    began = time.time()
    src = _sources(sport, began)
    if board_nowait.on(sport):
        src = board_nowait.sources(sport, src, began)
        return (*_make_checked(srv, sport, make), src)
    if os.environ.get("SCOUT_BOARD_PANEL_PROOF_1231", "1") != "1":
        return (*_make_checked(srv, sport, make), src)
    read = _PanelRead(sport, src, panel_retry)
    try:
        answer = _make_checked(srv, sport, make, read)
    except Superseded as exc:
        exc.panel_changed = bool(read.guard)
        raise
    return (*answer, read if read.guard else src)


def _panel_answer(srv, sport, previous=None):
    """Only a newly published, independently current answer. No stale grace or transient bytes."""
    import workspace_sports as ws
    e = _READY.get(sport)
    if e is None or id(e) == previous:
        return None
    now = time.time()
    if (_why_not(srv, sport, e, now) or e["gen"] != (ws._SNAP.get(sport) or {}).get("gen")
            or (e.get("proof_until") is not None and now >= e["proof_until"])
            or withdrawn(sport, e.get("listing_basis"), now) or _READY.get(sport) is not e):
        return None
    return e


def _why_not(srv, sport, e, now):
    """None while the kept answer may be served, else the reason a reader waits for a new one."""
    import workspace_sports as ws
    if e is None:
        return "none yet"
    snap = ws._SNAP.get(sport) or {}
    if snap.get("body") is None or snap["gen"] < e["gen"] or now < e["at"]:
        return "board replaced"
    if _earlier(sport, e.get("listing_basis"), now):
        return "forecast replaced"
    if e.get("nowait"):
        return _against(srv, sport, e, now)
    if withdrawn(sport, e.get("listing_basis"), now):
        return "offer withdrawn"                      # a hard stop even if a price deadline also just passed
    same, have, prices = _sources(sport, now)
    if same != e["same"]:
        return "switch or hold changed"
    if now >= _end(srv, e):
        return "price or list ended" if now >= e["until"] else "board too old"
    if not e["have"] <= have:
        return "price source gone"
    return "newer prices" if now - e["at"] >= PRICES_S and prices != e["prices"] else None


def _renewed_clock(sport, e, now):
    """Use a recent, unchanged primary *and* view publication during renewal.

    Both ETags returned 304. The already published index is still exactly
    the one we graded. This can cover a slow assembly of that same board,
    never a failed poll, a replacement or a new generation. Leave every
    price, proof, list, audit and per-row clock alone. The original time
    still governs when the warmer starts, including after a successful poll.
    """
    at = e["snap_at"]
    if (now - at < BOARD_S or now - at >= BOARD_S + 60 or sport not in SPORTS
            or os.environ.get("SCOUT_CONFIRMED_MAJOR_0102", "1") != "1"):
        return at
    import workspace_sports as ws
    snap = ws._SNAP.get(sport) or {}
    chain = snap.get("_poll_chain")
    b = e.get("nowait")
    if not chain or not isinstance(b, board_nowait.Major):
        return at
    seen = snap.get("at")
    if (not snap.get("body") or b.index != id(snap.get("index"))
            or b.gen != e["gen"] or snap.get("gen") != e["gen"]
            or not isinstance(chain, tuple) or len(chain) != 4
            or chain[1:] != (seen, e["gen"], None) or not isinstance(chain[0], tuple)
            or len(chain[0]) != 2 or chain[0][1] is not None
            or type(chain[0][0]) not in (int, float) or type(seen) not in (int, float)
            or not 0 < chain[0][0] <= at < seen <= now or now - seen >= ws.BOARD_TTL + 60):
        return at
    return seen


def _against(srv, sport, e, now):
    """nowait-1231: what stands against the WHOLE kept answer. Everything that concerns single lines is noted in e["nowait"] and taken out
    of the bytes by board_nowait.deliver, without which no such answer goes out."""
    b = e["nowait"]
    same, have, _ = _sources(sport, now)
    if board_nowait.standing(same) != board_nowait.standing(e["same"]):
        return "switch or hold changed"
    if b.dead or now - _renewed_clock(sport, e, now) >= BOARD_S:              # nothing is compared for a board that cannot go out
        return b.dead or "board too old"
    if not e["have"] <= have:
        board_nowait.drop_tail(b)
    return b.dead if b.look(now, same) else "changed during build"


def _deliver(srv, sport, e, first=True):
    """The answer as it may be sent now. Anything but a board_nowait answer was already decided by the rules of before."""
    if not isinstance(e, dict) or "same" not in e or not e.get("nowait"):
        return e
    now = time.time()
    seen = _renewed_clock(sport, e, now)
    # Always validate the original against live state after a cut. The local
    # copy only supplies the limit, never an updated source timestamp.
    local = e if seen == e["snap_at"] else dict(e, snap_at=seen)
    got = board_nowait.deliver(srv, local, lambda at: _why_not(srv, sport, e, at), now)
    if got is local:
        got = e
    if first and got is not None and got is not e and not got.get("noted") and got["made"] - _CUT_AT.get(sport, 0) >= CUT_FIRST_S:
        got["noted"], _CUT_AT[sport] = True, got["made"]    # the first page is cut from what members are sent. Between two: when asked (preview)
        _note_cut(srv, sport, e, got)
    return got


def _note_cut(srv, sport, e, got):
    try:
        import board_first
        b, same = e["nowait"], got is e
        snap = {"at": e["snap_at"], "gen": e["gen"], "listing_basis": e["listing_basis"], "portraits": e.get("portraits"),
                "nowait": (b, None if same else got["serial"])}
        return board_first.note(srv, sport, got["body"], snap, (e["same"], e["have"]), min(b.first, e["until"]) if same else got["until"])
    except Exception:                                   # noqa: BLE001 - never the board's problem
        STATS["errors"] += 1
        return False


def preview(srv, sport):
    """The first page is asked for and there is none: from the board in hand, when it can be sent, before a new one is built for it."""
    e = _READY.get(sport)
    got = _deliver(srv, sport, e, first=False) if e is not None and e.get("nowait") else None
    return got is not None and _note_cut(srv, sport, e, got)


def pack_ok(srv, sport, pack, now):
    """May the first page made from (Board, change) still be shown? Any later change of a line = no: its counts are of the whole board."""
    b, serial = pack["nowait"]
    if b.dead:
        return False
    try:
        same, have, _ = _sources(sport, now)
        if (board_nowait.standing(same) != board_nowait.standing(pack["same"]) or not pack["have"] <= have
                or _earlier(sport, pack.get("listing_basis"), now)):
            return False
        return b.look(now, same) and not b.dead and (b.serial == serial if serial is not None else b.clean == b.serial and now < b.first)
    except Exception:                                   # noqa: BLE001 - not proved = not shown
        STATS["errors"] += 1
        return False


def _lead_time():
    return min(20.0, max(LEAD_S, 1.5 * (STATS["last_s"] or 0)))


def _due(srv, sport, e, now, age):
    """Time to make the next answer: this one has its age, or it ends before another pass would be done. One pass at most every LEAST_S,
    also when a pass could not be kept."""
    if now - _ENDED.get(sport, 0) < LEAST_S or now < _FAILED.get(sport, 0):
        return False
    old = now - e["at"]
    return old >= age or old >= LEAST_S and now >= _end(srv, e) - _lead_time()


def _late_ok(e, why, now):
    """Dec 23, 2026: a price that ended while the server was busy made whoever opened the board wait 13 to 38 s for the next build. They
    get the board of a moment ago, each row with its own read time, and the new one as soon as it is made."""
    return (why in SOFT and now - e["until"] < GRACE_S and now - e["snap_at"] < BOARD_S
            and (e.get("proof_until") is None or now < e["proof_until"])
            and os.environ.get("SCOUT_BOARD_GRACE", "1").strip().lower() not in ("0", "false", "off", "no"))


def answer(srv, sport, make):
    """-> {"body", "etag", "br"} to send ("br" None = not made here), or None = there is no board."""
    if not board_nowait.on() and _READY.get(sport) is not None:
        return _any_answer(srv, sport, make)
    import board_handoff
    with board_nowait.within(board_handoff.FIRST_WAIT_S):    # all waits of this reader together: for a comparison, a copy and a build
        return _any_answer(srv, sport, make)


def _any_answer(srv, sport, make):
    e = _READY.get(sport)
    if e is None or not e.get("nowait"):
        got = _answer(srv, sport, make)
    else:
        now = _ASKED[sport] = time.time()
        got = _deliver(srv, sport, e)
        if got is not None:
            _cards(srv, sport)
            if _due(srv, sport, e, now, FRESH_S):
                _start(srv, sport, make)
            STATS["served"] += 1
            return got
        import board_handoff
        try:
            got = _replacement(srv, sport, make, _why_not(srv, sport, e, time.time()) or "changed during build", e)
        except board_handoff.NotYet:
            got = _deliver(srv, sport, e)                    # its copy may have become ready meanwhile
            if got is None:
                raise
            return got
        _cards(srv, sport)
    sent = _deliver(srv, sport, got)
    if sent is None and got is not None:
        import board_handoff
        raise board_handoff.NotYet("changed during build")
    return sent


def _answer(srv, sport, make):
    now = time.time()
    _ASKED[sport] = now
    e = _READY.get(sport)
    why = _why_not(srv, sport, e, now)
    # Do not price the previous card set before the replacement that
    # invalidated it. A real card request retains its own independent path.
    late = e is not None and why and _late_ok(e, why, now)
    if e is not None and (not why or late):
        _cards(srv, sport)
    if late:
        STATS["late"] += 1
        if now - _ENDED.get(sport, 0) >= LEAST_S and now >= _FAILED.get(sport, 0):
            _start(srv, sport, make)
        return e
    if e is None:                                       # start-1223: the first minute after a start
        first = _first(srv, sport, make, now)
        if first is _NO_BOARD:
            return None
        if first is not None:
            return first
        import boot_boards
        boot = boot_boards.first_major(srv, sport, time.time())
        if boot is not None:
            if now >= _FAILED.get(sport, 0):
                _start(srv, sport, make)
            STATS["carried"] += 1
            return boot
    if why and e is not None:
        replacement = _replacement(srv, sport, make, why, e)
        _cards(srv, sport)
        return replacement
    if why:
        return _inline(srv, sport, make, why)
    if _due(srv, sport, e, now, FRESH_S):
        _start(srv, sport, make)
    STATS["served"] += 1
    return e


def _finish(sport, token):
    with _GUARD:
        if _RUNNING.get(sport) is token:
            _RUNNING.pop(sport, None)
    token.set()


def _repair(srv, sport, make, why, token):
    import board_handoff
    try:
        # Recheck after registering. A previous repair can finish between a reader's lookup and acquiring _GUARD.
        latest = _READY.get(sport)
        if _why_not(srv, sport, latest, time.time()):
            with reporting(token, "repair"):
                token.repaired = _inline(srv, sport, make, why)
    except board_handoff.NotYet:
        pass                                       # two superseded attempts, a later read can try again
    except Exception:                              # noqa: BLE001 - signal all waiters, keep the rejected board off the wire
        STATS["errors"] += 1
    finally:
        _finish(sport, token)


def _replacement(srv, sport, make, why, old):
    """A busy or withdrawn board must not tie up a handler through serial rebuilds. Readers share the existing
    warm pass or one demanded repair per sport. Total waiting time fits the same retry contract as cold start."""
    import board_handoff
    end = time.monotonic() + board_nowait.time_left(board_handoff.FIRST_WAIT_S)
    for _ in range(2):                             # a warm pass may finish without publishing
        with _GUARD:
            token = _RUNNING.get(sport)
            start = token is None
            if start:
                _RUNNING[sport] = token = threading.Event()
                token.repaired = None
            else:
                STATS["joined"] += 1
                token.demanded = True  # the warm pass can outlast every member's wait
        if start:
            try:
                ctx = contextvars.copy_context()
                threading.Thread(target=ctx.run, args=(_repair, srv, sport, make, why, token),
                                 name="board-repair-" + sport, daemon=True).start()
            except Exception:
                _finish(sport, token)
                STATS["errors"] += 1
                break
        done = token.wait(max(0.0, end - time.monotonic()))
        if getattr(token, "panel_changed", False):
            current = _panel_answer(srv, sport, id(old))
            if current is not None:
                return current
            break  # no superseded generation, expired grace or third pass
        latest = _READY.get(sport)
        if latest is old and done:
            # An index may reset after a restart. No cached or transient result from a superseded generation.
            import workspace_sports as ws
            result = getattr(token, "repaired", None)
            if result and "until" in result and result["gen"] == (ws._SNAP.get(sport) or {}).get("gen"):
                latest = result
        now = time.time()
        rejected = _why_not(srv, sport, latest, now)
        if latest is not old and (not rejected or _late_ok(latest, rejected, now)):
            return latest
        if hasattr(token, "repaired") or time.monotonic() >= end:
            break
    STATS["deferred"] += 1
    raise board_handoff.NotYet(why)


def _inline(srv, sport, make, why):
    STATS["inline"] += 1
    WAITED[why] = WAITED.get(why, 0) + 1
    previous = id(_READY.get(sport))
    changed = False
    for _ in range(2):                              # a withdrawal can arrive during grading or compression
        try:
            body, snap, listing, src = _assembly(srv, sport, make, changed)
            changed = changed or isinstance(src, _PanelRead)
            if body is None:
                return None
            phase("publication")
            got = keep(srv, sport, body, snap, listing, src)
        except Superseded as exc:
            changed = changed or getattr(exc, "panel_changed", False)
            if not changed:
                STATS["superseded"] += 1
                continue
        if changed:
            # A losing pass may already have a valid successor. A missing
            # comparison deadline still requires a kept answer on turn two.
            current = _panel_answer(srv, sport, previous)
            if current is not None:
                return current
            STATS["superseded"] += 1
            continue
        # A snapshot read can publish a new price panel before grading,
        # or a hold can arrive during compression. Use the same two tries
        # as a withdrawal. Never relabel the first body with newer inputs.
        if got is not None and got.get("nowait"):
            _prepare(srv, sport, got)
            return got                              # checked line by line before it is sent (_deliver)
        if got is None and board_nowait.on(sport) and (_sources(sport, time.time())[0] != src[0]
                                                  or (_current_gen(sport) or 0) > ((snap or {}).get("gen") or 0)):
            continue                                # not kept = not checked line by line: only while nothing changed at all
        if got is None and board_nowait.returning(sport, snap, listing):
            continue                                # it would bring back a line its app took down after this primary board was read
        if (got is not None and _READY.get(sport) is got
                and _why_not(srv, sport, got, time.time()) == "switch or hold changed"):
            continue
        if not withdrawn(sport, got["listing_basis"] if got else _basis(snap, listing), time.time()):
            return got or {"body": body, "etag": None, "br": None}
    import board_handoff
    raise board_handoff.NotYet("changed during build")  # never send superseded bytes or spin on a changing board


def _prepare(srv, sport, e):
    """Compared and corrected by the one who made it, before the readers who wait for it are told: their time may be nearly over."""
    if e is not None and e.get("nowait"):
        with board_nowait.afresh():
            _deliver(srv, sport, e)


def _current_gen(sport):
    import workspace_sports as ws
    return (ws._SNAP.get(sport) or {}).get("gen")


def _first(srv, sport, make, now):
    """No answer made by this process yet. The last process's answer (board_handoff, by its own rules) while one pass makes the first own
    one, else the reader waits for that pass a few seconds (board_handoff.NotYet: "ask again in a moment"). None = that pass is over and
    kept nothing, or the switch is off: the reader takes the path of before."""
    import board_handoff
    if not board_handoff.on() or now - _TRIED.get(sport, 0) < LEAST_S or now < _FAILED.get(sport, 0):
        return None
    run = _start(srv, sport, make, first=True)
    got = board_handoff.first(sport, now, srv)
    if got is None:
        import boot_boards
        got = boot_boards.first_major(srv, sport, time.time())
    if got is not None:
        STATS["carried"] += 1
        return got
    STATS["inline"] += 1
    WAITED["none yet"] = WAITED.get("none yet", 0) + 1              # counted also when the pass was over before this reader looked
    if run:
        try:
            board_handoff.wait_first(run)
        except board_handoff.NotYet:
            # Publication precedes housekeeping. A timed-out wait can
            # already have a current, independently valid answer.
            if not getattr(run, "panel_changed", False):
                current = _READY.get(sport)
                if current is not None and not _why_not(srv, sport, current, time.time()) and _READY.get(sport) is current:
                    return current
                raise
    if getattr(run, "panel_changed", False):
        current = _panel_answer(srv, sport)
        if current is None:
            raise board_handoff.NotYet("changed during build")
        return current
    e = _READY.get(sport)
    if e is not None:
        return e if _why_not(srv, sport, e, time.time()) is None else None
    return _first_listing(sport, run)


def _first_listing(sport, run):
    """A completed inventory-only answer goes only to waiters on this pass.
    No entry in _READY, grace period, new expiry or disk handoff."""
    import workspace_listings as wl
    import workspace_sports as ws
    receipt = getattr(run, "cold", None)
    if receipt is None or ws._SNAP[sport]["body"] is not None:
        return None
    view, body, src, retry = receipt
    now = time.time()
    if view is not wl.LIVE.get(sport) or src != _sources(sport, now):
        return None
    if view is None:
        return _NO_BOARD if body is None else None
    if (wl.enabled() and view.get("gen") is None and view.get("cards") and isinstance(body, bytes)
            and view["at"] <= now < min(view["stop"], retry)
            and (view.get("proof_until") is None or now < view["proof_until"])):
        return {"body": body, "etag": None, "br": None}
    return None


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
    basis = _basis(snap, listing)
    # nowait-1231: a finished board is kept and the lines that left meanwhile are taken out before it is sent
    left = _earlier if board_nowait.on(sport) and getattr(src, "held", None) is not None else withdrawn
    if left(sport, basis, now):
        return None
    due = snap.get("price_due")                         # already passed: a board kept through a failed read, served as before
    ends = [x for x in (snap.get("exchange_due"), due if due and due > now else None, (listing or {}).get("stop")) if x is not None]
    cur = sq.CACHE.get(sport)
    if cur and cur[5] is grade_every.origin(sport, body):        # the price-only rows' own deadline, also where their grades were added
        ends.append(cur[6])
    elif b'"novig_rows":' in body[-sq.MAX_BYTES:] or b'"comparison_rows":' in body[-sq.MAX_BYTES:]:
        return None                                     # rows whose deadline is no longer known: never kept
    import member_coverage
    base = cur[0] if cur and cur[5] is grade_every.origin(sport, body) else None
    read = src if isinstance(src, _PanelRead) else None
    if read:
        assembled = body  # identical bytes may reuse an older compressed object below
        read.check(snap, listing, base or body, body, now)
        src = read.src
    retry, proof_until = grade_every.cache_limits(sport, body, base, (listing or {}).get("proof_until"))
    coverage = member_coverage.bind(sport, snap, listing, base or body, now, grade_every)
    until = min(min(ends, default=float("inf")), retry)
    same, have, prices = src
    nowait = None
    if left is _earlier:
        tail = cur[6] if cur and cur[5] is grade_every.origin(sport, body) else None
        clocks = [(snap.get("exchange_due"), True), (due if due and due > src.at else None, False), ((listing or {}).get("stop"), False),
                  (retry if proof_until is None or retry < proof_until else None, False), (proof_until, True),
                  ((listing or {}).get("proof_until"), True)]
        try:
            nowait = board_nowait.major(sport, src, snap, listing, basis, clocks, tail, base or body, body)
        except Exception:                               # noqa: BLE001 - its rows cannot be told apart
            board_nowait.failed(sport)
        if nowait is None:
            left = withdrawn                            # kept, served and retired whole, by the rules of before
        else:                                           # the panel that graded this board may have come after the build began
            same = (*same[:2], (*same[2][:-1], nowait.panel), *same[3:])
    if nowait is None and board_nowait.returning(sport, snap, listing):
        return None                                     # nobody takes a line out of this one: it must not have one that left
    with _KEEP[sport]:
        if left(sport, basis, time.time()):
            return None
        old = _READY.get(sport)
        if read and old and ((old["gen"], old["at"]) > (snap["gen"], now)
                             or _panel_answer(srv, sport, read.previous) is not None):
            # Lost the publication race. Never replace the winner's preview
            # or report a warm success for the losing body.
            raise Superseded()
        if old and (old["body"] is body or old["body"] == body):
            body, etag, br = old["body"], old["etag"], old["br"]
            STATS["same"] += 1
        else:
            etag, br = srv.compress_br(body, "application/json")
        if left(sport, basis, time.time()):
            return None                             # an older background pass cannot overwrite the corrected answer
        e = {"body": body, "etag": etag, "br": br, "at": now, "snap_at": snap["at"], "gen": snap["gen"], "until": until, "same": same,
             "proof_until": proof_until, "have": have, "prices": prices, "coverage": coverage, "listing_basis": basis,
             "pp_sources": (listing or {}).get("pp_sources", {})}
        if nowait:
            e["nowait"] = nowait
        if old is None or (old["gen"], old["at"]) <= (e["gen"], now):   # a slower pass never replaces a newer board
            try:
                import img_index
                import major_portraits
                pictures = major_portraits.bind(snap, listing, (old or {}).get("portraits"), now)
                if pictures is not None:
                    if "preview" not in pictures:
                        pictures["preview"] = img_index.preview(sport, pictures)
                    e["portraits"] = pictures
                    snap = dict(snap, portraits=pictures)
            except Exception:                           # optional pictures never delay or invalidate a board
                pass
            if read:
                # Compression and portraits may overlap a new publication.
                # A later token is never evidence for this answer.
                if _why_not(srv, sport, e, time.time()):
                    raise Superseded()
                read.check(read.snap, listing, base or assembled, assembled, time.time())
            try:
                import boot_boards
                boot_boards.mark_live(sport)
            except Exception:
                pass
            _READY[sport] = e
    try:                                                # board-instant 1222: the small first page is cut from these same bytes
        import board_first
        extra = {"nowait": (nowait, None)} if nowait else {}
        board_first.note(srv, sport, body, dict(snap, listing_basis=basis, **extra), src, min(until, nowait.first) if nowait else until)
    except Exception:                                   # noqa: BLE001 - never the board's problem
        STATS["errors"] += 1
    import board_handoff
    board_handoff.drop(sport)
    return e


def _start(srv, sport, make, first=False):
    with _GUARD:
        if sport in _RUNNING:
            if first:
                _RUNNING[sport].first = True
            return _RUNNING[sport] if first else False
        _RUNNING[sport] = token = threading.Event()     # set when the pass is over (_run)
        token.first = first
    try:
        ctx = contextvars.copy_context()
        threading.Thread(target=ctx.run, args=(_run, srv, sport, make, token, first), name="board-ready", daemon=True).start()
    except BaseException:                               # no thread under load: the kept answer stands, the next reader tries again
        _finish(sport, token)
        return False
    return token if first else True


def _patience(srv, sport):
    """How long this pass may let another one finish first: as long as the kept answer is still good with LEAD_S to spare, TURN_MAX_S at
    most. Not at all when readers have no answer to be served meanwhile."""
    now, e = time.time(), _READY.get(sport)
    if _why_not(srv, sport, e, now):
        return 0.0
    return min(TURN_MAX_S, max(0.0, _end(srv, e) - LEAD_S - now))


def _run(srv, sport, make, token, first=False):
    try:
        if first:
            import board_handoff
            board_handoff.mark_primary(srv, sport, token)
        patience = _patience(srv, sport)
        # Only a long wait behind unrelated work needs to be interruptible.
        waking = {"demand": token} if patience > 1 and not first else {}
        token.stage = "warm queue"
        first_read = background_turn.first_board(token, board_handoff.FIRST_WAIT_S) if first else nullcontext()
        with first_read, background_turn.turn(patience, **waking):
            if not first and not membudget.optional_room():
                return False
            done = refresh(srv, sport, make, not first, token) is not None
            if first or getattr(token, "demanded", False):
                _prepare(srv, sport, _READY.get(sport))
            return done
    finally:
        if first:                                       # not a refresh: the next one is due by the answer's own age
            _ENDED.pop(sport, None)
            _TRIED[sport] = time.time()
        _finish(sport, token)


def behind():
    """True inside a background pass: it may wait for work a reader never waits for."""
    return getattr(_BEHIND, "on", False)


def join_ending_listing(srv, key, previous):
    """Let the warmer pick up a list already being replaced before grading it.

    An outer inventory merge can return its old value immediately. Wait only
    outside shared builds, for the exact running merge, never for its source.
    The caller reads LIVE again and checks both generation and clocks.
    """
    if (not behind() or not getattr(_BEHIND, "check_listing", False)
            or background_turn.discovering() or getattr(background_turn.LOCAL, "building", False)
            or os.environ.get("SCOUT_WARM_LISTING_JOIN_1229", "1") != "1"):
        return
    end = previous["stop"]
    if previous.get("proof_until") is not None:
        end = min(end, previous["proof_until"])
    if end - time.time() > WARM_AGE_S:
        return
    active, lock = getattr(srv, "_INFLIGHT", None), getattr(srv, "_RG", None)
    if not active or lock is None:
        return
    import smoke_ns
    exact = smoke_ns.shared_key(key)
    with lock:
        event = active.get(exact)
    if event is not None:
        STATS["listing_waits"] = STATS.get("listing_waits", 0) + 1
        if not event.wait(2.0):
            STATS["listing_timeouts"] = STATS.get("listing_timeouts", 0) + 1


def missing_primary(srv, sport):
    """This pass just attempted the cold primary. A concurrent publication wins."""
    import workspace_sports as ws
    return (getattr(_BEHIND, "miss", None) == (srv, sport) and ws._SNAP[sport]["body"] is None)


def refresh(srv, sport, make, optional=False, token=None):
    """One pass: the current board (a build that is due is waited for here, not by a member), then the answer. A failure keeps the
    last answer until its own limits end (transient-failure rule)."""
    if token is not None:
        with reporting(token, "snapshot"):
            return _refresh(srv, sport, make, optional, token)
    # The preview builder calls directly, not via _run. Register the pass so a full-board request can join.
    with _GUARD:
        if sport in _RUNNING:
            return None
        _RUNNING[sport] = token = threading.Event()
    try:
        with reporting(token, "snapshot"):
            return _refresh(srv, sport, make, optional, token)
    finally:
        _finish(sport, token)


def _claim(token):
    # Only the scheduled loop owns this reservation. First reads and preview
    # builds retain their own admission policy.
    return membudget.optional_turn() if getattr(token, "scheduled", False) else nullcontext(True)


def _idle_primary(srv, sport):
    """No actual shared snapshot read to join. A declined refresh has no event."""
    import board_handoff
    if not hasattr(srv, "_RG") or not hasattr(srv, "_INFLIGHT"):
        return False
    key = board_handoff.primary_key(sport)
    with srv._RG:
        return key not in srv._INFLIGHT


def _pull_ready(srv, sport, snap, now):
    """Skip only an optional poll, never the checked snapshot, listing or grade.

    While the primary is being renewed an app can independently publish a
    confirmed removal. A joined member needs that correction now. Require
    the same primary, fresh inventory and room on every clock. The normal
    read still follows any replacement that publishes in the meantime.
    """
    import workspace_listings as wl
    import workspace_sports as ws
    old = _READY.get(sport)
    live = wl.LIVE.get(sport)
    if (not old or not live or not live.get("omit") or ws._SNAP.get(sport) is not snap
            or snap.get("gen") != live.get("gen") or not snap.get("body") or not live.get("body")
            or not 0 <= now - live["at"] < wl.READ_TTL or not hasattr(srv, "_board_stale")):
        return False
    basis = old.get("listing_basis")
    if not basis or basis.omitted.issuperset(live["omit"]) or not withdrawn(sport, basis, now):
        return False
    end = snap["at"] + ws.BOARD_TTL + (srv._board_stale(("ws_sports",)) or 0)
    return all(d is None or d > now + LEAD_S for d in (
        end, snap.get("price_due"), snap.get("exchange_due"), live.get("stop"), live.get("hold"), live.get("proof_until")))


def _warm_attempt(srv, sport, make, optional, token, missing, retry):
    phase("assembly queue")
    with ONE, _claim(token) as allowed:
        if not allowed or (optional or retry) and not membudget.optional_room():
            return None
        if retry:
            # Take a new turn with the original capacity checks. Don't retry
            # a deferred discovery, a reset flight or a now-usable board.
            if not on() or background_turn.discovery_deferred() or _RUNNING.get(sport) is not token:
                return None
            now, current = time.time(), _READY.get(sport)
            if getattr(token, "panel_changed", False):
                if ((not current and not getattr(token, "first", False))
                        or _panel_answer(srv, sport) is not None):
                    return None
            else:
                why = _why_not(srv, sport, current, now)
                if not why or not current or _late_ok(current, why, now):
                    return None
        _BEHIND.miss = (srv, sport) if missing else None
        body, snap, listing, src = _assembly(srv, sport, make, getattr(token, "panel_changed", False))
        if background_turn.discovery_deferred():
            return None
        if token is not None and snap is None and missing_primary(srv, sport):
            import grade_every
            token.cold = (listing, body, src, grade_every.failed_until(sport, body) if body is not None else 0)
        if body is None:
            raise ValueError("no board")
        phase("publication")
        got = keep(srv, sport, body, snap, listing, src)
        if snap is not None and not (got or {}).get("nowait") and withdrawn(sport, got["listing_basis"] if got else _basis(snap, listing), time.time()):
            raise Superseded()
        if got is None or _READY.get(sport) is not got:
            STATS["unkept"] += 1
            if isinstance(src, _PanelRead) and (getattr(token, "demanded", False) or getattr(token, "first", False)):
                raise Superseded()
            return None
        if (not retry and getattr(token, "demanded", False)
                and _why_not(srv, sport, got, time.time()) == "switch or hold changed"):
            # A price panel or audit hold moved while a reader was waiting.
            # Spend the same final guarded turn as a withdrawal, including
            # when the reader just timed out. The caller must not start a
            # fresh two-pass repair for this same publication.
            raise Superseded()
        return True


def _refresh(srv, sport, make, optional, token):
    import workspace_sports as ws
    t0 = time.time()
    _BEHIND.on = True
    try:
        with _claim(token) as allowed:
            if not allowed:
                return None
            snap = ws.snapshot(srv, sport)
        if token is not None and not optional:
            token.primary = None             # remaining work may be period listings alone
        if background_turn.discovery_deferred():
            return None                         # no optional pack, no member failure or backoff
        seen = snap["at"] if snap else 0                            # a number: an unchanged board's own dict gets its new time in place
        if snap and time.time() - seen >= ws.BOARD_TTL:             # served stale: its replacement is being built
            phase("renewal")
            stop = time.monotonic() + WAIT_NEW_S
            while time.monotonic() < stop and ws._SNAP[sport]["at"] <= seen:
                # A 15s warmer poll outlives the entire member wait. If no
                # primary is running, go straight to the normal checked build.
                # It re-reads both sources and rechecks withdrawals at delivery.
                # A declined refresh has no worker. Holding the scheduled
                # turn here also stalls every other sport behind this one.
                demanded = getattr(token, "demanded", False)
                if (demanded or getattr(token, "scheduled", False)) and _idle_primary(srv, sport):
                    break
                if demanded:
                    if _pull_ready(srv, sport, snap, time.time()):
                        STATS["early_pulls"] += 1
                        break
                time.sleep(0.05)
        missing = snap is None
        del snap  # a replacement can publish before either turn
        for retry in (False, True):
            try:
                if not _warm_attempt(srv, sport, make, optional, token, missing and not retry, retry):
                    return None
                STATS["refreshed"] += 1
                STATS["last_s"] = round(time.time() - t0, 2)
                return True
            except Superseded:
                STATS["superseded"] += 1
                first = getattr(token, "first", False) and getattr(token, "panel_changed", False)
                if retry or not (first or getattr(token, "demanded", False)):
                    return None                    # ordinary warm cancellation, no feed backoff
                # Finish the one requested repair here, even after a timeout.
                # Joined readers cannot schedule a third attempt on completion.
                token.repaired = None
    except Exception:                                               # noqa: BLE001
        STATS["errors"] += 1
        _FAILED[sport] = time.time() + FAIL_S
        return False
    finally:
        _BEHIND.on = False
        _BEHIND.miss = None
        if not background_turn.discovery_deferred():
            _ENDED[sport] = time.time()


def panel_published(sport):
    """A completed book refresh may invalidate a whole answer. Only wake the existing worker."""
    if (sport in SPORTS and sport in _READY and warm_on()
            and os.getenv("SCOUT_PANEL_WAKE_1231", "1") == "1"
            and time.time() - _ASKED.get(sport, -ASKED_S) < ASKED_S):
        _PANEL_WAKE.set()


_EXTRAS = threading.Lock()


def _extras(srv, done):
    for sport in done:                                              # after every board: pictures, then the cards opened from one
        try:
            import img_index
            with background_turn.turn(TURN_S), membudget.optional_turn() as allowed:
                if not allowed:
                    break
                img_index.index(srv, sport, wait=True)
        except Exception:                                           # noqa: BLE001 - pictures are optional
            pass
        if not membudget.optional_room():
            break
        _cards(srv, sport)


def _scheduled(srv, sport, make, token):
    # _run owns the single-flight token through publication and releases
    # it before any optional picture or detail work. Never queue pictures.
    try:
        if _run(srv, sport, make, token) and _EXTRAS.acquire(False):
            try:
                _extras(srv, (sport,))
            finally:
                _EXTRAS.release()
    except Exception:
        STATS["errors"] += 1


def warm_once(srv, make, now=None, *, parallel=False):
    """Synchronous calls return completions. The live scheduler dispatches
    one pass per due sport, so a slow feed cannot park its peer's timer.
    Only source I/O overlaps. ONE and the memory claims still guard assembly.
    """
    live = now is None
    now = time.time() if live else now
    done = []

    def lost_proof(sport, entry, at):
        # A comparison can expire a second after the answer finishes. The
        # old price cannot enter grace. Move up the first replacement only.
        # After an attempt, keep normal backoff if the source is still late.
        end = entry.get("proof_until") if entry else None
        return end is not None and _ENDED.get(sport, 0) < end <= at

    def refresh_order(sport):
        # Give withdrawals the first turn. Then replace ended hard proofs
        # and renew the nearest upcoming one before routine work. Ordering
        # never changes which turns are due or how much room is available.
        entry = _READY.get(sport)
        if entry and withdrawn(sport, entry.get("listing_basis"), now):
            return 0, 0
        if lost_proof(sport, entry, now):
            return 1, 0
        # A refreshed panel can make a young answer unusable long before
        # its original expiry. Let the normal checked repair go first.
        # Never move an inactive or backed-off sport into the work queue.
        if (entry and now - _ASKED.get(sport, -ASKED_S) < ASKED_S
                and now >= _FAILED.get(sport, 0) and now - _ENDED.get(sport, 0) >= LEAST_S
                and sport not in _RUNNING and os.getenv("SCOUT_PANEL_WAKE_1231", "1") == "1"
                and _why_not(srv, sport, entry, now) == "switch or hold changed"):
            return 1, 0
        end = entry.get("proof_until") if entry else None
        if end is not None and now < end <= now + _lead_time():
            return 2, end
        return 3, 0

    fair = os.environ.get("SCOUT_MAJOR_FAIR_WARM_0102", "1") == "1"

    def order(sport):
        try:
            rank, stop = refresh_order(sport)
            # A full pass can take 35s. Always choosing NBA first on a tie
            # lets an expired NFL copy wait another pass. Preserve withdrawal
            # and proof priority. Only break ties near the hard board limit.
            entry = _READY.get(sport) or {}
            seen = entry.get("snap_at")
            if fair and type(seen) in (float, int) and now - seen >= BOARD_S - WARM_AGE_S:
                return rank, stop, seen - now
            return rank, stop, 0
        except Exception:                                           # noqa: BLE001
            STATS["errors"] += 1
            return 3, 0, 0

    def one(sport, now):
        """None = nothing is due, False = no room for a pass now, True = made."""
        e = _READY.get(sport)
        if now - _ASKED.get(sport, -ASKED_S) >= ASKED_S or now < _FAILED.get(sport, 0):
            return None
        why = _why_not(srv, sport, e, now)
        # A confirmed removal or new hold is a hard stop. It can retire a
        # just-built board. Keep the five-second floor and all pressure gates,
        # but don't give it the transient price failure's 15-second delay.
        hard = why in ("offer withdrawn", "forecast replaced", "switch or hold changed")
        if why == "price or list ended" and lost_proof(sport, e, now):
            hard = True
        delay = LEAST_S if hard else AGAIN_S
        if now - _ENDED.get(sport, 0) < delay if why else not _due(srv, sport, e, now, WARM_AGE_S):
            return None
        if not membudget.optional_room():
            return False
        with _GUARD:
            if sport in _RUNNING:
                return None
            _RUNNING[sport] = token = threading.Event()
            token.scheduled = True
        if parallel and live:
            try:
                ctx = contextvars.copy_context()
                threading.Thread(target=ctx.run, args=(_scheduled, srv, sport, make, token),
                                 daemon=True, name="board-ready-warm-" + sport).start()
            except Exception:
                _finish(sport, token)
                raise
            return None
        return bool(_run(srv, sport, make, token))

    for sport in sorted(SPORTS, key=order):
        if live:
            # An earlier sport may have spent the entire interval in assembly.
            now = time.time()
        try:
            made = one(sport, now)
        except Exception:                                           # noqa: BLE001 - one league never takes the other one's turn
            STATS["errors"] += 1
            continue
        if made is False:
            # A local supersession or missing publication can also return
            # False. Give the other league its own normal admission check.
            if not fair or not membudget.optional_room():
                break
        if made:
            done.append(sport)
    _extras(srv, done)
    return done


def state(srv):
    """For the admin page: how often a reader had to wait for a board, why, and the kept answers of this moment."""
    import supplemental_quotes as sq
    now = time.time()
    with _PANEL_LOCK:
        panels = {s: {"changes": x[3], "last_gap_s": x[4]} for s, x in _PANELS.items()}

    def servable(s, e):
        try:
            return _why_not(srv, s, e, now) or "yes"
        except Exception as x:                                      # noqa: BLE001 - the admin page stays readable
            return "error " + type(x).__name__
    return {"on": on(), "warm": warm_on(), **STATS, "nowait": board_nowait.state(), "waited": dict(WAITED), "without_prices": dict(sq.BARE), "panels": panels,
            "kept": {s: {"age_s": round(now - e["at"]), "board_age_s": round(now - e["snap_at"]), "ends_in_s": round(_end(srv, e) - now),
                         "servable": servable(s, e)} for s, e in list(_READY.items())}}


def first_made(srv):
    """Every board this module keeps has had its first pass since the start (made, or tried and failed)."""
    return not warm_on() or all(s in _READY or s in _ENDED or s in _TRIED for s in SPORTS)


def warm_forever(srv, make, sleep=None, *, parallel=False):
    if warm_on():
        for sport in SPORTS:
            _ASKED.setdefault(sport, time.time())
    pause = 1.0                                         # a start: made at once, not after the first full pause
    while True:
        (sleep or _PANEL_WAKE.wait)(pause)
        _PANEL_WAKE.clear()
        pause = WARM_EVERY_S
        if warm_on():
            try:
                if parallel and os.getenv("SCOUT_MAJOR_PARALLEL_0102", "1") == "1":
                    warm_once(srv, make, parallel=True)
                else:
                    warm_once(srv, make)
            except Exception:                                       # noqa: BLE001 - the next pass tries again
                STATS["errors"] += 1
