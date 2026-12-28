"""Phase 4: Book-Beating Edge Signal Engine (sports/model/edge_signals.py).

Quantifies the 4 structural edges where bottom-up & latency-aware models beat
sportsbooks and fixed-payout DFS pick'em apps (PrizePicks / Underdog):
  1. Stale-Line / Sharp Steam Edge: DFS fixed line lags sharp no-vig consensus
     (Pinnacle, Kalshi, FanDuel, DraftKings) after a line or juice move.
  2. Injury Cascade / Teammate-Out Usage Edge: Confirmed pregame absence of a
     high-usage teammate shifts minutes & usage faster than DFS reprices.
  3. Game-Script / Blowout / Pace / B2B Edge: NBA spread >= 10 Q4 blowout clip,
     B2B fatigue, pace mismatch; NFL heavy-favorite run-heavy / underdog pass-heavy
     script adjustments.
  4. Soft-Market Bottom-Up Edge: Low-liquidity markets (Esports, Soccer, Tennis,
     NHL, NBA peripheral/combo stats) where bottom-up projection diverges from line.

Also tags 50-53% efficient lines with `coin_flip=True` so top letter grades only
fire on real structural edges instead of saturating the board with noise.

Flag-gated behind SPORTS_EDGE_SIGNALS=1 (default OFF).
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

EDGE_VERSION = "edge-sig-1"
_ON = ("1", "true", "yes", "on")

SOFT_MARKETS = frozenset({
    ("nba", "steals"), ("nba", "blocks"), ("nba", "stocks"), ("nba", "turnovers"),
    ("nba", "pra"), ("nba", "pr"), ("nba", "pa"), ("nba", "ra"),
    ("nfl", "pass_att"), ("nfl", "pass_cmp"), ("nfl", "pass_td"), ("nfl", "pass_int"),
    ("nfl", "rush_rec_yds"), ("nfl", "pass_rush_yds"),
    ("soccer", "shots"), ("soccer", "shots_on_target"), ("soccer", "tackles"), ("soccer", "saves"),
    ("tennis", "aces"), ("tennis", "double_faults"), ("tennis", "total_games"),
    ("nhl", "shots_on_goal"), ("nhl", "blocked_shots"), ("nhl", "saves"),
})

FORBIDDEN_POST_EVENT_KEYS = frozenset({
    "actual_minutes", "actual_snaps", "actual_stat", "actual_value",
    "final_score", "box_score", "settled_outcome",
})


class EdgeLeakError(ValueError):
    """Raised when post-event fields are passed into pregame edge scoring."""


def enabled() -> bool:
    return os.environ.get("SPORTS_EDGE_SIGNALS", "").strip().lower() in _ON


def _check_pregame(context: Dict[str, Any]) -> None:
    bad = FORBIDDEN_POST_EVENT_KEYS.intersection(context.keys())
    if bad:
        raise EdgeLeakError(f"Post-event keys forbidden in edge signals: {sorted(bad)}")


def american_to_implied(odds: float) -> float:
    """Convert American odds (e.g. -145, +120) to raw implied probability."""
    o = float(odds)
    if o < 0:
        return (-o) / (-o + 100.0)
    return 100.0 / (o + 100.0)


def novig_two_way(over_odds: float, under_odds: float) -> Dict[str, float]:
    """Remove vig proportionally from a two-way American odds quote."""
    po = american_to_implied(over_odds)
    pu = american_to_implied(under_odds)
    tot = po + pu
    if tot <= 0:
        return {"p_over": 0.5, "p_under": 0.5}
    return {"p_over": round(po / tot, 6), "p_under": round(pu / tot, 6)}


def stale_steam_edge(
    dfs_line: float,
    sharp_line: Optional[float] = None,
    sharp_p_over: Optional[float] = None,
    sharp_over_odds: Optional[float] = None,
    sharp_under_odds: Optional[float] = None,
    min_prob_edge: float = 0.04,
) -> Dict[str, Any]:
    """Detect when a fixed-payout DFS line lags sharp market consensus.

    Triggers when either:
      - Sharp consensus line has moved >= 0.5 away from the DFS line, OR
      - Sharp no-vig probability on Over or Under is >= 0.54 + min_prob_edge (58%+),
        well above 5/6-pick Flex break-even (~54.25%).
    """
    p_over = sharp_p_over
    if p_over is None and sharp_over_odds is not None and sharp_under_odds is not None:
        p_over = novig_two_way(sharp_over_odds, sharp_under_odds)["p_over"]

    line_diff = (float(sharp_line) - float(dfs_line)) if sharp_line is not None else 0.0
    prob_edge = 0.0
    side: Optional[str] = None

    if p_over is not None:
        p_o = float(p_over)
        p_u = 1.0 - p_o
        if p_o >= p_u:
            side = "over"
            prob_edge = p_o - 0.5425  # edge over 5/6-pick flex break-even
        else:
            side = "under"
            prob_edge = p_u - 0.5425
    elif abs(line_diff) >= 0.5:
        side = "over" if line_diff > 0 else "under"
        prob_edge = min(0.12, abs(line_diff) * 0.03)

    is_stale = (abs(line_diff) >= 0.5) or (prob_edge >= min_prob_edge)
    return {
        "stale_steam": is_stale,
        "side": side if is_stale else None,
        "line_diff": round(line_diff, 2),
        "sharp_p_over": round(float(p_over), 4) if p_over is not None else None,
        "flex_ev_edge": round(prob_edge, 4),
    }


def injury_cascade_adjustment(
    base_mean: float,
    teammate_absent_usage: float = 0.0,
    teammate_absence_confirmed: bool = False,
    projected_minutes_delta: float = 0.0,
    baseline_minutes: float = 30.0,
) -> Dict[str, Any]:
    """Bottom-up projection shift when a confirmed teammate absence opens usage/minutes.

    Only applies when `teammate_absence_confirmed` is True (pregame verified).
    Caps single-game cascade multiplier at +35% to prevent runaway estimates.
    """
    if not teammate_absence_confirmed or base_mean <= 0:
        return {"applied": False, "multiplier": 1.0, "delta": 0.0, "adjusted_mean": round(base_mean, 3)}

    usage_bump = max(0.0, min(0.20, float(teammate_absent_usage) * 0.65))
    min_base = max(10.0, float(baseline_minutes))
    min_bump = max(-0.15, min(0.25, float(projected_minutes_delta) / min_base))
    mult = min(1.35, max(0.85, 1.0 + usage_bump + min_bump))
    adj = base_mean * mult
    return {
        "applied": mult > 1.02,
        "multiplier": round(mult, 4),
        "delta": round(adj - base_mean, 3),
        "adjusted_mean": round(adj, 3),
    }


def game_script_adjustment(
    sport: str,
    stat: str,
    base_mean: float,
    spread: Optional[float] = None,      # negative = player's team is favored (e.g. -12.5)
    is_starter: bool = True,
    is_b2b: bool = False,
    expected_pace: Optional[float] = None,
    league_avg_pace: float = 99.5,
) -> Dict[str, Any]:
    """Adjust projection for blowout Q4 minutes clipping, B2B fatigue, pace, and NFL script."""
    sp = (sport or "").strip().lower()
    st = (stat or "").strip().lower()
    mult = 1.0
    notes: List[str] = []

    if sp == "nba":
        if spread is not None and abs(float(spread)) >= 10.0 and is_starter:
            # Heavy blowout risk clips starter Q4 minutes (~7% at 10pt spread up to 14% at 18pt)
            clip = min(0.14, 0.07 + (abs(float(spread)) - 10.0) * 0.00875)
            mult *= (1.0 - clip)
            notes.append(f"blowout Q4 clip ({-clip*100:.0f}%)")
        if is_b2b and is_starter:
            mult *= 0.96
            notes.append("B2B fatigue (-4%)")
        if expected_pace is not None and league_avg_pace > 0:
            pace_ratio = max(0.90, min(1.10, float(expected_pace) / float(league_avg_pace)))
            if abs(pace_ratio - 1.0) >= 0.02:
                mult *= pace_ratio
                notes.append(f"pace {pace_ratio:.2f}x")

    elif sp == "nfl" and spread is not None:
        s = float(spread)
        # Negative spread = team favored heavily -> run-heavy Q4 clock kill
        if s <= -7.5:
            if st in ("rush_att", "rush_yds"):
                mult *= 1.09
                notes.append("heavy favorite run script (+9%)")
            elif st in ("pass_yds", "pass_att", "pass_cmp", "rec", "rec_yds"):
                mult *= 0.93
                notes.append("heavy favorite pass suppression (-7%)")
        # Positive spread = heavy underdog -> pass-heavy trailing script
        elif s >= 7.5:
            if st in ("pass_yds", "pass_att", "pass_cmp", "rec", "rec_yds"):
                mult *= 1.07
                notes.append("underdog trailing pass script (+7%)")
            elif st in ("rush_att", "rush_yds"):
                mult *= 0.91
                notes.append("underdog run suppression (-9%)")

    adj = max(0.05, base_mean * mult)
    return {
        "applied": abs(mult - 1.0) >= 0.02,
        "multiplier": round(mult, 4),
        "delta": round(adj - base_mean, 3),
        "adjusted_mean": round(adj, 3),
        "notes": notes,
    }


def evaluate_edge(
    sport: str,
    stat: str,
    line: float,
    base_mean: float,
    calibrated_p_best: float,
    best_side: str,
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Run all 4 structural edge detectors and produce a unified edge profile + plain-English Why."""
    ctx = dict(context or {})
    _check_pregame(ctx)

    sp = (sport or "").strip().lower()
    st = (stat or "").strip().lower()

    steam = stale_steam_edge(
        dfs_line=line,
        sharp_line=ctx.get("sharp_line"),
        sharp_p_over=ctx.get("sharp_p_over"),
        sharp_over_odds=ctx.get("sharp_over_odds"),
        sharp_under_odds=ctx.get("sharp_under_odds"),
    )
    cascade = injury_cascade_adjustment(
        base_mean=base_mean,
        teammate_absent_usage=float(ctx.get("teammate_absent_usage") or 0.0),
        teammate_absence_confirmed=bool(ctx.get("teammate_absence_confirmed")),
        projected_minutes_delta=float(ctx.get("projected_minutes_delta") or 0.0),
        baseline_minutes=float(ctx.get("baseline_minutes") or 30.0),
    )
    script = game_script_adjustment(
        sport=sp,
        stat=st,
        base_mean=cascade["adjusted_mean"],
        spread=ctx.get("spread"),
        is_starter=bool(ctx.get("is_starter", True)),
        is_b2b=bool(ctx.get("is_b2b", False)),
        expected_pace=ctx.get("expected_pace"),
        league_avg_pace=float(ctx.get("league_avg_pace") or 99.5),
    )

    adj_mean = script["adjusted_mean"]
    is_soft = (sp, st) in SOFT_MARKETS or sp in ("cs2", "lol", "dota2", "valorant")
    soft_edge = is_soft and abs(adj_mean - line) / max(1.0, abs(line)) >= 0.08

    tags: List[str] = []
    reasons: List[str] = []
    score = 0.0

    if steam["stale_steam"]:
        tags.append("stale_steam")
        score += 3.0 + max(0.0, steam["flex_ev_edge"] * 25.0)
        reasons.append(f"DFS line lags sharp consensus ({steam['line_diff']:+.1f})")
    if cascade["applied"]:
        tags.append("injury_cascade")
        score += 2.5 + abs(cascade["multiplier"] - 1.0) * 15.0
        reasons.append(f"teammate out boosts projection {(cascade['multiplier']-1)*100:+.0f}%")
    if script["applied"]:
        tags.append("game_script")
        score += 1.5 + abs(script["multiplier"] - 1.0) * 12.0
        reasons.extend(script["notes"])
    if soft_edge:
        tags.append("soft_market")
        score += 1.8
        reasons.append("soft market bottom-up divergence")

    p_best = float(calibrated_p_best)
    # Coin-flip filter: < 55.5% with no structural edge is noise, never a top grade
    coin_flip = (p_best < 0.555) and (len(tags) == 0)
    if p_best >= 0.59 and not coin_flip:
        tier = "A+" if (p_best >= 0.62 and len(tags) >= 1) else "A"
    elif p_best >= 0.565 and not coin_flip:
        tier = "B+"
    elif p_best >= 0.545 and not coin_flip:
        tier = "B"
    elif p_best >= 0.53:
        tier = "Lean"
    else:
        tier = "Pass"

    diff = adj_mean - line
    why_tail = ("; " + ", ".join(reasons)) if reasons else "; efficient market line"
    why = f"Projected {adj_mean:.1f} vs {line:g} line ({diff:+.1f}) — {best_side.title()} {p_best*100:.1f}%{why_tail}."

    return {
        "edge_version": EDGE_VERSION,
        "adjusted_mean": round(adj_mean, 3),
        "edge_tags": tags,
        "edge_score": round(score, 3),
        "coin_flip": coin_flip,
        "recommended_tier": tier,
        "why": why,
        "components": {"steam": steam, "cascade": cascade, "script": script},
    }
