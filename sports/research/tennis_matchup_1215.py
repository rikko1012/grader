"""Read-only baseline diagnosis and input counts. Never generates a hypothetical past forecast.

python -m sports.research.tennis_matchup_1215 PATH_TO_CAPTURE_FOLDER
"""

from __future__ import annotations

import gzip
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

from forecast_feedback import opportunity as op
from sports.projection_candidates.tennis_matchup import (
    FIELDS,
    MARKETS,
    _baseline_counts,
    counts,
)


def _read(path):
    with gzip.open(path) as handle:
        return json.load(handle)


def _summary(rows):
    return {
        "decisions": len(rows),
        "events": len({r["event_id"] for r in rows}),
        "wins": sum(r["outcome"] == r["side"] for r in rows),
        "mean_predicted": round(sum(r["p_side"] for r in rows) / len(rows), 6) if rows else None,
    }


def controls(pages):
    """Select the first pregame control before asking if it was reviewed."""
    first = {}
    for r in sorted(pages, key=lambda r: (op.ts(r["made_at"]), r["pos"])):
        if (
            not r.get("identity_ok")
            or not r["player_id"]
            or not r["event_id"]
            or r["stat"] not in MARKETS.get(r["scope"], ())
            or op.ts(r["made_at"]) >= op.ts(r["start"])
            or r["scope"] != r.get("history_scope")
        ):
            continue
        key = tuple(r[k] for k in ("event_id", "player_id", "scope", "stat", "platform"))
        first.setdefault(key, r)
    groups = defaultdict(list)
    for r in first.values():
        if (
            not r.get("review_id")
            or not r["reviewed"]
            or r["outcome"] not in {"over", "under"}
            or not r["known_at"]
            or not op.ts(r["known_at"]) > op.ts(r["start"])
            or r["side"] not in ("over", "under")
            or r["actual"] is None
            or (r["actual"] - r["line"]) * (1 if r["outcome"] == "over" else -1) <= 0
        ):
            continue
        observed = _baseline_counts(dict(r, context_used={"best_of": r.get("best_of")}))
        if not observed:
            continue
        gap = observed[1 if r["side"] == "over" else 0] == 0
        groups["all"].append(r)
        if r.get("grade") != "A+":
            continue
        groups["A+"].append(r)
        if gap:
            groups["A+_no_observed_opposite"].append(r)
            groups["A+_gap_" + r["scope"] + "_" + r["stat"]].append(r)
        if r["scope"] == "full_game" and r["stat"] == "games_won":
            groups["A+_match_games_won"].append(r)
    return {k: _summary(v) for k, v in groups.items()}


def available(path, cutoff, exclude):
    """Count support using only complete stat groups and the then-visible event revision."""
    visible = {}
    with gzip.open(path) as handle:
        for line in handle:
            rev, _, data = json.loads(line)
            if (
                data["event_id"] == exclude
                or not data.get("known_at")
                or not data.get("observed_at")
                or max(op.ts(data["known_at"]), op.ts(data["observed_at"])) > cutoff
            ):
                continue
            key = tuple(data.get(k) for k in ("kind", "event_id", "participant_id", "scope", "stat"))
            rank = op.ts(data["known_at"]), rev
            if key not in visible or rank > visible[key][:2]:
                visible[key] = (*rank, data)
            elif rank == visible[key][:2] and visible[key][2] != data:
                raise ValueError("conflicting input revision")
    events = {k[1]: x[2] for k, x in visible.items() if k[0] == "event" and x[2]["status"] == "final"}
    inputs = defaultdict(dict)
    for (kind, eid, player, scope, stat), (_, _, r) in visible.items():
        if kind != "stat" or eid not in events:
            continue
        game = events[eid]
        if (
            not r["final"]
            or r["unit"] != "count"
            or r["participation"] != "played"
            or r["source"] != game["start_source"]
            or r["source_ref"] != eid.split(":")[-1]
            or not cutoff - 365 * 86400
            <= op.ts(game["start_utc"])
            < min(
                op.ts(r["observed_at"]),
                op.ts(r["known_at"]),
                op.ts(game["known_at"]),
                op.ts(game["observed_at"]),
            )
        ):
            continue
        inputs[player, eid][scope, stat] = r["value"]
    supported = defaultdict(Counter)
    sums = defaultdict(Counter)
    scores = defaultdict(list)
    for (player, _), parts in inputs.items():
        if ("full_game", "games_won") in parts:
            scores[player].append(parts["full_game", "games_won"])
        for arm, (scope, stats) in FIELDS.items():
            row = [parts.get((scope, key)) for key in stats]
            if counts(arm, row, False) is not None:
                supported[player][arm] += 1
                if arm == "service":
                    sums[player].update(dict(zip(stats, row)))
    return {
        "complete_player_matches": dict(sum(supported.values(), Counter())),
        "players_with_sets": sum(c["sets"] > 0 for c in supported.values()),
        "players_with_service": sum(c["service"] > 0 for c in supported.values()),
    }, {p: dict(supported[p], points=sums[p], game_scores=sorted(scores[p])) for p in supported}


def diagnose(root):
    pages = [r for page in sorted((root / "exp-pairs-tennis").glob("*.json.gz")) for r in _read(page)["rows"]]
    (case,) = _read(root / "why-tennis-2026-12-13.gz")
    players = {
        r["player_id"]
        for r in pages
        if r["event_id"] == case["event_id"]
        and op.ts(r["made_at"]) <= op.ts(case["made_at"])
        and r["identity_ok"]
    }
    if len(players) != 2 or case["player_id"] not in players:
        raise ValueError("unproven pair")
    coverage, profiles = {}, {}
    for comp in ("atp_challenger", "wta125", "atp", "wta"):
        path = root / f"PG05C-tennis-{comp}.jsonl.gz"
        coverage[comp], detail = available(path, op.ts(case["made_at"]), case["event_id"])
        if comp == case["competition"]:
            profiles = {p: detail[p] for p in sorted(players)}
    return {
        "archived_rows": len(pages),
        "first_controls": controls(pages),
        "input_cutoff": case["made_at"],
        "observed_inputs": coverage,
        "case": profiles,
    }


if __name__ == "__main__":
    print(json.dumps(diagnose(Path(sys.argv[1])), indent=2, sort_keys=True))
