"""Regrade only matched pregame controls with the paired, verified N0 memberships.

All input snapshots are local. Do not run the live N0 worker or infer effects on
a full-history CM-2 mean from a shift in its perf-2 comparison.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import UTC, date, datetime
from pathlib import Path

import cs2_cm3
import perf
from perf_shadow import grade_arm
from scripts.cs2_n0_inputs import _batch, _fingerprint, _time
from scripts.cs2_n0_preview import BASE, MATCH, Stop, _body, _require

SCOPES = {"map1": "1", "maps12": "12", "maps123": "123"}


class Maps:
    def __init__(self, data, board):
        self.rows = _batch(board, data["at"])
        self.players = {int(k): v for k, v in data["player_names"].items()}
        content = dict(data, player_names=self.players)
        _require(
            content.pop("sha256") == _fingerprint(content) and data["board_hash"] == _fingerprint(self.rows),
            "snapshot or paired board changed",
        )
        receipt = data["receipt"]
        _require(
            receipt["control_sha"] == BASE
            and receipt["carried"] == [MATCH]
            and receipt["dropped"] == 0
            and receipt["verified_digest_reconstructed"] is True
            and receipt["exact_refusal_replayed"] is True
            and receipt["control_matches"] + receipt["added"] == receipt["candidate_matches"]
            and len(data["additions"]) == len(set(data["additions"])) == receipt["added"]
            and MATCH not in data["additions"],
            "unverified membership",
        )
        self.clubs = data["clubs"]
        self.pm = defaultdict(list)
        self.om = defaultdict(list)
        self.additions = set(data["additions"])
        seen = set()

        def check(kind, who, mid, map_id, old):
            key = (kind, who, mid, map_id)
            _require(
                type(old) is bool and key not in seen and (mid in self.additions) == (old is False),
                "inconsistent map row",
            )
            seen.add(key)

        for pid, mid, _map, d, k, r, h, lan, n, old in data["player_rows"]:
            check("p", pid, mid, _map, old)
            _require(n == 10, "incomplete player row")
            self.pm[pid].append(
                (mid, old, (date.fromisoformat(d).toordinal(), k, r, h, lan, not (h == 0 and k >= 12)))
            )
        for tid, mid, _map, d, k, r, old in data["opponent_rows"]:
            check("o", tid, mid, _map, old)
            self.om[tid].append((mid, old, (date.fromisoformat(d).toordinal(), k, r)))

    def inputs(self, r):
        event, p = r["event"], r["player"]
        player, oid = p["id"], self.clubs.get(p["opponent"])
        _require(self.players.get(player) == p["name"] and p["team"] in self.clubs, "identity_unverified")
        _require(oid is not None, "opponent_unverified")
        target = int(event["id"].split(":")[1])
        day = datetime.fromtimestamp(_time(event["start_utc"]), UTC).date().toordinal()

        def select(src):
            selected = [(old, v) for m, old, v in src if m != target and day - 420 <= v[0] < day]
            return [v for old, v in selected if old], [v for _, v in selected]

        pm = select(self.pm[player])
        om = select(self.om[oid])
        return player, oid, day, pm, om


def _native(versions, at):
    by_id = {}
    for doc in versions:
        for f in doc.get("forecasts", doc.get("rows", ())):
            if not f.get("inputs") or not f.get("quote") or _time(f["logged_at"]) > at:
                continue
            q = json.loads(f["quote"]) if isinstance(f["quote"], str) else f["quote"]
            a = ((q or {}).get("anchors") or {}).get("target") or {}
            key = (a.get("book"), a.get("source_id"))
            if all(key) and (key not in by_id or f["id"] > by_id[key][0]["id"]):
                by_id[key] = (f, a)
    return by_id


def _control(r, by_id):
    o, event, m = r["offer"], r["event"], r["market"]
    key = (o["platform"], o["offer_id"])
    _require(key in by_id, "no_forecast")
    f, a = by_id[key]
    gi = f["inputs"]
    s = r["scout"]
    _require(_time(f["match_start"]) == _time(event["start_utc"]) > _time(f["logged_at"]), "start_mismatch")
    _require(
        f["line"] == gi["line"] == a["line"] == o["line"]
        and gi["scope"] == SCOPES[m["period"]]
        and m["stat"] == gi["prop"]
        and m["line_type"] == gi["line_type"] == a["market_type"]
        and all(a[k + "_offered"] == o[k]["offered"] for k in ("over", "under")),
        "offer_mismatch",
    )
    _require(
        f["model_version"] == s["model_version"]
        and ";sha=" + BASE + ";" in f["data_rev"]
        and (s["projection"], s["p_side"], s["side"])
        == (f["lambda"], f["p_pick"], {"More": "over", "Less": "under"}.get(f["pick"])),
        "board_mismatch",
    )
    _require(
        not any(
            a.get(k + "_" + side) != o[side].get(k)
            and not (
                k == "payout"
                and o["platform"] == "prizepicks"
                and a.get(k + "_" + side) is None
                and o[side].get(k) == 1.0
            )
            for side in ("over", "under")
            for k in ("price", "payout")
        ),
        "price_mismatch",
    )
    return f


def _grade(gi, pf):
    g, v = grade_arm(gi, pf)
    return {
        "mean": g["lambda_final"],
        "p_more": g["p_more"],
        "side": v["side"],
        "grade": v["grade"],
        "units": v["units"],
    }


def replay(record, f, inputs):
    gi = f["inputs"]
    saved = gi["perf"]
    env = (gi.get("environment") or {}).get("tonight")
    _require(env in ("online", "lan", None), "unknown_environment")
    player, oid, day, pm, om = inputs
    _require(
        saved.get("hltv_player_ids") == [player]
        and saved.get("hltv_opp_team") in (None, oid)
        and (not om[0] or saved.get("hltv_opp_team") == oid),
        "forecast_identity",
    )
    _require(saved["version"] in ("perf-3", "perf-2", *cs2_cm3.VERSIONS) and pm[0], "fallback_route")
    # a saved forecast is replayed with the spread it was made with
    name = saved["version"] if saved["version"] not in cs2_cm3.VERSIONS else saved["perf2"].get("version") or "perf-2"
    spread = perf.SPREAD if name == perf.VERSION else perf.SPREAD_PERF2
    projections = [
        perf.project(pm[i], om[i], None if env is None else env == "lan", day, gi["scope"], gi["prop"],
                     spread=spread, version=name)
        for i in range(2)
    ]
    expected = saved["perf2"] if saved["version"] in cs2_cm3.VERSIONS else saved
    _require(
        abs(expected["lambda"] - projections[0]["lambda"]) < 1e-8
        and len(pm[0]) == saved["player_maps"]
        and len(om[0]) == saved["opp_maps"],
        "baseline_inputs_differ",
    )
    before = _grade(gi, saved)
    _require(
        tuple(before.values()) == (f["lambda"], f["p_more"], f["pick"], f["grade"], f["units"]),
        "grade_not_reproduced",
    )
    after = deepcopy(saved)
    if saved["version"] in cs2_cm3.VERSIONS:
        _require(
            gi["scope"] == "12"
            and saved["cm2_live"].get("tables_sha")
            and saved["cm2_live"].get("artifact_sha"),
            "unverified_cm2",
        )
        # CM-2 consumes its independent full tables for both kills and HS.
        after["perf2"] = {k: projections[1].get(k, v) for k, v in saved["perf2"].items()}
    else:
        after.update(projections[1])
    after.update(player_maps=len(pm[1]), opp_maps=len(om[1]), opp_known=bool(om[1]))
    if om[1]:
        after["hltv_opp_team"] = oid
    o, s, p = record["offer"], record["scout"], record["player"]
    published = ((s.get("grade") or "LEAN"), s.get("units")) == (f["grade"], f["units"])
    return {
        "id": f["id"],
        "event": record["event"]["id"],
        "stat": gi["prop"],
        "scope": gi["scope"],
        "offer_id": o["offer_id"],
        "platform": o["platform"],
        "line": o["line"],
        "line_type": gi["line_type"],
        "player": p["name"],
        "team": p["team"],
        "opponent": p["opponent"],
        "board_terms_also_match": published,
        "board_grade": s.get("grade"),
        "board_units": s.get("units"),
        "board_reason": s.get("stake_reason"),
        "source": saved["version"],
        "player_maps_added": len(pm[1]) - len(pm[0]),
        "opponent_maps_added": len(om[1]) - len(om[0]),
        "before": before,
        "after": _grade(gi, after),
    }


def _summary(rows):
    out = Counter()
    for r in rows:
        out["controls"] += 1
        a, b = r["before"], r["after"]
        for k in a:
            out[k + "_changed"] += int(a[k] != b[k])
        out["new_player_maps"] += int(r["player_maps_added"] > 0)
        out["new_opponent_maps"] += int(r["opponent_maps_added"] > 0)
    return dict(out)


def assess(data, board, versions):
    maps = Maps(data, board)
    native = _native(versions, data["at"])
    result = []
    availability = defaultdict(Counter)
    skips = Counter()
    for r in maps.rows:
        name = r["market"]["period"]
        a = availability[name]
        a["offers"] += 1
        try:
            inputs = maps.inputs(r)
            pm, om = inputs[-2:]
            a["verified_pair"] += 1
            a["player_gains"] += int(len(pm[1]) > len(pm[0]))
            a["opponent_gains"] += int(len(om[1]) > len(om[0]))
            a["either_gains"] += int(len(pm[1]) > len(pm[0]) or len(om[1]) > len(om[0]))
            f = _control(r, native)
            result.append(replay(r, f, inputs))
        except Stop as exc:
            skips[str(exc)] += 1
    changes = [x for x in result if any(x["before"][k] != x["after"][k] for k in ("side", "grade", "units"))]
    return {
        "terms_changed": changes,
        "displayed_terms_agree": _summary([x for x in result if x["board_terms_also_match"]]),
        "pooled_stake_caps_replayed": False,
        "forecast_records": sum(len(v.get("forecasts", v.get("rows", ()))) for v in versions),
        "verified_at": data["at"],
        "membership": data["receipt"],
        "snapshot_sha256": data["sha256"],
        "board": len(maps.rows),
        "exposure": dict(availability),
        "skipped": dict(skips),
        "all_reproduced": _summary(result),
        "by_route": {
            k: _summary([x for x in result if x["source"] == k]) for k in sorted({x["source"] for x in result})
        },
        "rows": result,
        "live_action": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("board", type=Path)
    parser.add_argument("forecasts", nargs="+", type=Path)
    args = parser.parse_args()
    print(
        json.dumps(
            assess(_body(args.snapshot), _body(args.board), [_body(p) for p in args.forecasts]),
            indent=2,
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
