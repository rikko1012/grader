"""SCOUT_PICKEM_EV (default off): the pick'em +EV board (competitor spec 4.1), route #/ev under Tools.

For every open PrizePicks / Underdog standard line on the NBA / NFL boards: the books the sports service already holds for
that market (FanDuel, BetRivers, Bovada, Kalshi, Polymarket - the snapshot's own book rows, no provider request is made
here) -> the market's fair chance AT THE APP'S EXACT LINE (gradecore.fair with exact=True) -> the selected entry's per-leg
break-even from the verified payout tables -> EV = p / be - 1 (gradecore.ev_board).

Owner 2026-11-12 ("use 2 independent books by default, matching the exact line, period and settlement rules. Two sites
using the same underlying feed shouldn't count twice"):
  - a book counts only on the app's exact line (nothing is shifted from another line), on the same stat and period (the
    snapshot attaches book rows per event / player / stat / scope; a row of another scope is not attached), and only when
    it settles the prop like the app does - gradecore.book_rules.for_pickem; a rule that is not confirmed = not used;
  - "books" counts pricing FAMILIES (gradecore.book_rules.FAMILY), so two sites on one feed are one; the default minimum is
    ev_board.MIN_BOOKS_DEFAULT (2). A member may lower it to 1; such rows carry one_book / the "1 book" label;
  - every shared build's legs that beat the entry are queued for the record (workspace_ev_log), off the request path. The chance the board prints (Grader's model) is shown beside the market fair, never blended: no blend
weight is fitted and the calibration layers are off. CS2 / LoL lines (and NBA / NFL lines no book prices) are "model only"
and ranked in their own list. A leg whose quotes are all stale / one-sided / wide gets no EV: it is hidden and counted.

Member filters that change the fair chance (weights preset or per-book weights, devig method, min books, required books, min
liquidity, max width) and the entry type are server parameters, each normalised to a short fixed list so the number of
distinct builds stays small. Display filters (sport, search, odds-to-hit range, quick filters, EV only) run in the page.

For 700 members: one priced build per (parameters, sports the member sees) every TTL s through srv.shared; the fair chances
behind it are memoised per (board generation, fair parameters), so changing only the entry type re-prices nothing.
This module imports no lol or sports package."""
from collections import Counter
import contextvars
import json
from itertools import count
import math
import os
import sys
import threading
import time
import zlib
from contextlib import contextmanager
from dataclasses import replace
from functools import lru_cache

import workspace_books as wb

TTL = 30
FLAG = "SCOUT_PICKEM_EV"
APPS = ("prizepicks", "underdog")
APP_LABEL = {"prizepicks": "PrizePicks", "underdog": "Underdog"}
MARKET_SPORTS = ("nba", "nfl")
MODEL_EV_HIDDEN = ("nba", "nfl")                # no return figure on a leg with no book price (owner audit 2026-11-06, T5)
MODEL_SPORTS = ("cs2", "lol")
PREDICTION = ("kalshi", "polymarket")
MAX_REQUIRED = 2
_LOCK = threading.Lock()
_FAIR = {}                          # (board token, fair params) -> {(sport, app, offer id, side): leg}
_PACE = threading.local()           # workspace_auto's background scan sets .fn on its own thread: called every YIELD_EVERY legs


YIELD_EVERY = 25                    # ~30 ms of pricing between checks
# evopen-1224: a member who OPENS the page (open=1) gets the last answer at once, with the time it was built, while one build behind it
# makes the next one (a cold build took 18 s live on 2026-12-24, and every newly read price starts a new shared answer). Compressed:
# LAST_MAX answers of ~40 KB. Everything else - the minute read, generating, the recheck before a copy - reads the current answer as
# before, and the page itself drops every leg whose book prices passed their age limit.
LAST_S, LAST_MAX, LAST_BYTES = 600, 6, 2_000_000
_LAST = {}                          # (params, sports seen, test namespace) -> (built at, compressed body)
_FIT = {}                           # (app, sports seen, test namespace) -> (at, entry, n): the entry a member without a choice opens on
_BUSY = set()


def _yield(i):
    """Let the background scan give the CPU back between chunks of legs. A member's build (any other thread) never waits."""
    if i % YIELD_EVERY == 0:
        fn = getattr(_PACE, "fn", None)
        if fn is not None:
            fn()
        stop = getattr(_PINNED, "stop", None)
        if stop is not None:
            stop()                                 # the scan's own time limit also counts inside one long reading


def enabled():
    return os.environ.get(FLAG, "").strip() == "1"


def _label(p):
    import workspace_sports
    return workspace_sports.book_label(p)


def base_book(p):
    """A feed's book name ('oddsapi:fanduel' and 'fanduel' are one book, counted once)."""
    return str(p or "").split(":")[-1].lower()


def default_entry(app):
    """The entry the board opens on: the in-app entry that needs the LOWEST chance per leg (PrizePicks: 6-pick Flex, 54.2%;
    Underdog: Standard 2-pick, 53.5%). The 2026-11-12 check found PrizePicks opened on its hardest entry (Power 2-pick, 57.7%)
    and so read "0 plays"; the needed chance is on every entry in the picker and in the list heading."""
    t = _tables()
    if app not in t["default"]:
        es = [e for e in t["entries"] if e["app"] == app]
        if not es:
            t["default"][app] = (("power" if app == "prizepicks" else "standard"), 2)
        else:
            e = min(es, key=lambda e: (round(e["break_even"], 6), e["n"]))
            t["default"][app] = (e["entry"], e["n"])
    return t["default"][app]


# ------------------------------------------------------------------------------------------------------------- params

_TABLES = {}


def _tables():
    """The verified entry list and each app's default entry, worked out once per payout table (both payout reads are cached by
    gradecore.payouts, so this is once per process). Before 2026-11-20 every leg of every build re-solved every Flex table
    (default_entry -> entries -> payouts.entry_types): 83% of a build. Same numbers, computed once."""
    from gradecore import payouts
    import workspace_rules
    cfg, raw = payouts.pickem_config(), payouts._pickem_raw()
    hit = _TABLES.get("v")
    if hit is not None and hit[0] is cfg and hit[1] is raw:      # held references: an identity check, never a reused id
        return hit[2]
    es = [{"app": e["book"], "entry": e["entry"], "n": e["n"], "break_even": e["break_even"], "american": e["american"]}
          for e in payouts.entry_types() if e["book"] in APPS and e["break_even"] is not None
          and payouts.in_app(e["book"], e["entry"], e["n"])
          # audit-1215 #8: an Underdog entry the slip rules give no payout (4-pick Flex: two published tables) is not priced here either
          and not (e["book"] == "underdog" and e["entry"] == "flex" and e["n"] not in workspace_rules.UD_FLEX_LISTED)]
    t = {"entries": es, "default": {}}
    _TABLES["v"] = (cfg, raw, t)
    return t


def entries():
    """Every verified (app, entry, n) with its break-even, for the entry picker."""
    return [dict(e) for e in _tables()["entries"]]


def _choice(v, choices, default):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return default
    return min(choices, key=lambda c: abs(c - x))


def params(q, books=()):
    """The query -> a normalised, hashable parameter tuple (unknown values fall back to the defaults)."""
    from gradecore import ev_board, fair
    g = lambda k, d=None: (q.get(k) or d)
    ok = {(e["app"], e["entry"], e["n"]) for e in entries()}
    app = g("app") if g("app") in {a for a, _, _ in ok} else default_app()
    entry = g("entry", "")
    try:
        n = int(g("n", 0))
    except (TypeError, ValueError):
        n = 0
    if (app, entry, n) not in ok:
        entry, n = default_entry(app)
    preset = g("preset", "equal") if g("preset", "equal") in (*fair.PRESETS, "custom") else "equal"
    method = g("method", "worst") if g("method", "worst") in fair.METHODS else "worst"
    try:
        min_books = max(1, min(ev_board.MIN_BOOKS_MAX, int(g("min_books", ev_board.MIN_BOOKS_DEFAULT))))
    except (TypeError, ValueError):
        min_books = ev_board.MIN_BOOKS_DEFAULT
    known = set(books)
    req = tuple(sorted({b for b in str(g("req", "")).lower().split(",") if b in known}))[:MAX_REQUIRED]
    weights = ()
    if preset == "custom":
        w = {}
        for part in str(g("w", "")).lower().split(","):
            b, _, v = part.partition(":")
            if b in known:
                w[b] = _choice(v, ev_board.WEIGHT_CHOICES, 1.0)
        weights = tuple(sorted(w.items()))
    min_liq = _choice(g("min_liq", 0), ev_board.MIN_LIQUIDITY_CHOICES, 0.0)
    max_width = _choice(g("max_width", fair.MAX_WIDTH), ev_board.MAX_WIDTH_CHOICES, fair.MAX_WIDTH)
    return (app, entry, n, preset, method, min_books, req, weights, min_liq, max_width)


def price_limits():
    """Each quote kind's freshness limit less both cache windows (this module's _FAIR memo and srv.shared, TTL each), so a
    price a member sees is never older than gradecore.fair.FRESHNESS_S, however late in both windows it is served."""
    from gradecore import fair
    return {k: max(0.0, v - 2 * TTL) for k, v in fair.FRESHNESS_S.items()}


def default_app():
    """The first app with a verified payout table (PrizePicks: verified by owner sign-off 2026-11-05)."""
    apps = [e["app"] for e in entries()]
    return next((a for a in APPS if a in apps), "underdog")


def _fair_opts(p):
    _app, _e, _n, preset, method, min_books, req, weights, min_liq, max_width = p
    return {"preset": "equal" if preset == "custom" else preset, "weights": dict(weights) or None, "method": method,
            "min_books": min_books, "required_books": req, "min_liquidity": min_liq, "max_width": max_width}


# ------------------------------------------------------------------------------------------------------------- inputs

def _exchange(v):
    """Keep each executable YES side for cards, never synthesize its opposite."""
    pair = v.split("/") if isinstance(v, str) else v
    if not isinstance(pair, (list, tuple)) or len(pair) != 2:
        return None, None

    def price(x):
        if type(x) not in (int, float, str):
            return None
        try:
            p = float(x)
        except (ValueError, OverflowError):
            return None
        return p if 0 < p < 1 else None

    bid, ask = map(price, pair)
    if bid is not None and ask is not None and bid > ask:
        return None, None
    return bid, ask


def _num(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x > 1 else None


def quotes_of(rows, sport=None):
    """The snapshot's book rows of one market -> gradecore.fair.Quote list (no price is changed here). Each quote's cluster is
    its pricing family. A book whose settlement is known to differ from the app's is marked excluded (listed as left out with
    that fact, never priced). A book whose rule is not confirmed, or that is never a price source, is not a price for this
    board at all and is not listed (owner 2026-10-16: nothing unconfirmed on a member page) - the admin table
    (/admin/ev_log.json) shows which books those are. Polymarket carries the measured sit-out share (book_rules.for_pickem)."""
    from gradecore import book_rules
    from gradecore.fair import Quote
    out = []
    for b in rows or ():
        plat, kind = b.get("platform"), b.get("kind")
        if kind in (None, "none") or b.get("line") is None:
            continue
        seen = wb._ts(b.get("seen_at"))
        seen = float("nan") if seen is None else seen
        book = base_book(plat)
        ok, share, why = book_rules.for_pickem(book, sport)
        if not ok and why != book_rules.REASON_DIFFERENT:
            continue
        fam = book_rules.family_of(book)
        if kind == "mid" or plat in PREDICTION:
            bid, ask = _exchange(b.get("over")) if kind == "mid" else (None, None)
            out.append(Quote(book=book, line=float(b["line"]), observed_at=seen, kind="exchange", bid=bid, ask=ask, cluster=fam,
                             sit_out=share or 0.0, excluded=None if ok else why))
            continue
        out.append(Quote(book=book, line=float(b["line"]), observed_at=seen, over=_num(b.get("over")), under=_num(b.get("under")),
                         cluster=fam, excluded=None if ok else why))
    return out


_LEGS = {}
_SCAN_ORDER = count()


def research_identity(r):
    """An exact NBA/NFL price join. Never match the reused offer id alone."""
    o, e, p, m = (r.get(k) or {} for k in ("offer", "event", "player", "market"))
    parts = (r.get("sport"), o.get("platform"), o.get("offer_id"), o.get("revision"),
             e.get("id"), p.get("key"), m.get("stat"), m.get("period"))
    if any(type(value) not in (str, int) or value == "" for value in parts):
        return None
    return (*parts, o.get("line"))


def _research_join(r, x):
    """Match the grade record to the actual Sports index before exposing evidence.
    An older snapshot without this identity can still power the existing EV view.
    """
    ident = research_identity(r)
    if not ident or not x or x.get("started"):
        return None
    index = tuple(x.get(k) for k in ("p", "rid", "rev", "e", "pkey", "st", "scope", "l"))
    return ident if index == ident[1:] else None


def _listed_sides(offer, scout):
    sides = ("over", "under")
    if all((offer.get(s) or {}).get("offered") is True for s in sides):
        return True
    # An explicit one-direction PP listing may still show an independent
    # market chance. It has no entry price (payouts.unpriced_pp), and a
    # suspended side on an ordinary listing is never this exception.
    fact, side = scout.get("offer_fact") or {}, scout.get("side")
    return (offer.get("platform") == "prizepicks" and fact.get("kind") == "one_sided"
            and fact.get("actionable") is True and side in sides
            and all((offer.get(s) or {}).get("offered") is (s == side) for s in sides))


_SCANNING = {}


@contextmanager
def _scan(kind, key):
    """One cold computation per exact input, across entries, sports tabs and members.
    Network reads finish before entering. The paced background worker may pause
    for a member burst so it must never occupy a slot in front of that burst.
    """
    if getattr(_PACE, "fn", None) is not None:
        yield
        return
    ident = (kind, key)
    with _LOCK:
        slot = _SCANNING.get(ident)
        if slot is None:
            slot = _SCANNING[ident] = [threading.Lock(), 0]
        slot[1] += 1
    try:
        with slot[0]:
            yield slot
    finally:
        with _LOCK:
            slot[1] -= 1
            if not slot[1]:
                _SCANNING.pop(ident, None)


def _listing_mark(view):
    return (id(view.get("cards")), view.get("full_at"), id(view.get("omit")), id(view.get("payouts")))


def _legs(srv, only=None):
    """Every open standard pick'em leg the boards hold -> (token, [leg]). leg = dict with the record's display fields, its
    quotes (NBA / NFL) and the printed chances. Memoised per board generation (the token = each board body's identity) and
    re-cut at most every TTL s, so a start time passing drops its legs."""
    import workspace_live_prices as live
    import workspace_listings as listing
    import workspace_market_research as research
    import self_audit
    terms_on = research.draft_terms_on()
    order = next(_SCAN_ORDER)
    boards, token, feeds = [], [("draft_terms", terms_on), ("holds", self_audit.gen())], {}
    now = time.time()
    for sport in MARKET_SPORTS + MODEL_SPORTS:
        try:
            recs, s = wb.records(srv, sport)
        except Exception:                          # noqa: BLE001 - one sport failing never empties the others
            recs, s = None, None
        token.append((sport, None if recs is None else (id(s["body"]), s.get("gen"))))
        if sport in MARKET_SPORTS or recs is not None:
            for app in APPS:
                feed = ((s or {}).get("feeds") or {}).get(app) or {}
                state = "unavailable" if recs is None else feed.get("state", "ok")
                if state != "ok":
                    feeds[sport, app] = "stale" if state == "stale" else "unavailable"
                    token.append((sport, app, state))
        if recs is not None:
            view = listing._now(sport) if sport in MARKET_SPORTS and listing.enabled() else None
            if view:
                token.append((sport, _listing_mark(view)))
            groups = live.active(srv, sport, now) if sport in MARKET_SPORTS else {}
            if groups:
                # Same board generation can now have a different price revision.
                # A withdrawal invalidates the paired fair-chance cache too.
                token.append((sport, live.revision(groups)))
            display = research.direct_books(sport) if sport in MARKET_SPORTS else ()
            if display:
                token.append((sport, display))
            boards.append((sport, recs, s, groups, view, display))
    token = tuple(token)
    if only is not None:
        return token, _build_legs(srv, list(_some(boards, only)), feeds, terms_on, time.time())
    with _scan("legs", token):
        return _materialize(srv, boards, token, feeds, terms_on, order)


class _Legs(list):
    """Keep feed states with this scan when a different sport finishes first."""


def _materialize(srv, boards, token, feeds, terms_on, order):
    now = time.time()
    with _LOCK:
        hit = _LEGS.get("v")
        if hit and hit[0] == token and 0 <= now - hit[1] < TTL:
            return token, hit[2]
    legs = _build_legs(srv, boards, feeds, terms_on, now)
    with _LOCK:
        hit = _LEGS.get("v")
        # The caller may have paused between the NBA and NFL reads. Arrival
        # order of the scans survives same-tick updates and clock corrections.
        if not hit or len(hit) < 5 or hit[4] <= order:
            _LEGS["v"] = (token, now, legs, feeds, order)
    return token, legs


def _build_legs(srv, boards, feeds, terms_on, now):
    import workspace_listings as listing
    import workspace_live_prices as live
    import workspace_market_research as research
    import workspace_sports as ws
    from gradecore import payouts
    legs = _Legs()
    legs.feeds = feeds
    i = 0
    for sport, recs, s, groups, view, display in boards:
        books, one = {}, {}
        direct = research.direct_index(sport, recs, s, groups, now, display)
        if sport in MARKET_SPORTS:
            prices = live.attached(srv, sport, s, groups, now, records=recs)
            for (p, rid), x in (s.get("index") or {}).items():
                if p in APPS:
                    # mem-1223: lines with the very same book rows hold one list of them (`one` keeps the lists, so no id comes back)
                    rows = live.rows_for(prices, x)
                    rows = one.setdefault(tuple(map(id, rows)), rows)
                    books[(p, rid)] = (rows, x.get("st"), x.get("scope"))
        for r in recs:
            i += 1
            _yield(i)
            o, m, sc = r.get("offer") or {}, r.get("market") or {}, r.get("scout") or {}
            app = o.get("platform")
            if app not in APPS or (m.get("line_type") or "standard") != "standard" or o.get("line") is None or r.get("inventory_only"):
                continue
            if (r.get("view_only") or r.get("comparison_only") or r.get("exchange_only")
                    or any(o.get(k) for k in ("closed", "locked", "suspended", "promotional"))
                    or type(o["line"]) not in (float, int) or not math.isfinite(o["line"])):
                continue
            if sport in MARKET_SPORTS and not _listed_sides(o, sc):
                continue
            if ((sc.get("hold") or {}).get("label") in ("Over only", "Under only")):
                continue                           # LoL os-1 / sports cap-2: a one-sided line is never priced (no EV or Edge)
            if (sc.get("offer_fact") or {}).get("actionable") is False:
                continue                           # os-3 (owner 2026-12-01): a line with no pick (side not offered / model favours the missing side)
            ev = r.get("event") or {}
            start = wb._ts(ev.get("start_utc"))
            lock = wb._ts(ev.get("lock_utc") or ev.get("start_utc"))
            if (ev.get("started") or ev.get("locked") or ev.get("status") not in (None, "scheduled", "upcoming", "pregame")
                    or not start or not lock or not math.isfinite(start) or not math.isfinite(lock) or min(start, lock) <= now):
                continue
            k = app, o.get("offer_id")
            until = None
            unavailable = (sport, app) in feeds
            if sport == "lol" and o.get("seen_at") is not None:
                import workspace_lol
                seen = wb._ts(o.get("seen_at"))
                if seen is None or not 0 <= now - seen < workspace_lol.QUOTE_MAX_AGE_S:
                    continue
                lock = min(lock, seen + workspace_lol.QUOTE_MAX_AGE_S)
            if o.get("expires_at") is not None:
                expires = wb._ts(o["expires_at"])
                if expires is None or not math.isfinite(expires) or expires <= now:
                    continue
                lock = min(lock, expires)
            if sport in MARKET_SPORTS:
                if ev.get("status", "scheduled") != "scheduled":
                    continue
                unavailable = ((sport, app) in feeds or bool(view and
                               (k in (view.get("omit") or ()) or k in (view.get("payouts") or ()))))
                stamp = wb._ts(o.get("seen_at"))
                again = (view.get("again") or {}).get(k) if view and listing.seen_again_on() else None
                if again and again <= now:
                    stamp = max(stamp or 0, again)
                if stamp is not None and 0 <= now - stamp < ws.STALE_S:
                    until = wb._iso(stamp + ws.STALE_S)
                elif o.get("seen_at") is not None:
                    unavailable = True
            if lock < start:
                until = wb._iso(min(lock, wb._ts(until) or lock))
            bk, stat, scope = books.get(k, ((), m.get("stat"), None))
            x = (s.get("index") or {}).get(k) or {}
            if (scope is not None and wb._per(scope) != wb._per(m.get("period"))) or (stat and stat != m.get("stat")):
                bk = ()  # The app offer still exists. Another market's prices cannot support it.
            if sport in MARKET_SPORTS and any(x.get(field) is not None and x[field] != expected for field, expected in (
                    ("e", ev.get("id")), ("pkey", (r.get("player") or {}).get("key")),
                    ("rev", o.get("revision")), ("l", o.get("line")))):
                unavailable = True
            if unavailable:
                # The board's price explanation still needs a row to say why.
                # Never attach book prices or expose this offer on EV.
                bk = ()
            ident = None
            if bk and ((s.get("feeds") or {}).get(app) or {}).get("state", "ok") == "ok":
                ident = _research_join(r, (s.get("index") or {}).get((app, o.get("offer_id"))))
            shown = research.direct_prices(sport, r, x, direct, bk, now, display) if display and not unavailable else ()
            terms = None
            if terms_on and sport in MARKET_SPORTS and app == "underdog" and not unavailable and until:
                # A later listing attestation may extend the visibility of a
                # line. Never extend the life of its original payout fields.
                if ((not stat or stat == m.get("stat")) and (scope is None or wb._per(scope) == wb._per(m.get("period")))
                        and (wb._ts(until) or 0) <= (wb._ts(o.get("seen_at")) or 0) + ws.STALE_S
                        and (not r.get("inventory_until") or (wb._ts(until) or 0) <= r["inventory_until"])):
                    terms = research.pick_terms(r, now)
            for side in ("over", "under"):
                so = o.get(side) or {}
                if so.get("offered") is not True:
                    continue
                other = "under" if side == "over" else "over"
                legs.append({"sport": sport, "app": app, "offer_id": o.get("offer_id"), "side": side, "line": float(o["line"]),
                             "key": "|".join(str(x) for x in (sport, app, o.get("offer_id"))), "revision": o.get("revision"),
                             "player": (r.get("player") or {}).get("name"), "team": (r.get("player") or {}).get("team"),
                             "event": ev.get("label"), "start_utc": ev.get("start_utc"), "stat": m.get("stat"), "shape_market": stat,
                             "offer_until": until, "_unavailable": unavailable,
                             "stat_label": m.get("stat_label"), "period_label": m.get("period_label"),
                             "unpriced_pp": payouts.unpriced_pp(o),
                             "multiplier": so.get("payout"), "p_model": sc.get("p_" + side), "p_model_other": sc.get("p_" + other),
                             "p_shown": _shown_p(sc, side), "book_rows": bk, "_research_id": ident, "_posted": shown})
                if terms:
                    legs[-1]["_pick_terms"] = terms      # display only, no price, stake or slip input
                if r.get("personal_0u") is True:
                    legs[-1]["_own_0u"] = True           # cs2-personal-1231: the board's own mark; the page's button says 0U before the tap
    return legs


def _shown_p(sc, side):
    """audit-1215 #3 (pb-2): the chance the board and card PRINT for this side (scout.shown on an "excl_push" record, NBA whole
    line, as upgrade.js printedChanceOf), else the raw chance. Display only: EV / no-push math keeps p_model / p_model_other."""
    d = sc.get("shown") or {}
    if d.get("basis") == "excl_push" and type(d.get("p_push")) in (int, float):
        return d.get("p_" + side)
    return sc.get("p_" + side)


# 2027-01-02: the ready-slip scan prices 17 entries. Each one read every board again and, past the 30 s price memo, priced every leg again:
# 46 s of processor time and 5 minutes on a full NBA / NFL night, in one of the three build slots. Inside pinned() the legs and their
# fair chances are read once and every entry uses them. Ages still count from that reading, and every pick is looked up again on current
# prices before a slip is shown (workspace_auto._recheck). On a full night one reading took 40 s on the live server: with a life of 60 s
# the scan read and priced again and again and never ended, so a reading lasts longer than any scan.
_PINNED = threading.local()
PIN_S = 240
KEEP_READING_S = 15             # a leg read longer ago than this has too little left of its 60 s once every entry is priced (28 s old: 27 slips for 31)


@contextmanager
def pinned(only=None):
    """-> forget(): the next entry reads the boards again. Only this thread.
    only {sport: {(app, offer_id)}}: just these offers, read from the boards and prices published now (the recheck of made slips)."""
    was, _PINNED.by = getattr(_PINNED, "by", None), {}
    had, _PINNED.only = getattr(_PINNED, "only", None), only
    try:
        yield _forget
    finally:
        _PINNED.by, _PINNED.only = was, had


def _on(switch):
    return os.environ.get(switch, "1").strip().lower() not in ("0", "off", "no", "false")


def few_on():
    """SCOUT_EV_FEW_ROWS_0102=0: every entry of a ready-slip scan makes a whole row of every priced leg (51,000 for 1,170 used), as before."""
    return _on("SCOUT_EV_FEW_ROWS_0102")


def own_pool():
    """This thread is a ready-slip scan (or its recheck) that makes Auto-build legs of its own offers only.
    Only with SCOUT_EV_OWN_POOL_0102=1. Otherwise it takes the whole pool of both boards, once per entry: a pool of the scan's offers
    alone has nothing to take the place of a line that is withdrawn while the scan runs (1 slip where the whole pool gives 14)."""
    return getattr(_PINNED, "by", None) is not None and os.environ.get("SCOUT_EV_OWN_POOL_0102", "0").strip() == "1"


def _forget(only_grades=False):
    """Something was published while the first entry was made: all is read again. only_grades: nothing but the number of the boards' grades
    moved, which on a cold board is this scan's own first grading. Legs and prices are not made from those, so they stay, and a pool stays
    while it was made from these very grades. SCOUT_EV_KEEP_READING_0102=0: all is read again then too, as before."""
    pin = _PINNED.by
    if (not only_grades or not _on("SCOUT_EV_KEEP_READING_0102")
            or any(not 0 <= time.time() - v[2] < KEEP_READING_S for k, v in pin.items() if k[0] not in ("rows", "pool", "stamp", "offers"))):
        return pin.clear()       # older prices are read again, as before: a slip needs a reading younger than 60 s
    import workspace_api as wa
    for sport in [k[1] for k in pin if k[0] == "pool"]:
        if not wa.scan_pool_same(sport, pin.get(("stamp", sport))):
            pin.pop(("pool", sport), None)
            pin.pop(("stamp", sport), None)


HELD_MB_PER_LEG = .015       # measured 2027-01-02: 6.8 MB per 1,000 legs with two books each (legs, prices, rows and pool); doubled for more books


def held_mb():
    """What this thread's reading keeps until its scan ends. It holds no board: only the legs, their prices and the kept rows."""
    legs = [v[0] for k, v in (getattr(_PINNED, "by", None) or {}).items() if k[0] not in ("rows", "pool", "stamp", "offers")]
    return max(40, math.ceil(HELD_MB_PER_LEG * sum(map(len, legs))))


def _some(boards, only):
    """The same boards with the records of these players in these games only: the app's offers and every book's price on them."""
    for sport, recs, s, *rest in boards:
        index, want, offers = s.get("index") or {}, set(), only.get(sport) or ()
        for k in offers:
            x = index.get(k) or {}
            if x.get("e") and x.get("pkey"):
                want.add((x["e"], x["pkey"]))
        if offers:
            yield (sport, [r for r in recs if ((r.get("event") or {}).get("id"), (r.get("player") or {}).get("key")) in want
                           or ((r.get("offer") or {}).get("platform"), (r.get("offer") or {}).get("offer_id")) in offers], s, *rest)


def _priced(srv, p, now, *, with_time=False):
    """The fair chance of every leg under these fair parameters, memoised per board generation (the entry type and the
    sports a member sees never re-price)."""
    pin = getattr(_PINNED, "by", None)
    if pin is not None:
        hit = pin.get(p[3:])
        if hit is None or not 0 <= now - hit[2] < PIN_S:
            _PINNED.by = None                      # the one reading of this scan is made the ordinary way
            try:
                if _PINNED.only is None:
                    hit = _priced(srv, p, now, with_time=True)
                    for sport in [k[1] for k in pin if k[0] == "stamp"]:
                        pin.pop(("pool", sport), None)     # the scan's own pool was made for the offers of the earlier prices
                    pin.pop(("offers",), None)
                else:
                    _, legs = _legs(srv, _PINNED.only)
                    now = time.time()
                    hit = legs, _price_legs(legs, p, now)[0], now
                pin[p[3:]] = hit
            finally:
                _PINNED.by = pin
        return hit if with_time else hit[:2]
    token, legs = _legs(srv)
    fkey = (token, p[3:])
    with _scan("fair", fkey) as slot:
        # Readers already waiting on the same input share even a result too
        # large to keep. The reference leaves with the final waiting reader.
        if slot is not None and len(slot) > 2 and 0 <= now - slot[2][0] < TTL:
            stamp, out = slot[2]
        else:
            _, out, stamp = _scan_prices(fkey, legs, p, now)
            if slot is not None:
                slot[2:] = [(stamp, out)]
        return (legs, out, stamp) if with_time else (legs, out)


# Slider changes can produce many distinct prices for the same board in one
# 30s interval. Count unique fair results once, even if two apps share them.
# Budget for the result dict, reason, tuple, containers, per-quote dicts and
# scalar objects. Match the heap cost of a price, not its shorter JSON form.
FAIR_SETS = 4
FAIR_BYTES = 48_000_000


def _keep_prices(key, stamp, out, cost, standard):
    """Already holding _LOCK. Do not extend a price's timestamp on a cache hit."""
    current = _LEGS.get("v")
    if current is not None and current[0] != key[0]:
        return  # an earlier generation finished late
    hit = _FAIR.get(key)
    if hit is not None and hit[0] > stamp:
        return
    for k, row in list(_FAIR.items()):
        if k == key or k[0] != key[0] or stamp - row[0] >= TTL:
            _FAIR.pop(k, None)
    if cost > FAIR_BYTES or FAIR_SETS <= 0:
        return
    # A custom filter should not evict the default used by every new tab.
    used = sum(row[2] for row in _FAIR.values())
    while _FAIR and (len(_FAIR) >= FAIR_SETS or used + cost > FAIR_BYTES):
        choices = [(k, row) for k, row in _FAIR.items() if not row[3] or standard]
        if not choices:
            return
        victim, row = min(choices, key=lambda kv: kv[1][0])
        used -= row[2]
        _FAIR.pop(victim, None)
    _FAIR[key] = stamp, out, cost, standard


def _scan_prices(fkey, legs, p, now):
    with _LOCK:
        hit = _FAIR.get(fkey)
        if hit is not None and 0 <= now - hit[0] < TTL:
            return legs, hit[1], hit[0]
    out, cost = _price_legs(legs, p, now)
    standard = _plain(p)
    with _LOCK:
        _keep_prices(fkey, now, out, cost, standard)
    # A source's age is relative to the original pricing pass, not to a later
    # read of its cached result. A caller showing an expiring comparison needs it.
    return legs, out, now


def _price_legs(legs, p, now):
    from gradecore import ev_board, fair
    # The same exact decimal pair recurs on both sides and across players and apps.
    # Keep only the solver's immutable (probability, method) within this scan. All
    # quote age, eligibility, line, and source checks still run on every leg.
    solve = lru_cache(maxsize=4096, typed=True)(fair.devig_side)
    opts = dict(_fair_opts(p), freshness=price_limits(), exact=True, _devig_side=solve)
    off = {b for b, weight in (opts.get("weights") or {}).items() if weight == 0}
    cost = 1024
    out, same = {}, {}                       # same: two apps' offers of one number at one market are one price (the rows live in `legs`)
    for i, leg in enumerate(legs, 1):
        _yield(i)
        if leg["sport"] not in MARKET_SPORTS or not leg["book_rows"]:
            continue
        one = id(leg["book_rows"]), leg["side"], leg["line"], leg["sport"]
        if one in same:
            out[(leg["key"], leg["side"])] = same[one]
            continue
        quotes = quotes_of(leg["book_rows"], leg["sport"])
        if off:
            # These are fresh Quote objects, never a mutation of the board. An
            # Off book cannot meet a minimum, satisfy a required book, shift a
            # shared-family mean, or advance/shorten a generated slip's expiry.
            quotes = [replace(q, excluded="weight 0") if q.book in off and not q.excluded else q for q in quotes]
        res = ev_board.price_leg(quotes, leg["side"], leg["line"], now, be=None, p_model=None,
                                 p_model_other=None, reader=None, **opts)
        if off and quotes and all(q.excluded == "weight 0" for q in quotes) and res["hidden"] != "required":
            res["hidden"] = "weight"
        priced = res["fair"]
        out[(leg["key"], leg["side"])] = same[one] = (priced, res["hidden"])
        # An unpriced leg still consumes an entry, but carries no fair book
        # breakdown. Keep its exclusion reason without losing the priced legs.
        cost += 1024
        if priced is not None:
            cost += 896 * len(priced["sources"]) + 384 * len(priced["dropped"])
    cost += sys.getsizeof(out) + 160 * len(out)
    return out, cost


def prices_for_board(srv, sport, records, snapshot, params, now):
    """Price exactly the snapshot a member opened, using the normal EV checks.

    Market Edge has its own single-flight cache per sport. Neither read nor
    publish partial results in the all-sports EV, slip or calibration caches.
    Posted-price display and draft terms belong only to the full EV view.
    """
    if sport not in MARKET_SPORTS:
        return (), {}, now
    import workspace_listings as listing
    import workspace_live_prices as live
    feeds = {}
    for app in APPS:
        state = ((snapshot.get("feeds") or {}).get(app) or {}).get("state", "ok")
        if state != "ok":
            feeds[sport, app] = "stale" if state == "stale" else "unavailable"
    # Read providers before testing eligibility. A cold read may have started
    # before the offer existed, or before the last second of its lifetime.
    fixed = now is not None
    groups = live.active(srv, sport, now if fixed else time.time())
    view = listing._now(sport) if listing.enabled() else None
    boards = [(sport, records, snapshot, groups, view, ())]
    legs = _build_legs(srv, boards, feeds, False, now if fixed else time.time())
    priced_at = now if fixed else time.time()
    prices, _ = _price_legs(legs, params, priced_at)
    return legs, prices, priced_at


# ------------------------------------------------------------------------------------------------------------- build

def _cheap(fixed, priced, priced_at, limits):
    """The numbers that decide about a leg of this reading, once for all entries: [(place, leg, chance, when it surely still counts)]."""
    if "cheap" not in fixed:
        out, seen, twice = [], set(), set()
        for i, leg in enumerate(fixed["legs"], 1):
            f = priced.get((leg["key"], leg["side"]), (None, None))[0]
            if f is None or f["p"] is None:
                continue
            ends = [wb._ts(leg[k]) or 0 for k in ("start_utc", "offer_until") if leg.get(k)]
            # 2 s short of the limit: the last moments are decided below by build()'s own rule, with its rounding
            ends += [priced_at + limits[q["kind"]] - q["age_s"] - 2 for q in f["sources"]]
            out.append((i, leg, f, min(ends, default=math.inf)))
            k = leg["key"], leg["side"]
            (twice if k in seen else seen).add(k)
        fixed["cheap"], fixed["twice"] = out, twice
    return fixed["cheap"], fixed["twice"]


def _beating(fixed, priced, priced_at, limits, clock, late, be_of):
    """(the legs that beat this entry, {scope: {"legs", "games"}} of every leg with a price that still counts)."""
    from gradecore import fair
    cheap, twice = _cheap(fixed, priced, priced_at, limits)
    keep, legs, games = [], Counter(), {}
    for i, leg, f, sure in cheap:
        if clock >= sure and (any((wb._ts(leg[k]) or 0) <= clock for k in ("start_utc", "offer_until") if leg.get(k))
                              or any(round(q["age_s"] + late) + 1 >= limits[q["kind"]] for q in f["sources"])):
            continue
        sport = leg["sport"]
        legs[sport] += 1
        games.setdefault(sport, set()).add(leg["event"])
        be = None if leg.get("unpriced_pp") else be_of(leg["multiplier"])
        # a line listed twice keeps both rows: the slip builder refuses it when they disagree
        if be is not None and round(fair.leg_ev(f["p"], be), 4) > 0 or twice and (leg["key"], leg["side"]) in twice:
            keep.append((i, leg))
    count = {s: {"legs": n, "games": len(games[s])} for s, n in legs.items()}
    return keep, {"all": {k: sum(c[k] for c in count.values()) for k in ("legs", "games")}, **count}


def scan_offers():
    """{sport: {(app, offer id)}} that beat at least one entry of their app by this scan's own prices: all a ready slip can hold."""
    from gradecore import fair, payouts
    pin = _PINNED.by
    if ("offers",) not in pin:
        cfg, lowest, out = payouts.pickem_config(), {}, {}
        for legs, priced, *_ in [v for k, v in pin.items() if k[0] not in ("rows", "pool", "stamp")]:
            for leg in legs:
                f = priced.get((leg["key"], leg["side"]), (None, None))[0]
                if f is None or f["p"] is None or leg.get("_unavailable"):
                    continue
                k = leg["app"], leg["multiplier"]
                if k not in lowest:
                    lowest[k] = _lowest(*k, cfg)
                if lowest[k] is not None and round(fair.leg_ev(f["p"], lowest[k]), 4) > 0:
                    out.setdefault(leg["sport"], set()).add((leg["app"], leg["offer_id"]))
        pin["offers",] = out
    return pin["offers",]


def _lowest(app, multiplier, cfg):
    """The lowest chance any entry of this app needs at this multiplier, or None."""
    from gradecore import ev_board
    if multiplier is not None and type(multiplier) not in (float, int):
        return None
    return min((be for e in entries() if e["app"] == app
                and (be := ev_board.pickem_break_even(app, e["entry"], e["n"], multiplier, config=cfg)) is not None), default=None)


def _source(s, sources_label, elapsed=0):
    return {"book": s["book"], "label": sources_label.get(s["book"], s["book"].title()), "family": s["group"], "kind": s["kind"], "line": s["line"],
            "over": s.get("over"), "under": s.get("under"), "bid": s.get("bid"), "ask": s.get("ask"), "sit_out": s.get("sit_out") or None,
            "age_s": round(s["age_s"] + elapsed) if s.get("age_s") is not None else None, "liquidity": s.get("liquidity"),
            "width": None if s.get("width") is None else round(s["width"], 4), "p": round(s["p"], 4), "shifted": s["shifted"],
            "weight": s["weight"]}


class _Plays(dict):
    """Keep only the deadlines of off-tab positives until serialization."""
    def __init__(self):
        super().__init__(dict.fromkeys(APPS, 0))
        self.windows = {}

    def expiries(self):
        # Small count deltas let the other tab age in place while the member
        # is filtering. Never duplicate (or disclose) the other app's rows.
        return {app: sorted(Counter(ends).items()) for app, ends in self.windows.items() if ends}


def build(srv, p, allowed, now=None):
    from gradecore import ev_board, fair, payouts
    import workspace_market_research as research
    now = time.time() if now is None else now
    legs, priced, priced_at = _priced(srv, p, now, with_time=True)
    elapsed, limits = max(0, now - priced_at), price_limits()
    app, entry, n = p[0], p[1], p[2]
    pin = getattr(_PINNED, "by", None)
    solo = pin is not None                               # the ready-slip scan: no other app's count, no research lines
    late, fixed = elapsed, None
    if solo and _PINNED.only is None:
        # 2027-01-02: a scan walks the same legs for 17 entries, and only the break-even differs. What does not depend on the entry is
        # made once per app, as of the reading (ages and as_of together, so every deadline is the same moment). Time itself is still
        # checked per entry, and every made slip is looked up again before it is shown.
        fixed = pin.setdefault(("rows", app, tuple(sorted(k for k, v in allowed.items() if v)), p[3:], priced_at), {})
        if "legs" not in fixed:
            fixed["legs"] = [leg for leg in legs if leg["app"] == app and allowed.get(leg["sport"]) and not leg.get("_unavailable")]
    from gradecore import book_rules
    labels, usable = fixed.setdefault("labels", ({}, set())) if fixed is not None else ({}, set())
    for leg in legs if fixed is None or not labels else ():
        if not allowed.get(leg["sport"]) or leg.get("_unavailable"):
            continue
        for b in leg["book_rows"] or ():
            bb = base_book(b.get("platform"))
            labels.setdefault(bb, _label(bb))
            if bb not in usable and book_rules.for_pickem(bb, leg["sport"])[0]:
                usable.add(bb)                     # only books this board can price are offered as filters
    cfg = payouts.pickem_config()
    entry_be = payouts.entry_break_even(app, entry, n, cfg)
    memo = {}

    def pbe(a, e, k, m):                            # one solve per (app, entry, size, multiplier) per build, not per leg
        if m is not None and type(m) not in (float, int):
            return None
        key = (a, e, k, m)
        if key not in memo:
            memo[key] = ev_board.pickem_break_even(a, e, k, m, config=cfg)
        return memo[key]
    rows, model_rows, hidden, plays = [], [], {}, _Plays()
    clock = now
    if fixed is not None:
        now, elapsed = priced_at, 0
    base_time = wb._ts(wb._iso(now))
    other_expiry = base_time + max(limits.values(), default=LAST_S)
    stale_newest = None
    refs = {}
    walk = enumerate(legs if fixed is None else fixed["legs"], 1)
    counted = None
    if fixed is not None and few_on():
        # a whole row is made only of a leg that beats this entry: the scan reads no other row, only how many there are
        walk, counted = _beating(fixed, priced, priced_at, limits, clock, late, lambda m: pbe(app, entry, n, m))
    for i, leg in walk:
        _yield(i)
        if solo and leg["app"] != app:
            continue
        if not allowed.get(leg["sport"]) or leg.get("_unavailable"):
            continue
        kept = None if fixed is None else fixed.get(i)
        if kept is None:
            kept = {"ends": [wb._ts(leg[k]) or 0 for k in ("start_utc", "offer_until") if leg.get(k)]}
            if fixed is not None:
                fixed[i] = kept
        if any(end <= clock for end in kept["ends"]):
            continue
        sel = p if leg["app"] == app else None
        # Preserve independent prices for research. An unpublished entry payout
        # has no EV, including on the other app's positive-leg counter.
        be = pbe(leg["app"], entry, n, leg["multiplier"]) if sel and not leg.get("unpriced_pp") else None
        f, why = priced.get((leg["key"], leg["side"]), (None, None))
        # The serialized ages have second precision. Use the same conservative
        # last second as _reuse_until, so one expiring leg cannot block a full board.
        if f and f["p"] is not None and any(round(q["age_s"] + late) + 1 >= limits[q["kind"]] for q in f["sources"]):
            if sel:
                hidden["stale"] = hidden.get("stale", 0) + 1
            continue
        if leg["sport"] in MARKET_SPORTS and f is not None and f["p"] is not None and leg["app"] != app:
            # the other app's +EV count at its default entry (the "plays" chips)
            dflt = default_entry(leg["app"])
            obe = None if leg.get("unpriced_pp") else pbe(leg["app"], *dflt, leg["multiplier"])
            if obe is not None and round(fair.leg_ev(f["p"], obe), 4) > 0:
                other = leg["app"]
                end = other_expiry
                for field in ("start_utc", "offer_until"):
                    if leg.get(field):
                        end = min(end, wb._ts(leg[field]) or 0)
                for q in f["sources"]:
                    end = min(end, base_time + limits[q["kind"]] - round(q["age_s"] + elapsed) - 1)
                if end > now:
                    plays[other] += 1
                    plays.windows.setdefault(other, []).append(end)
        if leg["app"] != app:
            continue
        if "base" not in kept:
            kept["p_np"] = ev_board.no_push(leg["p_model"], leg["p_model_other"])
            kept["base"] = {k: leg.get(k) for k in ("key", "sport", "app", "side", "line", "player", "team", "event", "start_utc", "stat_label",
                                                   "period_label", "revision", "offer_until")}
            kept["base"].update(entry_ev=None, price_basis=None, app_label=APP_LABEL[app], multiplier=leg["multiplier"], be=None, american=None,
                                p_model=None if type(leg["p_model"]) not in (int, float) or not 0 <= leg["p_model"] <= 1 else round(leg["p_model"], 4),
                                p_shown=None if type(leg.get("p_shown")) not in (int, float) or not 0 <= leg["p_shown"] <= 1 else round(leg["p_shown"], 4))
        p_np, base = kept["p_np"], dict(kept["base"])
        if not solo and (leg["sport"] in MARKET_SPORTS and (not f or f["p"] is None) and leg["key"] not in refs):
            refs[leg["key"]] = research.reference(leg, f, labels, priced_at, limits, now=now)
        base.update(price_basis="base_reference" if be is not None else "payout_required", be=None if be is None else round(be, 6),
                    american=None if be is None else round(payouts.american_of(be)),
                    ev_model=None if p_np is None or be is None else round(fair.leg_ev(p_np, be), 4))
        if leg.get("_own_0u"):
            base["personal_0u"] = True
        if f is None:
            if base["p_model"] is not None:
                # owner audit 2026-11-06 (T5): an NBA / NFL chance is a research estimate that has not held up on settled
                # results (NFL 65%+ won 55.9%), so with no book price there is no return figure to show (hidden, not labelled)
                model_rows.append((p_np if p_np is not None else base["p_model"],
                                   dict(base, basis="model only", **({"ev_model": None} if leg["sport"] in MODEL_EV_HIDDEN else {}))))
            continue
        if f["p"] is None:
            hidden[why] = hidden.get(why, 0) + 1
            if why == "stale":                     # audit-ev-1210: when the newest of these old prices was checked (display only)
                for d0 in f.get("dropped") or ():
                    a = d0.get("age_s")
                    if isinstance(a, (int, float)) and math.isfinite(a) and (stale_newest is None or a + elapsed < stale_newest):
                        a += elapsed
                        stale_newest = a
            continue
        ev = None if be is None else fair.leg_ev(f["p"], be)
        if ev is not None and round(ev, 4) > 0:
            plays[app] += 1
        if "market" not in kept:
            kept["market"] = dict(
                basis="market", p_market=round(f["p"], 4), ev=None,
                books=len(f["books"]), independent_books=len(f["books"]), families=list(f["books"]), one_book=len(f["books"]) == 1,
                books_label=ev_board.ONE_BOOK_LABEL if len(f["books"]) == 1 else f"{len(f['books'])} books", sources=[_source(s, labels, elapsed) for s in f["sources"]],
                left_out=[{"label": labels.get(d["book"], d["book"].title()), "line": d["line"], "reason": d["reason"],
                           "age_s": None if d.get("age_s") is None or d["age_s"] != d["age_s"] else round(d["age_s"] + elapsed)}
                          for d in f["dropped"]])
        rows.append(dict(base, **dict(kept["market"], ev=None if ev is None else round(ev, 4))))
    key = lambda r: (r.get("ev") is None, -(r.get("ev") or 0.0))
    rows.sort(key=key)
    # audit review 2026-11-07: the list is headed "ranked by Grader's chance", so every sport ranks by its chance (pushes off),
    # whether or not it shows a return figure (T5 hid it on NBA / NFL, which had sorted them below every CS2 / LoL leg)
    model_rows = [r for _, r in sorted(model_rows, key=lambda t: (-t[0], t[1]["key"], t[1]["side"]))]
    used = sorted({s["book"] for r in rows for s in r["sources"]} | usable)
    src = cfg.get(app) or {}
    ents = entries()
    verified = {e["app"] for e in ents}
    ages = [s["age_s"] for r in rows for s in r["sources"] if isinstance(s.get("age_s"), (int, float))]
    as_of = wb._iso(now)
    # Reuse the status of the same board read. An unavailable board must
    # not turn into a claim that a sport has no games or no app lines.
    feeds = getattr(legs, "feeds", {})
    app_status = {sport: state for (sport, book), state in feeds.items() if book == app and allowed.get(sport)}
    examples = []
    extra = {}
    for sport, granted in allowed.items():
        if not solo and granted and sport not in app_status:
            try:
                extra[sport] = research.posted(sport, now, app, srv=srv)
            except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
                continue                            # an optional comparison never blocks the price sheet
    for sport in MARKET_SPORTS:
        if allowed.get(sport):
            main, extra[sport] = research.examples([r for r in refs.values() if r and r["sport"] == sport],
                                                  extra.get(sport, []))
            examples.extend(main)
    # Keep the direct current sportsbook pair first if a supplemental source
    # also describes this exact line. App-only examples have the last slot.
    also = [r for rows in extra.values() for r in rows]
    examples = [r for r in examples if r.get("posted_only")] + also + [r for r in examples if not r.get("posted_only")]
    for sport in MARKET_SPORTS:
        if not solo and allowed.get(sport) and sport not in app_status:
            examples.extend(research.inventory(sport, now, app))
    return {"as_of": as_of, "app": app, "app_label": APP_LABEL[app], "entry": entry, "n": n,
            "research_lines": examples, "app_status": app_status,
            "apps": [a for a in APPS if a in verified],
            "break_even": None if entry_be is None else round(entry_be, 6),
            "american": None if entry_be is None else round(payouts.american_of(entry_be)),
            "payout_source": {"source": src.get("source"), "read_at": src.get("read_at"), "version": src.get("version")},
            "payout": _payout(app, entry, n, cfg), "default_entry": dict(zip(("entry", "n"), default_entry(app))),
            "params": {"preset": p[3], "method": p[4], "min_books": p[5], "req": list(p[6]), "weights": dict(p[7]),
                       "min_liq": p[8], "max_width": p[9]},
            "options": {"entries": ents, "presets": sorted(fair.PRESETS) + ["custom"], "methods": list(fair.METHODS),
                        "books": [{"id": b, "label": labels.get(b, b.title())} for b in used],
                        "weight_choices": list(ev_board.WEIGHT_CHOICES), "min_liq_choices": list(ev_board.MIN_LIQUIDITY_CHOICES),
                        "max_width_choices": list(ev_board.MAX_WIDTH_CHOICES), "min_books_max": ev_board.MIN_BOOKS_MAX,
                        "min_books_default": ev_board.MIN_BOOKS_DEFAULT,
                        "freshness_s": price_limits(), "max_spread": fair.MAX_SPREAD},
            "plays": plays, "rows": rows, "rows_total": len(rows) if counted is None else counted["all"]["legs"], "model_only": model_rows,
            "model_only_total": len(model_rows), "hidden": {"count": sum(hidden.values()), "by": hidden,
                                                             "text": ev_board.hidden_banner(hidden)},
            # C17 (2026-11-30): only the sports this board prices (book legs or model-only legs); a member's soccer / tennis
            # access has no leg here and never reaches the Sport filter or the EV slip generator
            "sports": sorted(s for s, v in allowed.items() if v and s in MARKET_SPORTS + MODEL_SPORTS),
            # audit-ev-1210: how old the newest book price is (a current one, and among prices left out as too old), seconds at
            # as_of - the empty states say "checked N min ago" from these; no age limit is read or changed here
            "freshness": {"newest_age_s": round(min(ages)) if ages else None,
                          "stale_newest_age_s": None if stale_newest is None else round(stale_newest)},
            "eligibility": None if getattr(_PINNED, "only", None) else _eligibility(srv, app, n, rows, allowed, as_of, counted)}


def _eligibility(srv, app, n, rows, allowed, as_of, counted=None):
    """audit-ev-1210: the one EV eligibility breakdown for this board (workspace_api.ev_eligibility), per Sport filter scope, so the
    rows, the ready slips and Generate show the same counts before anything is generated. None when the slip pool cannot be read
    (the page then shows the rows only, as before)."""
    try:
        import workspace_api as wa
        sports = [s for s in MARKET_SPORTS if allowed.get(s)]
        sup = wa.ev_supported(srv, app, sports, {"as_of": as_of, "rows": rows})
        out = wa.ev_eligibility(app, rows, sup, n, sports)
        if counted is not None:                    # the rows are those that beat the entry; the legs with a price were counted apart
            for s, scope in out.items():
                scope["priced"] = counted.get(s) or {"legs": 0, "games": 0}
        return out
    except Exception:                              # noqa: BLE001 - the count never breaks the board
        return None


ENTRY_WORD = {"power": "Power", "flex": "Flex", "standard": "Standard"}


def _payout(app, entry, n, cfg):
    """The payout this entry is priced on, with the day it was read - shown on the board as is (a fact with its date)."""
    src = cfg.get(app) or {}
    tbl = ((src.get("entries") or {}).get(entry) or {})
    v = tbl.get(str(n), tbl.get(n))
    day = str(src.get("read_at") or "")[:10]
    if isinstance(v, dict):
        tiers = ", ".join(f"{float(m):g}x all correct" if str(k) == "0" else f"{float(m):g}x with {k} missed"
                          for k, m in sorted(v.items(), key=lambda kv: int(kv[0])))
        text = f"{APP_LABEL[app]} {ENTRY_WORD.get(entry, entry)} {n}-pick pays {tiers}"
    elif v is not None:
        text = f"{APP_LABEL[app]} {ENTRY_WORD.get(entry, entry)} {n}-pick pays {float(v):g}x"
    else:
        return None
    return {"multiple": v, "read_at": src.get("read_at"), "version": src.get("version"),
            "text": text + (f", read from its help center on {day}." if day else ".")}


def _log_rows(doc):
    """The legs of one shared build that beat the entry, as record rows (workspace_ev_log)."""
    pay = doc.get("payout") or {}
    rows = []
    for r in doc["rows"]:
        if not (isinstance(r.get("ev"), (int, float)) and r["ev"] > 0):
            continue
        rows.append({"id": f"{r['key']}|{r['side']}", "leg": r["key"], "revision": r.get("revision"), "sport": r["sport"], "app": r["app"],
                     "player": r.get("player"), "stat": r.get("stat_label"), "period": r.get("period_label"), "start_utc": r.get("start_utc"),
                     "line": r["line"], "side": r["side"], "needed": r.get("be"), "fair": r.get("p_market"), "ev_pct": round(r["ev"] * 100, 2),
                     "families": r.get("families"), "one_book": r.get("one_book"), "multiplier": r.get("multiplier"),
                     "quotes": [{k: s.get(k) for k in ("book", "family", "kind", "line", "p", "age_s", "over", "under", "bid", "ask", "sit_out")}
                                for s in r.get("sources") or ()],
                     "entry": f"{doc['entry']}-{doc['n']}", "payout": pay.get("multiple"), "payout_version": pay.get("version"),
                     "payout_read_at": pay.get("read_at")})
    by = {}
    for r in rows:
        by[r["sport"]] = by.get(r["sport"], 0) + 1
    summary = {"app": doc["app"], "entry": f"{doc['entry']}-{doc['n']}", "needed": doc.get("break_even"), "priced": doc["rows_total"],
               "beat_entry": len(rows), "beat_entry_by_sport": by, "hidden": (doc.get("hidden") or {}).get("by"),
               "no_book_price": doc.get("model_only_total"), "sports": doc.get("sports")}
    return rows, summary


_KNOWN = {}


def rules_table():
    """The book family map and the settlement table, as rows (the admin record view)."""
    from gradecore import book_rules
    return book_rules.table()


def known_books(srv, allowed=None):
    """Books the NBA / NFL snapshots hold right now (for the required-books and per-book-weight parameters)."""
    from gradecore import book_rules
    _token, legs = _legs(srv)
    held = _LEGS.get("v")
    mark = held[:2] if held and held[2] is legs else None       # its token and time, never the list: this copy would outlive the board
    hit = _KNOWN.get("v")
    if hit is None or mark is None or hit[0] != mark:
        # Gather once per leg list. A member's required-book filter must
        # never be accepted solely because a different sport has this book.
        pairs = {(base_book(b.get("platform")), leg["sport"]) for leg in legs if not leg.get("_unavailable")
                 for b in leg["book_rows"] or ()}
        usable = {(b, sport) for b, sport in pairs if book_rules.for_pickem(b, sport)[0]}
        hit = _KNOWN["v"] = (mark, sorted({b for b, _ in usable}), usable)
    return hit[1] if allowed is None else sorted({b for b, sport in hit[2] if allowed.get(sport)})


def fit_entry(srv, doc, allowed):
    """(entry, size) today's games can fill, for a member who chose none: the largest entry whose slip can be filled from legs that
    beat it, one per game; with none, the entry that needs the lowest chance among those with no more picks than there are priced
    games; (None) when there are fewer than two games. An entry with more picks than games was offered as if it could be played."""
    from gradecore import ev_board, fair, payouts
    import workspace_api as wa
    app, cfg = doc["app"], payouts.pickem_config()
    games = lambda rows: len({(r["sport"], r["event"]) for r in rows})          # noqa: E731
    most = games(doc["rows"])
    cand = sorted((e for e in entries() if e["app"] == app and e["n"] <= most), key=lambda e: (-e["n"], e["break_even"]))
    sports = [s for s in MARKET_SPORTS if allowed.get(s)]
    memo = {}
    for e in cand:
        rows = []
        for r in doc["rows"]:
            k = (e["entry"], e["n"], r["multiplier"])
            if r["be"] is None:                                                  # an unpublished payout stays unpriced at every size
                continue
            if k not in memo:
                memo[k] = ev_board.pickem_break_even(app, *k, config=cfg)
            if memo[k] is not None and fair.leg_ev(r["p_market"], memo[k]) > 0:
                rows.append(dict(r, ev=round(fair.leg_ev(r["p_market"], memo[k]), 4)))
        if games(rows) >= e["n"] and games(wa.ev_supported(srv, app, sports, {"as_of": doc["as_of"], "rows": rows})) >= e["n"]:
            return e["entry"], e["n"]
    if not cand:
        return None
    e = min(cand, key=lambda e: (round(e["break_even"], 6), e["n"]))
    return e["entry"], e["n"]


def _keep_last(key, body, until=None):
    """The newest answer of a plain view (no book or price filter), for the next member who opens the page."""
    now, z = time.time(), zlib.compress(body, 6)
    with _LOCK:
        for k in [k for k, v in _LAST.items() if k[:3] == key[:3] or now - v[0] >= LAST_S]:
            _LAST.pop(k, None)
        if len(z) <= LAST_BYTES:
            _LAST[key] = (now, z, until if until is not None else now + LAST_S)
        while len(_LAST) > LAST_MAX or sum(len(v[1]) for v in _LAST.values()) > LAST_BYTES:
            _LAST.pop(min(_LAST, key=lambda k: _LAST[k][0]))


def _plain(p):
    return p[3:] == params({})[3:]


def _listing_suffix(seen, now):
    """Don't reuse a cached NFL research sample after either side withdrew."""
    sq = sys.modules.get("supplemental_quotes")
    cb = sys.modules.get("card_books")
    if sq and cb and "nfl" in seen:
        try:
            source = sq._sleeper_input("nfl", now)
            board = cb._BOARD.get("nfl")
            if board and sq._has_listing(source) and board[1].get("gen") == source[-1][1]:
                return (source,)
        except (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError):
            pass
    return ()


def _board_suffix(seen):
    """Local publications only. A withdrawn offer must miss both response
    caches immediately, including between consecutive sportsbook price reads."""
    import workspace_sports as ws
    import workspace_listings as listing
    import self_audit
    current = []
    for sport in MARKET_SPORTS + MODEL_SPORTS:
        if sport not in seen:
            continue
        if sport in MODEL_SPORTS:
            mod = sys.modules.get("workspace_api" if sport == "cs2" else "workspace_lol")
            snap = getattr(mod, "_SNAP", None) or {}
        else:
            snap = ws._SNAP.get(sport) or {}
        feeds = snap.get("feeds") or {}
        view = listing._now(sport) if sport in MARKET_SPORTS and listing.enabled() else None
        if snap.get("body") is not None or feeds or view:
            state = tuple((feeds.get(app) or {}).get("state") for app in APPS)
            current.append((sport, snap.get("gen"), id(snap.get("body")), state,
                            _listing_mark(view) if view else None))
    return (("posted", self_audit.gen(), tuple(current)),) if current else ()


def _cached_prices(srv, now):
    """The same revision as live.suffix, without starting a read or waiting on a lock."""
    import workspace_live_prices as live
    revisions = tuple(live.revision(live.cached(srv, sport, now)) for sport in MARKET_SPORTS)
    return (revisions,) if any(revisions) else ()


def _reuse_until(doc):
    """A quick open cannot outlast a lock, an app expiry, or any supporting
    quote. Quote ages in the response are rounded to seconds."""
    limits = price_limits()
    at = wb._ts(doc.get("as_of"))
    if at is None:
        if doc.get("rows") or doc.get("model_only"):
            return 0
        # Research-only answers carry absolute expirations, no relative ages.
        at = time.time()
    end = at + LAST_S
    for deadlines in getattr(doc.get("plays"), "windows", {}).values():
        end = min(end, min(deadlines, default=end))
    for rows in (doc.get("rows"), doc.get("model_only"), doc.get("research_lines")):
        for row in rows or ():
            for field in ("start_utc", "lock_utc", "offer_until"):
                if row.get(field):
                    end = min(end, wb._ts(row[field]) or 0)
            for quote in row.get("comparisons") or ():
                end = min(end, wb._ts(quote.get("expires_at")) or 0)
            for source in row.get("sources") or ():
                age = source.get("age_s")
                limit = limits.get(source.get("kind"))
                if limit is None or not isinstance(age, (int, float)) or not 0 <= age < limit:
                    return 0
                end = min(end, at + limit - age - 1)
    return end


def _cut_expired(doc, now, srv, seen):
    """On an already retried slow response, keep still-valid rows and totals.
    No increase to quote lifetimes, no third trip through the pricing pass."""
    stamp = doc.get("as_of")
    if not stamp or (wb._ts(stamp) or 0) + LAST_S <= now:
        return 0
    for other, deadlines in getattr(doc.get("plays"), "windows", {}).items():
        deadlines[:] = [t for t in deadlines if t > now]
        doc["plays"][other] = len(deadlines)

    def usable(row):
        return _reuse_until({"as_of": stamp, "rows": [row]}) > now

    for section in ("rows", "model_only", "research_lines"):
        rows = doc.get(section) or ()
        kept = [r for r in rows if usable(r)]
        if len(kept) == len(rows):
            continue
        doc[section] = kept
        if section == "research_lines":
            continue
        doc[section + "_total"] = len(kept)
        if section == "rows":
            app = doc["app"]
            doc["plays"][app] = sum((r.get("ev") or 0) > 0 for r in kept)
            doc["eligibility"] = _eligibility(srv, app, doc["n"], kept, dict.fromkeys(seen, True), stamp)
            doc["freshness"]["newest_age_s"] = min((s["age_s"] for r in kept for s in r["sources"]), default=None)
    return _reuse_until(doc)


def _open(srv, q, allowed, seen):
    """open=1: the last answer (status, body) at once, or None when there is none to show. One build at a time is started behind it."""
    import smoke_ns
    p, ns, now = params(q), smoke_ns.active(), time.time()
    if not _plain(p) or q.get("req") or q.get("w"):
        return None
    fit = None if q.get("entry") else _FIT.get((p[0], seen, ns))
    if fit and not 0 <= now - fit[0] < LAST_S:
        return None
    if fit and fit[1]:
        p = (p[0], fit[1], fit[2]) + p[3:]
    source = publication(srv, seen, now)
    hit = _LAST.get((p, seen, ns) + source)
    if (hit is None or not 0 <= now - hit[0] < LAST_S or (len(hit) > 2 and now >= hit[2])
            or (not q.get("entry") and fit is None)):
        return None
    if now - hit[0] >= TTL:
        busy = (p[0], q.get("entry") or "", str(q.get("n") or ""), seen, ns)
        with _LOCK:
            start = busy not in _BUSY
            _BUSY.add(busy)

        def refresh():
            try:
                _current(srv, dict(q, open=""), allowed, seen, fit=True)
            except Exception as e:                     # noqa: BLE001 - the last answer stays; the next member tries again
                sys.stderr.write(f"  ev open refresh: {type(e).__name__}: {str(e)[:160]}\n")
            finally:
                with _LOCK:
                    _BUSY.discard(busy)
        if start:
            try:
                threading.Thread(target=contextvars.copy_context().run, args=(refresh,), name="ev-open", daemon=True).start()
            except RuntimeError:                       # no thread to be had: the last answer stands
                with _LOCK:
                    _BUSY.discard(busy)
    result = srv.shared(("ws_ev_last", p, seen, ns, hit[0]) + source, lambda: (200, zlib.decompress(hit[1])), ttl=TTL)
    finished = time.time()
    if (not 0 <= finished - hit[0] < LAST_S or (len(hit) > 2 and finished >= hit[2])
            or source != publication(srv, seen, finished)):
        return None
    return result


def shared(srv, q, allowed):
    """(status, body bytes): one build per (parameters, sports seen) every TTL s, for everyone. open=1 (the page's first read only):
    the last answer at once when there is one, and without a chosen entry the one today's games can fill (fit_entry)."""
    seen = tuple(sorted(s for s, v in allowed.items() if v))
    if q.get("open") == "1":
        got = _open(srv, q, allowed, seen)
        if got is not None:
            return got
    return _current(srv, q, allowed, seen, fit=q.get("open") == "1")


def _current(srv, q, allowed, seen, fit=False):
    import smoke_ns
    # Only the required-book and custom-weight filters need a book catalogue.
    # Reading it on each cache hit reopened four boards before the shared lookup.
    needs_books = q.get("req") or (q.get("preset") == "custom" and q.get("w"))
    p = params(q, known_books(srv, allowed) if needs_books else ())
    ns = smoke_ns.active()
    if fit and not q.get("entry") and _plain(p):
        # the entry is worked out from the default entry's own board, at most once in LAST_S; when both are one, that board is the answer
        at = _FIT.get((p[0], seen, ns))
        if at is None or not 0 <= time.time() - at[0] < LAST_S:
            answer = _board(srv, p, seen, ns)
            st, body = answer
            if st != 200:
                return answer  # preserve the shared admission marker through first-entry selection
            try:
                got = srv.shared(("ws_ev_fit", p[0], seen, ns, zlib.crc32(body)),
                                 lambda: (200, json.dumps(fit_entry(srv, json.loads(body), dict.fromkeys(seen, True))).encode()), ttl=TTL)
                e, n = json.loads(got[1]) or p[1:3]
            except Exception as err:                   # noqa: BLE001 - the default entry stands
                sys.stderr.write(f"  ev entry: {type(err).__name__}: {str(err)[:160]}\n")
                e, n = p[1:3]
            with _LOCK:
                if len(_FIT) >= 32:
                    _FIT.clear()
                at = _FIT[(p[0], seen, ns)] = (time.time(), e, n)
            if (e, n) == p[1:3] and _valid_reply(srv, seen, body):
                return st, body
        p = (p[0], at[1], at[2]) + p[3:]
    return _board(srv, p, seen, ns)


def publication(srv, seen, now):
    """Current process-local pricing and board revisions. No provider reads."""
    return _cached_prices(srv, now) + _listing_suffix(seen, now) + _board_suffix(seen)


class _PricedAnswer(bytes):
    """Publication and validity travel with the shared bytes, including to late waiters."""


def _valid_reply(srv, seen, body):
    if not isinstance(body, _PricedAnswer):
        return bool(body)
    at, until, source = body.window
    now = time.time()
    return at <= now < until and source == publication(srv, seen, now)


def _board(srv, p, seen, ns, *, retry=None):
    from workspace_live_prices import suffix
    observed = time.time()
    source = (publication(srv, seen, observed) if retry is not None else
              suffix(srv, observed) + _listing_suffix(seen, observed) + _board_suffix(seen))

    def compute():
        doc = build(srv, p, dict.fromkeys(seen, True))
        deadline = _reuse_until(doc)
        if deadline <= time.time() and retry is not None:
            deadline = _cut_expired(doc, time.time(), srv, seen)
        # A withdrawal can arrive while the price pass runs. Let the outer
        # caller coalesce a single fresh pass after this reservation is released.
        if source != publication(srv, seen, time.time()):
            return 200, b"", .001
        try:                                           # the record: queued here (once per shared build), written by its own thread
            import workspace_ev_log
            rows, summary = _log_rows(doc)
            workspace_ev_log.record("ev", rows, summary, params="|".join(str(x) for x in (p[0], p[1], p[2], p[3], p[4], p[5], ",".join(p[6]),
                                                                                              p[8], p[9], ",".join(seen))))
        except Exception:                              # noqa: BLE001 - the record never breaks the board
            pass
        if isinstance(doc.get("plays"), _Plays) and doc["plays"].windows:
            doc["play_expiries"] = doc["plays"].expiries()
        body = _PricedAnswer(json.dumps(doc, default=str, separators=(",", ":")), "utf8")
        body.window = (observed, deadline, source)
        now = time.time()
        if (retry is None or retry == "cold") and _plain(p) and observed <= now < deadline and source == publication(srv, seen, now):
            _keep_last((p, seen, ns) + source, body, deadline)
        remaining = deadline - time.time()
        if remaining < TTL:
            # server.shared treats zero as "use the default ttl".
            return 200, body, max(.001, remaining)
        return 200, body
    key = ("ws_pickem_ev", p, seen) + source
    # A clock reset can leave the ordinary cache stamped in the future.
    # Coalesce all such readers on a fresh key without mutating server caches.
    if isinstance(retry, tuple):
        key += (retry,)
    reply = srv.shared(key, compute, ttl=TTL)
    if reply[0] != 200 or _valid_reply(srv, seen, reply[1]):
        return reply
    if retry is not None:
        return 503, b'{"error":"temporarily_busy"}'
    now = time.time()
    current = publication(srv, seen, now)
    # A first board may arrive after its prices have already been read.
    # Only a newly appended board mark, with all prior inputs intact, is cold.
    cold = current and current[-1][0] == "posted" and current[:-1] == source
    mode = "cold" if cold else "changed"
    if source == current and hasattr(reply[1], "window"):
        mode = ("recut", *reply[1].window[:2])
    return _board(srv, p, seen, ns, retry=mode)
