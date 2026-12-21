"""sel-1 (2026-12-17): stats whose top grades did not win above break-even on later results are shown as Lean."""
import pytest

from sports import grade_rules as gr


def _x(letter="A", side="over"):
    return {"ln": side, "gr": letter, "pl": 0.62}


@pytest.mark.parametrize("league,stat", [("nba", "points"), ("nfl", "rec_yds"), ("nfl", "rush_att"), ("nfl", "rush_yds")])
def test_listed_stats_show_as_lean_and_keep_side_and_chance(league, stat, monkeypatch):
    monkeypatch.setenv("SPORTS_SEL1", "1")
    for letter in ("A", "B", "C"):
        x = _x(letter)
        assert gr.mark_sel(league, {"stat": stat}, x)
        assert x == {"ln": "over", "gr": "Lean", "pl": 0.62, "gr0": letter, "mr": "sel-1", "mw": gr.SEL_WHY}


@pytest.mark.parametrize("league,stat", [("nba", "threes"), ("nba", "rebounds"), ("nba", "assists"), ("nfl", "rec"),
                                         ("nfl", "pass_yds"), ("nhl", "points"), ("cbb", "points")])
def test_other_stats_and_leagues_keep_their_letters(league, stat, monkeypatch):
    monkeypatch.setenv("SPORTS_SEL1", "1")
    x = _x()
    assert not gr.mark_sel(league, {"stat": stat}, x) and x == _x()


def test_a_lean_a_hold_and_no_side_are_left_alone(monkeypatch):
    monkeypatch.setenv("SPORTS_SEL1", "1")
    for x in ({"ln": "over", "gr": "Lean"}, {"b": "side"}, {"ln": None, "gr": "A"}, None):
        before = dict(x) if x else x
        assert not gr.mark_sel("nba", {"stat": "points"}, x) and x == before


def test_off_switch(monkeypatch):
    monkeypatch.setenv("SPORTS_SEL1", "0")
    x = _x()
    assert not gr.mark_sel("nba", {"stat": "points"}, x) and x == _x() and not gr.sel_on("nba")


def test_slips_and_tracked_picks_read_the_board_lean(monkeypatch):
    monkeypatch.setenv("SPORTS_SEL1", "1")
    x = _x("B", "under")
    gr.mark_sel("nba", {"stat": "points"}, x)
    marks = gr.marks_of([{"quotes": [{"record_id": "r1", "x": x}, {"record_id": "r2", "x": _x()}]}])
    assert marks == {"r1": {"gr": "Lean", "mr": "sel-1", "ln": "under"}}
    monkeypatch.setattr(gr, "marks", lambda league: marks)
    assert gr.letter_for("nba", "r1", "under", "B") == "Lean" and gr.letter_for("nba", "r2", "over", "A") == "A"


def test_the_mvlean_preview_still_reads_the_letter_before_any_rule(monkeypatch):
    monkeypatch.setenv("SPORTS_SEL1", "1")
    x = _x("B")
    gr.mark_sel("nba", {"stat": "points"}, x)
    assert gr.preview_letter(x) == "B"


def test_board_build_end_to_end(tmp_path, monkeypatch):
    """The NBA points A of the grade-rules world is a Lean on the board file, in the marks file and in the manifest."""
    from sports import store
    from sports.tests.test_grade_rules_1121 import _build_world, _snap_quotes
    con = store.connect()
    r2, _ = _build_world(con, 19.5)
    qs, marks, manifest = _snap_quotes(con, tmp_path / "off")
    assert qs[r2]["x"]["gr"] == "A" and manifest["grade_rules"]["sel"] == {"version": "sel-1", "on": False, "stats": ["points"]}
    monkeypatch.setenv("SPORTS_SEL1", "1")
    qs, marks, manifest = _snap_quotes(con, tmp_path / "on")
    x = qs[r2]["x"]
    assert x["gr"] == "Lean" and x["gr0"] == "A" and x["mr"] == "sel-1" and x["ln"] == "over" and x["mw"] == gr.SEL_WHY
    assert marks[r2]["gr"] == "Lean" and manifest["grade_rules"]["sel"]["on"] is True
    con.close()


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
