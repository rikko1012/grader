"""A previous known-price refresh cannot take every first discovery slot."""
import pytest

from sports import cache, kalshi, kalshi_cycle as cycle, kalshi_pace as pace, kalshi_window as window, net, worker
from sports.tests.test_kalshi_player_window_1221 import captures, clk, pace_clock, stub_cache  # noqa: F401


def partial(clk, monkeypatch, lead="nba", *, oldest=27360, age=5205, first=899, second=3620):
    # The delayed 23:34 observation. Independent game reads repriced both leagues after
    # a partial sweep, but discovery was 7h36 behind for one and over 3h for the other.
    stub_cache(monkeypatch, captures()[0], nfl=True)
    leagues = [lead, "nfl" if lead == "nba" else "nba"]
    clk.t -= age
    for lg, delta in zip(leagues, (oldest, 12124)):
        cycle.record(lg, [(series, clk.t + age - delta - 10 + i, "ok", 7)
                          for i, series in enumerate(kalshi.SERIES[lg], 1)])
    cycle.finish(clk.t - 1, 20, refreshed=True)
    clk.t += age - 370
    with pytest.raises(net.HttpError):
        clk.call(429)
    clk.t += 370
    for lg, lag in zip(leagues, (first, second)):
        if lag is not None:
            cycle.priced(lg, clk.t - lag)
    assert cycle.last_cycle()["state"] == "partial"
    return leagues


@pytest.mark.parametrize("lead", ["nba", "nfl"])
def test_next_single_allowed_request_completes_a_real_series_no_extra_call(clk, monkeypatch, lead):
    leagues = partial(clk, monkeypatch, lead)
    assert cycle.leagues(leagues) == leagues
    expected = next(iter(kalshi.SERIES[lead]))
    prices = cycle.price_times()
    sent, writes = [], []

    def get(url, params, **kwargs):
        key = params.get("series_ticker", "batch")
        sent.append(key)
        clk.call(200 if len(sent) == 1 else 429)
        return {"events": []}

    monkeypatch.setattr(net, "get_json", get)
    monkeypatch.setattr(cache, "fetch", lambda *a, **kw: a[-1]())
    monkeypatch.setattr(worker, "_store_offers", lambda *a: writes.append(a) or {"invalid": 0})
    monkeypatch.setattr(worker, "_check_budget", lambda: None)
    start = clk.t
    plan = window.scheduled(leagues, start)
    results = [worker.ingest_league(None, lg, ("kalshi",), prop_plan=plan)["kalshi"] for lg in leagues]
    cycle.finish(start, 20)
    assert sent[0] == expected
    assert len(clk.sent) == 3  # setup 429, one accepted read and the real stopping 429
    assert [r["series_checked"] for r in results] == [1, 0]
    assert cycle.price_times() == prices and all(w[-1] is False for w in writes)
    assert pace.status()["props"]["sports"][lead]["series_6h"]["read"] == 1
    assert cycle.last_cycle()["state"] == "partial" and not cycle.last_cycle()["next_retry"]
    assert window.waiting({}, clk.t)


@pytest.mark.parametrize("kwargs", [{"oldest": 21600}, {"first": None}, {"second": None}, {"first": -1},
                                     {"second": 7200}, {"first": 5300}])
def test_short_gap_or_missing_new_price_retains_shared_repricing(clk, monkeypatch, kwargs):
    leagues = partial(clk, monkeypatch, **kwargs)
    plan = window.scheduled(leagues, clk.t)
    assert plan and not plan["recovery_only"] and plan["wanted"]


def test_rollback_and_one_shot_recovery_are_unchanged(clk, monkeypatch):
    leagues = partial(clk, monkeypatch)
    with monkeypatch.context() as m:
        m.setenv("SPORTS_KALSHI_RESUME_1222", "0")
        assert window.scheduled(leagues, clk.t)["wanted"]
    with pytest.raises(net.HttpError):
        clk.call(429, "470")
    cycle.finish(clk.t - 1, 20)
    when = cycle.last_cycle()["next_retry"]
    assert when >= clk.t + 470 and window.scheduled(leagues, clk.t) is None
    clk.t = when
    assert window.scheduled(leagues, clk.t)["recovery_only"]


@pytest.mark.parametrize("recent", [False, True])
def test_successful_single_page_sweep_still_uses_twenty_turns(clk, monkeypatch, recent):
    leagues = partial(clk, monkeypatch, second=3620 if recent else None)
    plan = window.scheduled(leagues, clk.t)
    sent = []

    def get(url, params, **kwargs):
        clk.call()
        sent.append(params.get("series_ticker", "batch"))
        return {"events": []}

    monkeypatch.setattr(net, "get_json", get)
    monkeypatch.setattr(cache, "fetch", lambda *a, **kw: a[-1]())
    monkeypatch.setattr(worker, "_store_offers", lambda *a: {"invalid": 0})
    monkeypatch.setattr(worker, "_check_budget", lambda: None)
    results = [worker.ingest_league(None, lg, ("kalshi",), prop_plan=plan)["kalshi"] for lg in leagues]
    assert len(sent) == len(set(sent)) == 20
    assert len(clk.sent) == 21   # includes the initial rate limit
    assert ("batch" in sent) is not recent
    assert sum(r["series_checked"] for r in results) == (20 if recent else 19)


def test_new_shared_hold_between_plan_and_dispatch_does_not_send_or_advance(clk, monkeypatch):
    leagues = partial(clk, monkeypatch)
    plan = window.scheduled(leagues, clk.t)
    assert plan is None
    with pytest.raises(net.HttpError):
        clk.call(429, "900")
    net._HOLD.clear()
    prices, history = cycle.price_times(), cycle._ages()
    monkeypatch.setattr(net, "get_json", lambda *a, **kw: clk.call())
    monkeypatch.setattr(cache, "fetch", lambda *a, **kw: a[-1]())
    monkeypatch.setattr(worker, "_store_offers", lambda *a: {"invalid": 0})
    monkeypatch.setattr(worker, "_check_budget", lambda: None)
    for lg in leagues:
        result = worker.ingest_league(None, lg, ("kalshi",), prop_plan=plan)["kalshi"]
        assert result["series_checked"] == 0 and result["series_skipped"]["held"] == 1
    assert len(clk.sent) == 2 and window.waiting({}, clk.t)
    assert cycle._ages() == history and cycle.price_times() == prices
