"""Slip Studio leg selection sq-1: which legs a generated slip uses, and what the slip adder says about a leg. Pure functions, no I/O.

Why (owner 2026-11-04, "it's wonky ... not just random props"): the on-page generator (web/upgrade.js generateBatch, until sq-1)
kept only props whose published chance sat inside a target window (default 60% +/- 5, so every prop above 65% was dropped),
paired each anchor with the least-used players sorted by closeness to the anchor's chance, and treated NBA/NFL research letters
like CS2 live grades. Inside the window the published chance does not separate on settled CS2 results (P1: 55-60% won 52.3%,
60-65% won 48.5%), so the slips were close to a random draw from the window.

sq-1, in plain words:
  1. Pool. Only PrizePicks / Underdog lines that are open now: the platform feed reads ok, the start is at least LEAD_S away, the
     row is not held, Grader's side is offered, the chance is a number. CS2 needs a live letter (A+ to B) with a stake, or a 0U
     stake that only the same-match exposure cap took away. LoL needs the model's letter (A+ to B; LoL letters carry 0 units).
     NBA / NFL letters (A to C, released by the owner 2026-11-08, ct-1b) have no settled band yet: research_ok=True lets them in
     (the hub always passes it since 2026-11-12) and they rank at RESEARCH_WEIGHT; research_ok=False keeps the frozen research
     scripts reproducible. A held or contained
     prop is never a leg (a letter held by letter_containment lc-1: "contained", no rating). A degenerate chance
     (DEGENERATE_P or more, or a projection near zero against the line) is never a leg.
  2. Rank. Each leg's chance to hit is what its band has won on settled results: the band is sport x stat x side x chance band
     (BANDS). The band's settled hit rate is shrunk by PRIOR_K picks toward its stat's settled line at the leg's chance (least
     squares of hit on printed chance per sport x stat, itself shrunk by LINE_K picks toward "the published chance is right"). So a
     stat whose chances separate on settled results (LoL kills) keeps its order, and one whose chances do not (CS2 above 55%: P1
     slope near zero) ranks by the bands that actually held up. research/slip_quality_2026_11_04/variants.py compares this rule
     with the published chance and two earlier drafts. CS2 bands come from the P1 export (standard board lines, pushes excluded),
     LoL bands from the LoL worker's settled pre-match forecasts on offered sides; nothing settled = the published chance. Research
     estimates have no settled record: their distance from 50% counts RESEARCH_WEIGHT. The published chance shown never changes.
  3. Build. A slip maximises the chance all its legs hit: the product of the ranked chances, with legs from different matches
     treated as independent. A push is not a win: a whole-number line's push chance is taken off. Hard rules inside a slip: one
     leg per player (so no conflicting sides), one leg per match unless the member allows same-match legs on a platform that
     publishes them (Underdog) - then the slip says the legs share a match and no all-hit chance is given - the platform's entry
     rules (workspace_rules.entry_status: two teams, sizes, one platform, mixed sports only where published), 2-6 picks.
  4. Batch. Slips are built one after another. No repeat props: a prop (player x match x stat x period, every line and side) is
     used once in the batch. Repeats allowed: a prop or player already used costs REUSE_PENALTY per use, so the batch still spreads
     out; the same slip is never built twice. Each slip carries one line saying why these legs.
  5. Adder. advise() answers for a member's own slip: conflicts and same-player / same-match facts per leg, the leg's band record,
     and the best replacement (same platform, fits the other legs) when a leg is not in the pool or a pool leg ranks clearly higher.
     Nothing is dropped or reordered: a replacement is only ever applied by the member, in place.

Search: exact branch-and-bound per slip over the best POOL_CAP legs (NODE_LIMIT nodes, reported when reached). Payout: Underdog's
published table when every pick is a 1.0x pick; PrizePicks' verified help-center table (owner 2026-11-05) on standard lines.
EV is never computed here (workspace_rules.
ev_status decides it, only with a verified payout and validated chances)."""
import dota_funding
import units_all
import math
from datetime import datetime, timezone

import workspace_rules as rules
import autobuild_entry

VERSION = "sq-1"
PLATFORMS = ("prizepicks", "underdog")
ENTRY_TYPES = {"prizepicks": ("power", "flex"), "underdog": ("standard", "flex")}
SPORTS = ("cs2", "lol", "nba", "nfl", "soccer", "tennis", "dota")
# soccer / tennis (owner 2026-11-26 "add soccer & tennis to the auto builder"): new 0U models, ranked like NBA / NFL - each sport's
# settled chance band from its own forecast reviews (sports/expansion_settle.record), shrunk toward the research weight
EXPANSION_SPORTS = ("soccer", "tennis")
RESEARCH_SPORTS = ("nba", "nfl") + EXPANSION_SPORTS
# gen-1 (owner 2026-12-23 "add every sport to slip generator"): the sports that joined the board later. SPORTS stays the released list; these
# are read only while SCOUT_GEN_ALL_SPORTS is on and only from rows gen_sports.py prepared (the board's own grade, chance and stake).
NEWER_SPORTS = ("wnba", "cbb", "cfb", "mlb", "nhl", "valorant", "cod")
SPORT_LABEL = {"cs2": "CS2", "lol": "LoL", "nba": "NBA", "nfl": "NFL", "soccer": "Soccer", "tennis": "Tennis", "dota": "Dota 2",
               "wnba": "WNBA", "cbb": "CBB", "cfb": "CFB", "mlb": "MLB", "nhl": "NHL", "valorant": "Valorant", "cod": "CoD"}
NEWER_GRADES = ("A+", "A", "A-", "B+", "B")        # as the board prints them, the payout counted
CS2_GRADES = ("A+", "A", "A-", "B+", "B")          # B- left out, as the studio and batch builders (no evidence it belongs in slips)
LOL_GRADES = ("A+", "A", "A-", "B+", "B")
EXPANSION_GRADES = ("A+", "A", "A-", "B+", "B")    # gradecore.policy letters; a "Lean" is not a quality leg
DOTA_GRADES = ("A+", "A", "A-", "B+", "B")         # dota-grades-on-1211: the shared gradecore.policy letters, as LoL; a Lean is not a leg
RESEARCH_GRADES = ("A", "B", "C")                   # a research "Lean" is not a quality leg
# SLIP_DROP_C: no C letters from NBA / NFL. Whole slips replayed on past boards with the other parts in place (2 / 3 / 4 / 6 picks together, back per
# 1.00 at the full payout table; chosen on Nov 22 - Dec 4, checked on Dec 5-21): default PrizePicks page 1.37 without C, 0.92 with C, then 1.17
# and 1.18. So it is kept for the earlier dates and shown no gain on the later ones; a C letter still fills a batch that would be empty (pool).
RESEARCH_GRADES_V2 = ("A+", "A", "A-", "B+", "B")
# SLIP_SKIP_MARKETS. Letters in these markets, wins / settled before Dec 5 -> Dec 5-21 2026 (the list was written on Dec 22 from that same record,
# so the split is the only check there is): NFL passing yards 36/72 -> 21/50 (no letters there, so sides at 57%+, split at Nov 29), tennis games played 187/376 -> 107/205, tennis
# first-set games won 228/476 -> 120/246, CS2 Map 1 kills 78/161 -> 29/47 (never a leg today: sel-1), soccer passes 144/252 -> 197/356 (not a coin flip, but
# under the rest of soccer both times). Tennis sets played was on the list until the evening of Dec 22: its letters won 117/184 -> 73/131, and
# Underdog slips with it back won 96/416 -> 96/480 against 92/416 -> 91/480 without it.
ZERO_SIGNAL_MARKETS = (
    ("nfl", "pass_yds", None),
    ("cs2", "kills", "map1"),
    ("soccer", "passes_attempted", None),
    ("tennis", "games_played", "full_game"),
    ("tennis", "games_won", "set1"),
)
# The books' chance is the row's OWN market_chance (workspace_sports: the books' margin-free chance at this row's exact line, the
# app's own price family left out, prices read within 15 minutes, built in the same board snapshot as the leg). Until 2026-12-22
# evening V2 read the Market edge answer kept for the page instead: empty unless a member had an NBA / NFL board open, matched by
# offer id with no line check, and its edge is a FRACTION (-0.027) that was compared with -3.0, so the rule never fired once.
SHARP_DISAGREE_FAIR_P = 0.47                        # exclude a leg when the books give our side under 47%
# ... and, where earlier AND later settled results both show it, when the books are over 3 points under what the pick needs.
# NBA on PrizePicks (Power 2-pick, 57.7% a pick; whole slips, default page: 61/357 -> 61/354 before Dec 5, 77/470 -> 80/469 after), chosen on 57%+ threes, rebounds and assists before Nov 29 (dropped 374/747, kept
# 1150/2011) and scored after it: dropped 302/606, kept 545/930, +8.8 points (95% interval +4.3 to +13.2, by game). Points were not
# used to choose it: dropped 294/590, kept 336/620. NFL had no book prices before Nov 29 and shows
# no difference on PrizePicks; Underdog changes its payout per pick, so no fixed need exists there: both keep the 47% rule only.
SHARP_NEED = {("nba", "prizepicks"): 0.57735}
SHARP_DISAGREE_PTS = 0.03


# SLIP_QUALITY_V2 is four separate rules, each with its own switch (2026-12-22: one switch for four rules meant a weak one could not be
# taken out alone). A part runs only while SLIP_QUALITY_V2 is on; "0" on Render turns that part off.
V2_PARTS = {"c": "SLIP_DROP_C", "markets": "SLIP_SKIP_MARKETS", "books": "SLIP_BOOK_CHECK", "rank": "SLIP_RANK_C1"}


def gen_all_on():
    """SCOUT_GEN_ALL_SPORTS (default on, read per build; "0" = the released sports only and the member's goblin rule, as before gen-1)."""
    import os
    return os.environ.get("SCOUT_GEN_ALL_SPORTS", "1").strip().lower() not in ("0", "false", "off", "no")


def board_letters_on():
    """SCOUT_GEN_BOARD_LETTERS (default on, read per build; "0" = in the seven released sports only the sport's own live letters, as before gen-2)."""
    import os
    return os.environ.get("SCOUT_GEN_BOARD_LETTERS", "1").strip().lower() not in ("0", "false", "off", "no")


def gen_sports():
    """Every sport Auto-build may read; which of them a member sees is the route's question."""
    return SPORTS + (NEWER_SPORTS if gen_all_on() else ())


def quality_v2_on():
    """SLIP_QUALITY_V2 (default OFF in library, ON for the website: scout_flags; =0 turns all four parts off)."""
    import os
    return os.environ.get("SLIP_QUALITY_V2", "").strip().lower() in ("1", "true", "yes", "on")


def part_on(part):
    """One of V2_PARTS is in force."""
    import os
    return quality_v2_on() and os.environ.get(V2_PARTS[part], "1").strip().lower() not in ("0", "false", "off", "no")


def fill_empty_on():
    """SLIP_FILL_EMPTY (default ON, =0 leaves the build empty): a build with no slip may use pool's reserve legs."""
    import os
    return os.environ.get("SLIP_FILL_EMPTY", "1").strip().lower() not in ("0", "false", "off", "no")


def letters_on():
    """SCOUT_AB_LETTERS_0101 (default on, read per build; exactly "0" = the rule of Dec 28 - 31). Auto-build builds from the letters the
    board shows: a standard line whose offered side has a B or better is a leg whether or not a stake above 0 is printed. The offered-price
    rules that came in on Dec 26 - 28 (offer_sizing.for_selection, the supported-rank test, the 50% books floor, the base payout screen of
    autobuild_entry) are not applied to the pool, its final check or its slips. Every hold stays: see price_zero and stake_denied. No board,
    card, grade, chance or printed stake reads this switch."""
    import os
    return os.environ.get("SCOUT_AB_LETTERS_0101", "1").strip() != "0"


def priced(letters=False):
    """The offered-price selection rules apply here. letters=True is passed by Auto-build alone (its pool, its final check, its slips):
    there the letters rule, when on, sets them aside. The board (grade_every), Prop of the Day, a member's own pick, community slips and
    every other caller never pass it and read today's pricing whatever SCOUT_AB_LETTERS_0101 says (tests/test_ab_letters_scope_0101.py)."""
    import offer_sizing
    return offer_sizing.selection_enabled() and not (letters and letters_on())


# the no_stake reasons the offered-price check alone writes on a line whose model forecast and letter stand
PRICE_ZERO = ("price_pending", "entry_price", "model_hold")
ALLOCATED_ZERO = "The model allocated 0U to this line."      # the very words offer_sizing._apply writes for a plain model 0U (pinned by a test)
_HELD_KEYS = ("hold", "std", "letter_held", "chance_withheld", "source_hold", "reliability", "uncalibrated", "unavailable",
              "side_unavailable", "shadow", "hltv_retry", "pb")


def price_zero(sc):
    """The board prints 0U on this line only because of the offered-price check (offer_sizing): its letter rests on the sport's own
    forecast and nothing holds it. True only with the letters rule on. Never true for a hold, a withheld chance, a contained letter, a
    research or comparison estimate (ap), a line with no forecast behind its letter (grade_only, unmatched_forecast, missing_history,
    pair_research), a CS2 zero (model_zero, cs2_history) or a forecast that favors the other side. Asked by Auto-build only (the callers
    that pass letters=True): no board row, Prop of the Day or member's own pick reads it."""
    if not letters_on() or not isinstance(sc, dict):
        return False
    import offer_sizing
    reason, z = sc.get("no_stake"), sc.get("sizing")
    if (reason not in PRICE_ZERO or not isinstance(z, dict) or z.get("version") != offer_sizing.VERSION or z.get("reason") != reason
            or z.get("side") != sc.get("side") or sc.get("ap") or sc.get("pe") is False or any(sc.get(k) for k in _HELD_KEYS)
            or (sc.get("offer_fact") or {}).get("actionable") is False):
        return False
    text = sc.get("stake_reason")
    if not isinstance(text, str):
        return False
    text = text.removesuffix("Stake 0U.").strip()
    if reason == "model_hold":                      # the same reason is written for a held offer and for the other side: only the plain 0U passes
        return text == ALLOCATED_ZERO
    if reason == "price_pending":
        return text == offer_sizing.PRICE_PENDING
    return " needs " in text or " does not clear " in text      # entry_price: the sentence made from this offer's own price


def research_grades():
    """The NBA / NFL letters a leg may have."""
    return RESEARCH_GRADES_V2 if part_on("c") else RESEARCH_GRADES


def _is_zero_signal(sport, stat, period):
    s, st, pr = str(sport or "").lower(), str(stat or "").lower(), str(period or "").lower()
    for zs, zst, zpr in ZERO_SIGNAL_MARKETS:
        if s == zs and st == zst and (zpr is None or pr == zpr):
            return True
    return False


def book_floor(sport, book, line_type="standard", *, letters=False):
    """The lowest books' chance a leg of this sport and app may have. letters: see priced()."""
    import offer_sizing
    need = SHARP_NEED.get((sport, book)) if (line_type or "standard") == "standard" else None
    floor = 0.5 if priced(letters) else SHARP_DISAGREE_FAIR_P
    return max(floor, need - SHARP_DISAGREE_PTS) if need else floor


def book_disagrees(rec, relaxed=False, *, letters=False):
    """The exact line's market favors the other side or misses a stricter floor.
    Only legacy builds relax this check to fill a short batch."""
    side = (rec.get("scout") or {}).get("side")
    mc = rec.get("market_chance") or {}
    p, other = mc.get("p_" + str(side)), mc.get("p_under" if side == "over" else "p_over")
    if not all(_num(x) and 0 < x < 1 for x in (p, other)) or p + other > 1.001:
        return False
    # a whole-number line carries the push in what is left of 1 (0.4648 / 0.3815 = 54.9% of decided results): a push is returned
    import offer_sizing
    if relaxed and not priced(letters):
        return p / (p + other) < SHARP_DISAGREE_FAIR_P
    return p / (p + other) < book_floor(rec.get("sport"), (rec.get("offer") or {}).get("platform"), (rec.get("market") or {}).get("line_type"),
                                        letters=letters)


def page_rules():
    """The rules in force that a page needs so it never offers "Build around this" on a pick the server then refuses; None with V2 off."""
    if not quality_v2_on():
        return None
    books = part_on("books")
    return {"research_grades": list(research_grades()), "skip": [list(z) for z in ZERO_SIGNAL_MARKETS] if part_on("markets") else [],
            "book_floor": book_floor(None, None, letters=True) if books else 0,       # Auto-build's own cut ("Build around this")
            "book_floors": {f"{s}|{b}": round(book_floor(s, b, letters=True), 5) for s, b in SHARP_NEED} if books else {}}


# Stake gate per sport, explicit (audit 2026-11-28; behaviour unchanged). A leg needs its sport's published letter (the GRADES lists
# above) and, where the sport publishes stakes, a stake:
#   cs2   "staked": units > 0, or a 0U whose only reason is the same-match exposure cap (the line itself is staked). A 0U from the
#         grader's own gates (FORM FIGHT, stand-in, under 5 maps) is not a leg.
#   lol / nba / nfl / soccer / tennis  "letter": every letter of these sports is published at 0U by the owner's decisions (LoL
#         letters carry 0 units; ct-1b NBA / NFL "stakes remain 0"; EXPANSION_GRADES.md decision 3), so the letter is the gate.
# Changing a sport's rule (e.g. the LoL worker's own "no slip at 0U") is an owner decision, not made here.
STAKE_RULE = {"cs2": "staked", "lol": "letter", "nba": "letter", "nfl": "letter", "soccer": "letter", "tennis": "letter", "dota": "letter"}
BANDS = ((0.50, 0.55), (0.55, 0.60), (0.60, 0.65), (0.65, 0.70), (0.70, 0.80), (0.80, 1.0001))
PRIOR_K = 150                                       # settled picks of shrinkage of a band toward its stat's line
LINE_K = 300                                        # settled picks of shrinkage of a stat's line toward "the published chance is right"
RESEARCH_WEIGHT = 0.5
DEGENERATE_P = 0.95
NEAR_ZERO_PROJ = 0.10                               # projection under 10% of the line: a near-zero projection, never a leg
LEAD_S = 120                                        # a line that starts within 2 minutes is not offered for a new slip
MIN_PICKS, MAX_PICKS, MAX_SLIPS = 2, 6, 12
POOL_CAP = 60
MIXED_RESERVE = 8          # mix=mixed: each sport keeps at least its best 8 legs in the search pool (SR-1)
MATCH_RESERVE = 8          # audit-1215 #69 (SCOUT_AUDIT1215_POOLMATCH=1): each match left out of a too-narrow pool adds its best 8 legs
NODE_LIMIT = 20000
RETRY_NODES = NODE_LIMIT        # "No repeat props" batch that came up short: the extra search for a larger batch, in all
REUSE_PENALTY = 0.35                                # log-chance per earlier use of the same prop or player (repeats allowed)
REPLACE_GAIN = 0.02                                 # a replacement is suggested when it ranks this much higher
STAT_WORD = {"hs": "HS", "kills": "Kills", "assists": "Assists", "deaths": "Deaths"}


# ---------------------------------------------------------------------------------------------------------------- calibration

def band_index(p):
    for i, (lo, hi) in enumerate(BANDS):
        if lo <= p < hi:
            return i
    return None


def band_label(i):
    lo, hi = BANDS[i]
    return f"{round(lo * 100)}–{min(100, round(hi * 100))}%"


def units_from_p1(export):
    """CS2 settled units from the stored P1 export: the favoured side at its printed chance, hit or not (pushes are already out)."""
    out = []
    for r in (export or {}).get("rows") or []:
        p, y = r.get("p"), r.get("over")
        if not isinstance(p, (int, float)) or isinstance(p, bool) or y not in (0, 1) or not 0 < p < 1:
            continue
        over = p >= 0.5
        period = {"1": "map1", "12": "maps12", "123": "maps13"}.get(str(r.get("scope")))
        out.append({"sport": "cs2", "stat": r.get("prop"), "side": "over" if over else "under", "printed": max(p, 1 - p),
                    **({"period": period} if period else {}),
                    "hit": int(y if over else 1 - y), "match": r.get("match"), "start": r.get("start")})
    return out


def units_from_lol(rows):
    """LoL settled units: rows of {stat, p_over, p_under, model_side, sid, over_hit, series_start} (graded, side offered)."""
    out = []
    for r in rows or []:
        po, pu, side, y = r.get("p_over"), r.get("p_under"), r.get("model_side"), r.get("over_hit")
        if side not in ("over", "under") or y not in (0, 1) or not isinstance(po, (int, float)) or not isinstance(pu, (int, float)):
            continue
        printed = po if side == "over" else pu
        if not 0.5 <= printed < 1:
            continue
        out.append({"sport": "lol", "stat": r.get("stat"), "side": side, "printed": printed,
                    "hit": int(y if side == "over" else 1 - y), "match": r.get("sid"), "start": r.get("series_start")})
    return out


def _cell(us):
    n = len(us)
    return {"n": n, "matches": len({u["match"] for u in us}), "printed": sum(u["printed"] for u in us) / n,
            "observed": sum(u["hit"] for u in us) / n} if n else None


def _line(us, k_line):
    """Settled hit against the printed chance for one sport x stat: least squares hit = a + b x (printed - 0.5), shrunk toward
    a = 0.5, b = 1 (the published chance is right) by k_line picks. A stat whose chances do not separate gets a flat line."""
    n = len(us)
    xs = [u["printed"] - 0.5 for u in us]
    ys = [u["hit"] for u in us]
    mx, my = sum(xs) / n, sum(ys) / n
    vx = sum((x - mx) ** 2 for x in xs)
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / vx if vx > 1e-12 else 1.0
    a = my - b * mx
    w = n / (n + k_line)
    return {"n": n, "matches": len({u["match"] for u in us}), "a": w * a + (1 - w) * 0.5, "b": w * b + (1 - w) * 1.0}


def calibration_table(units, k=PRIOR_K, k_line=LINE_K):
    """The settled record sq-1 ranks by: {cells: {sport|stat|side|band: {n, matches, printed, observed}}, lines: {sport|stat: line}}."""
    # P1 carries several map scopes. Keep the legacy table for raw replays,
    # but never let a different map count determine a live leg's rating.
    periods = {}
    for u in units or ():
        if u["sport"] == "cs2" and u.get("period"):
            periods.setdefault(u["period"], []).append(u)
    table = _band_table(units, k, k_line)
    if periods:
        table["cs2_periods"] = {p: _band_table(rows, k, k_line) for p, rows in periods.items()}
    return table


def _band_table(units, k, k_line):
    groups, stats = {}, {}
    for u in units or ():
        i = band_index(u["printed"])
        if i is None or u.get("stat") is None:
            continue
        groups.setdefault((u["sport"], u["stat"], u["side"], i), []).append(u)
        stats.setdefault((u["sport"], u["stat"]), []).append(u)
    cells = {f"{s}|{st}|{sd}|{i}": _cell(us) for (s, st, sd, i), us in groups.items()}
    lines = {f"{s}|{st}": _line(us, k_line) for (s, st), us in stats.items()}
    return {"version": VERSION, "k": k, "k_line": k_line, "cells": cells, "lines": lines, "sports": sorted({u["sport"] for u in units or ()})}


SPORT_BANDS = ((0.50, 0.55, "50-55%"), (0.55, 0.60, "55-60%"), (0.60, 0.65, "60-65%"), (0.65, 1.0001, "65%+"))


def sport_bands_from_results(doc):
    """{lo, hi, name, n, observed, printed} per chance band of one NBA / NFL league, from the sports Results file the hub's Record shows
    (workspace_sports.results: saved forward forecasts with a lean, each scored at its own line). Pushes are out of n."""
    out = []
    by = {b.get("name"): b for b in ((doc or {}).get("groups") or {}).get("chance") or []}
    for lo, hi, name in SPORT_BANDS:
        b = by.get(name) or {}
        w, l = b.get("wins") or 0, b.get("losses") or 0
        if w + l:
            out.append({"lo": lo, "hi": hi, "name": name, "n": w + l, "observed": w / (w + l), "printed": b.get("printed")})
    return out


def ranked_chance(sport, stat, side, p, p_push, research, table, *, exact_anchor=None):
    """(chance to hit used for ranking, band record or None). p is the published unconditional chance of the side.
    The band's settled hit rate, shrunk by k picks toward its stat's line at this chance; no record at all = the published chance.
    NBA / NFL (sb-1, 2026-11-17): the league's settled chance band from the sports Results file, shrunk by k picks toward the
    research weight; before sb-1 every NFL leg stated 77-92% ranked 64-71% and took every slot of the default batch, while the
    NFL 65%+ band had won 54.6% of 575 settled (NBA 58.7% of 1,003)."""
    push = p_push if isinstance(p_push, (int, float)) and 0 <= p_push < 1 else 0.0
    if research:
        base = 0.5 + (p - 0.5) * RESEARCH_WEIGHT
        bands = ((table or {}).get("sport_bands") or {}).get(sport) or []
        cell = next((b for b in bands if b["lo"] <= p < b["hi"]), None)
        if not cell:
            return base, None
        k = (table or {}).get("k") or PRIOR_K
        q = min(0.99, max(0.01, (cell["n"] * cell["observed"] + k * base) / (cell["n"] + k)))
        return q, {"band": cell["name"], "stat": "all", "side": "all", "n": cell["n"], "matches": None,
                   "printed": round(cell["printed"], 4) if isinstance(cell.get("printed"), (int, float)) else None,
                   "observed": round(cell["observed"], 4), "sport_band": True}
    cond = p / (1 - push) if push else p
    i = band_index(cond)
    t = table or {}
    line = (t.get("lines") or {}).get(f"{sport}|{stat}")
    cell = (t.get("cells") or {}).get(f"{sport}|{stat}|{side}|{i}") if i is not None else None
    base = line["a"] + line["b"] * (cond - 0.5) if line and exact_anchor is None else cond
    # Raw probability defines the training bucket. For a scoped CS2
    # selection use its own published forecast as prior, never the trend
    # across both sides. No matching cell means no adjustment at all.
    if exact_anchor is not None:
        base = exact_anchor
        if not cell:
            return base * (1 - push), None
    if not cell:
        return min(0.99, max(0.01, base)) * (1 - push), None
    q = (cell["n"] * cell["observed"] + t["k"] * base) / (cell["n"] + t["k"])
    q = min(0.99, max(0.01, q))
    rec = {"band": band_label(i), "stat": stat, "side": side, "n": cell["n"], "matches": cell["matches"],
           "printed": round(cell["printed"], 4), "observed": round(cell["observed"], 4)}
    return q * (1 - push), rec


def band_text(rec, sport, line_type="standard"):
    """What the band has won so far, for the admin's slip audit only: no member page and no member answer carries a win rate (Dec 24, 2026)."""
    if not rec or not rec.get("n"):
        return "No settled record for this band yet"
    if rec.get("matched"):
        games = rec["matches"]
        return (f"{rec['label']} {rec['side'].title()} · {rec['band']} · "
                f"won {rec['observed'] * 100:.1f}% with equal weight per game "
                f"({rec['n']} settled across {games} {'games' if games != 1 else 'game'})")
    if rec.get("sport_band"):
        return f"{SPORT_LABEL.get(sport, sport)} picks stated {rec['band']}: won {rec['observed'] * 100:.1f}% of {rec['n']} settled"
    alt = " (standard lines)" if sport == "cs2" and line_type in ("goblin", "demon") else ""
    return (f"{SPORT_LABEL.get(sport, sport)} {STAT_WORD.get(rec['stat'], rec['stat'])} {rec['side'].title()} {rec['band']}{alt}: "
            f"won {rec['observed'] * 100:.1f}% of {rec['n']} settled")


# ---------------------------------------------------------------------------------------------------------------- pool

def _ts(s):
    if not s:
        return None
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def prop_key(rec):
    return (rec["sport"], str(rec["event"]["id"]), rec["player"]["key"], rec["market"]["stat"], rec["market"]["period"])


def leg_key(book, row_id, side):
    return f"{book}|{row_id}|{side}"


def slip_team(rec):
    """The player's team; a tennis player is their own side of the match (the tennis feeds give no team)."""
    p = rec.get("player") or {}
    if rec.get("sport") == "tennis":
        return p.get("team") or p.get("feed_name") or p.get("name") or p.get("key") or ""
    return p.get("team") or ""


def source_holds_on():
    import os
    return os.environ.get("SCOUT_GEN_SOURCE_HOLDS", "1").strip().lower() not in ("0", "false", "off", "no")


def stake_denied(rec, *, letters=False):
    """An explicit veto survives a stale positive display or an old pool approval.

    A native zero or closed letter alone can still have an independent board stake.
    Only a copy already admitted on that basis must prove positive board units.
    """
    sc = rec.get("scout") or {}
    reason = sc.get("no_stake")
    return (reason in ("cs2_history", "missing_history", "pair_research", "unmatched_forecast", "model_zero",
                       "no_edge", "push_basis")
            or sc.get("pe") is False or bool(sc.get("pb"))
            or dota_funding.missing(rec)
            # Native soccer/tennis ga-1 opens the letter only. An independent
            # price cannot remove an evidence hold, even on an old pool copy.
            or (rec.get("sport") in EXPANSION_SPORTS and sc.get("ga") == "ga-1" and not sc.get("ap"))
            or (reason == "grade_only" and rec.get("gen_board") is True)
            or bool(reason and sc.get("sizing") and not (letters and price_zero(sc)))
            or (rec.get("gen_board") is True and not units_all.positive(sc.get("units")) and not (letters and price_zero(sc))))


def source_exclusion(rec, x=None, *, letters=False):
    """Auto-build only. Consult the native record before a board read can replace it,
    and the displayed estimate afterwards. Closed letters alone remain eligible."""
    if x and (x.get("pe") is False or x.get("pb") or x.get("no_stake") in ("no_edge", "push_basis", "model_zero")):
        return "no_stake"
    if source_holds_on() and (why := _source_hold(rec, x)):
        return why
    return "no_stake" if stake_denied(rec, letters=letters) else None


def _source_hold(rec, x):
    sc, x = rec.get("scout") or {}, x or {}
    fact, hold = sc.get("offer_fact") or {}, sc.get("hold")
    hold = hold if isinstance(hold, dict) else {}
    if fact.get("actionable") is False:
        return "side"
    # cw-1204b marks every held NBA/NFL row, including a closed letter.
    # cw-1204 instead identifies an extreme estimate even behind a gate.
    gate_only = (rec.get("sport") in ("nba", "nfl") and x.get("gen_hold") == "gate"
                 and x.get("gen_wh") == "cw-1204b")
    if (sc.get("reliability") or sc.get("source_hold")
            or (not gate_only and (sc.get("chance_withheld") or fact.get("chance_withheld")
                                   or x.get("wh") or x.get("gen_wh") == "cw-1204"))):
        return "held"
    # Primary sports keep the unaltered q.x.b in their private index. Shared
    # records and older snapshots carry the corresponding published short label.
    code = str(x.get("gen_hold") or x.get("av") or hold.get("code") or hold.get("b") or "")
    if (code.startswith(("role_", "ratio_", "av_"))
            or code in ("small_low", "unsupported", "certain", "books_disagree", "starter_change", "ruled_out")
            or hold.get("short") in ("Projection far below line", "Projection far above line", "Outside tested range",
                                     "Forecast out of range", "Books disagree", "Starting lineup changed", "Ruled out",
                                     "Injured reserve", "Suspended", "Inactive", "Low initial estimate",
                                     "High initial estimate", "One-sided forecast")):
        return "held"
    # rg-1203 boundaries. Compare the projection on the shown grade, including
    # a book-only listing with no original model estimate.
    line, mu = (rec.get("offer") or {}).get("line"), sc.get("projection")
    if sc.get("ga") and sc.get("ap") and _num(line) and line >= 1 and _num(mu) and (mu < .5 * line or mu > 2 * line):
        return "degenerate"
    return None


def _leg_epoch(raw):
    """A supplied bad clock closes the leg. Legacy naive ISO timestamps are UTC."""
    try:
        if type(raw) in (int, float):
            t = raw
        else:
            stamp = _ts(raw) if isinstance(raw, str) else None
            if stamp is None:
                return 0
            t = stamp.timestamp()
        return t if 0 < t < 253402300800 else 0
    except (OverflowError, OSError, ValueError):
        return 0


def _event_clock(event):
    """Keep the earlier of kickoff and lock for both admission and later pool reads."""
    start, lock = event.get("start_utc"), event.get("lock_utc")
    if start is None:
        return lock, _leg_epoch(lock)
    at = _leg_epoch(start)
    if lock is not None and lock != start:
        end = _leg_epoch(lock)
        if end <= at:  # On a UTC tie preserve the lock text already carried by saved legs.
            return lock, end
    return start, at


def quote_end(leg):
    """Internal deadline for the exact price and board grant, separate from event lead time."""
    if "quote_until" not in leg:
        return float("inf")
    value = leg["quote_until"]
    return float(value) if type(value) in (float, int) and 0 < value < 253402300800 else 0.0


def _quote_until(rec, at=None):
    """Quote and allocation deadlines are hard stops, without the game's entry lead."""
    sc, offer = rec.get("scout") or {}, rec["offer"]
    end = None
    # Match grade_every._donor_until for the two pick'em apps. Preserve the
    # slip reader's legacy UTC handling and never restart a clock on cache hits.
    if offer.get("seen_at") is not None or "age_s" in offer:
        import offer_sizing
        seen = _leg_epoch(offer.get("seen_at"))
        if not seen or (at is not None and seen > at):
            return 0
        end = offer_sizing.quote_deadline(offer, seen, offer_sizing.quote_window(rec.get("sport")))
        if not end or (at is not None and at >= end):
            return 0
    for raw in (offer.get("expires_at"), rec.get("expires_at"), rec.get("inventory_until"), rec.get("history_until"),
                sc.get("donor_until"), sc.get("exchange_until"), sc.get("alternate_until"),
                sc.get("stake_until")):
        if raw is not None:
            t = _leg_epoch(raw)
            end = min(end, t) if end is not None else t
    return end


def exclusion(rec, now, feeds=None, research_ok=False, relaxed=False, *, letters=False):
    """None when this record is a pool leg, else the reason it is not. feeds: {platform: {"state"}} of the record's sport.
    relaxed: allow reserve grades. Only legacy builds also relax the market floor.
    letters: Auto-build's own call (pool, final check); see priced(). Without it the answer never depends on SCOUT_AB_LETTERS_0101."""
    sport, sc, offer = rec.get("sport"), rec.get("scout") or {}, rec.get("offer") or {}
    book, side = offer.get("platform"), sc.get("side")
    if book not in PLATFORMS:
        return "platform"
    if rec.get("price_ladder_only") or rec.get("sleeper_listing_only"):
        return "no_stake"
    # gen-2: a released sport's line with the letter members see on the board (gen_sports.board_row made this copy and nothing else sets the
    # mark); every rule below that asks for the sport's own letter or stake asks the board's instead, all the others stay
    board = rec.get("gen_board") is True and sport in SPORTS
    newer = board or sport in NEWER_SPORTS and gen_all_on()
    if sport not in SPORTS and not newer:
        return "sport"
    if why := source_exclusion(rec, letters=letters):
        return why
    if sc.get("stake_basis") == "board" and (type(sc.get("stake_until")) not in (int, float)
                                            or now.timestamp() >= _leg_epoch(sc["stake_until"])):
        return "no_stake"
    if rec.get("gen_why"):                          # gen-2: what the board shows for this line is why it stays off (no B or better there)
        return rec["gen_why"]
    if newer and not ((offer.get("over") or {}).get("offered") and (offer.get("under") or {}).get("offered")):
        return "side"                               # first here, so that a sport whose lines are all one-sided can say just that
    if (rec.get("state") or {}).get("kind") != "ok":
        return "held"
    if sc.get("hold") or sc.get("source_hold") or sc.get("reliability") or sc.get("chance_withheld"):
        return "held"
    if sc.get("letter_held"):                       # letter containment lc-1: a held letter has no rating, never a leg
        return "contained"
    if sc.get("ga") and not newer:                  # ga-1 (owner 2026-12-21, letters only): an opened letter is 0U, never a leg
        return "no_stake"
    if feeds is not None and ((feeds or {}).get(book) or {}).get("state") != "ok":
        return "feed"
    ev = rec.get("event") or {}
    at = now.timestamp()
    if (not isinstance(ev, dict) or ev.get("started") or ev.get("locked")
            or ev.get("stale") or ev.get("closed") or ev.get("suspended") or ev.get("disabled")
            or ev.get("cancelled") or ev.get("canceled")
            or ev.get("status") not in (None, "scheduled", "pregame", "upcoming")
            or _event_clock(ev)[1] - at < LEAD_S):
        return "started"
    until = _quote_until(rec, at)
    if (rec.get("stale") or offer.get("stale") or offer.get("available") is False
            or offer.get("closed") or offer.get("locked") or offer.get("started") or offer.get("suspended")
            or offer.get("cancelled") or offer.get("canceled") or offer.get("withdrawn") or offer.get("disabled")
            or offer.get("status") in ("closed", "locked", "suspended", "withdrawn", "cancelled", "canceled", "expired", "disabled")
            or (until is not None and at >= until)):
        return "feed"
    if side not in ("over", "under") or not (offer.get(side) or {}).get("offered"):
        return "side"
    if (sc.get("offer_fact") or {}).get("actionable") is False:
        return "side"                               # os-3 (owner 2026-12-01): the model's own side is the one the app leaves out
    if sport in EXPANSION_SPORTS + ("dota",) and not ((offer.get("over") or {}).get("offered") and (offer.get("under") or {}).get("offered")):
        return "side"                               # owner 2026-11-06: a one-sided line is never on a slip
    if sport in EXPANSION_SPORTS and not rec.get("slip_ok") and not board:
        return "settle"                             # no forecast to settle from, or a total that may include extra time
    if sport == "dota" and not rec.get("slip_ok") and not board:
        return "settle"                             # dota-grades-on-1211: no letter, or a leg the DLTV results cannot settle
    if newer and rec.get("pick_ok") is not True:    # gen-1: neither its model's own slip letter nor a graded, staked line of the board
        return "no_stake"
    if newer and rec.get("result_ok") is not True:
        return "settle"                             # gen-1: nothing Grader reads will say how it ended (every_track.scored)
    p = sc.get("p_over") if side == "over" else sc.get("p_under")
    if not _num(p) or not 0 < p < 1:
        return "chance"
    if cs2_decided(rec) and sc.get("p_push") is not None and not (_num(sc["p_push"]) and 0 <= sc["p_push"] < 1):
        return "chance"
    if _sports_push_basis(rec):
        probs = [sc.get(k) for k in ("p_over", "p_under", "p_push")]
        if (not all(_num(x) and 0 <= x <= 1 for x in probs)
                or probs[2] >= 1 or probs[0] + probs[1] <= 0):
            return "chance"
        # Legacy sports feeds independently rounded all three outcomes
        # to four decimals. Their sum can differ by one last-place tick.
        # Do not apply this allowance to the newer, full-precision records.
        error = abs(math.fsum(probs) - 1)
        if error > 0.000002 and (error > 0.000100000001 or any(round(v, 4) != v for v in probs)):
            return "chance"
    proj, line = sc.get("projection"), offer.get("line")
    if p >= DEGENERATE_P or (_num(proj) and _num(line) and line > 0 and proj < NEAR_ZERO_PROJ * line):
        return "degenerate"
    if not slip_team(rec):
        return "team"
    if sport == "cs2" and (rec.get("market") or {}).get("stat") == "hs" and (rec.get("player") or {}).get("role_change"):
        return "role_change"                        # rf-1205: his headshot projection still rests on games in his old role
    mkt = rec.get("market") or {}
    if part_on("markets") and _is_zero_signal(sport, mkt.get("stat"), mkt.get("period")):
        return "zero_signal"
    if part_on("books") and book_disagrees(rec, relaxed, letters=letters):
        return "sharp_disagree"
    grade = sc.get("grade")
    if newer:
        if grade not in NEWER_GRADES and not (relaxed and not board and p >= 0.5 and grade in FILL_GRADES):
            return "grade"
    elif sport == "cs2":
        if (sc.get("validation") or {}).get("kind") != "live" or grade not in CS2_GRADES:
            return "grade"
        # A zero from the same-match ceiling is binding even if another slip uses fewer legs.
        if STAKE_RULE["cs2"] == "staked" and not units_all.approved(sc):
            return "stake"
    elif sport == "lol":
        if grade not in LOL_GRADES:
            return "grade"
    elif sport == "dota":
        if grade not in DOTA_GRADES:
            return "grade"
    elif sport in EXPANSION_SPORTS:
        if grade not in EXPANSION_GRADES:
            return "grade"
        if not research_ok:
            return "research"
    else:
        if grade not in (RESEARCH_GRADES if relaxed else research_grades()) and not (relaxed and sc.get("paid_from") in RESEARCH_GRADES):
            return "grade"                          # std-1 paid_from: a letter that fell only because the side pays less stays in the reserve
        if sc.get("no_stake") and not (letters and price_zero(sc)):
            return "no_stake"                       # n4s-1 / pb-1 (workspace_sports): a 0U side is never an Auto-build leg
        if not research_ok:
            return "research"
    return None


# gen-1: what a short batch of a newer sport may be filled up with, in this order. The number is the weight on the leg's place in the
# ranking among the reserve; LAST keeps every one of them behind a letter. No chance, grade or stake changes.
FILL_GRADES = ("B-", "C", "Lean")
FILL_TIERS = ("c", "over", "near")
FILL_WEIGHT = {"c": 0.9, "over": 0.8, "near": 0.7}
LAST = 20.0             # a used letter loses 0.70 for its next slip (REUSE_PENALTY, prop and player): with the weight alone a fresh even Lean
                        # beat it, and a board with 6 letters gave one slip of letters and seven of Leans (live, Dec 24). More than 12
                        # slips can ever take off, so a reserve leg only fills a place no letter can
BOARD_LAST = 0.5        # gen-2: a released sport's board letter stands behind that sport's own live letters and before every reserve leg. Less
                        # than the 0.70 a used leg loses: with 10 a board with ONE letter of its own put that player on every slip of the
                        # batch, and one miss took them all. A fresh board letter now goes before a player who is already on a slip
FILL_STEP = 10.0        # gen-2: a Lean of the NBA / NFL reserve stands this far behind its C grades


def last_of(leg):
    """How far a leg stands behind the letters: LAST for a newer sport's reserve leg, "last" where the pool wrote one (gen-2: board letters,
    and with them on the NBA / NFL reserve: C, then Leans), 0 for every other leg."""
    return leg.get("last") or (LAST if leg.get("fill") and leg["sport"] in NEWER_SPORTS else 0.0)


def fill_of(leg):
    """The step of FILL_TIERS a reserve leg belongs to: a C, a Lean at or over what one pick of the app's 2-pick entry has to win, or
    the Leans under it. margin: how far over (+) or under (-) that point its chance is, a short payout counted."""
    from gradecore import parity
    be = (parity.break_even(leg["book"]) or {}).get("be")
    r = leg.get("multiplier")
    worth = min(leg["p"], leg["p"] * r) if _num(r) and r > 0 else leg["p"]
    margin = worth - be if be else None
    return ("c" if leg.get("grade") in ("B-", "C") else "over" if margin is not None and margin >= 0 else "near"), margin


def cs2_decided(rec):
    """The CS2 card publishes a single conditional side. Both-side raw records retain their own basis."""
    if rec.get("sport") != "cs2":
        return False
    sc = rec.get("scout") or {}
    basis = sc.get("chance_basis")
    if basis is not None:
        return basis == "excl_push"
    other = "p_under" if sc.get("side") == "over" else "p_over"
    return ((sc.get("validation") or {}).get("kind") == "live"
            and sc.get("p_side") is not None and sc.get(other) is None
            and sc["p_side"] == sc.get("p_" + str(sc.get("side"))))


def _sports_push_basis(rec):
    """Use only current, explicitly typed three-outcome sports records.

    Raw p_over and p_under both exclude push mass. The basis fields specify
    what the page prints, never a different meaning for these two inputs.
    Archived untyped legs still use the separate legacy replay switch.
    """
    import os
    sc = rec.get("scout") or {}
    return (rec.get("sport") in ("nba", "nfl")
            and sc.get("chance_basis") in ("incl_push", "excl_push")
            and sc.get("p_push") != 0
            and os.environ.get("SCOUT_BATCH_PUSH_BASIS", "1") != "0")


def research_push_on():
    """sp-1 (audit 2026-11-28; DEFAULT ON since 2026-12-20). An untyped NBA / NFL leg's ranked chance comes from its sport's chance
    band (pushes counted out) and never had the push chance taken off, while CS2, Dota and soccer / tennis legs do ("a push is not
    a win"), so on a whole-number line its all-hit chance was overstated by the push share. Typed records (chance_basis, the
    SCOUT_BATCH_PUSH_BASIS path) already take it off once and never reach this branch. No grade, chance or stake change: only
    rank_p and the slip's all-hit chance. Rollback SLIP_RESEARCH_PUSH=0. Replay: scripts/replay_research_push.py."""
    import os
    return os.environ.get("SLIP_RESEARCH_PUSH", "1").strip().lower() not in ("0", "false", "off", "no")


def make_leg(rec, table):
    sc, offer, m = rec["scout"], rec["offer"], rec["market"]
    side = sc["side"]
    p = sc["p_over"] if side == "over" else sc["p_under"]
    board = rec.get("gen_board") is True            # gen-2: ranked like a newer sport's leg; the settled bands are the sport's own letters'
    newer = rec["sport"] in NEWER_SPORTS or board
    research = rec["sport"] in RESEARCH_SPORTS or rec["sport"] in NEWER_SPORTS
    table = None if board else table
    # ec-1: the band table is fitted on the model's own chance, so a calibrated row is ranked at its raw chance (p_raw); the
    # printed chance p is unchanged
    p_rank = sc["p_raw"] if isinstance(sc.get("p_raw"), (int, float)) and not isinstance(sc.get("p_raw"), bool) else p
    dota = rec["sport"] == "dota"                   # Dota chances are stated on a decided result (push and void apart), as soccer / tennis
    typed = _sports_push_basis(rec)
    if typed:
        # sports/results_public.py groups by the stated side divided by
        # P(Over)+P(Under) and measures wins/(wins+losses). Match that
        # population, then restore absolute win mass exactly once.
        decided = sc["p_over"] + sc["p_under"]
        p_rank = p / decided
    import os
    decided_cs2 = cs2_decided(rec) and os.environ.get("SCOUT_CS2_DECIDED_RANK", "1") != "0"
    if decided_cs2 and not board:
        table = ((table or {}).get("cs2_periods") or {}).get(m["period"])
    push = 0.0 if dota or typed or decided_cs2 or newer else sc.get("p_push")
    q, band = ranked_chance(rec["sport"], m["stat"], side, p_rank, push, research or board, table,
                            exact_anchor=p if decided_cs2 and not board else None)
    if research and not newer and part_on("rank"):
        import slip_rank_c1
        q_mono = slip_rank_c1.rank_p(rec["sport"], p_rank, 0.0, table)
        if q_mono is not None:
            q = q_mono
    if typed or decided_cs2:
        q *= 1 - (sc.get("p_push") or 0.0)
    elif (dota or newer or rec["sport"] in EXPANSION_SPORTS) and _num(sc.get("p_push")) and 0 < sc["p_push"] < 1:
        q *= 1 - sc["p_push"]                       # soccer / tennis chances are stated on a non-push result; all_hit multiplies rank_p
    elif rec["sport"] in ("nba", "nfl") and research_push_on() and _num(sc.get("p_push")) and 0 < sc["p_push"] < 1:
        q *= 1 - sc["p_push"]                       # sp-1 (default ON, =0 rollback): a whole-number NBA / NFL line's push is not a win either
    selection = {}
    if rec["sport"] in ("nba", "nfl") and rec.get("_ab_profile"):
        import auto_build_evidence
        # Exact stat/side evidence gets an independent prior. Otherwise the
        # same outcomes vote twice, once via all league markets and again
        # via their exact cell. Keep q for slip math and its own safety floor.
        import offer_sizing
        anchor = q
        # Zero-push offers skip the three-outcome conversion above but
        # still use the same independent prior, with all outcomes decided.
        if priced(letters=True) and (typed or sc.get("p_push") == 0):
            anchor = (0.5 + (p_rank - 0.5) * RESEARCH_WEIGHT) * (decided if typed else 1.0)
        selection = auto_build_evidence.selection(rec, table, SPORT_BANDS, p_rank, anchor, PRIOR_K)
    if newer:                                       # its place counts what the side pays: 60% at 0.8x is not a 60% pick
        r = (offer.get(side) or {}).get("payout")
        if _num(r) and 0 < r < 1:
            selection = {"worth": (0.5 + (p * r - 0.5) * RESEARCH_WEIGHT) * (1 - (sc.get("p_push") or 0.0))}
    start, end = _event_clock(rec["event"])
    if type(start) in (int, float):
        start = datetime.fromtimestamp(end, timezone.utc).isoformat()
    until = _quote_until(rec)
    # Pin the actual observation on the private pool leg. A cache hit is
    # not another observation. Only the audit of selected legs consumes it.
    if offer.get("seen_at") is not None:
        selection["seen_at"] = offer["seen_at"]
    if until is not None and 0 < until < end - LEAD_S:
        selection["quote_until"] = until
    return {"key": leg_key(offer["platform"], offer["offer_id"], side), "sport": rec["sport"], "book": offer["platform"], "row_id": str(offer["offer_id"]),
            "side": side, "line": offer.get("line"), "line_type": m.get("line_type") or "standard", "event": str(rec["event"]["id"]),
            "event_label": rec["event"].get("label") or "", "start": start, "player": rec["player"].get("name") or "", "pkey": rec["player"]["key"],
            "nick": rec["player"].get("feed_name") or rec["player"].get("name") or "",   # rel-1210b: the rules' name (feed's own)
            "team": slip_team(rec), "stat": m["stat"], "stat_label": m.get("stat_label") or m["stat"], "period": m["period"],
            "period_label": m.get("period_label") or m["period"], "p": p, "p_push": sc.get("p_push") or 0.0, "rank_p": q, "band": band,
            "research": research, "model_staked": units_all.approved(sc), "grade": sc.get("grade"), "multiplier": (offer.get(side) or {}).get("payout"), "model_version": sc.get("model_version"),
            "prop": prop_key(rec), "role": rec["player"].get("role") or "", "revision": offer.get("revision"), "read_rev": sc.get("read_rev"), "projection": sc.get("projection"),
            **selection,
            **({"unpriced": True} if offer.get("promotional") or m.get("promo") else {}),
            **({"board": True, "last": BOARD_LAST} if board else {}),
            **({"price_basis": "sports-decided-rank-1"} if typed else {}),
            **({"price_basis": "cs2-decided-rank-1"} if decided_cs2 else {}),
            # an AWPer's CS2 headshot line (record_of marks the AWPer): the member's AWPer-headshot rule (workspace_api._gen_opts)
            "awper_hs": rec["sport"] == "cs2" and m["stat"] == "hs" and bool(rec["player"].get("awper"))}


def _supported_rank(rec, leg, *, reserve=False):
    """Test decided outcomes without changing the displayed or all-hit chances.

    An eligible model letter still needs positive support after calibration.
    A reserve has a weaker letter, so require that the adjusted estimate also
    clears the same verified entry reference as the original price check.
    Do this before any reserve ordering penalty, which is not a probability.
    """
    import offer_sizing
    push = leg["p_push"]
    if not _num(push) or not 0 <= push < 1:
        return False
    floor = 0.5
    if reserve:
        ref = offer_sizing.reference(rec, leg["side"])
        if not ref:
            return False
        floor = max(floor, ref[0] + 5e-7)
    # Both rank_p and the optional matched score already exclude push mass.
    # Test both so a favorable historical slice cannot rescue a negative rank.
    return all(_num(q) and floor * (1 - push) < q <= 1 - push + 1e-6
               for q in (leg["rank_p"], leg.get("selection_score", leg["rank_p"])))


def pool(records, now=None, feeds=None, research_ok=False, table=None, exclude=(), by_book=None, reserve=None):
    """(legs ranked best first, {reason: count}). feeds: {sport: {platform: {"state"}}} or None to skip the feed check.
    by_book: an optional dict that also receives the counts per platform ({book: {reason: count}}), so Auto-build can say why legs of
    the member's own platform were left out (2026-11-30, display only: the legs and the totals are the same with or without it).
    reserve: optional candidates for a short batch, counted as excluded until used. With selection pricing on,
    only weaker letters that also clear the adjusted price check qualify. Legacy replays can relax the book floor."""
    import offer_sizing
    price_guard = priced(letters=True)               # the pool is Auto-build's own
    now = now or datetime.now(timezone.utc)
    skip = set(exclude or ())
    legs, why = [], {}
    for rec in records or ():
        try:
            r = exclusion(rec, now, None if feeds is None else feeds.get(rec.get("sport")) or {}, research_ok, letters=True)
        except (KeyError, TypeError, AttributeError):
            r = "invalid"
        if r is None:
            try:
                leg = make_leg(rec, table)
                if price_guard and not _supported_rank(rec, leg):
                    r = "weak_signal"
            except (KeyError, TypeError, AttributeError, ValueError):     # one malformed row never takes the sport's pool down
                leg, r = None, "invalid"
        if r in ("grade", "sharp_disagree") and reserve is not None and rec["sport"] in ("nba", "nfl") and not rec.get("gen_board"):
            try:
                if exclusion(rec, now, None if feeds is None else feeds.get(rec.get("sport")) or {}, research_ok, relaxed=True, letters=True) is None:
                    spare = dict(make_leg(rec, table), reserve=r)
                    if spare["grade"] == "Lean":        # its B or C fell to a Lean because the side pays less (std-1): the build says so
                        spare["fill"], spare["margin"] = fill_of(spare)
                    if board_letters_on():              # gen-2: the board's letters come before these, a C before a Lean, and each has its step
                        spare["last"] = LAST + (FILL_STEP if spare.get("fill") else 0.0)
                        spare.setdefault("fill", "c")
                    if not price_guard or _supported_rank(rec, spare, reserve=True):
                        reserve.append(spare)
                    else:
                        r = "weak_signal"
            except (KeyError, TypeError, AttributeError, ValueError):
                pass
        if r == "grade" and reserve is not None and rec["sport"] in NEWER_SPORTS:
            try:
                if exclusion(rec, now, None if feeds is None else feeds.get(rec["sport"]) or {}, research_ok, relaxed=True, letters=True) is None:
                    spare = make_leg(rec, table)
                    tier, margin = fill_of(spare)
                    if not price_guard or _supported_rank(rec, spare, reserve=True):
                        reserve.append(dict(spare, reserve=r, fill=tier, margin=margin, worth=order_value(spare) * FILL_WEIGHT[tier]))
                    else:
                        r = "weak_signal"
            except (KeyError, TypeError, AttributeError, ValueError):
                pass
        if r is None:
            if leg["key"] in skip:
                r = "excluded"
            else:
                legs.append(leg)
        if r is not None:
            why[r] = why.get(r, 0) + 1
            if by_book is not None:
                b = by_book.setdefault(str(((rec.get("offer") if isinstance(rec, dict) else None) or {}).get("platform")), {})
                b[r] = b.get(r, 0) + 1
    legs.sort(key=order_key)
    seen = {}
    for l in legs:                                          # rank on its own platform: the slip a member builds is one platform
        seen[l["book"]] = seen.get(l["book"], 0) + 1
        l["rank"] = seen[l["book"]]
    return legs, why


# ---------------------------------------------------------------------------------------------------------------- rules

def _rule_leg(l):
    return {"sport": l["sport"], "book": l["book"], "team": l["team"] if l["sport"] == "cs2" else f"{l['sport']}:{l['team']}",
            "nick": l.get("nick") or l["player"], "side": l["side"], "event": f"{l['sport']}|{l['event']}"}


def same_match_allowed(platform, sport=None):
    """Underdog publishes that opposing players of one match are allowed (the payout may shift); PrizePicks keeps its same-match
    limits in its app chart, so Grader does not offer them there. bm-1 (2026-12-17): asked about one sport, PrizePicks follows that
    sport's own switch (workspace_rules.pp_same_game: NFL, NBA and soccer; an esport has none). Asked without a sport - the
    generator's Same match setting - PrizePicks stays closed."""
    return platform == "underdog" or (platform == "prizepicks" and sport is not None and rules.pp_same_game(sport))


def problems(legs, platform, entry_type=None, same_match=False, opposite_ok=False):
    """Every hard rule a slip breaks, in member words ([] = the slip passes). opposite_ok (slip_modes.slip_problems only, which checks
    every such pair itself): an Over and an Under of one match are not refused here."""
    out = []
    n = len(legs)
    if not MIN_PICKS <= n <= MAX_PICKS:
        out.append(f"A generated slip has {MIN_PICKS} to {MAX_PICKS} picks.")
    if any(l["book"] != platform for l in legs):
        out.append("An entry is placed on one platform.")
    players, matches, props = {}, {}, {}
    for l in legs:
        pk = (l["sport"], l["pkey"])
        if pk in players:
            prev = players[pk]
            if prev["prop"] == l["prop"] and prev["side"] != l["side"]:
                out.append(f"{l['player']}: Over and Under on the same prop conflict.")
            else:
                out.append(f"{l['player']} is on this slip twice. One leg per player.")
        players[pk] = l
        mk = (l["sport"], l["event"])
        if mk in matches and not (same_match and same_match_allowed(platform, l["sport"])):
            out.append(f"{l['player']} and {matches[mk]['player']} share a match. One leg per match.")
        elif mk in matches and matches[mk]["side"] != l["side"] and not opposite_ok:
            # deep dive 2026-11-16: an Over and an Under from one match both hit 2-3 points less often than unrelated legs
            # (every standard board row, both splits) - same-match legs stay on one side
            out.append(f"{l['player']} and {matches[mk]['player']} share a match on opposite sides. Same-match picks go the same way.")
        matches.setdefault(mk, l)
    e = rules.entry_status(platform, [_rule_leg(l) for l in legs], entry_type)
    out.extend(p["text"] for p in e["problems"])
    return out


# ---------------------------------------------------------------------------------------------------------------- search

LINE_RULES = ("no_goblins", "one_goblin", "standard", "all")
LINE_RULE_DEFAULT = "no_goblins"      # the member routes' default (workspace_api._gen_opts / post_slip_advice); the library default stays "all"


def line_ok(l, lines):
    """The member's goblin rule for one leg Grader picks: standard = no goblins or demons, no_goblins = no goblins (demons allowed),
    one_goblin / all = any line type (one_goblin is capped per slip by max_goblins)."""
    lt = (l or {}).get("line_type") or "standard"
    if lines == "standard":
        return lt == "standard"
    if lines == "no_goblins":
        return lt != "goblin"
    return True


def max_goblins(lines):
    return 1 if lines == "one_goblin" else None


# Maps scope preference (owner 2026-11-12: "map 1-2 lines ... prioritized in slip builder over map 1 lines unless the map 1 line has
# more value"). When one player's stat in one match is on offer for more than one maps scope, the builder uses the LONGEST scope
# (Maps 1-3, then Maps 1-2, then Map 1); a shorter scope replaces it only when its value - the leg's rank_p, the per-leg number the
# search already ranks by - is strictly higher. Ties go to the longer scope. The other scope's legs of that player + stat are left
# out of the candidates, so one slip never holds both (one leg per player already held that) and a batch with repeats allowed never
# trades one scope for the other. With "No repeat props" the preferred leg, once used, frees its other scope for a later slip
# (a different prop, as before). Grades, chances, eligibility and the search itself are unchanged.
SCOPE_MAPS = {"maps13": 3, "maps12": 2, "map1": 1}


def scope_choice(legs, value=lambda l: l["rank_p"]):
    """(legs kept in their order, [{kept, dropped, margin}] one per player + stat whose scope decided). Only legs whose period is a
    known maps scope are grouped; everything else passes through."""
    groups = {}
    for l in legs:
        n = SCOPE_MAPS.get(l.get("period"))
        if n is not None:
            groups.setdefault((l["sport"], l["book"], l["event"], l["pkey"], l["stat"]), {}).setdefault(n, []).append(l)
    drop, notes = set(), []
    for g in groups.values():
        if len(g) < 2:
            continue
        best = {n: max(ls, key=value) for n, ls in g.items()}
        win = max(best, key=lambda n: (value(best[n]), n))          # strictly more value wins; equal value: the longer scope
        longest = max(g)
        for n, ls in g.items():
            if n != win:
                drop.update(id(x) for x in ls)
        notes.append({"kept": best[win], "longest": best[longest], "margin": value(best[win]) - value(best[longest])})
    return [l for l in legs if id(l) not in drop], notes


def order_value(leg):
    """Ranking only. Payouts, hit probabilities and grades never consume this. worth (gen-1): a newer sport's leg with a short payout, or
    one from the reserve."""
    return leg.get("selection_score", leg.get("worth", leg["rank_p"]))


def order_key(leg):
    return (last_of(leg), -order_value(leg), -leg["p"], leg["key"])


def _score(l, uses):
    return math.log(max(order_value(l), 1e-9)) - REUSE_PENALTY * uses(l) - last_of(l)


def pool_match_on():
    """audit-1215 #69 (DEFAULT OFF, changes which slips Auto-build makes): SCOUT_AUDIT1215_POOLMATCH=1 adds alternatives if the highest-ranked cohort spans
    fewer matches than a slip needs; unset or anything else = today's pool byte for byte."""
    import os
    return os.environ.get("SCOUT_AUDIT1215_POOLMATCH") == "1"


def _search_pool(cands, mix, uses, need_matches=None):
    """Keep the head plus a bounded reserve of distinct matches per sport.

    A dense slate can contain sixty strong markets from just one game. Give
    each sport the first eligible leg from up to MAX_PICKS distinct events
    and an alternate team if needed. Retain the original mixed-sport reserve.
    All legs already passed the user's filters and normal eligibility rules.
    """
    # Calibrated bands can be flat. Keep the pool's probability tie-break
    # through the search instead of letting an opaque offer ID pick the side.
    ranked = sorted(((_score(l, uses), l) for l in cands), key=lambda t: (-t[0], -t[1]["p"], t[1]["key"]))
    if len(ranked) <= POOL_CAP:
        return ranked
    out, events, teams, have = [], {}, {}, {}
    for index, pair in enumerate(ranked):
        leg = pair[1]
        sport, event = leg["sport"], leg["event"]
        team = _rule_leg(leg)["team"]
        seen, clubs = events.setdefault(sport, set()), teams.setdefault(sport, set())
        if (index < POOL_CAP
                or (mix == "mixed" and have.get(sport, 0) < MIXED_RESERVE)
                or (len(seen) < MAX_PICKS and event not in seen)
                or (len(clubs) < 2 and team not in clubs)):
            out.append(pair)
            seen.add(event)
            clubs.add(team)
            have[sport] = have.get(sport, 0) + 1
    if need_matches and pool_match_on():
        # The standard diversity reserve already supplies a first leg from each
        # missing match. Optionally include alternatives if that one leg is
        # incompatible with a different leg. Keep even a huge slate bounded.
        head = {(l["sport"], l["event"]) for _, l in ranked[:POOL_CAP]}
        if len(head) < need_matches:
            reserve, retained = {}, {leg["key"] for _, leg in out}
            for pair in ranked[POOL_CAP:]:
                leg = pair[1]
                mk = (leg["sport"], leg["event"])
                if mk in head or (mk not in reserve and len(reserve) >= MAX_PICKS):
                    continue
                if reserve.get(mk, 0) >= MATCH_RESERVE:
                    continue
                reserve[mk] = reserve.get(mk, 0) + 1
                retained.add(leg["key"])
            out = [pair for pair in ranked if pair[1]["key"] in retained]
    return out


def _slip_ok(chosen, platform, entry_type, same_match, mix):
    """The leaf rules of one complete slip (taken / score aside): mixed needs two sports, two teams, every hard rule."""
    if mix == "mixed" and len({l["sport"] for l in chosen}) < 2:
        return False
    if len({_rule_leg(l)["team"] for l in chosen}) < 2:
        return False
    return not problems(chosen, platform, entry_type, same_match)


def _against(l, chosen):
    """Same-match legs go the same way (problems()): a leg whose match is already on the slip the other way can never complete it."""
    return any(c["event"] == l["event"] and c["sport"] == l["sport"] and c["side"] != l["side"] for c in chosen)


def _fillable(cands, size, one_sport, allow_same):
    """The legs of the sports that can fill a whole slip by themselves, when a slip is one sport. A sport with fewer matches (players,
    with same-match legs) than picks used to spend the whole search and leave the batch empty although another ticked sport had room."""
    if not one_sport:
        return cands
    have = {}
    for l in cands:
        have.setdefault(l["sport"], set()).add(l["pkey"] if allow_same else l["event"])
    return cands if all(len(v) >= size for v in have.values()) else [l for l in cands if len(have[l["sport"]]) >= size]


def _can_add(l, chosen, players, matches, platform, mix, need, allow_same, goblins, goblin_cap):
    pk, mk = (l["sport"], l["pkey"]), (l["sport"], l["event"])
    if pk in players or (mk in matches and (not allow_same or _against(l, chosen))):
        return False
    if platform == "underdog" and chosen and l["sport"] != chosen[0]["sport"]:
        return False                                    # Underdog publishes no mixed-sport entry
    if mix == "single" and chosen and l["sport"] != chosen[0]["sport"]:
        return False
    if mix == "mixed" and need == 1 and all(c["sport"] == l["sport"] for c in chosen):
        return False                                    # the last leg of a mixed slip must add a second sport (leaf() rule)
    if l.get("line_type") == "goblin" and goblin_cap is not None and goblins >= goblin_cap:
        return False                                    # the member's goblin rule: at most goblin_cap goblins per slip
    return True


def _best_slip(cands, size, platform, entry_type, same_match, mix, uses, taken, goblin_cap=None, must=None, screen=None):
    """Exact branch-and-bound for one slip. -> (legs or None, nodes, exact). must (bm-1, slip_modes "Build around a pick"): a leg that is
    on the slip from the start; cands never hold it or its player."""
    if must is None:
        cands = _fillable(cands, size, platform == "underdog" or mix == "single", same_match and same_match_allowed(platform))
    scored = _search_pool(cands, mix, uses, None if same_match and same_match_allowed(platform) else size)
    scores = [s for s, _ in scored]
    legs = [l for _, l in scored]
    n = len(legs)
    best = {"score": -math.inf, "legs": None}
    st = {"nodes": 0, "cut": False}
    allow_same = same_match and same_match_allowed(platform)
    chosen, players, matches, sports = [], set(), {}, {}
    possible = screen.bound(legs, size) if screen and not allow_same else None
    gob = [0]

    def leaf(score):
        sig = frozenset(l["key"] for l in chosen)
        if sig in taken:
            return
        if mix == "mixed" and len({l["sport"] for l in chosen}) < 2:
            return
        if len({_rule_leg(l)["team"] for l in chosen}) < 2:
            return
        if screen and not screen.accepts(chosen):
            return
        if problems(chosen, platform, entry_type, same_match):
            return
        best["score"], best["legs"] = score, list(chosen)

    def dfs(i, score):
        st["nodes"] += 1
        if st["nodes"] > NODE_LIMIT:
            st["cut"] = True
            return
        need = size - len(chosen)
        if need == 0:
            if score > best["score"]:
                leaf(score)
            return
        if n - i < need or score + sum(scores[i:i + need]) <= best["score"]:
            return
        if possible and not possible(chosen, i, need):
            return
        for j in range(i, n):
            if n - j < need or score + sum(scores[j:j + need]) <= best["score"]:
                return
            l = legs[j]
            pk, mk = (l["sport"], l["pkey"]), (l["sport"], l["event"])
            if pk in players or (mk in matches and (not allow_same or _against(l, chosen))):
                continue
            if platform == "underdog" and chosen and l["sport"] != chosen[0]["sport"]:
                continue                                    # Underdog publishes no mixed-sport entry
            if mix == "single" and chosen and l["sport"] != chosen[0]["sport"]:
                continue
            if mix == "mixed" and need == 1 and all(c["sport"] == l["sport"] for c in chosen):
                continue                                    # the last leg of a mixed slip must add a second sport (leaf() rule)
            g = 1 if l.get("line_type") == "goblin" else 0
            if g and goblin_cap is not None and gob[0] >= goblin_cap:
                continue                                    # the member's goblin rule: at most goblin_cap goblins per slip
            chosen.append(l); players.add(pk); matches[mk] = matches.get(mk, 0) + 1; gob[0] += g
            dfs(j + 1, score + scores[j])
            chosen.pop(); players.discard(pk); matches[mk] -= 1; gob[0] -= g
            if not matches[mk]:
                del matches[mk]
            if st["cut"]:
                return

    if must is not None:
        chosen.append(must); players.add((must["sport"], must["pkey"])); matches[(must["sport"], must["event"])] = 1
        gob[0] = 1 if must.get("line_type") == "goblin" else 0
    dfs(0, 0.0)
    # An omitted leg is at best as good as the original last retained rank.
    # If that upper bound could improve the solution, do not claim proof.
    exact = not st["cut"]
    if n < len(cands):
        outside = sum(scores[:size - 1 - (must is not None)]) + scores[POOL_CAP - 1]
        exact = exact and best["legs"] is not None and best["score"] >= outside - 1e-12
        if possible and not best["legs"] and not st["cut"]:
            # A capped search can still prove a price failure across the full pool.
            exact = not screen.bound(cands, size)(chosen, 0, size - len(chosen))
    return best["legs"], st["nodes"], exact


ENUM_MAX, ENUM_NODES = 500, 5000   # "No repeat props" packing: at most this many valid slips are listed, in this many nodes ...
PACK_NODES = 5000                  # ... and the packing search uses at most this many (700-concurrent safe; only when a batch is short)


def no_repeat_pack_on():
    """Audit 2026-11-28 (property test over random pools): a "No repeat props" batch built greedily, even with the one-slip-banned
    retry, could return fewer slips than the board allows (e.g. 2 of 3 asked when 3 prop-disjoint slips exist). When the batch is
    still short, every valid slip of the search pool is listed (at most ENUM_MAX) and an exact packing of prop-disjoint slips is
    searched (at most PACK_NODES nodes); a strictly larger batch replaces the greedy one. A batch that already meets the count is
    never touched. Rollback SLIP_NO_REPEAT_PACK=0 (read per build)."""
    import os
    return os.environ.get("SLIP_NO_REPEAT_PACK", "1") != "0"


def _enum_slips(cands, size, platform, entry_type, same_match, mix, goblin_cap, screen=None):
    """-> ([(score, legs)] every valid slip of the search pool, complete). complete False = stopped at ENUM_MAX or NODE_LIMIT."""
    cands = _fillable(cands, size, platform == "underdog" or mix == "single", same_match and same_match_allowed(platform))
    scored = _search_pool(cands, mix, lambda l: 0, None if same_match and same_match_allowed(platform) else size)
    legs = [l for _, l in scored]
    scores = [s for s, _ in scored]
    n, out, st = len(legs), [], {"nodes": 0, "cut": False}
    allow_same = same_match and same_match_allowed(platform)
    chosen, players, matches, gob = [], set(), {}, [0]
    possible = screen.bound(legs, size) if screen and not allow_same else None

    def dfs(i, score):
        st["nodes"] += 1
        if st["nodes"] > ENUM_NODES or len(out) > ENUM_MAX:
            st["cut"] = True
            return
        need = size - len(chosen)
        if need == 0:
            if (not screen or screen.accepts(chosen)) and _slip_ok(chosen, platform, entry_type, same_match, mix):
                out.append((score, list(chosen)))
            return
        if n - i < need or (possible and not possible(chosen, i, need)):
            return
        for j in range(i, n - need + 1):
            l = legs[j]
            if not _can_add(l, chosen, players, matches, platform, mix, need, allow_same, gob[0], goblin_cap):
                continue
            pk, mk, g = (l["sport"], l["pkey"]), (l["sport"], l["event"]), 1 if l.get("line_type") == "goblin" else 0
            chosen.append(l); players.add(pk); matches[mk] = matches.get(mk, 0) + 1; gob[0] += g
            dfs(j + 1, score + scores[j])
            chosen.pop(); players.discard(pk); matches[mk] -= 1; gob[0] -= g
            if not matches[mk]:
                del matches[mk]
            if st["cut"]:
                return

    dfs(0, 0.0)
    return out, not st["cut"] and n == len(cands)


def _pack(slips, count):
    """The largest set (up to count) of slips with no prop in common, best total score among the first found at that size.
    slips: [(score, legs)]. -> (packed [(score, legs)] best first, complete)."""
    slips = sorted(slips, key=lambda t: (-t[0], sorted(l["key"] for l in t[1])))
    props = [frozenset(l["prop"] for l in legs) for _, legs in slips]
    best = {"k": 0, "score": -math.inf, "pick": []}
    st = {"nodes": 0, "cut": False}
    pick = []

    def dfs(i, used, score):
        st["nodes"] += 1
        if st["nodes"] > PACK_NODES:
            st["cut"] = True
            return
        k = len(pick)
        if k > best["k"] or (k == best["k"] and score > best["score"]):
            best.update(k=k, score=score, pick=list(pick))
        if k >= count:
            return
        for j in range(i, len(slips)):
            if best["k"] >= count:
                return                                  # the count asked for is met: the first (best-ordered) packing stands
            if k + (len(slips) - j) <= best["k"]:
                return
            if props[j] & used:
                continue
            pick.append(j)
            dfs(j + 1, used | props[j], score + slips[j][0])
            pick.pop()
            if st["cut"]:
                return

    dfs(0, frozenset(), 0.0)
    return [slips[j] for j in best["pick"]], not st["cut"]


def all_hit(legs):
    """Use absolute model ranks only. A decided-only book price cannot supply this number."""
    if len({(l["sport"], l["event"]) for l in legs}) < len(legs) or any(l.get("market_decided") for l in legs):
        return None
    out = 1.0
    for l in legs:
        out *= l["rank_p"]
    return out


def payout(platform, entry_type, legs):
    """The published all-hit multiple, or None: Underdog's table when every pick is a 1.0x pick; PrizePicks' verified help-center
    table (owner sign-off 2026-11-05) when every pick is a standard line with no modifier (goblin / demon / promo stay unknown)."""
    if len({(l.get("sport"), l.get("event")) for l in legs}) < len(legs):
        return None        # deep dive 2026-11-16: Underdog shifts the payout of same-match picks by an amount it does not publish -
                           # the plain table multiple (e.g. 12x) was printed on stacked slips; no number is shown instead
    import offer_sizing
    if offer_sizing.selection_enabled() and any(
            l.get("unpriced") or l.get("p_push") or type(l.get("multiplier")) is bool for l in legs):
        return None
    if platform == "prizepicks":
        if any((l.get("line_type") or "standard") != "standard" or l.get("multiplier") not in (None, 1, 1.0) for l in legs):
            return None
        pp = rules.pp_payout(entry_type or "power", len(legs))
        return None if pp is None else {"multiple": pp["multiple"], "entry_type": entry_type or "power", "source": pp["source"],
                                        "page_date": pp["page_date"]}
    if platform != "underdog" or any(l.get("multiplier") != 1.0 for l in legs):
        return None
    m = rules.payout_multiple(entry_type or "standard", len(legs))
    return None if m is None else {"multiple": m, "entry_type": entry_type or "standard", "source": rules.UD_PAYOUTS, "page_date": rules.UD_PAYOUT_PAGE}


def why_line(legs, pool_size, first, reused, spread=False, exact=True, matched=False):
    matches = len({(l["sport"], l["event"]) for l in legs})
    ranks = ", ".join(str(l["rank"]) for l in sorted(legs, key=lambda l: l["rank"]))
    head = ("Best all-hit chance that leaves room for more slips without repeated props" if spread
            else "Best all-hit chance on the board" if first else "Best all-hit chance left" + ("" if reused else " with unused props"))
    if matched:
        head = "Ranked using settled results by stat and side where available"
    if matches < len(legs):
        head = "Shared match, so no combined probability"
    elif not exact:
        head = "High-ranked combination from a limited search"
    elif reused:
        head = "Ranked with a penalty for repeat players and props"
    one = "one leg each" if matches == len(legs) else "same-match legs"
    research = [l for l in legs if l["research"] and not l.get("band")]
    cohort = ("NBA/NFL" if all(l["sport"] in ("nba","nfl") for l in research)
              else "/".join(sorted({SPORT_LABEL[l["sport"]] if l["sport"] in NEWER_SPORTS else l["sport"].upper() for l in research})))
    tail = f"; {len(research)} {cohort} {'leg' if len(research) == 1 else 'legs'} ranked by Grader chance (no settled record yet)" if research else ""
    if matched or research or matches < len(legs) or not exact:
        games = "match" if matches == 1 else "matches"
        return f"{head}. {matches} {games}, {one}. Selected legs rank {ranks} of {pool_size}{tail}."
    return f"{head}: {matches} matches, {one}; legs rank {ranks} of {pool_size}{tail}."


# A concentration preference for completed drafts, never an added forecast.
# Keep the first slip and all other slips' assignments. At most one substitution
# per later slip, at most half a percentage point on each probability measure.
BATCH_MARGIN = .005
BATCH_PROBES = 48


def _team_market(l):
    """Same game, team, market, scope and direction, independent of player."""
    parts = (l.get("sport"), l.get("event"), l.get("team"), l.get("stat"), l.get("period"), l.get("side"))
    if not all(isinstance(s, str) and s.strip() and s != 'None' for s in parts) or l['side'] not in ('under', 'over'):
        return None
    return (l["sport"], l["event"], " ".join(l["team"].casefold().split()), *parts[3:])


def _ordinary_peer(l):
    mult = l.get("multiplier")
    priced = (mult is None and l.get("book") == "prizepicks") or (_num(mult) and mult == 1.)
    return (priced and l.get("line_type") == "standard"
            and not l.get("market_decided") and not l.get("fill") and not l.get("unpriced")
            and not l.get("reserve") and "worth" not in l and _num(l.get("p_push"))
            and 0 <= l["p_push"] < 1 and l.get("row_id") and l.get("pkey") and l.get("grade")
            and l["grade"] != "Lean" and all(_num(x) and 0 < x <= 1 for x in (l.get("p"), l.get("rank_p"), order_value(l))))


def _same_tier(a, b):
    """Keep the application, model, grade, source restrictions and price terms."""
    if any(a.get(k) != b.get(k) for k in ("sport", "book", "grade", "model_version", "price_basis",
                                          "research", "board", "model_staked", "multiplier")):
        return False
    if (last_of(a) != last_of(b) or b["p_push"] > a["p_push"]
            or bool(a.get("selection_evidence")) != bool(b.get("selection_evidence"))
            or bool(a.get("band")) != bool(b.get("band"))):
        return False
    return (b["p"] >= a["p"] - BATCH_MARGIN and b["rank_p"] >= a["rank_p"] - BATCH_MARGIN
            and order_value(b) >= order_value(a) - BATCH_MARGIN)


def _spread_batch(chosen, eligible, platform, et, mix, screen):
    """Try unused events without another search. Return the indices that changed.

    Never delete a leg, move an assignment between slips or use a saved probability
    to fund a replacement. The new combination has to pass the whole entry check.
    """
    import os
    if len(chosen) < 2 or os.environ.get("SCOUT_BATCH_EXPOSURE", "1").strip().lower() in ("0", "off", "false", "no"):
        return set()
    seen, repeated = set(), []
    assigned = []
    for i, (legs, _) in enumerate(chosen):
        assigned.extend(legs)
        for j, leg in enumerate(legs):
            market = _team_market(leg)
            if market is not None:
                if market in seen and _ordinary_peer(leg):
                    repeated.append((i, j, leg))
                seen.add(market)
    if not repeated:
        return set()
    events = {(l["sport"], l["event"]) for l in assigned}
    players = {(l["sport"], l["pkey"]) for l in assigned}
    props = {l["prop"] for l in assigned}
    keys = {l["key"] for l in assigned}
    receipts = {(l["sport"], l.get("row_id")) for l in assigned}

    def fresh(l):
        return ((l["sport"], l["event"]) not in events and (l["sport"], l["pkey"]) not in players
                and l["key"] not in keys and l["prop"] not in props and (l["sport"], l["row_id"]) not in receipts)

    # The original pool's map preference still applies. Reserve even the
    # players freed here so another draft cannot reuse the same exposure.
    # eligible is in pool rank order. Limit the reserve and full rechecks
    # independently of the number of price listings on a heavy slate.
    peers = []
    for leg in scope_choice(eligible)[0]:
        if _ordinary_peer(leg) and fresh(leg) and _team_market(leg):
            peers.append(leg)
            if len(peers) == POOL_CAP:
                break
    changed = set()
    probes = 0
    for i, j, old in repeated:
        if not i or i in changed:
            continue
        legs, _ = chosen[i]
        for peer in peers:
            if not fresh(peer) or not _same_tier(old, peer):
                continue
            probes += 1
            if probes > BATCH_PROBES:
                return changed
            trial = legs[:j] + [peer] + legs[j + 1:]
            if not _slip_ok(trial, platform, et, False, mix) or (screen and not screen.accepts(trial)):
                continue
            chosen[i] = (trial, chosen[i][1])
            events.add((peer["sport"], peer["event"]))
            players.add((peer["sport"], peer["pkey"]))
            props.add(peer["prop"])
            keys.add(peer["key"])
            receipts.add((peer["sport"], peer["row_id"]))
            changed.add(i)
            break
    return changed


def build(legs, opts):
    """One batch from a ranked pool. opts: {platform, entry_type, count, size, mix: any|mixed|single, same_match: bool,
    no_repeat: bool, no_repeat_players: bool, lines: no_goblins|one_goblin|standard|all (missing = all, so the frozen research scripts reproduce;
    the member routes always pass the member's rule)}. -> {slips, shortage, search}."""
    platform, et = opts["platform"], opts.get("entry_type")
    size, count = int(opts["size"]), int(opts["count"])
    mix, same_match, no_repeat = opts.get("mix") or "any", bool(opts.get("same_match")), bool(opts.get("no_repeat"))
    lines = opts.get("lines") or "all"
    if opts.get("no_repeat_players"):
        # The same disjoint-packing problem, with a stricter equivalence
        # relation. Do not mutate legs shared by other options or leak the
        # temporary packing key into the normal settlement and audit paths.
        wrapped = [dict(l, prop=(l["sport"], l["pkey"])) for l in legs]
        originals = {id(duplicate): orig for duplicate, orig in zip(wrapped, legs)}
        out = build(wrapped, dict(opts, no_repeat=True, no_repeat_players=False))
        for slip in out["slips"]:
            slip["legs"] = [originals[id(l)] for l in slip["legs"]]
            slip["why"] = slip["why"].replace("repeated props", "repeated players")
        if out.get("shortage"):
            count = len({l["prop"] for l in wrapped if l["book"] == platform and line_ok(l, opts.get("lines") or "all")})
            need = size * int(opts["count"])
            if count < need:
                out["shortage"] = (f"To avoid repeats, this batch needs {need} different players. "
                                   f"{count} {'player qualifies' if count == 1 else 'players qualify'} with these settings.")
            else:
                out["shortage"] = out["shortage"].replace("No props were repeated", "No players were repeated")
        return out
    cap = max_goblins(lines)
    cands = [l for l in legs if l["book"] == platform and line_ok(l, lines)]
    screen = autobuild_entry.screen(platform, et, size, cands)
    eligible = screen.candidates(cands) if screen else cands
    matched = any("selection_score" in l for l in cands)
    # the "of N" in why_line counts the pool the ranks come from: pool() ranks every leg of the platform, before the member's line
    # rule drops goblins / demons here (counting cands gave "legs rank 4, 5, 6 of 5" when goblins were left out)
    ranked_n = sum(1 for l in legs if l["book"] == platform)

    def batch(banned=None, budget=None):
        """One slip at a time, best first (each slip exact). banned: one slip (its key set) that may not be chosen; budget: stop once
        this many nodes are used. -> ([(legs, reused)], nodes, exact)."""
        used_prop, used_player, taken, got_all, nn_all, ex_all = {}, {}, ({banned} if banned else set()), [], 0, True

        def uses(l):
            return 0 if no_repeat else used_prop.get(l["prop"], 0) + used_player.get((l["sport"], l["pkey"]), 0)

        for _k in range(count):
            if budget is not None and nn_all >= budget:
                ex_all = False
                break
            free = scope_choice([l for l in eligible if not (no_repeat and l["prop"] in used_prop)])[0]
            got, nn, ex = _best_slip(free, size, platform, et, same_match, mix, uses, taken, cap, screen=screen)
            nn_all += nn
            ex_all = ex_all and ex
            if not got:
                break
            reused = any(used_prop.get(l["prop"]) or used_player.get((l["sport"], l["pkey"])) for l in got)
            taken.add(frozenset(l["key"] for l in got))
            for l in got:
                used_prop[l["prop"]] = used_prop.get(l["prop"], 0) + 1
                used_player[(l["sport"], l["pkey"])] = used_player.get((l["sport"], l["pkey"]), 0) + 1
            got_all.append((got, reused))
        return got_all, nn_all, ex_all

    chosen, nodes, exact = batch()
    spread = False
    if no_repeat and 0 < len(chosen) < count:
        # "No repeat props" built greedily can stop short: the best first slip may use the only legs that let later slips fit (B+C
        # first leaves A1+A2, one match). Try again with each chosen slip ruled out in turn, under one shared extra node budget
        # (RETRY_NODES, 700-concurrent safe), and keep a batch only when it is strictly larger; otherwise the first batch stands as is.
        left = RETRY_NODES
        for got, _r in list(chosen):
            if left <= 0 or len(chosen) >= count:
                break
            alt, nn, _ex = batch(banned=frozenset(l["key"] for l in got), budget=left)
            nodes += nn
            left -= nn
            if len(alt) > len(chosen):
                chosen, spread = alt, True
    packed = None                                   # None: no packing search ran; True / False: it ran and finished / was cut
    # no batch holds more prop-disjoint slips than distinct props // size: a batch at that bound is already the most there is
    bound = len({l["prop"] for l in scope_choice(eligible)[0]}) // size if no_repeat else None
    if no_repeat and 0 < len(chosen) < count and no_repeat_pack_on() and len(chosen) < bound:
        listed, complete = _enum_slips(scope_choice(eligible)[0], size, platform, et, same_match, mix, cap, screen=screen)
        best_pack, pack_done = _pack(listed, count)
        packed = complete and pack_done
        if len(best_pack) > len(chosen):
            chosen, spread = [(legs_, False) for _s, legs_ in best_pack], True
    changed = set()
    if not same_match and len(chosen) == count:
        changed = _spread_batch(chosen, eligible, platform, et, mix, screen)
    slips = []
    for k, (got, reused) in enumerate(chosen):
        got = sorted(got, key=lambda l: l["rank"])
        slips.append({"platform": platform, "entry_type": et, "legs": got, "all_hit": all_hit(got), "payout": payout(platform, et, got),
                      "same_match": len({(l["sport"], l["event"]) for l in got}) < len(got),
                      "why": why_line(got, ranked_n, k == 0, reused, spread=spread and k == 0, exact=exact and packed is not False, matched=matched)
                             + (screen.note(got) if screen else "")})
        if k in changed:
            # Keep the pricing and qualification explanations without
            # claiming the unconstrained highest-probability combination.
            slips[-1]["why"] = ("Selected another game with a similar grade to spread team risk."
                                + (" Ranked using settled results by stat and side where available." if matched else "")
                                + (screen.note(got) if screen else ""))
    autobuild_entry.audit_inputs(slips, platform, et, size, screen)
    shortage = None
    if len(slips) < count:
        shortage = _shortage(legs, cands, slips, opts, platform, size, lines, mix, same_match, no_repeat, exact, packed, screen)
    return {"slips": slips, "shortage": shortage, "search": {"nodes": nodes, "exact": exact, "node_limit": NODE_LIMIT, "pool_cap": POOL_CAP}}


FILTER_WORDS = {"side": {"over": "with Overs only", "under": "with Unders only"}, "awp_hs": "without AWPer headshot lines",
                "excluded": "after the lines this batch left out", "market": "in the chosen markets"}


def shortage_text_on():
    """Audit 2026-11-28: the shortage line named only the line rule, so legs removed by the member's side, AWPer-headshot or
    left-out filters (counted by the caller in opts["filtered"]) were reported as "Only N eligible legs ... right now"; a search
    cut at NODE_LIMIT, or a batch with no valid slip at all, still said every other valid combination was already in the batch.
    Rollback SLIP_SHORTAGE_TEXT=0 (read per build): the old wording."""
    import os
    return os.environ.get("SLIP_SHORTAGE_TEXT", "1") != "0"


def _shortage(legs, cands, slips, opts, platform, size, lines, mix, same_match, no_repeat, exact, packed, screen=None):
    new = shortage_text_on()
    label = rules.LABEL.get(platform, platform)
    by_sport = {}
    for l in cands:
        by_sport.setdefault(l["sport"], set()).add(l["event"])
    one_sport = platform == "underdog" or mix == "single"
    matches = max((len(v) for v in by_sport.values()), default=0) if one_sport else sum(len(v) for v in by_sport.values())
    dropped = any(l["book"] == platform and not line_ok(l, lines) for l in legs)    # name the rule only when it removed a leg
    rule = {"no_goblins": " without goblins", "standard": " without goblins or demons"}.get(lines, "") if dropped else ""
    if new:                                     # the member's own filters that removed a leg of this platform, named too
        f = opts.get("filtered") or {}
        words = [FILTER_WORDS["side"].get(opts.get("side")) if f.get("side") else None, FILTER_WORDS["market"] if f.get("market") else None,
                 # audit-ev-1210: the AWPer-headshot words only for a CS2 request (an NBA batch once read "... without AWPer headshot lines")
                 FILTER_WORDS["awp_hs"] if f.get("awp_hs") and "cs2" in (opts.get("sports") or ("cs2",)) else None,
                 FILTER_WORDS["excluded"] if f.get("excluded") else None]
        rule += "".join(" " + w for w in words if w)
    if len(cands) < size:
        shortage = f"{f'Only {len(cands)}' if cands else 'No'} eligible {'leg' if len(cands) == 1 else 'legs'} on {label}{rule} right now."
    elif matches < size and not same_match:
        where = f"one sport on {label}" if one_sport else label
        mw = "match" if matches == 1 else "matches"           # T18 (UI sweep 2026-11-12): "1 matches"
        tail = rule if new else ""
        shortage = (f"The eligible legs for {where}{tail} come from {matches} {mw} at most; a {size}-pick slip needs {size} different matches."
                    if one_sport else f"The eligible legs on {label}{tail} come from {matches} {mw}; a {size}-pick slip needs {size} different matches.")
    elif new and not exact and packed is not True and (mix != "mixed" or len(by_sport) >= 2):
        shortage = "Grader's search reached its limit before it found more slips with these settings."
    elif mix == "mixed" and (len(by_sport) < 2 or not slips):
        shortage = (f"Mixed sports needs legs from 2 sports; the eligible legs on {label} are all one sport right now."
                    if len(by_sport) < 2 else f"No valid mixed-sport slip could be formed from the eligible legs on {label}.")
    elif new and not slips:
        shortage = f"No valid {size}-pick slip can be formed from the eligible legs on {label}{rule} with these settings."
    elif no_repeat:
        shortage = "No props were repeated: Grader's search found no more valid slips among the unused eligible legs."
    else:
        shortage = "Every other valid combination of the eligible legs is already in this batch."
    if (screen and (exact or packed is True) and len(cands) >= size and (matches >= size or same_match)
            and (mix != "mixed" or len(by_sport) >= 2)):
        return screen.shortage(shortage, bool(slips))
    return shortage


# ---------------------------------------------------------------------------------------------------------------- adder

def _brief(l):
    return {"key": l["key"], "sport": l["sport"], "book": l["book"], "row_id": l["row_id"], "side": l["side"], "player": l["player"],
            "line": l["line"], "stat_label": l["stat_label"], "period_label": l["period_label"], "p": l["p"], "rank": l["rank"]}


def advise(slip, legs_by_key, ranked, entry_type=None, lines="all"):
    """slip: [{sport, book, row_id, side, player, team, event, stat, period}] in the member's order (never reordered).
    legs_by_key: every pool leg by key (all platforms); ranked: pool legs best first. -> [{key, notes, in_pool, rank?,
    replacement?}] one per leg, same order. lines: the member's goblin rule for what Grader suggests; a leg the member chose is never
    flagged for its line type. Each slip leg may carry line_type (the route reads it from the board), so a goblin the member added
    that is not in the pool still counts toward "at most 1 goblin"."""
    out = []
    who = lambda x: x.get("player_key") or x.get("player")
    for i, s in enumerate(slip):
        key = leg_key(s.get("book"), s.get("row_id"), s.get("side"))
        me = legs_by_key.get(key)
        notes = []
        for j, o in enumerate(slip):
            if i == j or o.get("book") != s.get("book"):
                continue
            same_player = o.get("sport") == s.get("sport") and bool(who(o)) and who(o) == who(s)
            if same_player and o.get("stat") == s.get("stat") and o.get("period") == s.get("period") and o.get("side") != s.get("side"):
                notes.append({"code": "conflict", "text": f"Conflicts with {o.get('side', '').title()} {o.get('line')} on the same prop."})
            elif same_player:
                notes.append({"code": "same_player", "text": f"{s.get('player')} is on this entry twice. One leg per player."})
            elif o.get("sport") == s.get("sport") and o.get("event") and o.get("event") == s.get("event"):
                allowed = same_match_allowed(s.get("book"), s.get("sport"))
                notes.append({"code": "same_match", "text": f"Same match as {o.get('player')}: results can move together."
                              + ("" if allowed else " PrizePicks same-match limits are in its app; Grader does not offer this.")})
        row = {"key": key, "notes": notes, "in_pool": me is not None}
        if me is not None:
            row.update(rank=me["rank"], rank_p=round(me["rank_p"], 4))
        others = [legs_by_key.get(leg_key(o.get("book"), o.get("row_id"), o.get("side"))) or _loose(o) for j, o in enumerate(slip) if j != i]
        others = [o for o in others if o and o.get("book") == s.get("book")]
        shown = me["rank_p"] if me is not None else s.get("shown")     # et-1: outside the pool, the chance the board shows for this leg
        bar = shown + REPLACE_GAIN if shown is not None else -1.0
        base = set(problems(others, s.get("book"), entry_type)) if others else set()     # what the other legs already break is theirs
        for c in ranked:                                    # best first: the first fitting leg above the bar is the answer
            # Order can incorporate matched history. A replacement still
            # needs the original gain in chance AND a better ranking score.
            if c["rank_p"] <= bar or (me is not None and order_value(c) <= order_value(me)):
                continue
            if c["book"] != s.get("book"):
                continue
            if not line_ok(c, lines):
                continue
            if (lines == "one_goblin" and c.get("line_type") == "goblin"
                    and any((o.get("line_type") or "standard") == "goblin" for o in others)):
                continue
            if c["key"] == key or any(c["key"] == o.get("key") for o in others):
                continue
            if any((c["sport"], c["pkey"]) == (o["sport"], o.get("pkey")) for o in others):
                continue
            if any((c["sport"], c["event"]) == (o["sport"], o.get("event")) for o in others):
                continue
            if s.get("book") == "underdog" and others and any(o["sport"] != c["sport"] for o in others):
                continue
            if others and set(problems([c] + others, s.get("book"), entry_type)) - base:
                continue
            row["replacement"] = _brief(c)
            break
        out.append(row)
    return out


def _loose(o):
    """A slip leg that is not in the pool, in the shape the rule checks read."""
    if not o.get("sport") or not o.get("book"):
        return None
    return {"key": leg_key(o.get("book"), o.get("row_id"), o.get("side")), "sport": o["sport"], "book": o["book"], "pkey": o.get("player_key") or o.get("player"),
            "player": o.get("player") or "", "team": o.get("team") or "", "event": str(o.get("event") or ""), "side": o.get("side"),
            "line_type": o.get("line_type") or "standard",
            "prop": (o["sport"], str(o.get("event") or ""), o.get("player_key") or o.get("player"), o.get("stat"), o.get("period"))}
