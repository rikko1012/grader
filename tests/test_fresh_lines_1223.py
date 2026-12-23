"""fresh-1223 (owner 2026-12-23: "we need instant book refreshes"): a card's sportsbook prices come from the last read of the game, and
an app's line carries the time the app last listed it. Nothing is asked of a provider; no grade, chance or stake is touched."""
import json

import pytest

import card_books as cb
import workspace_books as wb
import workspace_listings as lists
import workspace_live_prices as live
import workspace_market_edge as wme
from tests.test_research_consensus import offer, price, snap

NOW = 1_800_000_000
EVENT = "nba:espn:42"


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for d in (cb._IDX, cb._EXTRA, cb._BOARD, cb._TAIL):
        d.clear()
    monkeypatch.setattr(lists, "LIVE", {})
    monkeypatch.delenv("SCOUT_CARD_LIVE_PRICES", raising=False)
    monkeypatch.delenv("SCOUT_LISTED_SEEN", raising=False)


def lines(monkeypatch, groups, age=1200, books=None):
    """The Lines block's index for one PrizePicks prop with FanDuel, BetRivers and Kalshi beside it, `age` seconds after that board."""
    pair = offer(books=books or [price("fanduel", age=age), price("betrivers", age=age), price("kalshi", over=[.49, .51])])
    s = snap(pair)
    monkeypatch.setattr(live, "active", lambda srv, league, now: groups)
    recs = [json.loads(x["rec"]) for x in s["index"].values()]
    out = cb.collect(None, "nba", recs, s, NOW)
    return {(x["book"], x["line"]): x for x in out[wme.prop_key(recs[0])]}, recs, s


def read(book, at, *rows):
    return {(book, EVENT): (at, [["p-1", "points", "full_game", *r] for r in rows])}


def test_a_card_shows_the_books_last_read_not_the_last_full_board(monkeypatch):
    got, _, _ = lines(monkeypatch, read("fanduel", NOW - 40, (5.5, 1.8, 2.02, "main"), (7.5, 3.1, None, "alternate")))
    assert got["fanduel", 5.5]["over"] == {"offered": True, "price": 1.8} and got["fanduel", 5.5]["under"]["price"] == 2.02
    assert wb._ts(got["fanduel", 5.5]["seen_at"]) == NOW - 40 and got["fanduel", 5.5]["_end"] == NOW - 40 + 1800
    assert got["fanduel", 7.5]["line_type"] == "alternate" and got["fanduel", 7.5]["under"] is None and not got["fanduel", 7.5]["main"]
    assert got["betrivers", 5.5]["over"]["price"] == 1.9 and wb._ts(got["betrivers", 5.5]["seen_at"]) == NOW - 1200     # not read since
    assert ("kalshi", 5.5) in got and got["prizepicks", 5.5]["id"]


def test_a_moved_number_replaces_the_old_one_and_a_prop_taken_down_leaves(monkeypatch):
    groups = {**read("fanduel", NOW - 40, (6.5, 1.95, 1.87, "main")), ("betrivers", EVENT): (NOW - 30, [["p-9", "points", "full_game", 9.5, 1.9, 1.9, "main"]])}
    got, _, _ = lines(monkeypatch, groups)
    assert {k for k in got if k[0] in ("fanduel", "betrivers")} == {("fanduel", 6.5)} and got["fanduel", 6.5]["main"]


def test_a_price_older_than_half_an_hour_on_the_board_is_back_with_a_new_read(monkeypatch):
    got, _, _ = lines(monkeypatch, {}, age=2400)
    assert ("fanduel", 5.5) not in got
    cb._BOARD.clear()
    got, _, _ = lines(monkeypatch, read("fanduel", NOW - 60, (5.5, 1.9, 1.9, "main")), age=2400)
    assert got["fanduel", 5.5]["over"]["price"] == 1.9


@pytest.mark.parametrize("groups", [
    {("fanduel", EVENT): (NOW - 40, [])},                                                       # an incomplete read
    read("fanduel", NOW - 40, (5.5, 1.8, 2.02, "main"), (6.5, "x", 2.0, "main")),              # one row that cannot be read
    read("fanduel", NOW - 1300, (5.5, 1.8, 2.02, "main")),                                      # older than the board's own
    {("fanduel", "nba:espn:43"): (NOW - 40, [["p-1", "points", "full_game", 5.5, 1.8, 2.02, "main"]])},   # another game
])
def test_anything_else_keeps_the_boards_prices(monkeypatch, groups):
    got, _, _ = lines(monkeypatch, groups)
    assert got["fanduel", 5.5]["over"]["price"] == 1.9 and wb._ts(got["fanduel", 5.5]["seen_at"]) == NOW - 1200


def test_one_line_twice_in_a_read_with_two_prices_is_not_shown(monkeypatch):
    got, _, _ = lines(monkeypatch, read("fanduel", NOW - 40, (5.5, 1.8, 2.02, "main"), (5.5, 1.7, 2.1, "main"), (6.5, 2.2, 1.7, "alternate")))
    assert {k for k in got if k[0] == "fanduel"} == {("fanduel", 6.5)}


def test_a_failing_read_and_the_switch_leave_the_card_as_it_was(monkeypatch):
    monkeypatch.setenv("SCOUT_CARD_LIVE_PRICES", "0")
    got, recs, s = lines(monkeypatch, read("fanduel", NOW - 40, (5.5, 1.8, 2.02, "main")))
    assert got["fanduel", 5.5]["over"]["price"] == 1.9
    monkeypatch.delenv("SCOUT_CARD_LIVE_PRICES")

    def broken(*a):
        raise OSError("sports service away")
    monkeypatch.setattr(live, "active", broken)
    out = cb.collect(None, "nba", recs, s, NOW)
    assert {(x["book"], x["over"]["price"]) for x in out[wme.prop_key(recs[0])] if x["book"] == "fanduel"} == {("fanduel", 1.9)}


# ------------------------------------------------------------------------------------------------------- the app's own line, seen again
def listed(monkeypatch, *change, age=1200, second=False, at=NOW - 30):
    """A board with one PrizePicks row (and a second one the app no longer lists), then the app's newest list."""
    pairs = [offer(age=age)] + ([offer(line=9.5, age=age)] if second else [])
    if second:
        r, x = pairs[1]
        x["rid"] = "s-gone"
    for _, x in pairs:                                       # one line, no spaces: as the board writes its records
        x["rec"] = json.dumps(json.loads(x["rec"]), separators=(",", ":")).encode()
    s = snap(*pairs)
    s["body"] = b'{"sport":"nba","records":[' + b",".join(x["rec"] for x in s["index"].values()) + b"]}"
    r, x = pairs[0]
    row = ["a", NOW + 3600, "g", "p", "Fixture player", "SAS", "GSW", "G", "points", "Points", "full_game", 5.5, True, True, 0]
    for i, v in change:
        row[i] = v
    monkeypatch.setattr(lists, "_base_id", lambda app, key: x["rid"] if key == "a" else key)
    src = {"books": [dict(v=1, league="nba", at=at, rows=[row], book="prizepicks")]}
    return lists.build("nba", s, src, NOW), s, x


def test_a_line_listed_again_carries_that_time_and_nothing_else_changes(monkeypatch):
    v, s, x = listed(monkeypatch)
    new, old = json.loads(v["body"])["records"][0], json.loads(x["rec"])
    assert new["offer"].pop("seen_at") == "2027-01-15T07:59:30Z" and wb._ts(old["offer"].pop("seen_at")) == NOW - 1200
    assert new == old and v["again"] == {("prizepicks", x["rid"]): NOW - 30} and not v["cards"] and not v["omit"]
    lists.LIVE["nba"] = v
    doc = {"record": json.loads(x["rec"]), "books": [{"row_id": x["rid"], "seen_at": "old"}, {"row_id": "other", "seen_at": "old"}]}
    got = lists.confirm("nba", "prizepicks", x["rid"], doc)
    assert got["record"]["offer"]["seen_at"] == "2027-01-15T07:59:30Z" and [b["seen_at"] for b in got["books"]] == ["2027-01-15T07:59:30Z", "old"]
    assert doc["record"] == json.loads(x["rec"]) and doc["books"][0]["seen_at"] == "old"                  # the shared document is untouched
    assert lists.confirm("nba", "underdog", x["rid"], doc) is doc and lists.confirm("nba", "prizepicks", "other", doc) is doc
    card = {(b["book"], b["line"]): b for b in cb.collect(None, "nba", [json.loads(x["rec"])], s, NOW)[wme.prop_key(old)]}
    assert wb._ts(card["prizepicks", 5.5]["seen_at"]) == NOW - 30 and card["prizepicks", 5.5]["id"] == "nba|prizepicks|" + x["rid"]


def test_a_newer_board_or_another_number_is_never_stamped(monkeypatch):
    assert listed(monkeypatch, age=10)[0] is None                                          # the board read it after the list
    v, _, x = listed(monkeypatch, (11, 6.5))
    rows = json.loads(v["body"])["records"]
    assert [r["offer"]["line"] for r in rows] == [6.5] and not v["again"] and v["stats"]["prizepicks"]["replaced"] == 1
    v, _, _ = listed(monkeypatch, (12, None))                                              # the app closed the Over
    assert not v["again"] and v["omit"]


def test_the_switch_keeps_the_old_time(monkeypatch):
    monkeypatch.setenv("SCOUT_LISTED_SEEN", "0")
    v, s, x = listed(monkeypatch)
    assert v is None and lists.confirmed("nba", "prizepicks", x["rid"]) is None


def test_the_admin_page_counts_rows_the_app_no_longer_lists(monkeypatch):
    v, s, _ = listed(monkeypatch, second=True)
    assert v["stats"]["prizepicks"] == dict(read_at=NOW - 30, listed=1, again=1, replaced=0, payout_moved=0, missing_standard=1)
    assert len(json.loads(v["body"])["records"]) == 2                                      # still on the board
    lists.LIVE["nba"] = v
    assert lists.state()["nba"]["apps"]["prizepicks"]["missing_standard"] == 1
