"""Real member → normalized grade, detail, pin and Auto-build, with the feature on and off."""
from copy import deepcopy

import pytest

import every_track
import grade_every
import slip_quality
import workspace_newsports as ws
from sports.tests.test_nhl_position_1227 import NOW, warm, build, UD


@pytest.fixture
def serve(tmp_path, monkeypatch):
    warm(tmp_path, monkeypatch)
    doc = build(tmp_path)
    monkeypatch.setattr(ws, "_SNAP", {})
    clock = [NOW.timestamp()+1]
    monkeypatch.setattr(ws.time, "time", lambda: clock[0])
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_GEN_ALL_SPORTS", "1")
    monkeypatch.setenv("SCOUT_GEN_SOURCE_HOLDS", "1")
    monkeypatch.setenv("SCOUT_GEN_BOARD_LETTERS", "1")
    monkeypatch.setenv("SCOUT_ZERO_UNSUPPORTED", "1")
    monkeypatch.setenv("SCOUT_NHL_POSITION_FORM_1227", "1")
    monkeypatch.setenv("SLIP_QUALITY_V2", "1")
    monkeypatch.setattr(ws.remote, "call", lambda *a, **kw: (doc, None))

    def snapshot():
        status, _ = ws._build(None, "nhl")
        assert status == 200
        return ws._SNAP["nhl"]

    return clock, doc, snapshot


@pytest.mark.parametrize("units", ["0", "1"])
def test_form_changes_no_pick_or_tracking_permission(serve, monkeypatch, units):
    monkeypatch.setenv("SCOUT_UNITS_ALL", units)
    clock, doc, snap = serve
    main, raw, _ = doc["rows"]
    key = (UD, raw["row_id"])
    with monkeypatch.context() as m:
        m.setenv("SCOUT_NHL_POSITION_FORM_1227", "0")
        off = snap()
        before = grade_every.view(off["index"][key]["rec"], now=clock[0])
        assert not before["history"]["l10"]
    # Reconciliation sorts by offer id. It does not guarantee a full game first.
    doc["rows"].reverse()
    on = snap()
    assert on["coverage"]["with_history"] == off["coverage"]["with_history"] + 1
    assert on["coverage"]["current_offers"] == off["coverage"]["current_offers"]
    assert on["index"][(UD, main["row_id"])] == off["index"][(UD, main["row_id"])]
    item = on["index"][key]
    assert "_nhl_reference" not in raw and "research_log" not in item["row"]
    status, card = ws.line_doc(None, "nhl", *key, on)
    assert status == 200 and card["forecast"] is None
    assert card["history"]["series"][0]["value"] == 1
    assert any("different forward positions" in c["value"] for c in card["context"]["rows"] if c["label"] == "Forward position")
    assert card["record"] == item["rec"]
    rec = grade_every.view(card["record"], now=clock[0])
    assert rec["history"]["l10"]["over"] == 1
    assert rec["research_only"] and rec["slip_ok"] is False
    assert rec["scout"]["ap"] == "payout" and "separately" in rec["scout"]["validation"]["detail"]
    assert rec["scout"]["validation"]["label"] == before["scout"]["validation"]["label"] == "Research grade"
    assert rec["scout"]["units"] == 0 and rec["scout"]["no_stake"] == "unmatched_forecast"
    for name in ("side", "p_side", "p_over", "p_under", "grade", "ap", "units", "projection", "no_stake"):
        assert rec["scout"][name] == before["scout"][name], name
    assert not every_track.settle_of(rec, {"x": item}, "over")["kind"]
    reserve = []
    assert not slip_quality.pool([rec], now=clock[0], research_ok=True, reserve=reserve)[0]
    assert not reserve


def test_card_and_board_expire_together_without_changing_current_offer(serve):
    clock, doc, snap = serve
    active = snap()
    key = UD, doc["rows"][1]["row_id"]
    rec = active["index"][key]["rec"]
    assert rec["history_until"] == active["history_until"] == NOW.timestamp()+180
    assert ws.price_state(active, *key)[0][0] == "position"
    clock[0] = active["history_until"]
    assert not ws.price_state(active, *key)
    status, card = ws.line_doc(None, "nhl", *key, active)
    assert status == 200 and not card["history"]["series"] and not card["record"]["history"]["l5"]
    assert not any(c["label"] == "Forward position" for c in card["context"]["rows"])
    assert card["record"]["player"] == rec["player"]
    assert card["record"]["offer"] == rec["offer"]
    retired = ws._retire_periods(None)
    assert retired["index"][key]["rec"] == card["record"]
    assert retired["coverage"]["with_history"] == active["coverage"]["with_history"] - 1
    assert ws._retire_periods(None) is retired
    assert rec["history"]["l10"]  # earlier reader's pinned data was not mutated


@pytest.mark.parametrize("fault", ["moving", "ambiguous", "removed", "bad_reference", "bad_key", "bad_value",
                                   "postponed", "older", "blocked", "stale", "forged", "changed_stat", "future"])
def test_only_current_bound_same_identity_sees_history(serve, fault):
    clock, doc, snap = serve
    main, row, _ = doc["rows"]
    if fault == "moving": main["offer"]["sides"]["over"]["multiplier"] = 1.8
    if fault == "ambiguous": doc["rows"].append(deepcopy(main))
    if fault == "removed": doc["rows"].remove(main)
    if fault == "bad_reference": row["nhl_position_form"] = "invalid"
    if fault == "bad_key": row["nhl_position_form"][1][0] = ["invalid"]
    if fault == "bad_value": row["nhl_position_form"][1][-1][0][-1] = 0
    if fault == "postponed": row["offer"]["start"] = "2026-05-01T12:00:00Z"
    if fault == "older": main["join"]["forecast_confirmed_at"] = "2020-05-01T12:00:00Z"
    if fault == "blocked": row["quote"]["missing_reason"] = "refresh_pending"
    if fault == "stale": row["nhl_position_form"][1][4] = clock[0]
    if fault == "forged":
        del row["nhl_position_form"]
        row.update(_nhl_reference={"games": [1]}, period_until=clock[0]+1)
    if fault == "changed_stat": row["offer"]["label"] = "Shots"
    if fault == "future": row["quote"]["evaluated_at"] = "2026-05-01T12:00:00Z"
    current = snap()["index"][(UD, row["row_id"])]
    assert not current["rec"]["history"]["l5"]
    assert not current["rec"].get("history_until")
    assert not current["row"].get("_nhl_reference")
