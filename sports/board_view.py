"""Per-prop summary fields for the Prop board table (board agent, bv-1).

ONE definition of the history hit rate shown on a board row, shared by the board table (web/sports/table.js
SportsRows.propRow) and any other sheet (PrizePicks / Underdog / consistency sheets reuse `hit_counts` and the
board_view.json file instead of re-implementing it).

Hit rate at a line = the player's last N PLAYED games that have a value for the stat (newest first; DNP games and
games without the stat excluded - the same filter as web/sports/stats.js windowSummary), counted STRICTLY:
Over = value > line, Under = value < line, Push = value == line (kept separate, never folded into either side).

Written by sports/snapshots.py build() as <SPORTS_DATA_DIR>/snapshots/<league>/board_view.json:
    {"version": "bv-1", ..., "rows": {<market key>: {"lines": {"<line>": [o10, u10, p10, n10, o5, u5, p5, n5]},
                                                   "seasons10": [2026, 2027], "from10": iso, "to10": iso,
                                                   "played": n, "sd10": x}}}
Served by GET /api/sports/board?league=..&part=view (sports/api_board.py, snapshot bytes only)."""
from __future__ import annotations

import json
import math
from pathlib import Path

from .model.grade_policy import STATES as _gp_states
from .model.grade_policy import VERSION as GRADE_POLICY
from .model.grade_policy import band as _band

VERSION = "bv-1"
WINDOWS = (10, 5)

# ------------------------------------------------------------------------------------------------ vg-1 / sg-1 guards
# vg-1 (owner re-audit 2026-10-24 N1/N2): a market whose Grader model has NOT passed its registered history gate
# (sports/model/artifacts/registry.json, sm-1 "validation" per stat; NFL: all five sm-1 markets failed gate H, see
# MODEL_CARD_NFL.md) never produces a lean, an edge, a confidence or an edge ranking anywhere. The projection and its
# distribution are still shown, labelled GATE_TEXT. mi-1 is built on the sm-1 distribution, so it inherits the gate.
# A stat with no registry entry has passed no gate and is treated the same way.
GATE_VERSION = "vg-1"
GATE_PASSED = _gp_states[1:]                                   # history or forward validated (grade_policy.STATES)
GATE_TEXT = "{LG} model not validated - projection only"
SCOUT_MODELS = ("sm-1", "mi-1")


def scout_models():
    """SCOUT_MODELS, plus nba8-1 only while NBA_STATS8 is on (default off -> SCOUT_MODELS exactly)."""
    from . import capabilities
    return capabilities.nba8_models(SCOUT_MODELS)
_REGISTRY = Path(__file__).resolve().parent / "model" / "artifacts" / "registry.json"
_reg_cache = {}


def _registry():
    if "r" not in _reg_cache:
        try:
            _reg_cache["r"] = json.loads(_REGISTRY.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _reg_cache["r"] = {}
    return _reg_cache["r"]


def gate_state(stat):
    """sm-1's registered validation state for this stat ("unvalidated" when the stat is not registered)."""
    from . import capabilities
    if stat in capabilities.nba_stats8_markets():          # NBA_STATS8: walk-forward-passed nba8-1 stat
        return capabilities.NBA_STATS8_STATE
    v = ((_registry().get("versions") or {}).get("sm-1") or {}).get("validation") or {}
    return v.get(stat, "unvalidated")


# VG_CONTAIN_LEAN (owner decision 2026-10-25): False = a failed-gate market (NFL) shows its LEAN + research GRADE behind
# the cf-2 / N4 / sg-1 rules, labelled NFL_TEXT next to every grade; its edge, confidence and edge ranking stay withheld
# and it is never a slip leg. True = the full vg-1 containment (projection only) everywhere - ONE change turns it back on.
VG_CONTAIN_LEAN = True                  # owner 2026-10-25: NFL letters off again after real book-line check (A pass_yds 1 of 27)
NOT_VALIDATED_TEXT = "{LG} model not validated"
# rg-1 research grade: the letter of sports-gp-1 band() on the UNROUNDED Grader chance of the chosen (lean) side; only for
# a row with a lean (cf-2 / N4), never for a held row (vg-1 when contained, sg-1). Stakes stay 0.
GRADE_VERSION = "rg-1"
GRADE_TAG = "Grader grade"               # ct-1b (owner 2026-11-08): no research / "not validated" text beside released letters


def points_noletter(league, stat):
    """Owner option NBA_POINTS_NOLETTER (default OFF, round2 nba-cal 2026-11-21): NBA points keep their side but show
    "Lean" instead of a letter while no tested points correction exists (walk-forward graded points at the cal-mi
    chance hit 50.5%, 576-565, over 10-28..11-20 - 49.2% train era, 57.6% on 177 holdout-era rows; the NBA_POINTS_BIAS1
    mean-shift candidate failed the walk-forward). Owner-only decision. Off = the current letters, unchanged."""
    import os
    return (league, stat) == ("nba", "points") and os.environ.get("NBA_POINTS_NOLETTER", "0").strip().lower() in (
        "1", "true", "yes", "on")


def research_grade(p_side, league=None, stat=None):
    """sports-gp-1 band (A >= 0.60, B >= 0.5559, C >= 0.5345, else Lean) of the unrounded chosen-side chance. With
    league / stat: the owner option NBA_POINTS_NOLETTER (default OFF) turns an NBA points letter into "Lean"."""
    if p_side is None:
        return None
    g = _band(float(p_side))
    return "Lean" if g != "Lean" and points_noletter(league, stat) else g


def contain_reason(league, stat):
    """The contained-league hold text (GATE_TEXT, the existing wording) when this market's letters are contained, else
    None. THE one source: sports/containment.py (env SPORTS_CONTAIN_<LG>=1 > owner release ct-1b (NBA + NFL since
    2026-11-08) > pc-1 held-out failure > daily A9 5 decision > committed seed > the legacy VG_CONTAIN_LEAN +
    failed-gate rule) - REGISTER A9a 4 / A9b."""
    from . import containment
    if not containment.contained(league, stat):
        return None
    return GATE_TEXT.format(LG=(league or "").upper() or "Grader")


def gate_reason(league, stat):
    """None when the market's Grader model passed its registered gate, else the member text (projection only)."""
    if gate_state(stat) in GATE_PASSED:
        return None
    return GATE_TEXT.format(LG=(league or "").upper() or "Grader")


# sg-1 hard sanity guard (all markets). For ONE quote with a Grader view (own forecast or line read) at line L with
# projected mean mu and its lean (lean_of below), the lean / edge / confidence of that row are suppressed when ANY of:
#   ratio_low   L >= RATIO_MIN_LINE and mu < 0.25 x L    (the projection's opportunity mass collapsed; e.g. 0.1 vs 11.5)
#   ratio_high  L >= RATIO_MIN_LINE and mu > 4 x L
#   l10_contra  the strict L10 history at L (board_view hit_counts: o over, u under, n played games with the stat)
#               has n >= L10_MIN_N and the side OPPOSITE the lean won at least L10_CONTRA_SHARE of them
#               (lean Under with >= 6 of 10 Overs; lean Over with >= 6 of 10 Unders; 3 of 5 when only 5 played)
# Lines below RATIO_MIN_LINE (0.5 / 1.5 counts) are discrete enough that a mean far below the line is legitimate (a
# centre's 0.1 threes at 0.5); the L10 rule still applies to them. Each suppressed row is logged (sanity_log).
#
# sg-2 (2026-11-05, owner: "100% research grades" on NFL props) keeps every sg-1 rule and adds holds for BROKEN inputs
# only - it never lowers a chance and never changes a letter of a row it does not hold:
#   floor       mu <= MU_FLOOR: the projection sits on the model's floor (sports/model/model.py family_pmf clamps the
#               mean at 0.05), i.e. the model had no usable opportunity input (Travis Hunter rec 1.5: mu 0.05, 80%
#               range [0, 0], P(Under) 1.0 shown as an A)
#   certain     the shown OR the raw chance of either side >= CERTAIN_P: a point-mass / degenerate distribution (a
#               100% player-prop chance is not a forecast). cal-mi passes a degenerate raw chance straight through,
#               so both are checked
#   thin        the player has fewer than THIN_MIN played games with this stat (the bv-1 L10 window's n)
#   stale       his newest played game with this stat is more than STALE_DAYS before now (a whole season missed)
#   small_low   L < RATIO_MIN_LINE and mu < 0.25 x L while the player cleared this exact line in at least
#               SMALL_OVER_SHARE of his last-10 games (n >= L10_MIN_N): the collapse is not his real role. A centre's
#               0.1 threes at 0.5 with 1 three-game in 10 stays graded (the reason sg-1 skipped small lines)
# The rules that need history (thin, stale, small_low, l10_contra) only run when the history was read (l10 / view
# given); a snapshot built without history keeps the sg-1 behaviour.
SANITY_VERSION = "sg-2"
RATIO_LOW, RATIO_HIGH, RATIO_MIN_LINE = 0.25, 4.0, 2.0
L10_MIN_N, L10_CONTRA_SHARE = 5, 0.6
MU_FLOOR = 0.05
CERTAIN_P = 0.999
THIN_MIN = 3
STALE_DAYS = 365
SMALL_OVER_SHARE = 0.3
SANITY_TEXT = {"ratio_low": "Held: projection is under 25% of the line",
               "ratio_high": "Held: projection is over 4x the line",
               "l10_contra": "Held: last-10 results contradict the lean",
               "floor": "Held: projection is at the model's floor (no usable inputs)",
               "certain": "Held: the forecast puts 100% on one side (degenerate distribution)",
               "thin": f"Held: fewer than {THIN_MIN} games with this stat",
               "stale": "Held: no game with this stat in the last year",
               "small_low": "Held: projection is under 25% of a line the player recently cleared"}


def lean_of(po, pu, mu, line):
    """THE lean rule (= web/sports/table.js leanOf): Over when P(Over) > 50% and the mean is above the line (Under
    mirrored), else None."""
    if po is None or pu is None:
        return None
    if po > 0.5 and (mu is None or mu > line):
        return "over"
    if pu > 0.5 and (mu is None or mu < line):
        return "under"
    return None


def _days_between(a, b):
    """Whole days from ISO time a to ISO time b, or None when either is missing / unreadable."""
    from datetime import datetime, timezone

    def p(s):
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    try:
        return (p(b) - p(a)).total_seconds() / 86400.0
    except (TypeError, ValueError):
        return None


def sanity_check(mu, line, lean, l10=None, chances=(), last_at=None, now=None, played=None):
    """-> None or a reason code (SANITY_TEXT). l10 = [over, under, push, n] strict counts at this line, or None (no
    history read). chances = every chance shown or computed for this quote (raw and displayed, either side); played =
    the player's played games with this stat (bv-1 view "played"); last_at = his newest one (bv-1 view "to10"), now =
    the snapshot time (both ISO). None = not known: that rule does not run."""
    line = float(line)
    if mu is not None and line >= RATIO_MIN_LINE:            # sg-1 ratio rules first (their codes are unchanged)
        if mu < RATIO_LOW * line:
            return "ratio_low"
        if mu > RATIO_HIGH * line:
            return "ratio_high"
    if mu is not None and mu <= MU_FLOOR + 1e-9:
        return "floor"
    if any(c is not None and c >= CERTAIN_P - 1e-12 for c in chances):
        return "certain"
    if (played is not None and played < THIN_MIN) or (l10 is not None and l10[3] < THIN_MIN):
        return "thin"
    if last_at and now:
        gap = _days_between(last_at, now)
        if gap is not None and gap > STALE_DAYS:
            return "stale"
    if mu is not None and line < RATIO_MIN_LINE and mu < RATIO_LOW * line and l10 and l10[3] >= L10_MIN_N \
            and l10[0] >= SMALL_OVER_SHARE * l10[3] - 1e-9:
        return "small_low"
    if lean and l10 and l10[3] >= L10_MIN_N:
        opp = l10[0] if lean == "under" else l10[1]
        if opp >= L10_CONTRA_SHARE * l10[3] - 1e-9:
            return "l10_contra"
    return None


def played_values(games, stat):
    """games newest first -> [(value, season, start_utc)] of played games with a value for this stat."""
    out = []
    for g in games or ():
        if g.get("participation") != "played":
            continue
        v = (g.get("values") or {}).get(stat)
        if v is None:
            continue
        out.append((float(v), g.get("season"), g.get("start_utc")))
    return out


# di-1 (audit 2026-11-05 S3) was REMOVED on 2026-11-06 (audit follow-up): the fake 100% rows it targeted were quarter /
# half lines, already left off by their scope (S1/S2), while the median rule hid real full-game lines (Tank Dell rec_yds
# 15.5 with FanDuel 15.5, PrizePicks goblins) that stayed forecast and in the slip pool. No line is hidden by recent
# output any more.


def hit_counts(values, line, n):
    """Strict counts over the first n values -> [over, under, push, n_used]."""
    w = values[:n]
    o = sum(1 for v in w if v > line)
    u = sum(1 for v in w if v < line)
    return [o, u, len(w) - o - u, len(w)]


def _sd(xs):
    if len(xs) < 2:
        return None
    mu = sum(xs) / len(xs)
    return round(math.sqrt(sum((x - mu) ** 2 for x in xs) / (len(xs) - 1)), 3)


def row_summary(stat, lines, games):
    """One board market (player + stat) -> its summary at every given line."""
    pv = played_values(games, stat)
    vals = [x[0] for x in pv]
    w10 = pv[:10]
    out = {"lines": {}, "lines20": {}, "played": len(pv), "seasons10": sorted({x[1] for x in w10 if x[1] is not None}),
           "from10": w10[-1][2] if w10 else None, "to10": w10[0][2] if w10 else None, "sd10": _sd(vals[:10])}
    for ln in sorted({float(x) for x in lines if x is not None}):
        out["lines"][line_key(ln)] = hit_counts(vals, ln, 10) + hit_counts(vals, ln, 5)
        # Additive field: existing consumers keep the eight-value L10/L5 contract.
        # Compute once in the snapshot job, never one player fetch per member row.
        out["lines20"][line_key(ln)] = hit_counts(vals, ln, 20)
    return out


def h2h_season_lines(stat, lines, games, opp_id, h2h_limit=10):
    """SCOUT_BOARD_H2H (display only): counts at every given line over the newest h2h_limit played games against this exact
    opponent team id, and over the season of the newest played game. -> {"linesH2h", "linesSeason", "season"}."""
    played = [g for g in games or () if g.get("participation") == "played" and (g.get("values") or {}).get(stat) is not None]
    season = played[0].get("season") if played else None
    vs = [float(g["values"][stat]) for g in played if opp_id and ((g.get("opponent") or {}).get("team_id") == opp_id)][:h2h_limit]
    ss = [float(g["values"][stat]) for g in played if season is not None and g.get("season") == season]
    out = {"linesH2h": {}, "linesSeason": {}, "season": season}
    for ln in sorted({float(x) for x in lines if x is not None}):
        out["linesH2h"][line_key(ln)] = hit_counts(vs, ln, len(vs))
        out["linesSeason"][line_key(ln)] = hit_counts(ss, ln, len(ss))
    return out


def line_key(ln):
    """18.5 -> "18.5", 4.0 -> "4" (same text as stats.js line())."""
    ln = float(ln)
    return str(int(round(ln))) if abs(ln - round(ln)) < 1e-9 else str(round(ln, 1))


def player_rows(rows, games, opp_ids=None):
    """Board rows of ONE player (snapshots markets_rows values) + his games -> {market key: summary}.
    opp_ids {market key: tonight's opponent team id} adds the H2H and Season counts at every line (h2h_season_lines, display
    only; audit 2026-11-05 B5: the member board's NBA / NFL H2H and SZN cells were empty because only the sheets path had them)."""
    out = {}
    for r in rows:
        scope = r.get('scope', 'full_game')
        history = games if scope == 'full_game' else [
            dict(g, values=g['period_values'][scope], participation='played')
            for g in games if (g.get('period_values') or {}).get(scope)]
        if scope != 'full_game' and not history:
            continue
        lines = [q.get("line") for q in r.get("quotes", []) + r.get("kalshi", [])]
        out[r["key"]] = row_summary(r["stat"], lines, history)
        if opp_ids is not None:
            out[r["key"]].update(h2h_season_lines(r["stat"], lines, history, opp_ids.get(r["key"])))
    return out


class StreamWriter:
    """Writes board_view.json row by row (no in-memory copy of all rows): tmp file in the target folder, then an atomic
    os.replace on close(); abort() (or garbage collection before close) removes the tmp file. Memory = one player's rows at a time."""

    def __init__(self, path, meta):
        import json as _json
        import os as _os
        import tempfile as _tf
        self._json, self._os, self.path = _json, _os, path
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, self.tmp = _tf.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=".json")
        self.f = _os.fdopen(fd, "w", encoding="utf-8")
        head = _json.dumps(meta, separators=(",", ":"), default=str, allow_nan=False)
        self.f.write(head[:-1] + ("," if len(meta) else "") + '"rows":{')
        self.n, self.done = 0, False

    def add(self, rows):
        for k, v in rows.items():
            self.f.write(("," if self.n else "") + self._json.dumps(k) + ":" +
                         self._json.dumps(v, separators=(",", ":"), allow_nan=False))
            self.n += 1

    def close(self):
        self.f.write("}}")
        self.f.close()
        size = self._os.path.getsize(self.tmp)
        self._os.replace(self.tmp, self.path)
        self.done = True
        return size

    def __del__(self):                                   # a failed build never leaves its tmp file behind
        if not getattr(self, "done", True):
            self.abort()

    def abort(self):
        self.done = True
        try:
            self.f.close()
            self._os.unlink(self.tmp)
        except OSError:
            pass


# ------------------------------------------------------------------------------------------- cf-2 row signal (N3/N4)
# THE board row signal, computed server-side in the snapshot (sports/snapshots.guard_row) so every surface renders the
# same numbers: web/sports/table.js propRow reads q.x (ln lean, e edge, c / cw confidence, s edge sort key, b hold).
#   Grader chance  the quote's sm-1 / mi-1 view at its line (own forecast or line read) - snapshots.scout_view
#   market chance market_view mv-1 at THIS offer (mk.at[record]) or the headline when it is at the same line
#   lean          lean_of (chance > 50% AND the mean on the same side of the line) AND, when a market chance exists,
#                 a POSITIVE edge for that side (owner re-audit N4: never a lean the market prices higher); else none
#                 (mb-1, SPORTS_MARKET_GRADE on: a pick'em standard quote with a market chance is graded by
#                 market_grade instead - no N4 there; see the mb-1 block below)
#   edge          100 x (Grader chance - market chance) of the lean side, probability points (not expected value)
#   gap           |Grader Over - market Over| in points; flag at >= GAP_PTS
#   confidence cf-2 = cf-1 (1 + steps: P(lean) >= 55%, >= 60%, edge >= 3, edge >= 6; caps: edge < 0 -> 2, thin L10
#                 (< 10 games) -> 2, wide 80% range (> 1.5x the line) -> 3, gap >= 10 -> 3) PLUS (N3):
#                 market estimate from ONE source -> max 2; |gap| > 15 pts -> max 2. The time-dependent stale-input
#                 cap (forecast > 24 h, line not re-confirmed in 15 min) is applied by the page at render time.
#   edge sort key s = edge for a row whose market estimate has >= 2 sources and |gap| <= 15; edge - SORT_PENALTY
#                 otherwise, so a single-source / large-gap row never ranks above a multi-source row (edges are
#                 within +-100). Held rows (vg-1 / sg-1) and rows without an edge have no key (listed last).
CONF_VERSION = "cf-2"
GAP_PTS, GAP_CAP_PTS, THIN_N, WIDE_REL, SORT_PENALTY = 10.0, 15.0, 10, 1.5, 200.0


def market_at(mk, record_id, line):
    """= table.js marketAt: the market chance at this offer's line, or None."""
    if not mk:
        return None
    at = mk.get("at") or {}
    if record_id in at:
        c = at[record_id]
    elif mk.get("c") and mk.get("l") is not None and float(mk["l"]) == float(line):
        c = mk["c"]
    else:
        c = None
    if c and (c.get("n") or 0) > 0 and c.get("po") is not None and c.get("pu") is not None:
        return c
    return None


def signal(po, pu, mu, line, mkc, l10=None, iv=None):
    """One quote's row signal -> {"ln", "pl", "e", "g", "c", "cw", "s", "n", "v"} (see above)."""
    line = float(line)
    lean = lean_of(po, pu, mu, line)
    edge = gap = None
    if mkc:
        gap = 100.0 * (po - mkc["po"])
        if lean:
            edge = 100.0 * ((po if lean == "over" else pu) - (mkc["po"] if lean == "over" else mkc["pu"]))
            if edge <= 0:                                   # N4: the market prices this side at least as high
                lean, edge = None, None
    out = {"ln": lean, "v": CONF_VERSION, "n": (mkc or {}).get("n") or 0}
    if gap is not None:
        out["g"] = round(gap, 2)
    if not lean:
        out.update(c=1, cw=["No lean"])
        return out
    pl = po if lean == "over" else pu
    out["pl"] = round(pl, 4)
    s, why = 1, []
    if pl >= 0.55 - 1e-12:
        s += 1
        why.append("Grader chance >= 55%")
    if pl >= 0.60 - 1e-12:
        s += 1
        why.append("Grader chance >= 60%")
    if edge is not None and edge >= 3 - 1e-9:
        s += 1
        why.append("edge >= 3 pts")
    if edge is not None and edge >= 6 - 1e-9:
        s += 1
        why.append("edge >= 6 pts")
    if edge is None:
        why.append("no market chance at this line")

    def cap(n, txt):
        nonlocal s
        s = min(s, n)
        why.append(f"{txt} (max {n})")
    if not l10 or l10[3] < THIN_N:
        cap(2, "thin history")
    if iv and iv[0] is not None and iv[1] is not None and (iv[1] - iv[0]) > WIDE_REL * max(abs(line), 1):
        cap(3, "wide distribution")
    if gap is not None and abs(gap) >= GAP_PTS - 1e-9:
        cap(3, "model vs market gap")
    single = mkc is not None and (mkc.get("n") or 0) < 2
    big = gap is not None and abs(gap) > GAP_CAP_PTS + 1e-9
    if single:
        cap(2, "market estimate from one source")
    if big:
        cap(2, "model vs market gap over 15 pts")
    out.update(c=s, cw=why)
    if edge is not None:
        out["e"] = round(edge, 3)
        out["s"] = round(edge - (SORT_PENALTY if (single or big) else 0.0), 3)
    return out


# ---------------------------------------------------------------------------------- cap-3 near-even price rule
# cap-3 (owner 2026-11-08, hub NBA board sorted by Grader chance full of "Under 98.4% A" rows on Polymarket ladder rungs:
# "fix this these are only A's cause they're probbaly -1000 odd props"). On a line whose payout follows the price
# (every sportsbook - FanDuel, BetRivers, DraftKings, oddsapi:<book> - and every exchange / prediction market -
# Polymarket, Kalshi) a Grader side and letter are given only when the line is priced near even: the market's no-vig
# chance of Grader's side must be <= MAX_SIDE_MARKET. A very likely side priced like -1000 is a high Grader chance by
# construction, not an A. Fixed-payout pick'em apps (PICKEM_PLATFORMS) pay the same whatever the side's chance and are
# never affected. Market chance, in order:
#   1. the offer's own two prices: a book's two decimal prices de-vigged (1/o) / (1/o + 1/u); an exchange's YES
#      midpoint (bid + ask) / 2 when both exist AND ask - bid <= EXCHANGE_MAX_SPREAD (0.05, the registered market rule
#      sports/model/market.py MAX_SPREAD). An empty ladder rung (bid 0.01 / ask 0.97) reads ~49% from its midpoint but
#      says nothing about the price, so a wider spread is not an own price: the rule falls through to 2.
#   2. else the quote's market chance (market_at: mv-1 at this offer's line, the board's market_chance)
#   3. neither: no price to judge -> held as well
# A held line keeps its projection and P(Over) / P(Under); it has no side, no letter, no edge and no stake. The hold is
# decided here, once, so snapshots, sheets, compare, the slip pool, the classic board and the hub all agree.
CAP_VERSION = "cap-3"
MAX_SIDE_MARKET = 0.65
CAP_TEXT = "Grader grades lines priced near even."
PICKEM_PLATFORMS = ("prizepicks", "underdog")
EXCHANGE_MAX_SPREAD = 0.05                             # = sports/model/market.py MAX_SPREAD (test_cap3_long_odds keeps them equal)


def is_pickem(platform):
    return str(platform or "").split(":", 1)[0] in PICKEM_PLATFORMS


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _mid(bid, ask):
    """An exchange's YES midpoint when both sides are quoted and the spread is at most EXCHANGE_MAX_SPREAD, else None."""
    if not (_num(bid) and _num(ask) and 0 < bid <= ask < 1) or round(ask - bid, 4) > EXCHANGE_MAX_SPREAD + 1e-9:
        return None
    return (bid + ask) / 2.0


def own_chance(q):
    """P(Over) from the offer's OWN two prices, or None. q = a snapshot quote (its "sides" list) or a compact quote (sheet /
    board: "d" = the book's decimal [over, under] when offered, "k" = the exchange's YES [bid, ask]). An exchange quote
    wider than EXCHANGE_MAX_SPREAD has no own price (None): the caller then judges by the market chance, or holds."""
    if not q:
        return None
    if q.get("sides") is not None:
        sd = {s.get("side"): s for s in q.get("sides") or ()}
        o, u = sd.get("over") or {}, sd.get("under") or {}
        if o.get("price_format") == "exchange_yes_no":
            return _mid(o.get("bid"), o.get("ask"))
        dec = [s.get("price") if s.get("offered") and s.get("price_format") == "decimal" else None for s in (o, u)]
    else:
        k = q.get("k")
        if k and len(k) == 2:
            return _mid(*k)
        dec = list(q.get("d") or (None, None))
        oo = q.get("o") or (1, 1)
        dec = [dec[i] if i < len(dec) and (oo[i] if i < len(oo) else 1) else None for i in (0, 1)]
    a, b = dec[0], dec[1]
    if not (_num(a) and _num(b) and a > 1 and b > 1):
        return None
    io, iu = 1.0 / a, 1.0 / b
    return io / (io + iu)


def side_market_chance(lean, own_po=None, mkc=None):
    """The market's chance of Grader's side: own prices first, else the quote's market chance, else None."""
    if _num(own_po):
        return own_po if lean == "over" else 1.0 - own_po
    if mkc and _num(mkc.get("po")) and _num(mkc.get("pu")):
        return mkc["po"] if lean == "over" else mkc["pu"]
    return None


def price_cap(platform, lean, own_po=None, mkc=None):
    """cap-3 -> the hold {"b": "cap", "t": CAP_TEXT, "v": CAP_VERSION} or None. Only a quote with a side can be held;
    a pick'em quote (or one with no platform named) never is."""
    if not lean or not platform or is_pickem(platform):
        return None
    m = side_market_chance(lean, own_po, mkc)
    if m is not None and m <= MAX_SIDE_MARKET + 1e-12:
        return None
    return {"b": "cap", "t": CAP_TEXT, "v": CAP_VERSION}


# ------------------------------------------------------------------------------------- mb-1 market-side grade
# mb-1 (owner 2026-12-02, SPORTS_MARKET_GRADE, default OFF). On a fixed-payout pick'em quote (PrizePicks standard,
# Underdog balanced, both sides listed, not promotional) whose book consensus chance at THIS line exists (market_at:
# mv-1, n >= 1), the row's side is the market's favoured side (po >= pu -> Over), its shown chance is the market's no-vig
# chance of that side and its letter is the sports-gp-1 band of that chance (research_grade, so NBA_POINTS_NOLETTER
# still applies). EXPERIMENTAL, switch OFF, every mb-1 letter 0U (Codex decision 2026-12-02): this is not a replacement
# of live grading. Evidence is LIMITED and RETROSPECTIVE, timing-unverified (cs2_scout_ops/logs/mb1_1202/controlled/
# REPORT.md + REFUTE.md, recheck_nba.md): on the same 4,404 NBA PP/UD lines (Nov 10-28) the market side was not shown to
# beat the live rule (lettered hit +2.1 pts, 95% CI -1.7..+5.3; no gain at equal pick counts); its chances had the best
# log loss (0.689 vs the model's 0.701). The book's own line is not saved (mc-1 shifts a book's nearest line with
# at_target), market_age_s is 0 by construction, and no population here is a walk-forward test.
# Probability semantics: a consensus market view (sports/model/market.consensus via market_view) is UNCONDITIONAL
# (po + pu + pp = 1, pp = push at a whole line). A two-way view without pp (po + pu = 1) is CONDITIONAL on a decisive
# result; mb-1 converts it with p_push from the model at that line (half lines push 0) and refuses a whole line whose
# push chance is unknown. Only rounding error is normalised (|sum - 1| <= MB_SUM_TOL); anything else is rejected. A
# display-only stale view (market_view "why": no book passed the 15-minute rule) is never graded.
#   - our model's side (lean_of on the shown chance, else the side with the higher shown chance) disagreeing with the
#     market side caps the letter at C (Lean stays Lean); a model the sg-2 sanity rules hold is not read (no cap, no
#     model estimate) - those holds say the model inputs are broken, not the price
#   - N4, cap-3 and sg-2 do not hold an mb-1 row; containment (the owner's kill switch), av-1 and os-2 still do
#   - stake: MB_STAKED is empty, so every mb-1 letter shows at 0U (x["mz"] = 1) on every surface until forward
#     evidence supports a stake (Codex decision 2026-12-02); live model stakes are untouched with the switch off
#   - x keeps v = cf-2 (every surface renders cf-2 signals); mb = "mb-1", pm = market chance of the side, mn = market
#     sources, mo / ms = the model's chance of the market side / the model's side (None when there is no usable model),
#     mx = 1 when the disagreement cap lowered the letter
# Rows without a market chance at the line, books / exchanges and every other variant: unchanged.
MB_VERSION = "mb-1"
MB_ENV = "SPORTS_MARKET_GRADE"
MB_LEAGUES = ("nba", "nfl")
MB_VARIANTS = {"prizepicks": ("standard",), "underdog": ("balanced",)}
MB_STAKED = {}                       # every mb-1 letter 0U (experimental; no tested population - Codex decision 2026-12-02)
MB_CAP = "C"
MB_SUM_TOL = 0.02                    # |po + pu (+ pp) - 1| up to this is rounding and is normalised; more is rejected


def market_grade_on(league):
    """SPORTS_MARKET_GRADE: unset / 0 / anything unknown = OFF; 1 / true / yes / on = NBA and NFL; a comma list of
    leagues (e.g. "nba") = those leagues only. Read per call (no deploy to switch)."""
    import os
    v = os.environ.get(MB_ENV, "").strip().lower()
    if not v:
        return False
    if v in ("1", "true", "yes", "on"):
        return league in MB_LEAGUES
    return league in MB_LEAGUES and league in {x.strip() for x in v.split(",")}


def mb_eligible(platform, variant, offered, promotional=False):
    """A fixed-payout two-sided standard pick'em quote: PrizePicks standard / Underdog balanced, both sides listed."""
    base = str(platform or "").split(":", 1)[0]
    return (not promotional and variant in MB_VARIANTS.get(base, ()) and
            {"over", "under"} <= set(offered or ()))


def mb_staked(league, stat):
    return stat in MB_STAKED.get(league, ())


def market_unconditional(mkc, line=None, model_pp=None):
    """The market view's UNCONDITIONAL (p_over, p_under, p_push), or None when it is not usable for a grade.
    - display-only stale views (a "why" text) and views with no source are never used
    - po / pu / pp must be finite and in [0, 1]; pp < 1
    - with pp: po + pu + pp must be 1 within MB_SUM_TOL (rounding only), then normalised
    - without pp: po + pu is a CONDITIONAL two-way chance (sum 1 within MB_SUM_TOL); a half line pushes 0, a whole line
      takes model_pp (the model's push chance at that line) and is refused when that is unknown
    Never 1 - p on a chance that includes a non-zero push."""
    if not mkc or mkc.get("why") or not (isinstance(mkc.get("n"), (int, float)) and mkc["n"] >= 1):
        return None
    po, pu, pp = mkc.get("po"), mkc.get("pu"), mkc.get("pp")
    if not (_num(po) and _num(pu)) or not (0.0 <= po <= 1.0 and 0.0 <= pu <= 1.0):
        return None
    if pp is not None:
        if not _num(pp) or not 0.0 <= pp < 1.0:
            return None
        s = po + pu + pp
        if abs(s - 1.0) > MB_SUM_TOL:
            return None
        return po / s, pu / s, pp / s
    s = po + pu
    if s <= 0 or abs(s - 1.0) > MB_SUM_TOL:
        return None
    co, cu = po / s, pu / s                              # conditional on a decisive result
    half = _num(line) and abs(float(line) % 1.0 - 0.5) < 1e-9
    if half:
        return co, cu, 0.0
    if not (_num(model_pp) and 0.0 <= model_pp < 1.0):
        return None                                      # whole (or unknown) line, push chance unknown: unsupported
    return co * (1.0 - model_pp), cu * (1.0 - model_pp), float(model_pp)


def market_grade(league, stat, mkc, po=None, pu=None, mu=None, line=None, model_pp=None):
    """The mb-1 x for one quote from its market chance mkc (market_at) and the model's shown chance (po, pu, mu) or
    None (no model / a model the sanity rules hold). -> x dict, or None when mkc is not a usable market chance
    (market_unconditional). x["pl"] / x["pm"] = the UNCONDITIONAL chance of the side, x["pp"] = the push chance used,
    so a consumer rebuilds the other side as 1 - pl - pp (never 1 - pl)."""
    u = market_unconditional(mkc, line, model_pp)
    if u is None:
        return None
    mo_, mu_, mp_ = u
    if abs(mo_ - mu_) < 1e-12:
        return None                                      # an even market has no side
    side = "over" if mo_ > mu_ else "under"
    pm = float(mo_ if side == "over" else mu_)
    ms = mo = None
    if _num(po) and _num(pu):
        ms = lean_of(po, pu, mu, float(line)) if line is not None else None
        if ms is None and po != pu:
            ms = "over" if po > pu else "under"
        mo = round(float(po if side == "over" else pu), 4)
    gr = research_grade(pm, league, stat)
    x = {"ln": side, "pl": round(pm, 4), "v": CONF_VERSION, "n": mkc.get("n") or 0, "c": None, "cw": [],
         "gr": gr, "gp": GRADE_POLICY, "mb": MB_VERSION, "pm": round(pm, 4), "pp": round(mp_, 4),
         "mn": mkc.get("n") or 0, "mo": mo, "ms": ms}
    if ms is not None and ms != side and gr in ("A", "B"):
        x["gr"], x["mx"] = MB_CAP, 1
    if not mb_staked(league, stat):
        x["mz"] = 1
    return x


def mb_x(league, stat, platform, variant, offered, mkc, prior, po=None, pu=None, mu=None, line=None,
         promotional=False, model_held=False, model_pp=None):
    """mb-1 for one quote, or None (flag off, not eligible, no usable market chance at this line, or containment).
    Containment (sports/containment.contained: the owner's SPORTS_CONTAIN_<LG>=1 kill switch, pc-1, legacy gate) holds
    EVERY mb-1 row whether or not the quote had a model view (prior may be None on the no-forecast path).
    prior = the quote's x from quote_x (unused for containment since the fix; kept for callers); model_held = the sg-2
    sanity rules held the model (its chances are not read); model_pp = the model's push chance at this line."""
    if not market_grade_on(league) or not mb_eligible(platform, variant, offered, promotional):
        return None
    if contain_reason(league, stat):
        return None
    if model_held:
        po = pu = mu = None
    return market_grade(league, stat, mkc, po, pu, mu, line, model_pp)


# ------------------------------------------------------------------------------- cal-mi-1 (REGISTER A8) displayed chance
CAL_MODELS = ("sm-1",)                                 # mi-1 already uses the market; market-only views never change


def calibrated(league, stat, po, pu, pp, model, mkc):
    """THE displayed Grader chance at one quote. pc-1 (sports/model/chance_cal.py, owner decision 2026-11-05) first:
    every NBA / NFL sm-1 view (own forecast or line read) prints its chronologically fitted, held-out-tested calibrated
    chance; it supersedes cal-mi-1 for display while on. SPORTS_CHANCE_CAL=0 (or no valid pc-1 parameters) -> the
    previous rule: cal-mi-1 (sports/model/cal.py adjust) with the mv-1 market chance at that quote, then for NBA
    assists only ac-2 (sports/model/ac2.py, NBA_ASSISTS_CAL2), or None (raw chance shown). Every surface (board, cards, compare, sheets, slips, tracked picks, EV) reads the quote's `ca`
    written from this; the raw chance stays in the immutable forecast record and in ca["raw"]."""
    if model not in CAL_MODELS or po is None or pu is None:
        return None
    try:
        from .model import chance_cal
        ca = chance_cal.adjust(league, stat, po, pu, pp)
        if ca:
            return ca
    except Exception:                                   # noqa: BLE001 - a calibration error never breaks a snapshot
        pass
    try:
        from .model import cal
        ca = cal.adjust(league, stat, po, pu, pp, mkc)
        if ca:
            return ca
    except Exception:                                   # noqa: BLE001 - a calibration error never breaks a snapshot
        pass
    try:                                                # ac-2 (NBA_ASSISTS_CAL2, default OFF): NBA assists only, while
        from .model import ac2                          # cal-mi-1 is OFF for it (cal-mi wins whenever it passes)
        return ac2.adjust(league, stat, po, pu, pp)
    except Exception:                                   # noqa: BLE001 - a calibration error never breaks a snapshot
        return None


def quote_x(league, stat, po, pu, mu, line, mkc, l10=None, iv=None, raw=None, view=None, now=None, platform=None,
            own_po=None):
    """The q.x a snapshot / sheet quote carries: a hold {"b", "t", "v"} (vg-1 gate, then sg-2 sanity, then cap-3 near-even
    price), else the cf-2 signal. raw = the uncalibrated (po, pu) when cal-mi changed the shown chance; view = the bv-1
    row summary (its "to10" dates the newest game with the stat); now = snapshot time; platform = the quote's platform and
    own_po = P(Over) from its own two prices (own_chance) for cap-3. -> (x, sanity code or None; cap-3 is not a sanity
    code)."""
    held = contain_reason(league, stat)                # A9a 4: the one containment source, both leagues
    if held:
        return {"b": "gate", "t": held, "v": GATE_VERSION}, None
    gate = gate_reason(league, stat)
    sig = signal(po, pu, mu, line, mkc, l10, iv)
    # the L10 rule reads the lean the row actually carries (after N4): a row the market already priced away has no
    # lean, so it is never "held: last-10 results contradict the lean" - the ratio rules apply either way
    code = sanity_check(mu, line, sig.get("ln"), l10, chances=(po, pu) + tuple(raw or ()),
                        last_at=(view or {}).get("to10"), now=now, played=(view or {}).get("played"))
    if code:
        return {"b": code, "t": SANITY_TEXT[code], "v": SANITY_VERSION}, code
    cap = price_cap(platform, sig.get("ln"), own_po, mkc)
    if cap:                                            # cap-3: a long-odds book / exchange line gets no side or letter
        return cap, None
    if sig.get("ln"):                                  # rg-1: grade from the UNROUNDED lean-side chance
        sig["gr"] = research_grade(po if sig["ln"] == "over" else pu, league, stat)
        sig["gp"] = GRADE_POLICY
    if gate:                                           # failed-gate market, letters released: lean + grade only
        for k in ("e", "s", "g"):                      # (A9 5: edges, confidence and rank stay withheld); the
            sig.pop(k, None)                           # "model not validated" wording shows only while contained
        sig["c"], sig["cw"] = None, []
    return sig, None
