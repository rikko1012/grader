"""ap-1: a model grade and a stake on every prop a member can take.

Owner, Dec 23 2026: "we need to have every single player prop available with a model grade and stake no expectations".

WHERE. Only the copy members READ is changed: the board answer (board_body), an extra app's tab (board_body with book=) and a
line's card (card_body), each after the self-audit step. Everything that PICKS reads the untouched snapshot, so Auto-build, Slip
Studio, prop of the day, the bell, alerts, posts, the pick log and saved forecasts keep the model's own letter and stake (PG-02 stays); a
receipt keeps what the member saw beside them. A row graded here carries scout.ga, the mark every selection guard already refuses.

HOW A CHANCE IS MADE. One read per prop (event, player, stat, period), so two apps never show opposite sides of one line:
  published  the sport's own model already prints a chance at this line on any app: exactly that number
  books      the no-vig chance of the independent books at this line, or of their nearest line moved with the stat's spread
  model      a chance the model itself held back: a small weight next to a price, close to even without one
  form       the projection or average, as a typical game, against the line: a small push only
  share      single app payout with recent results. Never use an unpaired exchange ask as a probability.
  form (xf-1)  on an exchange half-line without a price pair or model, use 20 verified NBA/NFL full games and no stake
  usual      no directional evidence: keep the offer for research without a pick
Weights fitted on games before Dec 1, 2026 and checked on games after it (cs2_scout_ops/logs/grade_all_1223/weights.py): next to a
book price the held model chance earned 0.11 of 0.85 in the NBA and nothing in the NFL. See MODEL_VERSIONS.md "ap-1".

PROJECTION (ap-2). One number per prop beside the new grades: our projection drawn to the centre the prices imply (PULL), as a typical
game (half the results above, half below). On finished lines it missed by less than our number alone in every sport with prices, and
it is always on the side of the pick. Where a price is within NEAR of even it says nothing about the side; the projection decides.

LETTER. The sport's own bands on min(p, p x payout / standard payout): a long payout never raises a letter, a short one lowers it.
D is new: the app offers one side only and that side is less likely than not. STAKE: the owner's table (Nov 30: "Every prop, Leans
0.5U"); long payouts and D are smaller.

NOT GRADED (facts, not opinions): a started or finished game, a player ruled out, an unconfirmed start time, a line with no side
offered. Off switch: SCOUT_GRADE_EVERY=0 on cs2-scout (the answers are then the same objects as before); scout_flags turns it on.

AP-3 also touches rows a new sport's own model graded, in this member copy only (see "ap-3" below and in MODEL_VERSIONS.md): the college
basketball chance as far as it stood up on finished lines, the payout in the hockey and college letters, half a unit at most on college
football. Each part has its own off switch.

STD-1 (owner, Dec 23 2026: "make sure we are grading off standard line for all sports not demons, goblins or alt lines"). The letter and
the stake belong to a prop's standard line (standard_line.py). Any other line of the prop keeps its own chance and names that grade
("Graded at 6.5 \u00b7 C"). In every sport a letter also counts what its side pays: Underdog's 0.62x Under is no "A+". Off:
SCOUT_STD_LINE=0, SCOUT_LETTER_PAYS=0.

LP-1 (Dec 24 2026): football's longest reception, rush and completion are read as yards, at their typical game. Off: SCOUT_LONGEST=0.
A graded row names the book prices its chance was made with. Off: SCOUT_PRICES_SAID=0."""
import collections
import itertools
import json
import math
import os
import re
import sys
import threading
import time
import unicodedata
from collections import namedtuple
from datetime import date, datetime, timezone
from functools import lru_cache
from time import perf_counter, thread_time                             # its own name: tests replace this module's clock

import dota_funding
import standard_line
import workspace_points
import offer_sizing
from history_point import derived_forecast, offer_stats, period_forecast

VERSION = "ap-3"
MARK = "ga-1"                       # the existing "display grade" mark: never a slip leg, alert or build by itself
SIDES = ("over", "under")
WORD = {"over": "Over", "under": "Under"}
STANDARD_DECIMAL = 1.87             # -115, the price the letter bands are built on

# letter bands (gradecore/cal_tier CUTS, grader.grade_from_p, gradecore/policy.LETTER_CUTS) and the owner's stake table
_SPORTS = (("A", .60), ("B", .5559), ("C", .5345))
_ESPORTS = (("A+", .80), ("A", .74), ("A-", .68), ("B+", .63), ("B", .57), ("B-", .55))
_OTHER = (("A+", .72), ("A", .66), ("A-", .62), ("B+", .585), ("B", .55))
CUTS = {"nba": _SPORTS, "nfl": _SPORTS, "cs2": _ESPORTS, "lol": _ESPORTS, "dota": _ESPORTS}
_ST_SPORTS = {"A+": 1.0, "A": 1.0, "A-": 1.0, "B": .5, "C": .5}
_ST_OTHER = {"A+": 3.0, "A": 2.0, "A-": 1.5, "B+": 1.0, "B": .5, "B-": .5}
LEAN_STAKE, D_STAKE = .5, .1

# ap-3 (cs2_scout_ops/logs/night_1223/models/skeptic). WIDTH: the part of the chance's log-odds that stood up on finished lines (college
# basketball, 1,753 lines of Dec 14-19: said 60.8%, won 51.5%); the side never changes. PAID: the letter counts what the side pays (54
# hockey "A+" Unders paid 0.65x), and only ever goes down. HALF: at most half a unit (lettered football lines won 26 of 81).
WIDTH = {"cbb": .13}                 # off: SCOUT_CBB_WIDTH=0
PAID = ("nhl", "cbb", "cfb")         # off: SCOUT_NEWSPORT_PAID=0; SCOUT_NEWSPORT_HONEST=0 turns off WIDTH and PAID together
HALF = ("cfb",)                      # off: SCOUT_CFB_HALF=0
RANK = ("A+", "A", "A-", "B+", "B", "B-", "C", "Lean", "D")


_ENV_CACHE = threading.local()
_COLD_FAST_SWITCH = "SCOUT_COLD_BOARD_FAST_0101"


def cold_fast_on():
    """G9 (SCOUT_COLD_BOARD_FAST_0101, default on; "0" = exact prior behavior): cache env flags per build(),
    cache +00:00 timestamps in _utc_epoch, reuse single-pass decoded rows on <=8 MB boards, and avoid
    re-grading/re-encoding standard-line pointer rows on non-primary boards."""
    flags = getattr(_ENV_CACHE, "flags", None)
    if flags is not None:
        return True
    return os.environ.get(_COLD_FAST_SWITCH, "1").strip().lower() not in ("0", "false", "no", "off")


def _on(name):
    flags = getattr(_ENV_CACHE, "flags", None)
    if flags is not None:
        hit = flags.get(name)
        if hit is not None:
            return hit
        val = os.environ.get(name, "1").strip().lower() not in ("0", "false", "no", "off")
        flags[name] = val
        return val
    return os.environ.get(name, "1").strip().lower() not in ("0", "false", "no", "off")


def width(sport):
    """The part of the log-odds kept, or None where the sport's chance is shown as its model made it."""
    return WIDTH.get(sport) if sport in WIDTH and _on("SCOUT_NEWSPORT_HONEST") and _on("SCOUT_CBB_WIDTH") else None


def paid(sport):
    return sport in PAID and _on("SCOUT_NEWSPORT_HONEST") and _on("SCOUT_NEWSPORT_PAID")


def half(sport):
    return sport in HALF and _on("SCOUT_CFB_HALF")


def agree(sport):
    return sport in AGREE and _on("SCOUT_NBA_AGREE")


def one_on():
    """one-1 (owner order Dec 25, 2026): one chance for one player, stat, period and line, whatever app lists it. Off: SCOUT_ONE_CHANCE=0."""
    return _on("SCOUT_ONE_CHANCE")


# what a row takes over from the row its line is read from: the pick, its chance, letter and stake. Its price, payout and break-even stay
ONE = ("side", "p_side", "p_over", "p_under", "p_push", "shown", "chance_basis", "uncalibrated", "grade", "letter_held", "model_grade", "units",
       "units_model", "no_stake", "stake_reason", "validation")
# CS2 ranks the shared pick in the original model's P1 band. An uncalibrated
# donor must also clear the recipient's old raw chance, even for equal displays.
_CS2_ONE = ONE + ("p_raw",)
_FIRST = {"prizepicks": 0, "underdog": 1}
_NONE, _TEXTS = object(), {}
_LETTER = ONE.index("grade")


def _shared(v):
    """The same few sentences stand on every row: kept once (at most 512 of them)."""
    if type(v) not in (str, dict):
        return v
    k = v if type(v) is str else json.dumps(v, sort_keys=True, default=str)
    if len(_TEXTS) > 512:
        _TEXTS.clear()
    return _TEXTS.setdefault((type(v), k), v)


def pays_on():
    """std-1: every sport's own letter counts what its side pays where that is less than a standard pick."""
    return _on("SCOUT_LETTER_PAYS")


SHORT = .97                          # of a standard pick's payout (Underdog 1.0x, a book's -115): below it the letter counts the price


def reread(sport):
    """Members read this sport's own chance or letter through ap-3 / std-1; with the switches at 0 every path below is the one of before."""
    return width(sport) is not None or paid(sport) or pays_on() or standard_line.on()


def soft(rec, po, both=False, read=None, now=None):
    """A new sport's own chance of Over as it is shown: drawn to even, or where one side is offered to what that side pays. both: another
    app offers both sides of this very line; then it is read as that one, so one prop never shows two chances at one line. read: the prop's
    other lines, so that a one-sided line never says the reverse of a two-sided one (_in_order)."""
    k = width(rec.get("sport"))
    if k is None:
        return po
    one = [s for s in SIDES if _side(rec, s)]
    at = 0.
    if not both and len(one) == 1:
        now = time.time() if now is None else now
        if read is not None:
            single = read.fallback(rec["offer"]["line"], rec, one[0], now)
            if single:
                at = _logit(single[3][0]) * (1 if single[1] == "over" else -1)
        elif _price_source(rec) not in EXCHANGES and _price_input(rec, now)[2]:
            at = _logit(_share(rec, one[0])[0]) * (1 if one[0] == "over" else -1)
    po = _sig(at + k * (_logit(po) - at))
    return po if both or len(one) != 1 else _in_order(read, rec["offer"]["line"], po)


def _in_order(read, line, po):
    """Over 16.5 is never less likely than Over 17.5: a one-sided line's chance stays on its side of the shown chance of every line of the
    prop that is offered both ways. Only where the sport's chances are drawn in (WIDTH): there the two kinds are drawn to different marks. With std-1 on
    such a line has no letter, so only its printed chance moves; without it a D can become a Lean. A rule of order, not measured on results.
    Off: SCOUT_CBB_ORDER=0."""
    k = width(read.sport) if read is not None and _on("SCOUT_CBB_ORDER") else None
    for x in read.both if k is not None else ():
        model = read.model.get(x)
        if model and model[1] and x != line:
            po = (max if x > line else min)(po, _sig(k * model[0]))
    return po


# a hold that states a fact about the game or the player, never an opinion about the line
FACTS = frozenset(("Ruled out", "Injured reserve", "Check start time", "Short sets", "Suspended", "Not in the lineup"))
# (weight of the book price, weight of a held model chance beside it, weight of a held model chance alone)
WEIGHTS = {"nba": (.72, .11, .30), "nfl": (.92, .03, .15)}
WEIGHT = (.80, .15, .35)
# NBA: where the books price a side at 58% or more and the app still pays the standard price, that side won 46-57% of 700 later
# lines (the app's line is the newer one), so the chance is drawn in towards 60% and the letter stops at B
CROWDED = {"nba": (.58, .02, .06)}
# NBA, a line graded from book prices and our held model: a letter only where the model is on the same side. Dec 1-20 (3,651 letters): 56.9%
# won with it, 48.7% against it; before Dec 1 57.5% and 56.1% (cs2_scout_ops/logs/night_1223/models/nba). Off: SCOUT_NBA_AGREE=0
AGREE = frozenset(("nba",))
EXCHANGES = ("polymarket", "kalshi", "novig")
_PAYOUT_APPS = {"underdog": "Underdog", "prizepicks": "PrizePicks", "fanduel": "FanDuel", "draftkings": "DraftKings",
                "betrivers": "BetRivers", "unibet_au": "Unibet", "bovada": "Bovada", "dabble": "Dabble"}
ESTIMATE = "Model estimate"
# how much a typical game one spread over the line is worth (logit), fitted to Dec 1 and held well under the fit where lines are few
FORM_SLOPE = {"nba": .24, "nfl": .20, "nhl": .50, "soccer": .50, "cs2": .12, "lol": .12, "tennis": .12}
FORM = .08                          # other sports, CS2, LoL and tennis: own results won 48-51% of later lines, so form alone never earns a letter
PULL = .80                          # the share of the prices' centre in the projection (.7 to .85 did best in NBA, NFL and LoL)
NEAR, NEAR_OFF = .015, ("nfl",)     # a price this close to even picked the winner 47-52% of the time where the projection disagreed (NFL: 54%)
CLAMP = 1.5                         # own results count to this many spreads from the line: the best letter an average alone can give
SHARE_K = 80.                       # a 17-for-20 player went Over the next line 57% of the time: 20 games weigh 1 in 5

# how far one result lands from its line (median size -> standard deviation), 150,000 settled lines
_COUNT = ((.3, .7), (.5, .8), (1.5, 1.4), (2.5, 1.8), (4., 2.3), (6.5, 3.1), (9., 4.2), (12., 5.4), (19.5, 7.4), (28., 8.0),
          (45., 10.), (75., 13.5), (150., 22.))
_YARDS = ((1.5, 10.), (4., 13.), (7., 16.), (12., 19.), (20., 25.), (32., 27.), (48., 31.), (73., 42.), (100., 50.), (180., 72.),
          (240., 73.), (320., 80.))
_PASSES = ((13., 6.1), (20., 7.6), (33., 10.7), (49., 15.9), (71., 23.3), (100., 32.))
# football's longest plays (one play, in yards, read with the yards table): the share of a player's average their typical game reaches, 1,969
# player games of NFL weeks 4 to 14, 2026. A few long plays lift the average, and the apps set the line at the typical game
LONGEST = {"longest_reception": .85, "longest_rush": .83, "longest_completion": .95}


def enabled():
    flags = getattr(_ENV_CACHE, "flags", None)
    if flags is not None:
        hit = flags.get("__enabled__")
        if hit is not None:
            return hit
        val = os.environ.get("SCOUT_GRADE_EVERY", "").strip().lower() in ("1", "true", "yes", "on")
        flags["__enabled__"] = val
        return val
    return os.environ.get("SCOUT_GRADE_EVERY", "").strip().lower() in ("1", "true", "yes", "on")


RESEARCH_ONLY_REASONS = ("missing_history", "pair_research", "unmatched_forecast", "model_zero")


def _zero_unsupported():
    """Missing samples, unconfirmed events and unjoined forecasts are research."""
    return _on("SCOUT_ZERO_UNSUPPORTED_HISTORY")


def _supported_stake(rec, original):
    if not isinstance(rec, dict):
        return rec
    s = rec.get("scout") or {}
    source = original or rec
    raw = source.get("scout") or {}
    period = s.get("ga") == MARK and bool(raw.get("period_forecast") or s.get("period_forecast"))      # sm-1p: a projection for research, never a stake, whatever the switch below says
    if not (_num(s.get("units")) and s["units"] > 0 and (period or _zero_unsupported()) and enabled()):
        return rec
    usual = s.get("ga") == MARK and s.get("ap") == "usual" and not _num(s.get("projection"))
    # The every-line adapter itself adds research_only and slip_ok=False.
    # Require an original source restriction here, not one it just manufactured.
    research = source.get("slip_ok") is False and any(source.get(k) is True for k in
                                                       ("research_only", "inventory_only", "view_only"))
    # Identity-only results can be useful on the card when the book and
    # schedule disagree. They never establish the fixture or its stake.
    h = rec.get("history")
    prior = isinstance(h, dict) and h.get("prior_only") is True
    # The new-sport service explicitly marks an unjoined publication. A history
    # or a price can still inform research but neither supplies a native stake.
    # Do not infer that status from a compact document omitting a revision.
    dota = source.get("sport") == "dota"
    unmatched = (research and not raw.get("forecast_at") and
                 (raw.get("read_rev") == "no-forecast" or (dota and raw.get("read_rev") == "history-only")))
    # A dated Dota forecast includes an allocation from the native worker.
    # The board layer may add a letter but must never turn an explicit zero
    # into a recommendation. Do not use its own synthetic zero as evidence.
    allocation = raw.get("units_model") if _num(raw.get("units_model")) else raw.get("units")
    # offer_sides clears units to None if only the opposite side is on
    # sale. It clears units_model only when that key already exists. The
    # every-line estimate must not turn either representation into 0.1U.
    fact = raw.get("offer_fact")
    unavailable = (isinstance(fact, dict) and fact.get("actionable") is False
                   and fact.get("kind") in ("side_not_offered", "model_side_not_offered"))
    zero = (unavailable or raw.get("no_stake") == "model_zero" or
            (dota and raw.get("forecast_at") and raw.get("model_version") and
             (not _num(allocation) or allocation <= 0)))
    # The raw line can permit manual entry even though the native model
    # picked the unavailable side. A fallback reading still needs its own
    # evidence. Check the explicit windows below, never a compact omission.
    # A compact board can omit the history for a verified dated sport
    # forecast. A held probability can leave its date and projection on a
    # fallback Lean. Check its windows on the first pass before research
    # flags exist on the input. Keep the independent letter policy intact.
    counted_empty = (isinstance(h, dict) and isinstance(h.get("l10"), dict)
                     and h["l10"].get("n") == 0)
    held_lean = (s.get("source_hold") == "chance_withheld"
                 and s.get("ap") == "form" and s.get("grade") == "Lean")
    derived = (s.get("ga") == MARK and s.get("ap") and rec.get("research_only") is True
               and rec.get("slip_ok") is False and
               (counted_empty or held_lean or s["ap"] in ("payout", "books") or not raw.get("forecast_at")
                or source.get("research_only") is True))
    if not usual and not research and not prior and not zero and not derived:
        return rec
    for model in (s, raw):
        own = model.get("units_model", model.get("units") if not model.get("ap") else None)
        if not prior and not zero and _num(own) and own > 0:
            return rec
    # A sum of separate estimates for two players is not a joint model allocation.
    pair = (research and rec.get("sport") in ("nba", "nfl") and rec.get("inventory_only") is True
            and str((rec.get("market") or {}).get("stat") or "").startswith("pp_combo_"))
    # A compact record can omit history entirely. Require explicit empty samples on this exact offer.
    # Listed history and an independent form grade can exist with no native
    # forecast. Attaching a late game log must not switch on a display stake.
    # Reuse the same research reason so re-tracking and both card clients
    # preserve personal tracking, without creating an automatic allocation.
    inventory = (research and source.get("sport") in ("nba", "nfl")
                 and source.get("inventory_only") is True and not source.get("price_ladder_only")
                 and raw.get("read_rev") == "line-only" and not raw.get("forecast_at"))
    blocked = pair or prior or unmatched or zero or inventory or period
    if not blocked and (not isinstance(h, dict) or _num(h.get("avg")) or h.get("recent")):
        return rec
    for window in (() if blocked else ("l5", "l10", "l20")):
        sample = h.get(window, False)
        if sample is not None and not (isinstance(sample, dict) and sample.get("n") == 0
                                       and all(sample.get(k, 0) == 0 for k in ("over", "under", "push"))):
            return rec
    # Keep the chance and letter available for research. No claim of a model allocation or slip eligibility.
    # A missing sample is the most specific warning on a manual research
    # card. Keep it if the opposite side is missing as well.
    if (unavailable and not dota and isinstance(h, dict) and not h.get("recent") and not _num(h.get("avg"))
            and all(k in h and (h[k] is None or (isinstance(h[k], dict) and h[k].get("n") == 0))
                    for k in ("l5", "l10", "l20"))):
        unavailable = zero = False
    if inventory and isinstance(h, dict) and (h.get("recent") or _num(h.get("avg"))
            or any(isinstance(h.get(w), dict) and h[w].get("n") for w in ("l5", "l10", "l20"))):
        unmatched = True
    reason = ("model_zero" if zero else "pair_research" if pair else
              "unmatched_forecast" if unmatched and not prior else "missing_history")
    detail = ("The model's side is unavailable on this offer." if unavailable else
              "The model assigned no stake to this line." if zero else
              "This player pair has no joint model allocation." if pair else
              "Player history only. Match details are unverified." if prior else
              derived_forecast.research(raw.get("period_forecast") or s.get("period_forecast")) if period else
              "Research only. No sport model forecast matches this offer." if unmatched else
              "No verified recent sample or player projection for this market." if usual else
              "No verified recent sample for this market.")
    scout = dict(s, units=0.0, no_stake=reason,
                 stake_reason=detail + " Stake 0U.")
    if zero:
        scout["units_model"] = 0.0
    if inventory and isinstance(s.get("validation"), dict) and s["validation"].get("kind") == "every_prop":
        scout["validation"] = dict(s["validation"], label="Research grade")
    scout.pop("featured", None)
    out = dict(rec, scout=scout, slip_ok=False, research_only=True)
    if (original or {}).get("manual_track") is True:
        out["manual_track"] = True
    if isinstance(rec.get("parity"), dict) and "sizes_pct" in rec["parity"]:
        out["parity"] = {k: v for k, v in rec["parity"].items() if k != "sizes_pct"}
    return out


def _num(x):
    return type(x) in (int, float) and math.isfinite(x)


def _logit(p):
    p = min(.995, max(.005, p))
    return math.log(p / (1 - p))


def _sig(x):
    return 1 / (1 + math.exp(-x))


def _phi(x):
    return .5 * (1 + math.erf(x / 1.4142135623730951))


def _probit(p):
    p = min(.995, max(.005, p))
    lo, hi = -3., 3.
    for _ in range(26):
        m = (lo + hi) / 2
        if _phi(m) < p:
            lo = m
        else:
            hi = m
    return (lo + hi) / 2


def _interp(table, x):
    if x <= table[0][0]:
        return table[0][1]
    for (a, u), (b, v) in zip(table, table[1:]):
        if x <= b:
            return u + (v - u) * (x - a) / (b - a)
    a, u = table[-1]
    return u * x / a


_SEGMENTS = {
    offer_stats.PASS_20: 4, "q25_pass": 4, offer_stats.PASS_30: 4,
    "q5_rush": 4, "q1_reception": 4,
    "h25_rush": 2, "h25_rec": 2, "h100_pass": 2,
}


def _is_yards(stat, label=""):
    if stat in _SEGMENTS:
        return False
    t = f"{stat} {label}".lower()
    return "yd" in t or "yard" in t


def _longest(stat):
    """A longest play's typical game as a share of the average, None for any other stat. Off: SCOUT_LONGEST=0."""
    if isinstance(stat, str) and stat not in LONGEST:
        return None
    return LONGEST.get(stat) if _on("SCOUT_LONGEST") else None


def _signed(sport, stat):
    return sport == "nhl" and stat == "plus_minus"


def _spread_table(sport, stat, size, label):
    if _is_yards(stat, label) or _longest(stat):
        return _YARDS
    if sport == "soccer" and "pass" in str(stat).lower() and size >= 10:
        return _PASSES
    return _COUNT


def spread(sport, stat, size, label=""):
    """The standard deviation of one result around a line of this size."""
    if _signed(sport, stat):
        # Regular-season skater games observed before Dec 13 2026 (n=48,597).
        # A differential can land on either side of zero, independent of line size.
        return 1.2
    # _interp already floors sizes below the first knot.
    return _interp(_spread_table(sport, stat, size, label), size)


REC_EXTRA = .04                      # ap-3: receptions spread less than other counts. Off: SCOUT_NFL_REC_SPREAD=0


def _extra(sport, stat):
    """The spread of a count beyond a Poisson one: var = m + x m^2 (0.09 measured on low counts of all sports; NFL receptions 0.04)."""
    return REC_EXTRA if stat == "rec" and sport == "nfl" and _on("SCOUT_NFL_REC_SPREAD") else .09


def _counts(line, sport, stat, label):
    """Use the count model for low nonnegative counts and all NFL receptions."""
    if _signed(sport, stat):
        return False
    return (line < 7 or _extra(sport, stat) != .09) and not _is_yards(stat, label) and not _longest(stat)


def _count_over(m, line, r, top, ratios=None):
    q = r / (r + m)
    p = q ** r
    tot = 0.
    if ratios is None:
        k = 0
        while k <= top:
            tot += p
            p *= (k + r) / (k + 1) * (1 - q)
            k += 1
    else:
        for ratio in ratios:
            tot += p
            p *= ratio * (1 - q)
    push = 0.
    if line == top:                                      # a whole number: results on the line are given back
        push = p / ((top + r) / (top + 1) * (1 - q)) if top >= 0 else 0.
        tot -= push
    return min(.995, max(.005, (1 - tot - push) / max(1e-9, 1 - push)))


def _over(mean, line, sport, stat, label, *, count_tail=False):
    """P(result over line) for a prop whose centre is `mean`: a count model on low lines, a normal one above."""
    if sport == "nfl" and stat in _SEGMENTS:
        # A number of qualifying quarters/halves has finite support. The
        # yard threshold in the description is never the unit of this bet.
        n = _SEGMENTS[stat]
        q = max(0., min(1., mean / n))
        mass = [math.comb(n, k) * q**k * (1 - q)**(n-k) for k in range(n+1)]
        over = sum(w for k, w in enumerate(mass) if k > line)
        under = sum(w for k, w in enumerate(mass) if k < line)
        return over / (over + under) if over + under else .5
    if count_tail or _counts(line, sport, stat, label):
        m = max(mean, .01)
        if count_tail and line >= 256:
            # Only reachable from a sub-7 count anchor, so _centre is at
            # most 32. Even the variance bound puts this conditional tail
            # below our .005 floor. Never loop to an untrusted target.
            return .005
        return _count_over(m, line, 1 / _extra(sport, stat), math.floor(line))
    mean *= _longest(stat) or 1.
    return _phi((mean - line) / spread(sport, stat, max(line, mean), label))


def _over_at(mean, source, line, sport, stat, label):
    """Move a price across the small-count boundary without a jump up.

    The calibrated families need not meet at seven. Only intervene when
    their adjacent survival chances are reversed for this exact centre.
    Never change an anchor price, or compare a game to a different period.
    """
    # When a Gaussian price implies a negative location, the growth of
    # the spread with the target can outweigh the extra yard. Similarly,
    # soccer passes switch spread tables at ten. Fix the scale to the
    # source in those two cases. A count anchor retains its own tail.
    if ((mean < 0 or (sport == "soccer" and "pass" in str(stat).lower() and mean < 10))
            and _on("SCOUT_CURVE_ORDER")):
        if _counts(source, sport, stat, label):
            return _over(mean, line, sport, stat, label, count_tail=line >= 7)
        scale = mean * (_longest(stat) or 1.)
        return _phi((scale - line) / spread(sport, stat, max(scale, source), label))
    if ((source < 7) != (line < 7) and _on("SCOUT_CURVE_ORDER")
            and _counts(6.5, sport, stat, label) and not _counts(7., sport, stat, label)
            and not (sport == "nfl" and stat in _SEGMENTS)
            and _over(mean, 6.5, sport, stat, label) < _over(mean, 7., sport, stat, label)):
        if source < 7:
            return _over(mean, line, sport, stat, label, count_tail=True)
        # Continue the Gaussian on the easier side with its boundary
        # spread, so the cumulative probability cannot turn back down.
        return _phi((mean - line) / spread(sport, stat, max(mean, 7.), label))
    return _over(mean, line, sport, stat, label)


def _centre(p, line, sport, stat, label):
    """The centre a chance `p` at `line` implies (inverse of _over)."""
    if _counts(line, sport, stat, label):
        segment = sport == "nfl" and stat in _SEGMENTS
        lo, hi = (0., _SEGMENTS[stat]) if segment else (.01, max(4., line * 4 + 4))
        # Only the mean changes between steps. Keep the count factors local
        # to this inversion, with the same floating-point operation order.
        # The search stays above .01. Bound the temporary table even for a
        # malformed count and use the normal forward call outside that range.
        ratios = None
        if not segment and sport in ("nba", "nfl") and 0 <= line < 64:
            r, top = 1 / _extra(sport, stat), math.floor(line)
            ratios = tuple((k + r) / (k + 1) for k in range(top + 1))
        for _ in range(24):
            m = (lo + hi) / 2
            chance = _count_over(m, line, r, top, ratios) if ratios is not None else _over(m, line, sport, stat, label)
            if chance < p:
                lo = m
            else:
                hi = m
        return (lo + hi) / 2
    z = _probit(p)
    factor = _longest(stat) or 1.
    if line <= 0 or z <= 0 or _signed(sport, stat):
        return (line + z * spread(sport, stat, line, label)) / factor

    # _over uses the larger of the line and the scaled mean for spread.
    # Above even, solve x - line = z * spread(x) in the first segment
    # containing a root. Freezing spread at the line understates Overs.
    knots = _spread_table(sport, stat, line, label)
    if knots is _COUNT and line < 10 and sport == "soccer" and "pass" in str(stat).lower():
        # The spread jumps at 10. Use the nearer (left) solution if one
        # exists strictly before the jump. Otherwise cross onto passes.
        if 10 - line <= z * _interp(_COUNT, 10):
            knots = _PASSES
    x, u = line, _interp(knots, line)
    for y, v in knots:
        if y <= x:
            continue
        if y - line >= z * v:
            centre = x + (line - x + z * u) / (1 - z * (v - u) / (y - x))
            return centre / factor
        x, u = y, v
    # The continuation past the final knot is proportional. Even at
    # _probit(.995), z times the largest terminal slope is below one.
    return line / (1 - z * knots[-1][1] / knots[-1][0]) / factor


# Several lines can use exactly the same probability and source number.
# Only the inverse calculation is shared, never the choice of source or
# the move to a target number. Switch-dependent stats bypass this cache.
_fixed_centre = lru_cache(maxsize=1024, typed=True)(_centre)


_EVEN = {}


def typical(mean, line, sport, stat, label):
    """An average as a typical game (half above, half below): on low counts the average sits above it (0.6 assists a game is 0 in most), and
    so does the average longest play."""
    if sport == "nfl" and stat in _SEGMENTS:
        return max(0., min(_SEGMENTS[stat], mean))
    if line <= 0 or not _counts(line, sport, stat, label):
        return mean * (_longest(stat) or 1.)
    k = line, _extra(sport, stat)                            # the same spread as the chance, or the projection lands across the pick
    if k not in _EVEN:
        _EVEN[k] = line / _centre(.5, line, *(("", "", "") if k[1] == .09 else (sport, stat, label)))
    return mean * _EVEN[k]


# ------------------------------------------------------------------------------------------------------------ one row's facts
@lru_cache(maxsize=4096)
def _utc_epoch(s):
    """A board repeats a few explicit UTC times across thousands of offers."""
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def _epoch(s):
    try:
        if type(s) is str and len(s) <= 48 and (s.endswith("Z") or (cold_fast_on() and s.endswith("+00:00"))):
            return _utc_epoch(s)
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def _side(rec, side):
    o = (rec.get("offer") or {}).get(side)
    return o if isinstance(o, dict) and o.get("offered") else None


def _american(a):
    return None if not _num(a) or abs(a) < 100 else 1 + (a / 100 if a > 0 else 100 / -a)


def as_offered(rec):
    """ESPN's DraftKings lines come without an offered side: "3+" is an Over, a line has both. Read that way here (a new dict; the
    row's own offer block is never sent changed, so nothing can add it to a slip). Any other row = itself."""
    o, x = rec.get("offer") or {}, rec.get("extra") or {}
    if not (isinstance(x, dict) and x.get("reference_only")) or _side(rec, "over") or _side(rec, "under"):
        return rec
    listed = [d for d in map(_american, o.get("reported_prices") or ()) if d]
    known = o.get("price_side_known") is True
    off = {"offered": False, "payout": None, "price": None}
    if o.get("reference_kind") == "milestone":
        a = _american(o.get("price_over")) or (listed[0] if listed else None)
        sides = {"over": {"offered": True, "payout": None, "price": a}, "under": off}
    else:                                                    # which price is whose is not said: the shorter one, so a letter is never too high
        short = min(listed) if listed else None
        sides = {s: {"offered": True, "payout": None, "price": _american(o.get("price_" + s)) if known else None, "short": short}
                 for s in SIDES}
    return dict(rec, offer=dict(o, **sides))


def _fantasy(stat, label):
    return isinstance(stat, tuple) or stat in offer_stats.FANTASY or "fantasy" in str(stat).lower() or "fantasy" in str(label).lower()


def _stat_key(rec, m):
    """Fantasy scoring belongs to an app. Identical numbers can settle differently."""
    stat = m.get("stat")
    if _fantasy(stat, m.get("stat_label")):
        return (stat, (rec.get("offer") or {}).get("platform"))
    return stat


@lru_cache(maxsize=512)
def _game_identity(event, start, team, opponent, a, b):
    # Canonical event identity only. A site's earlier offer lock is not
    # a different kickoff. Team order and equivalent UTC offsets do not matter.
    team, opponent, a, b = (x.strip().upper() for x in (team, opponent, a, b))
    if a and b:
        other = b if team == a else a if team == b else None
        if other is None or (opponent and other != opponent):
            opponent = opponent, min(a, b), max(a, b)
        else:
            opponent = other
    return event, _epoch(start), team, opponent


def _verified_game(sport, ev, pl):
    if sport not in ("nba", "nfl"):
        return None
    event = ev.get("id")
    if not isinstance(event, str) or not event.startswith(sport + ":espn:") or not event[9:].isdecimal():
        return None
    teams = ev.get("teams")
    a, b = teams if isinstance(teams, (list, tuple)) and len(teams) == 2 else ("", "")
    return _game_identity(event, str(ev.get("start_utc") or ""), str(pl.get("team") or ""),
                          str(pl.get("opponent") or ""), str(a), str(b))


def prop_key(rec):
    m, pl, sport = rec.get("market") or {}, rec.get("player") or {}, rec.get("sport")
    key = pl.get("key")
    # CS2's display key strips punctuation and all non-Latin letters. A collision
    # here would skip person() entirely, including for the slip and quote paths.
    if sport == "cs2":
        key = (key, str(pl.get("id") or ""), _name(sport, pl.get("name") or ""))
    elif sport == "dota" and pl.get("source_id"):
        key = (key, str(pl["source_id"]))
    elif pl.get("id") and pl["id"] != key and (proof := _person_id(sport, pl)) and proof != key:
        key = (key, proof)
    elif not key:
        offer = rec.get("offer") or {}
        norm = _name(sport, pl.get("name") or "")
        key = pl.get("id") or ((pl.get("team"), norm) if norm else (offer.get("platform"), offer.get("offer_id")))
    elif not pl.get("id") and not str(pl.get("name") or "").isascii() and not _person_id(sport, pl):
        key = (key, _name(sport, pl["name"]))
    ev = rec.get("event") or {}
    game = _verified_game(sport, ev, pl)
    if game:
        key = key, game
    return (ev.get("id"), key, _stat_key(rec, m), m.get("period"))


_NAMES, _GROUPS = {}, {}
_SUFFIX = re.compile(r"[ ,]+(jr|sr|ii|iii|iv|v)\.?$", re.I)


_HANDLES = frozenset(("cs2", "dota", "lol", "valorant", "cod"))
_SOURCES = {
    "cfb": "cfb:espn:", "cbb": "cbb:espn:", "wnba": "wnba:espn:", "mlb": "mlb:mlb:", "nhl": "nhl:nhl:",
    "nba": "nba:player:espn:", "nfl": "nfl:player:espn:", "soccer": "soccer:player:espn:",
    "tennis": ("atp:player:espn:", "wta:player:espn:"), "valorant": "valorant:vlr:", "cod": "cod:breakingpoint:",
}


def _person_id(sport, pl):
    """A source identity can veto a name match. Two different books' listing IDs cannot."""
    if sport == "dota":
        return str(pl.get("source_id") or "")
    if sport in ("cs2", "lol"):
        return str(pl.get("id") or "")
    prefix = _SOURCES.get(sport)
    if prefix:
        for value in (pl.get("id"), pl.get("key")):
            if isinstance(value, str) and value.startswith(prefix) and not value.endswith(":"):
                return value
    return ""


def person(rec, bindings=None):
    """The same player under another app's spelling ("Dierre Hill" and "Dierre Hill Jr."): name without its suffix, team, start and
    prop. Only the numbers of the two are shared; nothing else about either row changes. None where the team or start is missing."""
    pl, ev, m, sport = rec.get("player") or {}, rec.get("event") or {}, rec.get("market") or {}, rec.get("sport")
    name, team, start = pl.get("name"), str(pl.get("team") or "").strip().upper(), _epoch(ev.get("start_utc"))
    if not name or not team or start is None or " + " in name:
        return None
    norm, start = _name(sport, name), int(start // 600)
    if not norm:
        return None
    identity = _person_id(sport, pl)
    game = _verified_game(sport, ev, pl)
    # Keep a provider-only spelling connected to the same verified player.
    # Scope the binding to this pass, never a previous slate or another team.
    if sport in _HANDLES or bindings is None:
        if identity:
            norm = (norm, identity)
        if game:
            norm = (norm, game)
    else:
        group = norm, team, start
        if identity and bindings.setdefault(group, identity) != identity:
            bindings[group] = None
        if bindings.get(group, "") is None:
            if not identity:
                return None
            norm = (norm, identity)
        if sport in ("nba", "nfl"):
            # Keep provider spellings and the ten-minute schedule tolerance
            # unless two canonical fixtures disagree. The existing second
            # pass also detaches an ambiguous alias encountered first.
            fixture = ("game", group)
            if game and bindings.setdefault(fixture, game) != game:
                bindings[fixture] = None
            if bindings.get(fixture, "") is None:
                if not game:
                    return None
                norm = (norm, game)
    return norm, team, start, _stat_key(rec, m), m.get("period")


def _plain(name):
    # Fold Latin accents without throwing away entire alphabets or leaving
    # e.g. two different Cyrillic names with only their common jersey number.
    text = _SUFFIX.sub("", unicodedata.normalize("NFKC", str(name)).strip()).casefold()
    if text.isascii():
        return re.sub(r"[^a-z0-9]", "", text)
    return "".join(unicodedata.normalize("NFKD", c)[0] if unicodedata.name(c, "").startswith("LATIN ") else c
                   for c in text if c.isalnum() or unicodedata.category(c).startswith("M"))


def _name(sport, name):
    """One key per player name: no accents, dots or suffix; the verified spelling groups of the NBA and NFL count as one."""
    key = _NAMES.get((sport, name))
    if key is None:
        if len(_NAMES) > 20000 or not _GROUPS:
            _NAMES.clear()
            _GROUPS.update({"": ""})
            try:
                import workspace_books
                for g in json.loads(workspace_books._ALIAS_FILE.read_text(encoding="utf-8")).get("groups") or ():
                    _GROUPS.update({_plain(n): _plain(g[0]) for n in g})
            except (OSError, ValueError):
                pass
        key = unicodedata.normalize("NFKC", str(name)).strip().casefold() if sport in _HANDLES else _plain(name)
        key = _NAMES[sport, name] = _GROUPS.get(key, key) if sport in ("nba", "nfl") else key
    return key


def _own(sc, sport=None):
    """The sport's own chance of Over on a decided result, also where its row was held; None when it published none."""
    if sc.get("ap") == "usual":
        return None  # a cached population baseline is never a player forecast
    sh = sc.get("shown") if isinstance(sc.get("shown"), dict) and sc["shown"].get("basis") == "excl_push" else sc
    po, pu = sh.get("p_over"), sh.get("p_under")
    if _num(po) and _num(pu) and 0 < po + pu <= 1.001:
        return po / (po + pu)
    side, p = sc.get("side"), sc.get("p_side")
    if side in SIDES and _num(p) and 0 < p < 1:
        push = sc.get("p_push") if _num(sc.get("p_push")) else 0.
        if 0 < push < 1:
            # A live CS2 card publishes a single conditional side. A push
            # is reported independently, and must not inflate a sibling app.
            from slip_quality import cs2_decided
            if not cs2_decided({"sport": sport, "scout": sc}):
                p = min(.995, p / (1 - push))
        return p if side == "over" else 1 - p
    f = sc.get("offer_fact")
    if isinstance(f, dict) and f.get("model_side") in SIDES and _num(f.get("model_p")) and not sc.get("chance_withheld"):
        return f["model_p"] if f["model_side"] == "over" else 1 - f["model_p"]
    return None


def _decimal(rec, side):
    """What this side pays on 1 staked, at an app that prices each side; None = no price of its own."""
    return _decimal_leg(_side(rec, side))


def _decimal_leg(o):
    if o is None:
        return None
    if _num(o.get("ask")) and 0 < o["ask"] < 1:
        return 1 / o["ask"]
    for k in ("price", "payout"):
        if _num(o.get(k)) and o[k] > 1:
            return o[k]
    return None


def ratio(rec, side):
    """This side's payout against the standard pick's (1.0 = standard, 2.0 = pays twice as much); None = not published."""
    plat = str((rec.get("offer") or {}).get("platform") or "").split(":", 1)[0]
    lt = str((rec.get("market") or {}).get("line_type") or "standard").lower()
    if plat == "prizepicks":
        return None if lt in ("goblin", "demon", "promo", "alternate", "alt") else 1.
    o = _side(rec, side)
    if o is None:
        return None
    if plat == "underdog":
        m = o.get("payout")
        return float(m) if _num(m) and m > 0 else None
    d = _decimal_leg(o) or o.get("short")
    if d is not None:
        return d / STANDARD_DECIMAL
    be = ((rec.get("payout") or {}).get("break_even") or {}).get(side)
    return 1 / STANDARD_DECIMAL / be if _num(be) and 0 < be < 1 else None


def _price_source(rec):
    """Use the same book for a native price and a relay of that book."""
    key = str((rec.get("offer") or {}).get("platform") or "").lower()
    if ":" not in key:
        return key
    base, _, feed = key.partition(":")
    return feed if base in ("oddsapi", "oddspapi", "espn") else base


def _price_deadline(row, now, book="", sport=None):
    """A newer withdrawn quote must still suppress an earlier relay."""
    from market_column import _stamp

    def stamp(v):
        if type(v) in (int, float):
            return v if 0 < v < 253402300800 else None
        return _stamp(v)

    if "seen_at" in row:
        at = stamp(row["seen_at"])
        if not at or at > now:
            return None, 0.
        end = offer_sizing.quote_deadline(row, at, offer_sizing.quote_window(sport, book in EXCHANGES))
    elif "revision" in row or "expires_at" in row or "age_s" in row:
        return None, 0.
    else:
        return 0., math.inf  # Legacy rows without revision or observation data.
    if "expires_at" in row:
        end = min(end, stamp(row["expires_at"]) or 0.)
    return at, end


def _price_clock(row, now, book="", sport=None):
    at, end = _price_deadline(row, now, book, sport)
    return at, now < end


def _price_input(rec, now, observation=None):
    if observation is None:
        book = _price_source(rec)
        at, current = _price_clock(rec.get("offer") or {}, now, book, rec.get("sport"))
    else:
        book, at = observation.book, observation.seen
        current = now < observation.price_until
    if current and book in EXCHANGES:
        from workspace_books import _lock_epoch
        end = _lock_epoch(rec)
        current = bool(at) and (end is None or now < end)
    hold = (rec.get("scout") or {}).get("hold") or {}
    return book, at, current and not (isinstance(hold, dict) and hold.get("code") == "price_old")


_DONOR_FLAGS = ("stale", "started", "closed", "locked", "suspended", "cancelled", "canceled", "withdrawn", "disabled")
_DONOR_KEYS = frozenset(_DONOR_FLAGS)


def _donor_blocked(row):
    # Most offers and events do not carry any of these keys. A present
    # false flag still needs the same truth-value check as before.
    if type(row) is dict and _DONOR_KEYS.isdisjoint(row):
        return False
    return any(row.get(key) for key in _DONOR_FLAGS)


def _comparison_only_goals(rec, o, e, s):
    # This extra panel cannot establish a player link, supply an estimate
    # or authorize a stake. A price keeps every one of its own deadlines.
    m, p = rec.get("market") or {}, rec.get("player") or {}
    return (o.get("platform") == "prizepicks" and rec.get("price_ladder_only") is True
            and (rec.get("history") or {}).get("nhl_named_games") is True and rec.get("view_only") is True
            and e.get("id_kind") == "provider" and str(e.get("id")).startswith("nhl:prizepicks:")
            and str(p.get("id")).startswith("nhl:prizepicks:") and p.get("id") == p.get("key")
            and (m.get("stat"), m.get("period"), m.get("line_type")) == ("goals", "full_game", "demon")
            and o.get("line") == .5 and (o.get("over") or {}).get("offered") is True
            and (o.get("under") or {}).get("offered") is False and rec.get("market_chance") is None
            and rec.get("point_estimate") is None and _num(rec.get("history_until"))
            and all((o.get(side) or {}).get(k) is None for side in SIDES for k in ("price", "payout"))
            and all(s.get(k) is None for k in ("grade", "side", "projection", "p_side", "p_over", "p_under",
                                               "forecast_at", "model_version", "ap"))
            and all(s.get(k) in (None, 0) for k in ("units", "units_model")))


def _donor_until(rec, now, observation=None):
    """Last use as evidence for another offer, independent of the target's own clocks."""
    from market_column import _stamp
    o, e, s = rec.get("offer") or {}, rec.get("event") or {}, rec.get("scout") or {}
    if (rec.get("stale") or o.get("available") is False
            or _donor_blocked(o) or _donor_blocked(e)
            or o.get("status") in ("closed", "locked", "suspended", "withdrawn", "cancelled", "canceled", "expired", "disabled")
            or e.get("status") not in (None, "scheduled", "pregame", "upcoming")):
        return 0.
    if observation is not None:
        if now >= observation.price_until:
            return 0.
        end = observation.until
    elif o.get("seen_at") is not None or "age_s" in o:
        _, end = _price_deadline(o, now, _price_source(rec), rec.get("sport"))
        if now >= end:
            return 0.
    else:
        end = math.inf
    if observation is None:
        for value in (e.get("start_utc"), e.get("lock_utc"), o.get("expires_at")):
            if value is not None:
                end = min(end, value if _num(value) else _stamp(value) or 0.)
    history_end = rec.get("history_until")
    # Only the independently attached comparison panel expires on this clock.
    # It cannot supply form, forecasts or a stake. Keep every quote deadline.
    if (history_end is not None and rec.get("sport") == "nhl"
            and (rec.get("history") or {}).get("nhl_linked_games") is True
            and s.get("read_rev") == "no-forecast" and not rec.get("point_estimate")
            and rec.get("research_only") is True and rec.get("slip_ok") is False):
        if o.get("platform") == "underdog" or _comparison_only_goals(rec, o, e, s):
            history_end = None
    for value in (rec.get("expires_at"), rec.get("inventory_until"), history_end,
                  s.get("donor_until"), s.get("exchange_until"), s.get("alternate_until"), s.get("stake_until")):
        if value is not None:
            end = min(end, value if _num(value) else _stamp(value) or 0.)
    return end


def _expired_donor(rec, now):
    end = (rec.get("scout") or {}).get("donor_until") if isinstance(rec, dict) else None
    return end is not None and (not _num(end) or now >= end)


def _without_donor(rec):
    # An already graded copy no longer contains the recipient's own forecast.
    # A fresh raw record can recover. Never use this copy as its own evidence.
    out = _no_pick(rec, Read(rec.get("sport"), (rec.get("market") or {}).get("stat")))
    sc = out["scout"]
    reason = "This shared estimate needs a fresh source quote."
    sc.update(no_stake="price_old", stake_reason=reason+" Stake 0U.")
    sc["hold"]["reason"] = sc["validation"]["detail"] = reason
    return out


def _unpriced_exchange(rec, now=None):
    if _price_source(rec) not in EXCHANGES:
        return False
    a, b = _side(rec, "over"), _side(rec, "under")
    return (not (a or b) or (a is not None and _decimal_leg(a) is None) or (b is not None and _decimal_leg(b) is None)
            or not _price_input(rec, time.time() if now is None else now)[2])


def _own_price(rec, now=None):
    """(chance of Over from the row's own two prices, weight) or None. Even prices say nothing about the side."""
    plat, _, current = _price_input(rec, time.time() if now is None else now)
    return _two_sided_price(rec, plat) if current else None


def _two_sided_price(rec, plat):
    if plat == "prizepicks":
        return None
    a, b = _side(rec, "over"), _side(rec, "under")
    if not a or not b:
        return None
    if plat == "underdog":
        x, y = a.get("payout"), b.get("payout")
        if not (_num(x) and _num(y)) or x <= 0 or y <= 0 or x == y:
            return None
        return (1 / x) / (1 / x + 1 / y), 1.
    x, y = _decimal_leg(a), _decimal_leg(b)
    if not x or not y:
        return None
    s = 1 / x + 1 / y
    if not .97 <= s <= (1.08 if plat in EXCHANGES else 1.2):     # a wide exchange spread is not a price
        return None
    return (1 / x) / s, 1.


# ---------------------------------------------------------------------------------------------------------------- one prop's read
MOVED = {}                           # sport -> how often a read was added to (Read.moved_on): what a card kept is looked at again then


class Read:
    """What is known about one prop over every app: prices and model chances per line."""
    __slots__ = ("sport", "stat", "label", "books", "own", "model", "form", "_form_key", "both", "mid", "lines", "given", "one", "said", "_quotes", "_payouts", "_singles", "modifiers", "from_full", "previous_only", "unproven", "sure", "period", "period_inputs", "exchange_until", "_paired", "donor_until", "inputs", "exact", "asks", "board", "std_said", "moved")

    def __init__(self, sport, stat, label=""):
        self.sport, self.stat, self.label = sport, stat, label
        self.books, self.own, self.model, self.form, self.both, self.mid = {}, {}, {}, None, set(), ()
        self._quotes = self._singles = self._form_key = self._payouts = None
        self.exchange_until, self._paired = math.inf, None
        self.donor_until, self.inputs = math.inf, 0
        self.exact = self.std_said = None
        self.moved = None                                    # cards-0102: what joined after the board was graded (moved_on); None: not such a read
        self.from_full = False
        self.previous_only = self.unproven = False
        self.sure = False                                    # a new number printed a chance no unproven projection may (UNPROVEN_LIMIT)
        self.period = None                                   # sm-1p, sm-1l: (family, part, mean) of a number read from the full-game forecast; False = withdrawn
        self.period_inputs = None
        self.modifiers = None
        self.asks = self.board = None                        # std-3: the rungs of a prop only the Kalshi tab has as a card reads them, and
        #                                                      the board's empty read of it, which a card goes by
        self.lines, self.given = None, None                  # std-1: the prop's standard numbers, and the letter given at its standard line
        self.one, self.said = {}, {}                         # one-1: {line: (order, the published pick there)}, {line: the chance worked out there}

    def _prices(self, every=False):
        """External prices only. App modifiers cannot corroborate a book or shift a player's projection."""
        own = {k: sum(a * w for a, w in v) / sum(w for _, w in v) for k, v in self.own.items()}
        table = {**own, **{k: v[0] for k, v in self.books.items()}}
        if every or self.lines is None or not table:
            return table
        numbers = self.lines.numbers()
        std = {k: v for k, v in table.items() if k in numbers}
        if not std and numbers and self.modifiers and not numbers.isdisjoint(self.modifiers):
            return {}                                      # a far alternate cannot replace the standard app line
        return std or table

    @staticmethod
    def _receipt(rec):
        o = rec["offer"]
        ev = rec.get("event") or {}
        return (o.get("revision"), o.get("line"), o.get("seen_at"), o.get("expires_at"), ev.get("start_utc"), ev.get("lock_utc"),
                _decimal(rec, "over"), _decimal(rec, "under"))

    def expired_pair(self, rec, now):
        if not self._paired:
            return False
        if now >= self.exchange_until:
            return True
        o = rec.get("offer") or {}
        prior = self._paired.get((o.get("platform"), o.get("offer_id")))
        return prior is not None and (prior != self._receipt(rec) or not _price_input(rec, now)[2])

    def published(self):
        return any(sure for _, sure in self.model.values())

    def named(self):
        """The model published this prop: its own projection is the one every app's line shows."""
        return self.form[0] if self.form and self.form[2] == 2 and self.published() else None

    def centre(self):
        """The prop's one projection for the rows graded here, or None: the model's own where the model published a chance; else the
        prices' centre (read at the line nearest even) and our number together. A typical game where the line is a two-sided one."""
        if self.mid != ():
            return self.mid
        if self.period:
            self.mid = self.period[0].typical(*self.period[1:])
            return self.mid
        ours = self.form[0] if self.form else None
        table, at = {} if self.named() is not None else self._prices(), None
        got = ours
        if table:
            at = min(table, key=lambda x: (abs(table[x]), x))
            theirs = _centre(_sig(table[at]), at, self.sport, self.stat, self.label)
            got = theirs if ours is None else PULL * theirs + (1 - PULL) * ours
        if got is not None and self.both:
            line = at if at in self.both else min(self.both, key=lambda x: (abs(x - got), x))
            got = typical(got, line, self.sport, self.stat, self.label)
        self.mid = got = got if got is None or _signed(self.sport, self.stat) else max(0., got)
        return got

    def usual_centre(self):
        """The centre without a number read from another forecast: what a period without results of its own is scaled from."""
        if not self.period:
            return self.centre()
        kept, self.period, self.mid = self.period, None, ()
        got = self.centre()
        self.period, self.mid = kept, ()
        return got

    def _market(self, line, latest):
        """Pick one upstream report. Overlapping leave-one-out estimates are not votes.

        The most complete report still wins. Break equal coverage the same
        way as a published chance, independent of fetch order. Preserve each
        native forecast's own price count for its explanation.
        """
        best = holds = None
        for _, _, vote, _ in latest.values():
            if vote is None:
                continue
            rank, value, model, held = vote
            if best is None or rank < best[0]:
                best = rank, value
            if held and model is not None:
                if holds is None:
                    holds = {}
                holds[model] = min(held, holds.get(model, held))
        if best is None:
            self.books.pop(line, None)
        else:
            self.books[line] = best[1], -best[0][0], holds

    def _quote(self, line, rec, book, at, current, vote=None, *, both=True):
        """Track a two-way pair and its separate market report on the same source clock."""
        from market_column import family
        if not book or at is None:
            return
        op = _two_sided_price(rec, book) if current and both else None
        payout = None
        if (self.sport in CROWDED and current
                and (op or (book in _FIRST and _side(rec, "over") and _side(rec, "under")))):
            # Both posted sides are required, even on a neutral app line.
            # These determine the common adjustment only, never a price vote.
            payout = (standard_line.named(rec), ratio(rec, "over"), ratio(rec, "under"))
        if not op and vote is None and payout is None and not at:
            return
        if self._quotes is None:
            self._quotes = {}
        latest = self._quotes.setdefault(line, {})
        previous = latest.get(book)
        if previous and previous[0] > at:
            return
        pair = None
        if op:
            terms = tuple(_side(rec, s).get("payout") if book == "underdog" else _decimal(rec, s) for s in SIDES)
            pair = (_logit(op[0]), terms)
        if previous and previous[0] == at:
            if previous[3] != payout:
                payout = None
            if previous[1] != pair:
                pair = vote = payout = None                        # same-clock conflicting quote
            elif previous[2] != vote:
                vote = None                               # two incompatible reports for one receipt
        latest[book] = (at, pair, vote, payout)
        if vote is not None or (previous and previous[2] is not None):
            self._market(line, latest)
        if book == "prizepicks":
            return
        if book == "underdog":
            if pair:
                if self.modifiers is None:
                    self.modifiers = {}
                self.modifiers[line] = pair[0]
            elif self.modifiers:
                self.modifiers.pop(line, None)
            return
        by = {}
        for source, (_, value, _, _) in latest.items():
            if source != "underdog" and value is not None:
                by.setdefault(family(source), []).append(value[0])
        if by:
            self.own[line] = [(sum(values) / len(values), 1.) for values in by.values()]
        else:
            self.own.pop(line, None)
        return pair is not None

    @staticmethod
    def _reference(quotes, i):
        ref = min(((terms[0], _FIRST.get(src, 2), src, terms[i])
                   for src, (_, _, _, terms) in quotes.items()
                   if terms and terms[i] is not None), default=None)
        return ref[3] if ref else None

    def finish(self):
        """The build has seen every source. Keep the chosen payouts, not a copy
        of all quotes and intermediate votes for every cached player card.
        """
        self._form_key = None
        if self._quotes and self.sport in CROWDED:
            if not one_on():
                return  # the old per-app exchange path still reads its pair
            self._payouts = {line: (self._reference(by, 1), self._reference(by, 2))
                             for line, by in self._quotes.items()}
        self._quotes = None

    def _single(self, line, rec, book, at, current):
        """A payout prior belongs to its own line. It never enters the two-way book table."""
        if self._singles is None:
            self._singles = {}
        by = self._singles.setdefault(line, {})
        # A second relay is not an independent book. Contradictory latest
        # revisions provide no fallback, regardless of arrival order.
        at = -1 if at is None else at
        prev = by.get(book)
        if prev and prev[0] > at:
            return
        side = "over" if _side(rec, "over") else "under"
        price = ratio(rec, side) if current else None
        candidate = None
        if price is not None and book not in EXCHANGES:
            rank = standard_line.named(rec), _FIRST.get(book, 2), book
            candidate = rank, side, price, _share(rec, side)
        if prev and prev[0] == at and prev[1] != candidate:
            candidate = None
        by[book] = at, candidate

    def fallback(self, line, rec, side, now):
        """Prefer a current app payout in owner order. An exchange ask
        is a cost to buy, never a probability prior, even on its own row."""
        by = (self._singles or {}).get(line, {})
        book = _price_source(rec)
        if one_on() and by:
            if len(by) > 1 or book not in by:
                pick = min((x for src, (_, x) in by.items() if src not in EXCHANGES and x), default=None)
                if pick or book in by or book in EXCHANGES:
                    return pick
        if book in EXCHANGES or not _price_input(rec, now)[2]:
            return None
        return (False, 0, book), side, ratio(rec, side), _share(rec, side)

    def add(self, rec, now=None, *, shared=False, _observation=None):
        if rec.get("sleeper_listing_only"):
            return
        rec = _on_basis(rec)
        now = time.time() if now is None else now
        end = None
        if shared:
            end = _donor_until(rec, now) if _observation is None else _donor_until(rec, now, _observation)
            if now >= end:
                # A withdrawn newer quote must still suppress an older relay.
                book, at, _ = _price_input(rec, now, _observation)
                if book and not (_side(rec, "over") and _side(rec, "under")):
                    self._single(rec["offer"]["line"], rec, book, at, False)
                self._quote(rec["offer"]["line"], rec, book, at, False)
                return False
            self.donor_until = min(self.donor_until, end)
            self.inputs += 1
        point = rec.get("point_estimate")
        if self.sport == "nfl" and isinstance(point, dict) and point.get("previous_clubs_only") is True:
            self.previous_only, self.period = True, False    # his average is withheld, so is a number read from his forecast
        sc, line = rec.get("scout") or {}, (rec.get("offer") or {}).get("line")
        if not _num(line):
            return
        if self.period is None and sc.get("period_forecast"):
            self.period = derived_forecast.read(sc["period_forecast"])
        if workspace_points.PROVEN.get(sc.get("model_version")) is False:
            self.unproven = True
        f = _form(rec)                                       # one centre per prop: a projection beats an average, more games beat fewer
        if f:
            # A listing-only recovery can have a different sample for the
            # same player. Prefer the primary history at equal quality.
            app = standard_line.app_of(rec)
            key = (-f[2], -f[1], bool(rec.get("inventory_only")), standard_line.named(rec),
                   _FIRST.get(app, 2), app, str(rec["offer"].get("offer_id") or ""))
            if self._form_key is None or key < self._form_key:
                self.form, self._form_key = f, key
                self.from_full = False
        both = _side(rec, "over") and _side(rec, "under")
        if both:
            self.both.add(line)
        book, at, current = _price_input(rec, now, _observation)
        if not both and book:
            self._single(line, rec, book, at, current)
        mc = rec.get("market_chance") if current else None
        market_end = _price_deadline(mc, now, sport=self.sport)[1] if isinstance(mc, dict) else 0.
        p = None if protected(sc) or (self.sport == "tennis" and _set_price_only(rec, sc)) else _own(sc, self.sport)
        vote = None
        if now < market_end:
            po, pu, n = mc.get("p_over"), mc.get("p_under"), mc.get("sources", 1)
            # Rounded to four decimals upstream. Whole lines may carry
            # push mass, so compare the conditional probability.
            if (type(n) is int and n > 0 and _num(po) and _num(pu)
                    and 0 < po < 1 and 0 < pu < 1 and po + pu <= 1.00011):
                self.donor_until = min(self.donor_until, market_end)
                rank = (-n, standard_line.named(rec), _FIRST.get(book, 2), book)
                vote = (rank, _logit(po / (po + pu)), _logit(p) if p is not None else None,
                        _weighed_in(sc.get("validation")))
        paired = self._quote(line, rec, book, at, current, vote, both=both)
        if current and book in EXCHANGES and both and (paired or vote is not None):
            o = rec["offer"]
            if self._paired is None:
                self._paired = {}
            self._paired[o.get("platform"), o.get("offer_id")] = self._receipt(rec)
            self.exchange_until = _poll_horizon(rec, now, self.exchange_until, _observation)
        if p is not None:
            hold = sc.get("hold")                            # "Model estimate": the model's chance at this very line, one side offered
            sure = sc.get("grade") is not None and not hold or isinstance(hold, dict) and hold.get("short") == ESTIMATE
            if line not in self.model or (sure and not self.model[line][1]):
                self.model[line] = (_logit(p), sure)
            if self.lead(rec, now, end):
                self.model[line] = (_logit(p), True)
        return True

    def lead(self, rec, now=None, until=None):
        """one-1: the sports service leaves a book's own price out of the chance beside it, so one line had up to four chances. The row a line
        is read from: PrizePicks, then Underdog, then the other apps by name (an app's standard line before its goblin or demon)."""
        if not one_on() or not graded(rec) or (self.sport == "tennis" and _set_price_only(rec, rec["scout"])):
            return False
        rec = _on_basis(rec)
        now = time.time() if now is None else now
        if until is None:
            until = _donor_until(rec, now)
        if now >= until:
            return False
        line, app = rec["offer"]["line"], standard_line.app_of(rec)
        at, had = (standard_line.named(rec), _FIRST.get(app, 2), app), self.one.get(line)
        if had and had[0] <= at:
            return False
        sc = rec["scout"]
        proof = _alternate_native(rec, now) if now is not None and self.sport in _ALT_STATS else None
        fields = _CS2_ONE if self.sport == "cs2" and rec.get("sport") == "cs2" else ONE
        self.one[line] = at, tuple(_shared(sc[k]) if k in sc else _NONE for k in fields), proof, until
        self.moved_on()
        self.donor_until = min(self.donor_until, until)
        return True

    def moved_on(self, apps=True):
        """cards-0102: a tab or a price list added something to this read. True: every line of the prop may read differently now; apps:
        only a line of one of them may (it had no standard number before)."""
        if self.moved is not None:
            self.moved = True if apps is True or self.moved is True else (*self.moved, *apps)
            MOVED[self.sport] = MOVED.get(self.sport, 0) + 1

    def once(self, line, made):
        """one-1: a chance worked out for a line stays that line's chance for every app. made: () -> (chance of Over, how, numbers)."""
        if not one_on():
            return made()
        got = self.said.get(line)
        if got is None:
            got = self.said.setdefault(line, made())         # two readers at once: the first answer stands for both
        return got

    def _moved(self, table, line):
        """The nearest known line's chance moved to this line."""
        best = min(table, key=lambda x: (abs(x - line), x))
        p = _sig(table[best])
        fixed = (self.sport in ("nfl", "nba") and type(self.stat) is str and len(self.stat) <= 64
                 and self.stat != "rec" and self.stat not in LONGEST and type(self.label) is str and len(self.label) <= 96)
        centre = _fixed_centre if fixed else _centre
        mean = centre(p, best, self.sport, self.stat, self.label)
        got = _over_at(mean, best, line, self.sport, self.stat, self.label)
        return _logit(got), best

    def price(self, line):
        """(logit, number of books, line it was read at) or None."""
        if line in self.books:
            return self.books[line][0], self.books[line][1], line
        if line in self.own:
            return self._prices(True)[line], len(self.own[line]), line
        table = self._prices()
        if not table:
            return None
        x, at = self._moved(table, line)
        return x, self.books[at][1] if at in self.books else len(self.own[at]), at

    def model_at(self, line):
        if line in self.model:
            return self.model[line] + (line,)
        if not self.model:
            return None
        x, at = self._moved({k: v[0] for k, v in self.model.items()}, line)
        return x, self.model[at][1], at

    def holds(self, line, x):
        """How many book prices the published chance (its logit) at this line was made with, 0 where it is our model alone."""
        return ((self.books[line][2] if line in self.books else None) or {}).get(x, 0)

    def bare(self):
        return not (self.books or self.own or self.model or self.form or self.modifiers)


def _population_only(sc):
    """Expansion retains its population mean and separate card log on a zero-game hold."""
    hold = sc.get("hold")
    return (sc.get("chance_withheld") and isinstance(hold, dict)
            and hold.get("short") in ("Model used 0 past games", "Model used 0 past matches"))


def _set_price_only(rec, sc):
    """An app payout is not a score distribution. A generic inverse can leave
    the set support in expansion_forecasts.fit / expansion_stats.set2_games.
    Never clip that number into a prediction, or borrow its chance as a
    native model on a later read. A cleared display stays price-only.
    """
    if sc.get("ga") != MARK or sc.get("ap") != "payout" or _measured_point(sc):
        return False
    m = rec.get("market") or {}
    if m.get("period") not in ("set1", "set2"):
        return False
    stat = m.get("stat")
    if stat == "games_won":
        low, high = 0, 7
    elif stat == "games_played":
        low, high = 6, 13
    elif stat == "tie_breakers_played":
        low, high = 0, 1
    else:
        return False
    point = sc.get("projection")
    return not _num(point) or not low <= point <= high


def _form(rec):
    """(centre, games, how sure: 2 the model's projection, 1 a form estimate, 0 an average) of the row, or None."""
    sc, h, pe = rec.get("scout") or {}, rec.get("history") or {}, rec.get("point_estimate") or {}
    if h.get("prior_only") or h.get("nhl_position_reference") or h.get("nhl_linked_games") or _population_only(sc) or sc.get("ap") == "usual":
        return None
    n = 0
    for k in ("l20", "l10", "l5"):
        if isinstance(h.get(k), dict) and type(h[k].get("n")) is int:
            n = max(n, h[k]["n"])
    projection = None if rec.get("sport") == "tennis" and _set_price_only(rec, sc) else sc.get("projection")
    for k, v in ((2, projection), (1, pe.get("projection")), (0, h.get("avg"))):
        if _num(v):
            return float(v), max(n, pe.get("n") if type(pe.get("n")) is int else 0), k
    t = h.get("trend")
    if isinstance(t, list) and t and _num(t[0]) and n:
        return float(t[0]), n, 0
    return None


def _share(rec, side):
    """One side offered: the player's own share past this line pulled to what the payout asks. -> (chance, games, over count)"""
    h, m = rec.get("history") or {}, rec.get("market") or {}
    if h.get("prior_only") or h.get("nhl_position_reference") or h.get("nhl_linked_games"):
        h = {}
    won = lost = 0
    for k in ("l20", "l10", "l5"):
        x = h.get(k)
        if isinstance(x, dict) and _num(x.get("over")) and _num(x.get("under")) and x["over"] + x["under"] > 0:
            won, lost = (x["over"], x["under"]) if side == "over" else (x["under"], x["over"])
            break
    r, plat = ratio(rec, side), _price_source(rec)
    if plat in EXCHANGES:
        # No size or payout interpretation can turn an unpaired ask into
        # a fair probability. Never infer the missing side from 1 - ask.
        return .5, 0, 0
    d = _decimal(rec, side) if plat not in ("underdog", "prizepicks") else None
    lt = str(m.get("line_type") or "").lower()
    if d is not None:
        ask = min(.97, .88 / d)
    elif r is None:
        ask = .55 if lt == "goblin" else .42
    else:
        ask = min(.9, .42 / r)                              # one-sided 1.0x lines: Over won 43.8% (CS2) and 40.2% (LoL)
    n = won + lost
    return (won + SHARE_K * ask) / (n + SHARE_K), n, won


def _crowded(sport, rec, po, read=None, single=None):
    """A price-made chance, drawn in where the app's own standard payout does not agree with it (CROWDED)."""
    lim = CROWDED.get(sport)
    side = "over" if po >= .5 else "under"
    p = max(po, 1 - po)
    if not lim or p <= lim[0]:
        return po
    r = ratio(rec, side) if single is None else (single[2] if single[1] == side else None)
    if read is not None:
        line = rec["offer"]["line"]
        by = (read._singles or {}).get(line, {})
        lone_exchange = any(src in by for src in EXCHANGES)
        quotes = (read._quotes or {}).get(line, {})
        if one_on() and (quotes or (read._payouts and line in read._payouts)):
            # Read.once shares this probability across every app. Use one
            # deterministic payout for its adjustment too. Each offer still
            # gets its own letter and price test after that shared step.
            i = SIDES.index(side)
            r = read._reference(quotes, i + 1) if quotes else read._payouts[line][i]
            if r is None:
                pick = min((x for src, (_, x) in by.items() if src not in EXCHANGES and x), default=None)
                r = pick[2] if pick and pick[1] == side else None
        elif lone_exchange:
            book = min((src for src, (_, pair, _, _) in quotes.items() if pair),
                       key=lambda src: (_FIRST.get(src, 2), src), default=None)
            if book:
                r = quotes[book][1][1][SIDES.index(side)] / (1. if book == "underdog" else STANDARD_DECIMAL)
            else:
                pick = min((x for src, (_, x) in by.items() if src not in EXCHANGES and x), default=None)
                r = pick[2] if pick and pick[1] == side else None
    if r is None or r < .95:
        return po
    p = lim[0] + lim[1] * math.tanh((p - lim[0]) / lim[2])
    return p if side == "over" else 1 - p


def chance(rec, read, now=None, *, _sides=None):
    """(chance of Over or None, how it was made, numbers for the sentence)."""
    line = rec["offer"]["line"]
    sport, m = rec.get("sport"), rec.get("market") or {}
    stat, label = m.get("stat"), m.get("stat_label") or ""
    one = _sides if _sides is not None else [s for s in SIDES if _side(rec, s)]
    form = read.form or _form(rec)
    z = lambda c: max(-CLAMP, min(CLAMP, (c - line) / spread(sport, stat, max(line, .3), label)))
    price, model = read.price(line), read.model_at(line)
    if read.period:                                          # sm-1p: every line of the prop is read from the one fitted spread
        model = _logit(read.period[0].over(*read.period[1:], line)), False, line
    wb, wm, alone = WEIGHTS.get(sport, WEIGHT)
    alone = width(sport) or alone                            # ap-3: a held chance is the same model, so the same width
    both = line in read.both or len(one) == 2                # another app offers both sides of this very line: read it as that one
    if model and model[1] and (model[2] == line or not price):
        return soft(rec, _sig(model[0]), both, read, now), "model", {"weighed": read.holds(line, model[0])}
    if price:
        lo = wb * price[0] + (wm * model[0] if model else .05 * z(form[0] * (_longest(stat) or 1.)) if form else 0.)
        po, mid = _crowded(sport, rec, _sig(lo), read), read.centre()
        reflected = (both and abs(po - .5) < NEAR and sport not in NEAR_OFF and mid is not None
                     and mid != line and (mid > line) != (po >= .5))
        if reflected:
            po = 1 - po                                      # a price this even names no side: the projection does
        return po, "model+books" if model else "books", {
            "reflected": reflected, "books": price[1], "at": price[2], "book": price[2] in read.books, "against": bool(model) and model[0] * (po - .5) <= 0}
    single = None if both else read.fallback(line, rec, one[0], time.time() if now is None else now)
    if model:                                                # the model held this chance back: its own projection counts as much
        x, at = model[0], 0.
        if form and form[2] == 2:
            x = (x + _logit(_over(form[0], line, sport, stat, label))) / 2
        if single:
            at = _logit(single[3][0]) * (1 if single[1] == "over" else -1)
        po = _sig(at + alone * (x - at))
        po = po if both else _in_order(read, line, po)
        return (_crowded(sport, rec, po, read if both else None, single) if both or single else po), "model", {}
    if single:
        rank, side, _, (p, n, won) = single
        return (p if side == "over" else 1 - p), "share" if n else "payout", {"n": n, "won": won, "one": side, "source": rank[2]}
    if not form and read.modifiers and line in read.modifiers:
        # Only when there is no model, player estimate or outside price. Never
        # move a payout to a different line or describe it as corroboration.
        return _sig(wb * read.modifiers[line]), "payout", {"modifier_pair": True}
    if not both and form and _price_source(rec) in EXCHANGES:
        sample = _exchange_form(rec, time.time() if now is None else now)
        if sample:
            return sample[0], "form", sample[1]
    mid = read.centre()
    if mid is not None and round(mid, 2) != line:
        return _sig(FORM_SLOPE.get(sport, FORM) * z(mid)), "form", {"n": form[1] if form else 0}
    return None, "usual", {"n": form[1] if form else 0}


# -------------------------------------------------------------------------------------------------------------- letter and stake
def letter(sport, p, r):
    """The sport's own band; a payout under the standard one lowers it, a longer one never raises it."""
    if p < .5:
        return "D"
    if r is None:                                           # the app does not publish this line's payout
        return "Lean"
    q = min(p, p * r)
    for name, lo in CUTS.get(sport, _OTHER):
        if q >= lo:
            return name
    return "Lean"


def _no_better(name, rec, side, both):
    """A projection not yet proven against real lines gives no better letter than the player's own recent games could at this line."""
    if name not in RANK:
        return name
    sport, r = rec.get("sport"), ratio(rec, side)
    if both or _price_source(rec) in EXCHANGES:
        p = _sig(FORM_SLOPE.get(sport, FORM) * CLAMP)
    else:
        p, n, won = _share(rec, side)
        p += (n - won) / (n + SHARE_K)                       # every one of his games past the line
    top = letter(sport, p, r)
    top = top if top in RANK else "Lean"
    return top if RANK.index(name) < RANK.index(top) else name


def stake(sport, name, r=1., cap=None):
    if name == "D":
        return D_STAKE
    u = (_ST_SPORTS if sport in ("nba", "nfl") else _ST_OTHER).get(str(name or "").replace("−", "-"), LEAN_STAKE)
    if half(sport):
        u = min(u, LEAN_STAKE)
    if cap is not None:
        u = min(u, cap)
    if r is not None and r >= 3:
        u = min(u, .1)
    elif r is not None and r >= 1.5:
        u = min(u, .25)
    return u


def _cap(sc):
    import units_all
    return units_all.flag_cap({"flags": [sc.get("stake_reason") or ""]}, line_level=False)


def shown(read, how, line, po, sport, stat, label):
    """The projection beside a grade made here: the prop's one number, or where the chance at this line says otherwise this line's own."""
    if _fantasy(stat, label):
        # A payout, a hit count or a fair price alone cannot stand in for
        # the component stats required to score this app's fantasy market.
        if read.form is None:
            return None
        return read.named() if read.named() is not None else read.centre()
    for mid in (read.named(), read.centre()):
        if mid is not None and (round(mid, 1) == line or (mid > line) == (po >= .5)):
            return mid
    if how == "usual":
        return None
    if how in ("share", "payout") and _longest(stat):        # a chance read from what the line pays holds no spread of these plays: turned
        stat = ""                                            # into yards with their wide table it would sit far under the player's usual game
    point = typical(_centre(po, line, sport, stat, label), line, sport, stat, label)
    return point if _signed(sport, stat) else max(0., point)


def _fits(rec, sc):
    """A published row's projection on the side of its pick: an average just over a low line (0.6 at 0.5, Under) as a typical game
    (0.4). None = it already is, or the two really differ; then the model's number stays."""
    p, m, line = sc.get("projection"), rec.get("market") or {}, rec["offer"]["line"]
    if not _num(p) or (p > line) == (sc["side"] == "over") or round(p, 1) == line:
        return None
    t = typical(p, line, rec.get("sport"), m.get("stat"), m.get("stat_label") or "")
    return round(t, 2) if (t > line) == (sc["side"] == "over") else None


def _weighed_in(v):
    """How many book prices the sport's own chance already holds (workspace_sports: NBA), 0 where it is our model alone. Off:
    SCOUT_PRICES_SAID=0, and every sentence about book prices is the old one."""
    n = v.get("books") if isinstance(v, dict) and _on("SCOUT_PRICES_SAID") else None
    return n if type(n) is int and n > 0 else 0


def _together(n, what="book price"):
    """What a chance with our model in it was made from, the same words on every row."""
    return f"Our model and {n} {what}{'s' if n != 1 else ''} on this prop, weighed together." if n else "Our model's chance at this line."


def _nhl_missing_log(rec):
    """Only a description of this listing. Never infer that the player has no games."""
    return (rec.get("sport") == "nhl" and (rec.get("offer") or {}).get("platform") == "underdog"
            and (rec.get("scout") or {}).get("read_rev") == "no-forecast"
            and rec.get("research_only") is True and not rec.get("slip_ok")
            and (not (rec.get("history") or {}).get("l10") or (rec.get("history") or {}).get("nhl_linked_games"))
            and not (rec.get("history") or {}).get("nhl_position_reference")
            and not rec.get("research_sample"))


def _basis(how, x, rec, side, p, one):
    app = (rec.get("offer") or {}).get("platform_label") or "This app"
    n = x.get("n") or 0
    own_payout = one and (not x.get("source") or x["source"] == _price_source(rec))
    payout_app = _PAYOUT_APPS.get(x.get("source")) if one and not own_payout else None
    if "exchange_form" in x:
        text = (f"Over in {x['over']} of the last 20 games at this line. "
                "The estimate adjusts for the small sample and excludes the one-sided asking price.")
    elif how in ("model", "form", "payout") and _nhl_missing_log(rec):
        text = ("The NHL game log is shown for comparison. " if (rec.get("history") or {}).get("nhl_linked_games")
                else "Game history is unavailable for this listing. ")
        if how == "model":
            text += "The estimate uses a model forecast for a related line."
        elif how == "form":
            text += "The estimate uses recent form from a related listing."
        elif x.get("modifier_pair"):
            text += "The estimate uses Underdog’s two payout modifiers. No independent book price confirms the line."
        else:
            source = "this line’s payout" if own_payout else f"{payout_app}’s payout" if payout_app else "a one-sided payout"
            text += f"The estimate uses {source}."
    elif how == "model+books":
        text = _together(x["books"], "book price" if x.get("book") else "two-way price")      # an app's own payouts are not a book's price
        if not _on("SCOUT_PRICES_SAID"):
            text = f"Our model and {x['books']} book price{'s' if x['books'] != 1 else ''} at this line, averaged."
    elif how == "model" and x.get("period"):
        text = x["period"].TEXT
        text = f"Projection {x['shown']:.1f} {text}" if _num(x.get("shown")) else text[0].upper() + text[1:]
    elif how == "model":
        text = _together(x.get("weighed"))
    elif how == "books":
        text = f"From {x['books']} two-way price{'s' if x['books'] != 1 else ''} on this prop, fees taken out."
    elif x.get("from_full") and how == "form":
        text = (f"Projection {x['shown']:.1f} scaled from the full-game estimate." if _num(x.get("shown"))
                else "The full-game estimate scales to this period’s line.")
    elif how == "form" and not _num(x.get("shown")):
        text = "A related line supplies context. No matching projection for this scoring format."
    elif how == "form" and " + " in str((rec.get("player") or {}).get("name")):
        text = f"Combined projection {x['shown']:.1f} from the two individual projections."
    elif how == "form":
        text = f"Projection {x['shown']:.1f} from the last {n} games against this line." if n else \
               f"Projection {x['shown']:.1f} against this line."
    elif how == "share" and payout_app:
        text = f"Went {x['one']} in {x['won']} of {n} games. The estimate also uses {payout_app}’s payout."
    elif how == "share":
        text = f"{WORD[x['one']]} in {x['won']} of the last {n} games, weighed against {'what this line pays' if own_payout else 'what a one-sided line pays'}."
    elif how == "payout" and x.get("modifier_pair"):
        text = "This estimate uses Underdog’s two payout modifiers. No independent book price confirms the line."
    elif how == "payout" and (rec.get("history") or {}).get("nhl_position_reference"):
        text = ("This estimate uses the Underdog payout. The NHL lists a different forward position, "
                "so game history is shown separately.")
    elif how == "payout" and payout_app:
        text = f"No past results yet. The estimate uses {payout_app}’s payout."
    elif how == "payout":
        text = f"No past results yet: read from {'what this line pays' if own_payout else 'what a one-sided line pays'}."
    else:
        text = "Research estimate for this line."
    if how in ("books", "model+books") and x.get("ours") and x.get("shown") is not None:
        text += f" Projection {x['shown']:.1f} joins our number with those prices."
    if one and p < .5:
        other = "under" if one == "over" else "over"
        text += f" {app} offers {WORD[one]} only; {WORD[other]} is the likelier side."
    return text


def protected(sc):
    """The original probability cannot be a probability input or a pick.

    ap-1 can still calculate an independent, labelled research grade from
    form or prices. It must never serve as the original model's release.
    """
    if not isinstance(sc, dict):
        return False
    fact = sc.get("offer_fact")
    return bool(sc.get("chance_withheld") or sc.get("reliability") or sc.get("source_hold") or
                (isinstance(fact, dict) and fact.get("chance_withheld")))


def graded(rec):
    """The row already shows the sport's own pick: a side members can take, with its letter or Lean."""
    if rec.get("sleeper_listing_only"):
        return False
    sc = rec.get("scout") or {}
    f = sc.get("offer_fact")
    return (sc.get("ap") != "usual" and not protected(sc) and sc.get("side") in SIDES and not sc.get("hold") and _num(sc.get("p_side")) and bool(_side(rec, sc["side"]))
            and not (isinstance(f, dict) and f.get("actionable") is False) and (rec.get("state") or {}).get("kind") != "held")


def _same_pick(sc, fields, values):
    for k, v in zip(fields, values):
        if sc.get(k) != (None if v is _NONE else v):
            return False
    return True


def as_one(rec, one, now=None):
    """one-1: this row with the pick its line is read from (one: Read.one's entry), or the row itself where it says the same already."""
    sc = rec.get("scout") or {}
    if (not one or (time.time() if now is None else now) >= one[3] or not graded(rec)
            or _soccer_decision(rec) or _binding_offer(rec)):
        return rec
    fields = _CS2_ONE if rec.get("sport") == "cs2" and len(one[1]) == len(_CS2_ONE) else ONE
    if _same_pick(sc, fields, one[1]):
        return rec
    new = {**{k: v for k, v in sc.items() if k not in fields}, **{k: v for k, v in zip(fields, one[1]) if v is not _NONE}}
    if math.isfinite(one[3]):
        new["donor_until"] = min(one[3], sc.get("donor_until", math.inf))
    if rec.get("sport") == "cs2" or sc.get("no_stake") or new.get("no_stake"):
        # A line shares a chance and letter, but the exposure or price veto
        # belongs to this app. Never borrow another app's stake or veto.
        for key in ("units", "units_model", "no_stake", "stake_reason"):
            if key in sc:
                new[key] = sc[key]
            else:
                new.pop(key, None)
    if new.get("side") != sc.get("side") or (new.get("grade") in (None, "Lean", "D") and sc.get("grade") not in (None, "Lean", "D")):
        new.pop("featured", None)
    rec = dict(rec, scout=new)
    if "parity" in rec:
        import board_parity
        rec = board_parity.attach(rec)
    return rec


def _counted(rec, sc, read=None, now=None, *, short=None, price=_NONE):
    """ap-3: a new sport's own graded row as members see it: its chance at the measured width, its letter with the payout counted. The side
    stays, a letter only goes down, a row without a letter gets none. The block itself where nothing changes."""
    sport, side, po = rec.get("sport"), sc.get("side"), _own(sc, rec.get("sport"))
    k, pays = width(sport), paid(sport) or (_short(rec, side) if short is None else short)
    if (k is None and not pays) or po is None or sc.get("ap") or sc.get("drawn"):      # drawn: read this way already, never drawn in twice
        return sc
    new = {}
    if k is not None:
        line, drawn = rec["offer"]["line"], lambda: (soft(rec, po, read is not None and line in read.both, read, now), "model", {})
        po = (drawn() if read is None else read.once(line, drawn))[0]
        new = {"p_over": round(po, 6), "p_under": round(1 - po, 6), "drawn": True}
        new["p_side"] = new["p_" + side]
        # A one-way payout can influence the width adjustment independently
        # of the raw forecast. Recompute without that prior when it expires.
        if (read is None or line not in read.both) and bool(_side(rec, "over")) != bool(_side(rec, "under")):
            now = time.time() if now is None else now
            end = _donor_until(rec, now)
            if now < end < math.inf:
                new["donor_until"] = end
            elif now >= end:
                pays = False
    if pays and price is _NONE:
        price = ratio(rec, side)
    was, name = sc.get("grade"), letter(sport, po if side == "over" else 1 - po, price if pays else 1.)
    if was in RANK and RANK.index(name) > RANK.index(was):
        new["grade"] = name
    if not new:
        return sc
    no_best = new.get("grade") in ("Lean", "D")               # "Best prop" is the best of the lettered lines
    return dict({k: v for k, v in sc.items() if (k != "shown" or "p_side" not in new) and not (no_best and k == "featured")}, **new)


PAYS_LESS = "This side pays less than a standard pick and the letter counts that. "


def _short(rec, side):
    """std-1: this side pays less than a standard pick, so the letter has to count it."""
    if not pays_on():
        return False
    r = ratio(rec, side)
    return r is not None and r < SHORT


def closed(rec, now):
    """Facts that leave a row as it is: nothing to take, or the game is no longer open."""
    ev, sc, st = rec.get("event") or {}, rec.get("scout") or {}, rec.get("state") or {}
    if _expired_exchange(sc, now) or ev.get("status") not in (None, "scheduled") or not (_side(rec, "over") or _side(rec, "under")):
        return True
    if not _num((rec.get("offer") or {}).get("line")):
        return True
    t = _epoch(ev.get("lock_utc") or ev.get("start_utc"))
    if t is not None and t <= now:
        return True
    h = sc.get("hold") if isinstance(sc.get("hold"), dict) else {}
    if h.get("short") in FACTS or str(h.get("code") or "").startswith("av_"):
        return True
    return st.get("kind") not in (None, "ok", "fresh", "ready", "live") and "not offered" not in str(st.get("reason") or "")


_DROP = ("hold", "chance_withheld", "reliability", "uncalibrated", "no_stake", "letter_held", "shown", "chance_basis", "offer_fact",
         "line_chance", "featured", "rotation_split", "model_grade")


# Only these provider stat contracts have a history-p1 series on the *same*
# alternate offer. No fantasy, team, combo, translated scorer or period proxy.
_ALT_STATS = {
    "nba": {"points", "rebounds", "assists", "steals", "blocks", "stocks", "threes"},
    "nfl": {"rush_rec_td", "pass_td", "pass_int", "rush_att", "rec", "rec_yds", "rush_yds",
            "longest_completion", "longest_reception", "sacks", "tackles"},
    "nhl": {"goals", "points", "shots_on_goal", "assists"},
    "soccer": {"assists", "fouls", "goals", "goals_assists", "shots", "shots_on_target", "tackles", "saves"},
    "cbb": {"points", "rebounds", "assists", "steals", "turnovers", "ra", "pa", "threes"},
    "cfb": {"pp_anytime_td", "rec_td", "rush_td", "pass_td", "pass_int", "rush_att", "rec",
            "rec_yds", "rush_yds", "pass_yds", "rush_rec_yds", "pass_cmp", "field_goals",
            "extra_points", "longest_completion", "longest_reception", "longest_rush"},
}


def _alternate_native(rec, now):
    """Retain only a dated sport model's exact identity and expiration, never an ap-1 estimate."""
    sc, o = rec["scout"], rec["offer"]
    if (sc.get("ap") or sc.get("ga") or sc.get("letter_held") or sc.get("uncalibrated")
            or not sc.get("model_version") or not sc.get("read_rev") or not sc.get("forecast_at")
            or rec.get("stale") or rec.get("price_pending") or rec.get("price_ladder_only")
            or o.get("revision_kind") != "exact" or not o.get("revision")):
        return
    ev = rec.get("event") or {}
    start, lock, made = map(_epoch, (ev.get("start_utc"), ev.get("lock_utc"), sc["forecast_at"]))
    _, seen, current = _price_input(rec, now)
    if (not current or not seen or not made or not start or not lock or not made <= now < min(start, lock)
            or ev.get("status") != "scheduled" or (rec.get("state") or {}).get("kind") != "ok"):
        return
    due = min(start, lock, seen + 1800)
    for end in (rec.get("history_until"), rec.get("inventory_until"), rec.get("expires_at"), o.get("expires_at")):
        if end is not None:
            end = end if _num(end) else _epoch(end)
            if not end or end <= now:
                return
            due = min(due, end)
    market = rec["market"]
    return (ev.get("id"), rec["player"].get("id"), start, rec["sport"],
            market.get("stat"), market.get("period")), due


def _history_probability(over, under, weight=4):
    return (over + weight) / (over + under + 2 * weight)


def _window_counts(h, size):
    # These windows overlap. Only the largest is counted, the smaller ones
    # detect mismatched refreshes and impossible push counts.
    prev = (0, 0, 0)
    for length in (5, 10, 20):
        row = h[f"l{length}"]
        counts = tuple(row[k] for k in ("over", "under", "push"))
        if (type(row["n"]) is not int or row["n"] != min(length, size)
                or any(type(x) is not int or x < y for x, y in zip(counts, prev))
                or sum(counts) != row["n"]):
            return
        prev = counts
    return prev


def _exchange_form(rec, now):
    """Display only. Same exact count evidence as a half-line alternate,
    with no probability or projection inferred from the cost of an order.
    Check the game log's clock separately from the live order's clock.
    """
    if rec.get("sport") not in ("nba", "nfl") or not _on("SCOUT_EXCHANGE_FORM"):
        return
    try:
        sport, e, p, o = rec["sport"], rec["event"], rec["player"], rec["offer"]
        m, h, point = rec["market"], rec["history"], rec["point_estimate"]
        stat, line, pid, eid = m["stat"], o["line"], p["id"], e["id"]
        if (m["period"] != "full_game" or h.get("scope", "full_game") != "full_game"
                or stat not in _ALT_STATS[sport] or line % 1 != .5 or h.get("prior_only")
                or rec.get("stale") or h.get("stale") or point.get("previous_clubs_only")
                or point["model"] != "history-p1" or not _num(point["projection"])
                or type(point["n"]) is not int or point["n"] != 20
                or not re.fullmatch(_SOURCES[sport] + r"[1-9]\d*", pid)
                or p["key"] != pid.replace(":", "") or not p["name"] or " + " in p["name"]
                or not re.fullmatch(sport + r":espn:[1-9]\d*", eid)
                or len(set(e["teams"])) != 2 or {p["team"], p["opponent"]} != set(e["teams"])
                or rec["key"] != f"{sport}.{eid}.{p['key']}.{stat}.full_game.{line}"
                or not o["offer_id"] or not o["revision"] or e["status"] != "scheduled"
                or o.get("available") is False or any(d.get(k) for d in (o, e)
                    for k in ("started", "locked", "closed", "withdrawn", "canceled", "cancelled", "suspended"))):
            return
        from market_column import _stamp
        seen = _stamp(o["seen_at"])
        if not seen or seen > now or date.fromisoformat(point["through"]) >= datetime.fromtimestamp(seen, timezone.utc).date():
            return
        until = min(_stamp(e["start_utc"]), _stamp(e["lock_utc"]))
        for v in (rec.get("history_until"), rec.get("inventory_until"), rec.get("expires_at"), o.get("expires_at")):
            if v is not None:
                until = min(until, v if _num(v) else _stamp(v) or 0.)
        if not now < until:
            return
        counts = _window_counts(h, 20)
        if not counts or counts[2]:
            return
        # Same prior as the NBA/NFL alternate history reader. All twenty
        # games count once. A 0/20 sample is neither a certainty nor 50%.
        return _history_probability(*counts[:2]), {
            "n": 20, "over": counts[0], "exchange_form": point["projection"], "until": until}
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError, OSError):
        return


def _alternate_sample(rec, now):
    """Recheck the compact, validated worker receipt. No sibling's history or price."""
    sport, o, e = rec["sport"], rec["offer"], rec["event"]
    p, m, h = rec["player"], rec["market"], rec["history"]
    point, s = rec["point_estimate"], rec["scout"]
    stat, period, line = m["stat"], m["period"], o["line"]
    soccer = sport == "soccer"
    if soccer or period == "first_period":
        if not _num(rec.get("history_until")):
            return
        if soccer:
            if period != "full_game" or h["scope"] != "regulation" or h.get("verified_regulation") is not True:
                return
        elif (sport != "nhl" or not o.get("expires_at") or not _side(rec, "over") or _side(rec, "under")
              or p.get("role") not in ("F", "D") or len(h["listed_ids"]) != 2
              or not all(re.fullmatch(r"nhl:prizepicks:[1-9]\d*", v) for v in h["listed_ids"])):
            return
    supported = stat in _ALT_STATS.get(sport, ())
    if sport == "nba" and stat in ("turnovers", "ra"):
        # Exact full-game PP stats from the same player's box, including
        # rebounds + assists from one game. Never infer a period or sibling.
        supported = (period == "full_game" and rec.get("inventory_only") is True
                     and rec.get("price_ladder_only") is True
                     and m["stat_label"] == ("Turnovers" if stat == "turnovers" else "Rebs+Asts")
                     and o["over"]["offered"] is True and o["under"]["offered"] is False)
    if (not supported or m["line_type"] not in ("goblin", "demon")
            or _fantasy(stat, m.get("stat_label")) or o["platform"] != "prizepicks"
            or rec.get("stale") or rec.get("price_pending") or rec.get("forecast_pending")
            or rec.get("view_only") is not True or rec.get("research_only") is not True
            or rec.get("slip_ok") is not False or rec["state"]["kind"] != "ok"
            or e["status"] != "scheduled" or e["id_kind"] != "canonical"
            or o["revision_kind"] != "exact" or not o["offer_id"] or not o["revision"]
            or protected(s) or s.get("offer_fact") or s.get("uncalibrated") or s.get("no_stake")
            or h.get("prior_only") or h.get("nhl_position_reference") or h.get("nhl_linked_games") or point.get("previous_clubs_only")
            or point["model"] != "history-p1" or not _num(point["projection"])
            or not _num(line) or (not soccer and period != h["scope"]) or period not in (
                ("full_game", "q1", "first_half") if sport in ("nba", "nfl") else
                ("full_game", "first_period") if sport == "nhl" else
                ("full_game", "first_half") if sport == "cfb" else ("full_game",))):
        return
    eid, pid = e["id"], p["id"]
    major = sport in ("nba", "nfl")
    prefix = sport + (":nhl:" if sport == "nhl" else ":espn:")
    # Producers serialize str(line). Legacy whole totals can omit ".0".
    # Do not round a nearby price to the same key with the :g format.
    market_key = f'{eid}|{p["key"]}|{stat}|{period}|'
    if rec["key"] != market_key + str(line):
        if type(line) is not float or not line.is_integer() or rec["key"] != market_key + str(int(line)):
            return
    if soccer:
        prefix += re.escape(e["competition"]) + r":[1-9]\d*:"
    if (not re.fullmatch(prefix + r"[1-9]\d*", eid)
            or not re.fullmatch(_SOURCES[sport] + r"[1-9]\d*", pid)
            or p["key"] != (pid.replace(":", "") if major else pid)
            or not p["name"] or " + " in p["name"] or len(set(e["teams"])) != 2
            or {p["team"], p["opponent"]} != set(e["teams"])
            or s["read_rev"] != ("history-only" if soccer else "line-only" if major else "no-forecast")):
        return
    start, lock, seen = (_epoch(v) for v in (e["start_utc"], e["lock_utc"], o["seen_at"]))
    if not (seen and start and lock and seen <= now < min(start, lock) and _price_clock(o, now)[1]):
        return
    until = min(start, lock, seen + 1800, rec["inventory_until"])
    for expiry in (rec.get("history_until"), rec.get("expires_at"), o.get("expires_at")):
        if expiry is not None:
            cutoff = expiry if _num(expiry) else _epoch(expiry)
            if not cutoff:
                return
            until = min(until, cutoff)
    if (not now < until or date.fromisoformat(point["through"]) >= datetime.fromtimestamp(now, timezone.utc).date()
            or type(point["n"]) is not int or not 5 <= point["n"] <= 20):
        return
    prev = _window_counts(h, point["n"])
    if not prev:
        return
    over, under, pushes = prev
    if pushes and line != int(line) and stat != "sacks":
        return
    if over + under < 5:
        return
    return over, under, pushes, point["projection"], until


def _alternate_read(rec, now):
    if not rec.get("point_estimate"):
        return
    try:
        return _alternate_sample(rec, now)
    except (KeyError, TypeError, ValueError, OverflowError, AttributeError, OSError):
        return


def _offered_binding(r, n, at, until):
    """Fingerprint a validated response copy. The joined forecast stays untouched."""
    import hashlib
    sc, h = r["scout"], r["history"]
    # The board stamps the offer's own end after this proof is made. _price_clock() and the proof's `until` both hold it.
    offer = {k: v for k, v in r["offer"].items() if k != "expires_at"}
    fields = [r["sport"], r["key"], r["event"], r["player"], r["market"], offer,
              sc.get("read_rev"), sc.get("model_version"), sc.get("forecast_at"), sc.get("p_over"),
              h.get("scope"), h.get("l20"), r.get("inventory_until"), n, at, until]
    return hashlib.sha256(json.dumps(fields, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()).hexdigest()


def bind_offered(r, n, at, until):
    """Called only by the exact native join or the inspected 0/1 milestone log."""
    try:
        if (enabled() and type(n) is int and n >= 5 and _num(at) and _num(until) and at < until
                and _side(r, "over") and not _side(r, "under")):
            r["offered_proof"] = [n, at, until, _offered_binding(r, n, at, until)]
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
        pass  # A malformed optional observation must not remove a price.


def _offered_estimate(r, now):
    """Only the offered Over. Do not release, complement or grade an unavailable inverse."""
    try:
        n, at, until, stamp = r["offered_proof"]
        s, o, e, p, m = r["scout"], r["offer"], r["event"], r["player"], r["market"]
        sport, h = r["sport"], r["history"]
        if (type(n) is not int or n < 5 or not _num(at) or not _num(until) or not at <= now < until
                or closed(r, now) or e["status"] != "scheduled" or e["id_kind"] != "canonical"
                or r["state"]["kind"] != "ok" or r.get("stale") or r.get("price_pending") or r.get("forecast_pending")
                or not o["offer_id"] or not o["revision"] or o["revision_kind"] != "exact"
                or o["over"]["offered"] is not True or o["under"]["offered"] is not False
                or not _epoch(o["seen_at"]) <= at < min(_epoch(e["start_utc"]), _epoch(e["lock_utc"]))
                or until > min(_epoch(e["start_utc"]), _epoch(e["lock_utc"]), _epoch(o["seen_at"]) + 300)
                or not _price_clock(o, now)[1] or not _num(o["line"]) or m["period"] != "full_game"
                or r.get("slip_ok") is not False or r.get("research_only") is not True or s.get("units")
                or any(s.get(k) for k in ("chance_withheld", "reliability", "rotation_split", "uncalibrated", "letter_held"))
                or not re.fullmatch(_SOURCES[sport] + r"[1-9]\d*", p["id"])
                or not e["id"].startswith(sport + ":espn:") or not p.get("team") or not p.get("opponent")
                or len(set(e["teams"])) != 2 or set(e["teams"]) != {p["team"], p["opponent"]}
                or _offered_binding(r, n, at, until) != stamp):
            return
        if sport == "nba":
            x = h["l20"]
            from history_point.nba_forms import MILESTONES, form_probability
            if (o["platform"] != "prizepicks" or m["stat"] not in MILESTONES
                    or m["stat_label"] != MILESTONES[m["stat"]][0]
                    or m["line_type"] != "demon" or o["line"] != .5 or r.get("ladder_size") != 1
                    or not r.get("price_ladder_only") or not r.get("view_only") or protected(s)
                    or until > r["inventory_until"] or h["scope"] != "full_game" or n != x["n"] or n > 20
                    or x["push"] != 0 or x["over"] + x["under"] != n or x["over"] == x["under"]
                    or any(type(x[k]) is not int or x[k] < 0 for k in ("over", "under", "push"))):
                return
            prob, kind = form_probability(m["stat"], x["over"], n), "binary"
        else:
            f = s["offer_fact"]
            prob, kind = s["p_over"], "model"
            if (sport not in ("cfb", "cbb", "soccer") or m["line_type"] != "standard" or o["platform"] != "underdog"
                    or not _num(prob) or not 0 < prob < .5 or s["p_push"] != 0 or not s["read_rev"]
                    or not _epoch(s["forecast_at"]) <= at or not _num(s["projection"])
                    or f["kind"] != "model_side_not_offered" or f["actionable"] is not False or f["model_side"] != "under"
                    or s.get("ap") not in (None, "source_hold") or s.get("side") not in (None, "over")
                    or (s.get("p_side") is not None and s["p_side"] != prob)
                    or (protected(s) and not (sport == "soccer" and f.get("chance_withheld") is True
                        and s.get("source_hold") == "chance_withheld" and s.get("p_under") is None))):
                return
        prob = round(prob, 6)
        if 0 < prob < 1 and prob != .5:
            end = min(until, _price_deadline(o, now)[1])     # a kept answer ends with the offer too, not only with its proof
            estimate = dict(kind=kind, side="over", p=prob, model_grade=letter(sport, prob, 1.), until=end, n=n)
            return dict(r, scout=dict(s, offered_estimate=estimate, alternate_until=end))
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError, OSError):
        return


def alt_same_on():
    """SCOUT_ALT_SAME_LINE_1231=1 (off until the owner decides: it moves printed chances): one-1 for a goblin or demon at exactly the
    standard line. The same bet carries the same chance."""
    return os.environ.get("SCOUT_ALT_SAME_LINE_1231", "0").strip() == "1"


def _say(out, read, now):
    """Keep what the prop's standard line prints (view's last answer), for a goblin or demon at that very number."""
    if not alt_same_on() or not isinstance(read, Read) or not isinstance(out, dict) or out.get("price_ladder_only"):
        return
    at, sc = getattr(read.lines, "at", None), out.get("scout") or {}
    line = (out.get("offer") or {}).get("line")
    if (at is None or line != at[1] or standard_line.app_of(out) != at[0] or sc.get("std") or out.get("comparison_only")
            or protected(sc) or not all(_num(sc.get(k)) for k in ("p_over", "p_under"))):
        return
    until = min(_donor_until(out, now), *(sc[k] for k in ("donor_until", "alternate_until") if _num(sc.get(k))), math.inf)
    if now < until < math.inf:
        read.std_said = _alt_ident(out), line, {k: sc.get(k) for k in ("p_over", "p_under", "p_push", "chance_basis", "side", "ap")}, until


def _standard_said(rec, read, now):
    """The printed read of the standard row at this very line: (its numbers, until), or None. Same event, player, start, sport, stat and
    period only. A standard row that prints no chance says nothing here: the goblin or demon keeps its own estimate."""
    got = getattr(read, "std_said", None) if alt_same_on() else None
    if got and got[1] == rec["offer"]["line"] and got[0] == _alt_ident(rec) and now < got[3]:
        return got[2:]
    return None


def _as_standard(rec, new, said, sides, sample):
    """The goblin or demon with the standard line's own chance. Its projection stays its recent form; it has no stake and no `grade`."""
    was, until = said
    if sample:
        until = min(until, sample[4])
        new["projection"] = sample[3]
    # Both sides on sale and the standard line names none (its projection and its chance disagree): this line names none either.
    side = sides[0] if len(sides) == 1 else was["side"]
    new.update(side=side, p_side=was["p_" + side] if side else None, p_push=was["p_push"], ap=was["ap"] or "model", alternate_until=min(until, rec["inventory_until"]),
               validation=dict(kind="alternate_model", label="Standard line's chance",
                               detail="The standard line has this same number, so both lines show the same chance."
                                      + (" The projection shows recent player form." if sample else "")),
               **{"p_" + s: was["p_" + s] if s in sides else None for s in SIDES})
    if was["chance_basis"] is not None:
        new["chance_basis"] = was["chance_basis"]
    if side:
        new["model_grade"] = letter(rec["sport"], new["p_side"], 1.)
    return dict(rec, scout=new, research_only=True, slip_ok=False, view_only=True)


def _waits(rec, read):
    """A goblin or demon at the standard number that came before the standard row: it is read again once that row has printed."""
    return bool(alt_same_on() and rec.get("price_ladder_only") and read.lines is not None and read.lines.at is not None
                and read.lines.at[1] == rec["offer"]["line"] and read.std_said is None)


def _heard(rec, read):
    return bool(alt_same_on() and rec.get("price_ladder_only") and read.std_said is not None and read.std_said[1] == rec["offer"]["line"])


def _alt_ident(rec):
    return (rec["event"]["id"], rec["player"]["id"], _epoch(rec["event"]["start_utc"]), rec["sport"], rec["market"]["stat"],
            rec["market"]["period"])


def _special_view(rec, read, now):
    """A real PP rung without a standalone payout. Never inject a fixed
    Goblin/Demon prior into a forecast or influence the standard prop.
    A research probability needs a separate, exact observation model.
    """
    t = time.time() if now is None else now
    if (rec.get("scout") or {}).get("alternate_until") is not None:
        clean = dict(rec["scout"], side=None, grade=None, units=0., p_side=None,
                     p_over=None, p_under=None, p_push=None, projection=None)
        for key in ("ap", "model_grade", "chance_basis", "alternate_until"):
            clean.pop(key, None)
        clean["validation"] = dict(kind="research", label="Alternate line", detail=clean.get("stake_reason"))
        rec = dict(rec, scout=clean)
    if "history_until" in rec and (not _num(rec["history_until"]) or rec["history_until"] <= t):
        rec = dict(rec)
        rec.pop("point_estimate", None)
        return rec
    if closed(rec, t) or not _num(rec.get("inventory_until")) or rec["inventory_until"] <= t:
        return rec
    sc, line = rec["scout"], rec["offer"]["line"]
    new = dict(sc, grade=None, units=0., units_model=0.)
    sides = [s for s in SIDES if _side(rec, s)]
    lines = getattr(read, "lines", None)
    at = lines.at if lines else None
    ref = dict(line=at[1], grade=read.given) if at else dict(line=None, grade=None)
    label = _ladder_label(at[1], ref["grade"]) if at else "Alternate line"
    why = ("PrizePicks prices the full entry. A letter refers to the standard line only."
           if at else "Price depends on the full entry. No standard line is available for this prop.")
    new.update(std=ref, hold={"short":label,"label":label,"code":"std_line","reason":why},
               validation={"kind":"research","label":label,"detail":why})
    # Short verified logs supply a recent-form point only. The sample
    # requirement for a separate side read remains unchanged.
    if (rec.get("point_estimate") and _num(rec.get("history_until"))
            and (rec.get("sport") == "soccer" or (rec.get("sport") == "nfl"
                 and rec["market"]["stat"] == "field_goals" and rec["market"]["period"] == "first_half"))):
        new["alternate_until"] = min(rec["history_until"], rec["inventory_until"])
    if rec.get("sport") == "nba":
        from history_point.nba_forms import MILESTONES
        if rec["market"]["stat"] in MILESTONES:
            return dict(rec, scout=new)
    sample = _alternate_read(rec, t)
    if sides and (said := _standard_said(rec, read, t)):
        return _as_standard(rec, new, said, sides, sample)
    po, how = None, None
    matched = read and line in read.one and line in read.model
    if matched and isinstance(read, Read) and rec["sport"] in _ALT_STATS:
        # person() may also group by name or by a ten-minute time bucket.
        # A native grade requires the exact event, player and start instead.
        proof = read.one[line][2]
        matched = (proof and proof[0] == (rec["event"]["id"], rec["player"]["id"], _epoch(rec["event"]["start_utc"]),
                                           rec["sport"], rec["market"]["stat"], rec["market"]["period"]) and t < proof[1])
        if matched and sample:
            sample = (*sample[:4], min(sample[4], proof[1]))
    if matched:
        # Use only an already graded model result on the exact number.
        po, how = soft(rec, _sig(read.model[line][0]), line in getattr(read, "both", ()), read, t), "model"
    elif sample:
        # Posterior predictive chance conditional on a decision. Symmetric
        # pseudocounts cannot pick a side. Eight pseudo-games overstated
        # rare hockey results (especially first-period goals). In a Dec 21
        # date split, lighter shrinkage reduced game-averaged Brier loss
        # in both windows (1P 215/19 games, full 339/23). This retrospective
        # check uses current lines and repeats athletes, not live calibration.
        over, under = sample[:2]
        weight = 4
        if rec["sport"] == "nhl":
            weight = 1 if rec["market"]["period"] == "first_period" else 2
        po, how = _history_probability(over, under, weight), "history"
    elif read and (line in read.books or line in read.own):
        price = read.price(line)
        if price and price[2] == line and price[1] >= 2:
            po, how = _sig(WEIGHTS.get(rec["sport"], WEIGHT)[0] * price[0]), "books"
    if sample:
        over, under, pushes, projection, until = sample
        if how == "history":
            detail = (f"History estimate from {over + under} decided games at this line, adjusted toward even. "
                      "Pushes are excluded. No matchup adjustment.")
            new["p_push"] = round(pushes / (over + under + pushes), 6)
        else:
            detail = "Sport model at this exact line. The projection shows recent player form."
        new.update(projection=projection, alternate_until=until, chance_basis="excl_push",
                   validation=dict(kind="alternate_" + how, label="Recent form" if how == "history" else "Model estimate",
                                   detail=detail))
        if round(po, 6) == .5 or (how == "history" and projection == line):
            new.update(side=None, grade=None, p_side=None, p_over=None, p_under=None, p_push=None)
            return dict(rec, scout=new, research_only=True, slip_ok=False, view_only=True)
    if _num(po) and 0 < po < 1 and round(po, 6) != .5:
        side = sides[0] if len(sides) == 1 else ("over" if po >= .5 else "under")
        new.update(p_over=round(po,6) if "over" in sides else None,
                   p_under=round(1-po,6) if "under" in sides else None,
                   p_side=round(po if side=="over" else 1-po,6), side=side,
                   ap=how)
        if sample:
            new["model_grade"] = letter(rec["sport"], new["p_side"], 1.)
    return dict(rec, scout=new, research_only=True, slip_ok=False, view_only=True)


def _listed_quote(rec):
    """An exact price comparison cannot borrow the underlying line's prediction.

    This is a second guard in case an older cache copied a standard row wholesale.
    Preserve the observed price, source, expiry and identity for comparison.
    """
    reason = "Sleeper lists this market for price comparison only."
    sc = dict(side=None, grade=None, units=0., units_model=0., p_side=None, p_over=None, p_under=None,
              p_push=None, projection=None, range80=None, read_rev=None, model_version=None, forecast_at=None,
              no_stake="comparison", stake_reason=reason,
              hold=dict(label="View only", short="View only", reason=reason, code="comparison"),
              validation=dict(kind="research", label="View only", detail=reason))
    return dict(rec, scout=sc, comparison_only=True, view_only=True, research_only=True,
                slip_ok=False, pick_ok=False, market_chance=None, parity=None)


def _soccer_decision(rec):
    """A one-sided soccer restriction takes precedence over a generic grade.
    Only the source can release its missing price, inverse or joint forecast.
    """
    if not isinstance(rec, dict) or rec.get("sport") != "soccer" or rec.get("extra") or rec.get("price_ladder_only"):
        return
    o, m, sc = rec.get("offer") or {}, rec.get("market") or {}, rec.get("scout") or {}
    if (o.get("platform") not in ("prizepicks", "underdog") or m.get("line_type") not in ("standard", "balanced", None)
            or bool(_side(rec, "over")) == bool(_side(rec, "under"))):
        return
    fact = sc.get("offer_fact") if isinstance(sc.get("offer_fact"), dict) else {}
    if rec.get("price_pending") or str(sc.get("read_rev") or "").startswith("price-check-"):
        return "pending"
    if m.get("stat") == "goalie_saves_combo" and not sc.get("forecast_at"):
        return "pair"
    if fact.get("actionable") is False or protected(sc):
        return "unavailable"
    if fact.get("kind") == "one_sided" and (fact.get("stake") or sc.get("units_model", sc.get("units")) == 0):
        return "payout"


def _restricted_view(rec, decision):
    """Keep the offered-side estimate and the model's separate availability fact.
    A withheld inverse does not withhold the independently verified offered side.
    """
    s = dict(rec.get("scout") or {})
    fact = s.get("offer_fact") or {}
    if decision == "payout":
        # A carried forecast may have an earlier positive amount in its copy.
        # The current decision must never advertise that superseded stake.
        reason = fact.get("stake") or s.get("stake_reason") or "Stake 0U."
        if str(reason).startswith("Stake ") and not str(reason).startswith("Stake 0U"):
            reason = "Stake 0U."
    else:
        reason = {"pending": "The price changed. No grade for this line.",
                  "pair": "No combined goalkeeper forecast.",
                  "unavailable": "The model’s side is unavailable. Stake 0U."}[decision]
        s.update(grade=None)
        for k in ("featured", "model_grade", "letter_held", "sizing", "shown", "chance_basis"):
            s.pop(k, None)
        inverse = fact.get("chance_withheld") and not (s.get("chance_withheld") or s.get("reliability"))
        if decision != "unavailable" or (protected(s) and not inverse):
            s.update(p_side=None, p_over=None, p_under=None, p_push=None)
            if decision != "unavailable":
                s.update(side=None)
        if inverse:
            side = "under" if _side(rec, "over") else "over"
            s["p_" + side] = None
            s.update(source_hold="chance_withheld", ga=MARK, ap="source_hold")
        if protected(s) or decision != "unavailable":
            if "%" in str((s.get("validation") or {}).get("detail") or ""):
                s["validation"] = dict(s["validation"], detail=reason)
        if (protected(s) or decision != "unavailable") and fact:
            f = s["offer_fact"] = dict(fact)
            f.pop("model_p", None)
            if "%" in str(f.get("label") or ""):
                f["label"] = f.get("text")
            if "%" in str(f.get("stake") or ""):
                f["stake"] = reason
    # A saved two-way forecast with no quote on the model side can still
    # settle the opposite side if a member chooses to track it personally.
    # Never derive its price or chance by complementing the missing side.
    if (decision == "unavailable" and fact.get("kind") == "side_not_offered"
            and rec.get("sport") in ("soccer", "tennis") and not protected(s)
            and s.get("forecast_at") and s.get("read_rev") and not rec.get("view_only")
            and not rec.get("price_ladder_only") and not rec.get("extra")
            and rec.get("manual_track") is not False and (rec.get("state") or {}).get("kind") == "ok"
            and (rec.get("market") or {}).get("line_type") in ("standard", "balanced", None)
            and (rec.get("offer") or {}).get("platform") in ("underdog", "prizepicks")
            and (s.get("hold") or {}).get("short") in (None, ESTIMATE)):
        sides = [side for side in SIDES if _side(rec, side)]
        if len(sides) == 1 and fact.get("model_side") in SIDES and sides[0] != fact["model_side"]:
            p = s.get("p_" + sides[0])
            if _num(p) and 0 < p < 1:
                s.update(ga=MARK, ap="model", hold=None, side=sides[0], p_side=p, personal_side=sides[0])
                reason = "Only this side is offered. Personal tracking only. Stake 0U."
    s.update(units=0., units_model=0., no_stake="model_zero", stake_reason=reason)
    out = dict(rec, scout=s)
    if decision != "payout":
        out.update(research_only=True, slip_ok=False)
    s.pop("featured", None)
    if (rec.get("parity") or {}).get("sizes_pct") is not None:
        out["parity"] = {k: v for k, v in rec["parity"].items() if k != "sizes_pct"}
    return out


def _requires_source_hold(rec):
    """Distinguish a safety hold from the NBA/NFL closed-letter switch.

    The latter has a separate board model. Only an exact private join on
    both revisions can release that model. Never trust a visible label,
    forecast from another app, or a missing index after restart.
    """
    s = rec.get("scout") or {}
    if not protected(s):
        return False
    if rec.get("sport") not in ("nba", "nfl") or s.get("reliability"):
        return True
    if (s.get("offer_fact") or {}).get("chance_withheld"):
        return True
    if not _on("SCOUT_GEN_SOURCE_HOLDS"):
        return False
    import sys
    o = rec.get("offer") or {}
    snap = getattr(sys.modules.get("workspace_sports"), "_SNAP", {}).get(rec["sport"]) or {}
    x = (snap.get("index") or {}).get((o.get("platform"), o.get("offer_id"))) or {}
    return not (x.get("gen_hold") == "gate" and x.get("gen_wh") == "cw-1204b"
                and x.get("rev") and x["rev"] == o.get("revision")
                and x.get("read_rev") and x["read_rev"] == s.get("read_rev"))


def _sold_against(rec):
    """proj-1227: one side offered, and a projection of ours (workspace_points.PROVEN) favours the other one. The row had a side and a letter
    from the recent games before the projection came, so it keeps both, read from the projection now: 0U, never on a slip."""
    s = rec.get("scout") or {}
    return ((s.get("offer_fact") or {}).get("kind") == "model_side_not_offered" and s.get("model_version") in workspace_points.PROVEN
            and s.get("no_stake") == "model_zero" and not protected(s))


def _binding_offer(rec):
    """One app can veto a recommendation even when another has the same number.

    Read the raw offer before one-1 copies any fields and before ap-1 replaces
    the scout block. No side is inferred from a missing price or short history.
    """
    if not isinstance(rec, dict):
        return
    s = rec.get("scout") or {}
    if not isinstance(s, dict):
        return
    fact = s.get("offer_fact")
    if isinstance(fact, dict):
        if fact.get("actionable") is False and not _sold_against(rec):
            return "unavailable"
        if fact.get("stake"):
            return "payout"
    if _requires_source_hold(rec):
        return "withheld"
    if rec.get("astra_research"):
        return "native_research"
    if s.get("no_stake") == "model_zero":
        return "allocation"
    if dota_funding.missing(rec):
        return "dota_history"
    if rec.get("sport") == "cs2" and not s.get("ap"):
        # Native sel-1 is a display permission. A pregame Lean has no
        # independent letter to size. Check both raw and already sized rows.
        own = s.get("units_model", s.get("units"))
        if (s.get("ga") == MARK or s.get("letter_held")
                or ((rec.get("market") or {}).get("stat") in ("kills", "hs")
                    and s.get("grade") in (None, "Lean", "LEAN") and s.get("side") in SIDES
                    and s.get("model_version") and s.get("forecast_at") and _num(own) and own == 0)):
            return "native_research"


_MODEL_0U = "The model allocated 0U to this line."


def no_units(sport):
    """Why a sport's own line has 0U. A soccer or tennis line only says that it has no stake."""
    name = sport if sport in ("soccer", "tennis") else None
    return f"This {name} line is shown without a stake." if name else _MODEL_0U


def _bound_result(rec, original, lock=None):
    """Final veto after grade sharing, sizing and comparison-line formatting."""
    lock = lock or _binding_offer(original)
    if not lock or not isinstance(rec, dict):
        return rec
    if lock == "unavailable":
        return _restricted_view(original, "unavailable")
    if lock == "dota_history":
        return dota_funding.held(rec)
    if dota_funding.missing(original):
        # A stronger veto (e.g. payout) keeps its own explanation.
        rec = dict(rec, research_only=True, slip_ok=False)
    sc, raw = rec.get("scout") or {}, original.get("scout") or {}
    # A comparison without any units already has its own explanation.
    if (sc.get("std") or (lock == "withheld" and sc.get("sizing") and sc.get("no_stake"))) and not sc.get("units") and not sc.get("featured"):
        return rec
    fact = raw.get("offer_fact") or {}
    if lock == "withheld":
        reason = "The sport model withheld this estimate. Research only. Stake 0U."
    elif lock == "payout":
        reason = fact.get("stake") or "This offer has no stake."
    elif lock == "native_research":
        reason = "Research only. Stake 0U."
    elif _sold_against(original):
        reason = workspace_points.NO_STAKE if sc.get("side") else "The model’s side is unavailable. Stake 0U."
    else:
        reason = (None if raw.get("units") else raw.get("stake_reason")) or (
            no_units(rec.get("sport")) if rec.get("sport") in ("soccer", "tennis") else "The sport model allocated 0U.")
    # Keep the specific evidence warning on an already restricted research
    # card. The final veto still clears every allocation and featured marker.
    detail = lock == "withheld" and sc.get("no_stake") == "missing_history" and rec.get("research_only")
    if detail:
        reason = "No verified recent sample for this market. Stake 0U."
    s = dict(sc, units=0., units_model=0., no_stake="missing_history" if detail else "model_zero", stake_reason=reason)
    s.pop("featured", None)
    s.pop("stake_basis", None)
    s.pop("stake_until", None)
    if lock == "payout":
        s["offer_fact"] = fact
    if lock == "withheld" and isinstance(s.get("validation"), dict) and s.get("ap"):
        s["validation"] = dict(s["validation"], label="Research grade")
    out = dict(rec, scout=s)
    if original.get("manual_track") is not None:
        out["manual_track"] = original["manual_track"]
    if (rec.get("parity") or {}).get("sizes_pct") is not None:
        out["parity"] = {k: v for k, v in rec["parity"].items() if k != "sizes_pct"}
    return out


def _shared_side(rec, original):
    """Check an approved one-way CS2 price again when one-1 changed its chance."""
    if not isinstance(original, dict) or rec is original or original.get("sport") != "cs2":
        return rec
    raw = original.get("scout") or {}
    fact = raw.get("offer_fact")
    if not isinstance(fact, dict) or fact.get("kind") != "one_sided":
        return rec
    sc = rec.get("scout") or {}
    if sc.get("std") or (sc.get("side"), sc.get("p_side")) == (raw.get("side"), raw.get("p_side")):
        return rec
    import offer_sides
    checked = offer_sides.apply(dict(rec, scout=dict(sc)))
    if lock := _binding_offer(checked):
        return dict(_bound_result(checked, checked, lock), slip_ok=False)
    return rec


# A price veto is attached to a specific book, even where one-1 shares a
# probability. The generic ap-1 fallback also writes units_model=0; that
# placeholder alone is not a native risk decision.
_OFFER_ZERO = {
    "price_old": "No current exchange price for this side. Stake 0U.",
    "exchange_only": "Exchange price for comparison only. Stake 0U.",
    "no_edge": "The book price leaves no edge. Stake 0U.",
    "push_basis": "The grade depends on excluding pushes. Stake 0U.",
    "grade_only": "This grade is for research only. Stake 0U.",
    "model_zero": "The model assigned no stake to this line. Stake 0U.",
    "missing_history": "No verified recent sample for this market. Stake 0U.",
    "pair_research": "This player pair has no joint model allocation. Stake 0U.",
    "unmatched_forecast": "No sport model forecast matches this offer. Stake 0U.",
}


def _offer_zero(rec, now=None):
    if not isinstance(rec, dict):
        return
    sc = rec.get("scout") or {}
    if sc.get("pe") is False:
        return "no_edge"
    if sc.get("pb"):
        return "push_basis"
    key = sc.get("no_stake")
    if key in (None, "grade_only", "exchange_only") and _unpriced_exchange(rec, now):
        return "price_old"
    # An explicit display-only quote is never a board budget. Compact
    # comparisons may omit the empty history fields in a full quote.
    if ((rec.get("view_only") is True or rec.get("exchange_only") is True)
            and _price_source(rec) in EXCHANGES
            and (key == "grade_only" or not isinstance(key, str) or key not in _OFFER_ZERO)):
        return "exchange_only"
    if isinstance(key, str) and key in _OFFER_ZERO:
        return key
    if sc.get("ga") == MARK and not sc.get("ap") and rec.get("slip_ok") is False:
        return "grade_only"
    if sc.get("elig") and sc.get("units") == 0:
        return "model_zero"


def _stake_snapshot(sport):
    import sys
    module = ("workspace_sports" if sport in ("nba", "nfl") else
              "workspace_expansion" if sport in ("soccer", "tennis") else "workspace_newsports")
    return getattr(sys.modules.get(module), "_SNAP", {}).get(sport) or {}


_Observation = namedtuple("_Observation", "book seen price_until until poll_until")


def _observation(rec, sport, now, prices):
    """A publication repeats the same observation instant across many prices.
    Reuse only an exact source and valid timestamp on this board at this now.
    Ages, independent expiries, and malformed or future times keep both checks.
    """
    offer, event = rec.get("offer"), rec.get("event")
    if (type(offer) is not dict or "age_s" in offer or "expires_at" in offer or rec.get("sport") != sport
            or type(event) is not dict or type(start := event.get("start_utc")) is not str or len(start) > 48
            or type(lock := event.get("lock_utc")) is not str or len(lock) > 48
            or type(seen := offer.get("seen_at")) is not str or len(seen) > 48):
        return None
    book = _price_source(rec)
    if len(book) > 64:
        return None
    key = sport, now, book, seen, start, lock
    value = prices.get(key, _NONE)
    if value is _NONE:
        from market_column import _stamp
        at, end = _price_deadline(offer, now, book, sport)
        tip, freeze = _stamp(start), _stamp(lock)
        value = None
        if at and tip and freeze and now > 0:
            # A stale quote still suppresses an older relay. Its poll can
            # have a later future boundary even after this price expires.
            limits = end, tip, freeze
            future = min((v for v in limits if now < v), default=math.inf)
            value = _Observation(book, at, end, min(limits), future)
        if len(prices) < 256:
            prices[key] = value
    return value


def _poll_horizon(rec, now, limit, observation=None):
    """A different row can expire even when the funded offers are unchanged.
    Keep the first boundary only, never the decoded record or a list of clocks."""
    if observation is not None:
        limit = min(limit, observation.poll_until)
    else:
        event = rec.get("event") or {}
        for key in ("start_utc", "lock_utc"):
            value = event.get(key)
            if value is not None:
                end = value if _num(value) else _epoch(value)
                if end and now < end < limit:
                    limit = end
    forecast = (rec.get("scout") or {}).get("forecast_at")
    if forecast is not None:
        observed = _epoch(forecast)
        if observed and now < observed < limit:
            limit = observed
    if observation is not None and not rec.get("market_chance"):
        return limit
    for key in (("offer", "market_chance") if observation is None else ("market_chance",)):
        source = rec.get(key)
        if not isinstance(source, dict):
            continue
        for field in ("expires_at", "seen_at"):
            value = source.get(field)
            if value is None:
                continue
            end = value if _num(value) else _epoch(value)
            if not end:
                continue
            if field == "seen_at" and end <= now:
                window = offer_sizing.quote_window(rec.get("sport"), key == "offer" and _price_source(rec) in EXCHANGES)
                end = offer_sizing.quote_deadline(source, end, window)
            if now < end < limit:
                limit = end
    return limit


def _poll_origin(src):
    """Only confirmed reads may share the original observation and stop."""
    current = src.get("at"), src.get("gen"), src.get("stop")
    chain = src.get("_poll_chain")
    return chain[0] if chain and chain[1:] == current else (current[0], current[2])


def _proof_stamp(sport):
    """Keep immutable proof inputs separate from poll times. No board or index is retained."""
    snap = _stake_snapshot(sport)
    flags = tuple(os.environ.get(k) for k in (
        "SCOUT_GEN_ALL_SPORTS", "SCOUT_GEN_BOARD_LETTERS", "SCOUT_GEN_SOURCE_HOLDS",
        "SCOUT_EVERY_TRACK", "SLIP_QUALITY_V2", "SLIP_BOOK_CHECK", "SLIP_SKIP_MARKETS",
        "SCOUT_PRICE_GUARD", "SCOUT_SELECTION_PRICE", "SCOUT_GRADE_VALUE", "SCOUT_UNITS_ALL",
        "SCOUT_CURVE_ORDER", "SCOUT_EXCHANGE_FORM"))
    import self_audit
    listings = clocks = None
    if sport in ("nba", "nfl"):
        import workspace_listings
        v = workspace_listings._now(sport)
        if v:
            listings = (v.get("gen"), v.get("full_at"), id(v.get("omit")), id(v.get("payouts")),
                        id(v.get("again")), workspace_listings.seen_again_on(), _poll_origin(v))
            clocks = v.get("full_at"), v.get("at"), v.get("stop")
    publication = (snap.get("gen"), snap.get("built_at"), id(snap.get("index")), self_audit.gen(),
                   listings, flags, tuple((k, (v or {}).get("state")) for k, v in (snap.get("feeds") or {}).items()),
                   _poll_origin(snap))
    return publication, snap.get("at"), clocks, snap.get("price_due")


def _unchanged_poll(proof, current, now):
    """Only a confirmed poll inside all ORIGINAL deadlines can reuse a grade.
    Never advance the cached proof, even across a long run of 304s."""
    if proof["sport"] not in ("nba", "nfl"):
        return False
    import gen_sports
    import workspace_listings
    published, at, listing, due = proof["stamp"]
    latest, new_at, new_listing, new_due = current
    checked = proof.get("checked")
    if (published != latest or due != new_due or not all(_num(x) for x in (checked, now, at, new_at))
            or not 0 < at <= checked <= now or not at <= new_at <= now
            or checked // 86400 != now // 86400 or now - at >= gen_sports.MAX_AGE_S
            or (due is not None and (not _num(due) or now >= due))):
        return False
    if listing is None or new_listing is None:
        return listing is new_listing
    full, seen, stop = listing
    _, new_seen, new_stop = new_listing
    return (all(_num(x) for x in (full, seen, stop, new_seen, new_stop))
            and 0 < full <= seen <= checked and seen <= new_seen <= now < stop <= new_stop
            and now - seen < workspace_listings.NOW_S)


def _proof_fresh(hit):
    if "curve_order" in hit and hit["curve_order"] != _on("SCOUT_CURVE_ORDER"):
        return False
    if "listing_panel" in hit:
        import nfl_listing_prices as lp
        if lp.token(time.time(), hit.get("listing_sport", "nfl")) != hit["listing_panel"]:
            return False
    switch = hit.get("period_switch")
    if switch and derived_forecast.state(switch[0]) != switch[1]:
        return False
    proof = hit.get("funding")
    if proof and time.time() >= min(proof.get("exchange_until", math.inf), proof.get("alternate_until", math.inf),
                                    proof.get("donor_until", math.inf)):
        return False
    if not proof or "sport" not in proof:
        # A research-only standard can have only a donor clock. It still
        # stops being the current grade after a confirmed inventory pull.
        if hit.get("listing_basis"):
            import workspace_ready
            return not workspace_ready.withdrawn(hit["listing_sport"], hit["listing_basis"], time.time())
        return True
    sport = proof["sport"]
    stamp = _stake_snapshot(sport).get("at")
    now = time.time()
    if now >= proof.get("poll_until", math.inf):
        return False
    current = _proof_stamp(sport)
    if current != proof["stamp"] and not _unchanged_poll(proof, current, now):
        return False
    # A denial has no clock to expire. Only a newer publication can reverse it.
    return "until" not in proof or (_num(stamp) and 0 <= now - stamp < proof["age"] and now < proof["until"])


def _stake_deadline(raw, rec, x, snap, now, lead, newer):
    """All bounds apply together. The lead belongs to tip and lock, not quote expiry."""
    import self_audit
    sport = rec["sport"]
    o, event = rec["offer"], rec["event"]
    key = o["platform"], o["offer_id"]
    if (not all(key) or self_audit.held_key(sport, *key)
            or closed(raw, now) or closed(rec, now) or event.get("status") != "scheduled"
            or any(item.get(k) for item in (x, event, o)
                   for k in ("started", "cancelled", "canceled", "closed", "locked", "suspended"))
            or o.get("promotional") or rec["market"].get("promo")):
        return 0
    def deadline(value):
        return value if _num(value) else (_epoch(value) or 0)
    stop = deadline(event.get("start_utc")) - lead
    for value in (event.get("lock_utc"), x.get("start"), x.get("lock_utc")):
        if value is not None:
            stop = min(stop, deadline(value) - lead)
    for source in (raw, rec, o, x, event, raw["scout"], rec["scout"]):
        for k in ("expires_at", "history_until", "inventory_until", "stake_until", "donor_until"):
            if source.get(k) is not None:
                stop = min(stop, deadline(source[k]))
    if sport in ("nba", "nfl"):
        import workspace_listings as listings
        import workspace_sports as ws
        latest = listings._now(sport)
        if latest and (key in (latest.get("omit") or ()) or key in (latest.get("payouts") or ())):
            return 0
        if str(key[1]).startswith("i-"):     # no independent funding from a listing-only row
            return 0
        seen = deadline(o.get("seen_at"))
        if not 0 < seen <= now:
            return 0
        if (latest and latest.get("gen") is not None and latest["gen"] == snap.get("gen")
                and listings.seen_again_on() and now < (latest.get("stop") or 0)):
            again = (latest.get("again") or {}).get(key)
            if _num(again) and seen < again <= now:
                seen = again
                stop = min(stop, latest["stop"])
        stop = min(stop, seen + ws.STALE_S)
    elif newer:
        import workspace_newsports as ws
        if not 0 < snap["built_at"] <= now:
            return 0
        stop = min(stop, ws._tab_deadline(x["row"]), snap["built_at"] + ws.SNAPSHOT_MAX_AGE_S)
    else:
        import workspace_expansion as ws
        if not ws._eligible(x["offer"], sport, now):
            return 0
        stop = min(stop, deadline(x["offer"]["observed_at"]) + 300, deadline(x["offer"]["start"]) - lead)
    return stop


def _board_proof(raw, rec, now):
    """Only an independently qualified board letter can fund a grade-only row.

    Read the current private index in memory, never start a fetch or rebuild
    a pool from inside a board build. A stale/missing join cannot authorize.
    """
    sc, o = rec["scout"], rec.get("offer") or {}
    if (not _num(sc.get("units"))
            or sc["units"] <= 0 or sc.get("sizing") or rec.get("extra")
            or (rec.get("market") or {}).get("line_type") != "standard"
            or not all((o.get(k) or {}).get("offered") for k in SIDES)):
        return False
    from datetime import timezone
    import gen_sports as gen
    import slip_quality as sq
    sport, src = rec.get("sport"), raw["scout"]
    newer = sport in sq.NEWER_SPORTS
    if newer:
        if not gen.is_newer(sport) or not gen.every_track.on():
            return False
    elif sport not in ("nba", "nfl", "soccer", "tennis") or not gen.board_on():
        return False
    book = o.get("platform")
    snap = _stake_snapshot(sport)
    now = time.time() if now is None else now
    if not _num(snap.get("at")) or not 0 <= now - snap["at"] < gen.MAX_AGE_S:
        return False
    x = (snap.get("index") or {}).get((book, o.get("offer_id")))
    reserve = newer and sc.get("grade") in sq.FILL_GRADES and sc.get("grade") not in sq.NEWER_GRADES
    checked = dict(rec, scout=dict(sc, no_stake=None), gen_board=not newer, pick_ok=True, result_ok=True)
    if (not x or not o.get("revision") or not src.get("read_rev") or not src.get("forecast_at")
            or src.get("ga") != MARK or not src.get("model_version")
            or any(s.get("pe") is False or s.get("pb") or s.get("no_stake") not in (None, "grade_only")
                   or any(s.get(k) for k in ("elig", "uncalibrated", "source_hold", "letter_held",
                          "reliability", "chance_withheld", "sizing", "hold", "std")) for s in (src, sc, x))
            or _binding_offer(raw) or sq.source_exclusion(raw, x)
            or (not reserve and not gen.letter_ok(checked))):
        return False
    if sport in ("nba","nfl"):
        if not (x.get("ga") == MARK and x.get("rev") == o["revision"] and x.get("read_rev") == src["read_rev"]
                and x.get("l") == o.get("line") and x.get("e") == raw["event"]["id"]
                and x.get("pid") == raw["player"]["id"] and x.get("st") == raw["market"]["stat"]
                and x.get("scope") == raw["market"]["period"]):
            return False
    else:
        published = x.get("rec") or {}
        if not isinstance(published, dict):
            return False
        origin, price = published.get("scout") or {}, published.get("offer") or {}
        if not (origin.get("ga") == MARK and origin.get("read_rev") == src["read_rev"]
                and price.get("revision") == o["revision"] and price.get("line") == o.get("line")
                and prop_key(published) == prop_key(raw)):
            return False
    stamp = datetime.fromtimestamp(now, timezone.utc)
    stop = _stake_deadline(raw, rec, x, snap, now, sq.LEAD_S, newer)
    if not now < stop or not 0 < (_epoch(src.get("forecast_at")) or 0) <= now:
        return False
    why = sq.exclusion(checked, stamp, snap.get("feeds") or {}, True)
    if reserve and why == "grade":
        # Existing gen-1 reserve only. The ranked board gate never accepts these.
        why = sq.exclusion(checked, stamp, snap.get("feeds") or {}, True, relaxed=True)
    return stop if not why and gen.readable(sport, x, raw, rec, snap) else False


def _offer_budget(rec, original, now=None, *, board=True):
    key = _offer_zero(original, now)
    if key in ("price_old", "exchange_only"):
        rec = dict(rec, slip_ok=False)
    if not key:
        return offer_sizing.funded(rec, original) if board else rec
    s, raw = rec.get("scout") or {}, original.get("scout") or {}
    # Keep the comparison's lack of a stake, or a more specific guard
    # applied during this read. None of these can authorize a board stake.
    if not s.get("units") and not s.get("featured") and (s.get("std") or
            (s.get("no_stake") in RESEARCH_ONLY_REASONS and s.get("stake_reason")) or s.get("sizing")):
        return rec
    if key == "grade_only" and board:
        try:
            if until := _board_proof(original, rec, now):
                funded = dict(s, units_model=0., stake_basis="board",
                              stake_reason=f"Board stake {s['units']:g}U. The sport model assigned 0U.")
                funded.pop("no_stake", None)
                funded["stake_until"] = until
                return offer_sizing.funded(dict(rec, scout=funded), original, board=True)
        except (AttributeError, KeyError, IndexError, TypeError, ValueError, OverflowError, OSError):
            pass   # malformed or incomplete private evidence is no proof
    reason = raw.get("stake_reason")
    if not (isinstance(reason, str) and "0U" in reason and not raw.get("units")):
        reason = _OFFER_ZERO[key]
    blocked = dict(s, units=0., units_model=0., no_stake=key, stake_reason=reason)
    blocked.pop("featured", None)
    blocked.pop("stake_basis", None)
    blocked.pop("stake_until", None)
    out = dict(rec, scout=blocked)
    if original.get("manual_track") is True:
        out["manual_track"] = True
    if (rec.get("parity") or {}).get("sizes_pct") is not None:
        out["parity"] = {k:v for k,v in rec["parity"].items() if k != "sizes_pct"}
    return out


def _lean_budget(rec, original):
    """A fallback half unit is not a recommendation. Keep a genuine native
    allocation or a separately verified board budget at a supported price.
    Do not change the projection, side, letter or tracking entitlement.
    """
    if not isinstance(rec, dict):
        return rec
    s = rec.get("scout") or {}
    if isinstance(s, dict) and s.get("grade") not in ("Lean", "LEAN"):
        return rec
    if (not enabled() or not offer_sizing.selection_enabled() or not _num(s.get("units"))
            or s["units"] <= 0 or s.get("std")):
        return rec
    src = (original or {}).get("scout") or {}
    own = src.get("units_model", src.get("units"))
    if s.get("stake_basis") == "board" and not s.get("ap"):
        ref = offer_sizing.reference(rec, s.get("side"))
        p = offer_sizing.own_chance(s, sport=rec.get("sport"))
        if ref and p is not None and p > ref[0] + 5e-7:
            return rec
    elif not (s.get("ap") or (_num(own) and own <= 0) or
              (_num(s.get("units_model")) and s["units_model"] <= 0)):
        return rec
    sc = dict(s, units=0., no_stake="model_zero",
              stake_reason="Research only. No qualifying stake for this Lean. Stake 0U.")
    for key in ("stake_basis", "stake_until", "featured"):
        sc.pop(key, None)
    out = dict(rec, scout=sc)
    if (rec.get("parity") or {}).get("sizes_pct") is not None:
        out["parity"] = {k:v for k,v in rec["parity"].items() if k != "sizes_pct"}
    return out


def _obsolete_pick(rec):
    s = (rec.get("scout") or {}) if isinstance(rec, dict) else {}
    return ((s.get("ap") == "usual" and (s.get("side") in SIDES or s.get("p_side") is not None))
            or (s.get("ga") == MARK and s.get("ap") and s.get("p_side") == .5))


def _slip_bound(rec, original):
    if isinstance(original, dict) and _expired_exchange(original.get("scout")):
        return view(original)
    if _expired_donor(original, time.time()):
        return _without_donor(original)
    if _obsolete_pick(original):
        return dict(view(original), slip_ok=False)
    lock = _binding_offer(original)
    if not lock:
        shared = _shared_side(rec, original)
        if _offer_zero(original):
            return dict(_offer_budget(shared, original, board=False), slip_ok=False)
        return _lean_budget(shared, original)
    return dict(_bound_result(rec, original, lock), slip_ok=False)


def _expired_exchange(sc, now=None):
    end = sc.get("exchange_until") if isinstance(sc, dict) else None
    return end is not None and (not _num(end) or (time.time() if now is None else now) >= end)


def _funded_until(row, now):
    """A positive display is only usable while its own quote and evidence are current."""
    s = (row.get("scout") or {}) if isinstance(row, dict) else {}
    if not (_num(s.get("units")) and s["units"] > 0 and offer_sizing.value_enabled()):
        return row
    now = time.time() if now is None else now
    try:
        end = _donor_until(row, now)
    except (TypeError, AttributeError, OverflowError, OSError, ValueError):
        end = 0.
    if end > now:
        if math.isfinite(end) and s.get("stake_until") != end:
            return dict(row, scout=dict(s, stake_until=end))
        return row
    reason = "This offer or its supporting data is no longer current. Stake 0U."
    hold = dict(s, units=0., units_model=0., stake_reason=reason, no_stake="price_old",
                sizing=dict(version=offer_sizing.VERSION, reason="price_old", side=s.get("side")))
    for key in ("stake_basis", "stake_until", "featured"):
        hold.pop(key, None)
    out = dict(row, scout=hold, slip_ok=False)
    if (row.get("parity") or {}).get("sizes_pct") is not None:
        out["parity"] = {k:v for k,v in row["parity"].items() if k != "sizes_pct"}
    return out


def _measured_point(sc):
    """A workload, rotation or rate estimate is a mean, not an inverse of P(Over)."""
    return (_num(sc.get("projection")) and
            ((sc.get("projection_model") and sc.get("projection_at")) or sc.get("lineup_changed")))


def _point_hold(rec, *, split=None, member=None):
    """Keep the original estimate, probability mass and source clock together.

    A changed lineup with no authorized side cannot inherit a new one from
    an app, a stale projection or a recent-form estimate.
    """
    s = rec["scout"]
    hold = s.get("hold") or {}
    member = member or rec
    display = member.get("scout") or {}
    if split and not protected(s):
        line, point = rec["offer"]["line"], s["projection"]
        value = f"{point:.2f}" if round(point, 2) != line else f"{point:g}"
        po, pu = s.get("p_over"), s.get("p_under")
        same = (_num(po) and _num(pu) and po != pu and (po > pu) == (split == "over"))
        signal = "The probability" if same else "The separate line comparison"
        reason = (f"The projection is {value}. {signal} favors {split.title()} {line:g}. "
                  "The estimates disagree, so there is no pick.")
        hold = dict(hold, code="point_split", short="Models differ", label="Models differ", reason=reason)
    elif not hold:
        if s.get("lineup_changed"):
            hold = dict(short="Starting lineup changed", label="Starting lineup changed",
                        reason="The starting lineup changed. This offer has no current pick.")
        else:
            hold = dict(short="No pick", label="No pick", reason="The model withheld a direction for this offer.")
    reason = hold.get("reason") or hold.get("short") or "No pick at this line."
    new = {k:v for k,v in s.items() if k not in _HOLD_SKIP}
    if split and not protected(s):
        new["rotation_split"] = True
    if display.get("std"):
        # Keep the pointer to the normal line. No borrowed letter on a split.
        new["std"] = dict(display["std"], grade=None)
    if isinstance(new.get("shown"), dict):
        new["shown"] = dict(new["shown"], p_side=None)
    new.update(point_hold=True, side=None, p_side=None, grade=None, hold=hold, units=0., units_model=0.,
               no_stake=s.get("no_stake") or "model_hold", stake_reason=reason + " Stake 0U.",
               validation=dict(kind="research", label=hold.get("short"), detail=reason))
    out = dict(rec, market=member["market"], scout=new, research_only=True, slip_ok=False)
    out.pop("parity", None)
    return out


def _on_basis(rec):
    """truth-1231: a row already shown with the completed game log is graded again on the list its number was made from."""
    if "history_basis" not in rec:
        return rec
    rec = dict(rec, history=rec["history_basis"])
    del rec["history_basis"]
    return rec


# truth-1231: every sentence here that names a number of past games. (the sentence, the same one without the number)
_FROM_LIST = re.compile(r"History estimate from (\d+) decided games at this line, adjusted toward even\.")
_OVER_LAST = re.compile(r"Over in (\d+) of the last (\d+) games at this line\.")
_FORM_LAST = re.compile(r"from the last (\d+) games against this line\.")
_SHARE_LAST = re.compile(r"(Over|Under) in (\d+) of the last (\d+) games, weighed")
_WENT = re.compile(r"Went (over|under) in (\d+) of (\d+) games\.")
EARLIER = " The chance uses an earlier game list than the results shown."


def _counts_said(text, shown, was, part):
    """One sentence beside the results of its card. shown = the l20 a member sees, was = the l20 the chance was made from when that is an
    earlier list, part = nobody checked that these are the player's last games (workspace_listings._part)."""
    if not isinstance(text, str) or "games" not in text:
        return text
    n, sides = shown.get("n"), {s: shown.get(s) for s in SIDES}
    decided = (sides["over"] or 0) + (sides["under"] or 0)
    new = text
    if was is not None:
        if was != shown:
            new = _FROM_LIST.sub("History estimate at this line, adjusted toward even.", new)
        new = _OVER_LAST.sub(lambda m: m[0] if (int(m[1]), int(m[2])) == (sides["over"], decided) else "From past games at this line.", new)
        new = _SHARE_LAST.sub(lambda m: m[0] if (int(m[2]), int(m[3])) == (sides[m[1].lower()], decided) else "Past results at this line, weighed", new)
        new = _WENT.sub(lambda m: m[0] if (int(m[2]), int(m[3])) == (sides[m[1]], decided) else "Past results at this line.", new)
        new = _FORM_LAST.sub(lambda m: "against this line." if int(m[1]) != n else m[0], new)
        if new != text:
            new += EARLIER
        new = _FORM_LAST.sub(r"from \1 games against this line.", new)        # as many games, but not the last ones
    if part:
        new = _OVER_LAST.sub(r"Over in \1 of \2 games at this line.", new)
        new = _SHARE_LAST.sub(r"\1 in \2 of \3 games, weighed", new)
        new = _FORM_LAST.sub(r"from \1 games against this line.", new)
    return new


def _counts_agree(rec):
    """No sentence on a card names another number of games than the results beside it, and none calls a list with a gap the last games.
    Words only. The same row comes back when nothing is said."""
    if not isinstance(rec, dict) or not ("history_basis" in rec or rec.get("history_part")) or not isinstance(rec.get("scout"), dict):
        return rec
    l20 = lambda h: (h or {}).get("l20") or {}
    shown, was, sc, new = l20(rec.get("history")), l20(rec["history_basis"]) if "history_basis" in rec else None, rec["scout"], {}
    say = lambda text: _counts_said(text, shown, was, bool(rec.get("history_part")))
    if (text := say(sc.get("stake_reason"))) != sc.get("stake_reason"):
        new["stake_reason"] = text
    for block, key in (("validation", "detail"), ("hold", "reason")):
        old = sc.get(block)
        if isinstance(old, dict) and (text := say(old.get(key))) != old.get(key):
            new[block] = dict(old, **{key: text})
    return dict(rec, scout=dict(sc, **new)) if new else rec


def view(rec, read=None, now=None, *, _seen=None):
    """The member's copy of one row; a contract of the Kalshi tab, there and on a card, by _kalshi_view as well."""
    if isinstance(rec, dict) and rec.get("price_only"):
        return rec                                           # Kalshi's live stream: a price beside the others, without a letter, side or chance
    out = _view_of(rec, read, now, _seen=_seen)              # the row itself only; its other form (_kalshi_as) starts clean
    out = _counts_agree(_kalshi_view(rec, read, now, out) if _kalshi_form(rec) else out)
    if alt_same_on():
        _say(out, read, time.time() if now is None else now)
    return out


def _kalshi_form(rec):
    """A contract of the Kalshi tab: "tab" as the tab lists it, "card" as a card shows it (card_books._as_exchange), else None."""
    o = rec.get("offer") if isinstance(rec, dict) else None
    app = o.get("platform") if isinstance(o, dict) else None
    return "tab" if app == "kalshi_props" else "card" if app == "kalshi" and o.get("tab") == "kalshi_props" else None


def _kalshi_as(rec, form):
    """The same contract in the other form: a tab says what a side costs as its price, a card as its ask."""
    o, tab = rec["offer"], form == "tab"
    if _kalshi_form(rec) == form:
        return rec
    sides = {}
    for k in SIDES:
        v = o.get(k) if isinstance(o.get(k), dict) else {}
        sides[k] = {"offered": v.get("offered") is True, "price" if tab else "ask": v.get("ask" if tab else "price")}
    o = {k: v for k, v in o.items() if k != "tab"} if tab else dict(o, tab="kalshi_props")
    return dict(rec, offer=dict(o, platform="kalshi_props" if tab else "kalshi", **sides))


def _kalshi_asks(read, rec, board=None):
    if _kalshi_form(rec) == "tab" and standard_line.kalshi_on():
        read.board = read.board or board
        read.asks = (read.asks or []) + [standard_line.entry(_kalshi_as(rec, "card"))]


def _kalshi_aside(rec, out, lines):
    """_aside, and a card keeps showing the chance it showed beside the letter."""
    new = _aside(out, lines)
    if _kalshi_form(rec) == "card" and new is not out:
        new["scout"]["std"]["chance"] = True
    return new


def _kalshi_view(rec, read, now, out, lines=None, tab=None):
    """std-3 (Dec 30, 2026): a Kalshi ladder's nearest rung became a standard line of its own beside another number everybody else uses
    (Under 9.5 points with an A, PrizePicks at 5), and a card, which reads the same contract as an ask, said another letter than the tab.
    A contract at a number that is no other app's or sportsbook's standard shows its chance without a letter; where nobody else has the
    prop, as before. Tab and card say one letter, the lower of the two. A letter only goes down or away here; the chance never moves.
    lines: the prop's standards where the read does not have the tab's own yet; tab: the read the tab makes of a prop only it has."""
    sc = out.get("scout") if isinstance(out, dict) else None
    if not isinstance(sc, dict) or not sc.get("grade") or not standard_line.kalshi_on():
        return out
    lines = lines or getattr(read, "lines", None)
    if not _side(rec, "over") and not _side(rec, "under"):    # nothing for sale
        return _kalshi_aside(rec, out, lines)
    if lines is not None:
        others, line = lines.without_kalshi(), rec["offer"].get("line")
        # beside a whole number ("5") the contract's own price decides as well: 4.5 for 33 cents is no even line, nor is one without a price
        if others is not None and (line not in others.halves()
                                   or line not in others.numbers() and not standard_line.even_asks(_kalshi_as(rec, "card"))):
            return _kalshi_aside(rec, out, others)
        if lines.side(standard_line.entry(_kalshi_as(rec, "tab"))):
            return _kalshi_aside(rec, out, others or lines)
    board = asks = None
    if _kalshi_form(rec) == "tab":
        board, asks = getattr(read, "board", None), getattr(read, "asks", None)
    if asks and board is None and standard_line.Lines(asks).side(standard_line.entry(_kalshi_as(rec, "card"))):
        return _kalshi_aside(rec, out, lines)                # the board does not list the prop at all: a card stands at another rung
    low = _view_of(_kalshi_as(rec, "card" if _kalshi_form(rec) == "tab" else "tab"), board or tab or read, now).get("scout") or {}
    was, name = sc["grade"], low.get("grade")
    if name is None and (low.get("std") or tab is not None or board is not None):
        return _kalshi_aside(rec, out, getattr(tab or read, "lines", None))
    if was in RANK and name in RANK and RANK.index(name) > RANK.index(was):
        kept = {k: v for k, v in sc.items() if k != "featured"}
        return dict(out, scout=dict(kept, grade=name, **{k: low[k] for k in ("units", "units_model", "stake_reason") if k in low and k in sc}))
    return out


def _view_of(rec, read=None, now=None, *, _seen=None):
    if isinstance(rec, dict) and ("history_newest" in rec or "history_basis" in rec):
        # truth-1231 (workspace_listings._newest): the results a member sees come from every finished game. The number is
        # still made from the row's own first list, so this changes no side, chance, projection, letter or stake.
        shown = rec["history"] if "history_basis" in rec else rec["history_newest"]
        raw = _on_basis(rec)
        raw = {k: v for k, v in raw.items() if k != "history_newest"}
        out = _view_of(raw, read, now, _seen=_seen)
        out = dict(out, history=shown, history_basis=raw["history"])
        if "parity" in out:
            import board_parity
            out = board_parity.attach(out)                   # its last-10 comparison follows the results shown beside it
        return out
    # _seen is (standard-line entry, donor deadline) from this exact JSON
    # offset and clock. New rows, alternate reads and later calls start clean.
    if isinstance(rec, dict) and _expired_exchange(rec.get("scout"), now):
        # A comparison tail can be returned already graded, without the
        # original inputs. Keep only the separately saved projection.
        sc = rec["scout"]
        reason = "The exchange price needs a fresh check."
        prior = sc.get("no_stake")
        held = {k: sc[k] for k in ("read_rev", "forecast_at", "confirmed_at", "model_version", "source_hold") if k in sc}
        held.update(side=None, p_side=None, p_over=None, p_under=None, p_push=None, grade=None,
                    units=0., units_model=0., no_stake=prior if prior and prior != "exchange_only" else "price_old",
                    stake_reason=reason,
                    projection=sc.get("exchange_projection"), hold=dict(code="price_old", short="Price expired",
                         label="Price expired", reason=reason), validation=dict(kind="research", label="Price expired", detail=reason))
        return dict(rec, scout=held, research_only=True, slip_ok=False)
    if isinstance(read, Read) and read._paired and isinstance(rec, dict):
        now = time.time() if now is None else now
        if read.expired_pair(rec, now):
            # A card can see a withdrawal before the replacement board.
            # Preserve alternate-line restrictions without reusing the vote.
            old = read
            _seen = None
            read = Read(old.sport, old.stat, old.label)
            read.lines = old.lines
            read.add(rec, now)
    if isinstance(rec, dict) and rec.get("sport") == "nfl" and "nfl_period_form" in rec:
        from history_point import nfl_period_form
        raw = dict(rec)
        proof = raw.pop("nfl_period_form")
        raw.pop("point_estimate", None)
        raw.pop("history_until", None)
        raw["scout"] = {k: v for k, v in raw["scout"].items() if k != "alternate_until"}
        return nfl_period_form.display(view(raw, read, now), proof, time.time() if now is None else now)
    if isinstance(rec, dict) and rec.get("cs2_research_only"):
        import cs2_research_listings
        return cs2_research_listings.display(rec)
    if isinstance(rec, dict) and rec.get("sport") == "soccer" and "soccer_form" in rec:
        import soccer_form
        raw = dict(rec)
        proof = raw.pop("soccer_form")
        raw.pop("point_estimate", None)
        raw.pop("history_until", None)
        raw["scout"] = {k: v for k, v in raw["scout"].items() if k != "alternate_until"}
        out = view(raw, read, now)
        return soccer_form.display(out, proof, time.time() if now is None else now)
    if isinstance(rec, dict) and rec.get("sport") == "tennis" and "form_projection" in rec:
        import form_projection
        return form_projection.display(rec, now)
    if isinstance(rec, dict) and ("offered_proof" in rec or (rec.get("scout") or {}).get("offered_estimate")):
        # Apply all native restrictions first. No evidence field can change the
        # pick, its price, eligibility, or the terms on a saved forecast.
        raw = dict(rec)
        proof = raw.pop("offered_proof", None)
        if raw["scout"].get("offered_estimate"):
            raw["scout"] = {k:v for k,v in raw["scout"].items() if k not in ("offered_estimate", "alternate_until")}
        out = view(raw, read, now)
        return _offered_estimate(dict(out, offered_proof=proof), time.time() if now is None else now) or out
    lock = _binding_offer(rec)
    if lock == "unavailable" and not _soccer_decision(rec):
        return _restricted_view(rec, "unavailable")
    raw = (rec.get("scout") or {}) if isinstance(rec, dict) else {}
    if ((raw.get("lineup_changed") and (raw.get("hold") or raw.get("side") not in SIDES))
            or ((raw.get("rotation_split") or raw.get("point_hold")) and raw.get("hold") and _measured_point(raw))):
        return _point_hold(rec)
    if not lock and getattr(read, "exact", None) and isinstance(rec, dict):
        import nfl_listing_prices as lp
        selected = lp.select(read, rec, time.time() if now is None else now)
        if selected is not read:
            candidate = _member_view(rec, selected, now)
            s = candidate.get("scout") or {}
            if s.get("ap") == "books" and not s.get("units") and not s.get("units_model"):
                return dict(candidate, scout=dict(s, listing_price=lp._SCOPE[read.sport][0]), research_only=True, slip_ok=False)
    if raw.get("listing_price"):
        out = _without_donor(rec)
        out["scout"].pop("listing_price", None)
        return out
    out = _member_view(rec, read, now, _seen)
    if isinstance(out, dict) and out.get("sport") == "tennis":
        display = out.get("scout") or {}
        if display.get("projection") is not None and _set_price_only(out, display):
            out = dict(out, scout=dict(display, projection=None))
    if _measured_point(raw):
        sc = out.get("scout") or {}
        point, line = raw["projection"], (rec.get("offer") or {}).get("line")
        side = sc.get("side")
        if (_num(line) and side in SIDES and not graded(rec)
                and (point - line) * (1 if side == "over" else -1) < 0):
            return _point_hold(rec, split=side, member=out)
        if sc.get("projection") != point:
            out = dict(out, scout=dict(sc, projection=point))
    if not lock or _soccer_decision(rec):
        return _funded_until(_lean_budget(_offer_budget(_shared_side(out, rec), rec, now), rec), now)
    return _funded_until(_bound_result(out, rec, lock), now)


def _near_price_neighbor(read, line, po):
    """An even price can switch sides to match the projection. Limit that
    reflection only where it crosses a directly priced, unreflected neighbor."""
    mid = read.centre()
    if mid is None or mid == line or not read.form or read.model or abs(po - .5) >= NEAR:
        return None
    direction = 1 if line > mid else -1
    other = line + direction
    if other not in read.both or other not in read.books:
        return None
    # No interpolation through a third price. Adjust the outer rung only.
    for known in (read.both, read.own, read.books, read._singles, read._payouts, read.modifiers, read.one):
        if known and any((x - line) * direction < 1 for x in known if x != line):
            return None
    z = (read.form[0] - other) / spread("nba", read.stat, max(other, .3), read.label)
    ref = _sig(WEIGHTS["nba"][0] * read.books[other][0] + .05 * max(-CLAMP, min(CLAMP, z)))
    distance = abs(mid - line) / spread("nba", read.stat, max(.3, mid, line), read.label)
    candidate = round(.5 - direction * (_phi(distance) - .5), 6)
    if 0 < (.5 - candidate) * direction < (.5 - round(ref, 6)) * direction < (.5 - po) * direction:
        return candidate, other
    return None


def _native_price_neighbor(read, line, po, now):
    """Attenuating both inputs can invert a pair even though each input
    agrees with the model. Use its actual adjacent forecast as a bound."""
    model = read.model_at(line)
    if not model or not model[1] or abs(model[2] - line) != 1:
        return None
    moved, _, other = model
    src = read.one.get(other)
    book, count, _ = read.books[line]
    if (not src or now >= src[3] or other not in read.both or count < 2
            or src[1][ONE.index("p_push")] != 0):
        return None
    anchor = src[1][ONE.index("p_over")]
    if not _num(anchor) or not .005 < anchor < .995:
        return None
    wb, wm, _ = WEIGHTS["nba"]
    if round(_sig(wb * book + wm * moved), 6) != po:
        return None                          # Never undo a cap, side change or payout restriction.
    direction = other - line
    if (0 < direction * (po - .5) < direction * (anchor - .5)
            and min(direction * book, direction * moved) >= direction * _logit(anchor)):
        return round(anchor, 6), other
    return None


def _ordered_aside(out, raw, read, now, checked=False):
    """Member display only, after removing all grade and stake fields.
    Leave the native model, shared calculation, and draft proof untouched."""
    if raw.get("sport") != "nba" or not read:
        return out
    sc = out.get("scout") or {}
    how = sc.get("ap")
    if how not in ("model+books", "books") or not one_on() or not standard_line.on() or not _on("SCOUT_CURVE_ORDER"):
        return out
    line = raw["offer"]["line"]
    if ((sc.get("hold") or {}).get("code") != "std_line"
            or out.get("slip_ok") or not out.get("research_only") or sc.get("side") not in SIDES
            or sc.get("grade") or sc.get("units") or sc.get("p_push") != 0 or read.period
            or not _num(line) or line % 1 != .5 or line in read.one or line not in read.both
            or line not in read.books or line in read.lines.numbers() or (not checked and now >= _donor_until(raw, now))
            or not all(_num(sc.get(k)) for k in ("p_over", "p_under"))):
        return out
    said = read.said.get(line)
    po = sc["p_over"]
    if not said or said[1] != how or said[2].get("at") != line or not _num(said[0]) or round(said[0], 6) != po:
        return out
    if how == "model+books":
        bound = _native_price_neighbor(read, line, po, now)
    else:
        bound = _near_price_neighbor(read, line, po) if said[2].get("reflected") else None
    if not bound:
        return out
    better, other = bound
    detail = sc.get("validation") or {}
    text = (f" This estimate matches the model at {other:g} because both inputs favor the easier line."
            if how == "model+books" else f" This line is closer to the projection than {other:g}, so the estimate is closer to even.")
    return dict(out, scout=dict(sc, p_over=better, p_under=round(1 - better, 6),
                               p_side=better if sc["side"] == "over" else round(1 - better, 6),
                               validation=dict(detail, adjacent_line=other, detail=detail.get("detail", "") + text)))


def _without_new(rec):
    """The row without a number read from a full-game forecast."""
    return dict(rec, scout={k: v for k, v in rec["scout"].items() if k != "period_forecast"})


def _member_view(rec, read=None, now=None, seen=None):
    """The member's copy of one row (a new dict), or the row itself when nothing changes: its own grade on a standard line, its chance and
    the standard line's grade on any other one (std-1)."""
    now = time.time() if now is None else now
    if _expired_donor(rec, now):
        return _without_donor(rec)
    if read is not None and (now >= read.donor_until or (not read.inputs and now >= _donor_until(rec, now))):
        read = None
        seen = None
    if read is not None and read.period is False and (rec.get("scout") or {}).get("period_forecast"):
        rec = _without_new(rec)                              # withdrawn: this row as before
        seen = None
    raw = rec
    if isinstance(rec, dict) and rec.get("sleeper_listing_only"):
        return _listed_quote(rec)
    if isinstance(rec, dict) and rec.get("price_ladder_only"):
        return _special_view(rec, read, now)
    one = read is not None and one_on()
    decision = _soccer_decision(rec)
    if decision:
        out = _restricted_view(rec, decision)
        if decision != "payout":
            return out
    else:
        if one and isinstance(rec, dict):
            pick = read.one.get((rec.get("offer") or {}).get("line"))
            # An identical pick cannot replace any field. Every difference
            # still takes the full as_one path, including the app's veto.
            if pick and (seen is None or len(pick[1]) != len(ONE)
                         or not _same_pick(rec.get("scout") or {}, ONE, pick[1])):
                rec = as_one(rec, pick, now)
        if rec is not raw:
            seen = None
        out = _view(rec, read, now, seen[1] if seen is not None else None)
        if (raw.get("scout") or {}).get("period_forecast") and "period_forecast" not in (out.get("scout") or {}):
            raw = _without_new(raw)                          # sent back to today's reading: its stake and sentence too
        out = offer_sizing.apply(_supported_stake(out, raw), raw)
        # A second read of an existing held estimate must not acquire an
        # unrelated app's deadline simply because it joined this group.
        if (read is not None and math.isfinite(read.donor_until)
                and not ((raw.get("scout") or {}).get("source_hold") and raw["scout"] == out.get("scout"))
                and (read.inputs > 1 or read.from_full
                or (read.one and not graded(raw))) and (out.get("scout") or {}).get("ap") in ("model", "model+books", "form", "books")):
            # Matching form on another app is not borrowed when this row
            # supplies the very same estimate and games without that app.
            if not (out["scout"]["ap"] == "form" and read.form and read.form == _form(raw)
                    and not (read.from_full or read.books or read.own or read.model)
                    and read.both == {raw["offer"]["line"]} and all(_side(raw, side) for side in SIDES)):
                until = min(read.donor_until, out["scout"].get("donor_until", math.inf))
                out = dict(out, scout=dict(out["scout"], donor_until=until))
    lines = getattr(read, "lines", None)
    if not isinstance(rec, dict):
        return out
    if lines is None:
        return _aside(out) if _by_name(rec) else out
    x = seen[0] if seen is not None else standard_line.entry(as_offered(rec), known=lines.main)
    side = lines.side(x)
    if one and standard_line.on():
        if _orphan(raw, lines):
            return _aside(out, lines)
        kind = (raw.get("market") or {}).get("line_type")
        if kind in ("alternate", "alt") and lines.at is not None and x is not None and not side:
            out = dict(out, market=dict(out["market"], line_type="standard"))       # its number is the prop's standard one: it reads as that
    if side and not standard_line.its_own(rec):       # its own number moved since these reads were made: still a standard line
        return _ordered_aside(_aside(out, lines, read.given), raw, read, now, seen is not None)
    if x is not None and lines.at == x[:2] and read.given is None:
        sc = out.get("scout") or {}
        read.given = None if sc.get("hold") else sc.get("grade")
    return out


_ASIDE = ("grade", "units", "units_model", "stake_basis", "stake_until", "stake_reason", "no_stake", "sizing", "featured", "letter_held", "model_grade", "line_chance")
# Keep source key order when copying the scout block. The exclusions are
# identical across every row of every board.
_DROP_SKIP = frozenset(_DROP)
_ASIDE_SKIP = frozenset(_ASIDE)
_HOLD_SKIP = _ASIDE_SKIP.union(("ap", "ga", "std", "pays_less"))
_NO_PICK_SKIP = _DROP_SKIP.union(_ASIDE_SKIP, ("pays_less", "range80", "std"))


def _orphan(rec, lines):
    """one-1: a goblin, a demon or an alternate of a prop nobody lists a standard line for."""
    return lines.at is None and one_on() and standard_line.named(rec)


def _by_name(rec):
    """No board was graded yet, or it does not know this prop: only the app's own word (goblin, demon, alternate) says it is a side line."""
    return standard_line.on() and standard_line.Lines().side(standard_line.entry(rec))


def _ladder_label(line, given):
    return f"Standard line {line:g}" + (" · " + given if given else "")


def _aside_label(line, given):
    return f"Graded at {line:g} \u00b7 {given}" if given else f"Standard line {line:g}"


def _aside(rec, lines=None, given=None):
    """std-1: a goblin, a demon, an alternate or a ladder's other rung. Its own chance stays; the letter and the stake are the standard
    line's. A prop without any standard line has nothing to point at: its lines show their chance and nothing else (one-1; with
    SCOUT_ONE_CHANCE=0 a Lean at the smallest stake, as before).
    lines None: the prop's other lines are not known here, so the row names no number."""
    sc = rec.get("scout") or {}
    if sc.get("side") not in SIDES or not (sc.get("grade") or sc.get("units")):
        return rec
    if lines is not None and lines.at is None and not one_on():
        if sc.get("grade") in (None, "Lean", "D"):
            return rec
        u = min(sc["units"], LEAN_STAKE) if _num(sc.get("units")) else LEAN_STAKE
        return dict(rec, scout=dict(sc, grade="Lean", units=u, stake_reason=_stake_text("Lean", u)))
    new = {k: v for k, v in sc.items() if k not in _ASIDE_SKIP}
    if lines is None:
        new.update(grade=None, units=None, stake_reason=None, std={"line": None, "grade": None},
                   hold={"label": "Model estimate", "short": "Model estimate", "code": "std_line",
                         "reason": "Grader grades the standard line. This is another line for the same prop, so it shows its own chance only."})
        return dict(rec, scout=new)
    if lines.at is None:
        new.update(grade=None, units=None, stake_reason=None, std={"line": None, "grade": None},
                   hold={"label": "Model estimate", "short": "Model estimate", "code": "std_line",
                         "reason": "Grader grades standard lines. No app lists one for this prop, so this line shows its own chance only."})
        return dict(rec, scout=new)
    at = f"{lines.at[1]:g}"
    new.update(grade=None, units=None, stake_reason=None, std={"line": lines.at[1], "grade": given},
               hold={"label": "Model estimate", "short": _aside_label(lines.at[1], given), "code": "std_line",
                     "reason": f"Grader grades the standard line, {at}. This is another line for the same prop, so it shows its own chance only."})
    return dict(rec, scout=new)


def _no_pick(rec, read, *, even=False, evidence=""):
    """A prior or a projection right on the line has no player-specific direction."""
    sc = rec.get("scout") or {}
    if even and not read.period:
        mid = sc.get("projection") if _num(sc.get("projection")) else read.form[0] if read.form else None
    else:
        mid = read.centre()
    if mid is None and sc.get("ap") == "usual" and sc.get("projection") == rec["offer"]["line"]:
        mid = sc["projection"]  # already converted to the line's scale on the first pass
    reason = "missing_history"
    if even:
        detail = (evidence + " Neither side is favored at this line.").strip()
        reason = "grade_only"
    elif mid is not None:
        detail = ("The full-game estimate scales to this period’s line." if read.from_full
                  else "The projection matches the line. Neither side is favored.")
        reason = "grade_only"
    elif (rec.get("history") or {}).get("prior_only"):
        detail = "Player history only. Match details are unverified."
    elif _population_only(sc):
        detail = sc["hold"].get("reason") or "No player results were used for this estimate."
    elif (sc.get("ap") == "usual" and (sc.get("hold") or {}).get("code") == "no_side"
          and sc.get("source_hold") and sc["hold"].get("reason")):
        detail = sc["hold"]["reason"]
    elif (rec.get("inventory_only") and rec.get("sport") in ("nba", "nfl")
          and str((rec.get("market") or {}).get("stat") or "").startswith("pp_combo_")):
        reason, detail = "pair_research", "No joint forecast for this player pair."
    elif sc.get("read_rev") == "no-forecast":
        reason, detail = "unmatched_forecast", "No sport model forecast matches this offer."
    else:
        detail = "No player projection or two-way price supports a pick at this line."
    label = "Research only"
    new = {k: v for k, v in sc.items() if k not in _NO_PICK_SKIP}
    new.update(side=None, grade=None, units=0., units_model=0., no_stake=reason,
               p_side=None, p_over=None, p_under=None, p_push=None,
               projection=round(mid, 2) if mid is not None else None, ga=MARK, ap="usual",
               stake_reason=detail + " Stake 0U.",
               hold=dict(short=label, label=label, reason=detail, code="no_side"),
               validation=dict(kind="research", label=label, detail=detail))
    if protected(sc):
        new["source_hold"] = sc.get("reliability") or "chance_withheld"
    out = dict(rec, scout=new, slip_ok=False, research_only=True)
    out.pop("parity", None)
    return out


def _view(rec, read=None, now=None, checked_until=None):
    """One row by itself."""
    now = time.time() if now is None else now
    if not isinstance(rec, dict):
        return rec
    real, rec = rec, as_offered(rec)
    if checked_until is None and closed(rec, now):
        return real
    sc, sport = rec.get("scout") or {}, rec.get("sport")
    # A comparison tail may be read again after its raw bytes were freed.
    # This copy already has its own named, independent estimate. Its source
    # is still held. It must not borrow the lead app's native validation or
    # feed its own estimate back through the model as a second observation.
    if (sc.get("source_hold") and sc.get("ga") == MARK and sc.get("ap") not in (None, "usual")
            and rec.get("research_only") and rec.get("slip_ok") is False
            and (sc.get("validation") or {}).get("kind") == "every_prop"):
        return real
    if sc.get("ga") == MARK and sc.get("ap") and sc.get("p_side") == .5:
        return _no_pick(real, read or Read(sport, rec["market"]["stat"]), even=True)
    if graded(rec):
        was = sc
        # This side and its offer stay fixed through the letter and stake calculations.
        price = ratio(rec, sc["side"]) if pays_on() else _NONE
        short = price is not _NONE and price is not None and price < SHORT
        sc = _counted(rec, sc, read, now, price=price, short=short)
        if short:
            sc = dict(sc, pays_less=True)                    # std-1: such a pick stands behind the standard-price ones on the board
        proj = None if _measured_point(sc) else _fits(rec, sc)
        if proj is not None:
            sc = dict(sc, projection=proj)
        side = sc["side"]
        name = None if sc.get("letter_held") else sc.get("grade")
        own = sc["units"] if _num(sc.get("units")) and sc["units"] > 0 else 0.0
        if own and sc.get("grade") == was.get("grade") and (own <= LEAN_STAKE or not half(sport)):
            return real if sc is was else dict(real, scout=sc)
        u = stake(sport, name, ratio(rec, side) if price is _NONE else price, _cap(sc))
        u = min(u, own) if own else u                        # the model's own stake never rises here
        less = "" if sc.get("grade") == was.get("grade") or not short else PAYS_LESS
        new = dict(sc, units=u, units_model=own, stake_reason=less + _stake_text(name, u))
        said = _said(sc.get("validation"))
        if said is not None:
            new["validation"] = said
        out = dict(real, scout=new)
        if rec is not real:                                  # a line without an offered side of its own: the page prints its stake too
            out["extra"] = dict(real["extra"], graded=real["extra"].get("graded") or VERSION)
        return out
    # A standalone card may receive just the other app's displayed pick
    # from lead(), with no model or centre. Rebuild this record's own
    # research view locally. Never use the sibling's side as an observation.
    if read is None or (protected(sc) and read.one and read.bare() and read.period is None
                        and not read._singles and _form(rec) is not None):
        checked_until = None
        m = rec.get("market") or {}
        read = Read(sport, m.get("stat"), m.get("stat_label") or "")
        read.add(rec, now)
    one = [s for s in SIDES if _side(rec, s)]
    line = rec["offer"]["line"]
    if (sc.get("ap") == "usual" and sc.get("projection") == line and not read.form
            and not read.model and not read.price(line)):
        # A re-read of a tied projection cannot turn into a payout-only pick.
        return _no_pick(real, read)
    # A book tab can arrive after the parent board. Never leave a standalone
    # exchange payout in the shared cache for that unrelated app to inherit.
    solitary = (len(one) == 1 and _price_source(rec) in EXCHANGES and line not in read.both
                and not any(src not in EXCHANGES and x for src, (_, x) in (read._singles or {}).get(line, {}).items()))
    # These are this exact offer's sides. The shared lookup can skip chance
    # entirely, and a miss need not inspect the same two legs again.
    po, how, x = (chance(rec, read, now, _sides=one) if solitary else
                  read.once(line, lambda: chance(rec, read, now, _sides=one)))
    if po is None:
        return _no_pick(real, read)
    if round(po, 6) == .5:
        evidence = _basis(how, x, rec, None, po, None) if how in ("books", "model+books") or "exchange_form" in x else ""
        return _no_pick(real, read, even=True, evidence=evidence)
    side = one[0] if len(one) == 1 else ("over" if po >= .5 else "under")
    p = po if side == "over" else 1 - po
    if (read.unproven and how == "model" and round(p, 3) >= workspace_points.UNPROVEN_LIMIT and workspace_points.PROVEN.get(sc.get("model_version")) is not False
            and not (read.lines and read.lines.side(standard_line.entry(rec)))):
        return _view(real, None, now)                        # another app's unproven projection moved to this standard line: too sure, its own reading
    if read.period and how == "model" and not read.period[0].PROVEN and round(p, 3) >= workspace_points.UNPROVEN_LIMIT and not (
            read.lines and read.lines.side(standard_line.entry(rec))):
        read.sure = True                                     # too sure for a number not proven on real lines: today's reading; build() does so for the whole prop
        return _view(_without_new(real), None, now)
    r = ratio(rec, side)
    name = letter(sport, p, r)
    exchange_form = how == "form" and len(one) == 1 and _price_source(rec) in EXCHANGES
    if (x.get("modifier_pair") or exchange_form) and name != "D":
        name = "Lean"
    if sport in CROWDED and how in ("books", "model+books") and name in ("A+", "A", "A-"):
        name = "B"
    if one_on():
        top = read.one.get(line)                             # one-1: never a better letter than the published pick of this very line
        top = top and (top[1][_LETTER] if top[1][_LETTER] in RANK else "Lean")
        if top and name in RANK and RANK.index(name) < RANK.index(top):
            name = top
        elif how in ("share", "payout") and len(one) == 2 and name != "D":
            name = "Lean"                                    # read from another app's one-sided line: a chance, never a letter
    if read.period and how == "model" and not read.period[0].PROVEN:
        name = _no_better(name, rec, side, len(one) == 2)
    if read.unproven and how == "model":                     # a projection not proven on settled lines stands in for that recent-games reading
        name = _no_better(name, rec, side, len(one) == 2 or line in read.both)
    held_back = bool(x.get("against")) and name not in ("Lean", "D") and agree(sport)
    if held_back:
        name = "Lean"
    u = stake(sport, name, r)
    m = rec.get("market") or {}
    if _measured_point(sc):
        mid = sc["projection"]
    elif "exchange_form" in x:
        mid = x["exchange_form"]
    else:
        mid = shown(read, how, rec["offer"]["line"], po, sport, m.get("stat"), m.get("stat_label") or "")
    text = _basis(how, dict(x, shown=mid, ours=read.form is not None, from_full=read.from_full, period=read.period and read.period[0]), rec, side, p, one[0] if len(one) == 1 else None)
    if how == "model" and _sold_against(rec):
        text = (sc.get("validation") or {}).get("detail") or text       # "Model: Under 97.9% · only Over offered", and where the number is from
    if held_back:
        text += " Our model is on the other side, so this stays a Lean."
    new = {k: v for k, v in sc.items() if k not in _DROP_SKIP}
    if new.get("range80") is None:
        new.pop("range80", None)
    new.update(side=side, p_side=round(p, 6), p_over=round(po, 6), p_under=round(1 - po, 6), p_push=0.0, grade=name, units=u,
               units_model=0.0, hold=None, ga=MARK, ap=how, stake_reason=_stake_text(name, u),
               validation={"kind": "every_prop", "label": "Model grade", "detail": text})
    if exchange_form:
        new.update(units=0., no_stake="exchange_only", stake_reason=_OFFER_ZERO["exchange_only"])
        new["validation"]["label"] = "Recent form"
        if "exchange_form" in x:
            new["donor_until"] = x["until"]
            new["validation"]["basis"] = "xf-1"
    # A comparison log does not turn a payout estimate into a model forecast.
    position_payout = (how == "payout" and sport == "nhl" and rec["offer"].get("platform") == "underdog"
                       and sc.get("read_rev") == "no-forecast" and (rec.get("history") or {}).get("nhl_position_reference"))
    if position_payout or (how in ("model", "form", "payout") and _nhl_missing_log(rec)):
        new["validation"]["label"] = "Research grade"
    if protected(sc):
        new["source_hold"] = sc.get("reliability") or "chance_withheld"
        new["validation"].update(label="Research grade", detail=text + " The sport model withheld its probability. This separate estimate is excluded from automatic picks.")
        if len(one) == 1:
            new["p_under" if one[0] == "over" else "p_over"] = None
    if mid is not None:
        new["projection"] = mid if _measured_point(sc) else round(mid, 2)
    # Even an unfunded price-only grade on a single app can expire before
    # the member offer. Store its actual deadline on every derived copy.
    if how in ("books", "model+books", "share", "payout") or (how == "model" and len(one) == 1):
        due = min(read.donor_until, checked_until if checked_until is not None else _donor_until(rec, now))
        if now < due < math.inf:
            new["donor_until"] = due
    if how in ("books", "model+books") and math.isfinite(read.exchange_until):
        new["exchange_until"] = read.exchange_until
        if sc.get("forecast_at") and _num(sc.get("projection")):
            new["exchange_projection"] = sc["projection"]
    if read.period:                                          # also on a line whose app names the player differently: the same 0U and sentence
        new["period_forecast"] = read.period[0].block(*read.period[1:])
    if pays_on() and r is not None and r < SHORT:
        new["pays_less"] = True
    if not new.get("model_version"):
        new["model_version"] = "xf-1" if "exchange_form" in x else VERSION
    out = dict(real, scout=new, slip_ok=False, research_only=True)    # the same marks the new sports' grade-only rows carry
    out.pop("manual_track", None)
    if (rec.get("state") or {}).get("kind") == "held":
        out["state"] = {"kind": "ok", "reason": None}
    if isinstance(rec.get("extra"), dict):
        out["extra"] = dict(rec["extra"], graded=rec["extra"].get("graded") or VERSION, line_chance=False)
    out.pop("parity", None)
    import board_parity
    return board_parity.attach(out)                          # the break-even of the side now shown, as on every other row


_NO_STAKE = re.compile(r"no stake|stakes? remain", re.I)


def _said(v):
    """The card's sentence of a line that now carries a stake: never "no stake" beside one. None = it says nothing of the kind."""
    text = v.get("detail") if isinstance(v, dict) else None
    if not isinstance(text, str) or not _NO_STAKE.search(text):
        return None
    new = _together(_weighed_in(v))
    if "market prices this side" in text:
        new += " The books price this side at least as high."
    elif "pushes" in text:
        new += " It counts decided results only: a push gives the pick back."
    return dict(v, detail=new)


def _stake_text(name, u):
    if name == "D":
        return "D: the only side offered is less likely than not. Smallest stake."
    what = "A Lean" if not name or name == "Lean" else f"Grade {name}"
    return f"{what} carries {u:g}U."


# --------------------------------------------------------------------------------------------------------------------- the answers
_LOCK = threading.Lock()
_LOCKS = {}
# (sport, book) -> {"id": number, "src": input body, "body": answer, "reads": {...}, "rows": {(app, line id): (grade, p_side, side)}, "at": epoch}
_OUT = {}
# (sport, app, line id) -> (card body, NUMBER of the board its reads came from, answer, made at). Never the board itself: 200 cards
# opened from 200 boards of 20 MB each kept them all alive and the site ran out of memory (Dec 23, 2026, 14:15Z to 16:44Z).
_CARDS = collections.OrderedDict()
_SERIAL = itertools.count(1)
CARDS_KEEP, PAGES_KEEP, TAB_KEEP_S = 200, 24, 900
_BUSY = set()
STATS = {"built": 0, "ms": 0.0, "rows": 0, "graded": 0, "errors": 0}
WORK = {}                            # sport -> {why a copy was graded (_cause), or "card lines index": [how often, processor seconds]}: admin page only
WHO = {}                             # sport -> {thread family: [full grades, processor s, clock s, waits for a grade, seconds waited]}: admin page only
SERVE_OLD_S = 90                     # while a new board is graded (about a second) members keep the last one, at most this much longer


def reset():
    """Tests: forget every answer. A copy being made is waited for, one not started yet finds nothing to replace."""
    for lk in list(_LOCKS.values()):
        with lk:
            pass
    with _LOCK:
        _OUT.clear()
        _CARDS.clear()
        _BUSY.clear()


_LIST = re.compile(r'"records"\s*:\s*\[\s*')


def _rows(text):
    """Where the first row of the "records" list starts in the answer's text, or None."""
    m = _LIST.search(text)
    return m.end() if m else None


def empty(rec):
    """Neither side can be taken right now (an exchange line without a price): not an available prop, so not on the board."""
    if (rec.get("extra") or {}).get("reference_only"):       # ESPN's DraftKings lines: as_offered reads them
        return False
    o = rec.get("offer")
    return isinstance(o, dict) and all(isinstance(o.get(s), dict) and not o[s].get("offered") for s in SIDES) \
        and (rec.get("event") or {}).get("status") in (None, "scheduled")


# how much of a full game falls in its first half or quarter: (share, take off), from the lines both apps post for one player
_PART = {("nfl", "first_half"): {"rec_yds": (.51, 2.8), "rush_yds": (.54, 2.9), "": (.49, 0.)},
         ("nfl", "q1"): {"rec_yds": (.26, 5.8), "rush_yds": (.31, 4.4), "": (.20, 0.)},
         ("nba", "first_half"): {"": (.51, 0.)}, ("nba", "q1"): {"": (.25, 0.)}}


# PrizePicks' two-player lines: the stat each player's own lines use
_COMBO = {"passyards": "pass_yds", "receivingyards": "rec_yds", "rushyards": "rush_yds", "fgmade": "field_goals", "anytimetds": "rush_rec_td",
          "points": "points", "rebounds": "rebounds", "assists": "assists", "3ptmade": "threes", "ptsrebs": "pr", "ptsasts": "pa",
          "rebsasts": "ra", "pra": "pra", "ptsrebsasts": "pra"}


def _both_players(rec, people, reads=None, *, target=None):
    """The two players' own projections added up for an "A + B" line, or None."""
    m, pl, sport = rec.get("market") or {}, rec.get("player") or {}, rec.get("sport")
    start = _epoch((rec.get("event") or {}).get("start_utc"))
    label = str(m.get("stat_label") or "")
    stat = _COMBO.get(re.sub(r"[^a-z0-9]", "", label.lower().replace("(combo)", "")))
    if stat is None and m.get("period") == "full_game" and (rec.get("offer") or {}).get("platform") == "prizepicks":
        # Require the provider type AND label. A defensive INT must never borrow QB stats.
        from history_point.paired import TYPES
        stat = TYPES.get((sport, m.get("stat"), label))
    names = str(pl.get("name")).split(" + ")
    if (stat is None or start is None or len(names) != 2 or not all(n.strip() for n in names)
            or _name(sport, names[0]) == _name(sport, names[1])):
        return None
    def own(r):
        # The middle of two touchdown numbers does not add up to the middle of their sum: a pair keeps each player's own results.
        return r.usual_centre() if r.period and r.period[0] is not period_forecast else r.centre()

    def combine(sources):
        # A pair can be the sole listing for its prop. Its borrowed form
        # depends on both independent clocks, even without a sibling offer.
        if target is not None:
            target.inputs += len(sources)
            target.donor_until = min(target.donor_until, *(r.donor_until for r in sources))
        return sum(own(r) for r in sources), min(r.form[1] if r.form else 0 for r in sources), 1

    sources = []
    teams = {t.strip() for t in str(pl.get("team") or "").upper().split("/") if t.strip()}
    if sport == "cfb":
        from offer_contracts import cfb_pairs
        ids, event, kind = rec.get("pair_verified"), (rec.get("event") or {}).get("id"), m.get("stat")
        if (not reads or not isinstance(ids, list) or len(ids) != 2 or ids[0] == ids[1]
                or not re.fullmatch(r"cfb:espn:[1-9][0-9]*", str(event))
                or any(not re.fullmatch(r"cfb:espn:[1-9][0-9]*", str(i)) for i in ids)
                or cfb_pairs.LABELS.get(kind) != label or cfb_pairs.SINGLE.get(kind) != stat
                or m.get("period") != "full_game" or (rec.get("offer") or {}).get("platform") != "prizepicks"):
            return None
        # Same-name athletes and overlapping slates cannot fill a missing
        # half of an ESPN pair. Require each exact read at this kickoff.
        for name, pid in zip(names, ids):
            read = reads.get((event, pid, stat, "full_game"))
            if (read is None or own(read) is None or
                    not any(people.get((key, t, int(start // 600), stat, "full_game")) is read
                            for key in (_name(sport, name), (_name(sport, name), pid)) for t in teams)):
                return None
            sources.append(read)
        return combine(sources)
    for name in names:
        got = [r for t in teams
               if (r := people.get((_name(sport, name), t, int(start // 600), stat, m.get("period")))) and own(r) is not None]
        if len(got) != 1 or (sport == "nfl" and got[0].previous_only):
            return None
        sources.append(got[0])
    return combine(sources)


def _parts(sport, people):
    """A period estimate for counting stats. Fantasy needs the period's own scoring inputs."""
    table = "nfl" if sport == "cfb" else sport
    for who, read in people.items():
        if not read.bare():
            continue
        (stat, period), same = who[3:], who[:3]
        if _fantasy(stat, read.label):
            continue
        got = None
        share = _PART.get((table, period))
        full = people.get(same + (stat, "full_game")) if share else None
        centre = full.usual_centre() if full is not None and full is not read else None
        if centre is not None:
            a, b = share.get(stat) or share[""]
            got = max(0., a * centre - b), full.form[1] if full.form else 0
        if got:
            read.form, read.mid = (got[0], got[1], 1), ()
            read.from_full = True
            read.donor_until = min(read.donor_until, full.donor_until)


def _above(seen):
    """The new reads that go back to today's: too sure on one of their lines, or a printed number above a longer part of the game or under a
    shorter one.
    seen: {player's stat: [(period, printed number, read, ...)]}. The number on the page counts, whichever app and reading it is from."""
    bad = [x[2] for rows in seen.values() for x in rows if x[2].period and x[2].sure]
    for rows in seen.values():
        at = {}
        for period, x, read, *_ in rows:
            if x is None:
                continue
            low, high, reads = at.get(period, (x, x, ()))
            at[period] = min(low, x), max(high, x), (*reads, read)
        for short, long in (("q1", "first_half"), ("q1", "full_game"), ("first_half", "full_game")):
            if short in at and long in at and at[short][1] > at[long][0] + 1e-9:
                bad += [r for r in (*at[short][2], *at[long][2]) if r.period]
    return list({id(r): r for r in bad}.values())


def build(sport, body, base=None, now=None, drop=True, funding=None, *, report=True, checkpoint=None, cards=None):
    """(answer body, {prop: Read}, {(app, offer id): member scout block}) from one board body. Two passes over the rows: first
    what every app says about each prop, then each row's own grade. base: the board's reads, for an extra app's tab (a prop the
    board knows keeps the board's read, so the tab never disagrees with it). drop: leave out lines nobody can take now. cards: told what
    each row says in the end (card_books.Graded)."""
    now = time.time() if now is None else now
    bindings = {}
    prev_flags = getattr(_ENV_CACHE, "flags", None)
    if prev_flags is None and cold_fast_on():
        _ENV_CACHE.flags = {}
    try:
        result = _build(sport, body, base, now, drop, bindings, False, funding, report, checkpoint, cards)
        # A namesake found late must not let an earlier provider-only row inherit
        # either athlete. Only ambiguous boards repeat the read pass, after its
        # first allocations have been released. No snapshot is kept for retries.
        return result if result is not None else _build(sport, body, base, now, drop, bindings, True, funding, report, checkpoint, cards)
    finally:
        _ENV_CACHE.flags = prev_flags


def _complete_reference(row, given):
    """Only the standard line's description was pending. These fields were created by _aside or _special_view."""
    if given is None:
        return row
    sc = row["scout"]
    ref, hold = sc["std"], sc["hold"]
    ref["grade"] = given
    if row.get("price_ladder_only"):
        hold["short"] = hold["label"] = _ladder_label(ref["line"], given)
        if sc["validation"]["kind"] == "research":
            sc["validation"]["label"] = hold["label"]
    else:
        hold["short"] = _aside_label(ref["line"], given)
    return row


def _build(sport, body, base, now, drop, bindings, retry, funding=None, report=True, checkpoint=None, cards=None):
    text = body.decode("utf-8")
    start = _rows(text)
    if start is None:
        return body, {}, {}
    dec = json.JSONDecoder().raw_decode
    known = {k: v for k, v in (base or {}).items() if not v.bare() and now < v.donor_until}
    reads, i, spans, people, pairs = {}, start, [], {}, []
    priced, matches, selected = [], None, None
    if sport in ("nfl", "nba") and base is None and drop:
        import nfl_listing_prices as lp
        selected = lp.panel(now, sport)
        if selected:
            matches = lp.Matches(selected, sport)
    horizon = math.inf if funding is not None and sport in ("nba", "nfl") else None
    exchange_until = alternate_until = own_until = math.inf
    pair_clocks = {}
    found = {} if standard_line.on() else None               # std-1: {read: what the rule needs of each of its rows}
    fast = cold_fast_on()
    primary = sport in ("nba", "nfl") and base is None
    reuse_entry = drop and (primary or (sport == "nhl" and base is None) or (fast and base is None))
    keep_raw = fast and len(body) <= 8_000_000
    observations = {} if primary and drop else None
    n = len(text)
    while i < n and text[i] != "]":
        raw_rec, j = dec(text, i)
        # A confirmed pull can arrive during either long pass. A bare None
        # means a namesake retry, so distinguish a cancelled board explicitly.
        if checkpoint and spans and len(spans) % 512 == 0 and not checkpoint():
            return None, {}, {}
        matched = entry = None
        observed = None
        rec = as_offered(raw_rec) if isinstance(raw_rec, dict) else raw_rec
        if horizon is not None and isinstance(rec, dict):
            try:
                if observations is not None:
                    observed = _observation(rec, sport, now, observations)
                horizon = _poll_horizon(rec, now, horizon, observed)
            except (ValueError, TypeError, AttributeError, OverflowError, OSError):
                horizon = None  # malformed input cannot authorize reuse on a later poll
        try:
            if (isinstance(rec, dict) and not rec.get("price_ladder_only") and not rec.get("sleeper_listing_only")
                    and not rec.get("cs2_research_only") and not closed(rec, now)):
                k = prop_key(rec)
                if funding is not None and (observed.book if observed else _price_source(rec)) in EXCHANGES:
                    exchange_until = _poll_horizon(rec, now, exchange_until, observed)
                if k in known:
                    reads[k] = known[k]
                    end = _donor_until(rec, now)
                    eligible = now < end
                    if eligible and rec["offer"]["line"] not in known[k].one:
                        known[k].lead(rec, now, end)
                else:
                    if k not in reads:
                        m, who = rec.get("market") or {}, person(rec, bindings)
                        read = people.get(who) if who else None
                        if read is None:
                            read = Read(rec.get("sport") or sport, m.get("stat"), m.get("stat_label") or "")
                            if who:
                                people[who] = read
                        reads[k] = read
                    eligible = reads[k].add(rec, now, shared=True, _observation=observed)
                    if eligible:
                        _kalshi_asks(reads[k], rec, (base or {}).get(k))
                    if matches is not None and eligible:
                        # The same row just cleared _donor_until at this exact now.
                        matches.collect(rec, reads[k], now, _from_shared_add=True)
                    if eligible and " + " in str((rec.get("player") or {}).get("name")):
                        pairs.append((k, rec))
                matched = reads[k]
                if eligible and found is not None:
                    group = found.setdefault(id(matched), (matched, []))[1]
                    item = standard_line.entry(rec)
                    group.append(item)
                    if reuse_entry:
                        entry = item
        except Exception:                                    # noqa: BLE001 - one odd row never stops the other apps' lines on its prop
            STATS["errors"] += 1
        # The second pass consumes this same read after all its donors have
        # joined it. A row skipped above can still match a later donor.
        # The same JSON span is decoded again with the same clock. An entry
        # exists only after this exact row passed closed() and shared add().
        spans.append((i, j, matched, entry, raw_rec if keep_raw else None))
        i = j
        while i < n and text[i] in ", \n\r\t":
            i += 1
    if checkpoint and not checkpoint():
        return None, {}, {}
    if not retry and None in bindings.values():
        return None
    for key, read in reads.items():
        if key not in known:
            read.finish()
    _standard(found)
    del found
    _parts(sport, people)
    if matches is not None:
        matches.bind(now)
        del matches
    for k, rec in pairs:
        if reads[k].bare():
            reads[k].form, reads[k].mid = _both_players(rec, people, reads, target=reads[k]), ()
    # mem-1223: the answer is written once, from pieces of the body and the changed rows (four copies of 20 MB lay side by side here)
    raw = memoryview(body) if len(body) == n else None         # one byte per character: a place in the text is a place in the body
    parts, rows, changed, gone, later = [], {}, 0, 0, []
    shares = sport in derived_forecast.ORDERED and any(r.period for r in reads.values())
    seen = {}                                                # sm-1p: the printed numbers of the players with a new quarter or half
    # JSON input and the fields copied into the response form acyclic trees.
    dump = json.JSONEncoder(separators=(",", ":"), ensure_ascii=True, check_circular=False).encode
    for index, (a, b, matched, entry, cached_rec) in enumerate(spans):
        if checkpoint and index % 512 == 0 and not checkpoint():
            return None, {}, {}
        if keep_raw:
            spans[index] = None
        rec = cached_rec if cached_rec is not None else dec(text, a)[0]
        new = rec
        pending = False
        try:
            # An admitted row had an offered side. Keep reference-only and
            # malformed extras on the original path, as well as rejected rows.
            if drop and (entry is None or rec.get("extra")) and empty(rec):
                gone += 1
                continue
            read = matched if matched is not None else reads.get(prop_key(rec))
            if not base and read is not None and read.period is not None and (rec["market"].get("period") in period_forecast.PERIODS
                    or derived_forecast.covers(sport, rec["market"].get("stat"), rec["market"].get("period"))):
                # Save the source, including an app that borrows the number. _withdraw
                # changes the answer, never which inputs that decision belongs to.
                if read.period_inputs is None:
                    read.period_inputs = {}
                o = rec["offer"]
                read.period_inputs[o["platform"], o["offer_id"]] = _period_input(rec)
            # A denial can recover without changing the public bytes. Fingerprint
            # before the private proof so that a racing replacement cannot pin it.
            if funding is not None and not funding and (rec.get("scout") or {}).get("ga") == MARK and _offer_zero(rec) == "grade_only":
                funding.update(sport=sport, stamp=_proof_stamp(sport), checked=now)
            # Shared add already included this row in the minimum deadline.
            new = view(rec, read, now, _seen=(entry, read.donor_until)) if entry is not None else view(rec, read, now)
            sc = new.get("scout") or {}
            if sc.get("std") and read is not None and (read.given is None or _waits(rec, read)):
                # On the primary board the donors and prices are already final. Only finish the
                # freshly created pointer. Keep the full replay for repricing, existing pointers, point
                # holds, and NBA curve checks that could still see a sibling's first read on this line.
                pending = ((primary or (fast and base is None and drop)) and read.exact is None and sc["std"] is not (rec.get("scout") or {}).get("std")
                           and not sc.get("point_hold") and (sc.get("hold") or {}).get("code") == "std_line"
                           and sc["std"].get("line") is not None
                           and (sport != "nba" or sc.get("ap") not in ("model+books", "books")
                                or rec["offer"]["line"] in read.said)
                           and not (read._paired and read.expired_pair(rec, now))
                           and not _waits(rec, read))
                later.append((len(parts) + 1, new if pending else rec, read, pending))
        except Exception:                                    # noqa: BLE001 - one odd row stays as it was, the board goes out
            STATS["errors"] += 1
        if cards is not None:
            cards.add(rec, new, a, b)
        m = rec.get("market") or {}
        if shares and read is not None and (read.period or m.get("stat") in derived_forecast.ORDERED[sport]):
            who, x = person(rec, bindings), (new.get("scout") or {}).get("projection")
            if _num(x) or read.period:
                seen.setdefault(who[:4] if who else prop_key(rec)[:3], []).append(
                    (m.get("period"), x if _num(x) else None, read, len(parts) + 1, a))
        if new is rec:
            parts += (b",", text[a:b].encode("utf-8") if raw is None else raw[a:b])
            continue
        changed += 1
        parts += (b",", None if pending else dump(new).encode())
        o, s = rec.get("offer") or {}, new["scout"]
        if selected and s.get("listing_price"):
            priced.append((len(parts)-1, a, read, s["donor_until"]))
        if funding is not None and _num(s.get("exchange_until")):
            exchange_until = min(exchange_until, s["exchange_until"])
            pair_clocks[str(o.get("platform")), str(o.get("offer_id"))] = s["exchange_until"]
        if funding is not None and _num(s.get("alternate_until")):
            alternate_until = min(alternate_until, s["alternate_until"])
        if funding is not None and _num(s.get("donor_until")):
            own_until = min(own_until, s["donor_until"])
        if funding is not None and _num(s.get("stake_until")) and s.get("stake_basis") != "board":
            own_until = min(own_until, s["stake_until"])
        if funding is not None and s.get("stake_basis") == "board" and _num(s.get("stake_until")):
            from gen_sports import MAX_AGE_S
            if not funding:
                funding.update(sport=sport, stamp=_proof_stamp(sport), checked=now)
            funding.update(age=MAX_AGE_S, until=min(funding.get("until", s["stake_until"]), s["stake_until"]))
        rows[str(o.get("platform")), str(o.get("offer_id"))] = s.get("grade"), s.get("p_side"), s.get("side")
    if checkpoint and not checkpoint():
        return None, {}, {}
    if priced:
        # A withdrawal may arrive while serializing. Discard only these
        # prices, reusing the original form reads, never a second board.
        finish = time.time() if funding is not None else now
        if lp.token(finish, sport) != selected[2] or any(end <= finish for _, _, _, end in priced):
            for offset, a, read, _ in priced:
                read.exact = None
                rec, _ = dec(text, a)
                row = view(rec, read, finish)
                parts[offset] = dump(row).encode()
                if cards is not None:
                    cards.again(rec, row)
                o, s = rec["offer"], row["scout"]
                rows[str(o["platform"]), str(o["offer_id"])] = s.get("grade"), s.get("p_side"), s.get("side")
    for at, rec, read, pending in later:
        if pending:
            parts[at] = dump(_complete_reference(rec, read.given)).encode()
        elif read.given is not None or _heard(rec, read):
            new = view(rec, read, now)
            parts[at] = dump(new).encode()
            if cards is not None:
                cards.again(rec, new)
    try:
        while seen and (bad := [r for r in _above(seen) if not any(r is k for k in known.values())]):
            _withdraw(bad, seen, parts, rows, lambda a: dec(text, a)[0], dump, now, cards)
    except Exception:                                        # noqa: BLE001 - the board goes out
        STATS["errors"] += 1
    if funding and sport in ("nba", "nfl"):
        # A poll inside this pass could leave some rows using a newer clock
        # than the one captured for grading. Do not cache that combination.
        if horizon is None or funding["stamp"] != _proof_stamp(sport):
            funding.pop("checked", None)
        elif math.isfinite(horizon):
            funding["poll_until"] = horizon
    if funding is not None and math.isfinite(exchange_until):
        funding["exchange_until"] = exchange_until
        if pair_clocks:
            funding["pair_clocks"] = pair_clocks
    if funding is not None and math.isfinite(alternate_until):
        funding["alternate_until"] = alternate_until
    if funding is not None:
        # A funded standalone offer can expire without a new board revision.
        due = min((r.donor_until for k, r in reads.items() if r.inputs > 1 or r.from_full or k in known),
                  default=math.inf)
        due = min(due, own_until)
        if math.isfinite(due):
            funding["donor_until"] = due
    if funding is not None and sport in ("nfl", "nba") and base is None and drop:
        funding["listing_panel"] = selected[2] if selected else None
    if report:
        STATS["rows"], STATS["graded"] = len(spans), changed
    if cards is not None and raw is not None:                # a place in the text is a place in the kept body
        cards.at = now
        for read in reads.values():
            read.moved = ()
    if not (changed or gone):
        return body, reads, rows
    first, last = (text[:start].encode("utf-8"), text[i:].encode("utf-8")) if raw is None else (raw[:start], raw[i:])
    del text, spans
    return b"".join((first, *parts[1:], last)), reads, rows


def _withdraw(bad, seen, parts, rows, row, dump, now, cards=None):
    """sm-1p: these props go back to the reading of before; their rows are written again."""
    for read in bad:
        read.period, read.mid, read.said, read.given = False, (), {}, None
        read.std_said = None
    mine = {id(r) for r in bad}
    again = [(who, i) for who, v in seen.items() for i, x in enumerate(v) if id(x[2]) in mine]
    for last in (False, True):                               # twice: another line of the prop reads the letter of its standard line
        for who, i in again:
            period, _, read, at, a = seen[who][i]
            rec = row(a)
            new = view(rec, read, now)
            if not last:
                continue
            s, o = new.get("scout") or {}, rec.get("offer") or {}
            parts[at] = dump(new).encode()
            if cards is not None:
                cards.again(rec, new)
            rows[str(o.get("platform")), str(o.get("offer_id"))] = s.get("grade"), s.get("p_side"), s.get("side")
            seen[who][i] = period, s.get("projection") if _num(s.get("projection")) else None, read, at, a


def _standard(found):
    """std-1: settle every prop's standard numbers from all its rows. A tab's or a price list's apps join the board's own."""
    for read, rows in (found or {}).values():
        try:
            main, at = (read.lines.main, read.lines.at) if read.lines and read.moved is not None else (None, None)
            read.lines = read.lines.more(rows) if read.lines else standard_line.Lines(rows)
            if main is not None and read.lines.main != main:
                same = read.lines.at == at and read.lines.numbers() == {n for v in main.values() for n in v}
                read.moved_on(tuple(a for a in read.lines.main if a not in main) if same else True)
        except Exception:                                    # noqa: BLE001 - an odd prop keeps its rows' own letters
            STATS["errors"] += 1


def lowered(rec, own):
    """(stake, its sentence) of a row for_slips gave a lower letter: that letter's stake, never more than the row's `own`."""
    sc = rec["scout"]
    u = min(own, stake(rec.get("sport"), sc.get("grade"), ratio(rec, sc["side"]), _cap(sc)))
    return u, (PAYS_LESS if sc.get("paid_from") else "") + _stake_text(sc.get("grade"), u)


def _slip_bindings(recs):
    """Slip rows are already in memory. Resolve namesakes before grouping any lines."""
    bindings = {}
    for r in recs:
        try:
            if r.get("sport") in ("nba", "nfl") or (r.get("sport") not in _HANDLES and _person_id(r.get("sport"), r.get("player") or {})):
                person(r, bindings)
        except (AttributeError, TypeError, ValueError, OverflowError):
            continue
    return bindings


def _leads(sport, recs, bindings=None, now=None, clocks=None):
    """one-1: {prop: Read} with only the row each line is read from, for rows picked before any board was graded."""
    if bindings is None:
        if not isinstance(recs, (list, tuple)):
            recs = list(recs)
        bindings = _slip_bindings(recs)
    out, people = {}, {}
    for r in recs:
        try:
            if not r.get("price_ladder_only") and _num((r.get("offer") or {}).get("line")) and graded(r):
                k = prop_key(r)
                if k not in out:
                    who = person(r, bindings)
                    out[k] = people.setdefault(who, Read(sport, k[2])) if who else Read(sport, k[2])
                out[k].lead(r, now, clocks.get(id(r)) if clocks else None)
        except Exception:                                    # noqa: BLE001 - an odd row stands by itself
            STATS["errors"] += 1
    return out


def for_slips(sport, recs, *, comparison_tail=None):
    """std-1: the rows Auto-build picks from, with the letters members read on the board: a side line has none, and a letter counts what its
    side pays, with the board's smaller stake beside it. A row that keeps its letter comes back as the same object; the input rows are
    never changed. Two spellings of one player are one prop, as in build()."""
    if not isinstance(recs, (list, tuple)):
        recs = list(recs)
    if comparison_tail is not None:
        return _comparison_rows(sport, recs, comparison_tail)
    if sport == "cs2" and any(isinstance(r, dict) and r.get("cs2_research_only") for r in recs):
        # Preserve the parallel source list's positions, never infer a selection.
        priced_rows = iter(for_slips(sport, [r for r in recs if not (isinstance(r, dict) and r.get("cs2_research_only"))]))
        return [view(r) if isinstance(r, dict) and r.get("cs2_research_only") else next(priced_rows) for r in recs]
    if sport == "soccer" and enabled():
        recs = [dict(_restricted_view(r, d), slip_ok=False) if (d := _soccer_decision(r)) else r for r in recs]
    if not enabled() or not (standard_line.on() or pays_on() or one_on()):
        if any(isinstance(r, dict) and r.get("sleeper_listing_only") for r in recs):
            recs = [_listed_quote(r) if isinstance(r, dict) and r.get("sleeper_listing_only") else r for r in recs]
        sized = [offer_sizing.apply(r) for r in recs] if offer_sizing.enabled() else recs
        if not enabled() or not (offer_sizing.selection_enabled() or any(_obsolete_pick(r) or _binding_offer(r) or _offer_zero(r) for r in recs)):
            return sized
        return [_slip_bound(x, r) for x, r in zip(sized, recs)]
    return _joined_views(sport, recs, _slip_bindings(recs), recs)


def _comparison_rows(sport, recs, count):
    """The last count rows as for_slips would read them, without sizing the whole board again.

    Bind names on the complete slate. Even an unrelated stat can disambiguate
    a player. Both prop_key and person then partition by stat and period, so
    no other group can contribute a lead, a standard, or a payout for this tail.
    """
    if type(count) is not int or not 0 <= count <= len(recs):
        raise ValueError("comparison_tail must be a valid row count")
    if not count:
        return []
    if (sport not in ("nba", "nfl") or count >= len(recs) or not enabled()
            or not (standard_line.on() or pays_on() or one_on())
            or os.getenv("SCOUT_COMPARE_TAIL") == "0"):
        return for_slips(sport, recs)[-count:]
    tail = recs[-count:]
    if all(isinstance(r, dict) and r.get("sleeper_listing_only") for r in tail):
        return [_listed_quote(r) for r in tail]
    bindings = _slip_bindings(recs)
    def group(r):
        market = r.get("market") or {}
        return _stat_key(r, market), market.get("period")
    try:
        groups = {group(r) for r in tail}
        same = [r for r in recs if group(r) in groups]
    except (AttributeError, KeyError, TypeError, ValueError):
        return for_slips(sport, recs)[-count:]
    return _joined_views(sport, same, bindings, tail)


def for_few(sport, recs, wanted, prepare):
    """for_slips for a few rows of a whole slate (NBA / NFL): [the row for each place in wanted]. prepare(place): that row as the pool
    hands it over. As in _comparison_rows: names are bound on the complete slate, and only rows of the same prop (the same stat and period
    of the same player, by key, id or name) can give a row its lead, its standard line or its payout, so only those are looked at."""
    if not enabled() or not (standard_line.on() or pays_on() or one_on()):
        return for_slips(sport, [prepare(i) for i in wanted])

    def group(r):
        m = r.get("market") or {}
        return _stat_key(r, m), m.get("period")

    def names(r, g):
        pl = r.get("player") or {}
        return [(g, "id", v) for v in {pl.get("key"), pl.get("id")} if v] + [(g, "name", _name(sport, pl.get("name") or ""))]
    groups, ties, of = {group(recs[i]) for i in wanted}, {}, {}
    for i, r in enumerate(recs):
        g = group(r)
        if g in groups:
            of[i] = names(r, g)
            for t in of[i]:
                ties.setdefault(t, []).append(i)
    same, todo = set(wanted), list(wanted)
    while todo:
        for t in of[todo.pop()]:
            for j in ties.pop(t, ()):
                if j not in same:
                    same.add(j)
                    todo.append(j)
    rows = {i: prepare(i) for i in sorted(same)}
    return _joined_views(sport, list(rows.values()), _slip_bindings(recs), [rows[i] for i in wanted])


def _joined_views(sport, recs, bindings, targets):
    by, people, props = {}, {}, []
    now = time.time()
    clocks, stale = {}, set()
    for r in recs:
        if isinstance(r, dict):
            try:
                clocks[id(r)] = _donor_until(r, now)
                if now >= clocks[id(r)]:
                    stale.add((prop_key(r), standard_line.app_of(r), (r.get("offer") or {}).get("line")))
            except (TypeError, AttributeError, ValueError, OverflowError):
                clocks[id(r)] = 0.
    ones = _leads(sport, recs, bindings, now, clocks) if one_on() else {}
    board = ((_OUT.get((sport, None)) or {}).get("reads") or {}) if one_on() else {}
    for r in recs if standard_line.on() else ():
        if isinstance(r, dict) and (r.get("sleeper_listing_only") or r.get("price_ladder_only")):
            continue
        k = prop_key(r)
        if k not in by:
            try:
                who = person(r, bindings)
            except Exception:                                # noqa: BLE001 - an odd row stands by its own key
                STATS["errors"] += 1
                who = None
            rows = people.get(who) if who else None
            if rows is None:
                rows = []
                props.append(rows)
                if who:
                    people[who] = rows
            by[k] = rows
        if now < clocks.get(id(r), 0.):
            by[k].append(standard_line.entry(as_offered(r)))
    known = {id(rows): standard_line.Lines(rows) for rows in props}
    by = {k: known[id(rows)] for k, rows in by.items()}
    out = []
    for r in targets:
        original = r
        if isinstance(r, dict) and r.get("price_ladder_only"):
            out.append(member_row(sport, r))
            continue
        if isinstance(r, dict) and r.get("sleeper_listing_only"):
            out.append(_listed_quote(r))
            continue
        if isinstance(r, dict) and protected(r.get("scout")):
            out.append(_slip_bound(dict(r, slip_ok=False) if r.get("slip_ok") else r, original))
            continue
        try:
            k = prop_key(r)
            if one_on():                                     # the board's own answer first: a slip never prints another chance than the card
                read, line = board.get(k), (r.get("offer") or {}).get("line")
                saved = read.one.get(line) if read is not None and now < read.donor_until else None
                if saved and (k, saved[0][2], line) in stale:
                    saved = None
                r = as_one(r, (saved or ones[k].one.get(line)) if k in ones else None, now)
            lines = by.get(k)
            if lines is not None and (lines.side(standard_line.entry(as_offered(r))) or _orphan(r, lines)):
                r = _aside(r, lines)
            elif graded(r) and _short(r, r["scout"]["side"]):
                was, sc = r["scout"], _counted(r, r["scout"])
                if sc is not was:
                    sc = dict(sc, paid_from=was.get("grade"))
                    r = dict(r, scout=sc)
                    if sc.get("grade") != was.get("grade") and _num(was.get("units")) and was["units"] > 0:
                        sc["units"], sc["stake_reason"] = lowered(r, was["units"])
        except Exception:                                    # noqa: BLE001 - one odd row stays as it was
            STATS["errors"] += 1
        out.append(_counts_agree(_slip_bound(offer_sizing.apply(r, original), original)))
    return out


class _TailChanged(Exception):
    """A superseded comparison is neither an unchanged tail nor a grading error."""


def _failure_count(key, body):
    STATS["errors"] += 1
    last = _OUT.get(key) or {}
    return (last.get("failures", 0) if last.get("src") is body else 0) + 1


def _cause(key, body):
    """Why this copy is made, in the admin page's words. Nothing is decided by it. "older board": the published board was graded already and
    somebody who still holds an earlier one has it graded again (with a held line on the sport this cannot be told: it counts as new bytes)."""
    sport, book = key
    if book is not None:
        return "price rows only" if book == "+" else "app tab"
    hit = _OUT.get(key)
    if not hit:
        return "first"
    if hit["src"] is not body:
        import spent
        snap = spent._snap(sport) or {}
        live = snap.get("body")
        if sport in ("nba", "nfl"):
            import workspace_listings
            laid = workspace_listings.LIVE.get(sport)
            if laid and laid.get("gen") == snap.get("gen") and laid.get("body") is not None:
                live = laid["body"]
        return "older board" if live is not None and hit["src"] is live else "new bytes"
    if hit.get("failures"):
        return "after an error"
    if "listing_panel" in hit:
        import nfl_listing_prices as lp
        if lp.token(time.time(), sport) != hit["listing_panel"]:
            return "price panel"
    ends = hit.get("funding") or {}
    if time.time() >= min(ends.get(k, math.inf) for k in ("exchange_until", "alternate_until", "donor_until", "poll_until", "until")):
        return "clock ended"
    return "source or switch"


def count_work(sport, why, cpu=0.0):
    with _LOCK:
        kept = WORK.setdefault(sport, {}).setdefault(why, [0, 0.0])
        kept[0] += 1
        kept[1] += cpu


def count_who(sport, n=0, cpu=0.0, wall=0.0, waits=0, waited=0.0):
    """Which thread graded this sport's whole board or waited for somebody who did. Nothing is decided by it."""
    name = str(getattr(getattr(threading, "current_thread", object)(), "name", "-"))      # never a reason for a grade to fail
    who = "member read" if "process_request" in name else re.sub(r"[-_ ]*\d+.*$", "", name)[:32] or "-"
    with _LOCK:
        kept = WHO.setdefault(sport, {})
        if who not in kept and len(kept) >= 40:
            who = "other"
        row = kept.setdefault(who, [0, 0.0, 0.0, 0, 0.0])
        for i, v in enumerate((n, cpu, wall, waits, waited)):
            row[i] += v


def _make(key, body, cut=0, hold_rev=0, checkpoint=None):
    """_make_now, counted by its cause."""
    try:
        why = _cause(key, body)
    except Exception:                                        # noqa: BLE001 - a counter never costs a board
        why = "not known"
    t, wall = thread_time(), perf_counter()
    out = _make_now(key, body, cut, hold_rev, checkpoint)
    t = thread_time() - t
    count_work(key[0], why if out is not None else "stopped halfway", t)
    if key[1] is None:
        count_who(key[0], 1, t, perf_counter() - wall)
    return out


def _make_now(key, body, cut=0, hold_rev=0, checkpoint=None):
    """cut: only what comes after this byte can hold price-only rows (the board before it is graded already)."""
    sport, book = key
    period_switch = (sport, derived_forecast.state(sport)) if sport in period_forecast.STATS else None
    period_source = _period_source(sport) if period_switch and any(period_switch[1]) else None
    zero_unsupported = _zero_unsupported()
    if key in (("nfl", None), ("nba", None)):
        import nfl_listing_prices as lp
        import workspace_listings as wl
        import workspace_ready as wr
        listing_panel = lp.token(time.time(), sport)
        # Record only the exact in-memory publication that supplied these
        # bytes. A card slice, different view or transformed copy cannot bind.
        snap, listing = _stake_snapshot(sport), wl.LIVE.get(sport)
        basis = None
        if listing and listing.get("body") is body and listing.get("gen") == snap.get("gen"):
            basis = wr._basis(snap, listing)
        elif snap.get("body") is body:
            basis = wr._basis(snap, None)
        del snap, listing
    funding = {}
    failures = 0
    index = sys.modules.get("card_books") if book is None else None
    cards = index.Graded() if hasattr(index, "Graded") and index.graded_on() else None
    t = time.perf_counter()
    base, of = (_OUT.get((sport, None)) or {}).get("reads") if book is not None else None, _std_of(key)
    try:
        if book == "+":
            new = _tail(str(memoryview(body)[cut:], "utf-8"), sport, base, time.time(), funding, checkpoint=checkpoint)
            out, reads, rows = (b"".join((memoryview(body)[:cut], new.encode("utf-8"))) if new else body), {}, {}
            was = _OUT.get(key)
            if was and was["body"] == out:
                out = was["body"]                            # the same answer again: the same object
            if not checkpoint and _swap(sport, body, out):
                body = out
        else:
            out, reads, rows = build(sport, body, base, drop=book is None, funding=funding, checkpoint=checkpoint, **({"cards": cards} if cards else {}))
            if out is None:
                return None  # release the lock without publishing a partial grade or starting failure backoff
    except _TailChanged:
        return None
    except Exception:                                        # noqa: BLE001 - never a broken board: the body goes out as it was
        failures = _failure_count(key, body)
        out, reads, rows, cards = body, {}, {}, None
    # std-2: a tab's own ladders (props the board does not list, more than one number) stay readable for the cards opened from it
    own = reads if book is None else {k: r for k, r in reads.items() if k not in (base or ()) and len({*r.model, *r.own, *r.books, *r.both}) > 1}
    result = {"id": next(_SERIAL), "hold_rev": hold_rev, "src": body, "body": out, "reads": own, "rows": rows if book is None else {}, "price_guard": offer_sizing.enabled(), "lean_guard": offer_sizing.selection_enabled(),
              "value_guard": offer_sizing.value_enabled(), "curve_order": _on("SCOUT_CURVE_ORDER"),
              "zero_unsupported": zero_unsupported, "funding": funding, "period_switch": period_switch, "period_source": period_source,
              "n": len(rows), "at": time.time(), "tail": book == "+", "std": _numbers(reads) if book is None else of}
    if cards and cards.at:
        result["cards"] = cards
    if key in (("nfl", None), ("nba", None)):
        result["listing_sport"] = sport
        result["listing_panel"] = funding.pop("listing_panel", listing_panel)
        if basis and "donor_until" in funding and "sport" not in funding:
            result["listing_basis"] = basis
    # Deferred reference prices, curve corrections and encoding all follow
    # the last row checkpoint. Check before either cache sees the result.
    if checkpoint and not checkpoint():
        return None
    if checkpoint and book == "+" and not failures:
        try:
            if _swap(sport, body, out):
                result["src"] = out
        except Exception:  # same transient fallback as a failed unguarded comparison
            failures = _failure_count(key, body)
            result["body"] = out = body
    if failures:
        # A transient exception is not a finished grade. Coalesce requests
        # during a short retry delay even if the provider keeps returning 304.
        # Never let a failed body delay a *different* snapshot.
        result.update(failures=failures, retry_at=time.monotonic() + 2 ** min(failures - 1, 4))
    STATS["built"] += 1
    STATS["ms"] = round((time.perf_counter() - t) * 1000, 1)
    _OUT[key] = result
    if key == ("cs2", None) and not failures:
        try:
            import cs2_line_watch
            cs2_line_watch.completed(result, result["at"])
        except Exception:                  # Private diagnostics cannot fail a completed answer.
            pass
    if book not in (None, "+"):                              # an app's tab nobody opened for a while; its further pages: the last few
        gone = [k for k, v in list(_OUT.items()) if k[1] not in (None, "+") and time.time() - v["at"] > TAB_KEEP_S]
        pages = [k for k in list(_OUT) if "#" in str(k[1] or "")]
        for k in gone + pages[:max(0, len(pages) - PAGES_KEEP)]:
            _OUT.pop(k, None)
    return out


def _numbers(reads):
    """One number for the standard lines and letters a graded board names: a tab made beside other ones is made again."""
    if alt_same_on():
        return hash(tuple((k, r.lines.at, r.given, r.std_said and tuple(r.std_said[2].values())) for k, r in reads.items() if r.lines is not None))
    return hash(tuple((k, r.lines.at, r.given) for k, r in reads.items() if r.lines is not None))


def _std_of(key):
    """The board's _numbers for an app's tab; None for the board itself and the price-only rows (their text changes with the board)."""
    return (_OUT.get((key[0], None)) or {}).get("std") if key[1] not in (None, "+") else None


def one_answer_on():
    return os.environ.get("SCOUT_ONE_ANSWER", "1").strip().lower() not in ("0", "false", "off", "no")


def _swap(sport, attached, out):
    """The comparison step keeps the finished answer from now on, not the copy without these grades. SCOUT_ONE_ANSWER=0: both stay."""
    if out is attached or not one_answer_on():
        return False
    import supplemental_quotes
    return supplemental_quotes.graded(sport, attached, out)


def tail_body(sport, base, attached, wait=False, hold_rev=0, *, still_current=None):
    """The price-only rows the comparison step added after the board (Novig, Kalshi, Splash ...): the grade and stake of the board's
    own read at each line. Same rules as board_body: one copy per answer, the last one stays while the next is made."""
    if not enabled() or attached is base or not isinstance(attached, (bytes, bytearray)):
        return attached
    cut = len(base) - 1 if isinstance(base, (bytes, bytearray)) else 0       # attach() adds its rows after the board's own bytes
    same = one_answer_on() and 0 < cut < len(attached) and attached[cut:cut + 2] == b',"' and attached[max(0, cut - 4096):cut] == base[max(0, cut - 4096):cut]
    return board_body(sport, attached, "+", wait=wait, cut=cut if same else 0, hold_rev=hold_rev,
                      still_current=still_current, watch=wait and still_current is not None)


def origin(sport, body):
    """The answer whose price-only rows `body` carries graded (their deadlines are known by that object), else `body` itself."""
    hit = _OUT.get((sport, "+"))
    return hit["src"] if hit and hit["body"] is body else body


def failed_until(sport, body, base=None):
    """Latest reuse of these bytes, including the cold-start response."""
    return cache_limits(sport, body, base)[0]


def cache_limits(sport, body, base=None, proof_until=None):
    """Bound reuse and grace by the price used for this exact answer.

    Check the base as well as the optional comparison tail. Transient grading
    failures can be retried in grace, but an expired exchange ask cannot.
    """
    if not enabled():
        return math.inf, proof_until
    due = float("inf")
    for key in ((sport, None), (sport, "+")):
        hit = _OUT.get(key)
        if not hit or not (hit.get("body") is body or (base is not None and hit.get("body") is base)):
            continue
        if hit.get("failures"):
            due = min(due, time.time() + max(0., hit["retry_at"] - time.monotonic()))
        for clock in ("exchange_until", "alternate_until", "donor_until"):
            quote = (hit.get("funding") or {}).get(clock)
            if quote is not None:
                due = min(due, quote)
                proof_until = quote if proof_until is None else min(proof_until, quote)
    return due, proof_until


def forget_tail(sport):
    """boards-1223: that answer was compressed and is kept that way (league_ready); the text is made again if somebody needs it."""
    _OUT.pop((sport, "+"), None)


def _listed(text, dec, *, positions=False, checkpoint=None):
    """The price-only rows one by one."""
    count = 0
    for name in ("novig_rows", "comparison_rows"):
        m = re.search(r'"%s"\s*:\s*\[\s*' % name, text)
        i = m.end() if m else len(text)
        while i < len(text) and text[i] != "]":
            if checkpoint and count % 512 == 0 and not checkpoint():
                raise _TailChanged()
            count += 1
            position = i
            rec, i = dec(text, i)
            if isinstance(rec, dict) and not rec.get("price_only"):
                yield (position, rec) if positions else rec
            while i < len(text) and text[i] in ", \n\r\t":
                i += 1


def _joined(rows, base, sport, now, *, positions=None):
    """std-1: these rows' numbers join the board's own reads; a prop the board does not list gets a read made of these rows alone, so a
    ladder nobody else lists has one standard number too. -> the reads for these rows; the board's own dict is not added to."""
    found, own = {}, {}
    for rec in rows:
        try:
            if positions is not None:
                position, rec = rec
            if rec.get("sleeper_listing_only") or rec.get("price_ladder_only"):
                continue
            k, rec = prop_key(rec), as_offered(rec)
            read = (base or {}).get(k)
            if read is None or now >= read.donor_until:
                if closed(rec, now):
                    continue
                m = rec.get("market") or {}
                read = own.get(k) or own.setdefault(k, Read(rec.get("sport") or sport, m.get("stat"), m.get("stat_label") or ""))
                if not read.add(rec, now, shared=True):
                    continue
                end = read.donor_until
                _kalshi_asks(read, rec)
            elif closed(rec, now) or now >= (end := _donor_until(rec, now)):
                continue
            elif rec["offer"]["line"] not in read.one:
                read.lead(rec, now, end)
            group = found.setdefault(id(read), (read, []))[1]
            entry = standard_line.entry(rec)
            group.append(entry)
            if positions is not None and entry is not None:
                # On an existing board read the recipient can expire sooner.
                # Reuse its own end, never just the shared board deadline.
                positions[position] = read, (entry, end)
        except Exception:                                    # noqa: BLE001 - one odd row stays as it was
            STATS["errors"] += 1
    for read in own.values():
        read.finish()
    _standard(found)
    return {**(base or {}), **own} if own else base


def _tail(text, sport, base, now, funding=None, *, checkpoint=None):
    dec, dump = json.JSONDecoder().raw_decode, json.JSONEncoder(separators=(",", ":"), ensure_ascii=True, check_circular=False).encode
    out, last, n = [], 0, 0
    positions = None
    if standard_line.on():
        if sport in ("nba", "nfl", "nhl"):
            positions = {}
        rows = _listed(text, dec, positions=positions is not None, checkpoint=checkpoint)
        base = _joined(rows, base, sport, now, positions=positions)
    for name in ("novig_rows", "comparison_rows"):
        m = re.search(r'"%s"\s*:\s*\[\s*' % name, text[last:])
        if not m:
            continue
        i = last + m.end()
        out.append(text[last:i])
        parts = []
        while i < len(text) and text[i] != "]":
            if checkpoint and len(parts) % 512 == 0 and not checkpoint():
                raise _TailChanged()
            rec, j = dec(text, i)
            new = rec
            try:
                if positions and i in positions:
                    read, seen = positions.pop(i)
                    new = view(rec, read, now, _seen=seen)
                else:
                    read = (base or {}).get(prop_key(rec))
                    new = view(rec, read, now)
                if funding is not None and read is not None and now < read.donor_until < math.inf:
                    funding["donor_until"] = min(funding.get("donor_until", math.inf), read.donor_until)
                if funding is not None and _num(due := (new.get("scout") or {}).get("stake_until")):
                    funding["donor_until"] = min(funding.get("donor_until", math.inf), due)
                end = (new.get("scout") or {}).get("exchange_until")
                if funding is not None and _num(end):
                    funding["exchange_until"] = min(funding.get("exchange_until", math.inf), end)
                # An already graded comparison can share its side again
                # after an exchange veto. Preserve its original key order
                # only after rechecking the deadlines and all terms.
                if new is not rec and (rec.get("scout") or {}).get("ga") == MARK and new == rec:
                    new = rec
            except Exception:                                # noqa: BLE001 - one odd row stays as it was
                STATS["errors"] += 1
            n += new is not rec
            parts.append(text[i:j] if new is rec else dump(new))
            i = j
            while i < len(text) and text[i] in ", \n\r\t":
                i += 1
        out.append(",".join(parts))
        last = i
    out.append(text[last:])
    return "".join(out) if n else None


def _wait():
    return os.environ.get("SCOUT_GRADE_EVERY_WAIT", "").strip() == "1"


TAB_STD_S = 60                       # a tab whose own list stayed the same follows a moved standard line at most this much later


def _made(hit, body, key=None):
    """This kept answer is the one of `body` (or `body` is that finished answer itself). key: an app's tab also names the board's standard
    lines, so it is made again when those changed."""
    if not hit or not _proof_fresh(hit) or hit.get("zero_unsupported", False) != _zero_unsupported() or hit.get("price_guard", False) != offer_sizing.enabled() or hit.get("value_guard", False) != offer_sizing.value_enabled() or hit.get("lean_guard", False) != offer_sizing.selection_enabled() or not (
            hit["src"] is body or hit["body"] is body and hit.get("tail") is True):
        return False
    if hit.get("failures"):
        return time.monotonic() < hit["retry_at"]
    return key is None or hit.get("std") == _std_of(key) or key[1] in (None, "+") or time.time() - hit["at"] < TAB_STD_S


class CardCheck:
    """Recheck the full player pin at lock entry. During grading only poll listing metadata."""

    def __init__(self, pin, listed):
        self.pin, self.listed = pin, listed

    def __call__(self):
        return (self.pin is None or self.pin()) and self.listed()


def board_body(sport, body, book=None, wait=False, cut=0, hold_rev=0, *, still_current=None, watch=False):
    """The board answer with every prop graded: one copy per board body, shared by all members. While the next copy is made the
    last one is served (at most SERVE_OLD_S old), so nobody waits for it. wait: a pass that needs this very board.
    A waiting card may cancel a superseded build with still_current. None asks the card reader to recheck its publication."""
    if not enabled() or not isinstance(body, (bytes, bytearray)) or not body:
        return body
    key = (sport, book)
    hit = _OUT.get(key)
    if _made(hit, body, key):
        if hold_rev:
            hit["hold_rev"] = hold_rev
        hit["seen"] = time.time()                            # this board is still the current one
        return hit["body"]
    with _LOCK:
        lk = _LOCKS.setdefault(key, threading.Lock())
        old_ok = False
        if (hit is not None and _proof_fresh(hit) and not (wait or _wait() or hit.get("failures"))
                and (not hold_rev or hit.get("hold_rev") == hold_rev)
                and hit.get("zero_unsupported", False) == _zero_unsupported()
                and hit.get("price_guard", False) == offer_sizing.enabled()
                and hit.get("value_guard", False) == offer_sizing.value_enabled()
                and hit.get("lean_guard", False) == offer_sizing.selection_enabled()):
            # boards-1223: and only a copy whose board was current moments ago. After a quiet hour the first reader was handed the
            # board of an hour before.
            old_ok = (time.time() - hit.setdefault("next_at", time.time()) < SERVE_OLD_S
                      and time.time() - hit.get("seen", hit["at"]) < SERVE_OLD_S)
        kick = old_ok and key not in _BUSY and time.monotonic() >= hit.get("pressure_until", 0)
        if kick:
            _BUSY.add(key)
    if old_ok:
        if kick:
            def run():
                try:
                    with lk:
                        cur = _OUT.get(key)
                        if cur is hit and not _made(cur, body, key):    # reset or a newer foreground build supersedes this work
                            # A reader already got the in-window result. Avoid simultaneous
                            # large regrades while other slates or price sheets are building.
                            import background_turn
                            with background_turn.allocation(350, optional=True, kind="grade") as admitted:
                                if admitted:
                                    _make(key, body, cut, hold_rev)
                                else:
                                    # Throttle only optional spawns. Never extend seen or next_at.
                                    cur["pressure_until"] = time.monotonic() + 1.0
                finally:
                    with _LOCK:
                        _BUSY.discard(key)
            try:
                threading.Thread(target=run, name=f"grade-every-{sport}", daemon=True).start()
            except (RuntimeError, OSError):
                # On a busy worker a failed thread start used to leave the
                # board marked busy indefinitely. Allow the next read to retry.
                with _LOCK:
                    _BUSY.discard(key)
                    STATS["errors"] += 1
        return hit["body"]
    asked = perf_counter()
    with lk:
        if book is None and (asked := perf_counter() - asked) > .05:
            count_who(sport, waits=1, waited=asked)
        hit = _OUT.get(key)
        if _made(hit, body, key):
            return hit["body"]
        if still_current is not None and not still_current():
            # Another grading pass can publish a replacement while this card
            # waits. Never spend a full pass overwriting it with the old board.
            count_work(sport, "replaced while waiting, not made")
            return None
        # Never poll a pinned player or a tab at every row checkpoint.
        if isinstance(still_current, CardCheck):
            still_current, watch = still_current.listed, True
        if watch and still_current and sport in ("nba", "nfl") and book in (None, "+") and _on("SCOUT_GRADE_INTERRUPT_1229"):
            def checkpoint():
                try:
                    return still_current()
                except Exception:  # No evidence of a current board. Do not cache raw fallback bytes.
                    return False

            return _make(key, body, cut, hold_rev, checkpoint)
        return _make(key, body, cut, hold_rev)


def mark(sport):
    """The number of the board the current grades were made from, or None: for caches built from member_row (compare with ==). A number
    and not the board, so that nothing kept with it holds an old board in memory."""
    board = _OUT.get((sport, None)) or {}
    return board.get("id") if enabled() and _proof_fresh(board) and board.get("zero_unsupported", False) == _zero_unsupported() else None


def shown_side(sport, app, rid):
    """Grader's side members see on a line graded here (the last board made), or None: a dict read, nothing is graded again."""
    kept = shown_row(sport, app, rid)
    return kept[2] if kept else None                         # (grade, p_side, side): _build keeps these three


def shown_row(sport, app, rid, proven=None):
    """(grade, chance, side) members see on a line graded here (the last board made), or None. A dict read, as shown_side. proven: the
    board (its mark) whose proof a pass over many lines has just checked, and checks again when it is through (gen_sports.one_proof)."""
    hit = _OUT.get((sport, None)) if enabled() else None
    if hit and "listing_panel" in hit and (proven is None or hit.get("id") != proven) and not _proof_fresh(hit):
        return None
    if hit and time.time() < (hit.get("funding") or {}).get("donor_until", math.inf):
        key = str(app), str(rid)
        end = ((hit.get("funding") or {}).get("pair_clocks") or {}).get(key)
        if end is None or time.time() < end:
            return (hit.get("rows") or {}).get(key)


def _read_of(sport, k):
    """What is known of a prop: the board's read, else the one of a tab that lists it alone; None = nobody has read it."""
    read = ((_OUT.get((sport, None)) or {}).get("reads") or {}).get(k)
    for key in list(_OUT) if read is None else ():
        if key[0] == sport and key[1] not in (None, "+") and (read := ((_OUT.get(key) or {}).get("reads") or {}).get(k)) is not None:
            break
    return read


def _period_source(sport, base=None):
    """A second app may supply the only period block. An unchanged poll can
    reuse the same body. Keep only a small identifier for the publication."""
    import workspace_listings
    live = workspace_listings.LIVE.get(sport) or {}
    if base and live.get("body") is base.get("src") and live.get("body") is not None:
        return base.get("period_source")
    return live.get("gen"), live.get("full_at"), id(live.get("body"))


def _period_input(rec):
    o, sc = rec["offer"], rec.get("scout") or {}
    return o.get("revision"), o.get("line"), derived_forecast.read(sc.get("period_forecast"))


def _member_read(sport, rec, base, key=None):
    """A listed card may arrive before its next board. Neither the player key nor
    the quote revision changes when the full-game estimate changes or vanishes."""
    key = key or prop_key(rec)
    read = (base.get("reads") or {}).get(key) or _read_of(sport, key)
    covered = derived_forecast.covers(sport, key[2], key[3])
    if sport not in period_forecast.STATS or not (covered or key[3] in period_forecast.PERIODS or read and read.period_inputs
                                                  or (rec.get("scout") or {}).get("period_forecast")):
        return read, False
    inputs = read.period_inputs if read else None
    if not inputs and not (rec.get("scout") or {}).get("period_forecast"):
        if not read and rec.get("inventory_only") and covered:
            return None, True  # the history binding itself expired; the row ID may be unchanged
        return read, False
    o = rec["offer"]
    if (not inputs or not derived_forecast.on(sport)
            or (read.period and base.get("period_source") != _period_source(sport, base))
            or inputs.get((o.get("platform"), o.get("offer_id"))) != _period_input(rec)):
        return None, True
    return read, True


def member_row(sport, rec):
    """One board or tab record with the grade and stake the board shows, for the card's list of every app's line."""
    if isinstance(rec, dict) and rec.get("price_only"):
        return rec
    if isinstance(rec, dict) and rec.get("cs2_research_only"):
        return view(rec)
    if isinstance(rec, dict) and rec.get("sleeper_listing_only"):
        return _listed_quote(rec)
    base = _OUT.get((sport, None)) if enabled() else None
    if not enabled() or not isinstance(rec, dict):
        return rec
    try:
        if sport == "tennis" and "form_projection" in rec:
            return view(rec)
        if rec.get("price_ladder_only"):
            return view(rec, _read_of(sport, prop_key(rec)))
        if not base:                                         # no board graded yet: the row as it is, but no letter on a named side line
            if _expired_donor(rec, time.time()) or _obsolete_pick(rec) or _binding_offer(rec) or _soccer_decision(rec) or _offer_zero(rec):
                return view(rec)
            return _aside(rec) if _by_name(rec) else _lean_budget(offer_sizing.funded(offer_sizing.apply(rec), rec), rec)
        return view(rec, _member_read(sport, rec, base)[0])
    except Exception:                                        # noqa: BLE001 - the line shows as it was
        STATS["errors"] += 1
        return rec


def graded_board(sport, number):
    """cards-0102: the kept grade of that number when it noted what its rows say (card_books.Graded), else None."""
    base = _OUT.get((sport, None))
    return base if base and number is not None and base["id"] == number and base.get("cards") else None


_OWN_VIEW = ("nfl_period_form", "soccer_form", "form_projection", "cs2_research_only", "price_only", "sleeper_listing_only")


def held_here(rec):
    """cards-0102: is this number withheld by the sport model? For NBA and NFL that also depends on the board of this moment."""
    return protected(rec.get("scout")) and _requires_source_hold(rec)


def reads_token(sport, base):
    """cards-0102: what a kept answer of stands_until goes by besides the clock. Another one: every row is looked at again."""
    return (base["id"], MOVED.get(sport, 0), _stake_snapshot(sport).get("gen"), derived_forecast.state(sport),
            base.get("period_source") == _period_source(sport, base) if sport in period_forecast.STATS else None)


def stands_until(sport, rec, base, seen, held):
    """cards-0102: until when member_row(sport, rec) says what this grade wrote on the same row, or 0 where that is not certain: every
    clock view() looks at, the row's own and its read's. A row with a display of its own, a price panel, another word about its hold or
    a read something joined since is read again as before. seen, held: the graded row's read time and held_here()."""
    sc, o, at, both = rec.get("scout") or {}, rec.get("offer") or {}, base["cards"].at, "price_ladder_only" in rec or "offered_proof" in rec
    mine, exchange = o.get("seen_at"), _price_source(rec) in EXCHANGES
    if (mine != seen and (both or exchange) or both and alt_same_on() or sc.get("offered_estimate") or "age_s" in o
            or any(k in rec for k in _OWN_VIEW) or held_here(rec) != held):
        return 0.
    key = prop_key(rec)
    read = base["reads"].get(key)
    if read is None and _read_of(sport, key) is not None:    # only a tab knows this prop, and may have read it since
        return 0.
    if sport in period_forecast.STATS and _member_read(sport, rec, base, key)[0] is not read:
        return 0.
    end = (at // 86400 + 1) * 86400                          # a history that ends "yesterday" is another one after midnight UTC
    if read is not None:
        if read.exact is not None or read.moved is None or read.moved and (read.moved is True or standard_line.app_of(rec) in read.moved):
            return 0.
        end = min(end, read.donor_until, read.exchange_until)
    ev, mc, proof = rec.get("event") or {}, rec.get("market_chance"), rec.get("offered_proof")
    clocks = [ev.get("start_utc"), ev.get("lock_utc"), o.get("expires_at"), rec.get("expires_at"), rec.get("inventory_until"),
              rec.get("history_until"), sc.get("donor_until"), sc.get("exchange_until"), sc.get("alternate_until"), sc.get("stake_until"),
              sc.get("forecast_at")]
    if mine is not None:
        t = _epoch(mine)
        if t is None:
            return 0.
        window = offer_sizing.quote_window(rec.get("sport"), exchange)
        stop, was = t + window, _epoch(seen)
        if mine != seen and not (was is not None and was <= at < was + window and t <= at < stop):     # listed again since: both reads were good when graded
            return 0.
        clocks += (t, stop, t + 300, t + 1800) if both else (t, stop)
    if isinstance(mc, dict):
        if "age_s" in mc:
            return 0.
        if mc.get("seen_at") is not None and (t := _epoch(mc["seen_at"])):
            clocks += t, t + offer_sizing.quote_window(rec.get("sport"))
        clocks.append(mc.get("expires_at"))
    if proof is not None:
        clocks += proof[1:3]
    for v in clocks:
        if v is not None:
            t = v if _num(v) else _epoch(v)
            if t is None:
                return 0.
            if at < t < end:
                end = t
    return end


def one_and_own(sport, rec, side):
    """one-1: (the chance members read for this side, the row's own) where the two differ, else None. A leg is checked and settled by the
    row's own saved forecast, and shows the line's one chance."""
    if not enabled() or not one_on() or not isinstance(rec, dict) or not graded(rec):
        return None
    seen, own = (member_row(sport, rec).get("scout") or {}), rec["scout"]
    a, b = seen.get("p_" + side), own.get("p_" + side)
    return (a, b, seen.get("side")) if _num(a) and _num(b) and a != b and not seen.get("ap") else None


def member_rows(sport, recs):
    """member_row for one app's whole list: a prop only that list has is read from its own rows, as on the app's tab."""
    base = _OUT.get((sport, None)) if enabled() else None
    if not base or not standard_line.on():
        return [member_row(sport, r) for r in recs]
    now = time.time()
    reads = _joined((r for r in recs if isinstance(r, dict) and not r.get("price_only") and prop_key(r) not in base["reads"]), None, sport, now) or {}
    out, tab, own = [], {}, {}
    if standard_line.kalshi_on() and any(_kalshi_form(r) == "card" for r in recs):
        known = {k: v for k, v in base["reads"].items() if not v.bare() and now < v.donor_until}      # as the tab does (_build)
        tab = _kalshi_lines(recs, known, now)
        own = _joined([_kalshi_as(r, "tab") for r in recs if _kalshi_form(r) == "card" and prop_key(r) not in known], None, sport, now) or {}
    for r in recs:
        read = reads.get(prop_key(r)) if isinstance(r, dict) else None
        try:
            new = member_row(sport, r) if read is None else view(r, read, now)
            if (tab or own) and _kalshi_form(r) == "card":
                k = prop_key(r)
                new = _kalshi_view(r, base["reads"].get(k) or read, now, new, tab.get(k), own.get(k))
            out.append(new)
        except Exception:                                    # noqa: BLE001 - the line shows as it was
            STATS["errors"] += 1
            out.append(r)
    return out


def _kalshi_lines(recs, reads, now):
    """{prop: its standards with the Kalshi tab's rungs}, for a card made before the tab was: the same answer in either order. A copy,
    the board's own read is not added to."""
    by = {}
    for r in recs:
        try:
            if _kalshi_form(r) != "card":
                continue
            read = reads.get(prop_key(r))
            if read is None or read.lines is None or "kalshi_props" in read.lines.main:
                continue
            r = _kalshi_as(r, "tab")
            if not closed(r, now) and now < _donor_until(r, now):
                by.setdefault(prop_key(r), (read.lines, []))[1].append(standard_line.entry(r))
        except Exception:                                    # noqa: BLE001 - one odd row stays as it was
            STATS["errors"] += 1
    out = {}
    for k, (had, rows) in by.items():
        out[k] = standard_line.Lines()
        out[k].main, out[k].at = dict(had.main), had.at
        out[k].more(rows)
    return out


def regrading(sport):
    """A published board needs its proof renewed. A first read still builds it."""
    return bool(enabled() and standard_line.on() and _OUT.get((sport, None)) and mark(sport) is None)


def _other_tab_reads(sport, prop):
    """An alternate without a primary can still have a standard on another app.
    The normal card path owns that lookup, including its expiry checks."""
    return any(key[0] == sport and key[1] not in (None, "+")
               and prop in ((_OUT.get(key) or {}).get("reads") or {}) for key in list(_OUT))


def _alternate_peer_end(sport, rec, peer, board, now):
    """Only the current, independently listed Underdog row for this exact player and game."""
    import workspace_listings as wl
    listing = wl.LIVE.get(sport)
    period = rec["market"]["period"]
    if period == "full_game":
        if sport != "nfl" or rec["scout"].get("period_forecast") or peer["scout"].get("period_forecast"):
            return 0.                                        # a number read from his forecast: the full board decides
    else:
        # The fitted period is an input to the standard letter, never a
        # forecast for the alternate. Require both independently bound rows.
        if (not _on("SCOUT_FOREGROUND_ALT_PERIOD_1229") or not period_forecast.on(sport)
                or period not in period_forecast.PERIODS or rec["market"]["stat"] not in period_forecast.STATS[sport]
                or any(not r.get("point_estimate") or protected(r["scout"]) or r["history"]["scope"] != period
                       or r["scout"].get("read_rev") != "line-only" or r.get("slip_ok") is not False
                       or r.get("research_only") is not True for r in (rec, peer))
                or closed(rec, now) or rec["scout"].get("period_forecast") or (rec["scout"].get("hold") or {}).get("code")
                or not (part := period_forecast.read(peer["scout"].get("period_forecast")))
                or part[0] != period_forecast.part(sport, rec["market"]["stat"], period)):
            return 0.
    if (not _on("SCOUT_FOREGROUND_ALT_UD_1229") or not listing or listing.get("body") is not board
            or not _num(listing.get("proof_until")) or not now < listing["proof_until"]
            or not 0 <= now - listing["at"] < wl.READ_TTL or now >= min(listing["stop"], listing["hold"])):
        return 0.
    o = peer["offer"]
    key = o["platform"], o["offer_id"]
    if (key[0] != "underdog" or not re.fullmatch(r"i-[0-9a-f]{24}", key[1])
            or any(key in listing[k] for k in ("omit", "moved", "missing"))
            or peer.get("inventory_only") is not True or peer.get("price_ladder_only") or peer.get("pair_form")
            or peer["state"]["kind"] != "ok" or closed(peer, now) or peer.get("stale")
            or (peer["scout"].get("hold") or {}).get("code")
            or o.get("revision_kind") != "exact" or not o.get("revision")
            or peer["market"]["line_type"] not in ("standard", "over only")
            or json.loads(listing["cards"][key][0]) != peer):
        return 0.
    # current_line uses the whole-second poll, not fractional seen_at plus FRESH.
    seen = wl._ts(o["seen_at"])
    if (not seen or seen != listing["stats"]["underdog"]["read_at"]
            or not _epoch(o["seen_at"]) <= now < seen + wl.FRESH):
        return 0.
    player, event = rec["player"], rec["event"]
    identity = _person_id(sport, player)
    if (not identity or not identity.rsplit(":", 1)[-1].isdecimal() or player["id"] != identity
            or not _verified_game(sport, event, player) or not event.get("teams")
            or not player["team"] or not player["opponent"] or not event["start_utc"] or not event["lock_utc"]
            or peer["sport"] != sport or peer["market"]["period"] != period
            or peer["market"]["stat"] != rec["market"]["stat"]
            or any(peer["event"][k] != event[k] for k in ("id", "start_utc", "lock_utc", "teams"))
            or any(peer["player"][k] != player[k] for k in ("id", "key", "team", "opponent"))
            or _name(sport, peer["player"]["name"]) != _name(sport, player["name"])):
        return 0.
    return min(listing["stop"], listing["hold"], listing["proof_until"], listing["at"] + wl.READ_TTL,
               seen + wl.FRESH, peer["inventory_until"], _donor_until(peer, now))


def _ud_box_receipt(sport, book, rid, doc, board, now):
    """A provider ID can display its own NFL component boxes, never inherit an ESPN identity or projection."""
    if sport != "nfl" or book != "underdog" or not _on("SCOUT_FOREGROUND_UD_POINTS_1229"):
        return False
    import workspace_listings as wl
    listing, key = wl.LIVE.get(sport), (book, rid)
    if (not listing or listing.get("body") is not board or not re.fullmatch(r"i-[0-9a-f]{24}", rid)
            or not 0 <= now - listing["at"] < wl.READ_TTL
            or not now < min(listing["hold"], listing["stop"], listing["proof_until"])
            or any(key in listing[k] for k in ("omit", "moved", "missing"))):
        return False
    rec, entry = doc["record"], listing["cards"][key]
    o, pl, m, event, sc = rec["offer"], rec["player"], rec["market"], rec["event"], rec["scout"]
    if (m["stat"] != offer_stats.UD_POINTS or m["period"] != "full_game" or m["line_type"] != "standard"
            or not offer_stats.contract(sport, book, m["stat"], m["period"], m["stat_label"], pl["role"])
            or not re.fullmatch(r"nfl:underdog:[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", pl["id"])
            or pl["key"] != wl.core._norm(pl["id"]) or not _verified_game(sport, event, pl)
            or not pl["team"] or not pl["opponent"] or sorted([pl["team"], pl["opponent"]]) != sorted(event["teams"])
            or event["status"] != "scheduled" or rec["state"]["kind"] != "ok" or closed(rec, now)
            or o["revision_kind"] != "exact" or not o["revision"] or not o["over"]["offered"] or not o["under"]["offered"]
            or not _epoch(o["seen_at"]) <= now < wl._ts(o["seen_at"]) + wl.FRESH
            or wl._ts(o["seen_at"]) != listing["stats"][book]["read_at"]
            or not now < min(rec["inventory_until"], _donor_until(rec, now))):
        return False
    return (all(rec.get(k) is True for k in ("inventory_only", "view_only", "research_only"))
            and rec["slip_ok"] is False and not rec.get("pair_form") and not rec.get("price_ladder_only")
            and not rec.get("point_estimate") and not rec.get("market_chance") and not doc.get("forecast")
            and all(rec["history"].get(k) is None for k in ("recent", "avg", "l5", "l10", "l20"))
            and doc["history"]["avg"] is None and doc["history"]["tally"] is None
            and sc["read_rev"] == "line-only" and sc["validation"]["kind"] == "no_forecast"
            and not sc["hold"].get("code") and not sc.get("source_hold")
            and all(sc.get(k) is None for k in ("side", "units", "grade", "projection", "p_side", "forecast_at"))
            and len(doc["books"]) == 1 and doc["books"][0]["row_id"] == rid and doc["books"][0]["platform"] == book
            and json.loads(entry[0]) == rec and json.loads(entry[1]) == doc["history"]["series"] == []
            and json.loads(listing["supporting"][key]) == doc["related_boxes"]
            and 0 < rec["related_games"] == len(doc["related_boxes"]["games"]) <= 10)


def current_player_card(sport, book, rid, body, board, groups, rejected=None):
    """A foreground card during a league regrade. Repeat both grading
    passes on the same player's complete, audited input in board order. Never
    consult the previous publication's grades or install the partial result.
    Return None to wait for the full board whenever the join is uncertain.
    """
    def decline(reason):
        if rejected is not None:
            rejected(reason)

    if not groups or groups[0] is not board or sport not in ("nba", "nfl"):
        return decline("group")
    def controls():
        return (_proof_stamp(sport), _zero_unsupported(), derived_forecast.state(sport),
                enabled(), standard_line.on())

    try:
        doc = json.loads(body)
        rec = doc["record"]
        pl = rec["player"]
        alternate = rid.startswith("i-v-")
        if alternate:
            from history_point import ladders
            if (not _on("SCOUT_FOREGROUND_ALT_1229") or book != "prizepicks"
                    or rec["market"]["line_type"] not in ladders.TYPES
                    or not all(rec.get(k) is True for k in ("price_ladder_only", "inventory_only", "research_only", "view_only"))
                    or rec.get("slip_ok") is not False or rec.get("pair_form") or rec["scout"].get("units") != 0
                    or len(doc["books"]) != 1 or doc["books"][0]["row_id"] != rid
                    or doc["books"][0]["platform"] != book):
                return decline("alternate")
        period_alt = alternate and rec["market"]["period"] in period_forecast.PERIODS
        boxes = not _person_id(sport, pl)
        if (rec["sport"] != sport or (boxes and not _ud_box_receipt(sport, book, rid, doc, board, time.time()))
                or " + " in pl["name"]
                or (rec["market"]["period"] != "full_game" and not period_alt)
                or (not alternate and rec["market"]["line_type"] != "standard")
                or (rec["offer"]["platform"], rec["offer"]["offer_id"]) != (book, rid)):
            return decline("identity")
        spans = groups[1].get(_name(sport, pl["name"]))
        if not spans:
            return decline("group")
        now, stamp = time.time(), controls()
        source = memoryview(board)
        subset = b'{"records":[' + b",".join(source[a:b] for a, b in spans) + b"]}"
        indexed, end = {}, math.inf
        for r in json.loads(subset)["records"]:
            offer = r["offer"]
            key = offer["platform"], offer["offer_id"]
            if key in indexed:
                return decline("duplicate")
            indexed[key] = r
            end = _poll_horizon(r, now, end)
        if indexed.get((book, rid)) != rec:
            return decline("record")
        for q in doc.get("books") or ():
            sibling = indexed.get((q["platform"], q["row_id"]))
            if sibling is None:
                return decline("sibling")
            o = sibling["offer"]
            if any(k in q and q[k] != o.get(k) for k in ("line", "revision", "over", "under")):
                return decline("terms")
        if boxes and any(key != (book, rid) and r["market"]["stat"] == offer_stats.UD_POINTS
                         for key, r in indexed.items()):
            return decline("boxes")
        prop = prop_key(rec)
        peer = None
        if alternate:
            others = [r for key, r in indexed.items() if key != (book, rid) and prop_key(r) == prop]
            if _other_tab_reads(sport, prop) or len(others) > 1 or (period_alt and not others):
                return decline("sibling")
            if others:
                peer = others[0]
                end = min(end, _alternate_peer_end(sport, rec, peer, board, now))
                if not now < end:
                    return decline("peer")
            end = min(end, rec["inventory_until"], _donor_until(rec, now))
            if "history_until" in rec:
                end = min(end, rec["history_until"])
            if not now < end:
                return decline("clock")
        proof = {}
        period_source = _period_source(sport) if period_alt else None
        _, reads, rows = build(sport, subset, now=now, funding=proof, report=False)
        read = reads.get(prop)
        if alternate and ((book, rid) not in rows or (read is not None) != (peer is not None)):
            return decline("alternate")
        if peer is not None:
            if (read.inputs != 1 or sum(r is read for r in reads.values()) != 1
                    or not read.lines or read.lines.at != ("underdog", peer["offer"]["line"])):
                return decline("peer")
            end = min(end, read.donor_until, read.exchange_until)
        if not alternate and read is None:
            return decline("read")
        if read is not None and read.period and not period_alt:
            return decline("period")                         # sm-1t: the full board checks the player's half and full game together
        # Component samples are not scored fantasy history. Keep the ordinary
        # full pass in charge of every possible shared or directional result.
        if boxes and (read.inputs != 1 or not read.bare() or read.exact or _other_tab_reads(sport, prop)
                      or sum(r is read for r in reads.values()) != 1 or rows.get((book, rid)) != (None, None, None)
                      or not read.lines or read.lines.at != (book, rec["offer"]["line"])):
            return decline("boxes")
        deadlines = [end] if alternate else [end, read.donor_until]
        prepared = {"reads": reads, "rows": rows}
        if period_alt:
            # build() has rechecked the player's full game, quarter and half
            # together. A withdrawn or missing period stays on the ordinary path.
            if (not read.period or read.from_full or read.period != _period_input(peer)[2]
                    or read.period_inputs != {(book, rid): _period_input(rec),
                                             ("underdog", peer["offer"]["offer_id"]): _period_input(peer)}):
                return decline("period")
            prepared["period_source"] = period_source
        out = _card(sport, body, deadlines, prepared=prepared)
        if boxes:
            result = json.loads(out)["record"]
            sc = result["scout"]
            if (result.get("slip_ok") is not False or not result.get("view_only") or not result.get("research_only")
                    or sc["units"] != 0 or sc["hold"]["code"] != "no_side" or sc["no_stake"] != "missing_history"
                    or any(sc.get(k) is not None for k in ("side", "grade", "projection", "p_side", "p_over", "p_under"))
                    or _other_tab_reads(sport, prop) or not _ud_box_receipt(sport, book, rid, doc, board, time.time())):
                return decline("boxes")

        if alternate and (not out or _other_tab_reads(sport, prop) or not _on("SCOUT_FOREGROUND_ALT_1229")):
            return decline("changed")
        if peer is not None:
            result = json.loads(out)["record"]
            if (result.get("slip_ok") is not False or not result.get("view_only") or not result.get("research_only")
                    or result["offer"] != rec["offer"] or result["scout"].get("grade") is not None
                    or result["scout"].get("units") != 0):
                return decline("peer")
            deadlines.append(_alternate_peer_end(sport, rec, peer, board, time.time()))
        if stamp != controls():
            return decline("changed")
        # Recheck the same sport's price panel, as the full pass does. A
        # concurrent NBA withdrawal is independent of the NFL panel.
        receipt = {"funding": proof}
        if "listing_panel" in proof:
            receipt["listing_sport"] = sport
            receipt["listing_panel"] = proof.pop("listing_panel")
        if not _proof_fresh(receipt) or not time.time() < min(deadlines):
            return decline("clock")
        return out
    except (TypeError, ValueError, KeyError, IndexError, OverflowError, AttributeError, OSError):
        return decline("invalid")


def card_body(sport, book, rid, body):
    """A line's card with the same grade and stake the board shows for it (its own record, and the other apps' rows it lists)."""
    if not enabled() or not isinstance(body, (bytes, bytearray)):
        return body
    key, made = (sport, str(book), str(rid)), (mark(sport), _zero_unsupported(), offer_sizing.value_enabled())
    if sport in period_forecast.STATS and derived_forecast.on(sport):
        made += (_period_source(sport),)
    kept = _CARDS.get(key)
    if kept and kept[0] is body and kept[1] == made and time.time() < kept[3]:
        return kept[2]
    deadlines = [time.time() + 60]
    out = _card(sport, body, deadlines)
    if (b'"stake_basis":"board"' in out or b'"no_stake":"grade_only"' in out or b'"alternate_until":' in out or b'"exchange_until":' in out
            or (sport == "tennis" and b'"form_projection"' in body)
            or str(book).lower().split(":")[-1] in EXCHANGES):
        return out  # Standalone cards must follow both expiry and recovery.
    with _LOCK:
        _CARDS[key] = (body, made, out, min(deadlines))
        _CARDS.move_to_end(key)
        while len(_CARDS) > CARDS_KEEP:
            _CARDS.popitem(last=False)
    return out


def _cs2_payout_evidence(doc, rec):
    """Keep the card's evidence while explaining its final letter and displayed stake.

    A payout changes the letter, not the probability. The unadjusted chance
    band and the stake for that band must not be presented as the rule.
    Never attach a different model read to this row's evidence.
    """
    g, s, o = doc.get("grade_inputs"), rec.get("scout") or {}, rec.get("offer") or {}
    side, name = s.get("side"), s.get("grade")
    if (not isinstance(g, dict) or g.get("sport") != "cs2" or rec.get("sport") != "cs2"
            or o.get("platform") not in ("underdog", "prizepicks") or rec.get("extra") or s.get("std")
            or not graded(rec) or s.get("letter_held") or s.get("chance_withheld")
            or not _num(s.get("units")) or g.get("hold")
            or g.get("side") != side or g.get("line") != o.get("line")
            or g.get("chance") != s.get("p_side") or g.get("projection") != s.get("projection")):
        return
    original = g.get("letter")
    prior = g.get("stake")
    # A regular-priced grade can keep its letter while its member units change.
    # A new line may have only a bare zero before any explanation. Never
    # replace a caution or attach a rule to a different read.
    # No changes to the decision, model, history, limits or other cautions.
    if (s["units"] > 0 and s.get("units_model") == 0 and not s.get("ap") and not s.get("no_stake")
            and isinstance(prior, dict) and prior.get("units") == 0
            and prior.get("rule") in (None, "No stake on this grade.")
            and ((original in RANK and original == name)
                 or (not original and name in (None, "Lean") and g.get("lean") == f"Lean {WORD[side]}"))
            and s.get("stake_reason") == _stake_text(name, s["units"])):
        g["stake"] = dict(prior, units=s["units"], rule=s["stake_reason"])
        return
    if (o.get("platform") != "underdog" or not s.get("pays_less") or not _short(rec, side)
            or name not in RANK or original not in RANK or RANK.index(name) <= RANK.index(original)):
        return
    final = name if name != "Lean" else f"Lean {WORD[side]}"
    g.pop("letter" if name == "Lean" else "lean", None)
    g["lean" if name == "Lean" else "letter"] = final
    g["letter_rule"] = {"label": final, "basis": "payout"}
    reason = s.get("stake_reason")
    if not isinstance(reason, str) or not reason.strip():
        reason = _stake_text(name, s["units"])
    if not reason.startswith(PAYS_LESS):
        reason = PAYS_LESS + reason
    # Retain the underlying model's caution without attributing its old units to the board.
    if isinstance(prior, dict) and isinstance(prior.get("rule"), str) and prior["rule"].startswith(("FORM FIGHT", "TAPE FIGHT")):
        reason += " " + prior["rule"]
    g["stake"] = {"units": s["units"], "rule": reason}


def _card(sport, body, deadlines=None, *, prepared=None):
    try:
        doc = json.loads(body)
        rec = doc.get("record") if isinstance(doc, dict) else None
        if not isinstance(rec, dict) or not isinstance(rec.get("offer"), dict):
            return body
        if sport == "cs2" and rec.get("cs2_research_only"):
            return body  # Separate factual card. No model, companion grade or price lookup.
        if sport == "tennis" and "form_projection" in rec:
            doc["record"] = view(rec)
            return json.dumps(doc, default=str, separators=(",", ":")).encode()
        base = prepared if prepared is not None else (_OUT.get((sport, None)) or {})
        if prepared is not None and rec.get("price_ladder_only"):
            # No primary in this exact player group is a real result. Do not
            # fall back to a previous league publication via _read_of.
            read, period = base["reads"].get(prop_key(rec)), False
            if "period_source" in base:
                # Require this exact read before reusing the ordinary period
                # validation. A missing source must never consult _read_of.
                if not read or _member_read(sport, rec, base) != (read, True):
                    return None
                period = True
        else:
            read, period = _member_read(sport, rec, base)
        if read is not None and (time.time() >= read.donor_until or read.expired_pair(rec, time.time())):
            base = {}  # The secondary book list must not restore the expired grade.
        new = view(rec, read)
        if deadlines is not None and _num(end := (new.get("scout") or {}).get("donor_until")):
            deadlines.append(end)
        if deadlines is not None and _num(end := (new.get("scout") or {}).get("stake_until")):
            deadlines.append(end)
        if prepared is not None and deadlines is not None and _num(end := (new.get("scout") or {}).get("alternate_until")):
            deadlines.append(end)
        hit = new is not rec
        if offer_sizing.value_enabled():
            if doc.pop("grade_reference", None) is not None:
                hit = True
            if (price := offer_sizing.grade_reference(new)) is not None:
                now = time.time()
                end = _donor_until(new, now)
                if now < end:
                    doc["grade_reference"] = price
                    if math.isfinite(end):
                        price["until"] = end
                        if deadlines is not None:
                            deadlines.append(end)
                    hit = True
        hold = (new.get("scout") or {}).get("hold")
        decision = new.get("scout") or {}
        neutral = ((isinstance(hold, dict) and (hold.get("code") == "no_side" or decision.get("point_hold")))
                   or _expired_exchange(rec.get("scout")))
        locked_size = decision.get("units") == 0 and (
            (decision.get("no_stake") == "model_zero" and decision.get("grade") in ("Lean", "LEAN"))
            or (offer_sizing.value_enabled() and (decision.get("sizing") or {}).get("version") == offer_sizing.VERSION))
        hit = hit or locked_size
        if hit:
            doc["record"] = new
            s, f = new["scout"], doc.get("forecast")
            if sport == "cs2" and (s.get("pays_less") or s.get("units_model") == 0):
                _cs2_payout_evidence(doc, new)
            if neutral and isinstance(f, dict):
                f.update({k: s.get(k) for k in ("side", "grade", "p_side", "p_over", "p_under", "p_push", "units",
                                                  "projection", "range80", "stake_reason") if k in f})
                for k in ("featured", "stake_basis", "stake_until"):
                    f.pop(k, None)
            elif locked_size and isinstance(f, dict):
                f.update({k: s.get(k) for k in ("units", "stake_reason", "grade", "p_side") if k in f})
                for k in ("featured", "stake_basis", "stake_until"):
                    f.pop(k, None)
            elif (_soccer_decision(rec) or _binding_offer(rec) or _offer_zero(rec)) and isinstance(f, dict):
                f.update({k: s.get(k) for k in ("grade", "p_side", "p_over", "p_under", "p_push", "units") if k in f})
            elif reread(sport) and isinstance(f, dict) and f.get("grade") and not s.get("ap"):     # ap-3: the card's own line reads as the board's
                f.update({k: s[k] for k in ("grade", "p_side") if k in f and k in s})
        for q in doc.get("books") or ():
            if not isinstance(q, dict) or "row_id" not in q:
                continue
            if ((neutral or locked_size) and q.get("platform") == rec["offer"].get("platform")
                    and q["row_id"] == rec["offer"].get("offer_id")
                    and all(k not in q or q[k] == rec["offer"].get(k) for k in ("line", "revision"))):
                sc = new["scout"]
                q.update({k: sc.get(k) for k in ("grade", "p_side", "units", "stake_reason") if k in q})
                q.update({k: sc.get("side") for k in ("scout_side", "side") if k in q})
                if "units" in q:
                    q["units"] = 0.
                for k in ("featured", "stake_basis", "stake_until"):
                    q.pop(k, None)
                hit = True
                continue
            if not base and q.get("grade") and _by_name({"offer": q, "market": q}):
                q["grade"], hit = None, True
                continue
            if ((_soccer_decision(rec) or _binding_offer(rec) or _offer_zero(rec)) and q.get("platform") == rec["offer"].get("platform")
                    and q.get("row_id") == rec["offer"].get("offer_id")):
                q.update({k: new["scout"].get(k) for k in ("grade", "p_side", "units") if k in q})
                hit = True
                continue
            key = str(q.get("platform")), str(q.get("row_id"))
            s = (base.get("rows") or {}).get(key)
            if period:
                o = rec["offer"]
                if key == (o.get("platform"), o.get("offer_id")):
                    if (q.get("revision"), q.get("line")) != (o.get("revision"), o.get("line")):
                        continue
                    s = tuple(new["scout"].get(k) for k in ("grade", "p_side", "side"))
                elif not read or (read.period_inputs.get(key) or ())[:2] != (q.get("revision"), q.get("line")):
                    continue
            if s and (not q.get("grade") or reread(sport)):
                q.update({k: v for k, v in (("grade", s[0]), ("p_side", s[1])) if k in q})
                for k in ("scout_side", "side"):
                    if k in q:
                        q[k] = s[2]
                hit = True
        return json.dumps(doc, default=str, separators=(",", ":")).encode() if hit else body
    except Exception:                                        # noqa: BLE001 - the card opens as it was
        STATS["errors"] += 1
        return None if prepared is not None else body


def receipt(sport, payload, rec=None):
    """A tracked pick keeps the letter, chance and stake the member saw; the model's own stay in forecast_* and units_model. Only on
    Grader's side. rec: the board's own record, for the sports whose own graded rows are read again here (ap-3)."""
    if not enabled() or not isinstance(payload, dict) or not payload.get("on_side") or payload.get("scout_side") not in SIDES:
        return payload
    if _obsolete_pick(rec) or _binding_offer(rec) or (sport == "soccer" and _soccer_decision(rec)):
        s = view(rec, _read_of(sport, prop_key(rec))).get("scout") or {}
        return dict(payload, displayed_p=s.get("p_" + payload["scout_side"]), grade=s.get("grade"),
                    units=0., units_model=0., stake_reason=s.get("stake_reason"))
    if _offer_zero(rec) in ("no_edge", "push_basis", "grade_only", "model_zero", "price_old", "exchange_only"):
        s = member_row(sport, rec).get("scout") or {}
        funded = s.get("stake_basis") == "board" and s.get("side") == payload["scout_side"]
        current = dict(payload, displayed_p=s.get("p_" + payload["scout_side"]), grade=s.get("grade"),
                       units=s["units"] if funded else 0., units_model=0., stake_reason=s.get("stake_reason"))
        if funded:
            current["stake_basis"] = "board"
        else:
            current.pop("stake_basis", None)
        return current
    # ET receipts carry the checked value, even with rec=None or after a feature switch.
    every = payload.get("every")
    if (isinstance(every, dict) and every.get("mark") == MARK
            and every.get("no_stake") in RESEARCH_ONLY_REASONS and payload.get("units") == 0):
        return payload
    if offer_sizing.selection_enabled() and payload.get("grade") in ("Lean", "LEAN"):
        own = payload.get("units_model", payload.get("units"))
        if _num(own) and own <= 0:
            return dict(payload, units=0., stake_reason="Research only. No qualifying stake for this Lean. Stake 0U.")
    if _zero_unsupported() and isinstance(rec, dict) and not (_num(payload.get("units")) and payload["units"] > 0):
        s = member_row(sport, rec).get("scout") or {}
        if (s.get("no_stake") in RESEARCH_ONLY_REASONS and s.get("side") == payload["scout_side"]
                and not (_num(payload.get("units_model")) and payload["units_model"] > 0)):
            return dict(payload, units=0.0, stake_reason=s["stake_reason"])
    if (offer_sizing.enabled() or offer_sizing.value_enabled()) and isinstance(rec, dict):
        current = view(rec, _read_of(sport, prop_key(rec))).get("scout") or {}
        if current.get("side") == payload["scout_side"] and current.get("sizing"):
            return dict(payload, displayed_p=current.get("p_side"), grade=current.get("grade"), units=0.,
                        units_model=current.get("units_model", payload.get("units_model", (rec.get("scout") or {}).get("units") or 0.)),
                        stake_reason=current.get("stake_reason"))
    if (reread(sport) or half(sport)) and isinstance(rec, dict) and graded(rec):
        read = _read_of(sport, prop_key(rec))
        s, own = view(rec, read).get("scout") or {}, rec.get("scout") or {}
        if s.get("side") == payload["scout_side"] and any(s.get(k) != own.get(k) for k in ("grade", "p_side", "units")):
            return dict(payload, displayed_p=s.get("p_side"), grade=s.get("grade"), units=s.get("units") or 0.0,
                        units_model=s.get("units_model") or 0.0, stake_reason=s.get("stake_reason") or (s.get("hold") or {}).get("reason"),
                        **({"std": dict(s["std"], text=s["hold"]["short"])} if s.get("std") and s.get("hold") else {}))
    if offer_sizing.enabled() or offer_sizing.value_enabled():
        own = payload.get("units_model", payload.get("units"))
        units = payload.get("units")
        if not (_num(own) and own > 0 and _num(units) and units > 0):
            return dict(payload, units=0., stake_reason=payload.get("stake_reason") or no_units(sport))
        if units > own:
            return dict(payload, units=own, stake_reason=f"The model limits this line to {own:g}U.")
    if _num(payload.get("units")) and payload["units"] > 0:
        return payload
    name = payload.get("grade")
    u = stake(sport, name)
    return dict(payload, units=u, units_model=payload.get("units_model") or 0.0, stake_reason=_stake_text(name, u))


def state():
    """For the admin page: is it on, how many rows it graded and how long the last copy took."""
    with _LOCK:
        work = {s: {why: {"n": n, "cpu_s": round(cpu, 2)} for why, (n, cpu) in w.items()} for s, w in WORK.items()}
        who = {s: {k: dict(zip(("n", "cpu_s", "clock_s", "waits", "waited_s"), (round(v, 2) for v in row))) for k, row in w.items()} for s, w in WHO.items()}
    return {"version": VERSION, "on": enabled(), **STATS, "work": work, "who": who,
            "boards": {f"{s}{'/' + b if b else ''}": {"graded": v["n"], "age_s": round(time.time() - v["at"]),
                        **({"consecutive_failures": v["failures"], "retry_in_s": max(0, math.ceil(v["retry_at"] - time.monotonic()))}
                           if v.get("failures") else {})}
                       for (s, b), v in list(_OUT.items())}}
