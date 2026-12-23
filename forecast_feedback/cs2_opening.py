"""First-map research with a verified offer control and the existing in-memory history snapshot.

No SQL, network or member data changes. The all-tier history comparison stays
distinct from the pinned history and from the two-map production model.
"""

from __future__ import annotations

from datetime import datetime, timezone
from functools import lru_cache
import math
import os
import zlib

import perf

from . import cs2_rounds as rounds, opportunity as op, tail_probability as tail

REGISTERED = "2026-12-14T20:24:31Z"
PROTOCOL = "e50fa3b58ee83971ec64a1d5733ea24acdebb62749380636a5010fbdeb3dbf73"


@lru_cache(maxsize=2)
def version(name):
    import perf, perf_shadow

    code = op.version(
        "cs2-map1-" + name,
        __file__,
        op.__file__,
        tail.__file__,
        rounds.__file__,
        perf_shadow.__file__,
        perf.__file__,
    )
    return code


def _series(gi, pv, start, made):
    """A BO1 match winner is also the map winner. Never substitute a BO3 price."""
    chance = gi.get("p_team_market")
    try:
        observed = op.ts(pv.get("retrieved_at") or pv["event_last_observed"])
        max_age = 300 if pv.get("selected") == "polymarket" else 1800
        age = pv.get("quote_age_s")
        selected = op.ts(pv["selected_at"])
        # quote_age_s is measured at selection, not at retrieval.
        if (
            not rounds._prob(chance)
            or pv.get("selected") not in ("thunderpick", "oddspapi", "polymarket")
            or pv.get("source") != pv.get("selected")
            or pv.get("market") != "Match Winner"
            or not rounds._prob(pv.get("p_team"))
            or abs(pv["p_team"] - chance) > 0.00001
            or not rounds._prob(pv.get("p_opp"))
            or abs(pv["p_opp"] + chance - 1) > 0.00001
            or pv.get("series_format") != "bo1"
            or pv.get("availability") != "current"
            or pv.get("blip") is not False
            or pv.get("draws_possible") is not False
            or op.ts(pv["canonical_start"]) != start
            or not pv.get("fixture_id")
            or not 0 <= made - observed <= max_age
            or not observed <= selected <= made
            or (age is not None and (not op.number(age) or age < 0 or age + made - selected > max_age))
            or (pv.get("source_updated_at") and not 0 <= made - op.ts(pv["source_updated_at"]) <= max_age)
        ):
            return None
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    return chance


def _history(res, start, made):
    """Only the just-built fh-1 snapshot for the same leg. Read-only, no new lookups."""
    import perf_shadow as fh

    saved = res.get("_fh1") or {}
    rec = saved.get("rec") or {}
    pub = rec.get("published") or {}
    grade = res["grade"]
    gi = res["grader_inputs"]
    day = datetime.fromtimestamp(start, timezone.utc).date().toordinal()
    if (
        rec.get("challenger") != "fh-1"
        or rec.get("scope") != "1"
        or rec.get("prop") != grade["prop"]
        or rec.get("line") != grade["line"]
        or rec.get("day") != day
        or (rec.get("n0_check") or {}).get("exact") is not True
        or pub.get("proj_version") not in perf.LIVE_VERSIONS + perf.LIVE_VERSIONS_BO3
        or pub.get("proj_version") != grade.get("projection_source")
        or pub.get("lambda") != grade["lambda_final"]
        or pub.get("p_more") != grade.get("p_more")
        or rec.get("gi_sha") != fh.sha({k: v for k, v in gi.items() if k not in ("perf", "odds_check")})
    ):
        raise ValueError("control_unverified")
    stamped = op.ts(rec["computed_at"])
    read = rec["read_at"]
    if (
        not op.ts(REGISTERED) <= stamped <= made
        or made - stamped > 120
        or any(not 0 <= stamped - op.ts(read[k]) <= 24 * 3600 for k in ("player", "opp"))
    ):
        raise ValueError("history_timestamp")
    key = rec["inputs_sha"]
    label, packed = saved["bodies"][key]
    if label != "snapshot" or not isinstance(packed, bytes) or len(packed) > 400000:
        raise ValueError("snapshot_missing")
    snap = fh.unpack(packed)
    if (
        fh.sha(snap) != key
        or snap["day"] != day
        or snap["scope"] != "1"
        or snap["prop"] != grade["prop"]
        or not snap["player"]["id"]
        or not snap["opp"]["id"]
        or not snap.get("opponent")
    ):
        raise ValueError("snapshot_identity")
    pf = fh.project_arm("fh1", snap)
    if (
        pf.get("version") not in perf.LIVE_VERSIONS
        or not op.number(pf.get("lambda"))
        or pf["lambda"] <= 0
        or (rec.get("fh1") or {}).get("lambda_perf") != pf["lambda"]
        or pf["history_rounds_weighted"] <= 0
    ):
        raise ValueError("unverified_player_exposure")
    note = dict(
        protocol_map1=PROTOCOL,
        inputs_sha=key,
        control_sha=rec["gi_sha"],
        computed_at=rec["computed_at"],
        data_read={k: read[k] for k in ("player", "opp")},
        history="fh-1",
        sample_maps=pf["player_maps"],
        additional_maps=rec["adds"]["player_maps"],
        opponent_maps=pf["opp_maps"],
        opponent_factor=pf["opp_factor"],
        opponent_sample_rounds=pf["opp_rounds_weighted"],
        rate=pf["rate"],
        hs_share=pf["hs_per_kill"],
        lan=snap["lan"],
    )
    return pf, note


def _measure(pf, info, stat, exposure, line):
    import perf

    k = pf["rate"] * pf["opp_factor"] * exposure
    if not 0 < k < 100 or not 0 <= pf["hs_per_kill"] <= 1:
        raise ValueError("invalid_rate")
    c = perf.kills_c(pf, "1")
    if stat == "kills":
        value = k
        prob = tail.normal(k, c * math.sqrt(max(1, k)), line)
    else:
        p = perf.hs_pmf(k, "1", pf["hs_per_kill"], c=c)
        value = math.fsum(i * v for i, v in p.items())
        prob = tuple(
            math.fsum(v for i, v in p.items() if take(i))
            for take in (lambda i: i > line, lambda i: i < line, lambda i: i == line)
        )
    return op.estimate(value, expected_rounds=exposure, kill_mean=k, **info), prob


def comparisons(res, start, made):
    """Return both predeclared arms for the same line, including explicit abstentions."""
    grade = res["grade"]
    gi = res["grader_inputs"]
    stats = (grade["prop"], grade["line"])
    try:
        pf, info = _history(res, start, made)
        full = _measure(pf, info, stats[0], pf["rounds_per_map"], stats[1])
    except (KeyError, TypeError, ValueError, AttributeError, IndexError, ArithmeticError, zlib.error) as exc:
        reason = (
            str(exc)
            if type(exc) is ValueError and str(exc).isidentifier() and len(str(exc)) < 40
            else "missing_replay"
        )
        skipped = op.skip(reason, protocol_map1=PROTOCOL), None
        return {"history-1": skipped, "bo1-rounds-1": skipped}
    pv = gi.get("odds_provenance") or {}
    win = _series(gi, pv, start, made)
    if win is None:
        price = op.skip("no_fresh_bo1_price", **info), None
    else:
        expectation, overtime = rounds.round_expectation(win)
        ar = dict(
            info,
            market=pv["selected"],
            market_at=pv.get("retrieved_at") or pv.get("event_last_observed"),
            market_key=op.digest([pv["fixture_id"], pv.get("sig")]),
            map_win=win,
            overtime=overtime,
        )
        price = _measure(pf, ar, stats[0], expectation, stats[1])
    return {"history-1": full, "bo1-rounds-1": price}


def predict(res, verdict, model, at, event):
    if (
        not op.on("cs2")
        or os.getenv("SCOUT_CS2_OPENING_TRIAL", "1") != "1"
        or verdict.get("state") != "GRADE"
        or not isinstance(event, str)
        or not event.startswith("hltv:")
        or not event[5:].isdigit()
        or op.ts(at) < op.ts(REGISTERED)
    ):
        return []
    gi, g = res.get("grader_inputs") or {}, res.get("grade") or {}
    b, nm = res["book"], res["next_match"]
    q = b["quote"]
    if (
        str(nm.get("bo")).lower() not in ("1", "bo1")
        or str(gi.get("bo")).lower() not in ("1", "bo1")
        or str(g.get("scope")) != "1"
        or str(gi.get("scope")) != "1"
        or g.get("projection_source") not in perf.LIVE_VERSIONS + perf.LIVE_VERSIONS_BO3
        or g.get("prop") not in ("kills", "hs")
        or gi.get("prop") != g["prop"]
        or gi.get("line") != g.get("line")
        or gi.get("line_type") != "standard"
        or g.get("line_type") != "standard"
        or q.get("feed_odds_type") != "standard"
        or b["book"] not in ("prizepicks", "underdog")
        or not b.get("market_id")
        or q.get("over_available") is not True
        or q.get("under_available") is not True
        or not q.get("board_at")
        or not nm.get("start")
        or not b.get("start")
        or (nm.get("hltv_match") and "hltv:" + str(nm["hltv_match"]) != event)
    ):
        return []
    made, start, listed = map(op.ts, (at, nm["start"], b["start"]))
    if (
        abs(start - listed) > 1800
        or not 0 <= made - op.ts(q["board_at"]) <= 1800
        or made + 2 >= min(start, listed)
    ):
        return []
    pid = res["player_block"]["player"]["id"]
    slug = nm.get("slug") or "hltv-" + event[5:]
    locator = [slug, b["book"], str(b["market_id"]), str(pid), g["prop"], g["line"], event, start, "map1"]
    revision = op.digest(
        [b["market_id"], g["line"], b["start"], {k: v for k, v in q.items() if k != "anchors"}]
    )
    trials = []
    for name, (result, probs) in comparisons(res, start, made).items():
        row = op.prediction(
            sport="cs2",
            event=event,
            stat=g["prop"],
            period="map1",
            platform=b["book"],
            player=pid,
            offer=b["market_id"],
            revision=revision,
            line=g["line"],
            base=g["lambda_final"],
            model=model,
            variant=version(name),
            baseline_at=at,
            known=at,
            start=op.iso(min(start, listed)),
            ref=locator,
            locator=locator,
            result=result,
            quote=("standard", ("over", "under"), q["board_at"]),
        )
        method = "first_kills" if g["prop"] == "kills" else "first_headshots"
        trials.append(tail.attach(row, tail.triple(g.get("probs_raw") or {}, ""), method, lambda p=probs: p))
    return trials
