"""Reproduce the shared host deferrals with archived offers and an in-memory HTTP sender."""
from types import SimpleNamespace

import pytest

from sports import cache, kalshi_cycle as cycle, kalshi_pace as pace, kalshi_window as window
from sports import expansion_exchanges as prices, expansion_sources, net, service, store, worker
from sports.tests.test_kalshi_player_window_1221 import clk, pace_clock, stub_cache, captures  # noqa: F401


def deferred(clk, credit, age=None):
    if age is None:
        age = 405 if credit else 2100
    clk.t -= age
    cycle.record("nba", [("KXNBAPTS", clk.t - 25000, "ok", 3)])
    cycle.record("nfl", [("KXNFLPASSYDS", clk.t - 31000, "ok", 2)])
    if not credit:
        clk.t -= 500
        with pytest.raises(net.HttpError):
            clk.call(429)
        cycle.finish(clk.t - 1, 20)
        clk.t += 500
    with pytest.raises(net.HttpError):
        clk.call(429)
    cycle.finish(clk.t - 1, 20)
    assert cycle.last_cycle()["state"] == "deferred"
    assert bool(cycle.last_cycle()["next_retry"]) == credit
    clk.t += age


@pytest.mark.parametrize("credit,age", [(True, 405), (False, 2100), (False, 591)])
def test_two_leagues_after_deferred_sweep(clk, monkeypatch, credit, age):
    deferred(clk, credit, age)
    player = captures()[0]
    stub_cache(monkeypatch, player, nfl=True)
    args = SimpleNamespace(sources="kalshi", leagues=["nba", "nfl"], bucket_min=1)
    assert window.scheduled(args.leagues, clk.t)["recovery_only"] is credit
    calls, writes = [], []
    def get(url, params, **kw):
        assert set(params["tickers"].split(",")) == {player["event_ticker"], "KXNFLPASSYDS-26OCT23MINDET"}
        calls.append("batch")
        return {"events": [player]}
    def fetch(name, series, *a, **kw):
        clk.t += 3
        calls.append(series)
        return []
    monkeypatch.setattr(net, "get_json", get)
    monkeypatch.setattr(cache, "fetch", fetch)
    monkeypatch.setattr(worker, "_store_offers", lambda *a: writes.append(a) or {"invalid": 0})
    monkeypatch.setattr(worker.flags, "require", lambda *a: None)
    with store.opened() as con:
        results = worker.cmd_ingest(args, con)
    assert calls[0] == "batch" and len(calls) == (1 if credit else 20)
    assert results["nba"]["result"]["kalshi"]["repriced"] == 7
    assert results["nfl"]["result"]["kalshi"]["repriced"] == 0
    assert writes and all(w[-1] is False for w in writes)
    assert cycle.last_cycle()["state"] == "partial"
    if credit:
        alerts = service.kalshi_alerts({"kalshi_pacing": {"props": cycle.summary()}},
                                       {"ingest-kalshi": {"enabled": True}}, clk.t)
        assert [a["detail"]["last_partial_price_age_s"] for a in alerts] == [0, None]
        assert all(a["detail"]["last_series_ok_age_s"] > 25000 for a in alerts)


def test_hot_slot_still_obeys_holds_and_yields_to_discovery_after_a_fresh_price(clk, monkeypatch):
    # Default hot cadence of 600 s, 9 s in the worker, both series reads >6 h old.
    deferred(clk, False, 591)
    stub_cache(monkeypatch, captures()[0], nfl=True)
    leagues = ["nba", "nfl"]
    assert not window.scheduled(leagues, clk.t - 520)  # 120 s provider hold, only 71 s elapsed
    assert window.scheduled(leagues, clk.t)
    cycle.priced("nfl", clk.t - 30)
    assert not window.scheduled(leagues, clk.t)


def test_no_second_recovery_request_on_denial(clk, monkeypatch):
    deferred(clk, True)
    player = captures()[0]
    stub_cache(monkeypatch, player)
    leagues = ["nba", "nfl"]
    one = window.scheduled(leagues, clk.t)
    assert one["recovery_only"] and one["wanted"] == {player["event_ticker"]: "KXNBAPTS"}
    stub_cache(monkeypatch, player, nfl=True)
    assert not window.scheduled(leagues, clk.t - 60)
    plan = window.scheduled(leagues, clk.t)
    before = cycle._ages()
    monkeypatch.setattr(net, "get_json", lambda *a, **kw: clk.call(429, "527"))
    monkeypatch.setattr(cache, "fetch", lambda *a, **kw: pytest.fail("no discovery on recovery"))
    with store.opened() as con:
        for league in leagues:
            result = worker.ingest_league(con, league, ("kalshi",), prop_plan=plan)["kalshi"]
            assert result["series_checked"] == 0 and result["errors"] and not result["removed"]
    assert cycle._ages() == before and not cycle.price_times()
    assert len(clk.sent) == 2


@pytest.mark.parametrize("tennis_first", [True, False])
def test_tennis_and_prop_jobs_share_the_same_persisted_hold(clk, monkeypatch, tmp_path, tennis_first):
    monkeypatch.setitem(prices.KALSHI_SERIES, "tennis", {"KXATPMATCH": ("atp",), "KXWTAMATCH": ("wta",)})
    monkeypatch.setattr(net, "get_json", lambda url, *a, **kw: clk.call(429, "900", url=url))
    def get(url, params):
        if pace.HOST in url:
            return expansion_sources.get_json("tennis", url, params=params, tries=1)
        return []
    if not tennis_first:
        with pytest.raises(net.HttpError):
            clk.call(429, "900")
        net._HOLD.clear()
    out = prices.collect("tennis", get, tmp_path, {})
    if tennis_first:
        assert out["failures"][0]["series"] == "KXATPMATCH"
        assert out["failures"][0]["status"] == 429 and not out["failures"][0]["held"]
        net._HOLD.clear()
        with pytest.raises(net.HttpError) as exc:
            clk.call()
        assert exc.value.held and exc.value.not_before == clk.t + 900
    else:
        assert not out["errors"] and out["local_wait"]["series"] == "KXATPMATCH"
    assert len(clk.sent) == 1 and out["deferred_series"] == (1 if tennis_first else 2)
