"""sm3: anchored residual layer for NBA and NFL sm-1 chances (Gemini's formulas, sm3-1; where and how it is served, sm3-2).

The formulas (adjust_probs) were fitted on graded props through 2026-11-13 and tested on Nov 14 - 20 against the RAW sm-1 chance.
Members never see that raw chance: cal-mi-1 (NBA) and pa-1b (NFL) correct it first. sm3-2 is the same layer measured and served
against the chance members do see:

  * LIVE says which stats use it. The others keep their formula here, unused, with the result that keeps them off.
  * The saved sm-1 forecast never changes. The layer moves only the shown chance, in front of cal-mi (cal.adjust, ps3=): cal-mi's
    parameters for a live stat are refitted on the sm3 chance (fit_blocks) and kept beside today's, so nothing is corrected twice
    and a stat that is not live, or SPORTS_SM3_RESIDUAL=0, reads exactly what it read before.
  * The holds (role, unsupported, certain, ratio) and every version mark still read the raw forecast.

Inputs, the same at serving and in the daily fit: the days of rest saved with the forecast, and for points the player's average of THIS
season before the game and his last five games played (what the formula was fitted on; not the last 82 games across seasons).

Rollback without deploy: SPORTS_SM3_RESIDUAL=0. Measured numbers: MODEL_VERSIONS.md.
"""
from __future__ import annotations

import bisect
import functools
import json
import math
import os
from pathlib import Path

VERSION = "sm3-2"
NBA_STATS = ("assists", "points", "rebounds", "threes")
NFL_STATS = ("pass_yds", "rec", "rec_yds", "rush_att", "rush_yds")
# On / off per market, against what members see today (settled PrizePicks + Underdog lines Nov 22 - Dec 21, MODEL_VERSIONS.md).
LIVE = {
    ("nba", "assists"): True,      # letters 537/983 (54.6%) -> 577/1017 (56.7%)
    ("nba", "points"): True,       # shown sides 1386/2762 (50.2%) -> 1391/2717 (51.2%), better log loss; no letters (sel-1)
    ("nba", "rebounds"): False,    # letters 720/1218 (59.1%) -> 435/762 (57.1%): a plain shrink, which cal-mi fits itself
    ("nba", "threes"): False,      # letters 954/1573 (60.6%) -> 744/1209 (61.5%), worse log loss: a plain shrink too
    ("nfl", "pass_yds"): False,    # NFL, all five: favoured side 2507 -> 2471 of 4793, letters 179/315 -> 42/68
    ("nfl", "rec"): False,
    ("nfl", "rec_yds"): False,
    ("nfl", "rush_att"): False,
    ("nfl", "rush_yds"): False,
}
DEFAULT_PATH = Path(__file__).resolve().parent / "artifacts" / "cal_sm3_default.json"
P_EPS = 1e-6
MINUTE = 16                                              # "2026-12-22T03:00": some sources leave the seconds out, and "03:00Z" sorts after "03:00:00Z"


def enabled() -> bool:
    """SPORTS_SM3_RESIDUAL (default ON on the sports service via scout_flags; =0 = every output as before the layer)."""
    return os.environ.get("SPORTS_SM3_RESIDUAL", "0").strip().lower() in ("1", "true", "yes", "on")


def on(league, stat) -> bool:
    return enabled() and LIVE.get((league, stat), False)


def _finite(v) -> float | None:
    if v is None:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def adjust_probs(league: str, stat: str, line: float, row: dict | None,
                 po: float, pu: float, pp: float) -> tuple[float, float, float, bool]:
    """Apply the sm3-1 anchored residual adjustment to conditional P(Over | no push), preserving P(push).

    Returns (po_new, pu_new, pp, applied).
    """
    lg = (league or "").lower()
    st = (stat or "").lower()
    dec = float(po) + float(pu)
    if dec <= 1e-6:
        return float(po), float(pu), float(pp), False
    p_cond = min(max(float(po) / dec, 1e-4), 1.0 - 1e-4)
    z = math.log(p_cond / (1.0 - p_cond))
    r = row if isinstance(row, dict) else {}
    ln = float(line)

    if lg == "nba":
        if st == "assists":
            rest = _finite(r.get("rest_days"))
            rest_f = min(max(rest, 0.0), 7.0) if rest is not None else 2.0
            z_new = 0.35000 * z + 0.40497 - 0.06126 * ln - 0.09066 * rest_f
        elif st == "points":
            rest = _finite(r.get("rest_days"))
            rest_f = min(max(rest, 0.0), 7.0) if rest is not None else 2.0
            szn = _finite(r.get("szn_pts"))
            l5 = _finite(r.get("l5_pts"))
            szn_diff = (szn - ln) if szn is not None else 0.0
            form_trend = (l5 - szn) if (l5 is not None and szn is not None) else 0.0
            z_new = 0.35000 * z + 0.19492 - 0.04877 * szn_diff - 0.09852 * rest_f - 0.02584 * form_trend
        elif st == "rebounds":
            z_new = 0.40800 * z
        elif st == "threes":
            z_new = 0.50588 * z
        else:
            return float(po), float(pu), float(pp), False
    elif lg == "nfl" and st in NFL_STATS:
        prior = _finite(r.get("prior_n"))
        prior_n = max(prior, 0.0) if prior is not None else 20.0
        z_new = 0.20000 * z + 0.25673 - 0.00847 * prior_n
    else:
        return float(po), float(pu), float(pp), False

    p_new = 1.0 / (1.0 + math.exp(-max(min(z_new, 20.0), -20.0)))
    return p_new * dec, (1.0 - p_new) * dec, float(pp), True


# ------------------------------------------------------------------------------------------------------- inputs (serving)
def _season_start(start_utc, back=0):
    y = int(start_utc[:4])
    return f"{(y if int(start_utc[5:7]) >= 9 else y - 1) - back}-09-01"


def _form(points, season):
    """Points of the games played before this one, newest first, the first `season` of them this season -> the two points
    inputs, or {} for a player with no game this season (points then stays as before)."""
    if not season:
        return {}
    last = points[:5]
    return {"szn_pts": sum(points[:season]) / season, "l5_pts": sum(last) / len(last)}


def row_inputs(league, row, games, forecasts, start_utc):
    """What the layer needs for one market row, or None (not live, no PrizePicks / Underdog main line, no forecast, or
    points without a game this season). games: snapshots.player_games, newest first."""
    if not on(league, row.get("stat")) or not start_utc:
        return None
    try:
        return _row_inputs(row, games, forecasts, start_utc)
    except (AttributeError, KeyError, TypeError, ValueError):   # never breaks a snapshot: the row shows the previous chance
        return None


def _row_inputs(row, games, forecasts, start_utc):
    from . import nflpa
    quotes = row.get("quotes") or []
    lines = sorted({x for q in quotes if nflpa.is_main(q) for x in [_finite(q.get("line"))] if x is not None})
    rest = None
    for q in quotes + (row.get("alternates") or []):
        f = (forecasts.get(q.get("forecast_id") or "") or {})
        rest = next((x.get("value") for x in (f.get("detail") or {}).get("factors") or [] if x.get("id") == "rest_days"), None)
        if rest is not None:
            break
    if not lines:
        return None
    out = {"lines": lines, "rest_days": _finite(rest)}
    if row["stat"] == "points":
        since = _season_start(start_utc)
        played = [(g["start_utc"], v) for g in games or () if g["start_utc"][:MINUTE] < start_utc[:MINUTE]
                  and g.get("season_type") != "preseason" and g.get("participation") == "played"
                  for v in [_finite((g.get("values") or {}).get("points"))] if v is not None]
        form = _form([v for _, v in played], sum(at >= since for at, _ in played))
        if not form:
            return None
        out.update((k, round(v, 4)) for k, v in form.items())
    return out


def chance(league, stat, line, inputs, po, pu):
    """The sm3 P(Over | no push) at one quote, or None (the previous chance is shown). The formula's own-line terms are read
    at the row's nearest main line (the lines it was fitted on): an alternate or a rung differs from it only by its own raw chance."""
    line = _finite(line)
    if not inputs or line is None or po is None or pu is None or not on(league, stat):
        return None
    near = min(inputs["lines"], key=lambda x: (abs(x - line), x))
    a, b, _, done = adjust_probs(league, stat, near, inputs, po, pu, 0.0)
    return min(max(a / (a + b), P_EPS), 1 - P_EPS) if done else None


# ------------------------------------------------------------------------------------------- cal-mi on the sm3 chance (daily fit)
def attach(rows, icon, hcon):
    """Set r["ps3"] on every settled row of a live market whose inputs are known (cal.rows_from_learning rows). icon: the
    forecast record (rest days, player, start as saved at forecast time). hcon: the forecast job's game history. -> rows set."""
    from . import cal
    want = [r for r in rows if LIVE.get((r["league"], r["stat"]))]
    if not want or icon is None:
        return 0
    logs = _season_points(hcon, min(r["forecast_at"] for r in want)) if hcon is not None else {}
    n = 0
    with cal.input_batch(icon) as reader:
        for r in want:
            x = reader.execute("SELECT row_json FROM inputs WHERE forecast_id = ?", (r["fid"],)).fetchone()
            try:
                saved = json.loads(x[0]) if x and x[0] else None
            except ValueError:
                saved = None
            if not isinstance(saved, dict):
                continue
            inp = {"rest_days": _finite(saved.get("rest_days"))}
            if r["stat"] == "points":
                starts, pts = logs.get(saved.get("player_id"), ((), ()))
                at = saved.get("start_utc") or r["forecast_at"]
                lo, hi = bisect.bisect_left(starts, _season_start(at)), bisect.bisect_left(starts, at[:MINUTE])
                form = _form(pts[max(0, min(lo, hi - 5)):hi][::-1], hi - lo)
                if not form:
                    continue
                inp.update(form)
            a, b, _, done = adjust_probs(r["league"], r["stat"], r["line"], inp, r["ps"], 1 - r["ps"], 0.0)
            if done:
                r["ps3"] = min(max(a / (a + b), P_EPS), 1 - P_EPS)
                n += 1
    return n


def _season_points(hcon, first):
    """{player id: ([start, ...], [points, ...])} in start order: played games from the season before `first` on, no preseason."""
    out = {}
    for pid, start, pts in hcon.execute(
            "SELECT p.player_id, g.start_utc, p.pts FROM games g JOIN nba_pg p ON p.game_id = g.game_id WHERE g.league = 'nba' "
            "AND g.start_utc >= ? AND COALESCE(g.season_type, '') != 'preseason' AND p.played = 1 AND p.pts IS NOT NULL "
            "ORDER BY g.start_utc", (_season_start(first, 1),)):
        a, b = out.setdefault(pid, ([], []))
        a.append(start[:MINUTE])
        b.append(float(pts))
    return out


def fit_blocks(rows, today=None):
    """cal-mi's parameters for the live markets, fitted with their sm3 chance as the input: the exact cal-mi fit (league level
    pooled with the raw chances of the other stats, then the stat). -> ({market: block}, {market: check}).
    today = {forecast id: the walk-forward chance shown without the layer} (cal.walk on the raw chances): each block is then
    checked against it on the same settled rows, day by day, and is "on" unless it is measurably worse. No today = no check."""
    from . import cal
    leagues = {r["league"] for r in rows if r.get("ps3") is not None}
    cohort = [r for r in rows if r["league"] in leagues and
              (r.get("ps3") is not None or not LIVE.get((r["league"], r["stat"])))]
    raw = [r["ps"] for r in cohort]
    try:                                                 # in place: a copy of every row does not fit the daily job's memory cap
        for r in cohort:
            if r.get("ps3") is not None:
                r["ps"] = r["ps3"]
        fitted = cal.fit_params(cohort) if cohort else {}
        scored = [(r, q) for r, q, _, _ in cal.walk(cohort) if r.get("ps3") is not None and q is not None] if today else []
    finally:
        for r, ps in zip(cohort, raw):
            r["ps"] = ps
    checks, out = _against_today(scored, today or {}), {}
    for k, p in fitted.items():
        if LIVE.get(tuple(k.split(":"))):
            c = checks.get(k) or {"on": True, "verdict": "not checked"}
            out[k] = {"v": VERSION, "on": c["on"], "M": [round(x, 6) for x in p["M"]], "S": [round(x, 6) for x in p["S"]],
                      **{x: p[x] for x in ("n_M", "n_S", "level_M", "level_S", "prov_M", "prov_S")}, "verdict": c["verdict"]}
    return out, checks


def _against_today(scored, today):
    """{market: the layer's log loss against the chance it replaces, 95% interval by game}. "on" is False only when the
    whole interval is above 0 (worse); fewer than cal.MIN_EVAL shared rows = no verdict, it stays on."""
    from . import cal, evaluate
    by = {}
    for r, q in scored:
        if today.get(r["fid"]) is not None:
            by.setdefault(f"{r['league']}:{r['stat']}", []).append((r, q, today[r["fid"]]))
    out = {}
    for k, xs in sorted(by.items()):
        loss = [math.log(max(b if r["hit"] else 1 - b, P_EPS)) - math.log(max(a if r["hit"] else 1 - a, P_EPS)) for r, a, b in xs]
        mean, lo, hi = evaluate.boot_mean(loss, [r["event"] for r, _, _ in xs])
        bad = len(xs) >= cal.MIN_EVAL and lo > 0
        wins = [sum((p > 0.5) == bool(r["hit"]) for r, p in ((x[0], x[i]) for x in xs)) for i in (2, 1)]
        out[k] = {"scored": len(xs), "props": len(xs), "games": len({r["event"] for r, _, _ in xs}),
                  "days": len({cal.game_day(r["forecast_at"]) for r, _, _ in xs}), "on": not bad,
                  "verdict": "worse than today" if bad else "better than today" if hi < 0 else "no worse than today",
                  "why": f"log loss {mean:+.5f} [{lo:+.5f}, {hi:+.5f}] against today's chance, favoured side {wins[0]} -> {wins[1]} of {len(xs)}"}
    return out


def block_ok(b):
    from . import cal
    return (isinstance(b, dict) and b.get("v") == VERSION and isinstance(b.get("on"), bool)
            and cal._theta_ok(b.get("M"), 3) and cal._theta_ok(b.get("S"), 2))


@functools.lru_cache(maxsize=1)
def defaults():
    """The committed start, {market: {"M", "S"}}: what refitting cal-mi on the sm3 chance ADDS to its parameters."""
    from . import cal
    try:
        obj = json.loads(DEFAULT_PATH.read_text(encoding="utf-8"))
        if obj["version"] == VERSION and obj["sha"] == cal._sha(obj["add"]):
            return {k: b for k, b in obj["add"].items() if cal._theta_ok(b.get("M"), 3) and cal._theta_ok(b.get("S"), 2)}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return {}


def block(market, params):
    """The parameters served for one market's sm3 chance: the daily fit's (kept in the market's cal-mi entry), else - from a
    release to the first daily fit - the market's own cal-mi parameters plus the committed difference, so production's own
    weight on the sportsbooks stays. None = its daily check found it worse than the chance it replaces twice in a row, or
    nothing valid: the market shows its chance without the layer."""
    b = (params or {}).get("sm3")
    if block_ok(b):
        return b if b["on"] else None
    d = defaults().get(market)
    if not d or not params:
        return None
    return dict(params, v=VERSION, **{m: [x + y for x, y in zip(params[m], d[m])] for m in ("M", "S")})
