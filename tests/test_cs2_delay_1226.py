"""A balanced line waiting to be graded can vanish behind a healthy feed."""
from datetime import datetime, timezone
import json

import pytest

from tests.test_cs2_line_watch_1226 import (NOW, UD, PP, facts, grade_every,
    isolated, publish, raw_ud, server, site_watch, watch, workspace_api)  # noqa: F401


def lookup(srv, state, book, t):
    doc = facts(t)
    doc["cs2_lines"] = watch.report(srv, t)
    return site_watch.judge(doc, state, t)["cs2_" + book]


def fixture(book, t, why="new"):
    srv = publish(book, at=t-10)
    row = next(x for x in (srv.underdog._BOARD if book == UD else srv.prizepicks._S)["rows"] if x["prop"]=="hs")
    key = row["id"]
    if why == "new":
        del srv.BOARD[key]
    elif why == "moved":
        srv.BOARD[key]["graded_line"] += 1
    elif why == "member":
        grade_every._OUT.clear()
    elif why == "snapshot":
        workspace_api._SNAP["at"] = t-100
    elif why == "hold":
        srv.BOARD[key].update(side=None, state="HELD", held="avail")
    elif why == "retry":
        srv.BOARD[key].update(side=None, state="RETRY", hltv_retry="yes")
    elif why == "unmatched":
        srv.BOARD[key].update(side=None, state="NOT FOUND")
    elif why == "shadow":
        srv.BOARD[key].update(side=None, state="SHADOW", shadow=True)
    return srv


@pytest.mark.parametrize("book",[UD,PP])
@pytest.mark.parametrize("why",["new","moved","retry","unmatched","member","snapshot"])
def test_delays_get_a_clock_and_a_real_recovery(book, why):
    state = site_watch.fresh_state()
    srv = fixture(book,NOW,why)
    first = lookup(srv,state,book,NOW)
    assert first.level == "look" and "waiting" in first.note
    if why == "member":
        assert "1 board, 1 waiting for member verification" in first.note
        assert "waiting for board" not in first.note and "0 member" not in first.note
    elif why == "snapshot":
        assert "1 waiting for board" in first.note and "member verification" not in first.note
    # A second read of the same generation cannot prove prolonged omission.
    assert lookup(srv,state,book,NOW+290).level == "look"
    delayed = lookup(fixture(book,NOW+300,why),state,book,NOW+300)
    assert delayed.level == "wrong" and "overdue" in delayed.note
    assert "private" not in delayed.note and "14.5" not in delayed.note
    assert lookup(fixture(book,NOW+600,why),state,book,NOW+600).level == "wrong"
    assert lookup(fixture(book,NOW+900,"ok"),state,book,NOW+900).level == "good"
    assert lookup(fixture(book,NOW+1200,why),state,book,NOW+1200).level == "look"


@pytest.mark.parametrize("why",["hold","shadow"])
def test_confirmed_nonplayable_decision_is_accounted_for(why):
    state = site_watch.fresh_state()
    for t in (NOW,NOW+300,NOW+600):
        view=lookup(fixture(UD,t,why),state,UD,t)
        assert view.level == "good" and "1 intentionally held" in view.note


def test_different_athlete_or_new_price_cannot_inherit_an_alarm():
    state = site_watch.fresh_state()
    assert lookup(fixture(UD,NOW),state,UD,NOW).level == "look"
    new = raw_ud()
    new["over_under_lines"][0]["stat_value"] = "16.5"
    srv = publish(UD,new,at=NOW+290)
    del srv.BOARD["private-hs-id"]
    assert lookup(srv,state,UD,NOW+300).level=="look"
    clean=fixture(UD,NOW+600,"ok")
    del clean.BOARD["kill-id"]
    assert lookup(clean,state,UD,NOW+600).level=="look"
    assert "private" not in json.dumps(state)


def test_regained_or_withdrawn_rows_clear_the_wait_without_leaking_a_history():
    state=site_watch.fresh_state()
    assert lookup(fixture(UD,NOW),state,UD,NOW).level=="look"
    assert lookup(publish(UD,{"over_under_lines":[]},at=NOW+90),state,UD,NOW+100).level=="good"
    assert lookup(fixture(UD,NOW+300),state,UD,NOW+300).level=="look"
    # No observation of the intervening feed means no inference about the gap.
    assert lookup(fixture(UD,NOW+1200),state,UD,NOW+1200).level=="look"
