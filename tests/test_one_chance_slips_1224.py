"""one-1 on slips: a pick shows its line's one chance (tests/test_one_chance_1224.py) while its saved forecast stays its own app's. Made slip ->
recheck -> Track -> receipt over the real routes, with Underdog's own chance beside PrizePicks' (13 such lines on the saved NBA board)."""
from datetime import datetime, timezone

import pytest

import workspace_api
from tests.test_every_track_1223 import mine
from tests.test_gen_board_letters_1224 import (dota, env, every, exp, isolated, journal, make, nba, picks, put, recheck, rows, seen, show, track,  # noqa: F401
                                               ud_loaded, wire)
from tests.workspace_other_fixture import forecast


def two(own=6):
    m, e, fcs = rows(own=own)
    for k in fcs:
        if int(k[-8:], 16) % 2 == 0:                          # the Underdog rows' forecasts
            fcs[k] = forecast(.655, .345, 9.6, line=7.5, iv=[5.0, 14.0])
    return m, e, fcs


def test_the_pick_shows_one_chance_and_keeps_its_own_forecast(nba):  # noqa: F811
    put(nba, two())
    ud, pp = seen(nba, who="Player 10"), seen(nba, who="Player 10", book="prizepicks")
    assert ud["scout"]["p_side"] == pp["scout"]["p_side"] == .72 and ud["scout"]["grade"] == pp["scout"]["grade"] == "A"
    st, doc = make(nba)
    assert st == 200 and doc["slips"], doc.get("shortage")
    shown = [seen(nba, l) for l in doc["slips"][0]["legs"]]
    assert all(l["p"] == .72 for l in picks(doc))
    legs = [wire(r) for r in shown]
    for automated in (True, False):
        got = recheck(nba, legs, automated)
        assert all(v["ok"] and v["current"]["p_side"] == .72 for v in got.values()), got
    wrong = recheck(nba, [dict(legs[0], shown_p=.91)])[legs[0]["id"]]
    assert not wrong["ok"] and "72.0%" in str(wrong["problems"]) and "65.5%" not in str(wrong["problems"])
    st, out = track(nba, legs, "underdog", "standard")
    assert st == 200, out
    kept = {i["id"]: i for i in mine(nba)["receipts"]}
    for x in out["receipts"]:
        v = kept[x["id"]]
        assert (v["displayed_p"], v["grade"]) == (.72, "A") and v["forecast_p"] == .655


def test_off_the_check_is_the_one_of_before(nba, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SCOUT_ONE_CHANCE", "0")
    put(nba, two())
    leg = wire(seen(nba, who="Player 10"))
    assert leg["shown_p"] == .655
    ask = lambda l: workspace_api._check_one(__import__("server"), l, None, {}, datetime.now(timezone.utc), {"nba": True})  # noqa: E731
    assert ask(leg)["ok"] and not ask(dict(leg, shown_p=.72))["ok"]
