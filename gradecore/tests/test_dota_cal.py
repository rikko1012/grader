"""DOTA-CAL-1 (CAL_PROTOCOL_1211.md): calibrators, the walk-forward rule, the export and the report, on synthetic rows."""
import json
import os
import sys
import types
from datetime import timedelta

import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from gradecore import dota_cal as dc, dota_policy as dp, dota_release as dr
from gradecore.tests.test_dota_release import COHORT, T0, leg_rows


def legs_from(rows):
    import dota_cal_export
    legs, _ = dota_cal_export.cohort_legs(rows, COHORT)
    return [x for x in legs if x["pooled"]]


def synthetic(n, *, p=0.70, hit=0.55, side_of=lambda i: "over" if (i // 10) % 2 == 0 else "under", hours=3, seed=1):
    """n legs, one every `hours` hours, stated p on the engine's side, winning with chance `hit`."""
    rng = np.random.default_rng(seed)
    rows = []
    for i in range(n):
        rows += leg_rows(i, T0 + timedelta(hours=hours * i), side=side_of(i), p=p, win=bool(rng.random() < hit))
    return rows


def test_export_matches_the_release_selection_and_writes_no_look(tmp_path):
    rows = synthetic(40)
    legs = legs_from(rows)
    sel, _ = dr.select([r for r in rows if r.get("kind") != "forecast" or r.get("cohort") == COHORT])
    assert len(legs) == len(dr.pooled(dr.settle(sel, rows))) == 40
    assert all(x["status"] in ("win", "loss") and x["p_over_decided"] is not None and x["offered_sides"] for x in legs)
    import dota_cal_export
    out = tmp_path / "rel" / "cal" / "legs.json"
    src = tmp_path / "rows.jsonl"
    src.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    assert dota_cal_export.main(["--rows", str(src), "--out", str(out)]) == 0
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert doc["cohorts"][COHORT]["decided_pooled"] == 40
    assert sorted(p.name for p in (tmp_path / "rel").rglob("*")) == ["cal", "legs.json"]     # no look file, no ledger


def test_walk_forward_never_sees_a_result_before_it_is_known():
    rows = synthetic(400, hours=1)
    legs = legs_from(rows)
    wf, used = dc.walk_forward(legs, "K1")
    for leg, u in zip(legs, used):
        known = sum(1 for t in legs if dr.ts(t["start_at"]) + dc.RESULT_LAG <= dr.ts(leg["made_at"]))
        assert u["n_train"] == known
    assert used[0]["n_train"] == 0 and used[0]["params"] is None                # too few -> identity
    # flipping every outcome that was not yet known must not move an earlier leg's calibrator
    k = 250
    cut = dr.ts(legs[k]["made_at"])
    flipped = [dict(x, actual=(3 if x["actual"] == 6 else 6)) if dr.ts(x["start_at"]) + dc.RESULT_LAG > cut else x
               for x in legs]
    for x in flipped:
        if x["actual"] is not None and x["side"]:
            x["status"] = "win" if (x["actual"] > x["line"]) == (x["side"] == "over") else "loss"
    _, used2 = dc.walk_forward(flipped, "K1")
    assert used2[k] == used[k]


def test_shrink_and_platt_pull_an_overconfident_engine_toward_its_hit_rate():
    legs = legs_from(synthetic(600, p=0.70, hit=0.55, seed=3))
    tr = [x for x in legs if dc._over_outcome(x) is not None]
    po, y = [x["p_over_decided"] for x in tr], [dc._over_outcome(x) for x in tr]
    s = dc.fit("K1", po, y)["s"]
    assert 0.1 < s < 0.6                                   # 0.70 stated, ~0.55 hit: s near 0.25
    k2 = dc.fit("K2", po, y)
    assert dc.B_RANGE[0] <= k2["b"] < 0.7 and dc.A_RANGE[0] <= k2["a"] <= dc.A_RANGE[1]
    assert abs(dc.apply("K1", {"s": s}, 0.7) - 0.55) < 0.04


def test_intercept_moves_picks_to_the_side_that_wins():
    # engine leans Over at 55% everywhere, but the Over lands only 30% of the time
    rng = np.random.default_rng(5)
    rows = []
    for i in range(400):
        rows += leg_rows(i, T0 + timedelta(hours=3 * i), side="over", p=0.55, win=bool(rng.random() < 0.30))
    legs = legs_from(rows)
    tr = [x for x in legs if dc._over_outcome(x) is not None]
    a = dc.fit("K3", [x["p_over_decided"] for x in tr], [dc._over_outcome(x) for x in tr])["a"]
    assert a < 0
    x = dc.recalibrated(legs[-1], "K3", {"a": a})
    assert x["side"] == "under" and x["p"] > 0.5
    assert x["status"] == ("win" if legs[-1]["status"] == "loss" else "loss")


def test_one_sided_line_keeps_its_only_side():
    rows = leg_rows(1, T0, side="over", p=0.6, sides=("over",))
    leg = legs_from(rows)[0]
    x = dc.recalibrated(leg, "K3", {"a": -2.0})
    assert x["side"] == "over" and x["p"] < 0.5


def test_report_uses_rules_3_to_6_and_is_never_a_release_artifact():
    legs = legs_from(synthetic(420, p=0.70, hit=0.55, seed=7))
    doc = dc.evaluate(legs, COHORT, generated_at="2026-12-11T00:00:00+00:00")
    assert doc["schema"] == dc.SCHEMA and doc["method"] == "walk-forward historical"
    assert doc["split"]["held_out"] == 300 and doc["split"]["development"] == 120
    assert doc["chosen"] in dc.CANDIDATES
    assert [r["id"] for r in doc["candidates"][doc["chosen"]]["rules_3_6"]] == [3, 4, 5, 6]
    assert doc["verdict"] == "walkforward_not_passed" and doc["failing_rules"]       # 55% hit: no EV above break-even
    assert doc["digest"] == dc.digest(doc)
    assert dp.artifact_problems(doc, COHORT)                                           # never accepted as a look
    assert dp.grade(0.7, 0.3, 0.0, ("over", "under"), "prizepicks", COHORT, artifact=doc,
                    env={dp.PROMOTE_ENV: doc["cohort"]["id"]})["letter"] is None
    for k in dc.CANDIDATES:
        held = doc["candidates"][k]["held_out"]
        assert {"over", "under", "pooled"} <= set(held)


def test_k0_matches_the_release_settlement():
    legs = legs_from(synthetic(60, seed=9))
    wf, _ = dc.walk_forward(legs, "K0")
    assert [(x["side"], x["p"], x["status"]) for x in wf] == [(x["side"], x["p"], x["status"]) for x in legs]


def test_cal_run_exports_only_and_never_runs_the_release_check(monkeypatch, tmp_path):
    import time
    import dota_cal_run as dcr
    import dota_release_run as drr
    monkeypatch.setenv("DOTA_RELEASE_DIR", str(tmp_path / "release"))
    monkeypatch.setattr(dcr, "_S", {"running": False, "step": None, "started_at": None, "finished_at": None, "result": None,
                                    "tail": {}, "admission": None})
    seen = []

    def run(cmd, **kw):
        seen.append(cmd)
        return types.SimpleNamespace(returncode=0, stdout="{}", stderr="")
    ok = {"allowed": True}
    monkeypatch.setattr(drr, "_S", dict(drr._S, running=True))
    assert dcr.start(run=run, admission=lambda: ok)["started"] is False             # one heavy Dota export at a time
    monkeypatch.setattr(drr, "_S", dict(drr._S, running=False))
    assert dcr.start(run=run, admission=lambda: ok)["started"] is True
    for _ in range(300):
        if not dcr._S["running"]:
            break
        time.sleep(0.01)
    assert [c[2] for c in seen] == ["dota_release_export", "dota_cal_export"]
    assert not any("gradecore" in c or "dota-release" in c for c in seen)
    assert seen[1][-1] == str(dcr.legs_path()) and dcr._S["result"] == "ok"
    assert dcr.saved()["state"] == "not_run"                                          # the fake run wrote nothing


def test_protocol_file_is_the_registered_one():
    assert dc.protocol_sha256() == dc.PROTOCOL_SHA256


def test_end_to_end_rows_file_to_legs_file_to_report(tmp_path):
    import dota_cal_export
    rows = synthetic(330, seed=11)
    src = tmp_path / "rows.jsonl"
    src.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    legs = tmp_path / "legs.json"
    assert dota_cal_export.main(["--rows", str(src), "--out", str(legs)]) == 0
    rep = tmp_path / "report.json"
    after = (T0 + timedelta(hours=3 * 300)).isoformat()
    assert dc.main(["--legs", str(legs), "--out", str(rep), "--after", after]) == 0
    doc = json.loads(rep.read_text(encoding="utf-8"))
    assert doc["digest"] == dc.digest(doc) and doc["split"]["held_out"] == 300 and doc["split"]["development"] == 30
    assert doc["candidates"]["K0"]["after"]["pooled"]["n"] == 30
    assert {"two_sided", "one_sided", "two_sided|over"} <= set(doc["candidates"]["K0"]["held_out"])
    with pytest.raises(SystemExit):
        dc.main(["--legs", str(legs), "--out", str(rep)])                          # never overwritten


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
