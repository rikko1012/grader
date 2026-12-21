"""Publication is independent from raw history and calibration experiments."""
import pytest
import json

from offer_contracts import expansion_reliability as rel
from scripts import review_expansion_reliability as review
from sports import expansion_board as board, expansion_elig, expansion_forecasts, expansion_research, expansion_settle


def test_band_boundaries_match_the_existing_model_review():
    assert rel.COUNT == expansion_forecasts.VERSION == review.VERSION
    assert rel.UPPER == expansion_settle.BANDS[-1][0]
    assert rel.EXTREME == expansion_elig.RATIO_P_MIN


def test_research_payload_is_filtered_without_modifying_the_original(tmp_path, monkeypatch):
    f = dict(id="a", sport="soccer", platform="underdog", model_version=rel.COUNT, grade="A+",
             p_over=.93, p_under=.07, p_side=.93, side="over", p_push=0, projection=3.7, sample=13,
             inputs=[{"value": 7}], grade_reason=["raw chance 93%"], lean_cap={"model_letter": "A+"})
    raw = {"sport": "soccer", "forecasts": {"a": f}, "offers": [], "version": "snapshot-test"}
    monkeypatch.setattr(board, "_RESEARCH_BODIES", {})
    monkeypatch.setattr(board, "root", lambda sport: tmp_path)
    monkeypatch.setattr(expansion_research, "attach", lambda sport, data: raw)
    monkeypatch.setenv("EXPANSION_RELIABILITY", "1")
    protected = json.loads(board.research_body("soccer", raw))["forecasts"]["a"]
    assert rel.protected(protected) and protected["id"] == "a" and protected["projection"] == 3.7
    assert "A+" not in json.dumps(protected) and "93%" not in json.dumps(protected)
    assert f["grade"] == "A+" and f["p_side"] == .93
    monkeypatch.setenv("EXPANSION_RELIABILITY", "0")
    assert json.loads(board.research_body("soccer", raw))["forecasts"]["a"] == f


def test_daily_calibration_uses_only_reviews_known_before_issue_day():
    # All early events started in time, but the 100th review arrived during the trial day.
    first = dict(event_id="1", side="over", outcome="under", p_side=.94,
                 made_at="2026-11-01T04:04:00Z", start="2026-11-01T05:00:00Z",
                 known_at="2026-11-02T06:01:08Z")
    samples = [dict(first, event_id=str(i)) for i in range(100)]
    samples[-1]["known_at"] = "2026-11-03T00:00:00Z"
    same_day = dict(first, event_id="101", made_at="2026-11-03T09:04:00Z", start="2026-11-03T10:10:10Z",
                    known_at="2026-11-05T00:00:00Z")
    next_day = dict(same_day, event_id="102", made_at="2026-11-04T00:00:00Z", start="2026-11-04T10:10:10Z")
    scored = review.walk(samples + [same_day, next_day])
    assert len(scored) == 1 and scored[0][0] == next_day and .5 <= scored[0][1] < next_day["p_side"]
    assert review.fit([("one-match", 1., 1)] * 300) is None
    assert review.fit([(str(i), 1., 1) for i in range(100)]) <= 1


def test_shared_offer_contract_uses_only_the_standard_library():
    """This view rule must never pull in a sport, stake writer or grade engine."""
    import ast
    from pathlib import Path
    import sys

    root = Path(rel.__file__).parent
    for path in (root / "__init__.py", Path(rel.__file__)):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf8"))):
            if isinstance(node, ast.Import):
                assert all(a.name.split(".")[0] in sys.stdlib_module_names for a in node.names)
            if isinstance(node, ast.ImportFrom):
                assert not node.level and node.module.split(".")[0] in sys.stdlib_module_names


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
