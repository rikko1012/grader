"""Ready-made EV slips and arbitrage pairs, kept current in the background (owner 2026-11-20: "make EV and arbitrage tabs
automatic, people shouldn't have to work that hard to get slips, we have tons of books available").

Nothing here prices anything new. It runs the two engines the EV and Arbitrage screens already use and keeps their answer warm:
  - pick'em EV slips: workspace_ev.build (the books' fair chance at the app's EXACT line, period and settlement rule, pricing
    families counted once, 2 independent families by default, stale / one-sided / wide prices left out) -> the existing slip
    builder (workspace_api._generate: workspace_price_slips.positive_pool + slip_quality.build: only legs that beat the entry,
    standard lines, different players and matches). One build per verified app / entry type / size the generator supports (2-6).
  - arbitrage: workspace_markets.shared (best Over and best Under at two different sportsbook families on the identical line,
    both prices fresh) -> exact stakes for a $100 total from workspace_price_slips.draft (cent rounding, no positive margin = no row).

Load (700 members at once): a member's request never builds while a current answer exists. The answer is made of PARTS: the EV
part is keyed by the market sports a member sees (NBA / NFL; a CS2 + LoL + NBA member and an NBA-only member share one), the
arbitrage part by the sports the market sheet holds. One daemon thread (started on the first request, only with SCOUT_PICKEM_EV
or SCOUT_MARKET_TOOLS on) rebuilds each part some member asked for in the last IDLE_S seconds, CYCLE_S seconds after its last
build ENDED, and yields between entries and between chunks of the shared pricing (it sleeps PACE x the CPU it used, so it takes
at most about half a core; during a member burst it waits for a quiet moment, up to MAX_DEFER_S per part and only while the
part's current copy can still be served - never when members would be waiting on that build;
a part that used more than CYCLE_CPU_S of CPU waits proportionally longer before its next build). A request whose part is older than SERVE_MAX_S joins
one single-flight build. The served document is assembled once per part change, never per request.

Age (2026-11-20 review): every part carries its own as_of (its build start), and every slip / pair its expires_at - the time its
oldest book price passes the price-age rule (gradecore.fair.FRESHNESS_S per quote kind, counted from the price memo's start;
arbitrage: the market sheet's arb_max_age_s). Expired slips / pairs are dropped when the answer is assembled and again in the
page. A failed build keeps the last good part for at most KEEP_MAX_S (the tightest price limit the EV board uses), then the part
reads "unavailable"; it is never cached as an answer. No member id, and no write to the slip or EV records: the scan builds
with logging off (autobuild_log dedupes by slip signature without its source, so a logged scan slip would hide the member's own
later record of it)."""
import json
import math
import os
import threading
import time
from contextlib import ExitStack, contextmanager
from time import monotonic

CYCLE_S = 30            # a part is rebuilt this long after its last build ENDED
SERVE_MAX_S = 90        # a part built (or tried) this recently is served; older -> one single-flight build (age is
                        # enforced per slip / pair by expires_at, not by this)
IDLE_S = 600            # a sport set nobody asked for in this long is no longer rebuilt
MAX_SETS = 8            # sport sets kept warm (member access gives only a handful)
PACE = 1.0              # background scan: sleep PACE x the CPU each entry used (about half a core at most)
MAX_PAUSE_S = 0.5
CYCLE_CPU_S = 3.0       # a part that used more CPU than this waits CYCLE_S x (used / this) before its next build
BURST_RPS = 60          # more requests a second than this = a member burst (700 members polling once a minute ~ 12/s)
BURST_WINDOW_S = 0.05
MAX_DEFER_S = 15        # the scan waits for a quiet moment at most this long per part, then finishes regardless
SLIPS_PER_ENTRY = 2
MEMBER_SCAN_S = 8       # 2027-01-02: the page stops waiting after 30 s; a scan inside a request never holds a build slot longer
SCAN_S = 180            # ... and the background scan has an end too
EV_KEEP_S = 240         # the slips of one scan are kept this long while every recheck (_recheck) finds their picks still hold
LOOK_S = 20             # a scan that took longer than this has its slips looked up again before they are shown, whatever changed
JOIN_S = 5              # a page waits for a background scan only if that one began this recently; else it is told busy at once
WANTED_S = 120          # a member read it this recently: its next scan may take a member's place in the line for a build slot
MIN_PICKS, MAX_PICKS = 2, 6     # the generator's own limits (workspace_api._gen_opts)
ARB_MAX = 25
ARB_STAKE = 100
ARB_SPORTS = ("cs2", "lol", "nba", "nfl")       # the sports workspace_markets.build prices

_SCAN = threading.local()    # .go_on: _stopper of the scan this thread runs
_LOCK = threading.Lock()
_PARTS = {}             # (kind, sports) -> {"t0": build start, "tried": last attempt start, "next": due, "cpu": s, "part": dict}
_STORE = {}             # sport set -> {"stamp", "body", "expires"}
_DEMAND = {}            # sport set -> last request time
_LATE = {}              # part key -> when a member's own scan ran out of time: the background thread makes it, members do not start another
_USED = {}              # part key -> last request that read it (any sport set, also past MAX_SETS)
_THREAD = {"t": None, "srv": None, "cycles": 0, "errors": 0, "last_error": None, "last_cycle_s": None, "last_cycle_cpu_s": None,
           "last_deferred_s": None, "scanning": False}


def ev_on():
    return os.environ.get("SCOUT_PICKEM_EV", "").strip() == "1"


def arb_on():
    return os.environ.get("SCOUT_MARKET_TOOLS", "").strip() == "1"


def auto_arb_on():
    """The ready-made $100 arbitrage part (owner call 2026-11-30, C13): no page ever read it, and every pair it held is already
    listed on #/arb from the same shared sheet with the same checks, at the member's own budget and with a recheck before
    each draft. So it is not built unless SCOUT_AUTO_ARB=1 (default off); the code stays for a later decision to show it."""
    return arb_on() and os.environ.get("SCOUT_AUTO_ARB", "").strip() == "1"


def enabled():
    return ev_on() or auto_arb_on()


def seen_of(allowed):
    return tuple(sorted(s for s, v in (allowed or {}).items() if v))


def keep_max_s():
    """How long a kept (last good) part may be shown after a failed build: the tightest price limit the EV board uses."""
    import workspace_ev as we
    return min(we.price_limits().values())


def _iso(ts):
    import workspace_books as wb
    return wb._iso(ts)


def _ts(v):
    import workspace_books as wb
    return wb._ts(v)


def _by_best(es):
    # the best entry first: one with slips, then the higher average return of its first slip's legs (each figure is shown per leg)
    return sorted(es, key=lambda h: (not h["slips"], -(h["slips"][0]["mean_ev"] if h["slips"] else 0), h["app"], h["entry"], h["n"]))


# ------------------------------------------------------------------------------------------------------------- EV slips

def _ev_entries():
    import workspace_ev as we
    return [e for e in we.entries() if MIN_PICKS <= e["n"] <= MAX_PICKS]


def _fresh_positive(d):
    return [r for r in d.get("rows") or () if r.get("basis") == "market" and isinstance(r.get("ev"), (int, float)) and r["ev"] > 0]


def _leg_view(l, row):
    out = {k: l.get(k) for k in ("sport", "book", "row_id", "side", "line", "player")}
    out.update({k: row.get(k) for k in ("stat_label", "period_label", "event", "start_utc", "team", "be", "american",
                                        "books_label", "offer_until", "revision")})
    out["p_market"] = row.get("p_market")
    out["ev"] = row.get("ev")
    out["p_model"] = row.get("p_model")
    return out


def _entry_slips(srv, e, allowed, sports, known, now=None):
    """One verified entry -> its ready slips (best first) from the existing builder, or none with the count of legs that beat it."""
    import workspace_api as wa
    import workspace_ev as we
    from workspace_price_slips import offer_matches
    now = time.time() if now is None else now
    p = we.params({"app": e["app"], "entry": e["entry"], "n": str(e["n"])}, known)
    d = we.build(srv, p, dict.fromkeys(seen_of(allowed), True))
    pos = _fresh_positive(d)
    head = {"app": e["app"], "app_label": we.APP_LABEL[e["app"]], "entry": e["entry"], "entry_label": we.ENTRY_WORD.get(e["entry"], e["entry"]),
            "n": e["n"], "break_even": d.get("break_even"), "american": d.get("american"), "positive_legs": len(pos),
            "priced_legs": d.get("rows_total", 0), "payout": (d.get("payout") or {}).get("text"), "slips": []}
    games = len({(r.get("sport"), r.get("event")) for r in pos})
    head["games"] = games                                # distinct games with a leg that beats this entry
    head["needed"] = max(0, e["n"] - games)              # C11: how many more such games this entry still needs (0 = enough)
    el = (d.get("eligibility") or {}).get("all")
    if el:                                               # audit-ev-1210: the one breakdown the rows and Generate show too
        head["eligibility"] = el
    if games < e["n"]:
        return head, d                                   # fewer matches with a leg that beats the entry than picks: no slip
    o, _why = wa._gen_opts({"platform": e["app"], "type": e["entry"], "slips": str(SLIPS_PER_ENTRY), "picks": str(e["n"]),
                            "sports": ",".join(sports), "games": "spread", "lines": "standard", "repeats": "none"}, allowed)
    if o is None:
        return head, d
    st, body = wa._generate(srv, o, d, log=False)
    if st != 200:
        return head, d
    rows = {(r["key"], r["side"]): r for r in pos}
    gen = json.loads(body)
    if not gen.get("slips"):
        head["shortage"] = gen.get("shortage")
    for s in gen.get("slips") or ():
        # The generator already applied the EV page's exact source and offer
        # deadlines. A second calculation used to give ready slips extra time.
        exp = _ts(s.get("expires_at"))
        if exp is None or exp <= now:
            continue
        legs = []
        for l in s.get("legs") or ():
            row = rows.get(("|".join((l["sport"], l["book"], str(l["row_id"]))), l["side"]))
            if not offer_matches(l, row) or row.get("line") != l["line"]:
                legs = None
                break
            legs.append(_leg_view(l, row))
        if legs and len(legs) == e["n"]:
            head["slips"].append({"platform": e["app"], "entry_type": e["entry"], "n": e["n"], "legs": legs,
                                  "min_ev": min(x["ev"] for x in legs), "mean_ev": round(sum(x["ev"] for x in legs) / len(legs), 4),
                                  "expires_at": _iso(exp)})
    return head, d


def ev_part(srv, allowed, pace=None, first_changed=None):
    """One reading of the boards for every entry (workspace_ev.pinned)."""
    import workspace_ev as we
    if not one_reading():
        return _ev_part(srv, allowed, pace, first_changed)
    with we.pinned() as forget:
        def changed():
            what = first_changed()
            if what:
                forget(what == "grades")
            return bool(what)
        return _ev_part(srv, allowed, pace, changed if first_changed is not None else None)


def _ev_part(srv, allowed, pace=None, first_changed=None):
    """Ready slips for every verified entry, from the market sports in `allowed` only (model-only sports never enter an EV
    slip, so the part is shared by every member who sees the same market sports). The background scan passes pace(), called
    between entries to yield the CPU."""
    import workspace_ev as we
    from gradecore import book_rules  # noqa: F401  (loaded by workspace_ev.build; imported here so a missing module fails this part only)
    now = time.time()
    sports = [s for s in we.MARKET_SPORTS if allowed.get(s)]
    out = {"state": "ok", "entries": [], "sports": sports, "books": [], "priced_legs": 0, "priced_legs_by_app": {}}
    if not sports:
        out["state"] = "no_sports"
        return out
    mine = dict.fromkeys(sports, True)
    # No required or weighted book filter on this scan. The EV document
    # already contains its valid book options. Avoid opening four boards twice.
    known = ()
    labels = {}
    go_on = getattr(_SCAN, "go_on", None)
    for e in _ev_entries():
        head, d = _entry_slips(srv, e, mine, sports, known, now)
        # A cold board or first direct read can publish while pricing the
        # first entry. Recheck just this entry once on the published inputs.
        # Any later change discards the mixed scan, never a stale receipt.
        if not out["entries"] and first_changed is not None and first_changed():
            head, d = _entry_slips(srv, e, mine, sports, known, now)
        out["entries"].append(head)
        out["priced_legs"] = max(out["priced_legs"], head["priced_legs"])
        # C12: each app's own count (the page prints the selected app's, never the larger app's)
        out["priced_legs_by_app"][e["app"]] = max(out["priced_legs_by_app"].get(e["app"], 0), head["priced_legs"])
        for b in (d.get("options") or {}).get("books") or ():
            labels[b["id"]] = b["label"]
        out.setdefault("freshness_s", (d.get("options") or {}).get("freshness_s"))
        out.setdefault("min_books", (d.get("params") or {}).get("min_books"))
        if pace is not None:
            pace()
        if go_on is not None:
            go_on()
    out["books"] = sorted(labels.values())
    out["entries"] = _by_best(out["entries"])
    return out


# ------------------------------------------------------------------------------------------------------------- arbitrage

def arb_part(srv, allowed, now=None, pace=None):
    import workspace_markets as wm
    from gradecore import market_tools as mt
    from workspace_price_slips import draft
    now = time.time() if now is None else now
    st, body = wm.shared(srv)
    if st == 503 and body == _BUSY:
        raise _Deferred
    if st != 200:
        raise RuntimeError("market sheet unavailable")
    doc = wm.for_member(body, allowed, owner=False)
    m = doc.get("method") or {}
    max_age = m.get("arb_max_age_s") or mt.ARB_MAX_AGE_S
    rows = sorted((r for d in doc.get("sports", {}).values() for r in d.get("arbitrage") or ()),
                  key=lambda r: -(r.get("return_per_100") or r.get("margin_pct") or 0))
    pairs, checked = [], 0
    for r in rows:
        checked += 1
        books = ",".join(l["book"] for l in r.get("legs") or ())
        try:
            dr = draft(doc, "arb", r.get("leg_id"), books, ARB_STAKE, now=now)
        except ValueError:
            continue                                     # stale, started, no margin after cent rounding: not a pair
        seen = [_ts(s.get("seen_at")) for s in dr["slips"]]
        deadlines = [_ts(r.get(k)) for k in ("start_utc", "lock_utc") if r.get(k)]
        if not seen or None in seen or None in deadlines:
            continue
        pairs.append({"leg_id": r.get("leg_id"), "books": books, "sport": r.get("sport"),
                      "quote": [[l["book"], l["side"], l["odds"]] for l in r["legs"]],
                      "return_per_100": r.get("return_per_100"), "start_utc": r.get("start_utc"),
                      **{k: r.get(k) for k in ("player", "event", "stat_label", "period_label", "line")},
                      "total_stake": dr["total_stake"], "minimum_return": dr["minimum_return"], "profit": dr["profit_if_either_wins"],
                      "bets": [{k: s.get(k) for k in ("book", "book_label", "side", "odds", "american", "stake", "seen_at")} for s in dr["slips"]],
                      "expires_at": _iso(min([min(seen) + max_age] + deadlines))})
        if len(pairs) >= ARB_MAX:
            break
        if pace is not None and checked % 10 == 0:
            pace()
    return {"state": "ok", "pairs": pairs, "pairs_checked": checked, "arb_max_age_s": m.get("arb_max_age_s"),
            "quotes_checked": sum((d.get("quotes_checked") or 0) for d in doc.get("sports", {}).values()),
            "lines_checked": sum((d.get("markets_checked") or 0) for d in doc.get("sports", {}).values()),
            "books": sorted({b.get("label") or b.get("id") for b in doc.get("books") or ()})}


# ------------------------------------------------------------------------------------------------------------- parts

def part_keys(seen):
    """The parts one sport set reads: EV by its market sports, arbitrage by the sports the market sheet holds."""
    import workspace_ev as we
    out = []
    if ev_on():
        out.append(("ev", tuple(s for s in we.MARKET_SPORTS if s in seen)))
    if auto_arb_on():
        out.append(("arb", tuple(s for s in ARB_SPORTS if s in seen)))
    return out


_BUSY = b'{"error":"temporarily_busy"}'
COUNTS = dict.fromkeys(("made", "changed", "late_member", "late_background", "no_room", "rechecked", "unsettled", "slips_kept", "slips_dropped"), 0)
_RATE = {}                 # id(srv) -> {"c": count, "t": time, "busy": bool}
_RATE_LOCK = threading.Lock()


def _busy(srv):
    """True while members are being served in a burst: more than BURST_RPS requests a second (srv.REQUESTS_SEEN, counted in
    server.Handler). Review 2026-11-21: the old version slept BURST_WINDOW_S on EVERY call to sample, making a quiet cycle ~60x
    slower than its CPU. Now the rate is the count moved since the previous sample, re-sampled at most every BURST_WINDOW_S
    (in between the last answer stands); only the very first sample for a server waits one window to get a baseline."""
    seen = getattr(srv, "REQUESTS_SEEN", None)
    if not seen:
        return False
    key = id(srv)
    with _RATE_LOCK:
        st = _RATE.get(key)
    if st is None:
        c0, t0 = seen[0], time.perf_counter()
        time.sleep(BURST_WINDOW_S)                       # one baseline window per server, ever
        now, c = time.perf_counter(), seen[0]
        st = {"c": c, "t": now, "busy": (c - c0) / (now - t0) > BURST_RPS}
        with _RATE_LOCK:
            _RATE[key] = st
        return st["busy"]
    now, c = time.perf_counter(), seen[0]
    with _RATE_LOCK:
        dt = now - st["t"]
        if dt >= BURST_WINDOW_S:
            st.update(busy=(c - st["c"]) / dt > BURST_RPS, c=c, t=now)
        return st["busy"]


def _pacer(srv=None, defer_until=0.0):
    """Called between units of background work (entries; every workspace_ev.YIELD_EVERY legs inside the shared pricing): sleeps
    PACE x the CPU this thread used since the last call, then, during a member burst, waits for a quiet moment - at most
    MAX_DEFER_S per part in all, and only before `defer_until` (the time the part's current copy stops being served). With no
    servable copy (defer_until 0) it never waits: members would be waiting on this very build."""
    st = {"last": time.thread_time(), "used": 0.0, "deferred": 0.0}

    def pace():
        c = time.thread_time()
        d = max(0.0, c - st["last"])
        st["used"] += d
        if d * PACE >= 0.001:                            # yield in proportion to real work; no fixed 2 ms floor per call
            time.sleep(min(MAX_PAUSE_S, d * PACE))       # (thousands of floor sleeps made a 0.3 s-CPU cycle take 12 s)
        while not st.get("working") and st["deferred"] < MAX_DEFER_S and time.time() < defer_until and _busy(srv):
            time.sleep(BURST_WINDOW_S)                   # only a real burst waits (a quiet moment is re-checked next window)
            st["deferred"] += BURST_WINDOW_S
        st["last"] = time.thread_time()
    pace.state = st
    return pace


class _Deferred(Exception):
    """The nested sheet did not receive a memory reservation, or the scan has no reason to go on (_stopper)."""


def one_reading():
    """SCOUT_AUTO_ONE_READ_0102=0: every entry reads and prices the boards itself and a scan has no end, as before 2027-01-02."""
    return os.environ.get("SCOUT_AUTO_ONE_READ_0102", "1").strip().lower() not in ("0", "off", "no", "false")


@contextmanager
def _place(mb, optional):
    """-> (admitted, leave): a build slot that can be handed back before the work ends. Live 2027-01-02: one scan held one of the three
    slots for 74 s, and boards were refused meanwhile. Only the reading of the boards and their prices needs it. The reading itself is
    kept until the scan ends, so what it holds stays counted until then (a flat 440 MB refused 12 of 120 boards in a busy-server test)."""
    import background_turn
    import membudget
    import workspace_ev as we
    with ExitStack() as held, ExitStack() as slot:
        admitted = slot.enter_context(background_turn.allocation(mb, optional=optional))

        def leave():
            if admitted and not left:
                left.append(1)
                if background_turn.pressure_on():
                    held.enter_context(membudget.held_room(min(mb, we.held_mb())))
                slot.close()
        left = []
        yield admitted, leave


def _stopper(srv, key, pace, revision, leave=None):
    """Called after each entry: ends a scan whose time is up, or (arbitrage, which has no recheck) whose inputs changed."""
    own = threading.current_thread() is not _THREAD["t"]
    end, used = monotonic() + (MEMBER_SCAN_S if own else SCAN_S), [time.thread_time()]

    def in_time():
        if monotonic() > end:
            COUNTS["late_member" if own else "late_background"] += 1
            _LATE[key] = time.time()
            raise _Deferred

    def check():
        in_time()
        _THREAD["entries"] = _THREAD.get("entries", 0) + 1
        if leave is not None and key[0] == "ev":
            leave()                                      # the boards are read: the rest is small, other pages may build
        if not own and pace is None:
            cpu = time.thread_time()
            time.sleep(min(MAX_PAUSE_S, PACE * max(0.0, cpu - used[0])))
            used[0] = time.thread_time()
        if key[0] != "ev" and _revision(srv, key, time.time()) != revision():
            raise _Deferred
    check.in_time = in_time
    return check


def _recheck(srv, key, part):
    """This part with only the slips whose every pick still holds on what is published NOW: the same offer (revision, line, side), still
    in Auto-build's pool, still beating the entry at the books' current prices. A slip never gets a later deadline than it had.
    None when a pick cannot be looked up. 2027-01-02: one moved price anywhere in NBA / NFL used to throw every made slip away, so on a
    full night none was ever shown."""
    import workspace_api as wa
    import workspace_ev as we
    from workspace_price_slips import ev_expiry, offer_matches
    only = {}
    for h in part.get("entries") or ():
        for s in h["slips"]:
            for l in s["legs"]:
                if not (l.get("sport") in key[1] and l.get("book") and l.get("row_id") is not None):
                    return None
                only.setdefault(l["sport"], set()).add((l["book"], l["row_id"]))
    heads, allowed = [], dict.fromkeys(key[1], True)
    sports = [s for s in we.MARKET_SPORTS if s in key[1]]
    with we.pinned(only or {"": ()}):
        for h in part.get("entries") or ():
            if not h["slips"]:
                heads.append(h)
                continue
            d = we.build(srv, we.params({"app": h["app"], "entry": h["entry"], "n": str(h["n"])}, ()), allowed)
            rows = {(r["key"], r["side"]): r for r in _fresh_positive(d)}
            pool = {(l["sport"], l["book"], l["row_id"], l["side"]): l for l in wa.ev_supported(srv, h["app"], sports, d)}
            keep = []
            for s in h["slips"]:
                legs, found = [], []
                for l in s["legs"]:
                    now_leg = pool.get((l["sport"], l["book"], l["row_id"], l["side"]))
                    row = rows.get(("|".join((l["sport"], l["book"], str(l["row_id"]))), l["side"]))
                    if (now_leg is None or not offer_matches(now_leg, row) or row["line"] != l["line"]
                            or row.get("revision") != l.get("revision") or row.get("be") != l.get("be")):
                        break
                    legs.append(_leg_view(now_leg, row))
                    found.append(now_leg)
                end, was = (ev_expiry(found, d) if len(found) == len(s["legs"]) else None), _ts(s.get("expires_at"))
                if end is None or was is None or min(end, was) <= time.time():
                    continue
                keep.append(dict(s, legs=legs, min_ev=min(x["ev"] for x in legs),
                                 mean_ev=round(sum(x["ev"] for x in legs) / len(legs), 4), expires_at=_iso(min(end, was))))
            COUNTS["slips_kept"] += len(keep)
            COUNTS["slips_dropped"] += len(h["slips"]) - len(keep)
            heads.append(dict(h, slips=keep))
    return dict(part, entries=_by_best(heads))


def _settle(srv, key, part):
    """(part, revision) of slips that hold on inputs which did not change while they were looked at, or None."""
    for _ in range(3):
        at, revision = time.time(), _revision(srv, key, time.time())
        try:
            made = _recheck(srv, key, part)
        except Exception as e:                           # noqa: BLE001 - never shown unchecked: a full scan decides
            _THREAD["errors"] += 1
            _THREAD["last_error"] = type(e).__name__
            made = None
        if made is None:
            return None
        if revision == _revision(srv, key, time.time()):
            if any(h["slips"] for h in part.get("entries") or ()):
                made = dict(made, as_of=_iso(at))        # with no slip nothing was looked at again: the scan's own time stays
            return made, revision, at
    COUNTS["unsettled"] += 1
    return None


def _refresh(srv, key, entry):
    """A scan younger than EV_KEEP_S whose inputs changed or whose look is old: only its slips are looked at again."""
    now = time.time()
    if (not one_reading() or key[0] != "ev" or entry is None or entry["part"].get("state") != "ok" or entry["part"].get("kept")
            or not 0 <= now - entry["t0"] < EV_KEEP_S):
        return None
    got = _settle(srv, key, entry.get("whole") or entry["part"])          # all it made: a board that comes back brings its slips back
    if got is None:
        return None
    COUNTS["rechecked"] += 1
    made = dict(entry, part=got[0], revision=got[1], tried=got[2])
    with _LOCK:
        if _PARTS.get(key) is not entry:
            return _PARTS.get(key)
        _PARTS[key] = made
    return made


def _revision(srv, key, now):
    """Only already-published inputs for these sports. Never poll a provider
    or parse a board just to decide if a ready slip can still be served."""
    import self_audit
    import workspace_ev as we
    import workspace_listings as listing
    import workspace_live_prices as live
    import workspace_markets as wm
    kind, sports = key
    posted = tuple(row for _, rows in wm._published() for row in rows if row[0] in sports)
    direct = tuple((lg, live.revision(live.cached(srv, lg, now)))
                   for lg in sports if lg in we.MARKET_SPORTS)
    apps = eligibility = ()
    if kind == "ev":
        import workspace_api as api
        import workspace_sports as ws
        # The slip pool honors a current omission even while further
        # listing reads are disabled. Use that same published view here.
        apps = tuple((lg, we._listing_mark(view)) for lg in sports if (view := listing._now(lg)))
        # A verified starter withdrawal can replace the local index and hold
        # picks without changing the external ETags, clock or number of rows.
        # A 304 only updates 'at'. Avoid a miss until an age boundary crosses.
        eligibility = (api.sq.source_holds_on(), tuple(
            (lg, id(snap.get("index")), api._gen_aged(lg, snap, now),
             api.grade_every.mark(lg) if api.gen_sports.board_on() else "off")
            for lg in sports if lg in api.AGED_SPORTS and (snap := ws._SNAP.get(lg))))
    return self_audit.gen(), posted, direct, apps, eligibility


def _only_grades(was, now):
    """Between these two revisions of an EV part nothing but the number of a board's grades moved."""
    try:
        (*a, (held, old)), (*b, (holds, new)) = was, now
        return a == b and held == holds and [x[:-1] for x in old] == [x[:-1] for x in new]
    except (TypeError, ValueError):
        return False


def _usable(srv, key, entry, now):
    return (entry is not None and now - entry["tried"] < SERVE_MAX_S
            and (srv is None or entry.get("revision") == _revision(srv, key, now)))


def _build_part(srv, key, pace=None):
    """Only a single-flight leader reserves memory. A pressure denial is
    transient. A failed read may keep a good answer only for the same inputs."""
    import background_turn
    import workspace_ev as we
    kind, sports = key
    allowed = dict.fromkeys(sports, True)
    if pace is not None:
        pace.state["working"] = True
    with _place(440 if kind == "ev" else 650, pace is not None) as (admitted, leave):
        if not admitted:
            COUNTS["no_room"] += 1
            if pace is not None and one_reading() and key not in _PARTS:
                _LATE[key] = time.time()                 # nobody has this part: its next try stands in a member's line
            return None
        t0, c0 = time.time(), time.thread_time()
        _THREAD["entries"] = 0
        revision = _revision(srv, key, t0)

        def first_changed():
            nonlocal revision
            current = _revision(srv, key, time.time())
            if current == revision:
                return False
            was, revision = revision, current
            return "grades" if key[0] == "ev" and _only_grades(was, current) else True

        we._PACE.fn = pace
        try:
            _SCAN.go_on = _stopper(srv, key, pace, lambda: revision, leave) if one_reading() else None
            we._PINNED.stop = getattr(_SCAN.go_on, "in_time", None)
            part = ev_part(srv, allowed, pace, first_changed) if kind == "ev" else arb_part(srv, allowed, t0, pace)
        except _Deferred:
            return None
        except Exception as e:                           # noqa: BLE001
            part = {"state": "unavailable", "error": type(e).__name__, ("entries" if kind == "ev" else "pairs"): []}
        finally:
            we._PACE.fn = _SCAN.go_on = we._PINNED.stop = None
    if pace is not None:
        pace()
    cpu = pace.state["used"] if pace is not None else time.thread_time() - c0
    t1 = time.time()
    tried, whole, fresh = t0, part, None
    long = kind == "ev" and one_reading() and t1 - t0 > LOOK_S and part.get("state") == "ok"
    if long or revision != _revision(srv, key, t1):
        got = None                                       # do not publish a scan across a withdrawal
        if kind == "ev" and one_reading() and part.get("state") == "ok":
            got = _settle(srv, key, part)                # ... its slips that still hold are published
        if got is None:
            COUNTS["changed"] += 1
            return None
        part, revision, tried = got
        part = dict(part)
        fresh = part.pop("as_of", None)
    COUNTS["made"] += 1
    nxt = t1 + CYCLE_S * max(1.0, cpu / CYCLE_CPU_S)
    with _LOCK:
        old = _PARTS.get(key)
        if (part.get("state") == "unavailable" and old and old["part"].get("state") == "ok"
                and old.get("revision") == revision):
            entry = dict(old, tried=t0, next=nxt, cpu=cpu, part=dict(old["part"], kept=True))
        else:
            part["as_of"] = fresh or _iso(t0)
            whole.setdefault("as_of", _iso(t0))
            part["max_age_s"] = keep_max_s()
            whole.setdefault("max_age_s", part["max_age_s"])
            entry = {"whole": whole, "t0": t0, "tried": tried, "next": nxt, "cpu": cpu, "part": part, "revision": revision}
        _PARTS[key] = entry
        _LATE.pop(key, None)
        _THREAD["last_cycle_s"] = round(t1 - t0, 3)
        _THREAD["last_cycle_cpu_s"] = round(cpu, 3)
        _THREAD["last_deferred_s"] = round(pace.state["deferred"], 2) if pace is not None else 0.0
    return entry


def _look(srv, key, old):
    with _LOCK:
        current = _PARTS.get(key)
    if current is not old and _usable(srv, key, current, time.time()):
        return 200, current
    made = _refresh(srv, key, current)
    return (200, made) if made is not None else (404, b"{}")


def _with_worker(key):
    """A member's scan of this part ran out of time a moment ago: the background thread is making it."""
    t = _THREAD["t"]
    return (0 <= time.time() - _LATE.get(key, -1e9) < SCAN_S and t is not None and t.is_alive() and t is not threading.current_thread())


def _wanted(key, e, now):
    """The background scan takes a member's place in the line: nobody else makes this part, and someone reads it."""
    if not one_reading() or now - _USED.get(key, 0) > WANTED_S:
        return False
    return key in _LATE if e is None else key[0] == "ev" and now - e["t0"] > EV_KEEP_S * .4      # a scan takes up to 100 s on a full night


def _ensure(srv, key, force=False, pace=None):
    """Wait out a burst before taking either the flight or the reservation.
    Members can replace a withdrawn copy while the background scan waits."""
    with _LOCK:
        old = _PARTS.get(key)
    if _usable(srv, key, old, time.time()):
        if not force:
            return old
        if pace is not None:
            pace()

    def scan():
        with _LOCK:
            current = _PARTS.get(key)
        if current is not old and _usable(srv, key, current, time.time()):
            return 200, current
        if not force and _with_worker(key):
            return 503, _BUSY
        made = _build_part(srv, key, pace)
        return (200, made) if made is not None else (503, _BUSY)

    if not force and one_reading():
        # A flight of its own: a page must not wait for the background scan to have the made slips looked up again.
        st, result = srv.shared(("ws_auto_look", key), lambda: _look(srv, key, old), ttl=0)
        if st == 200:
            return result
        busy, since = _THREAD.get("key"), _THREAD.get("since") or 0
        if busy == key and time.time() - since > JOIN_S and threading.current_thread() is not _THREAD["t"]:
            return None
    st, result = srv.shared(("ws_auto_part", key), scan, ttl=0)
    return result if st == 200 else None


def _trim(kind, entry, now):
    """The part as shown at `now`: expired slips / pairs dropped; a kept part past keep_max_s() reads unavailable.
    -> (part, the next time this answer changes by age alone)."""
    part, nxt = entry["part"], float("inf")
    items = "entries" if kind == "ev" else "pairs"
    if part.get("kept"):
        lim = entry["t0"] + keep_max_s()
        if now >= lim:
            return {"state": "unavailable", items: [], "as_of": part.get("as_of")}, float("inf")
        nxt = lim

    def alive(x):
        # A receipt has an explicit quote deadline. Fail closed on a missing
        # or malformed one and observe earlier offers, locks and starts too.
        t = _ts(x.get("expires_at"))
        if t is None or not math.isfinite(t):
            return False, None
        for row in (x, *(x.get("legs") or ())):
            for field in ("start_utc", "lock_utc", "offer_until"):
                if row.get(field) is not None:
                    value = _ts(row[field])
                    if value is None or not math.isfinite(value):
                        return False, None
                    t = min(t, value)
        return t > now, t

    part = dict(part)
    if kind == "ev" and part.get("entries"):
        es = []
        for h in part["entries"]:
            keep = []
            for s in h.get("slips") or ():
                ok, t = alive(s)
                if ok:
                    keep.append(s)
                    if t is not None:
                        nxt = min(nxt, t)
            es.append(h if len(keep) == len(h.get("slips") or ()) else dict(h, slips=keep))
        part["entries"] = _by_best(es)
    if kind == "arb" and part.get("pairs"):
        keep = []
        for pr in part["pairs"]:
            ok, t = alive(pr)
            if ok:
                keep.append(pr)
                if t is not None:
                    nxt = min(nxt, t)
        part["pairs"] = keep
    return part, nxt


def _stamp_of(entries):
    # A publication can be replaced twice on the same clock tick.
    return tuple((k, id(e), e and e["tried"]) for k, e in entries)


def _stamp(seen):
    with _LOCK:
        return _stamp_of((k, _PARTS.get(k)) for k in part_keys(seen))


def _assemble(seen, now=None, *, srv=None):
    """The served body for one sport set from its current parts, stored with the stamp of the parts it was made from."""
    now = time.time() if now is None else now
    keys = part_keys(seen)
    with _LOCK:
        entries = [(k, _PARTS.get(k)) for k in keys]
    doc = {"version": "auto-1", "as_of": None, "cycle_s": CYCLE_S, "ev": None, "arb": None}
    nxt, oldest = float("inf"), None
    for (kind, _s), e in entries:
        if e is None:
            continue
        part, x = _trim(kind, e, now)
        doc[kind] = part
        nxt = min(nxt, x)
        oldest = e["t0"] if oldest is None else min(oldest, e["t0"])
    doc["as_of"] = _iso(oldest if oldest is not None else now)     # the OLDEST part's build time; each part carries its own
    body = json.dumps(doc, default=str, separators=(",", ":")).encode()
    if srv is not None and any(not _usable(srv, k, e, now) for k, e in entries):
        return None
    with _LOCK:
        if any(_PARTS.get(k) is not e for k, e in entries):
            return None
        _STORE[seen] = {"stamp": _stamp_of(entries), "body": body, "expires": nxt}
    return body


def _rebuild(srv, seen, force=True):
    """(200, body): the parts of this sport set (rebuilt now with force, else only the ones not current), assembled."""
    for k in part_keys(seen):
        if _ensure(srv, k, force=force) is None:
            return 503, _BUSY
    body = _assemble(seen, srv=srv)
    if body is None and one_reading():                   # a price moved in between: look once more
        if any(_ensure(srv, k) is None for k in part_keys(seen)):
            return 503, _BUSY
        body = _assemble(seen, srv=srv)
    return (200, body) if body is not None else (503, _BUSY)


# ------------------------------------------------------------------------------------------------------------- serve

def _loop():
    while enabled():
        srv = _THREAD["srv"]
        now = time.time()
        with _LOCK:
            for k in [k for k, t in _DEMAND.items() if now - t > IDLE_S]:
                _DEMAND.pop(k, None)
                _STORE.pop(k, None)
            seens = list(_DEMAND)
        keys = {k for s in seens for k in part_keys(s)}
        with _LOCK:
            for k in [k for k in _PARTS if now - _USED.get(k, 0) > IDLE_S]:
                _PARTS.pop(k, None)                      # nobody read it for IDLE_S (sets past MAX_SETS keep theirs too)
                _USED.pop(k, None)
            due = sorted(k for k in keys if k not in _PARTS or now >= _PARTS[k]["next"] or _wanted(k, _PARTS[k], now))
        for key in due:
            try:
                _THREAD["scanning"] = True
                with _LOCK:
                    e = _PARTS.get(key)
                    # serve() records demand before it starts the member build.
                    # A denied optional scan would cache a failure even when
                    # the member slot is free. Leave a missing part to that
                    # request and its retries, then let the worker recover it.
                    first = _wanted(key, e, time.time())
                    if e is None and not first and key in _USED and 0 <= time.time() - _USED[key] < MAX_DEFER_S:
                        continue
                until = e["tried"] + SERVE_MAX_S - 10 if e else 0.0      # stop waiting before members would need this build
                _THREAD.update(key=key, since=time.time())
                _ensure(srv, key, force=True, pace=None if first else _pacer(srv, until))
                _THREAD["cycles"] += 1
            except Exception as e:                       # noqa: BLE001 - the loop never dies on one bad build
                _THREAD["errors"] += 1
                _THREAD["last_error"] = type(e).__name__
            finally:
                _THREAD["scanning"], _THREAD["key"] = False, None
        now = time.time()
        for seen in seens:
            with _LOCK:
                hit = _STORE.get(seen)
            if hit is None or hit["stamp"] != _stamp(seen) or now >= hit["expires"]:
                try:
                    _assemble(seen, now, srv=srv)
                except Exception as e:                   # noqa: BLE001
                    _THREAD["errors"] += 1
                    _THREAD["last_error"] = type(e).__name__
        time.sleep(1)


def start(srv):
    """The one background thread. Idempotent; a no-op with both flags off."""
    if not enabled():
        return False
    with _LOCK:
        _THREAD["srv"] = srv
        t = _THREAD["t"]
        if t is not None and t.is_alive():
            return True
        _THREAD["t"] = threading.Thread(target=_loop, name="auto-ev-arb", daemon=True)
        _THREAD["t"].start()
    return True


def _current(seen, hit, now, *, srv=None):
    """The stored body is still the answer: made from the parts held now, each built (or tried) within SERVE_MAX_S, and
    nothing in it has passed its age limit."""
    if hit is None or now >= hit["expires"]:
        return False
    with _LOCK:
        entries = [(k, _PARTS.get(k)) for k in part_keys(seen)]
    if any(not _usable(srv, k, e, now) for k, e in entries):
        return False
    return hit["stamp"] == _stamp_of(entries)


def serve(srv, allowed, now=None):
    """(status, body) for one member: the current assembled answer for their sport set, else one single-flight build."""
    # Unrelated sports do not create additional stored documents or demands.
    seen = tuple(sorted({sport for _, sports in part_keys(seen_of(allowed)) for sport in sports}))
    now = time.time() if now is None else now
    with _LOCK:
        if seen in _DEMAND or len(_DEMAND) < MAX_SETS:
            _DEMAND[seen] = now
        for k in part_keys(seen):
            _USED[k] = now
        hit = _STORE.get(seen)
    start(srv)
    if _current(seen, hit, now, srv=srv):
        return 200, hit["body"]
    # shared is for coalescing only. Never let another TTL restore an expired
    # receipt after _current has rejected it. A pressure miss gets the
    # existing short failure backoff before the page's bounded GET retry.
    status, body = srv.shared(("ws_auto_doc", seen), lambda: _rebuild(srv, seen, force=False), ttl=0)
    if status == 200:
        # A waiter can be released after a newer publication or after the
        # selected legs expire. Only hand it the still-current stored bytes.
        with _LOCK:
            hit = _STORE.get(seen)
        if not _current(seen, hit, time.time(), srv=srv):
            return 503, _BUSY
        body = hit["body"]
    return status, body


def status():
    with _LOCK:
        return {"counts": dict(COUNTS), "late": len(_LATE), "sets": len(_STORE), "parts": len(_PARTS), "demand": len(_DEMAND), "alive": bool(_THREAD["t"] and _THREAD["t"].is_alive()),
                **{k: _THREAD[k] for k in ("cycles", "errors", "last_error", "last_cycle_s", "last_cycle_cpu_s", "last_deferred_s", "scanning")},
                "entries": _THREAD.get("entries")}


def reset():
    with _LOCK:
        _STORE.clear()
        _DEMAND.clear()
        _PARTS.clear()
        _USED.clear()
        _LATE.clear()
