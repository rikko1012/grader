"""feeds-1223: a sportsbook row is either refreshed or gone (live December 23: FanDuel, BetRivers and Unibet rows up to 12 hours old on the
NFL board, Polymarket rows 3 hours old on the NBA board)."""
import json
from datetime import datetime, timedelta, timezone

import pytest

import workspace_sports as ws
from tests.test_price_age_hold_hub_1204 import Feed, feed          # noqa: F401 - the board double and its fixture
from tests.workspace_other_fixture import iso


def _shown(books):
    return sorted(r["offer"]["platform"] for r in json.loads(ws._SNAP["nfl"]["body"])["records"])


@pytest.mark.parametrize("age,on,want", [(ws.BOOK_GONE_S - 60, "1", ["fanduel", "prizepicks"]), (ws.BOOK_GONE_S + 60, "1", ["prizepicks"]),
                                         (ws.BOOK_GONE_S + 60, "0", ["fanduel", "prizepicks"])])
def test_a_book_price_nobody_checked_for_90_minutes_is_not_on_the_board(feed, monkeypatch, age, on, want):  # noqa: F811
    monkeypatch.setenv("SCOUT_OLD_BOOK_ROWS_OFF", on)
    pick, book = feed.primary["markets"][0]["q"]
    old = iso(datetime.now(timezone.utc) - timedelta(seconds=age))
    book["t"] = old
    ws._build(None, "nfl")
    assert _shown(feed) == want
    assert (("fanduel", "x") in {(p, "x") for p, _ in ws._SNAP["nfl"]["index"]}) == ("fanduel" in want)


def test_the_row_is_back_with_its_next_read(feed):  # noqa: F811
    book = feed.primary["markets"][0]["q"][1]
    book["t"] = iso(datetime.now(timezone.utc) - timedelta(hours=11))
    ws._build(None, "nfl")
    assert _shown(feed) == ["prizepicks"]
    book["t"] = iso(datetime.now(timezone.utc))
    ws._SNAP["nfl"]["etags"].clear()                                # Sports published a new board
    ws._build(None, "nfl")
    assert _shown(feed) == ["fanduel", "prizepicks"]


def test_an_app_row_and_an_unreadable_time_never_leave_this_way():
    now = datetime.now(timezone.utc)
    old = iso(now - timedelta(days=1))
    rows = [({}, {}, {"p": p, "t": t}) for p, t in (("prizepicks", old), ("underdog", old), ("fanduel", ""), ("fanduel", "x"), ("kalshi", old))]
    assert [q["p"] for _, _, q in ws._without_old_books(rows, now)] == ["prizepicks", "underdog", "fanduel", "fanduel"]
