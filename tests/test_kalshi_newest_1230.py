"""Dec 30, 2026. The board's Kalshi rows (exchange_rows) came from the sports service alone, whose newest NFL reading was 50 minutes old,
while this service's own reader held the same contracts at most five minutes old. Made-up players and tickers."""
import json
from datetime import timedelta

import pytest

import book_providers as bp
import member_coverage as mc
import workspace_sports as ws
from tests.test_kalshi_display_1221 import NOW, listed, rung, source  # noqa: F401 - source is the fixture
from tests.workspace_other_fixture import iso

PLAYER = bp.norm(listed(rung())[0]["markets"][0]["n"])
T = "KXNBAPTS-26DEC21NYKBOS-NYKKANDERS7-23"


def held(at, over=.51, under=.52, line=22.5, ticker=T):
    return {"subject_id": ticker, "line": line, "observed_at": at.timestamp(), "sport": "nba", "stat": "points", "period": "game", "player_norm": PLAYER,
            "team_norm": "nyk", "event_teams": ["bos", "nyk"], "event_start": (NOW + timedelta(hours=24)).timestamp(),
            "over": {"offered": over is not None, "price": over}, "under": {"offered": under is not None, "price": under}}


@pytest.fixture(autouse=True)
def _switched_on(monkeypatch):
    """What this file describes is behind the owner's switches, which are off unless he sets them to 1."""
    monkeypatch.setenv("SCOUT_KALSHI_STD_1230", "1")
    monkeypatch.setenv("SCOUT_KALSHI_NEWEST_1230", "1")


@pytest.fixture
def reader(monkeypatch):
    rows = []
    monkeypatch.setenv("SCOUT_BOOK_KALSHI_PROPS", "1")
    monkeypatch.setenv("SCOUT_DFS_KALSHI_PROPS", "1")
    monkeypatch.setattr(bp, "_STATE", {})
    monkeypatch.setattr(bp, "offers", lambda pid, sport=None, now=None: list(rows) if (pid, sport) == ("kalshi_props", "nba") else [])
    return rows


def listing(at, *tickers):
    """A complete list of the points series was read at that moment, with these contracts for sale."""
    bp.state("kalshi_props")["series"] = {"KXNBAPTS": {"at": at.timestamp(), "offers": [], "skipped": {}, "whole": at.timestamp(),
                                                     "seen": {t: (at.timestamp(), 0, None) for t in tickers}}}


def rows_of(doc):
    return ws._exchange_rows("nba", doc, None, NOW)


def test_the_newer_reading_of_the_same_contract_is_shown_with_its_own_time(reader):
    old, _ = listed(rung(t=iso(NOW - timedelta(hours=9))))
    assert rows_of(old) == []                                            # the sports service's reading alone: too old
    reader.append(held(NOW - timedelta(seconds=60)))
    (r,) = rows_of(old)
    o = r["offer"]
    assert (o["over"]["ask"], o["under"]["ask"], o["seen_at"]) == (.51, .52, iso(NOW - timedelta(seconds=60)))
    assert o["expires_at"] == iso(NOW + timedelta(seconds=840))
    assert r["exchange_only"] is True and r["scout"]["hold"]["short"] == "View only" and not r["scout"].get("grade")


@pytest.mark.parametrize("other", [
    held(NOW - timedelta(seconds=300)),                                  # older than the sports service's reading
    held(NOW + timedelta(seconds=5)), held(NOW, ticker=T[:-2] + "25"),
    held(NOW, over=None, under=None), held(NOW, over=.40, under=.40), held(NOW, over=1.2), held(NOW, over=True)])
def test_anything_else_leaves_the_row_exactly_as_it_was(reader, other):
    doc, _ = listed(rung())
    before = rows_of(doc)
    assert before and before[0]["offer"]["seen_at"] == rung()["t"]
    reader.append(other)
    assert rows_of(doc) == before


def test_a_newer_reading_that_names_another_line_player_team_or_game_is_no_price_for_this_row(reader):
    doc, _ = listed(rung())
    for wrong in (dict(line=23.5), dict(player_norm="kyledoe"), dict(team_norm="bos"), dict(event_start=(NOW + timedelta(hours=48)).timestamp())):
        reader[:] = [dict(held(NOW), **wrong)]
        assert rows_of(doc) == []
    reader[:] = [held(NOW)]
    assert len(rows_of(doc)) == 1


def test_a_price_older_than_fifteen_minutes_is_not_shown_and_the_switch_restores_the_old_rows(reader, monkeypatch):
    doc, _ = listed(rung(t=iso(NOW - timedelta(hours=1))))
    reader.append(held(NOW - timedelta(seconds=900)))
    assert rows_of(doc) == []
    reader[0]["observed_at"] += 1
    assert len(rows_of(doc)) == 1
    monkeypatch.setenv("SCOUT_KALSHI_NEWEST_1230", "0")
    assert rows_of(doc) == []


def test_one_sided_and_held_contracts(reader):
    # a contract only one side of which is for sale: main lists it with that side, from either reading (never graded, never on a slip)
    (own,) = rows_of(listed(rung(k=[None, .51], o=[1, 0]))[0])
    reader.append(held(NOW, under=None))
    (r,) = rows_of(listed(rung())[0])
    assert r["offer"]["over"] == own["offer"]["over"] and r["offer"]["under"] == own["offer"]["under"] and r["offer"]["under"]["offered"] is False
    for held_back in ({"x": {"b": "av_out"}}, {"availability": "suspended"}):   # the sports service's holds stay
        assert rows_of(listed(rung(**held_back))[0]) == []


def test_at_expiry_the_rows_are_priced_again_without_another_read(source, reader):  # noqa: F811
    first = json.loads(ws._build(None, "nba")[1])
    assert first["exchange_rows"][0]["offer"]["over"]["ask"] == .46
    due, calls = ws._SNAP["nba"]["exchange_due"], len(source.calls)
    source.clock.now += timedelta(seconds=779)
    assert ws._expire_exchanges("nba")["body"] and ws._SNAP["nba"]["exchange_due"] == due
    reader.append(held(source.clock.now))
    source.clock.now += timedelta(seconds=1)
    s = ws._expire_exchanges("nba")
    again = json.loads(s["body"])
    assert again["exchange_rows"][0]["offer"]["over"]["ask"] == .51 and len(source.calls) == calls
    assert {k: v for k, v in again.items() if k != "exchange_rows"} == {k: v for k, v in first.items() if k != "exchange_rows"}
    source.clock.now += timedelta(seconds=900)
    assert "exchange_rows" not in json.loads(ws._expire_exchanges("nba")["body"])   # nothing new was read: they leave


def shown(source):  # noqa: F811
    """What a member gets after the sports service answered 304."""
    doc = json.loads(ws._build(None, "nba")[1])
    return [r["offer"]["over"]["ask"] for r in doc.pop("exchange_rows", [])], doc, ws._SNAP["nba"]["gen"]


def test_a_board_without_a_fresh_price_gets_the_next_one_though_the_board_itself_is_unchanged(source, reader):  # noqa: F811
    source.doc["markets"][0]["kn"] = [rung(t=iso(NOW - timedelta(hours=3)))]
    asks, board, gen = shown(source)
    assert asks == [] and ws._SNAP["nba"]["exchange_due"] is None           # every held price is old and the list is absent from the body
    source.clock.now += timedelta(seconds=61)
    assert shown(source) == ([], board, gen)                                # nothing newer yet: the same board, not a new one
    reader.append(held(source.clock.now))
    source.clock.now += timedelta(seconds=61)
    assert shown(source) == ([.51], board, gen + 1)


def test_the_last_row_leaves_when_it_is_old_and_comes_back_with_a_fresh_price(source, reader):  # noqa: F811
    asks, board, gen = shown(source)
    assert asks == [.46]
    source.clock.now += timedelta(seconds=781)
    assert shown(source) == ([], board, gen + 1)
    source.clock.now += timedelta(seconds=30)
    reader.append(held(source.clock.now))
    assert shown(source)[0] == []                                           # looked at once a minute
    source.clock.now += timedelta(seconds=31)
    assert shown(source) == ([.51], board, gen + 2)


def test_moved_prices_renew_a_board_every_five_minutes_at_most_and_a_withdrawn_one_within_a_minute(source, reader):  # noqa: F811
    _, board, gen = shown(source)
    reader.append(held(NOW))
    seen = []
    for i in range(1, 121):                                                 # ten minutes, a new price every five seconds
        source.clock.now += timedelta(seconds=5)
        reader[0] = held(source.clock.now, over=.50 + i / 1000, under=.52)
        asks, doc, at = shown(source)
        assert doc == board
        seen.append(at)
    assert seen[-1] == gen + 2
    reader.clear()
    listing(source.clock.now + timedelta(seconds=1))                        # the next complete list no longer has it
    source.clock.now += timedelta(seconds=61)
    assert shown(source) == ([], board, gen + 3)


def test_a_board_that_has_no_kalshi_contracts_is_never_renewed(source, reader):  # noqa: F811
    source.doc["markets"][0].update(kn=[], kr=0)
    _, board, gen = shown(source)
    for i in range(10):                                                     # after that the board renews itself for its own feeds
        source.clock.now += timedelta(seconds=61)
        reader[:] = [held(source.clock.now, over=.50 + i / 1000)]
        assert shown(source) == ([], board, gen)


def test_a_newer_complete_list_without_the_contract_hides_it_a_partial_or_failed_one_does_not(reader):
    doc, _ = listed(rung())
    for tickers, at, n in (((), NOW, 0), (("KXNBAPTS-26DEC21NYKBOS-NYKKANDERS7-24",), NOW, 0), ((T,), NOW, 1), ((), NOW - timedelta(seconds=1200), 0), ((), NOW - timedelta(seconds=1201), 1)):
        listing(at, *tickers)
        assert len(rows_of(doc)) == n
    listing(NOW)
    bp.state("kalshi_props")["series"]["KXNBAPTS"]["whole"] = 0              # only its first page was read
    assert len(rows_of(doc)) == 1
    listing(NOW - timedelta(seconds=10), T)
    reader.append(held(NOW - timedelta(seconds=10)))                        # listed again since
    assert len(rows_of(doc)) == 1


def test_a_contract_without_a_readable_title_has_no_price_and_a_further_page_is_reported():
    m = {"ticker": T, "event_ticker": T.rsplit("-", 2)[0], "yes_sub_title": "Kyle Anders: 23+", "floor_strike": 22.5, "status": "active", "strike_type": "greater",
         "title": "Kyle Anders: 23+ points", "yes_ask_dollars": "0.51", "no_ask_dollars": "0.52", "occurrence_datetime": iso(NOW + timedelta(hours=5))}
    for title in ("", None, "Will Kyle Anders score 23+ points?", "Kyle Anders: at least 23 points"):
        assert bp.kalshi_props_offers({"markets": [dict(m, title=title)]}, "nba", "KXNBAPTS", ["points", "game"], NOW.timestamp()) == ([], {"no player title": 1})
    many = [dict(m, ticker=f"{T[:-2]}{n}", title=f"Kyle Anders: {n}+ points", yes_sub_title=f"Kyle Anders: {n}+", floor_strike=n - .5) for n in range(1, 1001)]
    got, skipped = bp.kalshi_props_offers({"markets": many, "cursor": "x"}, "nba", "KXNBAPTS", ["points", "game"], NOW.timestamp())
    assert len(got) == 1000 and skipped == {"a further page not read": 1}


def test_the_coverage_report_counts_the_boards_kalshi_rows(source, reader):  # noqa: F811
    body = ws._build(None, "nba")[1]
    meta = {}
    assert sum(1 for _ in mc._records(body, meta)) == len(json.loads(body)["records"])
    assert meta["price_counts"] == {"exchange_rows": {"kalshi": 1}}
