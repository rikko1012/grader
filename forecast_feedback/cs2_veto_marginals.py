"""Read-only, registered comparison of two pre-veto paths for the first two CS2 maps.

Nothing is passed back to the card, the published grade, the frozen producers or the
previous comparator. Each arm has its own version and immutable first quote.
"""

from __future__ import annotations

from functools import lru_cache
import os
import re

from . import cs2_rounds as rounds, opportunity as op, tail_probability as tail, esports_single as single

REGISTERED = "2026-12-15T04:36:42+00:00"
PROTOCOL = "7e23de343abaf9f9397fbdaf3e69098d453f67d563ed8b3969b672e44796f78f"
VETO = "veto-1-a140ca69ec"
TOL = 0.000551  # four-place model rounding followed by the three-place CS2 handoff
MAP = re.compile(r"[a-z0-9]{2,24}")


@lru_cache(maxsize=2)
def version(arm):
    import hltv, veto_serve, veto_model

    return op.version(
        "cs2-mr12-" + arm,
        __file__,
        rounds.__file__,
        op.__file__,
        tail.__file__,
        *((hltv.__file__,) if arm == "prior-1" else (veto_model.__file__, veto_serve.__file__)),
    )


def _keys(prob):
    if (
        not isinstance(prob, dict)
        or len(prob) != 7
        or any(
            not isinstance(k, str) or not MAP.fullmatch(rounds._key(k)) or not op.number(p) or not 0 <= p <= 1
            for k, p in prob.items()
        )
    ):
        return None
    keys = {rounds._key(k) for k in prob}
    return keys if len(keys) == 7 else None


def _valid(a, b, eps):
    return (
        a.keys() == b.keys()
        and all(abs(sum(x.values()) - 1) <= 7 * eps for x in (a, b))
        and all(a[k] + b[k] <= 1 + 2 * eps for k in a)
    )


def repaired(gi, forecast):
    """Only the known producer's exact, double-rounded seven-map signature.

    The second map was never conditioned on one fixed first map. Its raw
    marginal is a distribution over the same seven maps. Subtract only the
    surplus flat prior from each map, then remove rounding noise as usual.
    """
    p = gi.get("map_probs")
    if (
        not isinstance(p, (tuple, list))
        or len(p) != 2
        or not isinstance(forecast, dict)
        or forecast.get("source") != "HLTV vetoes"
        or forecast.get("map1") != p[0]
        or forecast.get("map2") != p[1]
    ):
        return None
    a, b = p
    if not _keys(a) or not _keys(b) or any(k != "de_" + rounds._key(k) for k in a.keys() | b.keys()):
        return None
    if any(abs(v - round(v, 3)) > 1e-10 for slot in p for v in slot.values()):
        return None
    if min(a.values()) < 0.5 / 7 - TOL or min(b.values()) < 0.5 / 6 - TOL:
        return None
    c = {k: v - (0.5 / 6 - 0.5 / 7) for k, v in b.items()}
    if not _valid(a, c, TOL) or any(a[k] + c[k] > 0.5 + 1 / 7 + 2 * TOL for k in a):
        return None
    return [dict(a), c], dict(
        source="hltv-seven", source_sha=op.digest(p), second_total=round(sum(b.values()), 6)
    )


def positions(receipt, seed):
    if not isinstance(receipt, dict) or (
        receipt.get("version") != VETO
        or receipt.get("event") != seed["event"]
        or not re.fullmatch("[0-9a-f]{16}", str(receipt.get("id")))
        or op.ts(receipt["start"]) != seed["locator"][7]
    ):
        return None
    made = op.ts(seed["known"])
    if not made - 86400 <= op.ts(receipt["generated"]) <= op.ts(receipt["seen"]) <= made:
        return None
    a, b = receipt["slots"]
    if (
        len(receipt["pool"]) != 7
        or not _keys(a)
        or not _keys(b)
        or set(receipt["pool"]) != set(a)
        or not _valid(a, b, 0.000000501)
    ):
        return None
    return [dict(a), dict(b)], dict(
        source=VETO, record=receipt["id"], computed=receipt["generated"], seen=receipt["seen"]
    )


def _input(res, seed, model):
    one = "single_protocol" in seed
    if (
        "issued" in seed
        or seed.get("period") != "maps12"
        or seed.get("sport") != "cs2"
        or seed["protocol"] != op.PROTOCOL
        or seed["version"] != model
        or seed["candidate_version"] != rounds.VERSION + ("+" + single.VERSION if one else "")
        or seed.get("variant") != "standard"
        or seed.get("promotional")
        or not op.ts(REGISTERED) <= op.ts(seed["baseline_at"]) == op.ts(seed["known"])
        or not 0 <= op.ts(seed["known"]) - op.ts(seed["quote_at"]) < 1800
        or op.ts(seed["known"]) + 2 >= op.ts(seed["start"])
    ):
        return None
    if one:
        if not single.enabled("cs2") or not single.valid(seed):
            return None
    elif seed["sides_offered"] != ["over", "under"]:
        return None
    b, g, nm, gi = (res[x] for x in ("book", "grade", "next_match", "grader_inputs"))
    q = b["quote"]
    pid = str(res["player_block"]["player"]["id"])
    slug = nm.get("slug") or f"hltv-{nm['hltv_match']}"
    at = op.ts(nm["start"])
    event = seed["event"]
    rev = op.digest([b["market_id"], g["line"], b["start"], {k: v for k, v in q.items() if k != "anchors"}])
    if (
        not re.fullmatch(r"hltv:[1-9][0-9]*", event)
        or (nm.get("hltv_match") and event != "hltv:" + str(nm["hltv_match"]))
        or (slug.startswith("hltv-") and slug[5:] != event[5:])
        or nm.get("maps")
        or gi.get("per_map")
        or not gi.get("map_stats")
        or pid != seed["player"]
        or str(nm["bo"]).lower() not in ("3", "bo3")
        or (gi.get("scope") or "12") != "12"
        or (g.get("scope") or "12") != "12"
        or g["prop"] not in ("hs", "kills")
        or g["prop"] != gi["prop"]
        or g["prop"] != seed["stat"]
        or g.get("line_type") != "standard"
        or gi["line"] != g["line"]
        or g["line"] != seed["line"]
        or g["lambda_final"] != seed["baseline"]
        or str(b["market_id"]) != seed["offer"]
        or b["book"] != seed["platform"]
        or rev != seed["revision"]
        or seed["locator"] != [slug, b["book"], str(b["market_id"]), pid, g["prop"], g["line"], event, at]
        or seed["ref"] != op.digest(["cs2", seed["locator"]])
    ):
        return None
    return gi


def _point(res, seed, gi, name, data):
    pair, info = data
    pv = (res.get("odds") or {}).get("provenance") or {}
    result = rounds.candidate(dict(gi, map_probs=pair), pv, op.ts(seed["known"]), seed["baseline"])
    facts = result["evidence"]
    if result["candidate"] is None or not (facts.get("map_support") or facts.get("hs_support")):
        return None
    facts.update(info, registration=PROTOCOL, control=seed["candidate_version"])
    one = "single_protocol" in seed
    row = op.prediction(
        **{k: seed[k] for k in (*op.IDENTITY, "line", "baseline_at", "known", "start", "locator")},
        ref=seed["locator"],
        base=seed["baseline"],
        model=seed["version"],
        variant=version(name) + ("+" + single.VERSION if one else ""),
        result=result,
        quote=None if one else ("standard", ("over", "under"), seed["quote_at"]),
    )
    if one:
        return single.tag(row, seed["sides_offered"][0], seed["quote_at"])
    g = res["grade"]
    method = "rounds_normal" if seed["stat"] == "kills" else "role_beta_binomial"
    return tail.attach(row, tail.triple(g.get("probs_raw") or {}, ""), method, lambda: rounds._chance(g, row))


def collect(queue, res, seed, model):
    if len(queue) > 2498 or not op.on("cs2") or os.getenv("SCOUT_CS2_POSITION_TRIAL", "1") != "1":
        return
    errors = (KeyError, IndexError, ValueError, TypeError, AttributeError, ArithmeticError)
    try:
        gi = _input(res, seed, model)
        if not gi:
            return
    except errors:
        return
    import veto_serve

    for name in ("prior-1", "positions-1"):
        try:
            data = (
                repaired(gi, res["player_block"].get("map_prediction"))
                if name == "prior-1"
                else positions(veto_serve.research_positions(seed["event"]), seed)
            )
            if data:
                point = _point(res, seed, gi, name, data)
                if point:
                    queue.append(point)
        except errors:
            continue
