"""Sport-specific workload challengers to ns-base-3. Never import from a board.

Each challenger sees only completed, dated, player-specific history available at
the control's forecast time. Weighted workload and rate are estimated separately.
The weights and priors are prospective hypotheses, not fitted accuracy claims.
"""
from collections import Counter, defaultdict
from math import fsum
from pathlib import Path
import time

from forecast_feedback import opportunity as trial, single_offer, tail_probability as tail
from . import forecast, settle, store
from .opponent_trials import reference

VERSION = trial.version("workload-1", __file__, trial.__file__, tail.__file__)


def _avg(rows, value, weight=lambda r: 1):
    pairs = [(value(r), weight(r)) for r in rows]
    return fsum(a * w for a, w in pairs) / fsum(w for _, w in pairs)


def _rate(rows, weight, fallback, k):
    return (fsum(r["y"] * weight(r) for r in rows) + k * fallback) / (
        fsum(r["e"] * weight(r) for r in rows) + k)


def _real(x):
    return trial.number(x) and x >= 0


def _usable(f, rows, title):
    seen = set()
    at = trial.ts(f["forecast_at"])
    out = []
    for g in rows:
        if (g.get("sport") != f["sport"] or g.get("player_id") != f["player_id"] or
                g.get("event_id") == f["event_id"] or not forecast.scope_ok(f["sport"], g)):
            continue
        c = g.get("context") or {}
        if not c.get("completed") or c.get("did_not_play") or c.get("participation") == "did_not_play":
            continue
        start, known = trial.ts(g["start"]), trial.ts(g["known_at"])
        if not start < known <= at or any(
            g.get(column) and trial.ts(g[column]) > at for column in ("observed_at", "imported_at")
        ):
            continue
        if f["sport"] == "cod" and (not title or c.get("title_id") != title or not c.get("mode")):
            continue
        key = (g["event_id"], g["scope"])
        if key in seen:
            raise ValueError("ambiguous historical revision")
        seen.add(key)
        field, units = forecast.exposure_field(f["sport"], f["market"], c.get("mode"))
        pair = forecast._usable(f["sport"], f["market"], field, g) if units else None
        if pair:
            out.append(dict(event=g["event_id"], start=start, known=known, scope=g["scope"],
                            rev=g.get("_revision"), c=c, s=g["stats"], y=pair[0], e=pair[1],
                            field=field, team=g.get("team")))
    out.sort(key=lambda r: (r["start"], r["scope"]), reverse=True)
    for i, r in enumerate(out):
        r["i"] = i
    return out


def _basketball(sp, market, rows, prior):
    # Project a mixture of recent starting and bench roles, not a claim to
    # know today's starting lineup. Do not let ejections model a rotation.
    rows = [r for r in rows[:20] if not r["c"].get("ejected") and r["e"] <= 70]
    tagged = [r for r in rows if type(r["c"].get("starter")) is bool]
    if len(tagged) < 3:
        return trial.skip("rotation_unobserved", appearances=len(tagged))

    def recent(r):
        return 2 ** (-r["i"] / 4)

    p = _avg(tagged, lambda r: float(r["c"]["starter"]), recent)
    minutes = 0
    for start, w in ((True, p), (False, 1 - p)):
        group = [r for r in tagged if r["c"]["starter"] == start]
        if not group:
            continue
        duration = _avg(group, lambda r: r["e"], recent)
        if sp == "cbb":
            # Use the historical frequency of a fifth foul. Estimate the time
            # lost from that player's own games in the same rotation role.
            fouls = [r for r in group if _real(r["s"].get("fouls"))]
            normal = [r for r in fouls if r["s"]["fouls"] < 5]
            out = [r for r in fouls if r["s"]["fouls"] >= 5]
            if len(normal) >= 2 and out:
                risk = _avg(fouls, lambda r: int(r["s"]["fouls"] >= 5))
                duration = ((1 - risk) * _avg(normal, lambda r: r["e"], recent)
                            + risk * _avg(out, lambda r: r["e"]))
        minutes += duration * w
    rate = _rate(rows, recent, prior, 70)
    details = dict(appearances=len(rows), recent_start_share=round(p, 4), minutes=round(minutes, 3))
    if sp == "cbb":
        details["five_foul_games"] = sum(r["s"].get("fouls") is not None and
                                          r["s"]["fouls"] >= 5 for r in rows)
    if sp == "wnba" and "pts" in forecast.MARKETS[sp][market]:
        # Model points via opportunity x conversion. Other PRA components
        # keep their own per-minute contribution; never multiply all by usage.
        shot = [r for r in rows if all(_real(r["s"].get(k)) for k in ("fga", "fta", "pts"))]
        if len(shot) >= 4:
            chances = lambda r: r["s"]["fga"] + .44 * r["s"]["fta"]
            attempts = fsum(chances(r) for r in shot)
            if attempts:
                efficiency = fsum(r["s"]["pts"] for r in shot) / attempts
                volume = fsum(chances(r) * recent(r) for r in shot) / fsum(r["e"] * recent(r) for r in shot)
                other = fsum((r["y"] - r["s"]["pts"]) * recent(r) for r in shot)
                other /= fsum(r["e"] * recent(r) for r in shot)
                rate = .5 * rate + .5 * (volume * efficiency + other)
                details.update(shooting_games=len(shot), shots_per_minute=round(volume, 4))
    return trial.estimate(minutes * rate, **details)


def _hockey(market, rows, prior):
    if market in ("saves", "goals_allowed"):
        starts = [r for r in rows[:25] if r["c"].get("role") == "goalie"
                  and r["c"].get("goalie_started") is True]
        if len(starts) < 3:
            return trial.skip("goalie_starts_unconfirmed", starts=len(starts))
        weighted = lambda r: 2 ** (-r["i"] / 6)
        against = _avg(starts, lambda r: r["e"], weighted)
        return trial.estimate(against * _rate(starts, weighted, prior, 100),
                              starts=len(starts), shots_faced=round(against, 3),
                              condition="if_starting")
    skaters = [r for r in rows[:20] if r["c"].get("role") == "skater"
               and _real(r["s"].get("shifts")) and r["s"]["shifts"] > 0]
    if len(skaters) < 3:
        return trial.skip("missing_shift_history", appearances=len(skaters))
    shifts = _avg(skaters, lambda r: r["s"]["shifts"], lambda r: 2 ** (-r["i"] / 3))
    length = fsum(r["e"] for r in skaters) / fsum(r["s"]["shifts"] for r in skaters)
    rate = _rate(skaters, lambda r: 2 ** (-r["i"] / 8), prior, 65)
    return trial.estimate(shifts * length * rate, games=len(skaters), shifts=round(shifts, 2),
                          minutes_per_shift=round(length, 4))


def _baseball(market, rows, prior):
    weight = lambda r: 2 ** (-r["i"] / 4)
    if market in forecast.MLB_PITCHER:
        starts = [r for r in rows[:25] if r["c"].get("pitcher_started") is True
                  and _real(r["s"].get("pitch_count")) and r["s"]["pitch_count"] > 0]
        if len(starts) < 3:
            return trial.skip("missing_pitcher_starts", starts=len(starts))
        pitches = _avg(starts, lambda r: r["s"]["pitch_count"], weight)
        batters = pitches * fsum(r["e"] for r in starts) / fsum(r["s"]["pitch_count"] for r in starts)
        return trial.estimate(batters * _rate(starts, weight, prior, 50), starts=len(starts),
                              pitch_count=round(pitches, 2), batters_faced=round(batters, 2),
                              condition="if_starting")
    order = defaultdict(list)
    for r in rows[:35]:
        slot = str(r["c"].get("batting_order") or "")
        if len(slot) == 3 and slot[0] in "123456789" and slot[1:] == "00":
            order[slot[0]].append(r)
    hitters = [r for slot in order.values() for r in slot]
    if len(hitters) < 4:
        return trial.skip("missing_starting_order", starts=len(hitters))
    slot_pa = {s: _avg(g, lambda r: r["e"]) for s, g in order.items()}
    pa = _avg(hitters, lambda r: slot_pa[str(r["c"]["batting_order"])[0]], weight)
    return trial.estimate(pa * _rate(hitters, lambda r: 2 ** (-r["i"] / 12), prior, 40),
                          starts=len(hitters), slots=sorted(order), plate_appearances=round(pa, 3),
                          condition="if_starting")


def _football(market, rows, prior):
    rows = rows[:16]
    if len(rows) < 3:
        return trial.skip("short_usage_history", games=len(rows))
    wt = lambda r: 2 ** (-r["i"] / 3)
    if market in ("pass_att", "rush_att"):
        return trial.estimate(_avg(rows, lambda r: r["y"], wt), games=len(rows), opportunity=market)
    attempts = _avg(rows, lambda r: r["e"], wt)
    return trial.estimate(attempts * _rate(rows, lambda r: 2 ** (-r["i"] / 6), prior, 45),
                          attempts=round(attempts, 2), games=len(rows), opportunity=rows[0]["field"])


def _maps(sp, market, scope, rows):
    """Predict position-specific mixtures. A mode is not a common exposure unit."""
    positions = settle.positions(scope)
    if not positions:
        return trial.skip("unknown_positions")
    rows = [r for r in rows[:100] if r["scope"] == "map" + str(r["c"].get("map_position"))]
    total, details = 0, []
    for pos in positions:
        here = [r for r in rows if r["scope"] == f"map{pos}"][:18]
        if len(here) < 3:
            return trial.skip("short_position_history", position=pos, maps=len(here))
        weight = lambda r: 2 ** (-r["i"] / 18)
        mode = (lambda r: r["c"]["mode"]) if sp == "cod" else (lambda r: "rounds")
        # Sum mode probabilities, then condition on the position's historical
        # map mix. Never look at a map or agent actually played in this event.
        modes = sorted(set(map(mode, here)))
        prediction, mix = 0, {}
        for m in modes:
            group = [r for r in here if mode(r) == m]
            peers = [r for r in rows if mode(r) == m]
            if len(peers) < 3:
                return trial.skip("short_mode_history", position=pos, mode=m)
            w = fsum(weight(r) for r in group) / fsum(weight(r) for r in here)
            mix[m] = round(w, 3)
            field = group[0]["field"]
            if any(r["field"] != field for r in peers):
                return trial.skip("mixed_map_exposure")
            rate = fsum(r["y"] * weight(r) for r in peers) / fsum(r["e"] * weight(r) for r in peers)
            if sp == "valorant":
                # Agent use is a distribution from prior games, not a draft
                # assumption. Recent comfort only enters on repeated agents.
                def agent(r):
                    a = r["c"].get("agents")
                    return a[0] if isinstance(a, list) and len(a) == 1 and a[0] else None
                known = [r for r in peers if agent(r)]
                if len(known) >= 6:
                    expected = 0
                    for name, n in Counter(agent(r) for r in known[:8]).items():
                        samples = [r for r in known if agent(r) == name]
                        expected += n / min(8, len(known)) * _rate(samples, weight, rate, 100)
                    rate = expected
            opportunities = _avg(group, lambda r: r["e"], weight)
            def map_rate(r):
                key = r["c"].get("map_name")
                if not key:
                    return rate
                sample = [a for a in peers if a["c"].get("map_name") == key]
                return _rate(sample, weight, rate, 4 * opportunities)
            prediction += w * opportunities * _avg(group, map_rate, weight)
        details.append(dict(position=pos, maps=len(here), mix=mix, estimate=round(prediction, 3)))
        total += prediction
    return trial.estimate(total, positions=details, conditional_on="scoped_maps_played")


def candidate(f, rows, *, title=None):
    sport, market = f["sport"], f["market"]
    games = _usable(f, rows, title)
    if len(games) < 3:
        return trial.skip("short_eligible_history", games=len(games))
    if sport in ("valorant", "cod"):
        result = _maps(sport, market, f["period"], games)
    else:
        if f["period"] != "full_game":
            return trial.skip("unsupported_scope")
        prior = f["prior"][0]["shrunk_rate"]
        if sport in ("wnba", "cbb"):
            result = _basketball(sport, market, games, prior)
        elif sport == "cfb":
            result = _football(market, games, prior)
        elif sport == "mlb":
            result = _baseball(market, games, prior)
        elif sport == "nhl":
            result = _hockey(market, games, prior)
        else:
            return trial.skip("unsupported_sport")
    result["evidence"]["history"] = trial.digest(games[:100])
    return result


def prediction(f, rows, title, *, single=False):
    sport, i, q = f["sport"], f["identity"], f["quote"]
    if single:
        side = single_offer.offered(sport, f["platform"], q)
        if not side or trial.ts(f["forecast_at"]) < trial.ts(single_offer.REGISTERED):
            return None
        # Match the actual observed native quote. Canonical player and event ids
        # belong to the resolved identity and need not equal provider ids.
        if (str(q.get("offer_id")) != str(f["offer_id"]) or q.get("line") != f["line"]
                or q.get("stat") != f["market"] or q.get("scope") != f["period"]
                or not f.get("inputs_hash") or q.get("platform") != f["platform"]):
            return None
    elif set(q["sides"]) != {"over", "under"} or q.get("variant") != "standard":
        return None
    if (f.get("status") != "ok" or f["availability_mode"] != "observed" or not i["resolved"]
            or not i.get("team_id") or not i.get("opponent_id") or str(i["team_id"]) == str(i["opponent_id"])
            or not q.get("fresh")
            or f["player_id"] != i["player_id"] or f["event_id"] != i["event_id"]):
        return None
    at = f["forecast_at"]
    if not 0 <= trial.ts(at) - trial.ts(f["quote_known_at"]) <= forecast.QUOTE_FRESH_S:
        return None
    if trial.ts(f["inputs_known_through"]) > trial.ts(at):
        return None
    locator = {"identity": reference(f), "inputs": f.get("inputs_hash")}
    if single:
        locator["side"] = side
    row = trial.prediction(sport=sport, platform=f["platform"], event=f["event_id"], player=f["player_id"],
        stat=f["market"], period=f["period"], line=f["line"], offer=f["offer_id"], revision=f["quote_hash"],
        base=f["projection"], model=f["version"] + "@" + f["artifact_sha256"], variant=VERSION,
        start=min(f["start_at"], i["source_start"], key=trial.ts), baseline_at=at, known=at,
        ref=reference(f), locator=locator,
        result=candidate(f, rows, title=title),
        quote=None if single else (q["variant"], q["sides"], f["quote_known_at"]))
    if single:
        return single_offer.tag(row, q, f["quote_known_at"], forecast.QUOTE_FRESH_S)
    return tail.attach(row, tail.triple(f.get("outcome_probs") or {}, ""), "pmf_workload",
                       lambda: tail.count_shift(f, row["candidate"]))


def resolution(f, receipt):
    if not trial.on(f["sport"]) or f.get("status") != "ok" or receipt["status"] not in settle.DECIDED:
        return None
    void = receipt["status"] == "void"
    return trial.resolution(f["sport"], reference(f), None if void else receipt["value"],
                            receipt["settled_at"], void=void)


def submit(root, work, outcomes, *, budget=.6):
    """Local history only. Round robin by sport and cache adjacent player reads."""
    if not trial.on():
        return {}
    from itertools import zip_longest
    end = time.monotonic() + budget
    by_sport = defaultdict(list)
    for f, title in work:
        if trial.on(f["sport"]):
            by_sport[f["sport"]].append((f, title))
    rows, skipped = [], Counter()
    last = {}
    for batch in zip_longest(*by_sport.values()):
        for pair in batch:
            if not pair:
                continue
            f, title = pair
            sp = f["sport"]
            if time.monotonic() >= end or len(rows) >= 350:
                skipped["budget:" + sp] += 1
                continue
            try:
                k = (f["player_id"], f["forecast_at"])
                if last.get(sp, (None,))[0] != k:
                    data = store.history(Path(root) / sp / "history.db", sp, f["player_id"],
                                         500, as_of=f["forecast_at"])
                    last[sp] = (k, data)
                p = prediction(f, last[sp][1], title)
                if p:
                    rows.append(p)
                else:
                    skipped["ineligible:" + sp] += 1
            except Exception as exc:
                skipped[type(exc).__name__ + ":" + sp] += 1
    return dict(trial.write(root, rows, outcomes), excluded=dict(skipped))
