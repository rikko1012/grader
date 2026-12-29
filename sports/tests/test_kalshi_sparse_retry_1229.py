"""A delayed recovery credit never authorizes a full sweep, even with empty event caches."""
from types import SimpleNamespace

import pytest

from sports import cache, kalshi_cycle as cycle, kalshi_window as window, net, store, worker
from sports.tests.test_kalshi_deferred_1221 import deferred
from sports.tests.test_kalshi_player_window_1221 import captures, clk, pace_clock  # noqa: F401


def serial(clk, monkeypatch, pool, *, limited=False):
    sent, writes = [], []
    player = captures()[0]
    nfl = {"series_ticker": "KXNFLPASSYDS", "event_ticker": "KXNFLPASSYDS-26OCT23MINDET"}
    event = {"nba": player, "nfl": nfl}.get(pool)

    def cached(name, series, ttl):
        return [event] if event and series == event["series_ticker"] else []

    def get(url, params, **kw):
        n = len(clk.sent)
        try:
            clk.call(429 if limited else 200, "610" if limited else None)
        finally:
            if n < len(clk.sent):
                sent.append(params.get("tickers", params.get("series_ticker")))
        if "tickers" in params:
            assert kw["tries"] == 1
            return {"events": [player] if pool == "nba" else []}
        return {"events": []}

    monkeypatch.setattr(cache, "get", cached)
    monkeypatch.setattr(cache, "fetch", lambda *a, **kw: a[-1]())
    monkeypatch.setattr(net, "get_json", get)
    monkeypatch.setattr(worker.flags, "require", lambda *a: None)
    monkeypatch.setattr(worker, "_store_offers", lambda *a: writes.append(a) or {"invalid": 0})
    args = SimpleNamespace(sources="kalshi", leagues=["nba", "nfl"], bucket_min=1)
    with store.opened() as con:
        results = worker.cmd_ingest(args, con)
    return sent, writes, results


@pytest.mark.parametrize("age", [405, 2300])
@pytest.mark.parametrize("pool", ["nba", "nfl", None])
def test_at_most_one_earned_read_with_sparse_event_hints(clk, monkeypatch, pool, age):
    deferred(clk, True, age)
    start = clk.t
    before = cycle._ages()
    sent, writes, results = serial(clk, monkeypatch, pool)
    expected = {"nba": [captures()[0]["event_ticker"]], "nfl": ["KXNFLPASSYDS-26OCT23MINDET"], None: []}
    assert sent == expected[pool]
    assert cycle._ages() == before and not cycle.last_cycle()["next_retry"]
    assert all(w[-1] is False for w in writes)
    if pool is None:
        assert not writes and all(results[lg]["state"] == "not_run" for lg in ("nba", "nfl"))
        assert cycle.recovery(clk.t, start, 1800) == (1800, True)
    else:
        assert all(results[lg]["result"]["kalshi"]["series_checked"] == 0 for lg in ("nba", "nfl"))
    assert cycle.price_times() == ({"nba": start} if pool == "nba" else {})
    assert cycle.recovery(clk.t, start, 1800) == (1800, pool != "nba")
    # No loop or loss of ordinary discovery on the next due pass.
    clk.t += 1800
    assert window.scheduled(["nfl", "nba"], clk.t) is None


@pytest.mark.parametrize("block", ["provider", "hold", "minute"])
def test_sparse_retry_respects_the_host_gate_and_does_not_rearm(clk, monkeypatch, block):
    deferred(clk, True)
    before = cycle._ages()
    start = clk.t
    if block == "hold":
        with pytest.raises(net.HttpError):
            clk.call(429, "610")
        net._HOLD.clear()
    if block == "minute":
        clk.t = start - 250
        with pytest.raises(net.HttpError):
            clk.call(429)
        clk.t = start - 21
        for _ in range(4):
            clk.call()
        clk.t = start
    sent, writes, _ = serial(clk, monkeypatch, "nba", limited=block == "provider")
    assert len(sent) == int(block == "provider")
    assert cycle._ages() == before and not cycle.price_times()
    assert all(w[-1] is False for w in writes)
    assert window.waiting({}, clk.t)
    assert cycle.recovery(clk.t, start, 1800) == (1800, True)
    assert not cycle.last_cycle()["next_retry"]


def test_late_credit_cannot_renew_itself_after_a_long_retry_after(clk, monkeypatch):
    with pytest.raises(net.HttpError):
        clk.call(429, "4200")
    cycle.finish(clk.t - 1, 20)
    due = cycle.last_cycle()["next_retry"]
    assert due >= clk.t + 4200
    assert window.waiting({}, clk.t + 4199)
    clk.t = due
    sent, writes, _ = serial(clk, monkeypatch, "nba", limited=True)
    assert len(sent) == 1 and all(w[-1] is False for w in writes)
    assert not cycle.last_cycle()["next_retry"] and not cycle._ages()
    assert window.waiting({}, clk.t + 609)
    assert cycle.recovery(clk.t, due, 1800) == (1800, True)


@pytest.mark.parametrize("fault", ["missing", "future", "stale"])
def test_lost_gate_proof_during_recovery_cannot_launch_discovery(clk, monkeypatch, fault):
    deferred(clk, True)
    original = cycle._read

    def read(sql, fallback):
        if sql.startswith("SELECT last_limit FROM kalshi_gate"):
            return {"missing": [], "future": [(clk.t + 10,)], "stale": [(clk.t - 4000,)]}[fault]
        return original(sql, fallback)

    monkeypatch.setattr(cycle, "_read", read)
    before = cycle._ages()
    sent, writes, results = serial(clk, monkeypatch, "nba")
    assert not sent and not writes and cycle._ages() == before
    assert all(results[lg]["state"] == "not_run" for lg in ("nba", "nfl"))
    assert not cycle.last_cycle()["next_retry"]


@pytest.mark.parametrize("pool", ["nba", "nfl", None])
def test_ordinary_sweep_with_incomplete_hints_remains_full_discovery(clk, monkeypatch, pool):
    deferred(clk, False)
    sent, writes, results = serial(clk, monkeypatch, pool)
    assert len(sent) == len(set(sent)) == 20
    assert all(results[lg]["result"]["kalshi"]["series_checked"] == 10 for lg in ("nba", "nfl"))
    assert cycle.last_cycle()["state"] == "complete" and all(w[-1] for w in writes)
