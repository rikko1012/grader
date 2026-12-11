"""S3 gradecore/new_sports_policy.py: fail closed until a registered evaluation passes for the exact sport + version."""
import json

import pytest

from gradecore import new_sports_policy as nsp

MV = "ns-base-1"
SIDES = ("over", "under")


def withheld(out):
    return (out["letter"] is None and out["stake_units"] == 0.0 and out["slip_ok"] is False
            and out["chosen_side"] is None and out["label"] == "Model estimate" and out["letters"] is False)


def artifact(tmp_path, sport="wnba", version=MV, protocol="NS-REL-1", **over):
    doc = {"schema": nsp.ARTIFACT_SCHEMA, "protocol": protocol, "protocol_sha256": "a" * 64, "now_source": "wall_clock",
           "cohort": {"sport": sport, "model_version": version}, "kind": "look", "verdict": nsp.ELIGIBLE,
           "thresholds": [{"id": 1, "pass": True}, {"id": 2, "pass": True}], **over}
    doc["digest"] = nsp.body_digest(doc)
    path = tmp_path / f"{sport}-{version}-{protocol}.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    return {nsp.ARTIFACT_ENV: str(path)}


def test_off_by_default():
    out = nsp.grade("wnba", 0.7, 0.3, 0.0, SIDES, "prizepicks", MV, env={})
    assert withheld(out) and out["withheld"] == ["no registered evaluation named"]
    assert out["chances"] == {"over": pytest.approx(0.7), "under": pytest.approx(0.3)}


def test_well_formed_passing_artifact_is_still_withheld_without_a_registered_protocol(tmp_path):
    assert nsp.REGISTERED_PROTOCOLS == {}
    out = nsp.grade("wnba", 0.7, 0.3, 0.0, SIDES, "prizepicks", MV, env=artifact(tmp_path))
    assert withheld(out) and "evaluation protocol is not registered" in out["withheld"]


def test_wrong_version_or_sport_stays_withheld(tmp_path, monkeypatch):
    monkeypatch.setattr(nsp, "REGISTERED_PROTOCOLS", {"NS-REL-1": "a" * 64})
    nsp._cache.update(key=None, doc=None, t=0.0)
    ok = nsp.grade("wnba", 0.7, 0.3, 0.0, SIDES, "prizepicks", MV, env=artifact(tmp_path))
    assert ok["letters"] is True and ok["chosen_side"] == "over"        # the gate opens only in this exact case
    nsp._cache.update(key=None, doc=None, t=0.0)
    other = nsp.grade("wnba", 0.7, 0.3, 0.0, SIDES, "prizepicks", "ns-base-2", env=artifact(tmp_path))
    assert withheld(other) and "evaluated model version differs from the forecast's" in other["withheld"]
    nsp._cache.update(key=None, doc=None, t=0.0)
    sport = nsp.grade("cbb", 0.7, 0.3, 0.0, SIDES, "prizepicks", MV, env=artifact(tmp_path))
    assert withheld(sport) and "evaluated sport differs from the offer's" in sport["withheld"]


def test_edited_or_failed_artifacts_stay_withheld(tmp_path, monkeypatch):
    monkeypatch.setattr(nsp, "REGISTERED_PROTOCOLS", {"NS-REL-1": "a" * 64})
    env = artifact(tmp_path)
    path = env[nsp.ARTIFACT_ENV]
    doc = json.loads(open(path, encoding="utf-8").read())
    doc["thresholds"][0]["pass"] = False                           # edited without re-digesting
    open(path, "w", encoding="utf-8").write(json.dumps(doc))
    nsp._cache.update(key=None, doc=None, t=0.0)
    out = nsp.grade("wnba", 0.7, 0.3, 0.0, SIDES, "prizepicks", MV, env=env)
    assert withheld(out) and "artifact digest does not match its contents" in out["withheld"]
    nsp._cache.update(key=None, doc=None, t=0.0)
    failed = nsp.grade("wnba", 0.7, 0.3, 0.0, SIDES, "prizepicks", MV,
                       env=artifact(tmp_path, verdict="not_eligible", protocol="NS-REL-1"))
    assert withheld(failed)
    nsp._cache.update(key=None, doc=None, t=0.0)
    missing = nsp.grade("wnba", 0.7, 0.3, 0.0, SIDES, "prizepicks", MV, env={nsp.ARTIFACT_ENV: str(tmp_path / "nope.json")})
    assert withheld(missing) and missing["withheld"] == ["no release evaluation"]


def test_invalid_chances_rejected():
    with pytest.raises(ValueError):
        nsp.grade("wnba", 0.7, 0.4, 0.0, SIDES, "prizepicks", MV, env={})
