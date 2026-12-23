"""Prospective BO1 comparisons for a scheduled opponent with no team history.

An empty, timestamped live opponent cache entry is different from a missing
query or a failed replay. Never change the existing arms or the member grade.
"""

from __future__ import annotations

from datetime import datetime, timezone
from functools import lru_cache
import os
import zlib

import perf

from . import cs2_opening as opening, cs2_rounds as rounds, opportunity as op, tail_probability as tail

REGISTERED = "2026-12-15T04:22:16.184770+00:00"
PROTOCOL = "1f27d81aea01ba0b1f36bcd936e22f29b6f5b3e87edff50a4cb7c879231a747f"


@lru_cache(maxsize=2)
def version(name):
    import perf, perf_shadow

    return op.version(
        "cs2-map1-new-opp-" + name,
        __file__,
        opening.__file__,
        rounds.__file__,
        op.__file__,
        tail.__file__,
        perf_shadow.__file__,
        perf.__file__,
    )


def _player(res, seed):
    import perf_shadow as fh

    gi = res["grader_inputs"]
    g = res["grade"]
    m = res["next_match"]
    rec = res["_fh1"]["rec"]
    check = rec["n0_check"]
    pub = rec["published"]
    read = rec["read_at"]
    made = op.ts(seed["baseline_at"])
    at = op.ts(rec["computed_at"])
    start = op.ts(m["start"])
    day = datetime.fromtimestamp(start, timezone.utc).date().toordinal()
    if (
        read["opp"] is not None
        or not op.ts(REGISTERED) <= at <= made
        or made - at > 120
        or not all(0 <= at - op.ts(read[k]) < 86400 for k in ("player", "live_player", "live_opp"))
        or not all(
            check[k] is True
            for k in ("exact", "player_read_consistent", "opp_read_consistent", "published_reproduced")
        )
        or rec["challenger"] != "fh-1"
        or rec["scope"] != "1"
        or rec["prop"] != g["prop"]
        or rec["day"] != day
        or rec["line"] != g["line"]
        or pub["proj_version"] not in perf.LIVE_VERSIONS
        or g["projection_source"] not in perf.LIVE_VERSIONS
        or pub["lambda"] != g["lambda_final"]
        or pub["p_more"] != g["p_more"]
        or rec["gi_sha"] != fh.sha({k: v for k, v in gi.items() if k not in ("perf", "odds_check")})
    ):
        return
    key = rec["inputs_sha"]
    label, packed = res["_fh1"]["bodies"][key]
    if label != "snapshot" or not isinstance(packed, bytes) or len(packed) > 400000:
        return
    snap = fh.unpack(packed)
    opp = snap["opp"]
    name = m["opponent"]
    if (
        fh.sha(snap) != key
        or snap["scope"] != "1"
        or snap["prop"] != g["prop"]
        or snap["day"] != day
        or not isinstance(name, str)
        or name.strip().casefold() in ("", "?", "tbd", "unknown", "tba")
        or snap["opponent"] != name
        or opp["live_source"] != "live cache"
        or opp["id"] is not None
        or opp["live_id"] is not None
        or opp["live"] != []
        or opp["extra"] != []
        or rec["adds"]["opp_maps"] != 0
    ):
        return
    for part in ("live_id", "id"):
        ids = snap["player"][part]
        if type(ids) is not list or len(ids) != 1 or str(ids[0]) != seed["player"]:
            return
    live = fh.project_arm("live", snap)
    pf = fh.project_arm("fh1", snap)
    if (
        live["version"] not in perf.LIVE_VERSIONS
        or pf["version"] not in perf.LIVE_VERSIONS
        or abs(live["lambda"] - pub["lambda"]) > 0.0050001
        or rec["fh1"]["lambda_perf"] != pf["lambda"]
        or pf["opp_factor"] != 1.0
        or live["opp_factor"] != 1.0
        or pf["opp_maps"]
        or not pf["history_rounds_weighted"] > 0
        or not pf["player_maps"] > 0
    ):
        return
    return pf, dict(
        protocol_new_opponent=PROTOCOL,
        history="player_only",
        opponent="no_team_history",
        opponent_factor=1.0,
        opponent_maps=0,
        inputs_sha=key,
        control_sha=rec["gi_sha"],
        computed_at=rec["computed_at"],
        player_read=read["player"],
        empty_club_read=read["live_opp"],
        sample_maps=pf["player_maps"],
        additional_maps=rec["adds"]["player_maps"],
        rate=pf["rate"],
        hs_share=pf["hs_per_kill"],
        lan=snap["lan"],
    )


def _arms(res, seed):
    found = _player(res, seed)
    if not found:
        return
    pf, info = found
    args = (seed["stat"], pf["rounds_per_map"], seed["line"])
    yield "player-1", opening._measure(pf, info, *args)
    gi = res["grader_inputs"]
    pv = gi.get("odds_provenance") or {}
    p = opening._series(gi, pv, op.ts(res["next_match"]["start"]), op.ts(seed["baseline_at"]))
    if p is None:
        yield "market-1", (op.skip("no_fresh_bo1_price", **info), None)
    else:
        expected, ot = rounds.round_expectation(p)
        fact = dict(
            info,
            market=pv["selected"],
            market_at=pv.get("retrieved_at") or pv["event_last_observed"],
            market_key=op.digest([pv["fixture_id"], pv.get("sig")]),
            map_win=p,
            overtime=ot,
        )
        yield "market-1", opening._measure(pf, fact, seed["stat"], expected, seed["line"])


def _new(res, seed, model):
    # The direct caller only supplies this row from the native map-1 collector
    # on this invocation. A previous offer or an imported row cannot qualify.
    if (
        "issued" in seed
        or seed.get("period") != "map1"
        or seed["sport"] != "cs2"
        or seed["candidate_version"] != opening.version("history-1")
        or seed.get("missing") != "missing_replay"
        or seed.get("variant") != "standard"
        or seed.get("sides_offered") != ["over", "under"]
        or seed["version"] != model
        or op.ts(seed["baseline_at"]) < op.ts(REGISTERED)
    ):
        return []
    g, b, nm = res["grade"], res["book"], res["next_match"]
    if (
        str(nm["bo"]).lower() not in ("1", "bo1")
        or str(g["scope"]) != "1"
        or str(res["player_block"]["player"]["id"]) != seed["player"]
        or g["lambda_final"] != seed["baseline"]
        or g["line"] != seed["line"]
        or g["prop"] != seed["stat"]
        or str(b["market_id"]) != seed["offer"]
        or b["book"] != seed["platform"]
        or seed["event"] != seed["locator"][6]
        or (nm.get("hltv_match") and "hltv:" + str(nm["hltv_match"]) != seed["event"])
        or seed["locator"][7] != op.ts(nm["start"])
        or seed["locator"][-1] != "map1"
    ):
        return []
    out = []
    for name, (point, chance) in _arms(res, seed):
        row = op.prediction(
            **{k: seed[k] for k in (*op.IDENTITY, "line", "baseline_at", "known", "start", "locator")},
            ref=seed["locator"],
            base=seed["baseline"],
            model=model,
            variant=version(name),
            result=point,
            quote=("standard", ("over", "under"), seed["quote_at"]),
        )
        if seed["ref"] != row["ref"]:
            return []
        method = "first_kills" if g["prop"] == "kills" else "first_headshots"
        out.append(tail.attach(row, tail.triple(g.get("probs_raw") or {}, ""), method, lambda p=chance: p))
    return out


def extend(queue, prior, res, model):
    if (
        len(queue) != prior + 2
        or prior < 0
        or len(queue) > 2498
        or not op.on("cs2")
        or os.getenv("SCOUT_CS2_NEW_OPP_TRIAL", "1") != "1"
        or os.getenv("SCOUT_CS2_OPENING_TRIAL", "1") != "1"
    ):
        return
    try:
        queue.extend(_new(res, queue[prior], model))
    except (KeyError, TypeError, ValueError, AttributeError, IndexError, ArithmeticError, zlib.error):
        return
