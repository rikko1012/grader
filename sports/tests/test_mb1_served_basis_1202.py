"""mb-1 served basis (sb-1, Codex decision 2026-12-02): every surface records and checks the chance the board SHOWED.

Repros for the eight switch-on defects the independent review of 9cf3d99b confirmed (workflow wf_2075ba91-d06):
 1 hub index x kept the model chance -> hub check_leg / live_check refused the leg   (tests/test_mb1_hub_basis_1202.py)
 2 board / card Track sent the model chance -> picks.check refused it                (here: JS + server)
 3 hub Auto-build admitted 0U market rows the sports member pool holds                (tests/test_mb1_hub_basis_1202.py)
 4 sheet kept a snapshot mb-1 letter under the owner's kill switch                    (here)
 5 hub receipts froze the model chance beside the market letter                       (tests/test_mb1_hub_basis_1202.py)
 6 board 'Add to slip' showed the model chance labelled 'Grader chance'               (here: JS)
 7 a forecast-less mb-1 pick was recorded without the letter shown                    (here: JS + server)
 8 board / card Track refused on BOTH sides of a forecast-backed mb-1 row             (here: server)
A stale basis (the switch or the kill switch changed after the page was served) is refused with an explicit refresh."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from sports import containment, grade_rules, picks
from sports.tests import slip_world as w
from sports.tests.test_market_grade_mb1 import _pool_marks, _sheet_pf, con  # noqa: F401 - shared fixture / helpers

WEB = Path(__file__).resolve().parents[2] / "web" / "sports"
MARK = {"gr": "B", "ln": "over", "mb": "mb-1", "pl": 0.58, "pp": 0.05}


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for k in ("SPORTS_MARKET_GRADE", "SPORTS_CONTAIN_NBA", "SPORTS_CONTAIN_NFL"):
        monkeypatch.delenv(k, raising=False)
    containment.reset_cache()
    yield
    containment.reset_cache()


# ------------------------------------------------------------------------------------------------------------ JS
@pytest.fixture(scope="module")
def js():
    if shutil.which("node") is None:
        pytest.skip("node not installed")
    r = subprocess.run(["node", str(Path(__file__).with_name("ui_mb1_basis_test.js")), str(WEB)],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_board_leg_carries_the_shown_book_price_on_both_sides(js):     # defects 2, 6, 8
    o, u = js["over"], js["under"]
    assert (o["p_win"], round(o["p_loss"], 6), o["p_push"], o["chance_src"], o["research_grade"]) == (0.58, 0.4, 0.02, "mb-1", "B")
    assert (round(u["p_win"], 6), u["p_loss"], u["p_push"], u["chance_src"], u.get("research_grade")) == (0.4, 0.58, 0.02, "mb-1", None)


def test_forecast_less_market_leg_has_a_chance_and_its_letter(js):     # defect 7
    n = js["nofc"]
    assert n.get("forecast_id") is None and (n["p_win"], n["chance_src"], n["research_grade"]) == (0.58, "mb-1", "B")
    t = js["track_nofc"]
    assert t["forecast_id"] is None and t["basis"] == "mb-1" and t["grade"] == "B"
    assert t["shown"] == {"p_over": 0.58, "p_under": pytest.approx(0.4), "p_push": 0.02}


def test_track_item_sends_the_shown_basis(js):                         # defects 2, 8
    t = js["track_over"]
    assert (t["forecast_id"], t["basis"], t["grade"], t["surface"]) == ("fc1", "mb-1", "B", "board")
    assert t["shown"] == {"p_over": 0.58, "p_under": pytest.approx(0.4), "p_push": 0.02}
    u = js["track_under"]
    assert (u["basis"], u["grade"], u["surface"]) == ("mb-1", None, "card")
    assert u["shown"] == {"p_over": 0.58, "p_under": pytest.approx(0.4), "p_push": 0.02}


def test_model_leg_and_its_track_item_are_unchanged(js):
    m, t = js["model"], js["track_model"]
    assert "chance_src" not in m or m["chance_src"] is None
    assert (m["p_win"], m["p_loss"], m["research_grade"]) == (0.45, 0.55, "C")
    assert t == {"platform": "prizepicks", "record_id": "offer:prizepicks:9:r1:ef", "side": "over", "forecast_id": "fc9",
                 "shown": {"p_over": 0.45, "p_under": 0.55, "p_push": 0.0}, "grade": "C", "surface": "board"}


def test_slip_rows_label_the_book_price(js):                           # defect 6
    assert "Book price 58.0%" in js["row_board_mb"] and "Grader chance" not in js["row_board_mb"]
    assert "Grader chance 45.0%" in js["row_model"]


def test_copied_slip_items_carry_the_basis_only_on_market_legs(js):
    assert js["copied_mb"]["basis"] == "mb-1" and js["copied_mb"]["shown"]["p_over"] == 0.6
    assert "basis" not in js["copied_model"]


# --------------------------------------------------------------------------------------------------- server (pk-1)
def _item(leg, side=None, shown=None, basis="mb-1", fid=True, grade=None):
    side = side or leg["side"]
    item = {"platform": leg["platform"], "record_id": leg["record_id"], "side": side,
            "forecast_id": leg["forecast_id"] if fid else None, "surface": "board", "grade": grade, "shown": shown}
    if basis:
        item["basis"] = basis
    return item


def _mkt(pl=0.58, pp=0.05, ln="over"):
    o = 1.0 - pl - pp
    return {"p_over": pl if ln == "over" else o, "p_under": o if ln == "over" else pl, "p_push": pp}


def test_board_track_records_the_shown_book_price_on_the_market_side(con, monkeypatch):   # defects 2, 8
    legs, _ = _pool_marks(con, monkeypatch, MARK)
    rec = picks.check(con, _item(legs["barnes"], shown=_mkt(), grade="B"), now=w.NOW)
    assert rec["displayed_source"] == "mb-1" and rec["grade_shown"] == "B" and "grade_not_recorded" not in rec
    assert {k: round(v, 4) for k, v in rec["displayed"].items()} == {"p_over": 0.58, "p_under": 0.37, "p_push": 0.05}
    assert rec["basis"] == {"rule": "mb-1", "ln": "over", "pl": 0.58, "pp": 0.05, "gr": "B"}


def test_board_track_on_the_other_side_records_the_shown_chance_without_a_letter(con, monkeypatch):   # defect 8
    legs, _ = _pool_marks(con, monkeypatch, MARK)
    rec = picks.check(con, _item(legs["barnes"], side="under", shown=_mkt()), now=w.NOW)
    assert rec["side"] == "under" and rec["displayed_source"] == "mb-1" and rec["grade_shown"] is None
    assert "grade_not_recorded" not in rec


def test_forecast_less_market_pick_keeps_its_letter(con, monkeypatch):   # defect 7
    legs, _ = _pool_marks(con, monkeypatch, MARK)
    rec = picks.check(con, _item(legs["barnes"], shown=_mkt(), grade="B", fid=False), now=w.NOW)
    assert rec["forecast_id"] is None and rec["displayed_source"] == "mb-1" and rec["grade_shown"] == "B"
    assert "grade_not_recorded" not in rec


@pytest.mark.parametrize("case", ["switch_off", "kill_switch", "no_basis_sent", "different_price"])
def test_stale_basis_is_refused_with_refresh(con, monkeypatch, case):     # transition rule (B1)
    legs, _ = _pool_marks(con, monkeypatch, MARK)
    item = _item(legs["barnes"], shown=_mkt(), grade="B")
    if case == "switch_off":
        monkeypatch.delenv("SPORTS_MARKET_GRADE")
    elif case == "kill_switch":
        monkeypatch.setenv("SPORTS_CONTAIN_NBA", "1")
        containment.reset_cache()
    elif case == "no_basis_sent":            # a page served before the switch went on still shows the model chance
        item = _item(legs["barnes"], shown={"p_over": 0.56, "p_under": 0.44, "p_push": 0.0}, basis=None, grade="B")
    else:
        item = _item(legs["barnes"], shown=_mkt(pl=0.61), grade="B")
    with pytest.raises(picks.Refused) as e:
        picks.check(con, item, now=w.NOW)
    assert e.value.code == "display_mismatch" and "refresh" in e.value.text.lower()


def test_flag_off_model_pick_is_todays_record(con, monkeypatch):
    legs, _ = _pool_marks(con, monkeypatch, MARK)
    monkeypatch.delenv("SPORTS_MARKET_GRADE")
    b = legs["barnes"]
    rec = picks.check(con, _item(b, shown={"p_over": 0.56, "p_under": 0.44, "p_push": 0.0}, basis=None), now=w.NOW)
    assert rec["displayed_source"] == "scout_forecast" and "basis" not in rec


# ------------------------------------------------------------------------------------------------------- sheets
def test_sheet_drops_a_snapshot_market_letter_under_the_kill_switch(monkeypatch):   # defect 4
    from sports import sheets
    ev = {"nba:e1": {"start_utc": "2099-01-01T00:00:00Z"}}
    pf = _sheet_pf()
    pf["markets"][0]["quotes"][0]["x"] = {"ln": "over", "pl": 0.63, "pp": 0.0, "gr": "A", "mb": "mb-1", "mz": 1, "v": "cf-2"}
    monkeypatch.setenv("SPORTS_MARKET_GRADE", "1")
    monkeypatch.setenv("SPORTS_CONTAIN_NBA", "1")
    containment.reset_cache()
    m, _, _ = sheets.sheet_markets(pf, [], "prizepicks", ev, "2026-10-23T21:00:00Z")
    assert not (m[0]["q"][0].get("x") or {}).get("mb")
    monkeypatch.delenv("SPORTS_CONTAIN_NBA")
    monkeypatch.delenv("SPORTS_MARKET_GRADE")                   # the switch went off: no stale market letter either
    containment.reset_cache()
    m, _, _ = sheets.sheet_markets(pf, [], "prizepicks", ev, "2026-10-23T21:00:00Z")
    assert not (m[0]["q"][0].get("x") or {}).get("mb")
