"""Offline Kalshi public book replay. Each team must match its own exact ticker."""
import copy
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
import requests

import kalshi


class Response:
    def __init__(self, data, code=200):
        self.data, self.status_code, self.headers = data, code, {"Retry-After": "140"}

    def json(self):
        return self.data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError("error")


class Venue:
    def __init__(self, count, answer=None):
        self.events = [{"event_ticker": "KXCS2GAME-SCHEDULED", "markets": [
            {"ticker": f"M{n}", "status": "active", "yes_bid_dollars": "0.36", "yes_ask_dollars": "0.41",
             "yes_bid_size_fp": "6", "yes_ask_size_fp": "7", "yes_sub_title": f"Team {n}"} for n in range(count)]}]
        self.answer = answer
        self.calls = []

    @staticmethod
    def entry(k):
        return {"ticker": k, "orderbook_fp": {"yes_dollars": [["0.25", "6"]],
                                             "no_dollars": [["0.70", str(10 + int(k[1:]))]]}}

    def get(self, url, **params):
        self.calls.append((url, params))
        if url.endswith("/events"):
            return Response({"events": self.events})
        assert url == kalshi.API + "/markets/orderbooks"
        keys = params["params"]["tickers"]
        if self.answer:
            return self.answer(keys)
        return Response({"orderbooks": [self.entry(k) for k in reversed(keys)]})


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setenv("KALSHI_BATCH_BOOKS", "1")
    monkeypatch.setattr(kalshi, "COOL", dict(until=0., hits=0, last_retry_after=None, last_429=None))
    monkeypatch.setattr(kalshi, "_last_sent", 0.)
    monkeypatch.setattr(kalshi, "_depth_after", 0., raising=False)
    # Bypass only the rate clock in this offline fixture. No live calls.
    monkeypatch.setattr(kalshi.time, "sleep", lambda _: None)
    monkeypatch.setattr(kalshi, "now_iso", iter([f"2026-12-15T06:00:{i:02}Z" for i in range(60)]).__next__)


def test_132_tickers_are_bounded_matched_and_preserve_sizes():
    v = Venue(132)
    d = kalshi.fetch(v)
    assert len(v.calls) == 6 and not d["book_errors"] and len(d["books"]) == 132
    assert all(1 <= len(k["params"]["tickers"]) <= 32 for _, k in v.calls[1:])
    assert all(url.startswith(kalshi.API + "/") and p['timeout'] == 10 for url, p in v.calls)
    assert d["received_ts"] == "2026-12-15T06:00:00Z"
    for i in range(132):
        assert kalshi.book_quote(d["books"][f"M{i}"])["ask_size"] == 10 + i
        assert d["book_ts"][f"M{i}"] == f"2026-12-15T06:00:{1 + i // 32:02}Z"


def test_limited_optional_depth_never_retries_or_advances_quote_age(monkeypatch):
    v = Venue(68, lambda keys: Response({}, 429))
    d = kalshi.fetch(v)
    assert len(v.calls) == 2 and len(d["book_errors"]) == 68 and not d["books"]
    assert all("RateLimited" in s for s in d["book_errors"].values())
    assert kalshi.COOL["until"] >= kalshi.time.time() + 139
    with pytest.raises(kalshi.RateLimited):
        kalshi.fetch(v)
    assert len(v.calls) == 2
    kalshi.COOL["until"] = 0
    v.answer = None
    next_doc = kalshi.fetch(v)
    assert len(v.calls) == 3 and not next_doc["books"] and len(next_doc["book_errors"]) == 68
    monkeypatch.setattr(kalshi, "_depth_after", 0.)
    assert len(kalshi.fetch(v)["books"]) == 68


def test_incomplete_response_uses_each_markets_own_quote():
    def answer(keys):
        return Response({"orderbooks": [Venue.entry("M1"), Venue.entry("M3"), Venue.entry("M1"),
                                         {"ticker": "M0", "orderbook_fp": {"yes_dollars": [[0.5, "nan"]]}}]})
    v = Venue(2, answer)
    raw = kalshi.fetch(v)
    assert len(v.calls) == 2
    assert not raw["books"] and set(raw["book_errors"]) == {"M0", "M1"}
    quotes = kalshi.normalize(raw)[0]["quotes"]
    assert len(quotes) == 2
    for q in quotes:
        assert q['received_ts'] == raw['received_ts'] and q['bid'] == 0.36 and q['ask'] == 0.41
        assert q["depth"]["source"] == "market best level only"


def test_partial_timeout_preserves_first_verified_batch_and_never_retries():
    def answer(keys):
        if keys[0] == "M0":
            return Response({"orderbooks": [Venue.entry(k) for k in keys]})
        raise requests.Timeout("time")
    v = Venue(130, answer)
    raw = kalshi.fetch(v)
    assert len(v.calls) == 3 and len(raw['books']) == 32 and len(raw['book_errors']) == 98
    assert not (raw['book_errors'].keys() & raw['book_ts'].keys())


def test_filtered_events_and_duplicate_tickers():
    v = Venue(2)
    event = v.events[0]
    event["markets"].append(copy.deepcopy(event["markets"][0]))
    event["markets"].append({"ticker": "closed", "status": "settled"})
    v.events.append({"event_ticker": "KXCS2GAME-25DEC011910ABCXYZ", "markets": [{"ticker": "started", "status": "active"}]})
    doc = kalshi.fetch(v, now=datetime(2026, 12, 15, tzinfo=timezone.utc))
    assert len(v.calls) == 2 and v.calls[1][1]["params"]["tickers"] == ["M0", "M1"]
    assert set(doc["books"]) == {"M0", "M1"}


def test_recorded_bulk_depth_matches_each_original_market():
    k = json.loads((Path(__file__).parent / 'fixtures/ml_kalshi.json').read_bytes())
    v = Venue(0, lambda keys: Response({"orderbooks": [dict(k["orderbooks"][t], ticker=t) for t in reversed(keys)]}))
    v.events = k["events"]
    d = kalshi.fetch(v, now=datetime(2026, 1, 1, tzinfo=timezone.utc))
    assert len(v.calls) == 2 and d['books']
    for key, b in d['books'].items():
        assert kalshi.book_quote(b) == kalshi.book_quote(k['orderbooks'][key])
    assert len(d['books']) == len(k['orderbooks'])


@pytest.mark.parametrize("bad", [
    [["0.5", "nan"]], [[True, "5"]], [[0.5, 2], ["0.5000", 4]], [[-0.5, 4]],
    [[0.5, -1]], [[None, 10]], "broken", None,
])
def test_bad_row_never_supplies_depth_and_leaves_the_other_team_intact(bad):
    def answer(keys):
        other = Venue.entry("M1")
        other["orderbook_fp"]["yes_dollars"] = []
        damaged = Venue.entry("M0")
        damaged["orderbook_fp"]["no_dollars"] = bad
        return Response({"orderbooks": [other, damaged]})

    doc = kalshi.fetch(Venue(2, answer))
    assert set(doc["book_errors"]) == {"M0"}
    assert set(doc["book_ts"]) == {"M1"}
    assert kalshi.book_quote(doc["books"]["M1"])["bid"] is None


def test_depth_budget_does_not_extend_after_a_successful_page(monkeypatch):
    v = Venue(66)
    ticks = [0.]

    def answer(keys):
        ticks[0] = kalshi.BOOK_BUDGET + 1
        return Response({"orderbooks": [Venue.entry(k) for k in keys]})

    v.answer = answer
    monkeypatch.setattr(kalshi.time, "monotonic", lambda: ticks[0])
    raw = kalshi.fetch(v)
    assert len(v.calls) == 2
    assert len(raw["books"]) == 32 and len(raw["book_errors"]) == 34
    assert all("Timeout" in e for e in raw["book_errors"].values())
