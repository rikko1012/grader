"""Offline replay of the shared event, depth and player-prop cooldown."""
from types import SimpleNamespace

import pytest

import book_providers as bp
import kalshi
import moneyline


@pytest.fixture
def gate(monkeypatch):
    clock = SimpleNamespace(now=1798000000., sent=[], responses=[])
    clock.time = clock.monotonic = lambda: clock.now
    clock.sleep = lambda delay: setattr(clock, "now", clock.now + delay)
    monkeypatch.setattr(kalshi, "time", clock)
    monkeypatch.setattr(moneyline, "time", clock)
    monkeypatch.setattr(kalshi, "COOL", dict(kalshi.COOL, until=0., hits=0))
    monkeypatch.setattr(kalshi, "_last_sent", 0.)
    monkeypatch.setattr(moneyline, "_note_group", lambda *args: None)
    monkeypatch.setattr(bp, "_STATE", {})

    def get(url, **kwargs):
        clock.sent.append((clock.now, url))
        status, headers, payload = clock.responses.pop(0) if clock.responses else (200, {}, {})
        return SimpleNamespace(status_code=status, headers=headers, json=lambda: payload,
                               content=b'{"markets":[]}', raise_for_status=lambda: None)

    monkeypatch.setattr(kalshi.requests, "get", get)
    return clock


def _moneyline():
    return moneyline.Source("kalshi", kalshi.fetch_events, lambda events: events,
                            canonical_fn=lambda *args: {}, snapshot=False)


def test_no_send_keeps_the_original_receipt_and_expires_normally(gate):
    src = _moneyline()
    gate.responses.append((200, {}, {"events": [{"event_id": "old"}]}))
    assert src.refresh_once()
    first = gate.now
    for elapsed, remaining in ((60, 10), (120, 900)):
        gate.now = first + elapsed
        kalshi.COOL["until"] = gate.now + remaining
        assert not src.refresh_once()
        assert src.last_attempt == src.last_success == first
        assert src.version == src.refreshes == 1 and src.is_current()
        assert src.listings[0]["event_id"] == "old"
        assert src.failures == 0 and src.last_error is None
        assert src.next_delay == max(src.interval, remaining)
    gate.now = first + moneyline.STALE_AFTER + 1
    assert not src.is_current() and src.status()["stale"]
    assert len(gate.sent) == 1


def test_no_send_never_looks_like_a_first_success_or_inflates_a_real_refusal(gate):
    src = _moneyline()
    kalshi.COOL["until"] = gate.now + 29
    assert not src.refresh_once() and not src.is_current()
    assert src.last_attempt is None and src.failures == src.version == 0
    assert src.next_delay == 60 and not gate.sent
    gate.now += src.next_delay
    gate.responses.append((429, {"Retry-After": "900"}, None))
    assert not src.refresh_once()
    refused = (src.last_attempt, src.last_error, src.failures, src.version)
    assert "429" in src.last_error and src.failures == 1 and src.next_delay == 900
    gate.now += src.next_delay
    kalshi.COOL["until"] = gate.now + 10
    assert not src.refresh_once()
    assert (src.last_attempt, src.last_error, src.failures, src.version) == refused
    assert src.next_delay == src.backoff(1) and len(gate.sent) == 1
    gate.now += src.next_delay
    assert src.refresh_once() and src.failures == 0 and src.next_delay == 60
    assert len(gate.sent) == 2


def test_hold_arriving_while_waiting_for_a_slot_stops_the_first_send(gate):
    src = _moneyline()
    kalshi._last_sent = gate.now
    gate.sleep = lambda delay: kalshi.COOL.update(until=gate.now + 90)
    assert not src.refresh_once()
    assert not gate.sent and src.failures == src.version == 0
    assert src.next_delay == 90


def test_held_second_page_is_an_incomplete_refresh(gate):
    src = _moneyline()
    gate.responses.append((200, {}, {"events": [{"event_id": "partial"}], "cursor": "more"}))
    gate.sleep = lambda delay: kalshi.COOL.update(until=gate.now + 90)
    assert not src.refresh_once()
    assert src.failures == 1 and src.last_attempt == gate.now
    assert len(gate.sent) == 1 and not src.is_current() and not src.listings


def test_prop_turn_blocked_by_another_reader_keeps_the_same_series_and_receipt(gate):
    turn = lambda: bp.poll_kalshi_props(None, clock=gate.time)
    st = turn()
    first = gate.now
    gate.now += 5
    kalshi.COOL["until"] = gate.now + 40
    turn()
    assert st["attempt_at"] == st["at"] == first and st["requests"] == 1
    assert st["failures"] == 0 and st["last_error"] is st["last_status"] is None
    assert st["backoff_until"] == st["next_at"] == gate.now + 45
    gate.now = st["next_at"] - 1
    turn()
    assert len(gate.sent) == 1
    gate.now += 1
    turn()
    assert st["requests"] == len(gate.sent) == 2
    tickers = [t for series in bp.providers()["kalshi_props"]["feed"]["series"].values() for t in series]
    assert list(st["series"]) == tickers[:2]


def test_refused_prop_series_yields_after_hold_without_early_successful_rereads(gate):
    feed = bp.providers()["kalshi_props"]["feed"]
    tickers = [t for series in feed["series"].values() for t in series]
    turn = lambda: bp.poll_kalshi_props(None, clock=gate.time)
    first = gate.now
    gate.responses.append((429, {"Retry-After": "40"}, None))
    st = turn()
    assert st["failures"] == 1 and st["last_status"] == 429 and not st["series"]
    assert st["next_at"] == st["backoff_until"] == first + 45
    gate.now += 44
    turn()
    assert len(gate.sent) == 1
    gate.now += 1
    for i, ticker in enumerate(tickers[1:], 2):
        turn()
        assert len(gate.sent) == st["requests"] == i
        assert f"series_ticker={ticker}" in gate.sent[-1][1]
        gate.now += 5
    assert st["next_at"] == first + feed["poll_s"]
    gate.now = st["next_at"] - 1
    turn()
    assert len(gate.sent) == st["requests"] == len(tickers)
    assert tickers[0] not in st["series"]
    gate.now += 1
    turn()
    assert gate.sent[-1][1] == gate.sent[0][1]
    assert set(st["series"]) == set(tickers)
    assert st["next_at"] == first + 45 + feed["poll_s"]
    turn()
    assert len(gate.sent) == len(tickers) + 1


def test_declined_refresh_changes_only_its_own_due_time_never_a_price_timestamp(gate):
    feed = bp.providers()["kalshi_props"]["feed"]
    tickers = [t for series in feed["series"].values() for t in series]
    turn = lambda: bp.poll_kalshi_props(None, clock=gate.time)
    for _ in tickers:
        st = turn()
        gate.now += 5
    receipts = {k: v["at"] for k, v in st["series"].items()}
    gate.now = st["next_at"]
    gate.responses.append((429, {"Retry-After": "10"}, None))
    turn()
    limited = gate.now
    assert st["series_limited_at"] == {tickers[0]: limited}
    assert {k: v["at"] for k, v in st["series"].items()} == receipts
    assert st["next_at"] == st["backoff_until"] == limited + 15
    # An unrelated reader can extend the hold while the next sibling waits.
    kalshi.COOL["until"] = limited + 50
    gate.now = st["next_at"]
    turn()
    assert len(gate.sent) == st["requests"] == len(tickers) + 1
    assert st["series_limited_at"] == {tickers[0]: limited}
    assert st["next_at"] == limited + 55
    gate.now = st["next_at"]
    for ticker in tickers[1:]:
        turn()
        assert f"series_ticker={ticker}" in gate.sent[-1][1]
        assert st["series"][ticker]["at"] == gate.now
        assert st["series"][tickers[0]]["at"] == receipts[tickers[0]]
        gate.now += 5
    assert st["next_at"] == limited + feed["poll_s"]
    gate.now = st["next_at"]
    turn()
    assert st["series"][tickers[0]]["at"] == gate.now and not st["series_limited_at"]
    assert st["requests"] == len(gate.sent) == 2 * len(tickers) + 1


def test_only_refused_ticker_waits_for_both_cadence_and_provider(gate, monkeypatch):
    feed = bp.providers()["kalshi_props"]["feed"]
    monkeypatch.setitem(feed, "series", {"nba": {"KXNBAPTS": ["points", "game"]}})
    kalshi._last_sent = gate.now  # The first call has to wait for the shared dispatch gap.
    turn = lambda: bp.poll_kalshi_props(None, clock=gate.time)
    for i, delay in enumerate((1, 50, 900), 1):
        gate.responses.append((429, {"Retry-After": str(delay)}, None))
        st = turn()
        assert len(gate.sent) == st["requests"] == i
        assert st["backoff_until"] == gate.now + delay + 5
        assert st["next_at"] == gate.now + max(delay + 5, feed["poll_s"])
        gate.now = st["next_at"] - 1
        turn()
        assert len(gate.sent) == i and not st["series"]
        gate.now += 1
    turn()
    assert st["requests"] == len(gate.sent) == 4 and not st["series_limited_at"]


def test_short_retry_after_rotates_all_due_siblings_once_then_waits(gate):
    feed = bp.providers()["kalshi_props"]["feed"]
    tickers = [t for series in feed["series"].values() for t in series]
    turn = lambda: bp.poll_kalshi_props(None, clock=gate.time)
    first = gate.now
    for i, ticker in enumerate(tickers, 1):
        gate.responses.append((429, {"Retry-After": "5"}, None))
        st = turn()
        assert len(gate.sent) == st["requests"] == i and not st["series"]
        assert f"series_ticker={ticker}" in gate.sent[-1][1]
        assert st["backoff_until"] == gate.now + 10
        gate.now = st["backoff_until"]
    assert st["next_at"] == first + feed["poll_s"]
    for elapsed in range(10 * len(tickers), feed["poll_s"], 5):
        gate.now = first + elapsed
        turn()
        assert st["requests"] == len(gate.sent) == len(tickers)
    gate.now = first + feed["poll_s"]
    for i, ticker in enumerate(tickers, 1):
        turn()
        assert len(gate.sent) == st["requests"] == len(tickers) + i
        assert gate.sent[-1][1] == gate.sent[i - 1][1]
        assert gate.sent[-1][0] - gate.sent[i - 1][0] == feed["poll_s"]
        gate.now = st["next_at"]
    assert not st["series_limited_at"] and set(st["series"]) == set(tickers)


def test_repeated_real_limits_keep_the_full_wait_and_rotate_once_per_actual_send(gate):
    feed = bp.providers()["kalshi_props"]["feed"]
    tickers = [t for series in feed["series"].values() for t in series]
    turn = lambda: bp.poll_kalshi_props(None, clock=gate.time)
    for i, ticker in enumerate(tickers + tickers[:1], 1):
        gate.responses.append((429, {"Retry-After": "22000"}, None))
        st = turn()
        assert st["requests"] == len(gate.sent) == i
        assert f"series_ticker={ticker}" in gate.sent[-1][1]
        assert st["next_at"] == st["backoff_until"] == gate.now + 22005
        gate.now = st["next_at"] - 1
        turn()
        gate.now += 1
        kalshi.COOL["until"] = gate.now + 30
        turn()
        assert st["requests"] == len(gate.sent) == i
        assert st["attempt_at"] == gate.sent[-1][0]
        assert st["last_status"] == 429 and st["last_error"] == "HTTP 429"
        assert st["failures"] == 1 and st["at"] is None and not st["series"]
        assert st["next_at"] == st["backoff_until"] == gate.now + 35
        gate.now = st["next_at"]
