"""mb-1 served basis (sb-1) on the hub (workspace_sports): the index entry, slip check, live check, receipt and Auto-build pool
read the SAME chance the card shows. Repros for review defects 1, 3 and 5 of 9cf3d99b (wf_2075ba91-d06); with no x.mb on the
quote every value is main's."""
import copy
import json
from datetime import datetime, timedelta

import pytest

import slip_quality
import workspace_sports as ws
from tests.workspace_other_fixture import nba_board

MBX = {"ln": "under", "pl": 0.62, "pp": 0.01, "v": "cf-2", "n": 3, "c": None, "cw": [], "gr": "A", "gp": "sports-gp-1",
       "mb": "mb-1", "pm": 0.62, "mn": 3, "mo": 0.42, "ms": "over", "mz": 1}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("SCOUT_UNITS_ALL", raising=False)
    monkeypatch.setenv("SPORTS_MARKET_GRADE", "1")


def _row(x=MBX, forecast=True):
    doc, view = nba_board()
    m = copy.deepcopy(next(r for r in doc["markets"] if r["n"] == "Reed Lean"))
    q = m["q"][0]
    if x is not None:
        q["x"] = copy.deepcopy(x)
    if not forecast:
        q.pop("f", None)
        q.pop("lr", None)
    rec, x_ = ws.record_of("nba", doc, m, q, view)
    x_["rec"] = json.dumps(rec, default=str).encode()
    return rec, x_, q


def _check(monkeypatch, rec, x, q, side, shown_p=None):
    now = datetime.fromisoformat(x["start"].replace("Z", "+00:00")) - timedelta(hours=3)
    snap = {"index": {(q["p"], x["rid"]): x}, "feeds": {q["p"]: {"state": "ok"}}, "at": now.timestamp()}
    monkeypatch.setattr(ws, "snapshot", lambda srv, lg: snap)
    sent = {}

    def live(srv, lg, xx, sd):
        sent.update(ws.live_item(xx, sd))
        return {"ok": True}
    monkeypatch.setattr(ws, "live_check", live)
    sc = rec["scout"]
    leg = {"book": q["p"], "row_id": x["rid"], "side": side, "line": rec["offer"]["line"], "rev": rec["offer"]["revision"],
           "read_rev": sc["read_rev"], "shown_p": shown_p if shown_p is not None else (sc["p_over"] if side == "over" else sc["p_under"])}
    return ws.check_leg(None, leg, "nba", now), sent, leg


def test_index_entry_carries_the_shown_book_price():                        # defect 1
    rec, x, _ = _row()
    sc = rec["scout"]
    assert (sc["p_under"], round(sc["p_over"], 6), sc["p_push"]) == (0.62, 0.37, 0.01)
    assert (x["pu"], round(x["po"], 6), x["pp"], x["basis"]) == (0.62, 0.37, 0.01, "mb-1")
    assert x["read_rev"] == sc["read_rev"]
    plain, xp, _ = _row(x=None)
    assert "basis" not in xp and sc["read_rev"] != plain["scout"]["read_rev"]


@pytest.mark.parametrize("side", ["under", "over"])
def test_hub_slip_check_passes_and_live_check_sends_the_book_price(monkeypatch, side):   # defects 1, 5
    rec, x, q = _row()
    res, sent, _ = _check(monkeypatch, rec, x, q, side)
    assert res["ok"], res["problems"]
    assert res["current"]["p_side"] == (0.62 if side == "under" else pytest.approx(0.37))
    assert sent["basis"] == "mb-1" and sent["shown"]["p_under"] == 0.62 and sent["shown"]["p_push"] == 0.01


def test_hub_slip_check_refuses_a_model_chance_shown_before_the_switch(monkeypatch):
    rec, x, q = _row()
    res, _, _ = _check(monkeypatch, rec, x, q, "under", shown_p=0.58)
    assert not res["ok"] and res["problems"][0]["code"] == "display_mismatch"


def test_forecast_less_market_row_is_trackable_on_the_hub(monkeypatch):    # defect 7 (hub)
    rec, x, q = _row(forecast=False)
    assert x["fid"] is None and x["basis"] == "mb-1"
    res, sent, _ = _check(monkeypatch, rec, x, q, "under")
    assert res["ok"], res["problems"]
    assert sent["forecast_id"] is None and sent["basis"] == "mb-1" and sent["shown"]["p_under"] == 0.62


def test_receipt_freezes_the_shown_price_and_keeps_the_model_beside_it(monkeypatch):   # defect 5
    rec, x, q = _row()
    _, _, leg = _check(monkeypatch, rec, x, q, "under")
    p = ws.payload(x, leg, None, {})
    assert (p["displayed_p"], p["grade"], p["units"], p["basis"]) == (0.62, "A", 0, "mb-1")
    assert p["forecast_p"] == pytest.approx(1 - 0.58)    # the fixture forecast: Over 0.58 -> its own Under chance


def test_flag_off_receipt_and_live_item_are_mains(monkeypatch):
    rec, x, q = _row(x=None)
    _, sent, leg = _check(monkeypatch, rec, x, q, "over")
    p = ws.payload(x, leg, None, {})
    assert "basis" not in p and p["displayed_p"] == p["forecast_p"]
    assert "basis" not in sent


def test_hub_autobuild_excludes_zero_unit_market_rows():                     # defect 3
    rec, _, _ = _row()
    now = datetime.fromisoformat(rec["event"]["start_utc"].replace("Z", "+00:00")) - timedelta(hours=3)
    assert slip_quality.exclusion(rec, now, None, research_ok=True) == "stake"
    plain, _, _ = _row(x=None)
    assert slip_quality.exclusion(plain, now, None, research_ok=True) is None


# ---------------------------------------------------------------------------------------------- sb-1c (review wf_482d6a33-c01)
def test_hub_lag_after_a_build_is_an_explicit_retry_not_a_swap(monkeypatch):   # review finding 1
    rec, x, q = _row()
    now = datetime.fromisoformat(x["start"].replace("Z", "+00:00")) - timedelta(hours=3)
    snap = {"index": {(q["p"], x["rid"]): x}, "feeds": {q["p"]: {"state": "ok"}}, "at": now.timestamp()}
    monkeypatch.setattr(ws, "snapshot", lambda srv, lg: snap)
    monkeypatch.setattr(ws, "live_check", lambda srv, lg, xx, sd: {"ok": False, "code": "display_mismatch",
                                                                   "text": "The chance on your slip is out of date."})
    sc = rec["scout"]
    leg = {"book": q["p"], "row_id": x["rid"], "side": "under", "line": rec["offer"]["line"], "rev": rec["offer"]["revision"],
           "read_rev": sc["read_rev"], "shown_p": sc["p_under"]}
    res = ws.check_leg(None, leg, "nba", now)
    assert not res["ok"] and [p["code"] for p in res["problems"]] == ["retry"]
    p = res["problems"][0]
    assert p.get("retry") and not p.get("swap") and "try again" in p["text"]
    plain, xp, qp = _row(x=None)                       # a model row keeps main's refusal + swap
    snap["index"] = {(qp["p"], xp["rid"]): xp}
    leg2 = dict(leg, row_id=xp["rid"], read_rev=plain["scout"]["read_rev"], shown_p=plain["scout"]["p_under"])
    r2 = ws.check_leg(None, leg2, "nba", now)
    assert r2["problems"][0]["code"] == "display_mismatch"


def test_live_check_holds_a_display_mismatch_for_one_second_only(monkeypatch):   # review finding 2 (hub half)
    import time
    import server
    _, x, _ = _row()
    calls = []

    def fake(srv, path, params, timeout=None):
        calls.append(1)
        return {"results": [{"ok": False, "code": "display_mismatch"} if len(calls) == 1 else {"ok": True}]}, None
    monkeypatch.setattr(ws, "call", fake)
    x = dict(x, po=0.3712345)                          # a key no other test uses
    assert ws.live_check(server, "nba", x, "under")["code"] == "display_mismatch"
    assert ws.live_check(server, "nba", x, "under")["code"] == "display_mismatch" and len(calls) == 1   # shared
    time.sleep(1.15)
    assert ws.live_check(server, "nba", x, "under")["ok"] and len(calls) == 2
    assert ws.live_check(server, "nba", x, "under")["ok"] and len(calls) == 2   # an accepted result keeps CHECK_TTL


def test_switch_off_live_check_keeps_mains_ttl_for_a_model_row(monkeypatch):   # delta review wf_64f07d83-4bf (parity)
    import time
    import server
    monkeypatch.delenv("SPORTS_MARKET_GRADE", raising=False)
    _, x, _ = _row(x=None)
    assert not x.get("basis")
    calls = []

    def fake(srv, path, params, timeout=None):
        calls.append(1)
        return {"results": [{"ok": False, "code": "display_mismatch"} if len(calls) == 1 else {"ok": True}]}, None
    monkeypatch.setattr(ws, "call", fake)
    x = dict(x, po=0.3787654)                          # a key no other test uses
    assert ws.live_check(server, "nba", x, "under")["code"] == "display_mismatch"
    time.sleep(1.15)
    assert ws.live_check(server, "nba", x, "under")["code"] == "display_mismatch" and len(calls) == 1   # main: CHECK_TTL
