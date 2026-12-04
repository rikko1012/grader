"""combined-1204 fix 1c (owner correction 2, 2026-12-04): "Keep historical tracked-pick receipts intact. Withhold unsupported
percentages from current recommendations, but don't erase what members originally saw." A pick tracked while its line
printed a chance keeps that stored chance on the classic My picks after the line is held and marked withheld (cw-1204b);
only a NEW track of the held line is refused. Every name, line and probability is a TEST FIXTURE (slip_world)."""
import json

import pytest

from sports import board_view, grade_rules, picks, store, web
from sports.tests import slip_world as w


@pytest.fixture
def con():
    c = store.connect()
    yield c
    c.close()


@pytest.fixture
def tw(monkeypatch, con):
    monkeypatch.setattr(web, "_CACHE", {})
    monkeypatch.setattr(picks, "clock", lambda: w.NOW)
    for k in ("SPORTS_CHANCE_WITHHOLD", "SPORTS_CW_ALL_HELD"):
        monkeypatch.delenv(k, raising=False)
    legs = w.world(con, [("h1", "T1", 1, "over", 0.61)])
    yield con, legs


def _call(path, body=None):
    req = web.Request(path=path, method="POST" if body is not None else "GET", query={"league": "nba"},
                      body=json.dumps(body).encode() if body is not None else b"", member="m_owner", role="member")
    code, b, _ = web.dispatch(req)
    return code, json.loads(b)


def _item(rid, f):
    return {"platform": "underdog", "record_id": rid, "side": "over", "forecast_id": f.forecast_id,
            "shown": {"p_over": f.p_over, "p_under": f.p_under, "p_push": f.p_push}, "surface": "board"}


def test_a_receipt_keeps_its_tracked_chance_after_the_line_is_withheld(tw, monkeypatch):
    con, legs = tw
    rid, f = legs["h1"]
    code, b = _call("/api/sports/picks/track", {"picks": [_item(rid, f)]})
    assert code == 200 and b["results"][0]["ok"]
    picks.drain()
    pc = picks.connect()
    picks.ingest(pc)
    before = picks.mine(pc, "m_owner")["picks"][0]
    assert before["p_side"] == f.p_over and before["displayed"]["p_over"] == f.p_over
    # the line is held now and the snapshot stamped its withholding mark (grade_marks.json "withheld")
    assert board_view.chance_withhold_on() and board_view.cw_all_held_on()
    monkeypatch.setattr(grade_rules, "withheld", lambda league, r: board_view.CWB_VERSION if r == rid else None)
    after = picks.mine(pc, "m_owner")["picks"][0]
    assert after == before                                   # the receipt is unchanged: stored chance, grade, everything
    # a NEW track of the now-held line is refused, and the refusal prints no chance
    code, b = _call("/api/sports/picks/check", {"picks": [_item(rid, f)]})
    res = b["results"][0]
    assert code == 200 and res["ok"] is False and res.get("code") == "chance_withheld", res
    assert "%" not in json.dumps(res)
