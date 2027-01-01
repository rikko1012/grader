"""SCOUT_MARKET_TOOLS (default off): the Tools route's +EV feed and arbitrage sheet over prices this server already holds.

Inputs (no provider request is made here): the NBA / NFL snapshots' book rows (FanDuel, BetRivers, The Odds API books,
Kalshi, Polymarket, collected by the sports service) and every enabled direct pick'em reader whose price is a documented payout
(book_providers: Sleeper per-pick multipliers). Dabble's per-side number is undocumented and not what an entry pays
("price_comparable": false), so it never enters this math. Pick'em prices are never a standalone bet: flagged, kept out of the
consensus and out of the member view. All math is gradecore.market_tools / gradecore.devig.

+EV feed. EV = p_cal x decimal_odds - 1, push-adjusted (gradecore.market_tools.ev_push_adjusted); never a probability gap.
  p_cal, in this order:
    1. Grader's chance, only where gradecore containment's state FILE releases that sport and stat (calibration checked).
       An owner env switch is not a calibration check and does not count;
    2. otherwise the no-vig consensus of the OTHER sportsbooks at the identical line: each book's worst case over the four
       devig methods (gradecore.devig.worst_case), averaged over at least two books whose own two-sided market is fresh and
       not wide. The priced book never prices itself; prediction markets and pick'em multipliers never enter the consensus.
  A whole-number line needs a push chance: priced only with a released Grader chance (which carries p_push), otherwise left out.
  Market-width check: every row carries its own book's overround and width in cents; a wide market is flagged.
Arbitrage sheet. Best Over and best Under from two different books at the identical line.
  stake share A = impA / (impA + impB); margin % = (1 / (impA + impB) - 1) x 100 (gradecore.market_tools.arb_two_way).
  A leg that is stale (older than ARB_MAX_AGE_S), from a prediction market (depth and fees not verified), one-sided or a
  pick'em pick (not a standalone bet) is flagged and the pair is left out of the sheet; flagged pairs are listed with reasons.

Member view (owner 2026-11-05, "Price check"): every row also carries plain context the page shows as is - the chance the price
needs to break even ((1 - push chance) / odds, so a whole-number line priced with Grader's chance never reads "fair below needed"
next to a positive result), the American price, the average result per $100, each leg's stake per $100 and the either-way return
per $100. Members see sportsbook and prediction-market (Kalshi, Polymarket) price rows, as before; pick'em multiplier rows,
flagged pairs (stale / prediction-market / pick'em legs), exclusion counts and the formulas stay in the owner's view. Exclusions are also counted per line (excluded_lines), so they never exceed
markets_checked, and sections_possible says whether a sport's prices can produce each section at all.

Owner 2026-11-12 ("use 2 independent books by default, matching the exact line, period and settlement rules. Two sites using
the same underlying feed shouldn't count twice") - gradecore.book_rules holds both tables:
  - the consensus that prices a book needs MIN_BOOKS other pricing FAMILIES (two sites on one feed are one, and the priced
    book's own family never prices it), each settling the prop the same way as the priced book (book_rules.same_bet; a rule
    that is not confirmed = not used). Lines are grouped by event / player / stat / period / exact line, as before;
  - a both-sides pair needs its two legs from different families that settle the same way. A pair whose books differ on a
    sit-out (or whose rules are not confirmed) is not an arbitrage: it is not listed anywhere, only counted in `excluded`;
  - `lag` (owner view) counts how often the 5-minute rule could be met at all with the prices as they arrive, over the books
    that can be a both-sides leg on that line only (arb_legs + same_bet_at_line; from 2026-11-30 the logged lag excludes Unibet
    AU, Bovada NFL, books whose rules were not read and whole-number lines with no push-compatible pairing); `arb_books` names
    the books that can be a leg with the prices in now (the Arbitrage Book list; arb_quotes_checked / arb_markets_checked count
    their prices), and each comparison / priced_by book says whether the settlement table makes it eligible at all (arb_leg,
    arb_eligible: a missing partner quote never marks an eligible book "Comparison only");
  - every shared build's rows are queued for the record (workspace_ev_log: "price" and "arb"), off the request path.

2026-11-30 (ad-readiness, brief section 5): a game that has started, or has no start time, is never priced, paired, compared
or logged; a both-sides pair on a whole-number line needs both books' push rule read as a refund (book_rules.same_bet_at_line;
same_bet and every fair-chance source unchanged); rows priced with a released Grader chance are their own list (ev_model,
basis "model"), never "ev" and never drafted; every row carries the book's line_type (standard / alternate); members never see a
book whose settlement was not read, nor a book US members cannot use (NOT_FOR_US: never a pair leg); near misses
(closest_pairs) carry each price's age and the reason, and arb_window / priced_by say in plain numbers why no pair or fair
chance qualifies.

For 700 members: one build every TTL s for everyone (srv.shared); each member's answer is that build cut to the sports they see,
made once per build and sport set (member_bytes)."""
import heapq
import json
import math
import os
import threading
import time
from contextlib import contextmanager
from functools import lru_cache

import book_providers as bp
import workspace_books as wb

TTL = 30
PREDICTION = ("kalshi", "polymarket")
BOARD_PICKEM = ("underdog", "prizepicks")


def direct_pickem():
    """Direct pick'em readers in the config (Sleeper, Dabble, ...): their quotes are pick'em prices, never sportsbook prices."""
    return tuple(pid for pid, p in bp.providers().items() if p.get("kind") == "pickem" and pid in bp.POLLERS)


PICKEM = BOARD_PICKEM + ("sleeper", "dabble")
CONSENSUS_MAX_AGE_S = 10 * 60
MIN_BOOKS = 2
MAX_ROWS = 300
CLOSEST_ROWS = 25        # owner audit 2026-11-06 (T6): with nothing above its fair chance, the sheet lists the closest prices
# Limit the supplementary research view independently of the existing prices and slip pools.
PRICING_MARKETS = 250
PRICING_QUOTES = 1200
PRICING_PER_MARKET = 32


def _worksheets():
    """Independent rollbacks. Neither the legacy price feed nor slip generation uses these settings."""
    on = os.environ.get("SCOUT_RESEARCH_1220") != "0"
    return {key: on and os.environ.get(flag) != "0" for key, flag in (
        ("ev", "SCOUT_WB_EV_ADV"), ("arb", "SCOUT_WB_ARB_CALC"), ("middles", "SCOUT_WB_MIDDLES"))}


# These settled totals have a known integer grid. In particular, a fantasy score, a
# percentage, a quarter-line or an unfamiliar market must not inherit an integer window.
INTEGER_TOTALS = {
    "nba": frozenset("points rebounds assists threes pra pr pa ra steals blocks stocks turnovers".split()),
    "nfl": frozenset("pass_yds pass_td pass_att pass_cmp pass_int rush_yds rush_att rec rec_yds rush_rec_yds pass_rush_yds targets".split()),
}
FRESH_FILTERS = [[120, "2 min"], [600, "10 min"], [1800, "30 min"]]
# Not a bet a US member can place: listed for the owner (EV rows, comparisons), never a member row or a both-sides leg. Their
# prices still inform the books' fair chance through their pricing family (Unibet AU = Kambi, as BetRivers); that is unchanged.
NOT_FOR_US = ("unibet_au", "pointsbet_au")
STANDARD_VARIANTS = ("main", "standard", "balanced")
ALTERNATE_VARIANTS = ("alternate", "ladder_rung")


def line_type(variant):
    """The book's own label for this line: 'standard' (its main / balanced line), 'alternate' (an alternate or ladder rung),
    None when the feed does not say. Identity stays the exact line value either way; this only lets the page default to
    standard lines and show alternates on request."""
    return "standard" if variant in STANDARD_VARIANTS else "alternate" if variant in ALTERNATE_VARIANTS else None


def _pair_line_type(types):
    return "alternate" if "alternate" in types else "standard" if types and all(t == "standard" for t in types) else None


def american(d):
    """Decimal price -> American price text (+125 / -111)."""
    try:
        d = float(d)
    except (TypeError, ValueError):
        return None
    if not d > 1:
        return None
    return f"+{round((d - 1) * 100)}" if d >= 2 else f"-{round(100 / (d - 1))}"


def kind_of(platform):
    if platform in PREDICTION:
        return "prediction"
    if platform in PICKEM or platform in direct_pickem():
        return "pickem"
    return "sportsbook"


def _num(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) and x > 1 else None


def model_released(sport, stat):
    """True only when gradecore containment's state file releases this sport and stat."""
    try:
        if sport in ("cs2", "lol"):
            import letter_containment as lc       # lc-1: a held letter is never a calibrated chance
            if lc.contained(sport, stat):
                return False
        from gradecore import containment
        lg = sport if sport in ("nba", "nfl") else None
        st = containment.state(sport, lg)
        return st.get("source") == "file" and not st.get("contained") and stat not in (st.get("stats") or [])
    except Exception:                              # noqa: BLE001 - unknown = not released
        return False


def exchange_prices(v):
    """A prediction market's Over contract as the sports board shows it ("bid / ask", or [bid, ask]) -> decimal prices
    (buy Yes at the ask = Over; buy No at 1 - bid = Under). Fees and depth are not known, so these legs are always flagged."""
    from workspace_ev import _exchange
    bid, ask = _exchange(v)
    over = 1 / ask if ask is not None else None
    under = 1 / (1 - bid) if bid is not None else None
    return over, under


def _label(p):
    import workspace_sports
    if isinstance(p, str) and p.startswith("oddsapi:"):
        return workspace_sports.book_label(p.split(":", 1)[1]) + " · The Odds API"
    if p in bp.providers() and p in bp.POLLERS:
        return bp.providers()[p]["label"]
    return workspace_sports.book_label(p)


def _quote(platform, over, under, seen, source, mult=False, variant=None):
    return {"book": platform, "book_label": _label(platform), "kind": kind_of(platform), "over": over, "under": under,
            "seen": seen, "source": source, "multiplier": mult, "line_type": line_type(variant)}


def groups(srv, sport, now):
    """{group key: {"rec": a board record of this market, "line", "quotes": [...]}} for one sport."""
    from gradecore import book_rules
    out = {}
    recs, s = wb.records(srv, sport)
    if recs is None:
        return None
    if sport in ("nba", "nfl"):
        from workspace_live_prices import board_quotes, freshen
        quotes, props = board_quotes(sport, s, recs, now, market=True)
        quotes = freshen(srv, sport, s, quotes, now, all_markets=True)
        recs_memo = {}
        for (plat, e, pkey, st, scope, line), b, x in quotes:
            # The handoff is keyed by the underlying book, even when the
            # winning revision arrived through a relay. Keep its actual source.
            if b.get("withdrawn"):
                continue
            plat = b.get("platform") or plat
            g = out.get((e, pkey, st, wb._per(scope), line))
            if g is None:
                pk = (x.get("e"), x.get("pkey"), x.get("st"), x.get("scope"))
                got = recs_memo.get(pk)
                if got is None:
                    got = recs_memo[pk] = wb._recs_of(s, props, x)
                if not got:
                    continue
                g = out[(e, pkey, st, wb._per(scope), line)] = {"recs": got, "line": line, "quotes": []}
            if book_rules.base_book(plat) in book_rules.NEVER_A_SOURCE:
                continue                                # Novig / Gemini rows a reverted release left: never a price here
            if plat in PREDICTION:
                over, under = exchange_prices(b.get("over"))
                q = _quote(plat, over, under, wb._ts(b.get("seen_at")), "sports service · " + _label(plat), variant=b.get("variant"))
                q["exchange"] = True
                g["quotes"].append(q)
                continue
            q = _quote(plat, _num(b.get("over")), _num(b.get("under")), wb._ts(b.get("seen_at")),
                       "sports service · " + _label(plat), variant=b.get("variant"))
            if b.get("recent_read"):
                q.update(recent_read=True, new_price=b["new_price"])
            if b.get("until") is not None:
                q["until"] = b["until"]
            g["quotes"].append(q)
    subj = None
    for pid in direct_pickem():
        if not bp.enabled(pid) or bp.providers()[pid].get("price_comparable") is False or bp.providers()[pid].get("board_only"):
            # Dabble: its per-side number is not what an entry pays (book_providers.json rules.pick_price). Priced as decimal odds
            # it makes every near-fair side look +EV, so it stays out of the +EV feed and the arbitrage sheet entirely.
            # hs-1: a "board_only" platform (HotStreak: its own tab only) is never in the +EV feed or the arbitrage sheet either.
            continue
        if subj is None:
            subj = wb.subjects(recs)
        label = bp.providers()[pid]["label"]
        for o in bp.offers(pid, sport, now):
            got, _ = wb.match(subj, o, bp.providers()[pid].get("match"))
            if not got:
                continue
            r0 = got[0]
            k = (r0["event"]["id"], r0["player"]["key"], r0["market"]["stat"], wb._per(r0["market"]["period"]), o["line"])
            g = out.setdefault(k, {"recs": got, "line": o["line"], "quotes": []})
            # only a documented per-pick payout (Sleeper's multiplier) is a pick'em price here
            g["quotes"].append(_quote(pid, o["over"].get("payout"), o["under"].get("payout"), o["observed_at"], label + " feed", mult=True))
    return out


def _others(quotes, exclude, sport, book_rules):
    """The other two-sided sportsbooks that may price `exclude`: a different pricing family, settling the prop the same way
    (for a pick'em multiplier: the way the pick'em apps do, book_rules.for_pickem)."""
    fam = book_rules.family_of(exclude)
    if kind_of(exclude) == "pickem":
        alike = lambda b: book_rules.for_pickem(b, sport)[0]
    else:
        alike = lambda b: book_rules.same_bet(b, exclude, sport)
    return [q for q in quotes if q["book"] != exclude and q["kind"] == "sportsbook" and not q.get("exchange") and not q["multiplier"]
            and q["over"] and q["under"] and book_rules.family_of(q["book"]) != fam and alike(q["book"])]


def _consensus(quotes, exclude, side, now, mt, worst_case, sport=None):
    """Mean over pricing FAMILIES of each other fresh, non-wide, two-sided sportsbook's worst-case fair chance for `side`
    (books of one family are averaged first and count once) -> (p, books, width, families, valid_until) or None."""
    from gradecore import book_rules
    by, books, widths, until = {}, [], [], now + CONSENSUS_MAX_AGE_S
    for q in _others(quotes, exclude, sport, book_rules):
        if (q["seen"] is None or not 0 <= now - q["seen"] < CONSENSUS_MAX_AGE_S
                or not now < q.get("until", math.inf)):
            continue
        w = mt.market_width(q["over"], q["under"])
        if w["wide"]:
            continue
        wc = worst_case(q["over"], q["under"], 0 if side == "over" else 1)
        if wc is None:
            continue
        until = min(until, q["seen"] + CONSENSUS_MAX_AGE_S, q.get("until", math.inf))
        by.setdefault(book_rules.family_of(q["book"]), []).append(wc[0]); books.append(q["book_label"]); widths.append(w["overround"])
    if len(by) < MIN_BOOKS:
        return None
    ps = [sum(v) / len(v) for v in by.values()]
    return sum(ps) / len(ps), books, sum(widths) / len(widths), sorted(by), until


def _expiry(*quotes):
    """A provider's own earlier deadline follows every use of this exact price."""
    end = min((q["until"] for q in quotes if "until" in q), default=None)
    return {"expires_at": wb._iso(end)} if end is not None else {}


def _row_base(g, sport):
    r = g["recs"][0]
    return {"sport": sport, "event": r["event"].get("label"), "event_id": r["event"]["id"], "start_utc": r["event"].get("start_utc"),
            "lock_utc": r["event"].get("lock_utc") or r["event"].get("start_utc"),
            "player": r["player"].get("name"), "team": r["player"].get("team"), "stat": r["market"].get("stat"),
            "stat_label": r["market"].get("stat_label"), "period_label": r["market"].get("period_label"), "line": g["line"],
            "leg_id": "|".join(str(x) for x in (sport, r["event"]["id"], r["player"].get("key"), r["market"].get("stat"),
                                                wb._per(r["market"].get("period")), g["line"]))}


def start_of(g):
    """The game's lock (or start) time for this group, None when the board does not carry one."""
    ev = (g["recs"][0].get("event") or {}) if g.get("recs") else {}
    # The provider may close a game before its scheduled kickoff. Use
    # the same open states as the price worksheet on every surface.
    if ev.get("started") or ev.get("locked") or ev.get("status") not in (None, "scheduled", "upcoming", "pregame"):
        return 0.0
    try:
        start = wb._ts(ev.get("start_utc"))
        lock = wb._ts(ev["lock_utc"]) if ev.get("lock_utc") not in (None, "") else start
    except (OverflowError, OSError, ValueError):
        return None
    if start is None or lock is None or not math.isfinite(start) or not math.isfinite(lock):
        return None
    return min(start, lock)


def _own_withheld(g, book):
    """cw-1204 / cw-1204b: True when this book's OWN record at the group's line has its chance withheld (a held quote - e.g.
    cap-3 on that book's price): Tools EV then never prices that book's quote with a Grader chance."""
    return any(r["offer"].get("line") == g["line"] and r["offer"].get("platform") == book
               and (r.get("scout") or {}).get("chance_withheld") for r in g["recs"])


def _released_p(g, sport, side):
    """Grader's saved unconditional chance and push chance at this exact line, when containment's file releases it.
    cw-1204 / cw-1204b (owner 2026-12-04): a record whose chance the board withholds (scout.chance_withheld - Sports' x.wh
    marker on a HELD quote, never the hub's generic "no grade" hold) never prices a bet."""
    for r in g["recs"]:
        if r["offer"].get("line") != g["line"]:
            continue
        s = r.get("scout") or {}
        if s.get("chance_withheld"):
            continue
        p, pp = s.get("p_" + side), s.get("p_push") or 0.0
        if isinstance(p, (int, float)) and model_released(sport, r["market"].get("stat")):
            return float(p), float(pp), s.get("model_version")
    return None


def _comparisons(gs, sport, now):
    """Bounded reference prices, never inputs to slip generation or an EV claim.

    Keep ten markets per book so a busy feed cannot hide a smaller book. A game that has started (or has no start time) is
    never listed. Closest pairs (near misses, 2026-11-30) are the best settlement-compatible Over / Under pairing of a line
    that is NOT an arbitrage, with each price's own age and the reason: "below_cost" (the two prices return no more than the
    stake) or "too_old" (they would return more, but a price is older than the both-sides age rule, so it is not a pair).
    A line with a current arbitrage is never a near miss; a book US members cannot use is never a leg.
    """
    from gradecore import book_rules, market_tools as mt
    from workspace_market_research import varied

    def priority(row):
        return (row["line_type"] == "alternate", -row["_shared"], -row["_seen"], row["leg_id"])

    def pair_rank(row):
        return row["line_type"] == "alternate", row["reason"] == "too_old", -row["margin_pct"], row["oldest_leg_s"]

    by_book, pairs = {}, []
    for g in gs.values():
        start = start_of(g)
        if start is None or start <= now:
            continue
        quotes = [q for q in g["quotes"] if q["kind"] == "sportsbook"
                  and not q.get("exchange") and not q.get("multiplier")
                  and q["seen"] is not None and 0 <= now - q["seen"] < mt.EV_STALE_S]
        valid = []
        shared = len({book_rules.family_of(q["book"]) for q in quotes
                      if q["over"] and q["under"] and _member_book(q["book"])
                      and book_rules.confirmed(q["book"], sport) and q.get("line_type") != "alternate"})
        for q in quotes:
            prices = {side: q[side] for side in ("over", "under")
                      if q.get(side) and math.isfinite(q[side]) and q[side] > 1}
            if not prices:
                continue
            valid.append((q, prices))
            row = dict(_row_base(g, sport), book=q["book"], book_label=q["book_label"],
                       kind="sportsbook", reference_only=True, seen_at=wb._iso(q["seen"]),
                       source=q["source"], prices={side: {"odds": price, "american": american(price)}
                                                for side, price in prices.items()},
                       rules_confirmed=book_rules.confirmed(q["book"], sport), line_type=q.get("line_type"), **_expiry(q))
            bucket = by_book.setdefault(q["book"], [])
            # Sample across stats first, favoring the same multi-book lines at
            # each book. A fresh block of assists must not erase every rebound.
            bucket.append(dict(row, _shared=shared, _seen=q["seen"]))
            if len(bucket) >= 40:
                by_book[q["book"]] = varied(bucket, 10, priority)
        fresh_best, old_best = None, None
        for x, xp in valid:
            for y, yp in valid:
                if ("over" not in xp or "under" not in xp or "over" not in yp or "under" not in yp
                    or not _member_book(x["book"]) or not _member_book(y["book"])
                    or book_rules.family_of(x["book"]) == book_rules.family_of(y["book"])
                    or not book_rules.same_bet_at_line(x["book"], y["book"], sport, g["line"])):
                    continue
                result = mt.arb_two_way(xp["over"], yp["under"])
                if now - min(x["seen"], y["seen"]) < mt.ARB_MAX_AGE_S:
                    if fresh_best is None or result["margin_pct"] > fresh_best[0]:
                        fresh_best = (result["margin_pct"], x, y)
                elif result["margin_pct"] > 0 and (old_best is None or result["margin_pct"] > old_best[0]):
                    old_best = (result["margin_pct"], x, y)
        # A positive live pair belongs in arbitrage. Prefer a current comparison to an old pair for the same line.
        best = None if fresh_best is not None and fresh_best[0] > 0 else fresh_best or old_best
        if best is not None:
            margin, x, y = best
            pairs.append(dict(_row_base(g, sport), reference_only=True, margin_pct=round(margin, 3),
                              reason="too_old" if margin > 0 else "below_cost", limit_s=mt.ARB_MAX_AGE_S,
                              oldest_leg_s=round(now - min(x["seen"], y["seen"]), 1),
                              line_type=_pair_line_type([x.get("line_type"), y.get("line_type")]), **_expiry(x, y),
                              legs=[dict(book=q["book"], book_label=q["book_label"], side=side,
                                         odds=q[side], american=american(q[side]), seen_at=wb._iso(q["seen"]),
                                         age_s=round(now - q["seen"], 1), line_type=q.get("line_type"),
                                         kind="sportsbook", **_expiry(q)) for q, side in ((x, "over"), (y, "under"))]))
            if len(pairs) >= 2 * CLOSEST_ROWS:
                pairs = varied(pairs, CLOSEST_ROWS, pair_rank)
    comparisons = [r for bucket in by_book.values() for r in varied(bucket, 10, priority)]
    for r in comparisons:
        r.pop("_shared")
        r.pop("_seen")
    return comparisons, varied(pairs, CLOSEST_ROWS, pair_rank)


def _bettable(q):
    """A sportsbook price that can be bet on its own (not a prediction market, not a pick'em multiplier) on one side or both."""
    return q["kind"] == "sportsbook" and not q.get("exchange") and not q["multiplier"] and bool(q["over"] or q["under"])


def arb_legs(gs, sport, now):
    """{book: label} of the books that can be a both-sides leg in this sport (owner 2026-11-30: "Books excluded from arbitrage
    eligibility should not appear as selectable arbitrage sources or inflate the eligible-book count"). A book qualifies when a US
    member can use it (never NOT_FOR_US) and another such book in a DIFFERENT pricing family, quoted for this sport on a game
    that has not started, settles the prop the same way (book_rules.same_bet: both rules read, same sit-out and overtime rule).
    The same tests the pair builder uses, read book by book: Bovada NFL (a sit-out stands on the roster rule, every other book
    voids it) and books whose rules were not read never qualify. Age is not a test here, so the owner's lag counts still show
    an eligible book whose prices are late. This list is display and diagnostics only: which pairs qualify is decided by the
    pair builder in sheet(), unchanged."""
    from gradecore import book_rules
    seen = {}
    for g in gs.values():
        start = start_of(g)
        if start is None or start <= now:
            continue
        for q in g["quotes"]:
            if _bettable(q) and _member_book(q["book"]):
                seen.setdefault(q["book"], q["book_label"])
    return {b: label for b, label in seen.items()
            if any(o != b and book_rules.family_of(o) != book_rules.family_of(b) and book_rules.same_bet(b, o, sport) for o in seen)}


def arb_eligible(book, sport):
    """Is this book eligible to be a both-sides leg in this sport at all, by the settlement table (gradecore.book_rules) and not
    by which prices happen to be in right now? False = excluded from arbitrage eligibility: a book US members cannot use
    (NOT_FOR_US), a prediction market, a book whose own rule was not read, or a book that no other usable book in a different
    family settles the same way (Bovada NFL: a sit-out stands on the roster rule). This is the "Comparison only - not an
    arbitrage leg" label (comparison rows and priced_by, arb_leg). A gap in the feed (BetRivers has no NFL quote just now) never
    makes an eligible book look excluded: it only leaves the book out of arb_books (arb_legs), the Arbitrage Book list.
    Read at call time, never cached (the table is the module's own; fixtures replace it)."""
    from gradecore import book_rules
    b = book_rules.base_book(book)
    if book in NOT_FOR_US or b in NOT_FOR_US or b in PREDICTION or not book_rules.confirmed(b, sport):
        return False
    known = {x for x, s in book_rules.SETTLEMENT if s == sport} | set(book_rules.FAMILY)
    return any(o != b and o not in NOT_FOR_US and o not in PREDICTION and book_rules.family_of(o) != book_rules.family_of(b)
               and book_rules.same_bet(b, o, sport) for o in known)


def _research_model(g, sport, stat, now, released):
    """One published board read at this exact threshold, or no model.

    These are unconditional wins, never scout.shown (which excludes pushes). Do not
    impute a missing push, use a newly changed quote's old model or move a projection
    to another line. This is not a PMF or a release for interpolation.
    """
    import payout_modifiers
    first = g["recs"][0]
    event, player, market = first["event"], first["player"], first["market"]
    import grade_every                         # std-1: the letter and stake members read beside this chance (none on a side line)
    for r, now_shown in zip(g["recs"], grade_every.for_slips(sport, g["recs"])):
        offer = r.get("offer") or {}
        seen = wb._ts(offer.get("seen_at"))
        if (not isinstance(offer.get("platform"), str) or not offer["platform"].strip()
                or offer.get("line") != g["line"] or seen is None or not 0 <= now - seen < 1800
                or (r.get("event") or {}).get("id") != event.get("id")
                or (r.get("player") or {}).get("key") != player.get("key")
                or (r.get("market") or {}).get("stat") != stat
                or (r.get("market") or {}).get("period") != market.get("period")):
            continue
        sc = r.get("scout") or {}
        if (not sc.get("model_version") or sc.get("grade") not in ("A", "B", "C", "Lean")
                or payout_modifiers.released_chance(r) is None):
            continue
        over, under, push = (sc.get(k) for k in ("p_over", "p_under", "p_push"))
        if not all(type(v) in (int, float) and 0 <= v <= 1 for v in (over, under, push)):
            continue
        if abs(1 - over - under - push) > .0002 or (not float(g["line"]).is_integer() and push != 0):
            continue
        stamp = wb._ts(sc.get("forecast_at"))
        if stamp is None or not 0 < stamp <= now:
            continue
        if stat not in released:
            released[stat] = model_released(sport, stat)
        if not released[stat]:
            return None
        projection = sc.get("projection")
        if projection is not None and (type(projection) not in (int, float) or not math.isfinite(projection)):
            continue
        value = {"over": over, "under": under, "push": push, "version": sc["model_version"],
                 "at": stamp, "side": sc["side"], "projection": projection, "grade": now_shown["scout"].get("grade"),
                 "source": _label(offer["platform"]), "until": int(seen + 1800) * 1000,
                 "printed": (sc.get("shown") or {}).get("p_side", sc.get("p_side"))}
        units = now_shown["scout"].get("units")
        if type(units) in (int, float) and 0 < units < 100:
            value["units"] = units
        return value
    return None


def _price_origin(q):
    """Member-safe source labels only. Do not copy provider metadata or identify a relay as a new book."""
    out = {}
    if q["book"].startswith("oddsapi:"):
        out["via"] = "The Odds API"
    elif str(q.get("source") or "").startswith("sports service · "):
        out["via"] = "Sports feed"
    if q.get("recent_read"):
        out["price_read"] = "changed" if q.get("new_price") else "confirmed"
    return out


def _pricing_view(gs, sport, now, eligible):
    """Member-safe, bounded input for local fair-price and middle comparisons only.

    Unlike comparisons (ten reference examples per book), keep different thresholds
    together. Partition by the actual identity and settlement rules on the server
    so the client never joins on a player's name. Use the same shared snapshot,
    with no extra reads of a book or changes to grading, rechecks or saved picks.
    """
    from gradecore import book_rules, market_tools as mt
    markets, catalog, released = {}, {}, {}
    eligible_bases = {book_rules.base_book(book) for book in eligible}
    flags = set()
    for g in gs.values():
        start, line = start_of(g), g["line"]
        if start is None or not now < start < 253402300799:
            continue
        r = g["recs"][0]
        player, event, market = r["player"], r["event"], r["market"]
        stat, period = market.get("stat"), wb._per(market.get("period"))
        if (not player.get("key") or not event.get("id") or not period
                or event.get("started") or event.get("locked")
                or event.get("status") not in (None, "scheduled", "upcoming", "pregame")
                or stat not in INTEGER_TOTALS.get(sport, ())
                or type(line) not in (int, float) or not -1e6 < line < 1e6 or line * 2 != int(line * 2)):
            continue
        # Deduplicate the latest known revision *before* checking for two sides.
        # A one-sided revision supersedes the older pair, even across relays.
        newest, conflicts = {}, set()
        for q in g["quotes"]:
            book = q["book"]
            base = book_rules.base_book(book)
            if (base not in eligible_bases or base in NOT_FOR_US or base in PREDICTION
                    or q["kind"] != "sportsbook" or q.get("exchange") or q["multiplier"]
                    or not book_rules.confirmed(base, sport)):
                continue
            if q["seen"] is None or not 0 <= now - q["seen"] < mt.EV_STALE_S:
                flags.add("expired")
                continue
            prior = newest.get(base)
            if not prior or prior["seen"] < q["seen"]:
                conflicts.discard(base)
                newest[base] = q
            elif prior["seen"] == q["seen"]:
                if any(prior.get(k) != q.get(k) for k in ("over", "under", "line_type")):
                    conflicts.add(base)
                elif book == base or q.get("new_price"):
                    newest[base] = q if not prior.get("new_price") else prior
        for base, q in newest.items():
            book = q["book"]
            if base in conflicts:
                flags.add("conflicting_price")
                continue
            if book not in eligible or not all(type(q.get(s)) in (int, float) and 1 < q[s] < 1e6 for s in ("over", "under")):
                flags.add("one_sided")
                continue
            rule = book_rules.rule(base, sport)
            if float(line).is_integer() and rule.get("push") != "refund":
                flags.add("refund_unknown")
                continue
            identity = (event["id"], player["key"], stat, period, start, rule["dnp"], rule["overtime"])
            if identity not in markets:
                markets[identity] = {
                    "player": player.get("name"), "team": player.get("team"), "event": event.get("label"),
                    "stat": stat, "stat_label": market.get("stat_label") or stat, "period": period,
                    "period_label": market.get("period_label") or period, "start_utc": wb._iso(start),
                    "quotes": {},
                }
            bucket = markets[identity]["quotes"]
            previous = bucket.get((line, base))
            if previous and (previous[0]["seen"], previous[0]["book"] == base) >= (q["seen"], book == base):
                continue
            bucket[line, base] = q, g
            catalog[book] = {"base": base, "label": q["book_label"], "family": book_rules.family_of(base),
                             "refund": rule.get("push") == "refund"}

    def rank(m):
        # Preserve the most useful groups in a busy snapshot. One-sided, stale
        # and incompatible rows never displace a current matched pair.
        families, by_line = set(), {}
        for (line, base), (q, _) in m["quotes"].items():
            family = catalog[q["book"]]["family"]
            families.add(family)
            if now - q["seen"] < CONSENSUS_MAX_AGE_S:
                by_line.setdefault(line, set()).add(family)
        if len(families) < 2:
            return None
        depth = max(map(len, by_line.values()), default=0)
        standard = sum(q.get("line_type") != "alternate" for q, _ in m["quotes"].values())
        return (int(depth >= 3) + int(len(by_line) > 1), depth, min(standard, 3),
                max(q["seen"] for q, _ in m["quotes"].values()))

    # Reserve the best complete market per stat before a busy prop family
    # fills either worksheet budget. Only the ordinary top slice and one
    # market per supported stat need to be retained for this selection.
    leaders = {}

    def candidates():
        for i, m in enumerate(markets.values()):
            score = rank(m)
            if score is None:
                continue
            row = score, -i, m
            stat = m["stat"]
            if stat not in leaders or leaders[stat][0] < score:
                leaders[stat] = row
            yield row

    top = heapq.nlargest(PRICING_MARKETS + 1, candidates())
    ordered = sorted(leaders.values(), reverse=True)
    ordered.extend(row for row in top if row is not leaders[row[2]["stat"]])
    out, used, count, trimmed = [], set(), 0, False
    for score, order, m in ordered:
        if len(out) >= PRICING_MARKETS or count + 2 > PRICING_QUOTES:
            trimmed = True
            break
        entries = list(m["quotes"].values())
        if len(entries) > PRICING_PER_MARKET:
            # Preserve the first revision of each family even if one book has
            # enough alternate thresholds to fill the entire market budget.
            entries.sort(key=lambda pair: (pair[0].get("line_type") == "alternate", -pair[0]["seen"]))
            first, extra = {}, []
            for pair in entries:
                family = catalog[pair[0]["book"]]["family"]
                if family in first:
                    extra.append(pair)
                else:
                    first[family] = pair
            entries = (list(first.values()) + extra)[:PRICING_PER_MARKET]
            trimmed = True
        if count + len(entries) > PRICING_QUOTES:
            trimmed = True
            continue                 # a later complete, smaller market may still fit
        if len({catalog[q["book"]]["family"] for q, _ in entries}) < 2:
            continue
        prices, models = [], {}
        for q, g in entries:
            book, line = q["book"], g["line"]
            used.add(book)
            entry = {"book": book, "line": line, "over": q["over"], "under": q["under"],
                     "seen_at": wb._iso(q["seen"]), "line_type": q.get("line_type"), **_price_origin(q), **_expiry(q)}
            held = any(r["offer"].get("line") == line and (r.get("scout") or {}).get("chance_withheld")
                       and book_rules.base_book(r["offer"].get("platform") or "") == catalog[book]["base"]
                       for r in g["recs"])
            if not q.get("new_price") and not held:
                if line not in models:
                    models[line] = _research_model(g, sport, m["stat"], now, released)
                if models[line] is not None:
                    entry["model"] = models[line]
            prices.append(entry)
        count += len(prices)
        out.append((score, order, dict(m, quotes=prices)))
    # Keep the original depth, freshness and stable tie order for display.
    out = [m for _, _, m in sorted(out, reverse=True)]
    return {"books": {b: catalog[b] for b in sorted(used)}, "markets": out, "trimmed": trimmed,
            "gaps": sorted(flags) if not out else [], "source_max_age_s": CONSENSUS_MAX_AGE_S}


def sheet(srv, sport, now):
    from gradecore import book_rules, devig, market_tools as mt

    # The same exact odds recur across rivals and alternate lines. Only the arithmetic
    # is reusable. Each quote still has its own clock, settlement rules and family.
    @lru_cache(maxsize=4096, typed=True)
    def worst_case(over, under, side):
        return devig.worst_case([over, under], side)

    tools, released_stats = _worksheets(), {}
    gs = groups(srv, sport, now)
    if gs is None:
        return {"state": "unavailable", "error": "Board not loaded yet", "ev": [], "arbitrage": [], "flagged": [], "excluded": {}}
    legs_ok = arb_legs(gs, sport, now)
    ev, arb, flagged, excluded, newest, n_quotes, near, ev_model = [], [], [], {}, None, 0, [], []
    excluded_lines, possible = {}, {"ev": False, "arb": False}
    here = {}
    lag = {"two_family_lines": 0, "both_under_limit": 0, "same_rules_lines": 0, "same_rules_under_limit": 0, "limit_s": mt.ARB_MAX_AGE_S}
    if sport in ("nba", "nfl"):
        updated = sum(bool(q.get("recent_read")) for g in gs.values() for q in g["quotes"])
        if updated:
            lag["independent_price_reads"] = updated
    pair_ages, priced_by = [], {}
    leg_quotes, leg_lines = 0, 0        # #/arb coverage (2026-11-30): prices from arb_books only, and the lines they are on

    def ex(why, n=1):
        excluded[why] = excluded.get(why, 0) + n
        here[why] = here.get(why, 0) + n
    for g in gs.values():
        here.clear()
        start = start_of(g)
        if start is None or start <= now:
            # 2026-11-30: a game that has started (or has no start time) is never priced, paired, compared or logged
            for q in g["quotes"]:
                n_quotes += 1
                if q["seen"] is not None and q["seen"] <= now and (newest is None or q["seen"] > newest):
                    newest = q["seen"]
            why = STARTED if start is not None else NO_START
            ex(why, len(g["quotes"]) or 1)
            excluded_lines[why] = excluded_lines.get(why, 0) + 1
            continue
        quotes = []
        for quote in g["quotes"]:
            if quote["seen"] is not None and quote["seen"] > now:
                ex("Quote timestamp is in the future")
            else:
                quotes.append(quote)
        n_ev = len(ev)
        n_leg = sum(1 for q in quotes if q["book"] in legs_ok and _bettable(q))
        leg_quotes += n_leg
        leg_lines += 1 if n_leg else 0
        books = {q["book"] for q in quotes if q["kind"] == "sportsbook" and not q.get("exchange") and not q["multiplier"] and (q["over"] or q["under"])}
        two_sided = {q["book"] for q in quotes if q["kind"] == "sportsbook" and not q.get("exchange") and q["over"] and q["under"]}
        sb = [q for q in quotes if q["book"] in books]
        for q in sb:
            if book_rules.confirmed(q["book"], sport):
                priced_by.setdefault(book_rules.family_of(q["book"]), set()).add((q["book"], q["book_label"]))
        usable = [q for q in sb if _member_book(q["book"]) and q["over"] and q["under"]]
        same = [(a, b) for i, a in enumerate(usable) for b in usable[i + 1:]
                if book_rules.family_of(a["book"]) != book_rules.family_of(b["book"])
                and book_rules.same_bet_at_line(a["book"], b["book"], sport, g["line"])]
        # owner lag counts (2026-11-30): only books that can be a both-sides leg ON THIS LINE - a book with a partner of another
        # family that settles the same way at this exact line (same_bet_at_line, the pair builder's own test). A whole-number NBA
        # line FanDuel x BetRivers (FanDuel's push rule not read) therefore counts nowhere. With the books in the table this makes
        # two_family_lines / both_under_limit read the same lines as same_rules_lines / same_rules_under_limit; the keys stay
        # (logged series), and they differ only if three families ever pair non-transitively on one line.
        on_line = {id(q) for pair in same for q in pair}
        fams = {}
        for q in sb:
            if q["book"] in legs_ok and id(q) in on_line:
                fams.setdefault(book_rules.family_of(q["book"]), []).append(q)
        if len(fams) >= 2:
            # how often the 5-minute rule can be met: the newest price of each family, two families needed
            lag["two_family_lines"] += 1
            young = sorted(min((now - q["seen"]) if q["seen"] is not None else float("inf") for q in v) for v in fams.values())
            if young[1] < mt.ARB_MAX_AGE_S:
                lag["both_under_limit"] += 1
        if same:
            possible["arb"] = True                          # two families that settle alike at one line: a pair can exist
            lag["same_rules_lines"] += 1
            ages = [now - min(a["seen"], b["seen"]) for a, b in same if a["seen"] is not None and b["seen"] is not None]
            if ages:
                pair_ages.append(min(ages))                 # the freshest compatible pairing of this line: its older price's age
            if any(x < mt.ARB_MAX_AGE_S for x in ages):
                lag["same_rules_under_limit"] += 1
        if any(len({book_rules.family_of(o["book"]) for o in _others(quotes, b, sport, book_rules)}) >= MIN_BOOKS for b in two_sided):
            possible["ev"] = True                           # a priced book plus MIN_BOOKS other families: a fair chance can exist
        whole = float(g["line"]).is_integer()
        for q in quotes:
            n_quotes += 1
            if q["seen"] is not None and (newest is None or q["seen"] > newest):
                newest = q["seen"]
        # ---- +EV
        for q in quotes:
            if q.get("exchange"):
                ex("Prediction market: depth and fees not verified"); continue
            age = None if q["seen"] is None else now - q["seen"]
            if age is None or age >= mt.EV_STALE_S:
                ex("Quote older than 30 minutes"); continue
            if q["kind"] == "sportsbook" and not book_rules.confirmed(q["book"], sport):
                # a book whose own settlement was not read (Unibet / PointsBet AU, BetRivers, Bovada NBA, DraftKings): never a
                # bet listed here, whichever chance would price it (owner 2026-11-12: unknown settlement = excluded)
                ex(NOT_CONFIRMED); continue
            own = mt.market_width(q["over"], q["under"]) if q["over"] and q["under"] and not q["multiplier"] else None
            for side in ("over", "under"):
                price = q[side]
                if not price:
                    continue
                # A changed price is comparable immediately but cannot inherit the old
                # model read before the full board re-evaluates the book's own holds.
                if q.get("new_price"):
                    rel = None
                else:
                    rel = None if _own_withheld(g, q["book"]) else _released_p(g, sport, side)
                if rel:
                    possible["ev"] = True
                    p, pp, mv = rel
                    p_source, books, cwidth, cfams = f"Grader calibrated chance ({mv})", [], None, None
                    chance_from = "Grader"
                else:
                    if whole:
                        ex("Whole-number line: push chance not priced"); continue
                    c = _consensus(quotes, q["book"], side, now, mt, worst_case, sport)
                    if c is None:
                        ex(NO_CONSENSUS); continue
                    p, books, cwidth, cfams, valid_until = c
                    pp = 0.0
                    p_source = "No-vig consensus · " + ", ".join(books) + " (worst case of 4 devig methods)"
                    chance_from = "Other books (" + ", ".join(books) + ")"
                try:
                    value = mt.ev_push_adjusted(p, price, pp)
                except ValueError:
                    ex("Invalid price or chance"); continue
                flags = []
                if own and own["wide"]:
                    flags.append("Wide market")
                if q["multiplier"]:
                    flags.append("Pick'em multiplier: needs 2+ picks")
                # 2026-11-30: a row priced with Grader's chance is a model estimate, not a book-supported price: its own list
                # (ev_model), never in "ev" (what a straight-bet draft is built from) and never in the closest list
                positive = round(value, 4) > 0
                dest = (ev_model if positive else None) if rel else (ev if positive else near)
                if dest is None:
                    continue
                dest.append(dict(_row_base(g, sport), side=side, book=q["book"], book_label=q["book_label"], kind=q["kind"],
                               odds=price, p_cal=round(p, 4), p_push=round(pp, 4), p_source=p_source, ev=round(value, 4),
                               **_expiry(q), **({} if rel else {"consensus_until": wb._iso(valid_until)}),
                               width=own, consensus_width=round(cwidth, 4) if cwidth is not None else None,
                               age_s=round(age, 1), seen_at=wb._iso(q["seen"]), source=q["source"], flags=flags,
                               needs=round(mt.implied(price) * (1 - pp), 4), american=american(price), per_100=round(value * 100, 2),
                               chance_from=chance_from, families=None if rel else cfams, basis="model" if rel else "market",
                               line_type=q.get("line_type"), independent_books=None if rel else len(cfams), one_book=False))
        if len(ev) == n_ev and here:                        # one reason per line, so the line counts add up to markets_checked
            why = max(here.items(), key=lambda kv: kv[1])[0]
            excluded_lines[why] = excluded_lines.get(why, 0) + 1
        # ---- arbitrage: best Over and best Under on two different books
        legs = []
        for q in quotes:
            for side in ("over", "under"):
                if q[side] or q.get("exchange"):
                    legs.append((side, q))
        if len({q["book"] for _, q in legs}) < 2:
            continue

        def leg_flags(q, side):
            f = []
            age = None if q["seen"] is None else now - q["seen"]
            if age is None or age >= mt.ARB_MAX_AGE_S:
                f.append("Stale leg")
            if q.get("exchange") or q["kind"] == "prediction":
                f.append("Prediction market: depth and fees not verified")
            if q["multiplier"]:
                f.append("Pick'em pick: not a standalone bet")
            if not q.get("exchange") and not (q["over"] and q["under"]) and not q["multiplier"]:
                f.append("One-sided market")
            return f

        overs = [q for s2, q in legs if s2 == "over" and q["over"] and _member_book(q["book"])]
        unders = [q for s2, q in legs if s2 == "under" and q["under"] and _member_book(q["book"])]
        raw = [(x, y) for x in overs for y in unders if x["book"] != y["book"] and 1 / x["over"] + 1 / y["under"] < 1.0]
        # the two legs must come from different pricing families and settle the prop the same way - on a whole-number line
        # that includes the push (both books refund it: book_rules.same_bet_at_line); anything else is not a pair
        pairs = [(x, y) for x, y in raw if book_rules.family_of(x["book"]) != book_rules.family_of(y["book"])
                 and book_rules.same_bet_at_line(x["book"], y["book"], sport, g["line"])]
        if raw and not pairs:
            if all(book_rules.family_of(x["book"]) == book_rules.family_of(y["book"]) for x, y in raw):
                ex(PAIR_ONE_FEED)
            elif any(book_rules.family_of(x["book"]) != book_rules.family_of(y["book"]) and book_rules.same_bet(x["book"], y["book"], sport)
                     for x, y in raw):
                ex(PAIR_PUSH)
            else:
                ex(PAIR_RULES)
        for clean in (True, False):
            cands = [(x, y) for x, y in pairs if not clean or not (leg_flags(x, "over") or leg_flags(y, "under"))]
            if not cands:
                continue
            x, y = min(cands, key=lambda xy: 1 / xy[0]["over"] + 1 / xy[1]["under"])
            r = mt.arb_two_way(x["over"], y["under"])
            if not r["arbitrage"]:
                continue
            fl = leg_flags(x, "over") + leg_flags(y, "under")
            ages = [None if z["seen"] is None else round(now - z["seen"], 1) for z in (x, y)]
            row = dict(_row_base(g, sport), margin_pct=round(r["margin_pct"], 3), total_implied=round(r["total_implied"], 5),
                       families=[book_rules.family_of(x["book"]), book_rules.family_of(y["book"])], independent_books=2, one_book=False,
                       return_per_100=round(r["margin_pct"], 2), oldest_leg_s=None if None in ages else max(ages),
                       line_type=_pair_line_type([x.get("line_type"), y.get("line_type")]), **_expiry(x, y),
                       legs=[{"side": "over", "book": x["book"], "book_label": x["book_label"], "kind": x["kind"], "odds": x["over"],
                              "implied": round(r["implied"][0], 5), "stake_share": round(r["stake_share"][0], 5),
                              "stake_per_100": round(r["stake_share"][0] * 100, 2), "american": american(x["over"]),
                              "age_s": None if x["seen"] is None else round(now - x["seen"], 1), "seen_at": wb._iso(x["seen"]), "source": x["source"],
                              "flags": leg_flags(x, "over"), "line_type": x.get("line_type"), **_expiry(x)},
                             {"side": "under", "book": y["book"], "book_label": y["book_label"], "kind": y["kind"], "odds": y["under"],
                              "implied": round(r["implied"][1], 5), "stake_share": round(r["stake_share"][1], 5),
                              "stake_per_100": round(r["stake_share"][1] * 100, 2), "american": american(y["under"]),
                              "age_s": None if y["seen"] is None else round(now - y["seen"], 1), "seen_at": wb._iso(y["seen"]), "source": y["source"],
                              "flags": leg_flags(y, "under"), "line_type": y.get("line_type"), **_expiry(y)}])
            if clean and not fl:
                if tools["arb"]:
                    # Preserve the pre-rounding price for worksheet clients that read quote_odds.
                    for leg, source in zip(row["legs"], (x, y)):
                        leg.update(quote_odds=source[leg["side"]], **_price_origin(source))
                    if sport in INTEGER_TOTALS and not any(
                            q.get("new_price") or _own_withheld(g, q["book"]) for q in (x, y)):
                        read = _research_model(g, sport, g["recs"][0]["market"].get("stat"), now, released_stats)
                        if read:
                            row["model"] = read
                arb.append(row)
                break
            if not clean and fl:
                row["flags"] = sorted(set(fl))
                flagged.append(row)
    ev.sort(key=lambda x: -x["ev"])
    ev_model.sort(key=lambda x: -x["ev"])
    arb.sort(key=lambda x: -x["margin_pct"])
    flagged.sort(key=lambda x: -x["margin_pct"])
    # T6: the priced single bets that fall short of their fair chance, closest first (members: sportsbook / prediction rows only,
    # cut in for_member). Same row shape as "ev"; their ev / per_100 are 0 or below and are never counted as worth acting on.
    closest = heapq.nlargest(CLOSEST_ROWS, (x for x in near if x["kind"] in ("sportsbook", "prediction")), key=lambda x: (x["ev"], -x["age_s"]))
    comparisons, closest_pairs = _comparisons(gs, sport, now)
    for r in comparisons:
        r["arb_leg"] = arb_eligible(r["book"], sport)      # the label: excluded by the table, never "no partner quoted now"
    pair_ages.sort()
    # member-safe (2026-11-30): how the both-sides age rule meets the prices as they arrive, in plain counts and seconds, so the
    # page can say why no pair qualifies (the freshest compatible pairing and the typical one) instead of a bare "none"
    window = {"lines": lag["same_rules_lines"], "met": lag["same_rules_under_limit"], "limit_s": mt.ARB_MAX_AGE_S,
              "freshest_s": round(pair_ages[0]) if pair_ages else None,
              "median_s": round(pair_ages[len(pair_ages) // 2]) if pair_ages else None}
    return {"comparisons": comparisons, "closest_pairs": closest_pairs, "state": "ready" if n_quotes else "empty", "as_of": wb._iso(now), "newest_quote_at": wb._iso(newest),
            "quotes_checked": n_quotes, "markets_checked": len(gs),
            "arb_quotes_checked": leg_quotes, "arb_markets_checked": leg_lines, "ev": ev[:MAX_ROWS], "ev_model": ev_model[:MAX_ROWS], "closest": closest,
            "arbitrage": arb[:MAX_ROWS], "flagged": flagged[:MAX_ROWS], "excluded": excluded, "excluded_lines": excluded_lines,
            "sections_possible": possible, "lag": lag, "arb_window": window,
            **({"pricing": _pricing_view(gs, sport, now, legs_ok)}
               if sport in INTEGER_TOTALS and (tools["ev"] or tools["middles"]) else {}),
            "priced_by": [{"family": f, "books": [{"id": b, "label": l, "arb_leg": arb_eligible(b, sport)} for b, l in sorted(v)]}
                          for f, v in sorted(priced_by.items())],
            "arb_books": [{"id": b, "label": legs_ok[b]} for b in sorted(legs_ok, key=lambda b: (legs_ok[b], b))],
            "min_books": MIN_BOOKS}


NOT_CONFIRMED = "Book's settlement rules not confirmed: not priced"
STARTED = "Game started or locked: not priced"
NO_START = "Start time unavailable: not priced"
PAIR_PUSH = "Whole-number line: a book's push rule is not confirmed: not a pair"
NO_CONSENSUS = "No calibrated chance and fewer than two other independent books with the same rules at this line"
PAIR_RULES = "Both sides under 100% but the two books settle a sit-out differently, or a rule is not confirmed: not a pair"
PAIR_ONE_FEED = "Both sides under 100% but both prices come from one feed: not a pair"

METHOD = {"ev": "EV = p_cal x decimal odds - 1, push-adjusted (a push returns the stake)",
          "p_cal": "Grader's chance only where calibration has released the sport and stat; otherwise the no-vig consensus of at least "
                   "two other independent sportsbooks (two sites on one feed count once) at the same line that settle the prop the "
                   "same way (worst case of four devig methods). The priced book never prices itself.",
          "arbitrage": "stake share A = impA / (impA + impB); margin % = (1 / (impA + impB) - 1) x 100",
          "wide_overround": None, "arb_max_age_s": None, "ev_stale_s": None, "fresh_filters": FRESH_FILTERS}


def build(srv, now=None):
    from gradecore import market_tools as mt
    now = time.time() if now is None else now
    sports = {}
    for sport in ("cs2", "lol", "nba", "nfl"):
        try:
            sports[sport] = sheet(srv, sport, now)
        except Exception as e:                     # noqa: BLE001 - one sport failing never empties the others
            sports[sport] = {"state": "unavailable", "error": type(e).__name__, "ev": [], "arbitrage": [], "flagged": [], "excluded": {}}
    books = _books(sports.values())
    method = dict(METHOD, wide_overround=mt.WIDE_OVERROUND, arb_max_age_s=mt.ARB_MAX_AGE_S, ev_stale_s=mt.EV_STALE_S)
    if os.environ.get("SCOUT_RESEARCH_1220") != "0" and not all(_worksheets().values()):
        method["worksheets"] = _worksheets()
    return {"as_of": wb._iso(now), "sports": sports, "books": books, "method": method}


def _books(docs, flagged=False):
    """Books that have a row in these sport docs (EV and both-sides rows; flagged pairs only for the owner's view)."""
    docs = list(docs)
    out = {(r["book"], r["book_label"]) for d in docs for r in d.get("ev", []) + d.get("ev_model", [])}
    out |= {(r["book"], r["book_label"]) for d in docs for r in d.get("comparisons", [])}
    out |= {(l["book"], l["book_label"]) for d in docs for r in d.get("arbitrage", []) + (d.get("flagged", []) if flagged else []) for l in r["legs"]}
    return [{"id": b, "label": l} for b, l in sorted(out)]


def _log(doc):
    """Queue what this build shows for the record (workspace_ev_log): priced single bets above fair, and every both-sides pair
    (clean or flagged), with a counts line per build window. Never raises."""
    try:
        import workspace_ev_log
        price, arb, summ = [], [], {}
        for sport, d in (doc.get("sports") or {}).items():
            for r in list(d.get("ev") or ()) + list(d.get("ev_model") or ()):
                price.append({"id": f"{r.get('leg_id')}|{r['book']}|{r['side']}", "leg": r.get("leg_id"), "sport": sport, "app": r["book"],
                              "player": r.get("player"), "stat": r.get("stat_label"), "period": r.get("period_label"), "start_utc": r.get("start_utc"),
                              "line": r["line"], "side": r["side"], "odds": r["odds"], "needed": r.get("needs"), "fair": r.get("p_cal"),
                              "ev_pct": r.get("per_100"), "chance_from": r.get("chance_from"), "families": r.get("families"),
                              "kind": r.get("kind"), "age_s": r.get("age_s"), "flags": r.get("flags"), "basis": r.get("basis"),
                              "line_type": r.get("line_type")})
            for clean, key in ((True, "arbitrage"), (False, "flagged")):
                for r in d.get(key) or ():
                    arb.append({"id": f"{r.get('leg_id')}|{'+'.join(l['book'] for l in r['legs'])}", "leg": r.get("leg_id"), "sport": sport,
                                "player": r.get("player"), "stat": r.get("stat_label"), "period": r.get("period_label"), "start_utc": r.get("start_utc"),
                                "line": r["line"], "clean": clean, "margin_pct": r["margin_pct"], "total_implied": r["total_implied"],
                                "families": r.get("families"), "flags": r.get("flags"),
                                "quotes": [{k: l.get(k) for k in ("side", "book", "kind", "odds", "age_s", "flags")} for l in r["legs"]]})
            summ[sport] = {"state": d.get("state"), "lines": d.get("markets_checked"), "quotes": d.get("quotes_checked"), "above_fair": len(d.get("ev") or ()),
                           "pairs": len(d.get("arbitrage") or ()), "flagged_pairs": len(d.get("flagged") or ()), "lag": d.get("lag"),
                           "possible": d.get("sections_possible")}
        workspace_ev_log.record("price", price, {"sports": {k: {x: v[x] for x in ("state", "lines", "quotes", "above_fair", "possible")} for k, v in summ.items()}})
        workspace_ev_log.record("arb", arb, {"sports": {k: {x: v[x] for x in ("state", "lines", "pairs", "flagged_pairs", "lag", "possible")} for k, v in summ.items()}})
    except Exception:                                  # noqa: BLE001 - the record never breaks the sheet
        pass


# edge-open-1224: the build takes 8 to 28 s on the live server, and whoever opened Edge first after a quiet spell waited for it. The page's
# read (view=True) gets the last sheet at once for up to VIEW_STALE s past TTL while one build runs behind it: it prints the sheet's own
# "Checked" time and asks again every minute. A slip is still priced from a current sheet only (no view). SCOUT_EDGE_OPEN=0 = as before.
VIEW_STALE = 570


def _published():
    """Use the local sports publication. No reads of a board or a book.
    Authenticated responses have content ETags except for small documents
    and the in-process adapter. An untagged input falls back to its snapshot.
    """
    import workspace_sports as ws
    versions = []
    for sport in ("nba", "nfl"):
        snap = ws._SNAP.get(sport) or {}
        if snap.get("body") is None:
            continue
        tags = snap.get("etags") or {}
        inputs = tuple(tags.get(part) for part in ("primary", "view", "more"))
        # A missing optional part with no bytes cannot affect the result.
        parts = snap.get("parts") or {}
        untagged = not inputs[0] or any(parts.get(k) and not tags.get(k) for k in ("view", "more"))
        fallback = (snap.get("gen"), id(snap["body"])) if untagged else None
        states = tuple(sorted((k, v.get("state")) for k, v in (snap.get("feeds") or {}).items() if v))
        versions.append((sport, inputs, fallback, len(snap.get("index") or {}), states, snap.get("price_due")))
    return (("publication", tuple(versions)),) if versions else ()


def _row_end(row, pair, max_age):
    """The earliest price, start or lock ends the whole opportunity."""
    legs = row.get("legs") if pair else (row,)
    if pair and (not isinstance(legs, (tuple, list)) or len(legs) != 2):
        return 0.
    end = min(wb.quote_time(q.get("seen_at")) + max_age for q in legs)
    for q in (row, *legs) if pair else legs:
        for field in ("start_utc", "lock_utc", "consensus_until", "expires_at"):
            if q.get(field) is not None:
                end = min(end, wb.quote_time(q[field]))
    return end


def _sections(doc):
    from gradecore import market_tools as mt
    for sport in (doc.get("sports") or {}).values():
        for name in ("ev", "ev_model", "arbitrage"):
            if sport.get(name):
                pair = name == "arbitrage"
                yield sport, name, pair, mt.ARB_MAX_AGE_S if pair else mt.EV_STALE_S


def _retire_closed(doc, now):
    """A long build can outlast one price. Use only independent rows from
    that same build. Do not rewrite a timestamp, fetch a replacement, or
    silently turn a fully expired board into a successful empty one.
    """
    removed = retained = 0
    for sport, name, pair, age in _sections(doc):
        rows = sport[name]
        kept = [r for r in rows if _row_end(r, pair, age) > now]
        retained += len(kept)
        if len(kept) != len(rows):
            removed += len(rows) - len(kept)
            sport[name] = kept
    if removed:
        if not retained:
            return False
        doc["books"] = _books(doc["sports"].values())
        import background_turn
        background_turn.sheet_delivery("partial_expiry")
    return True


def _lifetime(doc, limit):
    """A positive or arbitrage pair must not outlive the clock the client
    and draft check use. Reference examples do not shorten the whole sheet."""
    now = time.time()
    end = now + limit
    for sport, name, pair, age in _sections(doc):
        for row in sport[name]:
            end = min(end, _row_end(row, pair, age))
    # A zero TTL would mean "use the default" in server.shared.
    return max(.001, end - now)


_REQUEST = threading.local()


@contextmanager
def preparing(scope):
    """Only the cold page leader can prepare a cut. Background refreshes never receive the request."""
    prior = getattr(_REQUEST, "scope", None)
    _REQUEST.scope = scope
    try:
        yield
    finally:
        _REQUEST.scope = prior


def _first_cut(body):
    import background_turn as bt
    scope = getattr(_REQUEST, "scope", None)
    if (not scope or not getattr(bt.LOCAL, "building", False) or getattr(bt.LOCAL, "optional", False)
            or len(body) > CUT_MAX_BYTES // 2):
        return
    # This is only an optimization. A failure here cannot fail the source
    # for a different reader. The actual handler checks access again.
    try:
        allowed, owner = scope()
        member_bytes(body, allowed, owner, preparing=True)
    except Exception:
        pass


def _posted_prices(srv):
    """Publication clocks only. No provider call or wait behind an in-progress read."""
    from workspace_live_prices import cached, revision
    now = time.time()
    return tuple(revision(cached(srv, league, now)) for league in ("nba", "nfl"))


def shared(srv, view=False):
    on = os.environ.get("SCOUT_EDGE_OPEN", "1").strip().lower() not in ("0", "false", "off", "no")

    from workspace_live_prices import suffix
    live = suffix(srv, time.time())
    source = _published()

    def compute():
        doc = build(srv)
        if not _retire_closed(doc, time.time()):
            return 503, b'{"error":"sheet_expired"}'
        _log(doc)
        # kept for the page whoever built it (the slip builder reads the same sheet); a reader without view still takes it for TTL s only
        body = json.dumps(doc, default=str, separators=(",", ":")).encode()
        started = time.time()
        lifetime = _lifetime(doc, TTL + VIEW_STALE if on else TTL)
        if view and lifetime <= .001 and getattr(_REQUEST, "scope", None):
            # .001 prevents a zero TTL falling back to the default. It never
            # licenses a positive quote already closed during the raw build.
            return 503, b'{"error":"sheet_expired"}'
        keep = lifetime if source == _published() else .001
        del doc       # never retain two parsed sheets to make the member response
        if view and keep > .001 and getattr(_REQUEST, "scope", None):
            prices = _posted_prices(srv)
            _first_cut(body)
            if source != _published() or prices != _posted_prices(srv):
                return 503, b'{"error":"sheet_revised"}'
            return 200, body, keep, started
        return 200, body, keep
    quick = {"stale": VIEW_STALE} if view and on else {}
    # Only an actual page with a request scope may keep its position if
    # other cold leaders finish. A refresh thread never inherits this flag.
    import background_turn as bt
    prior = getattr(bt.LOCAL, "sheet_view", False)
    bt.LOCAL.sheet_view = bool(view and callable(getattr(_REQUEST, "scope", None)))
    def _last_good_sheet(now):
        if not (view and on and getattr(srv, "tab_last_good_on", lambda: False)()):
            return None
        rg = getattr(srv, "_RG", None)
        res = getattr(srv, "_RESULTS", None)
        if rg is None or res is None:
            return None
        import smoke_ns
        prefix = smoke_ns.shared_key(("ws_market_sheet",))
        best = None
        with rg:
            for k, v in res.items():
                if (isinstance(k, tuple) and k[:len(prefix)] == prefix
                        and len(v) >= 4 and v[1] == 200 and isinstance(v[2], bytes)
                        and now < v[3]):
                    if best is None or v[0] > best[0]:
                        best = v
        return (200, best[2]) if best is not None else None

    try:
        try:
            reply = srv.shared(("ws_market_sheet",) + live + source, compute, ttl=TTL, **quick)
        except Exception:
            fb = _last_good_sheet(time.time())
            if fb is not None:
                return fb
            raise
        if (reply and reply[0] == 503
                and reply[1] not in (b'{"error":"sheet_revised"}',)):
            fb = _last_good_sheet(time.time())
            if fb is not None:
                return fb
        return reply
    finally:
        bt.LOCAL.sheet_view = prior


MEMBER_HIDDEN = ("flagged", "excluded", "excluded_lines", "lag")


def _member_book(book):
    from gradecore import book_rules
    return bool(book) and book not in NOT_FOR_US and book_rules.base_book(book) not in NOT_FOR_US


def _member_from(text):
    """A row's "Other books (A, B, C)" for a member: a book US members cannot use is not named (2026-11-30: members never see
    NOT_FOR_US books anywhere); its price still counts in its family's fair chance, so the dropped names are counted instead.
    Display only: p_cal, the families and every number are unchanged."""
    if not isinstance(text, str) or not text.startswith("Other books (") or not text.endswith(")"):
        return text
    hidden = {_label(b) for b in NOT_FOR_US}
    names = text[len("Other books ("):-1].split(", ")
    kept = [n for n in names if n not in hidden]
    if len(kept) == len(names):
        return text
    more = len(names) - len(kept)
    return "Other books (" + ", ".join(kept) + (" and " if kept else "") + ("1 more" if more == 1 else f"{more} more") + ")"


class _FreshSheet(dict):
    """Unshared, already parsed input that for_member may consume in place."""


def for_member(body, allowed, owner=False, name_books=False):
    """The shared build cut to the sports this member sees (a dict), with the book list cut to those sports.
    A member who is not the owner gets sportsbook and prediction-market price rows (a pick'em multiplier is not a single bet), clean
    both-sides pairs only, no flagged pair or its margin, no exclusion counts and no formula strings. The owner keeps everything.
    name_books: the member cut, but a fair chance's "Other books (...)" keeps every book's name (the owner's slip dialog,
    workspace_api.get_market_slips: the rows a slip may use stay the member cut; only that one display string is the owner's)."""
    doc = body if isinstance(body, _FreshSheet) else json.loads(body)
    doc["sports"] = {s: d for s, d in doc["sports"].items() if allowed.get(s)}
    doc["owner"] = bool(owner)
    if not owner:
        for d in doc["sports"].values():
            bet = lambda r: r.get("kind") in ("sportsbook", "prediction") and _member_book(r.get("book"))
            d["ev"] = [r for r in d.get("ev", []) if bet(r)]
            d["ev_model"] = [r for r in d.get("ev_model", []) if bet(r)]
            d["closest"] = [r for r in d.get("closest", []) if bet(r)]
            for r in d["ev"] + d["closest"] + d["ev_model"]:
                r.pop("p_source", None)
                if "chance_from" in r and not name_books:
                    r["chance_from"] = _member_from(r["chance_from"])
            d["arbitrage"] = [r for r in d.get("arbitrage", []) if all(l.get("kind") == "sportsbook" and not l.get("flags")
                                                                       and _member_book(l.get("book")) for l in r.get("legs", []))]
            d["closest_pairs"] = [r for r in d.get("closest_pairs", []) if all(_member_book(l.get("book")) for l in r.get("legs", []))]
            # 2026-11-30 (no unsure labels): a book whose settlement rules were not read is never listed to a member, nor one a
            # US member cannot use; the owner keeps both, labelled
            d["comparisons"] = [r for r in d.get("comparisons", []) if r.get("rules_confirmed") and _member_book(r.get("book"))]
            for x in d.get("priced_by") or ():
                x["books"] = [b for b in x.get("books") or () if _member_book(b.get("id"))]
            d["arb_books"] = [b for b in d.get("arb_books") or () if _member_book(b.get("id"))]
            for k in MEMBER_HIDDEN:
                d.pop(k, None)
        doc["method"] = {k: v for k, v in (doc.get("method") or {}).items() if k not in ("ev", "p_cal", "arbitrage")}
    doc["books"] = _books(doc["sports"].values(), flagged=owner)
    return doc


_CUT = {}                            # current -> (raw bytes, all sports, responses by access, quote deadline)
_CUT_LOCK = threading.Lock()
_CUT_LOADING = None
CUT_MAX_BYTES = 16_000_000            # current source plus every serialized member response outside srv.shared


class CutBusy(Exception):
    """The member view could not be made within the web memory budget."""


class CutExpired(Exception):
    """A positive quote closed before delivery. This is not an admission failure."""


def _cut_key(sports, allowed, owner):
    return tuple(s for s in sports if allowed.get(s)), bool(owner)


def _flight_access(allowed, owner):
    # Oversized responses have no persistent cache key or parsed sports list.
    return frozenset(s for s, enabled in allowed.items() if enabled), bool(owner)


def _cut_hit(body, allowed, owner):
    current = _CUT.get("current")
    if current is None or current[0] is not body:
        return None
    _, sports, cuts, until = current
    if time.time() >= until:
        raise CutExpired
    return cuts.get(_cut_key(sports, allowed, owner))


def revised_cut(srv, requested, allowed, owner):
    """One nonblocking check after sheet_revised. Never read a provider,
    initiate another build, parse the raw sheet or return an older view."""
    import smoke_ns
    import workspace_live_prices as live

    def current_key():
        prices = _posted_prices(srv) if live._enabled() else ()
        suffix = (prices,) if any(prices) else ()
        return smoke_ns.shared_key(("ws_market_sheet",) + suffix + _published())

    try:
        current = _CUT.get("current")
        if not current:
            return None
        raw, sports, cuts, until = current
        out = cuts.get(_cut_key(sports, allowed, owner))
        if not isinstance(out, bytes) or not out or not isinstance(raw, bytes) or not raw:
            return None
        key = current_key()
        if not srv._RG.acquire(False):
            return None
        try:
            hit = srv._RESULTS.get(key)
            if (not hit or hit[1] != 200 or hit[2] is not raw or key in srv._INFLIGHT
                    or ("!fail", key) in srv._RESULTS):
                return None
        finally:
            srv._RG.release()
        if (key == current_key() and current is _CUT.get("current")
                and requested <= hit[0] <= time.time() < min(hit[0] + TTL, hit[3], until)):
            return out
    except (AttributeError, TypeError, KeyError, IndexError, ValueError):
        return None


def member_bytes(body, allowed, owner=False, *, preparing=False):
    """Serialize each member view once. A membership change in an unrelated
    sport cannot change this sheet. Always take the sports from the actual
    payload so a newly supported sport gets its own permission check.
    """
    global _CUT_LOADING
    import background_turn
    import membudget

    allowed = allowed or {}
    while True:
        hit = _cut_hit(body, allowed, owner)
        if hit is not None:
            return hit
        with _CUT_LOCK:
            flight = _CUT_LOADING
            if flight is None:
                hit = _cut_hit(body, allowed, owner)
                if hit is not None:
                    return hit
                flight = _CUT_LOADING = threading.Event()
                break
        if preparing:   # never wait behind a second cut with the sheet permit in hand
            return None
        if not flight.wait(5):
            background_turn.cold_failure("cut", "wait_timeouts")
            raise CutBusy
        if getattr(flight, "busy", False):
            background_turn.cold_failure("cut", "joined_503", admission=True)
            raise CutBusy
        reply = getattr(flight, "oversized", None)
        if reply and reply[0] is body and reply[1] == _flight_access(allowed, owner):
            if time.time() >= reply[3]:
                raise CutExpired
            return reply[2]
        # Don't retain another caller's sheet while joining a different flight.
        flight = reply = None
    try:
        # A first cut rechecks actual headroom inside the current turn.
        # A later reader of another scope gets a separate full admission.
        reserve = max(16, math.ceil(len(body) * (membudget.PY_OVER_JSON + 4) / 1e6))
        with background_turn.allocation(reserve, kind="cut") as admitted:
            if not admitted:
                if preparing:
                    return None
                flight.busy = True
                background_turn.cold_failure("cut", "leader_503", admission=True)
                raise CutBusy
            # The bytes and their access key must use the same grant snapshot.
            grants = dict(allowed)
            result, until = _new_cut(body, grants, owner)
            if len(body) + len(result) > CUT_MAX_BYTES:
                # The event belongs only to callers already waiting. It is
                # detached below before wake-up, never saved in the cache.
                flight.oversized = body, _flight_access(grants, owner), result, until
            return result
    finally:
        with _CUT_LOCK:
            _CUT_LOADING = None
            flight.set()


def _new_cut(body, allowed, owner):
    """Called by the single admitted leader. No lock held during allocation."""
    current = _CUT.get("current")
    source = body
    if current is None or current[0] is not body:
        # Retire every prior cut, including infrequently used owner views.
        # Decode only once and never cache the mutable parsed document.
        _CUT.clear()
        current = None
        source = _FreshSheet(json.loads(body))
        # A slip or background job may have built this sheet. Read its own
        # clocks once, before for_member filters the parsed document in place.
        started = time.time()
        lifetime = _lifetime(source, TTL + VIEW_STALE)
        if lifetime <= .001:
            raise CutExpired
        until = started + lifetime
        sports, cuts = tuple(source["sports"]), {}
    else:
        _, sports, cuts, until = current
    key = _cut_key(sports, allowed, owner)
    out = json.dumps(for_member(source, allowed, owner), default=str, separators=(",", ":")).encode()
    if time.time() >= until:
        raise CutExpired
    required = len(body) + len(out)
    if required <= CUT_MAX_BYTES:
        used = required + sum(map(len, cuts.values()))
        while cuts and (len(cuts) >= 64 or used > CUT_MAX_BYTES):
            used -= len(cuts.pop(next(iter(cuts))))
        cuts[key] = out
        _CUT["current"] = (body, sports, cuts, until)
    return out, until
