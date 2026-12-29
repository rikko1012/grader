"""A shared price read inside the last sweep can leave the next normal turn to discovery."""
import pytest

from sports import cache, kalshi, kalshi_cycle as cycle, kalshi_pace as pace, kalshi_window as window, net, worker
from sports.tests.test_kalshi_player_window_1221 import captures, clk, pace_clock, stub_cache  # noqa: F401


def interrupted(clk, monkeypatch, *, ages=(2921, 2921), lead="nfl", count=3):
    # Age offsets replay the 00:24 UTC observation on the archived fixtures' date.
    # The shared response was stamped 27 seconds before the worker finished.
    stub_cache(monkeypatch, captures()[0], nfl=True)
    now = clk.t
    peer = "nba" if lead == "nfl" else "nfl"
    for lg, age in ((lead, 36555), (peer, 33000)):
        keys = list(kalshi.SERIES[lg])
        cycle.record(lg, [(k, now - age - 9 + i, "ok", 1) for i, k in enumerate(keys)])
        cycle.record(lg, [(keys[-1], now - age + 5, "limited", 0)])
    for lg, age in zip((lead, peer), ages):
        if age is not None:
            cycle.priced(lg, now - age)
    peer_keys = list(kalshi.SERIES[peer])
    cycle.record(peer, [(k, now - 2921 + i * 5, "ok", 1) for i, k in enumerate(peer_keys[:count])])
    clk.t = now - 2894
    cycle.finish(now - 2922, 20, refreshed=True)
    for age in (1400, 950, 539):
        clk.t = now - age
        with pytest.raises(net.HttpError):
            clk.call(429)
    clk.t = now
    assert cycle.leagues(["nba", "nfl"]) == [lead, peer]
    assert cycle.last_cycle()["state"] == "partial"
    return [lead, peer]


@pytest.mark.parametrize("lead", ["nfl", "nba"])
@pytest.mark.parametrize("count", [3, 0])
def test_one_remaining_send_goes_to_oldest_discovery_once(clk, monkeypatch, lead, count):
    leagues = interrupted(clk, monkeypatch, lead=lead, count=count)
    expected = cycle.order(lead, kalshi.SERIES[lead])[0][0]
    prices = cycle.price_times()
    sent, writes = [], []

    def get(url, params, **kw):
        clk.call()
        sent.append(params.get("series_ticker", "batch"))
        return {"events": []}

    monkeypatch.setattr(net, "get_json", get)
    monkeypatch.setattr(cache, "fetch", lambda *a, **kw: a[-1]())
    monkeypatch.setattr(worker, "_store_offers", lambda *a: writes.append(a) or {"invalid": 0})
    monkeypatch.setattr(worker, "_check_budget", lambda: None)
    start = clk.t
    for age in (16, 10, 5):
        clk.t = start - age
        clk.call()
    clk.t = start
    before = len(clk.sent)
    plan = window.scheduled(leagues, start)
    results = [worker.ingest_league(None, lg, ("kalshi",), prop_plan=plan)["kalshi"] for lg in leagues]
    cycle.finish(start, 20)
    assert sent == [expected] and len(clk.sent) == before + 1
    assert [r["series_checked"] for r in results] == [1, 0]
    assert all(w[-1] is False for w in writes) and cycle.price_times() == prices
    assert window.waiting({}, clk.t) and not cycle.last_cycle()["next_retry"]
    assert pace.status()["props"]["sports"][lead]["series_6h"]["read"] == 1
    # A normal turn consumes the handoff. An old shared read cannot displace
    # another player refresh just because both prices still look recent.
    clk.t += 1200
    next_leagues = cycle.leagues(leagues)
    assert next_leagues == leagues[::-1]
    assert window.scheduled(next_leagues, clk.t)["wanted"]


@pytest.mark.parametrize("ages", [(None, 2921), (2921, 2920), (3020, 3020), (7200, 7200), (-1, -1)])
def test_missing_unrelated_or_expired_stamps_keep_the_shared_batch(clk, monkeypatch, ages):
    leagues = interrupted(clk, monkeypatch, ages=ages)
    assert window.scheduled(leagues, clk.t)["wanted"]


def test_prior_shared_batch_never_spends_a_retry_or_bypasses_a_hold(clk, monkeypatch):
    leagues = interrupted(clk, monkeypatch)
    with monkeypatch.context() as m:
        m.setenv("SPORTS_KALSHI_RESUME_1222", "0")
        assert window.scheduled(leagues, clk.t)["wanted"]
    with pytest.raises(net.HttpError):
        clk.call(429, "630")
    cycle.finish(clk.t - 1, 20)
    due = cycle.last_cycle()["next_retry"]
    assert due >= clk.t + 630 and window.waiting({}, clk.t)
    assert window.scheduled(leagues, clk.t) is None
    clk.t = due
    assert window.scheduled(leagues, clk.t)["recovery_only"]
