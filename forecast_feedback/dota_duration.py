"""Pregame Dota workload model for DLTV Maps 1 and 2. No draft lookahead."""
from collections import Counter, defaultdict
import json
import time
from statistics import median

import dota_history
import dota_opponent_review as native
import dota_projection as engine
from dota_projection_candidate import stat_key
from forecast_feedback import opportunity as op
from forecast_feedback import tail_probability as tail

VERSION = op.version("dota-duration-role-1", __file__, engine.__file__, op.__file__, tail.__file__)


def _index(maps, docs, as_of):
    players, teams, series = defaultdict(list), defaultdict(list), defaultdict(list)
    want = {str(pid) for d in docs for pid, _ in d["lineup"]}
    clubs = {str(t) for d in docs for _, t in d["lineup"]}
    seen, duplicate = set(), set()
    for g in maps:
        if not g.get("timing_verified") or g.get("number") not in (1, 2):
            continue
        try:
            t, end, known = (op.ts(g[k]) for k in ("started_at", "ended_at", "observed_at"))
            if not t < end <= known <= as_of:
                continue
            series[g["series_id"]].append(g)
            k = (g["series_id"], g["number"])
            if k in seen:
                duplicate.add(k)
            seen.add(k)
            minutes = g.get("duration_seconds")
            if not op.number(minutes) or minutes <= 0:
                continue
            ids = {str(p["team_id"]) for p in g["players"]}
            if not native._complete_map(g, ids):
                continue
            entry = (t, known, minutes/60, g)
            for club in ids & clubs:
                teams[club].append(entry)
            for p in g["players"]:
                if str(p["player_id"]) in want:
                    players[str(p["player_id"])].append((*entry, p))
        except (KeyError, TypeError, ValueError):
            continue
    for rows in list(players.values()) + list(teams.values()):
        rows[:] = sorted((r for r in rows if (r[3]["series_id"], r[3]["number"]) not in duplicate),
                         key=lambda r: r[0], reverse=True)
    return players, teams, series


def _past(rows, cutoff, event):
    return [r for r in rows if r[1] <= cutoff and r[0] >= cutoff - 183*86400
            and str(r[3]["series_id"]) != event][:50]


def _volume(rows, club, deaths=False):
    sample = []
    for _, _, duration, g in rows[:24]:
        players = [q for q in g["players"] if str(q["team_id"]) == club]
        key = "deaths" if deaths else "kills"
        if all(op.number(q.get(key)) and q[key] >= 0 for q in players):
            sample.append((duration, sum(q[key] for q in players)))
    if len(sample) < 4:
        return None
    return sum(x[1] for x in sample)/sum(x[0] for x in sample)


def _lane(g, p, cutoff):
    if not g.get("lanes_available") or op.ts(g["lanes_available"]) > cutoff:
        return None
    own = [s for s in g["players"] if s["team_id"] == p["team_id"]]
    enemy = [s for s in g["players"] if s["team_id"] != p["team_id"]]
    obs = engine._lane_outcomes(g, p, own, enemy)
    if obs["actual_lane"] != engine.LANES.get(p["role"]):
        return None
    return obs.get("lane_gold_diff")


def _weighted(rows, func):
    return sum(r["w"]*func(r) for r in rows) / sum(r["w"] for r in rows)


def candidate(doc, players, teams, stat, *, distribution=None):
    opp = native._opponent(doc)
    d, roles = doc["dltv"], doc["roles"]
    pid, club, event = map(str, (d["player_id"], d["team_id"], d["series_id"]))
    role = roles.get(pid)
    if role not in engine.LANES:
        return op.skip("unconfirmed_role")
    cutoff = op.ts(doc["made_at"])
    own, away = (_past(teams.get(t, []), cutoff, event) for t in (club, opp))
    player = _past(players.get(pid, []), cutoff, event)
    if len(own) < 4 or len(away) < 4:
        return op.skip("thin_team_duration", own=len(own), opponent=len(away))
    # The most recently observed patch in prior maps is a pre-draft proxy.
    # Never use a patch assigned to the target map after kickoff.
    prior = sorted(own + away, key=lambda r: r[0], reverse=True)
    patch = next((g.get("patch") for _, _, _, g in prior if g.get("patch")), None)
    duration = .5 * (median(x[2] for x in own[:16]) + median(x[2] for x in away[:16]))
    deaths = stat == "deaths"
    volume, pressure = _volume(own, club, deaths), _volume(away, opp, not deaths)
    if not volume or not pressure:
        return op.skip("missing_team_rates")
    examples = []
    for start, known, minutes, g, p in player:
        if p.get("role") != role:
            continue
        own_five = [q for q in g["players"] if q["team_id"] == p["team_id"]]
        key = "deaths" if deaths else "kills"
        cols = ["kills", "assists"] if stat == "kills_assists" else [stat]
        if not all(op.number(q.get(key)) and q[key] >= 0 for q in own_five):
            continue
        if not all(op.number(p.get(k)) and p[k] >= 0 for k in cols):
            continue
        n = sum(q[key] for q in own_five)
        if n <= 0:
            continue
        w = 2**((start-cutoff)/(45*86400))
        w *= .7 if str(p["team_id"]) != club else 1
        same = bool(patch and g.get("patch") == patch)
        w *= 1.25 if same else 1.
        if distribution is not None:
            distribution.append((g["series_id"], g["number"], p["team_id"], sum(p[k] for k in cols), w))
        examples.append(dict(map=g["map_id"], n=n, share=sum(p[k] for k in cols)/n, w=w*n,
                             same_patch=same, hero=p.get("hero_id"), lane=_lane(g, p, cutoff)))
    if len(examples) < 5:
        return op.skip("short_role_history", maps=len(examples))
    mean = _weighted(examples, lambda x: x["share"])
    heroes = Counter(x["hero"] for x in examples[:12] if x["hero"] is not None)
    comfort = mean
    if sum(heroes.values()) >= 5:
        comfort = 0.
        for hero, freq in heroes.items():
            sample = [r for r in examples if r["hero"] == hero]
            shrunk = (sum(r["w"]*r["share"] for r in sample)+100*mean)/(sum(r["w"] for r in sample)+100)
            comfort += shrunk*freq/sum(heroes.values())
    lane = engine.LANES[role]
    opposite = engine.OPPOSITE[lane]
    opponents = [str(p) for p, t in doc["lineup"] if str(t) == opp
                 and engine.LANES.get(roles.get(str(p))) == opposite]
    # Condition on expected opposite-lane players' historical core gold leads.
    # Use a fitted slope on this player's past data, never current-map gold.
    matchup = []
    for enemy in opponents:
        sample = _past(players.get(enemy, []), cutoff, event)
        x = [_lane(g, p, cutoff) for _, _, _, g, p in sample[:18] if p.get("role") == roles[enemy]]
        x = [n for n in x if op.number(n)]
        if len(x) >= 4:
            matchup.append(median(x))
    pairs = [r for r in examples if op.number(r["lane"])]
    adjustment = 0.
    if len(pairs) >= 8 and len(matchup) == len(opponents) == (1 if lane == "mid" else 2):
        xm = _weighted(pairs, lambda x: x["lane"])
        ym = _weighted(pairs, lambda x: x["share"])
        var = _weighted(pairs, lambda x: (x["lane"]-xm)**2)
        cov = _weighted(pairs, lambda x: (x["share"]-ym)*(x["lane"]-xm))
        expected = .5*(xm - sum(matchup)/len(matchup))
        adjustment = cov/(var + 1000**2) * (expected-xm)
    share = min(1, max(0., .5*(mean+comfort) + adjustment))
    projected = 2 * duration * .5*(volume+pressure) * share
    return op.estimate(projected, minutes=round(duration, 2), per_minute=round(.5*(volume+pressure), 5),
                       lane=lane, opposite=opposite, opposite_players=opponents, lane_games=len(pairs),
                       lane_adjusted=bool(adjustment), lane_delta=round(adjustment, 6), role=role,
                       participation=round(share, 6), role_games=len(examples), hero_count=len(heroes),
                       recent_patch=patch, patch_games=sum(r["same_patch"] for r in examples),
                       inputs=op.digest([examples, matchup, [(r[3]["map_id"], r[2]) for r in prior], volume, pressure]))


def prediction(doc, players, teams, *, single=False):
    if single:
        from . import esports_single as one
        side = one.dota_side(doc)
        if not side or not one.enabled("dota"):
            return None
    i, d, prov = doc["identity"], doc["dltv"], doc["provenance"]
    market = stat_key(i["stat"])
    if (market not in ("kills", "deaths", "assists", "kills_assists")
            or (not single and set(doc["offered_sides"]) != {"over", "under"})
            or not prov.get("all_inputs_before_made_at") or i["platform"] not in ("prizepicks","underdog")
            or dota_history.scope_numbers(i["scope"]) != [1, 2]
            or not all(i.get(k) for k in ("offer_id", "revision", "artifact_id", "model_version"))):
        return None
    made = doc["made_at"]
    if not 0 <= op.ts(made) - op.ts(prov["offer"]["listed_at"]) <= 1800:
        return None
    start = min((doc["start_utc"], d["series_start"], doc.get("verified_start") or doc["start_utc"]), key=op.ts)
    series = []
    result = candidate(doc, players, teams, market, distribution=series)
    row = op.prediction(sport="dota", event=d["series_id"], player=d["player_id"], period="maps1_2",
                         stat=market, platform=i["platform"], offer=i["offer_id"], revision=i["revision"],
                         line=i["line"], base=doc["projection"], model=f'{i["model_version"]}@{i["artifact_id"]}',
                         variant=VERSION+"+"+one.VERSION if single else VERSION,
                         baseline_at=made, known=made, start=start, ref=doc["id"],
                         locator=[doc["id"], native._opponent(doc)], result=result,
                         quote=None if single else ("standard", doc["offered_sides"], prov["offer"]["listed_at"]))
    if single:
        return one.tag(row, side, prov["offer"]["listed_at"])
    return tail.attach(row, tail.triple(doc), "paired_two_maps",
                       lambda: tail.dota(series, row["candidate"], row["line"]))


def observe(folder, con, maps, docs, *, clock=time.time, budget=.85, single=False):
    if single:
        from . import esports_single as one
        docs = [doc for doc in docs if doc.get("offered_sides") in (["over"], ["under"])
                and (doc.get("identity") or {}).get("platform") == "underdog"]
        folder = one.journal(folder, "dota", bool(docs))
        if folder is None:
            return {}
    if not op.on("dota"):
        return {}
    due = op.due(folder, "dota", limit=64, clock=clock)
    if not docs and not due:
        return {}
    stop = time.monotonic() + budget
    players, teams, series = _index(maps, docs, clock())
    rows, outcomes, checked, issues = [], [], [], Counter()
    sealed = op.sealed_times(folder, "dota", [ref for ref, _ in due])
    # Resolve old observations first, even on a slate without new offers.
    for ref, (rid, opponent) in due:
        if time.monotonic() >= stop:
            issues["resolution_budget"] += 1
            break
        saved = con.execute("SELECT body FROM forecasts WHERE id=?", (rid,)).fetchone()
        checked.append(ref)
        if not saved or op.digest(["dota", rid]) != ref:
            continue
        try:
            doc = json.loads(saved[0])
            if doc["id"] != rid:
                continue
            doc["expected_opponent"] = str(opponent)
            games = series.get(doc["dltv"]["series_id"], [])
            if not games or ref not in sealed:
                continue
            if any(op.ts(g["started_at"]) <= max(sealed[ref], op.ts(doc["made_at"])) for g in games):
                issues["actual_start_before_seal"] += 1
                outcomes.append(op.resolution("dota", rid, None, op.iso(clock()), pending=True))
                continue
            answer = native._result(doc, games, None)
            if answer and answer.get("result") in ("over", "under", "push", "void"):
                void = answer["result"] == "void"
                outcomes.append(op.resolution("dota", rid, None if void else answer["actual"],
                                              op.iso(clock()), void=void))
        except (ValueError, TypeError, KeyError) as exc:
            issues[type(exc).__name__] += 1
    for index, doc in enumerate(docs):
        if time.monotonic() >= stop:
            issues["budget"] += len(docs)-index
            break
        try:
            row = prediction(doc, players, teams, single=single)
            if row:
                rows.append(row)
            else:
                issues["ineligible"] += 1
        except (ValueError, KeyError, TypeError, OverflowError) as exc:
            issues[type(exc).__name__] += 1
    return dict(op.write(folder, rows, outcomes, checked=checked, clock=clock), excluded=dict(issues))
