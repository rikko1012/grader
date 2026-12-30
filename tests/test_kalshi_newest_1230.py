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

T = "KXNBAPTS-26DEC21NYKBOS-NYKKANDERS7-23"


def held(at, over=.51, under=.52, line=22.5, ticker=T):
    return {"subject_id": ticker, "line": line, "observed_at": at.timestamp(), "sport": "nba",
            "over": {"offered": over is not None, "price": over}, "under": {"offered": under is not None, "price": under}}


@pytest.fixture
def reader(monkeypatch):
    rows = []
    monkeypatch.setattr(bp, "offers", lambda pid, sport=None, now=None: list(rows) if (pid, sport) == ("kalshi_props", "nba") else [])
    return rows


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
    held(NOW + timedelta(seconds=5)), held(NOW, line=23.5), held(NOW, ticker=T[:-2] + "25"),
    held(NOW, over=None, under=None), held(NOW, over=.40, under=.40), held(NOW, over=1.2), held(NOW, over=True)])
def test_anything_else_leaves_the_row_exactly_as_it_was(reader, other):
    doc, _ = listed(rung())
    before = rows_of(doc)
    assert before and before[0]["offer"]["seen_at"] == rung()["t"]
    reader.append(other)
    assert rows_of(doc) == before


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


def test_the_reader_survives_the_end_of_the_market_title():
    m = {"ticker": T, "event_ticker": T.rsplit("-", 2)[0], "yes_sub_title": "Kyle Anders: 23+", "floor_strike": 22.5, "status": "active",
         "yes_ask_dollars": "0.51", "no_ask_dollars": "0.52", "occurrence_datetime": iso(NOW + timedelta(hours=5))}
    want = None
    for title in ({"title": "Kyle Anders: 23+ points"}, {"title": ""}, {}, {"title": "Will Kyle Anders score 23+ points?"}):
        offers, skipped = bp.kalshi_props_offers({"markets": [dict(m, **title)]}, "nba", "KXNBAPTS", ["points", "game"], NOW.timestamp())
        assert not skipped and offers[0]["player"] == "Kyle Anders"
        want = want or offers
        assert offers == want
    got, skipped = bp.kalshi_props_offers({"markets": [m] * 1000, "cursor": "x"}, "nba", "KXNBAPTS", ["points", "game"], NOW.timestamp())
    assert len(got) == 1000 and skipped == {"a further page not read": 1}


def test_the_coverage_report_counts_the_boards_kalshi_rows(source, reader):  # noqa: F811
    body = ws._build(None, "nba")[1]
    meta = {}
    assert sum(1 for _ in mc._records(body, meta)) == len(json.loads(body)["records"])
    assert meta["price_counts"] == {"exchange_rows": {"kalshi": 1}}
