"""Pregame situation splits for an individual, with a single pooled contrast.

Never change the base projection, its distribution or its permission to fund
a pick. The optional comparison needs both observed controls and comparable
situations. It does not estimate causal effects of a teammate's absence.
"""
from __future__ import annotations

import history_point
from . import edge_signals as edge
from .espn_features import OUT_STATUSES


def _absences(reports):
    latest = {}
    for row in reports:
        at, pid = edge._clock(row["observed_at"]), row["player_id"]
        status = row["status"].casefold() if row["confirmed"] is True else ""
        state = True if status in OUT_STATUSES else False if status in ("available", "active") else None
        previous = latest.get(pid)
        if previous is None or at > previous[0]:
            latest[pid] = at, state
        elif at == previous[0] and state != previous[1]:
            latest[pid] = at, None
    return {p: v[1] for p, v in latest.items()}


def _features(target, receipt, cutoff):
    edge._require(type(receipt) is dict and receipt.keys() <= {"as_of", "script", "injuries"},
                  "unexpected_situation_fields")
    at = receipt["as_of"]
    edge._require(edge._clock(at) <= edge._clock(cutoff)
                  and edge._clock(at) < edge._clock(target["start_utc"]), "late_situation")
    ctx = {k: v for k, v in receipt.items() if k != "as_of"}
    info = edge.contextual(target, at, ctx)
    out = {}
    for pid, value in _absences(ctx.get("injuries", [])).items():
        if value is not None:
            out[("absence", pid)] = value
    script, tags = ctx.get("script", {}), info["edge_tags"]
    if script:
        edge._require(script["source"] in ("espn_pickcenter", "espn", "player_box", "team_pregame_release",
                                           "official_schedule", "pregame_model"), "unknown_script_source")
        if "spread" in script:
            threshold = "blowout" if target["sport"] == "nba" else "game_script"
            s = script["spread"]
            out[threshold] = (1 if s > 0 else -1) if any(t in tags for t in (
                "blowout", "pass_script", "run_script")) else 0
        if target["sport"] == "nba":
            if "last_start_utc" in script:
                out["back_to_back"] = "back_to_back" in tags
            if "expected_pace" in script:
                out["pace"] = (1 if script["expected_pace"] > script["league_avg_pace"] else -1
                               ) if "pace" in tags else 0
    return out


def contrast(without, with_):
    """Signed difference with shrinkage based on the smaller effective sample."""
    a, b = len(without), len(with_)
    if min(a, b) < 3:
        return None
    effective = 2 * a * b / (a + b)
    return (sum(without)/a - sum(with_)/b) * effective / (effective + 8)


def compare(target, receipt, as_of, ordered, base):
    """ordered contains exact verified (game, stat value), newest to oldest."""
    if not edge.enabled() or target["sport"] not in ("nba", "nfl"):
        return
    current = _features(target, receipt, as_of)
    active = {k: v for k, v in current.items() if v}
    if not active:
        return
    matching, controls, weights = [], [], [0., 0.]
    for i, (g, value) in enumerate(ordered):
        prior = g.get("pregame")
        if not prior:
            continue
        historical = dict(target, event_id=g["event_id"], start_utc=g["start_utc"])
        then = _features(historical, prior, g["start_utc"])
        # Missing data and partial combinations cannot stand for a control.
        if any(k not in then for k in active):
            continue
        if all(then[k] == v for k, v in active.items()):
            matching.append(value)
            weights[0] += history_point.WEIGHTS[i]
        elif all(not then[k] for k in active):
            controls.append(value)
            weights[1] += history_point.WEIGHTS[i]
    diff = contrast(matching, controls)
    if diff is None:
        return
    # The base already includes similar games. Shift only the control share.
    # Leave unlabelled games unchanged. Never stack correlated multipliers.
    delta = diff * weights[1] / sum(history_point.WEIGHTS[:len(ordered)])
    adjusted = base + delta
    if not target["stat"].endswith("_yds") and target["stat"] not in (
            "longest_reception", "longest_rush", "first_5_rush", "longest_completion", "yards_per_carry"):
        adjusted = max(0., adjusted)
    labels = sorted({k[0] if type(k) is tuple else k for k in active})
    return dict(model="condition-split-1", factors=labels, matching=len(matching), controls=len(controls),
                matching_mean=round(sum(matching)/len(matching), 4),
                control_mean=round(sum(controls)/len(controls), 4),
                delta=round(adjusted-base, 4), adjusted_mean=round(adjusted, 4),
                why=f"Compared {len(matching)} similar games with {len(controls)} games under ordinary conditions."
                    " This comparison cannot establish cause or a betting advantage.")
