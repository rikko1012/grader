"""Private NHL full-game power-play point comparison. No member or release path."""

import re
from collections import Counter

from forecast_feedback import opportunity as op

from . import period_model as proof
from . import splits

MARKET = "power_play_points"
SPLIT = "full_game:" + MARKET
SKATER = frozenset(("C", "L", "R", "D"))


def _regular(event, season):
    return (
        type(season) is int
        and 2000 <= season // 10000 < 2100
        and season // 10000 + 1 == season % 10000
        and re.fullmatch(rf"nhl:nhl:{season // 10000}02[0-9]{{4}}", str(event)) is not None
    )


def _fresh(row, at):
    return row.get("sport") == "nhl" and 0 <= (at - proof.instant(row["observed_at"])).total_seconds() <= 21600


def fixture(rec, known):
    """Team order in the official schedule is away, home. Preserve the actual roster clock."""
    events, players = known
    at = proof.instant(rec["as_of"])
    candidates = [e for e in events if e["id"] == rec["event"]]
    proof.require(len(candidates) == 1, "ambiguous_fixture")
    game = candidates[0]
    context = game["context"]
    season = context.get("season")
    teams = [str(t["id"]) for t in game["teams"]]
    proof.require(
        game["source"] == "nhl"
        and _fresh(game, at)
        and game["status"] == "scheduled"
        and _regular(game["id"], season)
        and context.get("game_type") == 2
        and proof.instant(game["start"]) == proof.instant(rec["start"]) > at
        and len(teams) == len(set(teams)) == 2
        and set(teams) == {rec["team"], rec["opponent"]},
        "unverified_fixture",
    )
    uid = rec["players"][0]
    identities = Counter(p["id"] for p in players)
    valid = [
        p
        for p in players
        if str(p["team_id"]) in teams
        and p.get("role") in SKATER
        and re.fullmatch(r"nhl:nhl:[1-9][0-9]*", p["id"])
        and identities[p["id"]] == 1
        and _fresh(p, at)
    ]
    own = [p for p in valid if p["id"] == uid and str(p["team_id"]) == rec["team"]]
    proof.require(len(own) == 1, "skater_identity")
    others = sorted(
        (p for p in valid if str(p["team_id"]) == rec["opponent"]), key=lambda p: int(p["id"].rsplit(":", 1)[1])
    )[:3]
    return {
        "season": season,
        "home": teams[1],
        "away": teams[0],
        "venue": context.get("venue"),
        "roster_at": own[0]["observed_at"],
        "roster_digest": op.digest([game, own, others]),
        "anchors": [(p["id"], p["observed_at"]) for p in others],
    }


def _complete(stats, fields):
    return all(splits.whole(stats.get(k)) and stats[k] >= 0 for k in fields)


def _source(row, eid, at):
    pid = row["player_id"]
    return (
        row["event_id"] == eid
        and re.fullmatch(r"nhl:nhl:[1-9][0-9]*", pid)
        and proof.same_game_result(row, pid, "nhl", "nhl", at)
        and type(row["team"]) is int
        and type(row["opponent"]) is int
        and min(row["team"], row["opponent"]) > 0
    )


def game(boxes, details, eid, at):
    """Reconcile the entire positive-minute box, not just players on today's board."""
    if not 38 <= len(boxes) <= 42 or len(details) != 36:
        return None
    detail = {d["player_id"]: d for d in details}
    if len(detail) != 36:
        return None
    example = boxes[0]
    season = example["context"].get("season")
    start = proof.instant(example["start"])
    pair = (example["team"], example["opponent"])
    if not _regular(eid, season) or pair[0] == pair[1]:
        return None
    team = {t: Counter() for t in pair}
    venue = {}
    revisions, skaters, seen = [], {}, set()

    def accept(row):
        if not _source(row, eid, at) or proof.instant(row["start"]) != start:
            return False
        revisions.append((row["player_id"], row["scope"], row["_revision"], row["known_at"]))
        return True

    for row in boxes:
        pid, ctx, stats = row["player_id"], row["context"], row["stats"]
        tid, rival = row["team"], row["opponent"]
        if (
            pid in seen
            or row["scope"] != "full_game"
            or not accept(row)
            or {tid, rival} != set(pair)
            or ctx.get("season") != season
            or type(ctx.get("home")) is not bool
            or venue.setdefault(tid, ctx["home"]) != ctx["home"]
            or not proof.number(stats.get("minutes"))
            or stats["minutes"] <= 0
        ):
            return None
        seen.add(pid)
        total = team[tid]
        if ctx.get("role") == "goalie" and ctx.get("position") == "G":
            if (
                not _complete(stats, ("saves", "shots_against", "goals_allowed"))
                or stats["saves"] + stats["goals_allowed"] != stats["shots_against"]
            ):
                return None
            total.update(goalies=1, allowed=stats["goals_allowed"], faced=stats["shots_against"])
            continue
        if (
            ctx.get("role") != "skater"
            or ctx.get("position") not in SKATER
            or not _complete(stats, ("goals", "assists", "points", "pp_goals", "shots_on_goal"))
            or stats["points"] != stats["goals"] + stats["assists"]
            or not stats["pp_goals"] <= stats["goals"] <= stats["shots_on_goal"]
        ):
            return None
        extra = detail.get(pid)
        if (
            not extra
            or extra["scope"] != splits.SCOPE
            or not accept(extra)
            or extra["team"] != tid
            or extra["opponent"] != rival
            or extra["context"].get("base") != splits.binding(row)
        ):
            return None
        points = extra["stats"].get(SPLIT)
        if not splits.whole(points) or not stats["pp_goals"] <= points <= min(
            stats["points"], stats["pp_goals"] + stats["assists"]
        ):
            return None
        skaters[pid] = (tid, rival, points, row["_revision"])
        total.update(
            skaters=1,
            goals=stats["goals"],
            shots=stats["shots_on_goal"],
            pp_goals=stats["pp_goals"],
            pp_points=points,
        )
        total["max_points"] = max(total["max_points"], points)

    if set(venue.values()) != {True, False}:
        return None
    for tid, rival in (pair, pair[::-1]):
        offense, defense = team[tid], team[rival]
        excess = offense["goals"] - defense["allowed"]
        if (
            offense["skaters"] != 18
            or not 1 <= defense["goalies"] <= 3
            or excess < 0
            or offense["shots"] - defense["faced"] != excess
            or not offense["pp_goals"] <= offense["pp_points"] <= 3 * offense["pp_goals"]
            or offense["max_points"] > offense["pp_goals"]
        ):
            return None

    return {
        "start": start,
        "season": season,
        "skaters": skaters,
        "home": next(t for t in venue if venue[t]),
        "goals": {tid: team[tid]["pp_goals"] for tid in pair},
        "digest": op.digest(sorted(revisions)),
    }


def opponent_games(anchors, opponent, recent, at):
    """Fresh opposing IDs locate games. Each of their exact box revisions must be present."""
    indexed = {}
    for pid, _ in anchors:
        appearances = recent(pid)
        proof.require(len(appearances) <= 20, "unbounded_opponent_log")
        for row in appearances:
            eid = row["event_id"]
            if (
                row["player_id"] != pid
                or str(row["team"]) != opponent
                or row["context"].get("role") != "skater"
                or row["scope"] != "full_game"
                or not _source(row, eid, at)
            ):
                continue
            start, locators = indexed.setdefault(eid, (proof.instant(row["start"]), {}))
            proof.require(start == proof.instant(row["start"]) and pid not in locators, "ambiguous_opponent_games")
            locators[pid] = row["_revision"]
    games = sorted(((start, eid, refs) for eid, (start, refs) in indexed.items()), reverse=True)[:12]
    proof.require(len({g[0] for g in games}) == len(games), "overlap_opponent_games")
    return games


def _mean(values):
    weights = [2 ** (-i / 4) for i in range(len(values))]
    return sum(w * n for w, n in zip(weights, values)) / sum(weights)


def estimate(rec, log, current, load, opponents):
    """Only verified appearances can become opportunities. Missing team data never imply a zero."""
    if (
        rec["sport"] != "nhl"
        or rec["scope"] != "full_game"
        or rec["stat"] != MARKET
        or len(rec["players"]) != 1
        or rec["team"] == rec["opponent"]
    ):
        return op.skip("unsupported_scope")
    pid = rec["players"][0]
    if not 3 <= len(log) <= 20 or len({g[0] for g in log}) != len(log):
        return op.skip("invalid_log")
    season = current["season"]
    sample, conceded, selected, opponents_used = [], [], [], []
    previous = proof.instant(rec["as_of"])
    for eid, date, rival, observed in log[:12]:
        start = proof.instant(date)
        if eid == rec["event"] or start >= previous or not splits.whole(observed) or observed < 0:
            return op.skip("invalid_log")
        previous = start
        if not _regular(eid, season):
            continue
        joined = load(eid)
        if not joined or joined["season"] != season:
            continue
        if joined["start"] != start or pid not in joined["skaters"]:
            return op.skip("skater_game_changed")
        team, opponent, points, _ = joined["skaters"][pid]
        if opponent != rival or points != observed:
            return op.skip("skater_log_changed")
        if str(team) != rec["team"]:
            continue
        sample.append((points, joined["goals"][team]))
        selected.append((eid, joined["digest"]))
    locators = opponents(tuple(map(tuple, current["anchors"])), rec["opponent"])
    previous = proof.instant(rec["as_of"])
    for start, eid, revisions in locators:
        if start >= previous or eid == rec["event"] or not revisions:
            return op.skip("invalid_opponent_log")
        previous = start
        if not _regular(eid, season):
            continue
        joined = load(eid)
        if not joined or joined["season"] != season:
            continue
        if joined["start"] != start:
            return op.skip("opponent_game_changed")
        for anchor, revision in revisions.items():
            row = joined["skaters"].get(anchor)
            if not row or str(row[0]) != rec["opponent"] or row[3] != revision:
                return op.skip("opponent_log_changed")
        conceded.append(joined["goals"][row[1]])
        opponents_used.append((eid, joined["digest"]))
    evidence = {
        "appearances": len(sample),
        "opponent_games": len(conceded),
        "team_pp_goals": sum(x[1] for x in sample),
        "player_pp_points": sum(x[0] for x in sample),
        "opponent_pp_goals_against": sum(conceded),
        "team_revisions": op.digest(selected),
        "opponent_revisions": op.digest(opponents_used),
        "locator_revisions": op.digest([(eid, rev) for _, eid, rev in locators]),
    }
    if len(sample) < 4:
        return op.skip("short_verified_team_history", **evidence)
    if len(conceded) < 4:
        return op.skip("short_verified_opponent_history", **evidence)
    if evidence["team_pp_goals"] < 3:
        return op.skip("short_team_power_play_goals", **evidence)
    attack = _mean([x[1] for x in sample])
    defense = _mean(conceded)
    participation = _mean([x[0] for x in sample]) / attack
    return op.estimate(
        (attack + defense) * 0.5 * participation,
        **evidence,
        expected_scored=round(attack, 6),
        expected_conceded=round(defense, 6),
        participation=round(participation, 6),
    )
