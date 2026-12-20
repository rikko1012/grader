"""grades-nhl-1220: the NHL letter gate (gradecore/nhl_grades.py) and its hook in new_sports_policy."""
import hashlib
import json
from pathlib import Path

import pytest

from gradecore import new_sports_policy as nsp
from gradecore import nhl_grades

ROOT = Path(__file__).resolve().parents[2]
SHA = "e0ca1d26d4b51d2a3457fb06603e9016087d891eb5fe7c13cd9520e856c7de63"


def _grade(p_over, platform="prizepicks", stat="shots_on_goal", sha=SHA, env=None, sport="nhl", version="ns-base-3"):
    return nsp.grade(sport, p_over, 1 - p_over, 0.0, ("over", "under"), platform, version, env=env or {},
                     stat=stat, scope="full_game", model_artifact_sha256=sha)


@pytest.fixture
def passing(tmp_path, monkeypatch):
    doc = json.loads((ROOT / "gradecore" / "nhl_grades_1220.json").read_text(encoding="utf-8"))
    doc["passing"] = [{"platform": "prizepicks", "stat": "shots_on_goal", "min_chance": 0.57, "strong": False}]
    p = tmp_path / "pass.json"
    p.write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setattr(nhl_grades, "TABLE", p)
    return p


def test_committed_table_matches_evidence_and_protocol():
    tab = json.loads((ROOT / "gradecore" / "nhl_grades_1220.json").read_text(encoding="utf-8"))
    ev = json.loads((ROOT / tab["evidence"]).read_text(encoding="utf-8"))
    proto = (ROOT / "gradecore" / "nhl_grades_protocol_1220.md").read_bytes().replace(b"\r\n", b"\n")
    assert tab["schema"] == nhl_grades.SCHEMA and tab["protocol"] == ev["protocol"] == "nhl-g-1220"
    assert tab["protocol_sha256"] == ev["protocol_sha256"] == hashlib.sha256(proto).hexdigest()
    assert [(x["platform"], x["stat"], x["min_chance"]) for x in tab["passing"]] == \
        [(x["platform"], x["stat"], x["band"]) for x in ev["passing_L"]]
    assert ev["live_model"] == [f"{tab['model_version']}@{tab['model_artifact_sha256']}"]
    # only PrizePicks standard could pass (Underdog side payouts were not saved)
    assert all(t["pass"] is False for t in ev["tests"] if t["platform"] == "underdog")


def test_today_no_nhl_letters():
    # 2026-12-20: zero markets passed, so the gate authorises nothing and NHL stays a model estimate
    g = _grade(0.70)
    assert g["letter"] is None and g["stake_units"] == 0 and not g["slip_ok"] and g["label"] == nsp.MEMBER_LABEL
    assert nhl_grades.status("ns-base-3", {}, platform="prizepicks", variant="standard", stat="shots_on_goal",
                             scope="full_game", model_artifact_sha256=SHA) is None


def test_passing_market_letters_and_band(passing):
    g = _grade(0.62)
    assert g["letters"] and g["letter"] not in (None, "Lean") and g["chosen_side"] == "over" and g["slip_ok"]
    low = _grade(0.44)                                    # Under at 56%: a letter band under the tested 57% -> Lean, 0U
    assert low["letter"] == "Lean" and low["stake_units"] == 0 and low["label"] == "Lean Under" and low["chosen_side"] == "under"
    assert abs(low["chosen_p"] - 0.56) < 1e-9


def test_band_hunk_turns_a_letter_into_lean(passing):
    doc = json.loads(passing.read_text(encoding="utf-8"))
    doc["passing"][0]["min_chance"] = 0.60
    passing.write_text(json.dumps(doc) + "  ", encoding="utf-8")
    g = _grade(0.59)            # 59% clears PrizePicks' 57.7% break-even (shared policy B+), but the tested band is 60%
    assert g["letter"] == "Lean" and g["stake_units"] == 0 and g["label"] == "Lean Over" and g["chosen_side"] == "over"
    assert _grade(0.61)["letter"] not in (None, "Lean")


@pytest.mark.parametrize("kw", [dict(platform="underdog"), dict(stat="points"), dict(sha="0" * 64),
                                dict(version="ns-base-2"), dict(sport="cbb")])
def test_exact_cohort_only(passing, kw):
    g = _grade(0.66, **kw)
    assert g["letter"] is None and not g["slip_ok"] and g["withheld"]


@pytest.mark.parametrize("off", ["0", "false", "OFF", "no"])
def test_switch_off(passing, off):
    g = _grade(0.66, env={nhl_grades.FLAG: off})
    assert g["letter"] is None and g["withheld"]
    assert nhl_grades.enabled({nhl_grades.FLAG: ""}) and nhl_grades.enabled({})


@pytest.mark.parametrize("body", ["{", json.dumps({"schema": "other", "passing": []}), json.dumps([1, 2])])
def test_malformed_table_fails_closed(tmp_path, monkeypatch, body):
    p = tmp_path / "bad.json"
    p.write_text(body, encoding="utf-8")
    monkeypatch.setattr(nhl_grades, "TABLE", p)
    assert _grade(0.7)["letter"] is None


def test_bad_band_ignored(passing):
    doc = json.loads(passing.read_text(encoding="utf-8"))
    doc["passing"][0]["min_chance"] = True
    passing.write_text(json.dumps(doc) + " ", encoding="utf-8")       # size change -> re-read
    assert _grade(0.7)["letter"] is None


def test_evidence_digest():
    tab = json.loads((ROOT / "gradecore" / "nhl_grades_1220.json").read_text(encoding="utf-8"))
    body = (ROOT / tab["evidence"]).read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(body).hexdigest() == tab["evidence_sha256"]
