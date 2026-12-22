"""Offline contention and recovery tests for NBA and NFL reads."""
import pytest

from sports import kalshi_cycle as cycle, kalshi_window as window, net, store, worker, cache
from sports.tests.test_kalshi_deferred_1221 import deferred
from sports.tests.test_kalshi_player_window_1221 import clk, pace_clock, captures, stub_cache  # noqa: F401


def test_rotation_resumes_missed_series_after_real_progress(clk, monkeypatch):
    mapping = dict.fromkeys(["KXNBAPTS", "KXNBAREB", "KXNBAAST", "KXNBA3PT"])
    cycle.record("nba", [("KXNBAPTS", clk.t - 100, "ok", 2),
                         ("KXNBAREB", clk.t - 4000, "ok", 5),
                         ("KXNBAREB", clk.t - 50, "limited", 0)])
    def keys():
        return [k for k, _ in cycle.order("nba", mapping)]
    assert keys()[-1] == "KXNBAREB"
    cycle.record("nba", [("KXNBAAST", clk.t - 40, "ok", 0)])
    assert keys() == ["KXNBA3PT", "KXNBAREB", "KXNBAPTS", "KXNBAAST"]
    monkeypatch.setenv("SPORTS_KALSHI_RESUME_1222", "0")
    assert keys() == ["KXNBA3PT", "KXNBAPTS", "KXNBAREB", "KXNBAAST"]
    monkeypatch.delenv("SPORTS_KALSHI_RESUME_1222")
    cycle.record("nba", [("KXNBAREB", clk.t - 10, "limited", 0)])
    assert keys()[-1] == "KXNBAREB"


def test_third_limit_protects_next_sweep_and_observes_provider_delay(clk):
    for _ in range(3):
        with pytest.raises(net.HttpError):
            clk.call(429)
        clk.t += 245
    clk.t += 500
    for _ in range(4):
        clk.call()
    assert window.waiting({}, clk.t)
    with pytest.raises(net.HttpError) as blocked:
        clk.call()
    assert blocked.value.held and len(clk.sent) == 7
    clk.t += 61
    with pytest.raises(net.HttpError):
        clk.call(429, "2400")
    clk.t += 1850
    assert window.waiting({}, clk.t)
    with pytest.raises(net.HttpError) as blocked:
        clk.call()
    assert blocked.value.held and len(clk.sent) == 8


def test_late_retry_uses_one_batch_without_advancing_cursors(clk, monkeypatch):
    from types import SimpleNamespace
    deferred(clk, True, age=2300)
    player = captures()[0]
    stub_cache(monkeypatch, player, nfl=True)
    leagues = ["nba", "nfl"]
    monkeypatch.setenv("SPORTS_KALSHI_RESUME_1222", "0")
    assert not window.scheduled(leagues, clk.t)["recovery_only"]
    monkeypatch.delenv("SPORTS_KALSHI_RESUME_1222")
    assert window.scheduled(leagues, clk.t)["recovery_only"]
    assert not window.scheduled(leagues, clk.t + 1400)["recovery_only"]
    before = cycle._ages()
    calls = []
    def get(url, params, **kwargs):
        calls.append(params["tickers"])
        return {"events": [player]}
    monkeypatch.setattr(net, "get_json", get)
    monkeypatch.setattr(cache, "fetch", lambda *a, **kw: pytest.fail("extra discovery"))
    monkeypatch.setattr(worker.flags, "require", lambda *a: None)
    with store.opened() as con:
        results = worker.cmd_ingest(SimpleNamespace(sources="kalshi", leagues=leagues, bucket_min=1), con)
    assert len(calls) == 1 and cycle._ages() == before
    assert results["nba"]["result"]["kalshi"]["repriced"] == 7
    assert cycle.last_cycle()["state"] == "partial"


def test_old_discovery_with_recent_nfl_price_leaves_nba_first(clk, monkeypatch):
    cycle.record("nba", [("KXNBAPTS", clk.t - 74000, "ok", 5),
                         ("KXNBAREB", clk.t - 2600, "limited", 0)])
    cycle.record("nfl", [("KXNFLPASSYDS", clk.t - 31000, "ok", 5),
                         ("KXNFLPASSATT", clk.t - 4100, "limited", 0)])
    before = cycle._ages()
    assert cycle.leagues(["nba", "nfl"]) == ["nfl", "nba"]
    cycle.priced("nfl", clk.t - 2800)
    assert cycle.leagues(["nba", "nfl"]) == ["nba", "nfl"]
    assert cycle._ages() == before and not clk.sent
    monkeypatch.setenv("SPORTS_KALSHI_RESUME_1222", "0")
    assert cycle.leagues(["nba", "nfl"]) == ["nfl", "nba"]
