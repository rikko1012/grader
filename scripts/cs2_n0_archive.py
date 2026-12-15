"""Offline visibility of newer maps against a saved board. Never a grade or accuracy replay."""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from scripts import cs2_n0_preview as check


def _ts(x):
    d = datetime.fromisoformat(x)
    check._require(d.tzinfo is not None, "undated fixture")
    return d.timestamp()


def _map(rows):
    teams = {x["team"] for x in rows}
    if len(teams) != 2 or len(rows) != 10 or len({x["player"] for x in rows}) != 10:
        return None
    scores = {}
    for team in teams:
        squad = [x for x in rows if x["team"] == team]
        if len(squad) != 5 or any(x["opp"] not in teams - {team} for x in squad):
            return None
        if any(
            any(type(x[k]) is not int or x[k] < 0 for k in ("k", "own", "opp_score"))
            or (x["hs"] is not None and (type(x["hs"]) is not int or not 0 <= x["hs"] <= x["k"]))
            for x in squad
        ):
            return None
        score = {(x["own"], x["opp_score"]) for x in squad}
        if len(score) != 1 or sum(next(iter(score))) <= 0:
            return None
        scores[team] = score.pop()
    a, b = scores.values()
    return scores if a == b[::-1] else None


def _visible(data, ranks, snapshot):
    by_match = defaultdict(lambda: defaultdict(list))
    for row in data["rows"]:
        x = dict(zip(data["cols"], row, strict=True))
        by_match[x["match"]][x["map_no"]].append(x)
    saved = by_match[check.MATCH]
    fixture = {idx: _map(rs) for idx, rs in saved.items()}
    check._require(all(x["date"] == check.DAY for rs in saved.values() for x in rs), "recorded match moved")
    check._loss_evidence({x["team"] for rs in saved.values() for x in rs}, ranks, fixture)
    after = Counter()
    player, opponent = Counter(), Counter()
    for maps in by_match.values():
        rows = [x for rs in maps.values() for x in rs]
        dates = {r["date"] for r in rows}
        if len(dates) != 1 or min(dates) <= check.DAY:
            continue
        after["later_fixtures"] += 1
        day = date.fromisoformat(dates.pop())
        clubs = {r["team"] for r in rows}
        if (
            day > snapshot
            or len(clubs) != 2
            or not all(_map(rs) for rs in maps.values())
            or sorted(maps) != list(range(1, len(maps) + 1))
        ):
            after["incomplete"] += 1
            continue
        after["complete"] += 1

        def top(d, clubs=clubs):
            return all(1 <= ranks.get((d.isoformat(), tid), 9999) <= 200 for tid in clubs)

        if top(day):
            after["matchday_both_top"] += 1
        # Include the previous snapshot as the current day may not have been posted at fetch time.
        if not all(top(day + timedelta(days=i)) for i in range(-1, (snapshot - day).days + 1)):
            continue
        after["always_both_top"] += 1
        after["visible_maps"] += len(maps)
        for tid in clubs:
            opponent[tid] += len(maps)
        player.update(r["player"] for r in rows)
    return after, player, opponent


def report(incident, export, ranks, board):
    s = check.status(incident)
    refused = s["last_refused"]
    ranking = {(d, t): r for d, t, r, _ in ranks["rows"]}
    check._require(len(ranking) == len(ranks["rows"]), "ambiguous ranking snapshot")
    latest = date.fromisoformat(max(d for d, _ in ranking))
    stamp = board["stamp"]
    check._require(
        stamp > refused["at"] and datetime.fromtimestamp(stamp, UTC).date() > latest,
        "board must follow the saved diagnosis and ranking dates",
    )
    after, by_player, by_team = _visible(export, ranking, latest)
    clubs = defaultdict(list)
    for tid, (name, _country) in export["teams"].items():
        clubs[name].append(int(tid))
    coverage = Counter()
    groups = defaultdict(Counter)
    players = set()
    seen = set()
    for row in board["board"]["records"]:
        if row.get("sport") != "cs2":
            continue
        p, event, offer, market = row["player"], row["event"], row["offer"], row["market"]
        key = (
            offer["platform"],
            offer["offer_id"],
            p["id"],
            event["id"],
            market["stat"],
            market["period"],
            offer["line"],
        )
        if key in seen:
            continue
        seen.add(key)
        if (
            not event["id"].startswith("hltv:")
            or event["status"] != "scheduled"
            or not _ts(offer["seen_at"]) <= stamp < min(_ts(event["start_utc"]), _ts(event["lock_utc"]))
            or export["players"].get(str(p["id"])) != p["name"]
            or set(event["teams"]) != {p["team"], p["opponent"]}
            or len(clubs[p["team"]]) != 1
            or len(clubs[p["opponent"]]) != 1
        ):
            coverage["unverified"] += 1
            continue
        pm = by_player[p["id"]]
        om = by_team[clubs[p["opponent"]][0]]
        players.add(p["id"])
        for bucket in (coverage, groups[market["period"] + "_" + market["stat"]]):
            bucket.update(
                offers=1,
                player_maps_visible=int(pm > 0),
                opponent_maps_visible=int(om > 0),
                either_side=int(pm + om > 0),
                both_sides=int(pm > 0 and om > 0),
            )
    return {
        "mode": "archive_visibility_only",
        "control_sha": check.BASE,
        "control_matches": check.PRE + check.LATE,
        "frozen_since": datetime.fromtimestamp(s["evaluated_at"], UTC).isoformat(),
        "age_at_board_hours": round((stamp - s["evaluated_at"]) / 3600, 2),
        "rejected_sha": refused["new_sha"],
        "carry_sha_at_that_refusal": check._hash([refused["new_sha"], [], [check.MATCH]]),
        "named_loss": check.MATCH,
        "verified_maps": 2,
        "rank_dec3": {8536: 148, 12152: 198},
        "rank_dec4": {8536: 146, 12152: 201},
        "newer_export_through": latest.isoformat(),
        "newer_matches": after,
        "coverage": coverage,
        "by_market": dict(groups),
        "unique_players": len(players),
        "players_with_recent_maps": sum(by_player[p] > 0 for p in players),
        "exact_new_membership": False,
        "grade_changes_measured": False,
        "live_action": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--board", default="proof-after373-cs2.gz")
    args = parser.parse_args()
    print(
        json.dumps(
            report(
                *(
                    check._body(args.directory / p)
                    for p in (
                        "n0-checked-1214.json",
                        "n0-matches1214.json.gz",
                        "n0-ranks1214.json.gz",
                        args.board,
                    )
                )
            ),
            sort_keys=True,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
