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
               "small_low": "Held: projection is under 25% of a line the player recently cleared",
               "role_low": "Held: the line is more than double the projection",
               "role_high": "Held: the projection is more than double the line"}

# rg-1203 role-change guard (owner 2026-12-03, "fix ... asap" after 99.6% Unders on backup QBs). A history-based
# projection cannot see a role change the books have priced in (a backup QB named the starter, a promoted rookie, a
# demoted RB): Mason Rudolph pass_yds 164.5 vs proj 60.6, rush_att 2.5 vs 0.67 at 99.6%. On the live NFL board of
# 2026-12-03 every row with a chance >= ROLE_P and a projection under half / over double the line (78 rows, 13 players)
# was such a case, and the books priced the Grader side at a median 51%. Such a row is held (no side, letter, stake or
# leg), like the other sanity rules. Lines under ROLE_MIN_LINE (0.5 counts: a TD, a three) are left to the sg-1 rules.
# SPORTS_ROLE_GUARD=0 rolls it back (read per call). A tested role-aware projection replaces this guard.
ROLE_P, ROLE_LOW, ROLE_HIGH, ROLE_MIN_LINE = 0.85, 0.5, 2.0, 1.0
ROLE_VERSION = "rg-1203"                     # a role hold's x["v"] (sanity holds keep SANITY_VERSION)


def role_guard_on():
    import os
    return os.environ.get("SPORTS_ROLE_GUARD", "1").strip().lower() not in ("0", "false", "off", "no")


def role_check(mu, line, chances=()):
    """rg-1203 -> "role_low" / "role_high" / None: an extreme chance on a line far from the player's own projection."""
    if mu is None or line is None or not role_guard_on():
        return None
    line = float(line)
    if line < ROLE_MIN_LINE:
        return None
    top = max((c for c in chances if isinstance(c, (int, float)) and not isinstance(c, bool)), default=None)
    if top is None or top < ROLE_P - 1e-12:
        return None
    if mu < ROLE_LOW * line:
        return "role_low"
    if mu > ROLE_HIGH * line:
        return "role_high"
    return None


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


def sanity_check(mu, line, lean, l10=None, chances=(), last_at=None, now=None, played=None, role=True):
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
    code = role_check(mu, line, chances) if role else None     # role=False: gradecheck's history (not shown then)
    if code:
        return code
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

# n4s-1 + push conditioning (Codex decision 2026-12-03 item 1, NBA only; version via ADDED x fields - CONF_VERSION stays
# "cf-2" because web/sports/table.js and workspace_sports.py key on it).
# PUSH CONDITIONING (PUSH_COND_LEAGUES). A pick'em / book bet at a WHOLE line refunds a push, so the side's chance that
# decides a lean is P(side | no push). Convention = mb-1 market_unconditional (branch claude/mb1-served-basis-1202): the
# model's shown chance is UNCONDITIONAL (po + pu + pp = 1, pp = model_pp, the model's push chance at this line); its
# conditional chance is po / (1 - pp). The market consensus mkc is unconditional (it carries pp) or a two-way view
# without pp (already conditional); both read conditionally as po / (po + pu) (= po / (1 - pp) up to 4-dp rounding).
# Applied ONLY when the league is listed AND model_pp > 0 (a half line pushes 0: byte-identical to before), and then
# to model AND market together - never a mixed basis. Lean, rg-1 letter, edge, gap and the cf-2 55% / 60% steps read
# the conditional chances; x["pl"] stays the UNCONDITIONAL shown chance of the side (what every card prints - never
# inflated) and x["pp"] names the push chance used, so 1 - pl - pp rebuilds the other side.
# N4 SPLIT (N4_SPLIT_LEAGUES). Main's N4 removed the lean of an offered model side whose edge vs the market is <= 0.
# Split: such a row KEEPS its lean (x["ln"]); x["pe"] = False (positive edge: no), x["n4"] = N4_SPLIT_VERSION; its
# grade is "Lean" (never a letter), its confidence is capped at 2, its sort key ranks it below every positive-edge row
# (N4_SORT_PENALTY), and every stake surface gives it 0U and no slip leg (workspace_sports / grade_rules marks /
# slip pools). A positive-edge row gets x["pe"] = True, x["n4"] = N4_SPLIT_VERSION and is otherwise unchanged.
N4_SPLIT_VERSION = "n4s-1"
N4_SPLIT_LEAGUES = frozenset({"nba"})
PUSH_COND_LEAGUES = frozenset({"nba"})
N4_SORT_PENALTY = 2 * SORT_PENALTY                     # below a single-source / big-gap positive row (edge - 200)
N4_STAKE_TEXT = "No stake: the market prices this side at least as high."
# DISPLAY BASIS pb-2 (Codex decision 2026-12-03 A): ONE explicit probability basis per row, carried as x["pbasis"] on
# every cf-2 signal of a PUSH_COND league: "excl_push" when push conditioning applied (NBA whole line, model_pp > 0) -
# every surface then prints the CONDITIONAL chance labelled CHANCE_EXCL_LABEL with the push chance beside it - else
# "incl_push" (the chance as given; a half line pushes 0 so the two bases are equal). Other leagues carry no pbasis and
# read "incl_push" (NFL: no push conditioning; its x stays byte-identical to #109). Raw numbers persist with it:
#   x["pl"]  = raw P(win) of the lean side (UNCONDITIONAL, unchanged meaning: feature_best / sorts read it)
#   x["plo"] = raw P(loss) of the lean side, x["pp"] = raw P(push)      (excl_push rows; pl + plo + pp = 1 up to rounding)
#   x["pd"]  = the DISPLAYED lean-side chance on x["pbasis"] (excl_push rows; = pl / (1 - pp)); absent = pl
# The letter, the lean and the cf-2 steps read the displayed basis, so a letter never sits beside a sub-50 chance. EV,
# payout and break-even code keeps reading the raw unconditional chance with its platform push rule (gradecore/parity
# no_push(p_side, p_push), the hub's break-even gap) - never pd.
# pb-1 (review 2026-12-03 finding 2; kept by Codex decision A: "the display correction alone does not authorize stakes"):
# a push-conditioned row whose side or rg-1 letter exists ONLY on the no-push basis (the unconditional chance gives
# another side or letter) is shown as a Lean (gr0 keeps the band letter for audit, mw the tooltip). pb-1 LIMIT
# (main-session decision 2026-12-03, push_basis_stake): x["pb"] = True - 0U on every surface, never an Auto-build /
# slip-pool leg, pending separately validated entry eligibility - ONLY when the stake depends on the no-push basis (main's
# raw rule gives no side / another side / a hold / an A-C letter); a quote that is a Lean on the same side on both bases
# keeps main's stake and stake text. No quote gains a stake over main.
PB_STAKE_TEXT = "No stake: this side's grade holds only when pushes are excluded."
PB_WHY = "Shown as Lean: this grade holds only when pushes are excluded"
PBASIS_EXCL, PBASIS_INCL = "excl_push", "incl_push"
PBASIS_VERSION, PB_VERSION = "pb-2", "pb-1"
CHANCE_EXCL_LABEL = "Chance excluding pushes"


def push_cond_on(league, model_pp):
    """True when the chances of this quote are read conditional on no push (NBA, whole line: model_pp > 0)."""
    return league in PUSH_COND_LEAGUES and _num(model_pp) and 0.0 < model_pp < 1.0


def cond_model(po, pu, model_pp):
    """The model's (P(Over | no push), P(Under | no push)) from its unconditional shown chances."""
    d = 1.0 - float(model_pp)
    return po / d, pu / d


def cond_market(mo, mu_):
    """A market (po, pu) - unconditional with push, or a two-way view - read conditional on no push."""
    s = mo + mu_
    return (mo / s, mu_ / s) if s > 0 else (mo, mu_)


def side_chances(league, po, pu, model_pp=None):
    """THE chances that decide a lean / rg-1 letter: conditional on no push when push_cond_on, else (po, pu) as given."""
    if po is None or pu is None or not push_cond_on(league, model_pp):
        return po, pu
    return cond_model(po, pu, model_pp)


def push_basis(league, stat, po, pu, mu, line, model_pp=None):
    """pb-1: True when a push-conditioned quote's side or rg-1 letter differs from the one its UNCONDITIONAL (printed)
    chances give - the row then carries no stake and is never a leg (see PB_STAKE_TEXT). False off NBA / on a half line."""
    if po is None or pu is None or not push_cond_on(league, model_pp):
        return False
    line = float(line)
    cpo, cpu = cond_model(po, pu, model_pp)
    lc, lu = lean_of(cpo, cpu, mu, line), lean_of(po, pu, mu, line)
    if lc != lu:
        return True
    if lc is None:
        return False
    return research_grade(cpo if lc == "over" else cpu, league, stat) != research_grade(po if lu == "over" else pu,
                                                                                         league, stat)


def push_basis_stake(league, stat, po, pu, mu, line, model_pp=None, mkc=None, platform=None, own_po=None):
    """pb-1 LIMIT (main-session decision 2026-12-03 under Codex A: "Restored rows may stay Lean/0U; the display change does
    not authorize stakes"): True when a push-conditioned quote's STAKE depends on the no-push basis - the pb-1 0U rule
    (x["pb"], PB_STAKE_TEXT, never a leg) applies. That is when the side the no-push basis gives is NOT one main's rule
    stakes with the same letter on the RAW unconditional chances: main gives no side or the other side (lean_of), main's
    N4 drops it (the raw side chance at or below the raw market's), main's cap-3 holds it (read on the raw market), or main
    gives it an A-C letter other than the no-push band (a lower band: pb-1 would show a Lean). False when the raw basis
    gives the SAME side as a Lean (or the same band) - the quote is shown with main's letter, so it keeps main's stake
    and stake text (a demoted band keeps gr0 / mw). No quote gains a stake over main. mkc = the market consensus as given
    (unconditional / two-way), as main's signal reads it. False off NBA / on a half line / with no side."""
    if po is None or pu is None or not push_cond_on(league, model_pp):
        return False
    line = float(line)
    cpo, cpu = cond_model(po, pu, model_pp)
    lc = lean_of(cpo, cpu, mu, line)
    if lc is None:
        return False
    if lean_of(po, pu, mu, line) != lc:
        return True                                    # the side itself needs the no-push basis
    if mkc and (po if lc == "over" else pu) - (mkc["po"] if lc == "over" else mkc["pu"]) <= 0:
        return True                                    # main's N4: main showed no side here
    if price_cap(platform, lc, own_po, mkc):
        return True                                    # main's cap-3 (raw market): main held the quote
    gu = research_grade(po if lc == "over" else pu, league, stat)
    return gu != research_grade(cpo if lc == "over" else cpu, league, stat) and gu != "Lean"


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


def signal(po, pu, mu, line, mkc, l10=None, iv=None, league=None, model_pp=None):
    """One quote's row signal -> {"ln", "pl", "e", "g", "c", "cw", "s", "n", "v"} (see above); for a league in
    N4_SPLIT_LEAGUES also "pe" / "n4", and "pp" when push conditioning applied (PUSH_COND_LEAGUES, model_pp > 0)."""
    line = float(line)
    cond = push_cond_on(league, model_pp)
    split = league in N4_SPLIT_LEAGUES
    po_u, pu_u = po, pu                                     # the unconditional shown chances (x["pl"])
    if cond:
        po, pu = cond_model(po, pu, model_pp)
    lean = lean_of(po, pu, mu, line)
    edge = gap = None
    pe = None
    if mkc:
        mo, mu_ = cond_market(mkc["po"], mkc["pu"]) if cond else (mkc["po"], mkc["pu"])
        gap = 100.0 * (po - mo)
        if lean:
            edge = 100.0 * ((po if lean == "over" else pu) - (mo if lean == "over" else mu_))
            if edge <= 0:                                   # N4: the market prices this side at least as high
                if split:                                   # n4s-1: the side stays, no positive edge (Lean, 0U)
                    pe = False
                else:
                    lean, edge = None, None
            else:
                pe = True
    out = {"ln": lean, "v": CONF_VERSION, "n": (mkc or {}).get("n") or 0}
    if split:
        out["n4"] = N4_SPLIT_VERSION
    if league in PUSH_COND_LEAGUES:                         # pb-2: the row's one probability basis
        out["pbasis"] = PBASIS_EXCL if cond else PBASIS_INCL
    if cond:
        out["pp"] = round(float(model_pp), 4)
    if gap is not None:
        out["g"] = round(gap, 2)
    if not lean:
        out.update(c=1, cw=["No lean"])
        return out
    if split and pe is not None:
        out["pe"] = pe
    pl = po if lean == "over" else pu                      # the lean-side chance the steps and the letter read
    out["pl"] = round(po_u if lean == "over" else pu_u, 4) if cond else round(pl, 4)     # raw P(win)
    if cond:                                                # pb-2: displayed chance + raw P(loss) (x["pp"] = P(push))
        out["pd"] = round(pl, 4)
        out["plo"] = round(pu_u if lean == "over" else po_u, 4)
    s, why = 1, []
    word = CHANCE_EXCL_LABEL if cond else "Grader chance"   # the steps read the displayed (conditional) chance
    if pl >= 0.55 - 1e-12:
        s += 1
        why.append(word + " >= 55%")
    if pl >= 0.60 - 1e-12:
        s += 1
        why.append(word + " >= 60%")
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
    if pe is False:
        cap(2, "market prices the lean side at least as high")
    out.update(c=s, cw=why)
    if edge is not None:
        out["e"] = round(edge, 3)
        out["s"] = round(edge - (SORT_PENALTY if (single or big) else 0.0) - (N4_SORT_PENALTY if pe is False else 0.0), 3)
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


# po-1204 price-age hold (owner 2026-11-14: "a price too old to use is excluded"; repair R3 2026-12-04). A sportsbook /
# exchange quote (any non-pick'em platform) whose price Grader last observed (last_seen_at) more than PRICE_MAX_AGE_S
# before the build is held: no side, letter, stake or leg - like cap-3 / sg-2 (hs-1 keeps the NBA side inspectable).
# Live 2026-12-04: FanDuel / BetRivers / Unibet AU quotes on DAL at SEA (a game 72-168 h out, read 12-hourly by
# books/schedule.py) were 3-12 h old and still carried A-C letters and stakes - no grading path read a quote's own age.
# The limit is the existing sportsbook one (gradecore.market_tools.EV_STALE_S, 30 min: Tools +EV / Best price never price
# an older quote); no new constant. An unreadable time, or one more than PRICE_CLAMP_S in the future, is never fresh.
# Evaluated LAST (after av-1, os-2): a quote an existing rule holds keeps its code. Pick'em quotes are never held here
# (their feeds are read every 2 min; the slip pool keeps its own STALE_S). SPORTS_PRICE_AGE_HOLD_1204=0 rolls it back.
# Not sports/model/market.MAX_AGE_S (15 min): that is the frozen mc-1 filter for which quotes may count as a SOURCE of a
# market consensus (and claude/combined-1204's FRESH_S for ue-1204's report-only books text); this hold is the owner's "too
# old to use" rule, whose existing limit is EV_STALE_S. On a rebase onto combined-1204, price_age_s and its _age_s are the
# same function (same parsing, same 300 s clamp): keep one. The hub re-applies this hold at serve time (workspace_sports
# price_age_hub), because it serves a Sports board for as long as that board is current.
PRICE_AGE_VERSION = "po-1204"
PRICE_AGE_CODE = "price_old"
PRICE_CLAMP_S = 300


def price_age_hold_on():
    import os
    return os.environ.get("SPORTS_PRICE_AGE_HOLD_1204", "1").strip().lower() not in ("0", "false", "off", "no")


# = gradecore.market_tools.EV_STALE_S (sports/tests/test_price_age_hold_1204.py keeps them equal). A local copy because
# this display module is not a gradecore boundary (gradecore/tests/test_core.py lists the files that may import it).
PRICE_MAX_AGE_S = 30 * 60


def price_max_age_s():
    return float(PRICE_MAX_AGE_S)


PRICE_AGE_TEXT = f"Held: this price was last checked more than {int(price_max_age_s() // 60)} minutes ago"
SANITY_TEXT[PRICE_AGE_CODE] = PRICE_AGE_TEXT    # pool.guard_reason / picks read held codes through SANITY_TEXT


def price_age_s(seen, now):
    """Seconds from `seen` (a quote's last_seen_at) to `now` (ISO strings), 0 for a time up to PRICE_CLAMP_S ahead, or None
    (missing / unreadable / further in the future)."""
    from datetime import datetime, timezone

    def p(s):
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    if not seen or not now:
        return None
    try:
        a = (p(now) - p(seen)).total_seconds()
    except (TypeError, ValueError):
        return None
    if a < -PRICE_CLAMP_S:
        return None
    return max(0.0, a)


def price_age_hold(league, x, platform, seen, now):
    """po-1204 -> (x, code): x replaced by the price-age hold (code PRICE_AGE_CODE) when this non-pick'em quote's price is
    older than price_max_age_s() at `now` and nothing holds it yet; else (x, None) unchanged. Switch off: always unchanged."""
    if not isinstance(x, dict) or x.get("b") or not platform or is_pickem(platform) or not price_age_hold_on():
        return x, None
    a = price_age_s(seen, now)
    if a is not None and a <= price_max_age_s():
        return x, None
    return _held_side({"b": PRICE_AGE_CODE, "t": PRICE_AGE_TEXT, "v": PRICE_AGE_VERSION}, league, x), PRICE_AGE_CODE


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
        if cal.input_problem(po, pu, pp) and cal.market_on(league, stat):
            return None                                 # cf-1: a cal-mi ON market with broken inputs is not re-routed
    except Exception:                                   # noqa: BLE001 - a calibration error never breaks a snapshot
        pass
    try:                                                # ac-2 (NBA_ASSISTS_CAL2, default OFF): NBA assists only, while
        from .model import ac2                          # cal-mi-1 is OFF for it (cal-mi wins whenever it passes)
        return ac2.adjust(league, stat, po, pu, pp)
    except Exception:                                   # noqa: BLE001 - a calibration error never breaks a snapshot
        return None


# cf-1 (2026-12-03, Codex decision item 2): a quote on a cal-mi ON market whose shown chance is NOT a calibrated one - the
# served parameters of its mode are the identity prior because its fits failed (q.ca "calfb", sports/model/cal.py
# mode_provenance), or its
# calibration inputs are invalid (cal.input_problem: non-finite, outside [0, 1], no chance outside the push) - keeps its
# side, projection and chance as the model estimate, but no letter: an A / B / C becomes "Lean" (gr0 keeps the letter
# for admin / audit, mw the tooltip reason), so it is staked and slipped as every other Lean (grade_rules marks). Keyed
# on the recorded provenance only - never on the chance, a ratio or the market; nothing is hidden or deleted.
CALFB_VERSION = "cf-1"
CALFB_WHY = "Shown as Lean: this stat's calibration has no fitted parameters, so the chance shown is the model estimate"


def cal_unfitted(league, stat, po, pu, pp, model, ca):
    """The cf-1 reason for one quote's shown chance, or None: ca["calfb"] (the mode used serves the identity prior), else
    "invalid-input:<why>" when an sm-1 view on a cal-mi ON market has inputs cal-mi cannot use."""
    if ca:
        return ca.get("calfb")
    if model not in CAL_MODELS or po is None or pu is None:
        return None
    try:
        from .model import cal
        why = cal.input_problem(po, pu, pp)
        if why and cal.market_on(league, stat):
            return f"invalid-input:{why}"
    except Exception:                                   # noqa: BLE001 - never breaks a snapshot
        return None
    return None


def mark_cal_unfitted(x, why):
    """Apply cf-1 to one quote's signal x in place: letter -> Lean (side, chance and projection kept). -> True when a
    letter was demoted. A held quote (x["b"]) or one with no side has no letter to change and is left as it is."""
    if not why or not x or x.get("b") or not x.get("ln"):
        return False
    x["cfb"] = why
    x["cr"] = CALFB_VERSION
    if x.get("gr") not in ("A", "B", "C"):
        return False
    x["gr0"] = x["gr"]
    x["gr"] = "Lean"
    x["mw"] = CALFB_WHY
    return True


HELD_SIDE_VERSION = "hs-1"


def _held_side(hold, league, sig):
    """hs-1 (Codex decision 2026-12-03 C, "preserve the inspectable side and reason"): a cap-3 / sg-2 hold of a quote that
    had a lean keeps that side as x["hs"] beside its reason (x["b"] / x["t"]) - inspectable only: x["ln"] stays absent, so
    the quote still has no side, letter, stake or leg. N4_SPLIT_LEAGUES only (NBA): NFL's x stays byte-identical to #109."""
    if league in N4_SPLIT_LEAGUES and sig.get("ln") in ("over", "under"):
        hold["hs"] = sig["ln"]
    return hold


def quote_x(league, stat, po, pu, mu, line, mkc, l10=None, iv=None, raw=None, view=None, now=None, platform=None,
            own_po=None, model_pp=None, calfb=None):
    """The q.x a snapshot / sheet quote carries: a hold {"b", "t", "v"} (vg-1 gate, then sg-2 sanity, then cap-3 near-even
    price), else the cf-2 signal. raw = the uncalibrated (po, pu) when cal-mi changed the shown chance; view = the bv-1
    row summary (its "to10" dates the newest game with the stat); now = snapshot time; platform = the quote's platform and
    own_po = P(Over) from its own two prices (own_chance) for cap-3; model_pp = the model's push chance at this line (the
    shown chance's pp: push conditioning + n4s-1, see signal); calfb = the cf-1 reason (cal_unfitted) when the shown
    chance is not a calibrated one. -> (x, sanity code or None; cap-3 is not a sanity code)."""
    held = contain_reason(league, stat)                # A9a 4: the one containment source, both leagues
    if held:
        return {"b": "gate", "t": held, "v": GATE_VERSION}, None
    gate = gate_reason(league, stat)
    sig = signal(po, pu, mu, line, mkc, l10, iv, league=league, model_pp=model_pp)
    # the L10 rule reads the lean the row actually carries (after N4): a row the market already priced away has no
    # lean, so it is never "held: last-10 results contradict the lean" - the ratio rules apply either way. n4s-1 (NBA):
    # a row without a positive edge keeps its lean, so the L10 rule reads it like any other lean
    code = sanity_check(mu, line, sig.get("ln"), l10, chances=(po, pu) + tuple(raw or ()),
                        last_at=(view or {}).get("to10"), now=now, played=(view or {}).get("played"))
    if code:
        return _held_side({"b": code, "t": SANITY_TEXT[code], "v": ROLE_VERSION if code.startswith("role_") else SANITY_VERSION},
                          league, sig), code
    cmk = mkc
    if mkc and push_cond_on(league, model_pp) and _num(mkc.get("po")) and _num(mkc.get("pu")):
        cpo_m, cpu_m = cond_market(mkc["po"], mkc["pu"])   # a book's own two prices are already conditional on no push
        cmk = dict(mkc, po=cpo_m, pu=cpu_m)
    cap = price_cap(platform, sig.get("ln"), own_po, cmk)
    if cap:                                            # cap-3: a long-odds book / exchange line gets no side or letter
        return _held_side(cap, league, sig), None
    if sig.get("ln"):                                  # rg-1: grade from the UNROUNDED lean-side chance
        cpo, cpu = side_chances(league, po, pu, model_pp)          # conditional on no push (NBA whole line)
        sig["gr"] = research_grade(cpo if sig["ln"] == "over" else cpu, league, stat)
        if sig.get("pe") is False:                     # n4s-1: no positive edge -> Lean, never a letter (0U)
            sig["gr"] = "Lean"
        else:
            stake_pb = push_basis_stake(league, stat, po, pu, mu, line, model_pp, mkc, platform, own_po)
            if sig["gr"] in ("A", "B", "C") and (stake_pb or push_basis(league, stat, po, pu, mu, line, model_pp)):
                sig["gr0"], sig["gr"], sig["mw"] = sig["gr"], "Lean", PB_WHY   # pb-1: a band only the no-push basis gives
            if stake_pb:
                sig["pb"] = True                       # pb-1 0U: the stake depends on the no-push basis -> 0U, no leg
            # else (pb-1 limit): main's side with main's letter (Lean on both bases) -> main's stake and stake text
        sig["gp"] = GRADE_POLICY
        if calfb:                                      # cf-1: not a calibrated chance -> no letter (Lean), side kept
            mark_cal_unfitted(sig, calfb)
    if gate:                                           # failed-gate market, letters released: lean + grade only
        for k in ("e", "s", "g"):                      # (A9 5: edges, confidence and rank stay withheld); the
            sig.pop(k, None)                           # "model not validated" wording shows only while contained
        sig["c"], sig["cw"] = None, []
    return sig, None
