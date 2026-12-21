"""grades-nhl-1220: SPORTS_NHL_GRADES=0 rolls an NHL letter back on both member paths (the board build's per-row policy and
the remove-only regate the served board runs), using a temporary pass table with one entry (the committed table is empty)."""
import json
from pathlib import Path

import pytest

from gradecore import nhl_grades
from sports.new_sports import member

ROOT = Path(__file__).resolve().parents[2]
SHA = "e0ca1d26d4b51d2a3457fb06603e9016087d891eb5fe7c13cd9520e856c7de63"
OFFER = {"platform": "prizepicks", "variant": "standard", "stat": "shots_on_goal", "scope": "full_game",
         "sides": ["over", "under"]}
RECEIPT = {"outcome_probs": {"over": 0.64, "under": 0.36, "push": 0.0}, "version": "ns-base-3", "artifact_sha256": SHA}


@pytest.fixture
def passing(tmp_path, monkeypatch):
    doc = json.loads((ROOT / "gradecore" / "nhl_grades_1220.json").read_text(encoding="utf-8"))
    doc["passing"] = [{"platform": "prizepicks", "stat": "shots_on_goal", "min_chance": 0.57}]
    p = tmp_path / "pass.json"
    p.write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setattr(nhl_grades, "TABLE", p)
    return p


def _doc(pol):
    return {"sport": "nhl", "rows": [{"row_id": "r1", "policy": pol, "offer": dict(OFFER),
                                      "forecast": {"version": RECEIPT["version"], "artifact_sha256": SHA}}]}


def test_on_letters_off_withholds_on_build_and_regate(passing):
    on = member._policy("nhl", OFFER, RECEIPT, {})
    assert on["letters"] and on["slip_ok"] and on["letter"] not in (None, "Lean") and on["chosen_side"] == "over"
    assert member.regate(_doc(on), {})["rows"][0]["policy"] == on                     # flag on: kept
    for off in ("0", "off"):
        env = {nhl_grades.FLAG: off}
        built = member._policy("nhl", OFFER, RECEIPT, env)
        assert not built["letters"] and built["letter"] is None and not built["slip_ok"] and built["stake_units"] == 0
        served = member.regate(_doc(on), env)["rows"][0]["policy"]                  # an already-built board, flag off
        assert served["letter"] is None and not served["slip_ok"] and served["label"] == "Model estimate"


def test_committed_table_letters_nothing_today():
    assert not member._policy("nhl", OFFER, RECEIPT, {})["letters"]


@pytest.mark.parametrize("v,want", [(None, True), ("", True), ("1", True), ("0", False), ("OFF", False), ("no", False)])
def test_runtime_flag_matches_gate(v, want):
    env = {} if v is None else {nhl_grades.FLAG: v}
    # sports/grader_runtime.py reads the same switch from the env (PG-01: it may not import nhl_grades)
    mirrored = env.get("SPORTS_NHL_GRADES", "1").strip().lower() not in ("0", "false", "no", "off")
    assert nhl_grades.enabled(env) is want and mirrored is want
    src = (ROOT / "sports" / "grader_runtime.py").read_text(encoding="utf-8")
    assert 'os.environ.get("SPORTS_NHL_GRADES", "1").strip().lower() not in ("0", "false", "no", "off")' in src


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
