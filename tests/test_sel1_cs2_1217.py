"""sel-1 (2026-12-17): CS2 kills letters show as Lean on every member surface; headshots keep theirs. Display only."""
import pytest

import letter_containment as lc


@pytest.fixture(autouse=True)
def on(monkeypatch, tmp_path):
    monkeypatch.setenv("CS2_SEL1", "1")
    monkeypatch.delenv("SCOUT_LETTER_CONTAINMENT", raising=False)
    monkeypatch.delenv("SCOUT_CONTAIN_CS2", raising=False)
    monkeypatch.setattr(lc, "_calibration_held", lambda sport: False)
    lc.configure(tmp_path)


def row(prop, grade="B", units=1.0):
    return {"id": prop, "prop": prop, "side": "More", "p": 0.61, "grade": grade, "model_grade": grade, "units": units}


def test_state_holds_kills_only():
    assert lc.state("cs2") == {"contained": False, "stats": ["kills"], "source": "sel-1"}
    assert lc.contained("cs2", "kills") and not lc.contained("cs2", "hs") and not lc.contained("cs2")
    assert lc.state("lol")["stats"] == []


def test_board_rows_kills_lean_headshots_unchanged():
    doc = lc.cs2_board({"rows": [row("kills"), row("hs", "A-", 1.5)]})
    k, h = doc["rows"]
    assert k["grade"] == "LEAN" and k["model_grade"] == "LEAN" and k["letter_held"] and k["side"] == "More" and k["p"] == 0.61
    assert h == row("hs", "A-", 1.5)
    assert doc["letter_hold"]["stats"] == ["kills"] and doc["letter_hold"]["banner"] is None    # owner 2026-12-21: no sel-1 banner


def test_card_kills_verdict_is_lean_and_headshots_card_is_untouched():
    res = lc.cs2_card({"grade": {"prop": "kills"}, "verdict": row("kills", "A", 2.0)})
    assert res["verdict"]["grade"] == "LEAN" and res["verdict"]["p"] == 0.61 and res["letter_hold"]["stats"] == ["kills"]
    hs = {"grade": {"prop": "hs"}, "verdict": row("hs", "A", 2.0)}
    assert lc.cs2_card(hs) == hs


def test_off_switch_restores_everything(monkeypatch):
    monkeypatch.setenv("CS2_SEL1", "0")
    assert lc.state("cs2") == {"contained": False, "stats": [], "source": "flag off"}
    doc = {"rows": [row("kills")]}
    assert lc.cs2_board(doc) == doc


def test_with_the_older_check_on_the_two_lists_merge(monkeypatch):
    monkeypatch.setenv("SCOUT_LETTER_CONTAINMENT", "1")
    st = lc.state("cs2")
    assert "kills" in st["stats"] or st["contained"]


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
