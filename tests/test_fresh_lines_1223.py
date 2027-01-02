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
    for d in (cb._IDX, cb._EXTRA, cb._BOARD, cb._TAIL, cb._LISTED):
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


def test_a_moved_number_replaces_the_old_one(monkeypatch):
    """BetRivers' read of the game has no word on this prop: its line stays with its own time until it is half an hour old."""
    groups = {**read("fanduel", NOW - 40, (6.5, 1.95, 1.87, "main")), ("betrivers", EVENT): (NOW - 30, [["p-9", "points", "full_game", 9.5, 1.9, 1.9, "main"]])}
    got, _, _ = lines(monkeypatch, groups)
    assert {k for k in got if k[0] in ("fanduel", "betrivers")} == {("fanduel", 6.5), ("betrivers", 5.5)} and got["fanduel", 6.5]["main"]
    assert wb._ts(got["betrivers", 5.5]["seen_at"]) == NOW - 1200 and got["betrivers", 5.5]["_end"] == NOW - 1200 + 1800


def test_a_book_that_lists_only_other_numbers_keeps_its_main_line_until_it_is_half_an_hour_old(monkeypatch):
    """The books job leaves out a number a book lists in two markets, and says nothing of it (Ausar Thompson, FanDuel, Dec 23)."""
    got, _, _ = lines(monkeypatch, read("fanduel", NOW - 40, (3.5, 1.27, None, "alternate"), (7.5, 3.1, None, "alternate")))
    assert {k[1]: x["main"] for k, x in got.items() if k[0] == "fanduel"} == {3.5: False, 5.5: True, 7.5: False}
    assert got["fanduel", 5.5]["over"]["price"] == 1.9 and wb._ts(got["fanduel", 5.5]["seen_at"]) == NOW - 1200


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
    assert {k[1]: x["over"]["price"] for k, x in got.items() if k[0] == "fanduel"} == {5.5: 1.9, 6.5: 2.2}      # the board's own price
    assert wb._ts(got["fanduel", 5.5]["seen_at"]) == NOW - 1200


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
def listed(monkeypatch, *change, age=1200, second=False, at=NOW - 30, now=NOW, app="prizepicks", pays=None, more=0):
    """A board with one app row (and others the app no longer lists), then the app's newest list."""
    pairs = [offer(age=age, platform=app)] + [offer(line=9.5 + i, age=age, platform=app) for i in range(bool(second) + more)]
    for i, (r, x) in enumerate(pairs[1:]):
        r["offer"]["offer_id"] = x["rid"] = "s-gone" if not i else f"s-gone-{i}"
        x["rec"] = json.dumps(r).encode()
    if pays:
        for r, x in pairs[:1]:
            rec = json.loads(x["rec"])
            for k in ("over", "under"):
                rec["offer"][k]["payout"] = 1.0
            x["rec"] = json.dumps(rec, separators=(",", ":")).encode()
    for _, x in pairs:                                       # one line, no spaces: as the board writes its records
        x["rec"] = json.dumps(json.loads(x["rec"]), separators=(",", ":")).encode()
    s = snap(*pairs)
    s["body"] = b'{"sport":"nba","records":[' + b",".join(x["rec"] for x in s["index"].values()) + b"]}"
    r, x = pairs[0]
    row = ["a", NOW + 3600, "g", "p", "Fixture player", "SAS", "GSW", "G", "points", "Points", "full_game", 5.5, *(pays or (True, True)), 0]
    for i, v in change:
        row[i] = v
    monkeypatch.setattr(lists, "_base_id", lambda app, key: x["rid"] if key == "a" else key)
    src = {"books": [dict(v=1, league="nba", at=at, rows=[row], book=app)]}
    return lists.build("nba", s, src, now), s, x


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
    assert v["stats"]["prizepicks"] == dict(
        read_at=NOW - 30, listed=1, again=1, replaced=0, payout_moved=0, missing_standard=1,
        pairs_at_build=dict(proof_at=None, staged=0, confirmed=0, listed=0, cards=0, shared_games=0))
    assert v["missing"] == {("prizepicks", "s-gone"): NOW - 30} and not v["omit"]
    assert len(json.loads(v["body"])["records"]) == 2                                      # still on the board
    lists.LIVE["nba"] = v
    assert lists.state()["nba"]["apps"]["prizepicks"]["missing_standard"] == 1


# ------------------------------------------------------------------------------------------------- a line its app has taken down
def board_lines(v):
    return sorted(r["offer"]["line"] for r in json.loads(v["body"])["records"])


def two_lists(monkeypatch, *, again_after, **kw):
    first, _, _ = listed(monkeypatch, second=True, **kw)
    lists.LIVE["nba"] = first
    v, s, x = listed(monkeypatch, second=True, at=NOW - 30 + again_after, now=NOW + again_after, **kw)
    return v, s, x


def test_a_pulled_line_leaves_after_two_lists_without_it(monkeypatch):
    """One of two board rows is still listed: under the 60% floor, so nothing leaves; with the floor met the pulled one does."""
    v, _, _ = two_lists(monkeypatch, again_after=120)
    assert board_lines(v) == [5.5, 9.5] and "pulled" not in v["stats"]["prizepicks"]
    monkeypatch.setattr(lists, "PULLED_MIN_SHARE", 0.5)
    monkeypatch.setattr(lists, "LIVE", {})
    v, s, x = two_lists(monkeypatch, again_after=120)
    assert board_lines(v) == [5.5] and v["omit"] == {("prizepicks", "s-gone")} and v["stats"]["prizepicks"]["pulled"] == 1
    monkeypatch.setattr(lists.time, "time", lambda: NOW + 125)
    lists.LIVE["nba"] = v
    assert lists.gone("nba", "prizepicks", "s-gone") and not lists.gone("nba", "prizepicks", x["rid"])
    legs = [dict(book="prizepicks", row_id="s-gone"), dict(book="prizepicks", row_id=x["rid"]), dict(book="underdog", row_id="s-gone")]
    assert lists.drop_legs("nba", legs) == legs[1:] and lists.drop_legs("cs2", legs) is legs and lists.drop_legs("nfl", legs) is legs
    recs = [json.loads(y["rec"]) for y in s["index"].values()]
    card = cb.collect(None, "nba", recs, s, NOW + 125)[wme.prop_key(recs[0])]
    assert {y["line"] for y in card if y["book"] == "prizepicks"} == {5.5}                 # and its card's Lines block drops it
    monkeypatch.setattr(lists.time, "time", lambda: NOW + 125 + lists.NOW_S)              # an old view says nothing about now
    assert not lists.gone("nba", "prizepicks", "s-gone") and lists.drop_legs("nba", legs) is legs


@pytest.mark.parametrize("again_after,env", [(40, "1"), (120, "0")])
def test_one_list_or_the_switch_never_takes_a_line_down(monkeypatch, again_after, env):
    monkeypatch.setattr(lists, "PULLED_MIN_SHARE", 0.5)
    monkeypatch.setenv("SCOUT_LISTED_PULLED", env)
    v, _, _ = two_lists(monkeypatch, again_after=again_after)
    assert board_lines(v) == [5.5, 9.5] and v["missing"]


def test_a_newer_full_board_brings_the_line_back(monkeypatch):
    monkeypatch.setattr(lists, "PULLED_MIN_SHARE", 0.5)
    v, _, _ = two_lists(monkeypatch, again_after=120)
    lists.LIVE["nba"] = v
    v, _, _ = listed(monkeypatch, second=True, age=-100, at=NOW + 90, now=NOW + 121)       # that board read the app after this list
    assert v is None


# ------------------------------------------------------------------------------------------------- an Underdog payout that moved
def test_a_changed_payout_shows_with_its_own_break_even(monkeypatch):
    v, s, x = listed(monkeypatch, app="underdog", pays=(0.87, 1.12))
    new, old = json.loads(v["body"])["records"][0], json.loads(x["rec"])
    assert (new["offer"]["over"]["payout"], new["offer"]["under"]["payout"]) == (0.87, 1.12) and old["offer"]["over"]["payout"] == 1.0
    assert v["payouts"] == {("underdog", x["rid"]): (0.87, 1.12)} and v["stats"]["underdog"]["payout_moved"] == 1
    for k in ("side", "p_over", "p_under", "grade", "units"):
        assert new["scout"].get(k) == old["scout"].get(k)
    monkeypatch.setattr(lists.time, "time", lambda: NOW + 5)
    lists.LIVE["nba"] = v
    got = lists.confirm("nba", "underdog", x["rid"], {"record": old, "books": [{"row_id": x["rid"], "over": {"offered": True, "payout": 1.0}}]})
    assert got["record"]["offer"]["over"]["payout"] == 0.87 and got["books"][0]["under"]["payout"] == 1.12 and old["offer"]["over"]["payout"] == 1.0
    card = {(b["book"], b["line"]): b for b in cb.collect(None, "nba", [old], s, NOW + 5)[wme.prop_key(old)]}
    assert card["underdog", 5.5]["over"]["price"] == 0.87 and card["underdog", 5.5]["under"]["price"] == 1.12
    assert lists.drop_legs("nba", [dict(book="underdog", row_id=x["rid"])]) == []         # Auto-build waits for the next full board
    # the same read against the same board: known changes stay, nothing is read twice
    again = lists.build("nba", s, {"books": [dict(v=1, league="nba", at=NOW - 30, book="underdog", rows=[
        ["a", NOW + 3600, "g", "p", "Fixture player", "SAS", "GSW", "G", "points", "Points", "full_game", 5.5, 0.87, 1.12, 0]])]}, NOW + 6)
    assert again["payouts"] == v["payouts"]


def test_the_same_payout_is_no_change(monkeypatch):
    v, _, x = listed(monkeypatch, app="underdog", pays=(1.0, 1.0))
    assert not v["payouts"] and v["again"] == {("underdog", x["rid"]): NOW - 30}
