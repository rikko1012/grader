"""A selection-only grade and a native Lean must survive every member rendering at 0U."""
from copy import deepcopy
import json

import pytest

import grade_every as g
import workspace_api as api
from tests.workspace_fixture import default_rows
from tests.test_grade_every_1223 import START, on  # noqa: F401


@pytest.mark.parametrize("ua", [None, "0", "1"])
@pytest.mark.parametrize("published", [False, True])
def test_cs2_board_tab_card_and_slips_agree(monkeypatch, ua, published):
    if ua is None:
        monkeypatch.delenv("SCOUT_UNITS_ALL", raising=False)
    else:
        monkeypatch.setenv("SCOUT_UNITS_ALL", ua)
    for key in ("SCOUT_GEN_SOURCE_HOLDS", "SCOUT_DRAFT_TERMS", "SCOUT_ONE_CHANCE",
                "SCOUT_GEN_BOARD_LETTERS", "CS2_SEL1"):
        monkeypatch.setenv(key, "1")
    monkeypatch.setattr(api.lc, "contained", lambda sport, stat: stat == "kills")
    monkeypatch.setattr(api.lc, "sel_opened", lambda sport, stat: stat == "kills")
    a, b, c, d = default_rows(START)[::2][:4]
    rows = [
        api.record_of(dict(a, units=0., grade="B", model_grade="B")),
        api.record_of(dict(b, units=0., grade="LEAN", model_grade="LEAN", p=.508, prop="hs")),
        api.record_of(dict(c, units=0., grade="LEAN", model_grade="LEAN", p=.502)),
        api.record_of(dict(d, units=.5, grade="B-", model_grade="B-", p=.554, prop="hs")),
    ]
    assert [x["scout"].get("ga") for x in rows] == ["ga-1", None, "ga-1", None]
    if published:
        for r in rows[:3]:
            r["scout"].update(units=.5, units_model=0., stake_reason="A Lean carries 0.5U.", featured=True)
            r["parity"] = dict(sizes_pct=.5, other=1)
    before = deepcopy(rows)
    b = json.dumps(dict(records=rows, feeds={})).encode()
    snap = dict(at=g.time.time(), body=b, index={}, hold_rev=2)
    monkeypatch.setattr(api, "_league_snapshot", lambda *_: snap)
    monkeypatch.setattr(api, "_with_comparison", lambda sport, snap, body, *args: body)
    monkeypatch.setattr(api.background_turn, "discovery_deferred", lambda: False)

    def check(records):
        assert len(records) == 4
        seen = {r["offer"]["offer_id"]:r for r in records}
        for i, r in enumerate(rows):
            out = seen[r["offer"]["offer_id"]]
            s = out["scout"]
            for k in ("side", "grade", "projection", "p_side"):
                assert s[k] == r["scout"][k]
            if i == 3:
                assert s["units"] == .5 and not s.get("no_stake")
            else:
                assert s["units"] == s["units_model"] == 0. and s["no_stake"] == "model_zero"
                assert "0U" in s["stake_reason"] and ".5U" not in s["stake_reason"]
                assert not s.get("featured") and not (out.get("parity") or {}).get("sizes_pct")

    check([g.member_row("cs2", r) for r in rows])
    v3, _ = api._ready_board(None, "cs2")
    for body in (v3, api._member_body("cs2", b, snap), g.board_body("cs2", b, book="underdog", wait=True),
                 g.board_body("cs2", v3, wait=True)):
        check(json.loads(body)["records"])
    check([json.loads(g.card_body("cs2", "underdog", r["offer"]["offer_id"],
                                  json.dumps(dict(record=r)).encode()))["record"] for r in rows])
    check(g.member_rows("cs2", rows))
    for source in (rows, json.loads(v3)["records"]):
        legs = g.for_slips("cs2", source)
        check(legs)
        assert all(r.get("slip_ok") is False for r in legs[:3])
    assert rows == before


def test_a_contained_letter_is_protected_even_with_a_floor_and_cross_app_peer(monkeypatch):
    x, peer = default_rows(START)[:2]
    monkeypatch.setattr(api.lc, "contained", lambda *args: True)
    monkeypatch.setattr(api.lc, "sel_opened", lambda *args: False)
    row = api.record_of(dict(x, units=.5, units_model=0.))
    assert row["scout"]["letter_held"]
    monkeypatch.setattr(api.lc, "contained", lambda *args: False)
    other = api.record_of(dict(peer, units=1.))
    own, cross = g.for_slips("cs2", [row, other])
    assert own["scout"]["units"] == 0 and own["slip_ok"] is False
    assert cross["scout"]["units"] > 0
    assert "no_stake" not in cross["scout"]
