"""PG-01 runtime evidence must stay owner-only, safe on rollback, and never authorize a release."""

import json


import grading_runtime
import server
from gradecore import runtime_state as rs
from tests.test_audit13_site import get, site  # noqa: F401


def test_web_runtime_is_read_only_and_redacted(site, monkeypatch):  # noqa: F811
    monkeypatch.setattr(server, "ADMIN_TOKEN", "tok123")
    token = "NEVER_EXPOSE_THIS_TEST_VALUE"
    for key in [
        "SCOUT_DOTA_GRADES_OWNER_ON",
        "SCOUT_DOTA_GRADES_PROMOTED",
        "SCOUT_NEWSPORTS_EVAL_ARTIFACT",
        "ADMIN_TOKEN",
        "CS2_SOURCE_TOKEN",
        "RENDER_GIT_COMMIT",
        "LOL_LPF1_STATS",
    ]:
        monkeypatch.setenv(key, token)
    path = "/admin/grading-runtime.json"
    assert get(path).code == 404
    assert get(path + "?token=tok123").code == 404

    def read():
        r = get(path, headers={"X-Admin-Token": "tok123"})
        assert r.code == 200
        doc = r.body()
        assert token not in json.dumps(doc) and "tok123" not in json.dumps(doc)
        assert doc["flags"]["cs2.kill_cap"] == 0.78
        assert doc["artifacts"]["cs2.cm2"]["state"] == "ok"
        return doc

    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")
    original = read()
    monkeypatch.setenv("SCOUT_UNITS_ALL", "0")
    rolled = read()
    assert original["versions"] == rolled["versions"]
    assert original["policy_hash"] != rolled["policy_hash"]
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")
    assert read()["policy_hash"] == original["policy_hash"]


def test_dota_distinguishes_worker_version_and_thresholds(monkeypatch):
    version = "dota-lane-2+abcde"
    doc = {"status": {"last_pass": {"model_version": version, "ok_at": 1_791_111_111}}}
    current = 1_791_111_211
    old = {"cohorts": {"prior": {}}}
    monkeypatch.setenv("SCOUT_DOTA_GRADES_OWNER_ON", version)
    r = grading_runtime.dota_evidence(doc, old, current)
    assert r["eligibility"] == "version_mismatch" and r["state"] == "current" and r["override_matches"]
    assert grading_runtime.dota_evidence(doc, old, current + 2700)["state"] == "stale"
    failed = {
        "cohorts": {version: {"verdict": "not_passed_at_look", "thresholds": [{"id": 5, "pass": False}]}}
    }
    f = grading_runtime.dota_evidence(doc, failed, current)
    assert f["failed_checks"] == [5] and f["eligibility"] == "not_passed"
    assert grading_runtime.dota_evidence({}, failed, current)["state"] == "missing"
    assert grading_runtime.dota_evidence(doc, failed, current - 500)["state"] == "missing"


def test_configuration_alerts_and_partial_deploy(monkeypatch):
    monkeypatch.setenv("RENDER_GIT_COMMIT", "a" * 40)
    w = rs.report(
        "web",
        {"dota.worker": True, "member.cfb": True},
        {},
        {},
        {"dota": {"state": "stale", "model_version": "v", "eligibility": "not_passed"}},
    )
    a = rs.report("sports", {"member.cfb": True}, {}, {})
    assert {r["stage"] for r in rs.assess(w, a)} == {"worker", "release"}
    assert rs.assess(w, {})[0]["reason"] == "missing_runtime"
    a["commit"] = "b" * 40
    a["flags"]["member.cfb"] = False
    assert {r["stage"] for r in rs.assess(w, a, {"web": "old"})} == {
        "worker",
        "release",
        "switches",
        "deployment",
        "web",
    }


def test_artifact_io_is_bounded(tmp_path):
    f = tmp_path / "fixture.json"
    assert rs.fingerprint(f) == {"state": "missing"}
    with f.open("wb") as out:
        out.truncate(rs.MAX_FILE + 1)
    assert rs.fingerprint(f) == {"state": "too_large"}
    assert rs.calibration(lambda: ({}, "file"))["state"] == "inactive_or_missing"

    def no_read():
        raise ValueError("unavailable")

    assert rs.calibration(no_read) == {"state": "invalid"}


def test_sanitized_replay_can_identify_positive_on_model_zero():
    from scripts.grading_baseline import audit
    import units_all

    # Selected fields from a 2026-12-13 SOCCER response. Player and offer identifiers removed.
    r = {
        "sport": "soccer",
        "player": {"name": "private"},
        "offer": {
            "platform": "prizepicks",
            "offer_id": "sensitive",
            "revision": "a",
            "under": {"offered": True},
        },
        "scout": {
            "grade": "A+",
            "units": 3.0,
            "units_model": 0.0,
            "p_side": 0.7208964554876651,
            "side": "under",
        },
        "slip_ok": True,
    }
    b = {"sport": "soccer", "records": [r]}
    result = audit({"board": b, "card": {"record": r}})
    assert result["counts"]["model_zero_positive"] == result["counts"]["conflicts"] == 1
    assert result["card"]["same"] and not units_all.staked(r["scout"])
    assert "private" not in json.dumps(result) and "sensitive" not in json.dumps(result)
    # A different price revision must not count as a matching receipt.
    alt = dict(r, offer=dict(r["offer"], revision="b"))
    assert audit({"board": b, "card": {"record": alt}})["card_unmatched"]


def test_worker_owned_settings_bounded_typed_and_fresh(tmp_path):
    now = 1791540100
    good = dict(version="lc-1", model="lpf-1", cal=False, autofit=True, lpf1=True, markets=["kills", "secret"],
                active=["kills", "assists:mid"], source="file", hash="a"*16, secret="secret")
    def check(snap, t=now):
        (tmp_path / "status.json").write_text(json.dumps(dict(at=t, grading=snap)))
        return grading_runtime.lol_status(tmp_path, now)
    assert grading_runtime.lol_status(tmp_path, now)[1]["state"] == "missing"
    flags, item = check(good)
    assert flags["markets"] == ["kills"] and "secret" not in str(flags)
    assert flags["cal"] is False and item["active"] == ["assists:mid", "kills"]
    assert check(good, now - 301) == ({}, {"state": "stale"})
    assert check(dict(good, cal="0")) == ({}, {"state": "unreadable"})
    assert check(dict(good, source=None, hash=None))[1]["state"] == "inactive_or_missing"
    assert check(dict(good, secret="x" * 1050000))[1]["state"] == "too_large"
