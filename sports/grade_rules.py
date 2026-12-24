"""Board grade rules from the 2026-11-21 grading audit (audit_1121, round 2 track nba-core). Pure python; every rule is
applied ONCE, in the worker's snapshot build (snapshots.guard_row / build), and every other surface (board, cards, sheets,
workspace hub, slip pool, tracked picks) reads the result from the snapshot - nothing here runs per member request.

Rules and their switches (each one line to roll back: set the variable and rebuild the snapshot). Round-2 review
(fixer, 2026-11-21): only the verified display bug fix defaults ON; every untested rule is shadow (default OFF).
unpark-2 review (2026-12-20): mvlean-1 stays default OFF - its +0.60 pt holdout gain came from NBA points (216 of 257
demoted rows), which sel-1 already shows as Lean; on the stats that still carry letters (rebounds / assists / threes)
it moved 41 of 2,658 holdout rows for +0.12 pt (54.23% -> 54.35%), no evidence of gain.

  SPORTS_PP_SIDE_HOLD (default ON; =0 rolls back) - os-2 side hold, a DISPLAY BUG FIX under the owner's 2026-11-06
      one-sided rule (cap-2): a PrizePicks quote whose Grader side PrizePicks does not list gets no side / letter (hold
      "side", text "Grader's side is not offered on this line"). Before: the board lettered the UNLISTED side (live
      2026-11-21: De'Aaron Fox 6.0 Under B, Stephon Castle 7.0 Under B, Derrick White 5.0 Under C on Over-only lines).
      It never touches the side PrizePicks DOES list (Cam Spencer A Over / Darius Acuff Jr. B Over on Over-only lines
      keep their letters), never reclassifies the line, never stops a forecast and never changes the record.

  SPORTS_PP_ONESIDED (default OFF; =1 turns it on - owner call, untested on settled results) - os-2 reclassification:
      a PrizePicks "standard" line that lists ONE side becomes variant "one_sided" (capabilities.variant_of): shown
      "Over only" / "Under only", never forecast, graded, staked or slipped - which also removes the letter on the side
      that IS offered. Its public-record / ledger drop of past PrizePicks one-sided forecasts applies only to forecasts
      saved at or after SPORTS_PP_ONESIDED_FROM (ISO UTC; unset / 'never' / invalid = no record drop at all), so the
      record never rewrites what members were shown. The Underdog cap-2 drop is unchanged (main's rule).

  NBA_MVLEAN1 (default OFF; =1 turns it on - owner board preview first, it removes ~6% of NBA letters) + NBA_MVLEAN1_FROM
      (ISO UTC; unset / 'never' / invalid = the rule never applies, on the board or in the record) - mvlean-1, the
      CONFIRMED audit rule F03_mvlean1 (frozen logs/audit_1121/frozen/nba/F03_mvlean1.py, judged holdout/nba, verified
      verify/nba). For an NBA pick'em quote whose Grader side is known: mv = (+1 Over / -1 Under) x (line - open), where
      open = the line of the FIRST sm-1 forecast saved for the same (event, player, stat, platform). If mv > 0.75 the
      side is kept and shown as "Lean <side>" (letter Lean, stake 0; the grade tooltip says why). One activation test
      (mvlean_active: flag on, FROM set, forecast time >= FROM) decides the board, the record's Grades table and its
      recent list alike, so the board and the Public Record show the same label. Holdout graded 2113-1824-47 (53.67%)
      vs 2218-1961-47 (53.07%), +0.60 pt, game CI [+0.15, +1.07].

  SPORTS_GP_SIDE_FIX (default OFF; =1 turns it on - not walk-forward passed: (d) holdout 1-2, (b) no NBA holdout rows)
      - sports-gp-1 side choice (model/grade_policy.apply): (b) an offer-forced side the model rates under 50% gets no
      side / letter; (d) an exact 50/50 resolves by the projection mean. Off = main's max().

  SPORTS_LATEST_LINE (default OFF; =1 turns it on for NBA, NFL also needs SPORTS_LATEST_LINE_NFL=1) - the public record
      uses the book's LATEST offered line per (game, player, stat, platform). Not proven at the record's own pick rule
      (+0.19 train game CI [-0.45, 0.82] / +0.48 holdout [-0.46, 1.39]; NFL flat). Shadow.

  NBA_BEST_PROP (default OFF; =1 turns it on - display only, never rendered in a browser, ~85-90% Unders: owner call)
      - bp-1: for each NBA player and game, the one lettered pick'em quote with the highest shown chance is marked
      featured (q.x.bp = 1). No grade, chance or stake changes.

  SPORTS_SEL1 (default ON; =0 rolls back on the next board build) - sel-1 (owner 2026-12-17: "beat the market must be
      fixed by tonight"). Protocol frozen before the test: cs2_scout_ops/logs/sel_1217/PROTOCOL_sel-1.md. Walk-forward, the
      groups of each later block chosen from earlier blocks only: NBA picks at a stated 60%+ in the kept stats won 59.6%
      (1,757, game CI [57.4, 61.9]; Dec 14-16 holdout 59.7% of 308), NFL 59.8% (393, [54.7, 65.0]) - above the 54.2% a
      5/6-pick flex leg needs. The stats below had 100+ such picks and won under 56% (NBA points 52.2% of 1,015; NFL
      rec_yds 53.3% of 454, rush_att 52.2% of 316, rush_yds 47.9% of 263): their A-C letters are shown as "Lean <side>"
      (side, chance and projection unchanged; never a slip leg by letter). The as-shown record follows the board.
"""
from __future__ import annotations

import os

MVLEAN_VERSION = "mvlean-1"
MV_THRESHOLD = 0.75                       # frozen F03_mvlean1 THRESHOLD
SIDE_VERSION = "os-2"
BEST_VERSION = "bp-1"
PICKEM = ("prizepicks", "underdog")
SIDE_TEXT = {"over": "Over only line - Grader grades lines that offer both sides",
             "under": "Under only line - Grader grades lines that offer both sides",
             None: "Grader's side is not offered on this line"}
HOLD_TEXT = SIDE_TEXT[None]               # SPORTS_PP_SIDE_HOLD alone: the line's listed side keeps its letter
SEL_VERSION = "sel-1"
SEL_STATS = {"nba": frozenset({"points"}), "nfl": frozenset({"rec_yds", "rush_att", "rush_yds"})}
SEL_WHY = "Shown as Lean: top grades on this stat have not won often enough on past results"
MV_WHY = "Shown as Lean: this line already moved more than 0.75 toward Grader's side since it opened"


_YES = ("1", "true", "yes", "on")
_NO = ("0", "false", "no", "off")


def _on(name, default="1"):
    """A rule flag. Default-off rules are an allowlist: only 1 / true / yes / on turn one on (an unknown or mistyped value
    such as 'none', 'disabled', 'n' or '2' never switches on an untested rule; sports/model/ac2.py reads the same way).
    A default-on flag turns off only for an explicit 0 / false / no / off: an empty value keeps its default (sweep 2026-11-23 F3)."""
    v = os.environ.get(name, "").strip().lower()
    if default == "1":
        return v not in _NO
    return v in _YES


def _utc(v):
    """An ISO time -> 'YYYY-MM-DDTHH:MM:SSZ' (UTC) or None."""
    from datetime import datetime, timezone
    try:
        d = datetime.fromisoformat(str(v).strip().replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _from(name):
    """A start time from the environment (ISO UTC), normalised, or None: unset, 'never' or unparsable = never applies."""
    v = os.environ.get(name, "").strip()
    if not v or v.lower() in ("never", "0", "off", "none", "false", "no"):
        return None
    return _utc(v)


def _at_or_after(at, start):
    """True when the forecast time `at` is at or after `start` (a _from value; None = never)."""
    if start is None or not at:
        return False
    a = _utc(at)
    return a is not None and a >= start


def mvlean_on(league=None):
    """NBA_MVLEAN1 (default OFF). The rule acts only where mvlean_active() also holds (NBA_MVLEAN1_FROM set)."""
    return (league is None or league == "nba") and _on("NBA_MVLEAN1", "0")


def mvlean_active(league, forecast_at):
    """The ONE activation test of mvlean-1 for the board, the record's Grades table and its recent list: flag on,
    NBA_MVLEAN1_FROM set and the forecast saved at or after it."""
    return mvlean_on(league) and _at_or_after(forecast_at, mvlean_from())


def sel_on(league=None, stat=None):
    """SPORTS_SEL1 (default ON): sel-1 shows this league's listed stats as Lean. (The display letter of ga-1's
    SPORTS_SEL1_OPEN is mark_sel's; this answer - read by the manifest and every stake path - is unchanged.)"""
    return _on("SPORTS_SEL1", "1") and (league is None or (stat is None and league in SEL_STATS)
                                        or stat in SEL_STATS.get(league, ()))


def mark_sel(league, row, x):
    """sel-1: an A-C letter on a stat that did not win above break-even on later results -> Lean (side and chance kept).
    Uses the mvlean-1 mark fields, so marks_of / letter_for / the as-shown record read it like any board Lean.
    ga-1 (SPORTS_SEL1_OPEN, owner 2026-12-21, letters only): the letter stays on the quote, marked x.ga with the Lean marks
    sel-1 gives in x.ga0 - grade_marks, the slip pool, tracked picks and the stake read that Lean (0U, never a leg)."""
    if not x or not x.get("ln") or x.get("gr") not in ("A", "B", "C") or not sel_on(league, row.get("stat")):
        return False
    from gradecore import open_grades
    if open_grades.is_open("SPORTS_SEL1_OPEN") and not x.get("ga"):
        base = {k: x[k] for k in ("b", "ln", "cr", "pe", "pb", "n4", "v") if k in x}
        x["ga"] = open_grades.MARK
        x["ga0"] = dict(base, gr="Lean", mr=SEL_VERSION)
        return False
    if x.get("ga"):
        return False                # already an opened letter (its base marks say held / Lean)
    x["gr0"] = x["gr"]
    x["gr"] = "Lean"
    x["mr"] = SEL_VERSION
    x["mw"] = SEL_WHY
    return True


def pp_side_hold_on():
    return _on("SPORTS_PP_SIDE_HOLD", "1")


def pp_onesided_on():
    return _on("SPORTS_PP_ONESIDED", "0")


def pp_onesided_record_drop(forecast_at):
    """os-2 record / ledger drop of a PrizePicks one-sided forecast: only with SPORTS_PP_ONESIDED on AND the forecast
    saved at or after SPORTS_PP_ONESIDED_FROM (unset = never: the record keeps what members were shown)."""
    return pp_onesided_on() and _at_or_after(forecast_at, _from("SPORTS_PP_ONESIDED_FROM"))


def side_fix_on():
    return _on("SPORTS_GP_SIDE_FIX", "0")


def latest_line_on(league=None):
    """SPORTS_LATEST_LINE (default off - not proven at the record's own pick rule; see the module doc). NFL also needs
    SPORTS_LATEST_LINE_NFL=1 (default off: no NFL gain, train 56.16% -> 55.53%, holdout 48.72% -> 49.21%)."""
    if not _on("SPORTS_LATEST_LINE", "0"):
        return False
    return league in (None, "nba") or _on("SPORTS_LATEST_LINE_NFL", "0")


def best_prop_on(league=None):
    return (league is None or league == "nba") and _on("NBA_BEST_PROP", "0")


# ------------------------------------------------------------------------------------------------------- mvlean-1
def platform_of_record(rid):
    """'offer:prizepicks:pp:123:r2:ab12' -> 'prizepicks' (store record ids are kind:source:source_key:rN:hash)."""
    parts = str(rid or "").split(":", 2)
    return parts[1] if len(parts) >= 3 and parts[0] == "offer" else None


def move_toward(side, line, open_line):
    """(+1 Over / -1 Under) x (line - open): how far the line has already moved toward Grader's side, or None."""
    if side not in ("over", "under") or line is None or open_line is None:
        return None
    try:
        return (1.0 if side == "over" else -1.0) * (float(line) - float(open_line))
    except (TypeError, ValueError):
        return None


def mvlean_from():
    """The first forecast time mvlean-1 applies (NBA_MVLEAN1_FROM, ISO UTC) normalised, or None (unset / 'never' /
    invalid: the rule never relabels, on the board or in the record). Set it to the deploy time."""
    return _from("NBA_MVLEAN1_FROM")


def mvlean_demotes(side, line, open_line):
    """True when the frozen F03_mvlean1 rule shows this side as Lean (mv > 0.75)."""
    mv = move_toward(side, line, open_line)
    return mv is not None and mv > MV_THRESHOLD


def shown_letter(league, r, letter, mvlean=True):
    """The letter the board showed for a settled record row r (lean, line, forecast_at, mv_open, model, calfb): 'Lean'
    when cf-1 (r["calfb"]: the board showed this forecast as a calibration-fallback Lean - sports/model/shown.py
    shown_cf, written only for forecasts first shown under cf-1) or mvlean-1 demoted it, else `letter`. The record's
    Grades table AND its recent list use it, so both match the board. mvlean=False: the letter before mvlean-1 (the
    admin preview's baseline; cf-1 still applies)."""
    if letter in ("A", "B", "C") and r.get("calfb"):
        return "Lean"
    if mvlean and letter in ("A", "B", "C") and league == "nba" and (r.get("model") or "sm-1") == "sm-1" \
            and mvlean_active(league, r.get("forecast_at")) \
            and mvlean_demotes(r.get("lean"), r.get("line"), r.get("mv_open")):
        return "Lean"
    return letter


def shown_why(r):
    """The tooltip reason of a record row shown_letter demoted: cf-1's when it was a calibration fallback, else
    mvlean-1's."""
    if r.get("calfb"):
        from .board_view import CALFB_WHY
        return CALFB_WHY
    return MV_WHY


class OpenLines:
    """The first sm-1 forecast line per (event, player, stat, platform), built from the forecasts the snapshot build
    already streams (snapshots._iter_forecasts: every forecast ever saved for the slate's games)."""

    def __init__(self):
        self._first = {}

    def add(self, fc):
        if getattr(fc, "model_version", None) != "sm-1" or (getattr(fc, "scope", "full_game") or "full_game") != "full_game":
            return
        plats = {platform_of_record(r) for r in (getattr(fc, "offer_snapshot_ids", None) or ())} - {None}
        for p in plats:
            if p not in PICKEM:
                continue
            k = (fc.event_id, fc.player_id, fc.stat, p)
            cur = self._first.get(k)
            if cur is None or (fc.forecast_at, fc.forecast_id) < (cur[1], cur[2]):
                self._first[k] = (float(fc.line), fc.forecast_at, fc.forecast_id)

    def get(self, event_id, player_id, stat, platform):
        """(open line, first forecast_at) or None."""
        v = self._first.get((event_id, player_id, stat, platform))
        return (v[0], v[1]) if v else None

    def __len__(self):
        return len(self._first)


# ---------------------------------------------------------------------------------------------- per-quote marking
def offered_sides(q):
    """{'over', 'under'} offered on a snapshot quote view (its 'sides' list) or a compact quote ('o' = [over, under])."""
    if q.get("sides") is not None:
        return {s.get("side") for s in q.get("sides") or () if s.get("offered")}
    o = q.get("o") or ()
    return {s for s, f in zip(("over", "under"), o) if f}


def side_hold(q, x):
    """os-2: the hold for a PrizePicks quote whose Grader side is not offered on it, or None. PrizePicks only: it has no
    per-side suspension (its listed sides are the line's type), while an Underdog / sportsbook side that is suspended right
    now never changes a stored two-sided line's grading (cap-2)."""
    if not pp_side_hold_on() or not x or not x.get("ln") or q.get("platform") != "prizepicks":
        return None
    on = offered_sides(q)
    if not on or x["ln"] in on:
        return None                              # the side PrizePicks lists keeps its letter (never removed here)
    only = next(iter(on)) if len(on) == 1 else None
    # SPORTS_PP_ONESIDED off (default): the line is still graded on its listed side, so never say it is not graded
    t = SIDE_TEXT.get(only, HOLD_TEXT) if pp_onesided_on() else HOLD_TEXT
    return {"b": "side", "t": t, "v": SIDE_VERSION}


def mark_quote(league, row, q, x, opens, forecast_at=None):
    """Apply mvlean-1 to one quote's signal x in place (letter -> Lean, side kept). -> mv when demoted, else None.
    forecast_at = the quote's forecast time (mvlean_active: the same test the record uses). Only A-C letters are
    marked (a quote already Lean is not counted as demoted)."""
    if opens is None or not x or not x.get("ln") or x.get("gr") not in ("A", "B", "C") \
            or q.get("platform") not in PICKEM or not mvlean_active(league, forecast_at):
        return None
    op = opens.get(row.get("event_id"), row.get("player_id"), row.get("stat"), q.get("platform"))
    if op is None:
        return None
    mv = move_toward(x["ln"], q.get("line"), op[0])
    if mv is None or mv <= MV_THRESHOLD:
        return None
    x["gr0"] = x["gr"]                       # the letter before the rule (admin / audit only; members see Lean)
    x["gr"] = "Lean"
    x["mv"] = round(mv, 3)
    x["mo"] = op[0]
    x["mr"] = MVLEAN_VERSION
    x["mw"] = MV_WHY                         # the grade tooltip's reason (a Lean shown with a chance in a letter band)
    return mv


_LETTER_RANK = {"A": 0, "B": 1, "C": 2}


# ------------------------------------------------------------------------------- mvlean-1 preview (admin, read-only)
# The owner asked for a board preview before any board-wide grading change. These helpers answer "what would mvlean-1
# do?" WHATEVER NBA_MVLEAN1 / NBA_MVLEAN1_FROM say: the same guards as mark_quote / shown_letter minus the activation
# test (mvlean_active), the same move_toward / mvlean_demotes / OpenLines. They never change a quote, letter or record.
PREVIEW_VERSION = "mvlean-preview-1"
PREVIEW_EXAMPLES = 50


def preview_letter(x):
    """The letter a quote's signal x carries BEFORE mvlean-1: gr0 when mvlean-1 itself demoted it (x.mr), else gr. (gr0
    alone is not enough: pb-1 and cf-1 also write it, and their Lean is the letter members see.)"""
    if not x:
        return None
    return x.get("gr0") if x.get("mr") in (MVLEAN_VERSION, SEL_VERSION) else x.get("gr")


def preview_quote(league, row, q, opens):
    """One board quote under mvlean-1 regardless of the flag: None when the rule cannot act on it (not NBA, held, no side,
    no A-C letter before the rule, not a pick'em quote); else {"letter", "side", "line", "open", "mv", "demote"} - open /
    mv None when no sm-1 forecast opened this (event, player, stat, platform) (mark_quote leaves such a quote alone)."""
    x = q.get("x") or {}
    if league != "nba" or not x or x.get("b") or not x.get("ln") or q.get("platform") not in PICKEM:
        return None
    letter = preview_letter(x)
    if letter not in _LETTER_RANK:
        return None
    op = opens.get(row.get("event_id"), row.get("player_id"), row.get("stat"), q.get("platform")) if opens else None
    if op is None and x.get("mr") == MVLEAN_VERSION:
        op = (x.get("mo"), None)                 # the rule already ran (flag on): the open line it used
    open_line = op[0] if op else None
    mv = move_toward(x["ln"], q.get("line"), open_line)
    return {"letter": letter, "side": x["ln"], "line": q.get("line"), "open": open_line,
            "mv": None if mv is None else round(mv, 3), "demote": mvlean_demotes(x["ln"], q.get("line"), open_line)}


def _wlp():
    return {"n": 0, "wins": 0, "losses": 0, "pushes": 0}


def _wlp_add(b, res):
    b["n"] += 1
    b["wins"] += res == "win"
    b["losses"] += res == "loss"
    b["pushes"] += res == "push"


def _wlp_done(b):
    w, l_ = b["wins"], b["losses"]
    return dict(b, hit_rate=round(w / (w + l_), 4) if w + l_ else None)


class BoardPreview:
    """Counts of the current board's lettered NBA pick'em quotes that mvlean-1 would show as Lean (preview_quote)."""

    def __init__(self, league, opens):
        self.league, self.opens = league, opens
        self.lettered = 0
        self.no_open = 0
        self.demoted = 0
        self.by = {k: {} for k in ("letter", "stat", "platform", "side")}
        self.examples = []

    def add_rows(self, rows):
        for r in rows:
            for q in r.get("quotes") or ():
                self.add(r, q)

    def add(self, row, q):
        p = preview_quote(self.league, row, q, self.opens)
        if p is None:
            return None
        self.lettered += 1
        self.no_open += p["open"] is None
        keys = {"letter": p["letter"], "stat": row.get("stat"), "platform": q.get("platform"), "side": p["side"]}
        for dim, k in keys.items():
            b = self.by[dim].setdefault(str(k), {"lettered": 0, "would_lean": 0})
            b["lettered"] += 1
            b["would_lean"] += bool(p["demote"])
        if p["demote"]:
            self.demoted += 1
            self.examples.append({"player": row.get("player"), "player_id": row.get("player_id"),
                                  "event_id": row.get("event_id"), "stat": row.get("stat"),
                                  "platform": q.get("platform"), "record_id": q.get("record_id"), "side": p["side"],
                                  "line": p["line"], "open_line": p["open"], "mv": p["mv"], "letter": p["letter"]})
        return p

    def result(self):
        ex = sorted(self.examples, key=lambda e: (-(e["mv"] or 0), str(e["player"]), str(e["stat"]),
                                                  str(e["platform"]), str(e["record_id"])))
        return {"rule": MVLEAN_VERSION, "threshold": MV_THRESHOLD,
                "scope": "board quotes members see now: NBA PrizePicks / Underdog main quotes with a Grader side and an "
                         "A-C letter before mvlean-1 (held quotes left out)",
                "lettered": self.lettered, "no_open_line": self.no_open, "would_lean": self.demoted,
                "would_keep": self.lettered - self.demoted,
                "would_lean_share": round(self.demoted / self.lettered, 4) if self.lettered else None,
                "by": {dim: {k: dict(v, kept=v["lettered"] - v["would_lean"]) for k, v in sorted(d.items())}
                       for dim, d in self.by.items()},
                "examples": ex[:PREVIEW_EXAMPLES], "examples_total": len(ex)}


class RecordPreview:
    """The settled NBA record (rp-2: one row per game x player x stat, the rows results_public's Grades table scores)
    under mvlean-1 regardless of the flag: letters it would have demoted and W-L-P of demoted vs kept letters, split by
    side, inside a settled-at window. Fed the row and its letter before mvlean-1 (the first shown grade)."""

    def __init__(self, since, until=None):
        self.since, self.until = since, until
        self.rows = 0
        self.no_open = 0
        self.cut = {k: {s: _wlp() for s in ("all", "over", "under")} for k in ("demoted", "kept")}
        self.by_letter = {g: {"demoted": _wlp(), "kept": _wlp()} for g in _LETTER_RANK}

    def add(self, r, letter):
        """r = a record row (lean, line, mv_open, lean_result, settled_at, model); letter = its letter before the rule."""
        if letter not in _LETTER_RANK or (r.get("model") or "sm-1") != "sm-1":
            return None
        sa = r.get("settled_at") or ""
        if sa < self.since or (self.until and sa > self.until):
            return None
        side, res = r.get("lean"), r.get("lean_result")
        self.rows += 1
        self.no_open += r.get("mv_open") is None
        k = "demoted" if mvlean_demotes(side, r.get("line"), r.get("mv_open")) else "kept"
        _wlp_add(self.cut[k]["all"], res)
        if side in ("over", "under"):
            _wlp_add(self.cut[k][side], res)
        _wlp_add(self.by_letter[letter][k], res)
        return k == "demoted"

    def result(self):
        return {"rule": MVLEAN_VERSION, "threshold": MV_THRESHOLD, "window": {"settled_from": self.since,
                                                                              "settled_to": self.until},
                "scope": "settled NBA record rows (rp-2 one per game x player x stat, the rows the Grades table scores), "
                         "sm-1 rows with an A-C first shown grade (sh-2 as-shown letter, else the research letter with "
                         "cf-1); open line = the first sm-1 forecast of the row's single pick'em book",
                "lettered": self.rows, "no_open_line": self.no_open,
                "would_demote": self.cut["demoted"]["all"]["n"],
                "demoted": {s: _wlp_done(b) for s, b in self.cut["demoted"].items()},
                "kept": {s: _wlp_done(b) for s, b in self.cut["kept"].items()},
                "by_letter": {g: {k: _wlp_done(b) for k, b in d.items()} for g, d in self.by_letter.items()}}


def feature_best(league, rows):
    """bp-1 (display only): mark q.x.bp = 1 on one quote per (event, player). -> number of featured quotes."""
    if not best_prop_on(league):
        return 0
    best = {}
    for r in rows:
        for q in r.get("quotes") or ():
            x = q.get("x") or {}
            if x.get("b") or not x.get("ln") or x.get("gr") not in _LETTER_RANK or q.get("platform") not in PICKEM:
                continue
            if x.get("pb") or x.get("ga"):      # pb-1 (board_view): a letter only on the no-push basis is 0U - never featured
                continue                        # ga-1: an opened letter is 0U - never featured either
            if x["ln"] not in offered_sides(q):
                continue
            pl = x.get("pl")
            if not isinstance(pl, (int, float)):
                continue
            key = (-float(pl), 0 if q.get("platform") == "underdog" else 1, _LETTER_RANK[x["gr"]],
                   str(q.get("record_id")))
            k = (r.get("event_id"), r.get("player_id"))
            if k not in best or key < best[k][0]:
                best[k] = (key, q)
    for _k, (_key, q) in best.items():
        q["x"]["bp"] = 1
        q["x"]["bv"] = BEST_VERSION
    return len(best)


def marks_of(rows):
    """{record_id: {"gr": letter shown, "bp": 0/1}} for every pick'em quote a rule touched (mvlean-1, os-2, bp-1, cf-1
    calibration fallback "cr") - the file the slip pool and tracked picks read (snapshots.write_grade_marks), so they show
    the board's own letter. n4s-1: a side with no positive edge ("pe": False) is marked too (its letter is Lean); pb-1: a
    side / letter only on the no-push basis ("pb")."""
    out = {}
    for r in rows:
        for q in r.get("quotes") or ():
            x = q.get("x") or {}
            if q.get("record_id") and x.get("ga") and isinstance(x.get("ga0"), dict):
                # ga-1: an opened letter - the readers (slip pool, tracked picks) get the BASE quote's marks (held / Lean)
                out[q["record_id"]] = {**{k: v for k, v in x["ga0"].items() if k in ("gr", "b", "ln", "cr", "mr", "pe", "n4", "pb")},
                                       "ga": x["ga"], **({"std": q["std"]} if q.get("std") else {})}
                continue
            if q.get("record_id") and (x.get("mr") or x.get("bp") or x.get("b") == "side" or x.get("cr")
                                       or x.get("pe") is False or x.get("pb")):
                keys = ("gr", "bp", "mr", "b", "ln", "cr") + (("pe", "n4", "pb") if x.get("pe") is False or x.get("pb")
                                                             else ())    # n4s-1 / pb-1 tags only on the rows they mark
                out[q["record_id"]] = {k: x[k] for k in keys if k in x}
            if q.get("record_id") and q.get("std"):       # std-1: read by the slip pool only (standard); letter_for keeps the saved letter
                out[q["record_id"]] = dict(out.get(q["record_id"]) or {}, std=q["std"])
    return out


# ------------------------------------------------------------------------------------- readers (slip pool, tracked picks)
MARKS_CHECK_S = 10.0
MARKS_RETRY_S = 1.0                # mr-1: after a failed read, the next attempt waits this long (one attempt per league)
MARKS_RETAIN_S = 25 * 60           # mr-1: a retained snapshot is never used longer than the freshness rule (picks STALE_S)
_MARKS = {}                        # league -> (checked_at, mtime_ns or None, marks)  - the last VERIFIED read
_FAIL = {}                         # league -> {"next_try", "error", "retained_since"} while reads fail
_LOCKS = {}                        # league -> Lock: one read at a time per league; leagues never wait on each other
_LOCKS_GUARD = __import__("threading").Lock()
_PIN = __import__("threading").local()   # mr-1: one marks read pinned for a whole Track check (see pinned)


def marks_retain_on():
    """mr-1 (SPORTS_MARKS_RETAIN, default ON since unpark-2 2026-12-20 - transient-failure rule; =0 rolls back to the
    previous behaviour: a failed grade_marks.json read answers {} - no marks, no withholding mark - and Track never
    refuses with 'updating')."""
    return _on("SPORTS_MARKS_RETAIN", "1")


def _lock(league):
    lk = _LOCKS.get(league)
    if lk is None:
        with _LOCKS_GUARD:
            lk = _LOCKS.setdefault(league, __import__("threading").Lock())
    return lk


def marks(league):
    """{record_id: mark} from the league's last snapshot grade_marks.json (write_grade_marks). Cached per league; the
    file's mtime is re-checked every MARKS_CHECK_S seconds. A missing file -> {} (no marks published: nothing changes).
    mr-1 (Codex 2026-12-02): a TRANSIENT failure (a stat / read refused - e.g. a Windows sharing violation while the
    snapshot is replaced -, or a malformed file) never replaces the last verified marks with {}: they are retained (for
    at most MARKS_RETAIN_S since they were verified) and the read is retried at most once per MARKS_RETRY_S per league,
    by one caller; while it runs, other callers get the retained marks without waiting. Retained marks are not current:
    marks_status() says so and Track refuses a letter that depends on them with an explicit retry."""
    pin = getattr(_PIN, "d", None)
    if pin is not None and league in pin:                # inside pinned(): the check's one read, made on first use
        e = pin[league]
        if not e["used"]:
            e["status"], e["marks"] = _marks_now(league)
            e["used"] = True
        return e["marks"]
    return _marks_now(league)[1]


def _marks_now(league):
    """-> (status, marks): 'ok' | 'retained' | 'unavailable', from ONE look at the cache / failure state."""
    import time
    now = time.time()
    c, f = _MARKS.get(league), _FAIL.get(league)
    if f is None and c is not None and now - c[0] <= MARKS_CHECK_S:
        return "ok", c[2]
    if f is not None and now < f["next_try"]:
        return _retained(c, f, now)
    lk = _lock(league)
    if f is not None:                                    # a retry is due: one caller makes it, the rest never queue
        if not lk.acquire(blocking=False):
            return _retained(c, f, now)
    else:
        lk.acquire()                                     # an expiry: one read, the waiters get its answer (as before)
    try:
        return _load_marks(league)
    finally:
        lk.release()


def _retained(c, f, now):
    """The last verified marks while reads fail - only within MARKS_RETAIN_S of their verification - else {}. Uses the
    failure record the caller already holds (never a second look at _FAIL, which a concurrent success may clear)."""
    if c is not None and f.get("retained_since") is not None and now - c[0] <= MARKS_RETAIN_S:
        return "retained", c[2]
    return "unavailable", {}


def marks_status(league):
    """mr-1: 'ok' (the marks are the file as last read), 'retained' (a read failed; the last verified marks are served,
    NOT current) or 'unavailable' (a read failed and no verified marks are retained). Triggers a read when one is due."""
    return _marks_now(league)[0]


class pinned:
    """mr-1: `with grade_rules.pinned(league) as pin:` - every marks(league) call in this thread inside the block sees
    the SAME read (status + marks, taken once on the first call), so a letter is never checked against a different read
    than the status. pin["used"] says whether any marks() call consulted it (no call = no read, as before); pin["status"]
    is that read's status."""

    def __init__(self, league):
        self.league = league

    def __enter__(self):
        self.prev = getattr(_PIN, "d", None)
        _PIN.d = dict(self.prev or {}, **{self.league: {"status": None, "marks": None, "used": False}})
        return _PIN.d[self.league]

    def __exit__(self, *exc):
        _PIN.d = self.prev
        return False


def _load_marks(league):
    import json
    import time
    now = time.time()
    c, f = _MARKS.get(league), _FAIL.get(league)
    if f is None and c is not None and now - c[0] <= MARKS_CHECK_S:   # another caller read it while this one waited
        return "ok", c[2]
    if f is not None and now < f["next_try"]:                          # another caller's retry just failed
        return _retained(c, f, now)
    try:
        from .snapshots import snap_root
        p = snap_root() / league / "grade_marks.json"
        mt = p.stat().st_mtime_ns
    except FileNotFoundError:
        return _verified(league, now, None, {})          # no marks published: a verified empty answer (as before)
    except (OSError, ValueError) as e:
        return _failed(league, c, e)
    if f is None and c is not None and c[1] == mt:
        _MARKS[league] = (now, mt, c[2])
        return "ok", c[2]
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(doc, dict):
            raise ValueError("grade_marks.json is not an object")
        d = doc.get("marks")
        if d is None:
            d = {}                                       # a valid snapshot that publishes no marks
        if not isinstance(d, dict):
            raise ValueError("marks is not an object")
    except FileNotFoundError:
        return _verified(league, now, None, {})
    except (OSError, ValueError, AttributeError) as e:  # locked / replaced mid-read / malformed (incl. not a JSON object)
        return _failed(league, c, e)
    return _verified(league, now, mt, d)                 # a legitimately empty file replaces the old marks too


def _verified(league, now, mt, d):
    _MARKS[league] = (now, mt, d)
    _FAIL.pop(league, None)
    return "ok", d


_WH = {}                           # league -> (checked_at, mtime_ns or None, withheld, verified_at)


def withheld(league, rid):
    """cw-1204 / cw-1204b: the withholding mark (x.wh) the league's last snapshot stamped on this record id (grade_marks.json
    "withheld", write_grade_marks), or None. Cached like marks(); a missing file -> None. Tracked picks and the slip pool
    read it, so a held quote whose hold sanity.json does not log (cap-3, gate, os-2) is refused as well.
    mr-1 (SPORTS_MARKS_RETAIN, default ON): a TRANSIENT stat / read failure keeps the last verified withholding marks for
    at most MARKS_RETAIN_S (a held quote never slips through Track or the pool during a blip) and the read is retried on
    the next check; off = the previous rule (an unreadable file -> no withholding marks)."""
    import json
    import time
    if not rid:
        return None
    now = time.time()
    c = _WH.get(league)
    if c is None or now - c[0] > MARKS_CHECK_S:
        keep = c is not None and marks_retain_on() and c[3] is not None and now - c[3] <= MARKS_RETAIN_S
        try:
            from .snapshots import snap_root
            p = snap_root() / league / "grade_marks.json"
            mt = p.stat().st_mtime_ns
        except FileNotFoundError:
            mt, p = None, None
            c = (now, None, {}, now)                     # no marks published: a verified empty answer
        except (OSError, ValueError):
            mt, p = None, None
            c = (now, c[1], c[2], c[3]) if keep else (now, None, {}, None)
        if p is None:
            pass
        elif c is not None and c[1] == mt and c[3] is not None:
            c = (now, mt, c[2], now)                     # the same verified file, re-confirmed by this stat
        else:
            try:
                doc = json.loads(p.read_text(encoding="utf-8"))
                d = doc.get("withheld") or {}
                if not isinstance(d, dict):
                    raise ValueError("withheld is not an object")
                c = (now, mt, d, now)
            except FileNotFoundError:
                c = (now, None, {}, now)
            except (OSError, ValueError, AttributeError):
                if keep:
                    c = (now, None, c[2], c[3])          # mtime not stored: the next check reads the file again
                elif marks_retain_on():
                    c = (now, None, {}, None)
                else:
                    c = (now, mt, {}, now)               # the previous rule: {} until the file changes
        _WH[league] = c
    return c[2].get(rid)


def withheld_of(rows):
    """{record_id: x.wh} for every quote (quotes, Kalshi rows / the board's kalshi_near, alternates) carrying the cw-1204 /
    cw-1204b mark. A board row's counts ("alternates": n) are skipped: only lists of quotes are read."""
    out = {}
    for r in rows:
        for k in ("quotes", "kalshi", "kalshi_near", "alternates"):
            v = r.get(k)
            for q in v if isinstance(v, list) else ():
                wh = (q.get("x") or {}).get("wh")
                if wh and q.get("record_id"):
                    out[q["record_id"]] = wh
    return out


def _failed(league, c, e):
    import time
    now = time.time()                                    # AFTER the attempt: a slow failing read never makes a convoy
    if not marks_retain_on():                            # SPORTS_MARKS_RETAIN=0: the previous rule ({} and status ok)
        return _verified(league, now, None, {})
    f = dict(_FAIL.get(league) or {"retained_since": None})
    f["next_try"], f["error"] = now + MARKS_RETRY_S, type(e).__name__
    if f["retained_since"] is None and c is not None:
        f["retained_since"] = now
    _FAIL[league] = f
    return _retained(c, f, now)


def letter_for(league, rid, side, letter):
    """The board's own letter for this record id and side: None when the board held the side (os-2), 'Lean' when
    mvlean-1 or cf-1 (calibration fallback) demoted it or n4s-1 found no positive edge on that side, else the letter
    unchanged."""
    if letter is None or not rid:
        return letter
    m = marks(league).get(rid)
    if not m or m.get("ln") not in (None, side):
        return letter
    if m.get("ga"):                              # ga-1: an opened letter - the base decision: held -> None, else Lean
        return None if m.get("b") else ("Lean" if letter in _LETTER_RANK else letter)
    if m.get("b") == "side":
        return None
    if (m.get("mr") or m.get("cr")) and letter in _LETTER_RANK:    # mvlean-1 / cf-1 (calibration fallback): Lean
        return "Lean"
    if (m.get("pe") is False or m.get("pb")) and m.get("ln") == side and letter in _LETTER_RANK:
        return "Lean"                            # n4s-1: no positive edge / pb-1: grade only excluding pushes -> Lean, 0U
    return letter


def standard(league, rid):
    """std-1 (sports/std_lines.py): {"n": the prop's standard number} on another line of the prop, {"g": letter} where the side pays less
    than a standard pick, {} otherwise."""
    return ((marks(league).get(rid) or {}).get("std") or {}) if rid else {}


def cal_unfitted(league, rid, side):
    """cf-1: True when the board marked this record id + side as a calibration-fallback Lean (x.cr, cal-mi parameters
    are the identity prior). Such a quote is never a slip leg (sports/slips/pool.py, slip_quality on the hub)."""
    if not rid:
        return False
    m = marks(league).get(rid)
    return bool(m and m.get("cr") and m.get("ln") in (None, side))


def featured(league, rid, side):
    """bp-1: True when the board featured this record id on this side."""
    m = marks(league).get(rid) if rid else None
    return bool(m and m.get("bp") and m.get("ln") == side)
