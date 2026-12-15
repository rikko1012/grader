"""Rehearse a paired comparison on a tiny, synthetic, genuinely pregame board."""

from copy import deepcopy
from datetime import date

import pytest

import perf
from scripts import cs2_n0_impact as impact
from scripts import cs2_n0_inputs as inputs
from scripts import cs2_n0_preview as preview


def small():
    at = inputs._time("2026-12-15T05:41:11Z")
    start = "2026-12-15T10:00:00Z"
    row = {
        "sport": "cs2",
        "event": {
            "id": "hltv:101",
            "status": "scheduled",
            "teams": ["A", "B"],
            "start_utc": start,
            "lock_utc": start,
        },
        "player": {"id": 10, "name": "X", "team": "A", "opponent": "B"},
        "market": {"stat": "kills", "period": "map1", "line_type": "standard"},
        "offer": {
            "seen_at": "2026-12-15T05:37:31Z",
            "platform": "prizepicks",
            "offer_id": "pp:13",
            "line": 16,
            "over": {"offered": True, "payout": 1},
            "under": {"offered": True, "payout": 1},
        },
        "scout": {
            "model_version": "m",
            "projection": 15,
            "p_side": 0.55,
            "side": "under",
            "grade": "B-",
            "units": 0.5,
        },
    }
    a = {
        "book": "prizepicks",
        "source_id": "pp:13",
        "line": 16,
        "market_type": "standard",
        "over_offered": True,
        "under_offered": True,
    }
    saved = {
        "scope": "1",
        "line": 16,
        "line_type": "standard",
        "prop": "kills",
        "environment": {"tonight": "lan"},
    }
    f = dict(
        id=13,
        quote={"anchors": {"target": a}},
        inputs=saved,
        logged_at="2026-12-15T05:37:34Z",
        line=16,
        model_version="m",
        data_rev=f";sha={preview.BASE};",
        match_start=start,
        p_more=0.45,
        p_pick=0.55,
        pick="Less",
        grade="B-",
        units=0.5,
        **{"lambda": 15},
    )
    report = {
        "control_sha": preview.BASE,
        "control_matches": 1,
        "candidate_matches": 3,
        "carried": [preview.MATCH],
        "dropped": 0,
        "added": 2,
        "exact_refusal_replayed": True,
        "verified_digest_reconstructed": True,
    }
    old = {"pre": {1}, "late_in": set()}
    merged = {"pre": {1}, "late_in": {2, 101}}
    day = date(2026, 12, 14)

    def query(sql, p, limit):
        if "FROM players" in sql:
            return [(10, "X")]
        if "FROM teams" in sql:
            return [(11, "A"), (12, "B")]
        if sql == inputs._batch_sql()[0]:
            return [
                (10, 20, day, 15, 22, 9, True, 10, 1),
                (10, 21, day, 25, 22, 9, True, 10, 2),
                (10, 22, day, 55, 22, 9, True, 10, 101),
                (10, 23, date(2026, 12, 15), 55, 22, 9, True, 10, 2),
                (10, 24, date(2024, 1, 1), 55, 22, 9, True, 10, 2),
            ]
        if sql == inputs._batch_sql()[1]:
            return [(12, 20, day, 82, 22, 1), (12, 21, day, 74, 22, 2)]
        pytest.fail("unrecognized statement")

    data = inputs._inputs(query, report, old, merged, [row], at)
    pf = perf.project(
        [(day.toordinal(), 15, 22, 9, True, True)], [(day.toordinal(), 82, 22)], True, day.toordinal() + 1, "1"
    )
    pf.update(hltv_player_ids=[10], hltv_opp_team=12, player_maps=1, opp_maps=1)
    saved["perf"] = pf
    return data, {"records": [row]}, {"forecasts": [f]}


def test_strict_past_maps_and_live_clauses():
    d, b, _ = small()
    _, _, _, pm, om = impact.Maps(d, b).inputs(b["records"][0])
    assert [len(x) for x in (*pm, *om)] == [1, 2, 1, 2]
    assert [v[1] for v in pm[1]] == [15, 25]
    q, p = inputs._batch_sql()
    assert "ps.playerid, ps.mapid" in q and "LIMIT 80001" in q
    assert "t.teamid, t.mapid" in p and "LIMIT 40001" in p


@pytest.mark.parametrize(
    "case", ["duplicate", "n", "old", "digest", "target", "raw", "started", "clock", "bracket", "duplicate_id"]
)
def test_malformed_snapshot_rejected(case):
    data, b, _ = small()
    if case == "duplicate":
        data["player_rows"].append(data["player_rows"][0])
    if case == "n":
        data["player_rows"][0][-2] = 9
    if case == "old":
        data["player_rows"][0][-1] = None
    if case == "target":
        data["receipt"]["carried"] = [123]
    if case == "raw":
        data["receipt"]["exact_refusal_replayed"] = False
    if case == "started":
        b["records"][0]["event"]["lock_utc"] = "2026-12-15T05:00:00Z"
    if case == "clock":
        b["records"][0]["offer"]["seen_at"] = "2026-12-15T05:45:00Z"
    if case == "bracket":
        b["records"][0]["offer"]["line"] = 17
    if case == "duplicate_id":
        data["additions"].append(2)
    data.pop("sha256")
    data["sha256"] = inputs._fingerprint(data)
    if case == "digest":
        data["sha256"] = "z"
    with pytest.raises(preview.Stop):
        impact.Maps(data, b)


@pytest.mark.parametrize("case", ["start", "line", "price", "team", "expired", "late", "maps"])
def test_unverifiable_control_not_scored(case):
    data, b, v = small()
    f = v["forecasts"][0]
    if case == "start":
        f["match_start"] = "2026-12-15T11:00:00Z"
    if case == "line":
        f["line"] = 14
    if case == "price":
        f["quote"]["anchors"]["target"]["payout_over"] = 1.5
    if case == "team":
        f["inputs"]["perf"]["hltv_opp_team"] = 13
    if case == "expired":
        f["data_rev"] = "old"
    if case == "late":
        f["logged_at"] = "2026-12-15T08:00:00Z"
    if case == "maps":
        f["inputs"]["perf"]["player_maps"] = 3
    result = impact.assess(data, b, [v])
    assert result["rows"] == [] and sum(result["skipped"].values()) == 1


def test_grade_stake_changes_and_display_distinction(monkeypatch):
    data, b, v = small()
    original = deepcopy((data, b, v))

    def grade(gi, pf):
        updated = pf["player_maps"] == 2
        return (
            {"lambda_final": 17 if updated else 15, "p_more": 0.49 if updated else 0.45},
            {"side": "Less", "grade": "LEAN" if updated else "B-", "units": 0 if updated else 0.5},
        )

    monkeypatch.setattr(impact, "grade_arm", grade)
    result = impact.assess(data, b, [v])
    assert result["all_reproduced"]["grade_changed"] == result["all_reproduced"]["units_changed"] == 1
    assert result["displayed_terms_agree"]["controls"] == 1
    assert result["terms_changed"] == result["rows"]
    assert result["terms_changed"][0]["offer_id"] == "pp:13"
    assert original == (data, b, v)
    v["forecasts"][0]["grade"] = "B"
    assert impact.assess(data, b, [v])["skipped"] == {"grade_not_reproduced": 1}
