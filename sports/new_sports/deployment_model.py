"""Private deployment trial for the seven expansion sports.

Use only completed observations that existed when the original forecast was
issued. Predict opportunity conditional on role before estimating conversion.
No offered line, current result, board writer or release controls enter the fit.
"""
from collections import defaultdict
from math import fsum
import re
from statistics import median

from forecast_feedback import opportunity as op, tail_probability as tail
from . import forecast, settle, workload


VERSION = op.version("deployment-2", __file__, workload.__file__, forecast.__file__,
                     settle.__file__, op.__file__, tail.__file__)


def _avg(rows, value, weight):
    return fsum(value(r) * weight(r) for r in rows) / fsum(weight(r) for r in rows)


def _real(value):
    return op.number(value) and value >= 0


def _w(r, half=10):
    return 2 ** (-r["i"] / half)


def _exposure(rows, value, weight, floor, *, factor=2.5):
    """Winsorize isolated usage spikes, preserving sustained role changes."""
    center = median(value(r) for r in rows)
    spread = max(floor, median(abs(value(r) - center) for r in rows) * factor)
    return _avg(rows, lambda r: max(center - spread, min(center + spread, value(r))), weight)


def _rate(rows, weight, prior, units, target=lambda r: r["y"]):
    return ((fsum(weight(r) * target(r) for r in rows) + prior * units)
            / (fsum(weight(r) * r["e"] for r in rows) + units))


def _key(x):
    return str(x).strip().casefold() if x is not None else ""


def _tenure(rows):
    """Never estimate today's role from games before a team change or long gap."""
    recent = []
    for row in rows:
        if recent and (row["club"] != recent[0]["club"] or
                       recent[-1]["start"] - row["start"] > 120 * 86400):
            break
        recent.append(row)
    return recent


def _basketball(sp, market, rows):
    # Each component has its own conversion horizon but shares one rotation.
    # A hot shooting night must not imply more future rebounds or assists.
    games = [r for r in rows[:24] if not r["c"].get("ejected") and 0 < r["e"] <= 70]
    tagged = [r for r in games if type(r["c"].get("starter")) is bool]
    if len(tagged) < 4:
        return op.skip("short_current_rotation", games=len(tagged))
    p = _avg(tagged, lambda r: int(r["c"]["starter"]), lambda r: _w(r, 4))
    limit = 5 if sp == "cbb" else 6
    parts = forecast.MARKETS[sp][market]
    totals = {part: 0.0 for part in parts}
    minutes, affected, attempts = 0.0, 0, 0
    for role, mixture in ((True, p), (False, 1-p)):
        same = [r for r in tagged if r["c"]["starter"] == role]
        if not same:
            continue
        # Full-rotation time is learned separately from foul-limited time.
        # Neither a single early exit nor one overtime game resets the role.
        out = [r for r in same if _real(r["s"].get("fouls")) and r["s"]["fouls"] >= limit]
        normal = [r for r in same if r not in out]
        affected += len(out)
        duration = _exposure(normal or same, lambda r: r["e"], lambda r: _w(r, 6), 4)
        if normal and out:
            risk = len(out) / len(same)
            duration += risk * (fsum(r["e"] for r in out) / len(out) - duration)
        minutes += duration * mixture
        for part in parts:
            # Faster updates to involvement. Retain a longer shooting sample
            # and estimate conversion from total shots, not per-game ratios.
            valid = [r for r in games if _real(r["s"].get(part))]
            if len(valid) != len(games):
                return op.skip("invalid_component", component=part)
            horizon = {"ast": 8, "reb": 11, "tov": 9}.get(part, 16)
            pool = _rate(valid, lambda r: _w(r, horizon), 0, 0, lambda r: r["s"][part])
            role_rate = _rate(same, lambda r: _w(r, horizon), pool, 100, lambda r: r["s"][part])
            if part in ("pts", "fg3m"):
                fields = ("fga", "fta") if part == "pts" else ("fg3a",)
                def volume(r):
                    s = r["s"]
                    return s["fga"] + .44 * s["fta"] if part == "pts" else s["fg3a"]
                samples = [r for r in valid if all(_real(r["s"].get(k)) for k in fields)]
                comparable = [r for r in samples if r["c"].get("starter") is role]
                chances = fsum(volume(r) for r in samples)
                if len(samples) >= 4 and comparable and chances > 0:
                    target = _rate(samples, lambda r: _w(r, 6), 0, 0, volume)
                    usage = _rate(comparable, lambda r: _w(r, 5), target, 75, volume)
                    efficiency = fsum(r["s"][part] for r in samples) / chances
                    trust = chances / (chances + (40 if part == "pts" else 18))
                    role_rate += trust * (usage * efficiency - role_rate)
                    attempts = len(samples)
            totals[part] += mixture * duration * role_rate
    return op.estimate(fsum(totals.values()), rotation_games=len(tagged), start_share=round(p, 4),
                       minutes=round(minutes, 3), foul_outs=affected, shot_games=attempts,
                       components={k: round(v, 4) for k, v in totals.items()})


def _hockey(market, rows):
    if market in ("saves", "goals_allowed"):
        starts = [r for r in rows[:36] if r["c"].get("role") == "goalie"
                  and r["c"].get("goalie_started") is True]
        if len(starts) < 4:
            return op.skip("short_goalie_starts", starts=len(starts))
        # Starts only. Keep pulled starts in the save sample. Predict shots
        # faced separately so a recent workload spike cannot change save skill.
        faced = _exposure(starts, lambda r: r["e"], lambda r: _w(r, 8), 6)
        rate = _rate(starts, lambda r: _w(r, 25), 0, 0)
        return op.estimate(faced * rate, starts=len(starts), shots_faced=round(faced, 3),
                           per_shot=round(rate, 5), condition="if_starting")
    skaters = [r for r in rows[:40] if r["c"].get("role") == "skater"
               and _real(r["s"].get("shifts")) and r["s"]["shifts"] > 0]
    if len(skaters) < 5:
        return op.skip("short_same_team_shifts", games=len(skaters))
    # Average actual time on ice. Multiplying fresh shifts by older, pooled
    # shift duration can project ice time the skater never actually played.
    recent, past = skaters[:4], skaters[4:]
    step = 0
    if len(past) >= 5:
        reference = median(r["e"] for r in past)
        shifts = median(r["s"]["shifts"] for r in past)
        for sign in (-1, 1):
            if sum(sign * (r["e"] - reference) >= 1.5 and
                   sign * (r["s"]["shifts"] - shifts) >= 1 for r in recent) >= 3:
                step = sign
    minutes = _exposure(skaters, lambda r: r["e"], lambda r: _w(r, 8), 2)
    if step:
        minutes += .6 * (_exposure(recent, lambda r: r["e"], _w, 2) - minutes)
    horizon = 18 if market == "shots_on_goal" else 14
    rate = _rate(skaters, lambda r: _w(r, horizon), 0, 0)
    similar = [r for r in skaters if abs(r["e"] - minutes) <= 2.5]
    if len(similar) >= 4:
        rate = _rate(similar, lambda r: _w(r, horizon), rate, 15 * minutes)
    return op.estimate(minutes * rate, games=len(skaters), minutes=round(minutes, 3),
                       deployment_change=step, comparable_games=len(similar), per_minute=round(rate, 5))


def _football(market, rows):
    games = rows[:18]
    if len(games) < 4:
        return op.skip("short_current_usage", games=len(games))
    field = market if market in ("pass_att", "rush_att") else games[0]["field"]
    def value(r):
        return r["s"][field]

    normal = _exposure(games, value, lambda r: _w(r, 5), 6 if field == "pass_att" else 3)
    # Detect a sustained workload step in passing or rushing, never assign a
    # starting job from one big game or the price of the offered line.
    change = 0
    if len(games) >= 6:
        threshold = max(6 if field == "pass_att" else 3, .25 * normal)
        old = median(value(r) for r in games[3:])
        for sign in (-1, 1):
            if all(sign * (value(r) - old) >= threshold for r in games[:3]):
                change = sign
                normal += .65 * (median(value(r) for r in games[:3]) - normal)
    volume = normal
    # Where the feed actually records both fields, avoid independently
    # extrapolating both halves of a dual-threat quarterback's workload.
    paired = [r for r in games if all(_real(r["s"].get(k)) for k in ("pass_att", "rush_att"))
              and r["s"]["pass_att"] > 0]
    if len(paired) >= 4 and len(paired) * 2 >= len(games):
        def touches(r):
            return r["s"]["pass_att"] + r["s"]["rush_att"]

        # Team play volume is steadier than a quarterback's changing share.
        # Identical weights for both terms would cancel the denominator and
        # collapse to a single marginal mean under ordinary usage.
        workload_mean = _exposure(paired, touches, lambda r: _w(r, 9), 6)
        share = fsum(_w(r, 4) * value(r) for r in paired) / fsum(_w(r, 4) * touches(r) for r in paired)
        volume += .35 * (workload_mean * share - volume)
    rate = 1.0
    if market != field:
        peers = [r for r in games if abs(value(r) - volume) <= max(.35 * volume, 3)]
        rate = _rate(games, _w, 0, 0)
        if len(peers) >= 3:
            rate = _rate(peers, _w, rate, 6 * volume)
    return op.estimate(rate * volume, games=len(games), opportunity=field, deployment_change=change,
                       paired_games=len(paired), attempts=round(volume, 3), per_attempt=round(rate, 5))


def _baseball(market, rows):
    if market in forecast.MLB_PITCHER:
        starts = [r for r in rows[:40] if r["c"].get("pitcher_started") is True
                  and _real(r["s"].get("pitch_count")) and r["s"]["pitch_count"] > 0]
        if len(starts) < 4:
            return op.skip("short_same_team_starts", starts=len(starts))
        def pitches(r):
            return r["s"]["pitch_count"]

        budget = _exposure(starts, pitches, lambda r: _w(r, 5), 10)
        # Use comparable workloads, including a repeating opener assignment.
        similar = [r for r in starts if abs(pitches(r) - budget) <= 20]
        peers = similar if len(similar) >= 4 else starts
        batters = budget * fsum(_w(r) * r["e"] for r in peers) / fsum(_w(r) * pitches(r) for r in peers)
        rate = _rate(starts, lambda r: _w(r, 14), 0, 0)
        rate = _rate(peers, _w, rate, 6 * batters)
        return op.estimate(batters * rate, pitch_count=round(budget, 2), batters_faced=round(batters, 2),
                           starts=len(starts), comparable=len(peers), condition="if_starting")
    # The final two digits identify replacements. A pinch-hit appearance is
    # never evidence of the number of trips expected from a starting slot.
    starts = [r for r in rows[:60] if re.fullmatch("[1-9]00", str(r["c"].get("batting_order")))]
    if len(starts) < 5:
        return op.skip("short_starting_order", starts=len(starts))
    def slot(r):
        return int(r["c"]["batting_order"]) // 100

    # One trip per nine slots in the order. Condition on the inferred slot
    # distribution and blend with the player's actual comparable starts.
    expected_slot = _avg(starts, slot, lambda r: _w(r, 4))
    pa = _avg(starts, lambda r: r["e"] + (slot(r) - expected_slot) / 9, lambda r: _w(r, 18))
    peers = [r for r in starts if abs(slot(r) - expected_slot) <= 1.5]
    if len(peers) >= 4:
        pa += .4 * (_avg(peers, lambda r: r["e"], _w) - pa)
    rate = _rate(starts, lambda r: _w(r, 20), 0, 0)
    at_bats = [r for r in starts if _real(r["s"].get("at_bats")) and r["s"]["at_bats"] <= r["e"]]
    if market in ("hits", "total_bases", "home_runs") and len(at_bats) >= 5:
        ab = fsum(r["s"]["at_bats"] for r in at_bats)
        if ab:
            per_ab = fsum(r["y"] for r in at_bats) / ab
            per_pa = _rate(at_bats, lambda r: _w(r, 8), 0, 0, lambda r: r["s"]["at_bats"])
            rate += .5 * (per_ab * per_pa - rate)
    return op.estimate(pa * rate, starts=len(starts), slots=round(expected_slot, 2), comparable=len(peers),
                       plate_appearances=round(pa, 3), condition="if_starting")


def _map_name(r):
    # Some archived VLR rows contain a duration after the name ("Abyss 42:06").
    # Comparing raw strings treats nearly every historical map as unique.
    return re.sub(r"\s+(?:\d+:)?\d{1,3}:\d{2}$", "", _key(r["c"].get("map_name"))).strip()


def _agent(r):
    agents = r["c"].get("agents")
    return _key(agents[0]) if isinstance(agents, list) and len(agents) == 1 else ""


def _maps(sport, period, rows):
    positions = settle.positions(period)
    if not positions:
        return op.skip("unknown_positions")
    valid = [r for r in rows if r["scope"] == "map" + str(r["c"].get("map_position"))]
    patch = valid[0]["c"].get("patch") if valid and sport == "valorant" else None

    def mode(r):
        return r["c"]["mode"] if sport == "cod" else "rounds"

    def weight(r):
        same_patch = not patch or r["c"].get("patch") == patch
        return _w(r, 22) * (1 if same_patch else .7)

    total, details = 0.0, []
    # Model historical mode -> map -> agent composition at this map
    # position. No known-at-result draft, veto or actual match duration.
    for position in positions:
        here = [r for r in valid if r["scope"] == f"map{position}"][:20]
        if len(here) < 3:
            return op.skip("short_position_history", position=position, maps=len(here))
        mix = defaultdict(float)
        for r in here:
            mix[mode(r), _map_name(r)] += weight(r)
        predicted, repeat, agent_count = 0., 0, 0
        for (name, game_map), w in mix.items():
            peers = [r for r in valid if mode(r) == name]
            if len(peers) < 3 or len({r["field"] for r in peers}) != 1:
                return op.skip("short_mode_history", position=position)
            group = [r for r in here if mode(r) == name]
            duration = _avg(peers, lambda r: r["e"], weight)
            expected = _avg(group, lambda r: r["e"], weight)
            duration += len(group) / (len(group)+5) * (expected-duration)
            rate = _rate(peers, weight, 0, 0)
            matched = [r for r in peers if game_map and _map_name(r) == game_map]
            if len(matched) >= 2:
                repeat += 1
                rate = _rate(matched, weight, rate, 6 * duration)
                avg_map = _avg(matched, lambda r: r["e"], weight)
                duration += len(matched) / (len(matched)+6) * (avg_map-duration)
            if sport == "valorant":
                known = [r for r in matched if _agent(r)]
                if len(known) >= 2:
                    # Agent comfort is conditioned on the same map and prior
                    # patch frequency, not a guess at the current lineup.
                    by_agent = defaultdict(float)
                    for r in known:
                        by_agent[_agent(r)] += weight(r)
                    agent_count += len(known)
                    rate = fsum(mass * _rate([r for r in known if _agent(r) == agent],
                                weight, rate, 5 * duration) for agent, mass in by_agent.items()) / fsum(by_agent.values())
            predicted += w * rate * duration
        predicted /= fsum(mix.values())
        total += predicted
        details.append(dict(position=position, maps=len(here), repeated=repeat, agent_maps=agent_count,
                            modes=sorted(set(map(mode, here))), estimate=round(predicted, 3)))
    return op.estimate(total, latest_patch=patch, positions=details, condition="scoped_maps_played")


def candidate(f, observations, *, title=None):
    """Pure estimate. Do not substitute another sport, mode, team or scope."""
    sp, market, period = f["sport"], f["market"], f["period"]
    if sp not in forecast.NEW_SPORTS or market not in forecast.MARKETS[sp]:
        return op.skip("unsupported_market")
    if sp not in ("cod", "valorant") and period != "full_game":
        return op.skip("unsupported_scope")
    rows = workload._usable(f, observations, title)[:100]
    if not rows:
        return op.skip("no_usable_history")
    for r in rows:
        r["club"] = _key(r["team"])
    rows = _tenure(rows)
    if not rows[0]["club"]:
        return op.skip("unknown_club")
    # NHL, MLB and Breaking Point store the source team's numeric identifier
    # in both places. ESPN and VLR store a team abbreviation in the box.
    current = _key(f["identity"]["team_id"])
    if sp in ("nhl", "mlb", "cod") and rows[0]["club"].isdigit() and rows[0]["club"] != current:
        return op.skip("no_current_team_history")
    if sp in ("cbb", "wnba"):
        result = _basketball(sp, market, rows)
    elif sp == "nhl":
        result = _hockey(market, rows)
    elif sp == "cfb":
        result = _football(market, rows)
    elif sp == "mlb":
        result = _baseball(market, rows)
    else:
        result = _maps(sp, period, rows)
    if result["candidate"] == 0:
        # A small sample without any successes does not imply an impossible
        # event. Keep the existing control, record the abstention explicitly.
        result = op.skip("no_positive_history", games=len(rows))
    # Hash the exact input set. Keep only the digest in the small private
    # journal, never a second copy of the stats or a lineup photograph.
    result["evidence"]["history"] = op.digest(rows)
    return result


def prediction(f, observations, title):
    """Only two-sided native controls with immutable pregame proof qualify."""
    i, q = f["identity"], f["quote"]
    at = f["forecast_at"]
    if (f.get("status") != "ok" or f.get("availability_mode") != "observed"
            or f.get("evidence") != "prospective" or (f.get("shadow") or {}).get("clock") != "wall"
            or f.get("version") != forecast.VERSION or f.get("artifact_sha256") != forecast.ARTIFACT_SHA256
            or not f.get("inputs_hash") or not i.get("resolved") or not i.get("team_id")
            or not i.get("opponent_id") or str(i["team_id"]) == str(i["opponent_id"])
            or f["event_id"] != i["event_id"] or f["player_id"] != i["player_id"]
            or q.get("variant") != "standard" or sorted(q["sides"]) != ["over", "under"]
            or q.get("fresh") is not True or q.get("platform") != f["platform"]
            or str(q.get("offer_id")) != str(f["offer_id"]) or q.get("line") != f["line"]
            or q.get("stat") != f["market"] or q.get("scope") != f["period"]
            or forecast._digest(q) != f["quote_hash"]
            or not 0 <= op.ts(at) - op.ts(f["quote_known_at"]) < forecast.QUOTE_FRESH_S
            or op.ts(f["inputs_known_through"]) > op.ts(at)):
        return None
    ref = workload.reference(f)
    row = op.prediction(
        sport=f["sport"], platform=f["platform"], event=f["event_id"], player=f["player_id"],
        stat=f["market"], period=f["period"], line=f["line"], offer=f["offer_id"], revision=f["quote_hash"],
        base=f["projection"], model=f["version"] + "@" + f["artifact_sha256"], variant=VERSION,
        start=min(f["start_at"], i["source_start"], key=op.ts), baseline_at=at, known=at,
        ref=ref, locator={"identity": ref, "inputs": f["inputs_hash"]},
        result=candidate(f, observations, title=title), quote=(q["variant"], q["sides"], f["quote_known_at"]))
    row["quote_until"] = op.iso(op.ts(f["quote_known_at"]) + forecast.QUOTE_FRESH_S)
    return tail.attach(row, tail.triple(f.get("outcome_probs") or {}, ""), "pmf_deployment",
                       lambda: tail.count_shift(f, row["candidate"]))
