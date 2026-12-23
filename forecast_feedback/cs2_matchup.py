"""Private pregame CS2 trials. The first map and both opening maps have different controls.

The opening model already accounts for opponents' historical KPR allowed. Replace
only its neutral opportunity mix, retaining the calibrated player baseline. In a
BO3, CM-2 includes team strength, so only move from its Elo prior to the market,
then apply same-offer veto position effects. Never take the raw line as a feature.
"""

from __future__ import annotations

from collections import Counter
from functools import lru_cache
import math
from pathlib import Path
import time

import perf
import perf_market

from . import cs2_new_opponent as new_opp, cs2_opening as opening, cs2_score_mixture as race, cs2_veto_marginals as veto
from . import esports_trial_1217 as plan, opportunity as op, tail_probability as tail


@lru_cache(maxsize=2)
def version(period):
    source = opening.version("bo1-rounds-1") + "+" + new_opp.version("market-1") if period == "map1" else (
        race.version() + "+" + veto.version("positions-1")
    )
    return plan.version(
        "cs2", "round-share-" + period + "-1", __file__, race.__file__, tail.__file__,
        perf.__file__, perf_market.__file__, Path(perf_market.__file__).with_name("perf_market_tables.json")
    ) + "+" + source


def project(maps, kills, variance, reference, chance, share=None, kpr_effect=0., hs_effect=0.):
    """First two moments of the score mixture, including OT and varying opportunities.

    Decompose the *control* residual variance, so the uncertainty in rounds is
    replaced exactly once. The residual kill variance grows per expected kill.
    The headshot distribution remains conditional on integer kills.
    """
    if maps not in (1, 2) or not (0 < kills < 100 and 0 < variance and 0 < reference < 1 and 0 < chance < 1):
        raise ValueError("invalid_control")
    _, ref, refvar, *_ = race._race(reference)
    _, exposure, var, rounds, overtime, _ = race._race(chance)
    rate = kills / (maps * ref)
    noise = variance - rate * rate * maps * refvar
    adjusted = rate * (1 + kpr_effect)
    target = maps * adjusted * exposure
    sigma2 = noise * target / kills + adjusted * adjusted * maps * var
    if not (0 < noise <= variance and 0 < adjusted <= 5 and 0 < target < 100 and 0 < sigma2 < 1000):
        raise ValueError("invalid_exposure")
    facts = dict(
        control_kills=kills, control_variance=variance, reference_win=reference, map_win=chance,
        rounds=maps * rounds, overtime=overtime, opportunities=maps * exposure,
        expected_kills=target, kill_variance=sigma2, kpr_effect=kpr_effect,
    )
    if share is None:
        return op.estimate(target, **facts), lambda line: tail.normal(target, math.sqrt(sigma2), line)
    revised = share * (1 + hs_effect)
    if not 0 < share < 1 or not 0 < revised < 1:
        raise ValueError("invalid_headshot_rate")
    ks = perf.kills_pmf(target, "1" if maps == 1 else "12", c=math.sqrt(sigma2 / max(1., target)))
    pmf = race._conditional_hs(tuple(ks.get(i, 0.) for i in range(max(ks) + 1)), revised)
    return op.estimate(race._mean(pmf), hs_share=share, hs_effect=hs_effect, **facts), (
        lambda line: race._tails(pmf, line)
    )


def _control(seed, period):
    return (
        seed["sport"] == "cs2" and seed["period"] == period and "issued" not in seed
        and seed.get("variant") == "standard" and seed.get("sides_offered") == ["over", "under"]
        and not seed["version"].startswith("research:") and not seed.get("promotional")
        and seed["protocol"] == op.PROTOCOL and seed["stat"] in ("kills", "hs")
        and seed["ref"] == op.digest(["cs2", seed["locator"]])
        and plan.START <= op.ts(seed["baseline_at"]) == op.ts(seed["known"])
    )


def first(queue, current, res, model):
    """Capture only a market and player verified by the same pass's BO1 arm."""
    if len(queue) >= 1250 or len(current) < 2 or not plan.enabled("cs2"):
        return
    empty = len(current) == 4 and current[1].get("missing") == "missing_replay"
    seed = current[3 if empty else 1]
    source = new_opp.version("market-1") if empty else opening.version("bo1-rounds-1")
    if not _control(seed, "map1") or seed.get("candidate") is None or (
        seed["version"] != model or seed["candidate_version"] != source
    ):
        return
    if empty and (_key(seed) != _key(current[1]) or seed["evidence"].get("opponent_maps") != 0):
        return
    gi, g, b = (res[key] for key in ("grader_inputs", "grade", "book"))
    pf, pv = gi["perf"], gi["odds_provenance"]
    chance = opening._series(gi, pv, seed["locator"][7], op.ts(seed["known"]))
    if not chance or chance != seed["evidence"]["map_win"] or (
        pv.get("match_id") and pv["match_id"] != seed["event"]
    ) or (res.get("odds") or {}).get("provenance", pv) != pv:
        return
    query = pv.get("query")
    if query and not (
        query.get("bo") == 1 and op.ts(query["start"]) == seed["locator"][7]
        and race._same(query.get("team"), res["player_block"].get("playing_for") or res["player_block"].get("current_team"))
        and race._same(query.get("opponent"), res["next_match"].get("opponent"))
    ):
        return
    if (
        str(res["player_block"]["player"]["id"]) != seed["player"] or b["book"] != seed["platform"]
        or str(b["market_id"]) != seed["offer"] or g["line"] != seed["line"] or g["prop"] != seed["stat"]
        or g["lambda_final"] != seed["baseline"] or str(g["scope"]) != "1"
        or pf["version"] != g["projection_source"] or pf["version"] not in perf.LIVE_VERSIONS
        or pf["history_rounds_weighted"] <= 0 or pf.get("maps") != 1
        or [str(x) for x in pf.get("hltv_player_ids", [])] != [seed["player"]]
    ):
        return
    at = [op.ts(pv["selected_at"]) - (pv.get("quote_age_s") or 0)]
    at.extend(op.ts(pv[k]) for k in ("retrieved_at", "source_updated_at", "event_last_observed") if pv.get(k))
    expiry = min(at) + (300 if pv["selected"] == "polymarket" else 1800)
    kills = pf["lambda_kills"]
    share = pf["hs_per_kill"] if seed["stat"] == "hs" else None
    if (not race._close(kills, pf["rate"] * pf["opp_factor"] * pf["rounds_per_map"])
            or not race._close(pf["lambda"], kills * (share if share is not None else 1.))):
        return
    if share is None and abs(kills - seed["baseline"]) > .005001:
        return
    if share is not None and g.get("dist"):
        dist = g["dist"]
        if (dist["kind"] != "hs_bb" or str(dist["scope"]) != "1"
                or not race._close(dist["lam_kills"], kills) or not race._close(dist["hs_per_kill"], share)):
            return
    variance = perf.kills_c(pf, "1") ** 2 * max(1., kills)
    evidence = seed["evidence"]
    info = {key: evidence[key] for key in ("market", "market_at", "market_key", "control_sha")}
    info.update(player_maps=pf["player_maps"], opponent_factor=pf["opp_factor"],
                opponent_history="verified_empty" if empty else "verified")
    queue.append((seed, (1, kills, variance, .5, chance, share), tail.triple(g["probs_raw"], ""), info, expiry))


def _key(row):
    return (*(row[k] for k in op.IDENTITY), row["ref"], row["version"], row["baseline"],
            row["line"], row["quote_at"], row["start"])


def _both(scores, positions, issues):
    matches = {}
    for r in positions:
        if (r.get("candidate") is not None and r["candidate_version"] == veto.version("positions-1")
                and _control(r, "maps12")):
            matches.setdefault(_key(r), []).append(r)
    for row, cfg, native in scores:
        if (not cfg or row["candidate_version"] != race.version() or not _control(row, "maps12")):
            continue
        near = [p for p in matches.get(_key(row), ()) if 0 <= op.ts(row["known"]) - op.ts(p["known"]) <= 5]
        if not near:
            issues["no_same_pass_veto"] += 1
            continue
        p = max(near, key=lambda r: r["known"])["evidence"]
        k, variance, ref, hs, series = cfg
        if (p["registration"] != veto.PROTOCOL or abs(p["elo_map"] - ref) > 1e-5
                or p["map_support"] <= 0 or p["map_basis"] != "predicted"
                or (hs is not None and (p.get("hs_role") != row["evidence"]["role"] or not p.get("hs_support")))):
            issues["unverified_map_rates"] += 1
            continue
        chance = race._inverse(lambda w: w * w * (3 - 2 * w), series)
        facts = {x: row["evidence"][x] for x in ("features", "cm2", "price_key", "source", "role", "retrieved")}
        facts.update(veto=p["record"], veto_seen=p["seen"], maps_input=p["inputs"],
                     map_support=p["map_support"], hs_support=p.get("hs_support"))
        yield row, (2, k, variance, ref, chance, hs, p["kpr_effect"], p.get("hs_effect", 0.)), native, facts, op.ts(row["quote_until"])


def _row(packet):
    seed, args, native, facts, expiry = packet
    result, tails = project(*args)
    result["evidence"].update(facts, registration=plan.PROTOCOL)
    row = op.prediction(
        **{key: seed[key] for key in (*op.IDENTITY, "line", "baseline_at", "known", "start", "locator")},
        ref=seed["locator"], base=seed["baseline"], model=seed["version"], variant=version(seed["period"]),
        result=result, quote=("standard", ("over", "under"), seed["quote_at"]),
    )
    row["quote_until"] = op.iso(expiry)
    return tail.attach(row, native, "round_share_" + seed["period"], lambda: tails(seed["line"]))


def finish(opening_packets, score_packets, positions, path, *, clock=time.time, budget=.35):
    """No IO or simulations on the request path. Leave each registered collector's queue intact."""
    if not plan.enabled("cs2") or not (opening_packets or score_packets):
        return {}
    folder = Path(path).parent
    stop = time.monotonic() + budget
    issues = Counter()
    packets = {}
    for item in (*opening_packets, *_both(score_packets, positions, issues)):
        seed = item[0]
        if min(op._deadline(seed), item[-1]) <= clock() + 2:
            issues["expired"] += 1
            continue
        signature = {k: seed[k] for k in (*op.IDENTITY, "version")}
        signature["candidate_version"] = version(seed["period"])
        packets.setdefault(op.identity(signature), (signature, item))
    seen = op.recorded(folder, [s for s, _ in packets.values()])
    rows = []
    for key, (_, packet) in packets.items():
        if key in seen:
            continue
        if time.monotonic() >= stop:
            issues["budget"] += len(packets) - len(seen) - len(rows)
            break
        try:
            rows.append(_row(packet))
        except (ValueError, ArithmeticError, KeyError, TypeError):
            issues["invalid_distribution"] += 1
    return dict(op.write(folder, rows, clock=clock, budget=.16), excluded=dict(issues))
