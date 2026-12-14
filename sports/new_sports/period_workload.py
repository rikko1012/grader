"""Private pregame comparison for CFB and NHL history-p1 offers.

The label is the observed period total. A prior full-game box is used only to
measure the workload regime in that same prior game. A new game's box is
never used as a forecast input. The caller first verifies the exact history,
timing and displayed control through period_model.history_pair.
"""

from __future__ import annotations

import math

from forecast_feedback import opportunity as op, period_receipts, single_offer

from . import period_model as proof, research, splits

VERSION = op.version(
    "period-workload-1",
    __file__,
    proof.__file__,
    op.__file__,
    research.__file__,
    splits.__file__,
    period_receipts.__file__,
    single_offer.__file__,
)
FOOTBALL = {
    **dict.fromkeys(("rec", "rec_yds", "rec_td", "longest_reception"), ("rec",)),
    **dict.fromkeys(("rush_td", "rush_yds", "longest_rush", "rush_att"), ("rush_att",)),
    **dict.fromkeys(
        ("pass_att", "pass_cmp", "pass_int", "pass_yds", "pass_td", "longest_completion"), ("pass_att",)
    ),
    **dict.fromkeys(("kicking_points", "extra_points", "field_goals"), ("field_goals", "extra_points")),
    **dict.fromkeys(("rush_rec_td", "first_td_scorer", "rush_rec_yds"), ("rush_att", "rec")),
    "pass_rush_yds": ("pass_att", "rush_att"),
}
HOCKEY = dict.fromkeys(
    ("first_goal_scorer", "faceoffs_won", "power_play_points", "penalty_minutes", "plus_minus", "minutes"),
    ("minutes", "shifts", "shots_on_goal"),
)
FIELDS = {"cfb": FOOTBALL, "nhl": HOCKEY}


def _kernel(series, binary):
    """Each series is one named workload measure on verified same-team games."""
    prior = [2 ** (-i / 4) for i in range(len(series))]
    expected = sum(a * x for a, (x, y) in zip(prior, series)) / sum(prior)
    weights = [
        2 ** (-i / 6) / (1 + abs(math.log1p(x) - math.log1p(expected))) for i, (x, _) in enumerate(series)
    ]
    effective = sum(weights) ** 2 / sum(w * w for w in weights)
    point = sum(w * y for w, (_, y) in zip(weights, series)) / sum(weights)
    if binary:
        point = (0.5 + point * effective) / (1 + effective)
    return point, {
        "matches": len(series),
        "typical": round(expected, 4),
        "effective": round(effective, 4),
        "point": round(point, 6),
    }


def estimate(rec, log, boxes):
    sport, stat, period = rec["sport"], rec["stat"], rec["scope"]
    measures = FIELDS.get(sport, {}).get(stat)
    if not measures or not proof.supported(sport, stat, period) or len(rec["players"]) != 1:
        return op.skip("unsupported_scope")
    team = rec["team_tag"] if sport == "cfb" else rec["team"]
    if not team:
        return op.skip("unverified_team")
    at = proof.instant(rec["as_of"])
    pid = rec["players"][0]
    lookup = {}
    for r in boxes:
        if (
            r.get("scope") != "full_game"
            or r.get("event_id") == rec["event"]
            or not proof.same_game_result(r, pid, sport, proof.SOURCES[sport], at)
        ):
            continue
        if r["event_id"] in lookup:
            return op.skip("conflicting_box_revisions")
        lookup[r["event_id"]] = r
    if len({g[0] for g in log}) != len(log):
        return op.skip("duplicate_observations")
    samples = {field: [] for field in measures}
    revisions, last = [], at
    for event, stamp, opponent, y in log:
        r = lookup.get(event)
        start = proof.instant(stamp)
        if (
            not r
            or start >= last
            or start != proof.instant(r["start"])
            or opponent != r["opponent"]
            or not proof.target(stat, y)
        ):
            return op.skip("history_revision_changed")
        last = start
        if str(r["team"]) != str(team):
            continue
        stats = r["stats"]
        if period == "full_game" and stat in stats and stats[stat] != y:
            return op.skip("outcome_mismatch")
        # Partial-game touchdowns, catches and yards come only from verified
        # period logs. Never create a reception, a target, or a no-score game.
        if period != "full_game" and stat in {"rec", "rec_td", "rush_td", "pass_td"}:
            if proof.number(stats.get(stat)) and y > stats[stat]:
                return op.skip("period_exceeds_total")
        revisions.append(r["_revision"])
        for field in measures:
            x = stats.get(field)
            if not proof.number(x) or x < 0 or (field != "minutes" and x != int(x)):
                continue
            if len(measures) == 1 and x == 0 and y != 0:
                return op.skip("contradictory_workload")
            samples[field].append((x, y))
    binary = stat in {"first_td_scorer", "first_goal_scorer"}
    # One component per workload field with its own matched sample. Avoid
    # selecting the better-looking component after seeing the results.
    parts = {
        field: _kernel(items, binary)
        for field, items in samples.items()
        if len(items) >= 3 and any(x > 0 for x, y in items)
    }
    if not parts:
        return op.skip("short_verified_workload", matches={k: len(v) for k, v in samples.items()})
    return op.estimate(
        sum(v for v, _ in parts.values()) / len(parts),
        components={k: v for k, (_, v) in parts.items()},
        source=proof.SOURCES[sport],
        condition="same_team_appearance",
        method="binary_jeffreys" if binary else "workload_kernel",
        period=period,
        history=op.digest(revisions),
        opponent=rec["opponent"],
        comparison="research_only",
    )
