"""Kalshi 429s: Retry-After respected, one cooldown for every request in the process, nothing sent while it runs."""
import time

import pytest

import kalshi


class Resp:
    def __init__(self, code, headers=None, body=None):
        self.status_code, self.headers, self._b = code, headers or {}, body or {}

    def json(self):
        return self._b

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


class Session:
    def __init__(self, resps):
        self.resps, self.calls = list(resps), 0

    def get(self, *a, **k):
        self.calls += 1
        return self.resps.pop(0)


@pytest.fixture(autouse=True)
def reset():
    kalshi.COOL.update(until=0.0, hits=0, last_retry_after=None, last_429=None)
    yield
    kalshi.COOL.update(until=0.0, hits=0, last_retry_after=None, last_429=None)


def test_retry_after_starts_a_shared_cooldown_and_no_request_is_sent_during_it():
    s = Session([Resp(429, {"Retry-After": "120"})])
    with pytest.raises(kalshi.RateLimited) as e:
        kalshi.fetch_orderbook("T1", s)
    assert 119 <= e.value.retry_after <= 120 and kalshi.COOL["until"] - time.time() > 118
    with pytest.raises(kalshi.RateLimited):
        kalshi.fetch_events(s)                                           # another endpoint: same cooldown
    assert s.calls == 1                                                  # nothing sent while cooling down


def test_without_retry_after_the_cooldown_doubles_and_resets_on_success():
    s = Session([Resp(429), Resp(429), Resp(200, body={"orderbook_fp": {}})])
    with pytest.raises(kalshi.RateLimited) as e1:
        kalshi.fetch_orderbook("T1", s)
    kalshi.COOL["until"] = 0
    with pytest.raises(kalshi.RateLimited) as e2:
        kalshi.fetch_orderbook("T1", s)
    assert e1.value.retry_after == 30 and e2.value.retry_after == 60
    kalshi.COOL["until"] = 0
    kalshi.fetch_orderbook("T1", s)
    assert kalshi.COOL["hits"] == 0


def test_a_rate_limited_book_stops_the_other_workers_requests(monkeypatch):
    monkeypatch.setenv("KALSHI_BATCH_BOOKS", "0")
    calls = []

    def book(t, session=None):
        calls.append(t)
        if t == "A":
            kalshi.COOL["until"] = time.time() + 100
            raise kalshi.RateLimited("429", 100)
        return kalshi._get("x", Session([Resp(200, body={})]))
    monkeypatch.setattr(kalshi, "fetch_events", lambda s=None: [{"markets": [{"status": "active", "ticker": t} for t in "ABCDEFGH"]}])
    monkeypatch.setattr(kalshi, "fetch_orderbook", book)
    monkeypatch.setattr(kalshi, "BOOK_WORKERS", 1)
    raw = kalshi.fetch()
    assert raw["book_errors"]["A"].startswith("RateLimited") and all("cooling down" in v for k, v in raw["book_errors"].items() if k != "A")


def test_source_waits_out_retry_after():
    import moneyline
    def boom():
        raise kalshi.RateLimited("429", 300)
    src = moneyline.Source("kalshi", boom, lambda raw: [])
    assert src.refresh_once() is False and src.next_delay >= 300


def test_long_venue_hold_is_not_capped_and_host_is_canonical():
    import book_providers
    assert kalshi.API == "https://external-api-read.kalshi.com/trade-api/v2"
    props = book_providers.providers()["kalshi_props"]["feed"]
    assert props["markets_url"].startswith(kalshi.API + "/markets?")
    s = Session([Resp(429, {"Retry-After":"1450"})])
    with pytest.raises(kalshi.RateLimited) as e:
        kalshi.fetch_events(s)
    assert e.value.retry_after == 1450 and s.calls == 1
    with pytest.raises(kalshi.RateLimited):
        kalshi.fetch_orderbook("T1",s)
    assert s.calls==1


def test_inflight_success_does_not_reset_ongoing_hold():
    class Slow(Session):
        def get(self, *a, **k):
            kalshi.COOL.update(until=time.time()+500, hits=2)
            return Resp(200)
    kalshi.fetch_orderbook("T1",Slow([]))
    assert kalshi.COOL["hits"]==2
    assert kalshi.COOL["until"] > time.time()+498


def test_orderbook_requests_are_spaced(monkeypatch):
    class Clock:
        t=1000.
        def time(self): return self.t
        def monotonic(self): return self.t
        def sleep(self,s): self.t+=s
    fake=Clock()
    monkeypatch.setattr(kalshi,"time",fake)
    monkeypatch.setattr(kalshi,"_last_sent",0.)
    s=Session([Resp(200)]*4)
    for t in "ABCD":
        kalshi.fetch_orderbook(t,s)
    assert fake.t - 1000. >= .89 and s.calls==4
