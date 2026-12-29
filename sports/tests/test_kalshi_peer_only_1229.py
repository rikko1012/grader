"""A one-sided recovery followed immediately by a refused series may swap two existing reads."""
from copy import deepcopy

import pytest

from sports import cache, kalshi, kalshi_cycle as cycle, kalshi_pace as pace, kalshi_window as window, net, store, worker
from sports.tests.test_kalshi_player_window_1221 import captures, clk, pace_clock, stub_cache  # noqa: F401


def prior(clk, monkeypatch, lead="nba", *, old=23676, last_price=23686, peer_price=1542, delay=.71,
          state="limited", missing=False, fresh_one=False):
    # Same relative timing as 07:58:44 UTC. One old series got a refusal in
    # the second that only its peer published a player price, 17s before finish.
    stub_cache(monkeypatch, captures()[0], nfl=True)
    peer = "nfl" if lead == "nba" else "nba"
    now = clk.t
    for lg, age in ((lead, old), (peer, 7880)):
        keys = list(kalshi.SERIES[lg])
        if lg == lead and missing:
            keys = keys[1:]
        cycle.record(lg, [(k, now - age - 9 + i, "ok", 1) for i, k in enumerate(keys)])
        if lg == lead:
            if fresh_one:
                cycle.record(lg, [(keys[1], now - 2000, "ok", 1)])
            cycle.record(lg, [(keys[-1], now - 1542 + delay, state, 0)])
    if last_price is not None:
        cycle.priced(lead, now - last_price)
    if peer_price is not None:
        cycle.priced(peer, now - peer_price)
    clk.t = now - 1525
    cycle.finish(now - 1550, 20, refreshed=True)
    for age in (1030, 760, 417):
        clk.t = now - age
        with pytest.raises(net.HttpError):
            clk.call(429)
    clk.t = now
    assert cycle.last_cycle()["state"] == "partial"
    return [lead, peer]


def play(clk, monkeypatch, leagues, plan, stop=None, pages=1, spacing=0):
    sent, writes = [], []

    def get(url, params, **kw):
        clk.t += spacing
        before = len(clk.sent)
        try:
            clk.call(429 if len(sent) == stop else 200)
        finally:
            if len(clk.sent) != before:
                sent.append((params.get("series_ticker", "batch"), params.get("cursor"), kw.get("tries")))
        if "tickers" in params:
            assert kw["tries"] == 1 and len(params["tickers"].split(",")) <= 20
            return {"events": []}
        page = int(params.get("cursor", 1))
        return {"events": [], "cursor": str(page + 1) if page < pages else ""}

    monkeypatch.setattr(net, "get_json", get)
    monkeypatch.setattr(cache, "fetch", lambda *a, **kw: a[-1]())
    monkeypatch.setattr(worker, "_store_offers", lambda *a: writes.append(a) or {"invalid": 0})
    monkeypatch.setattr(worker, "_check_budget", lambda: None)
    results = [worker.ingest_league(None, lg, ("kalshi",), prop_plan=plan)["kalshi"] for lg in leagues]
    return sent, results, writes


@pytest.mark.parametrize("lead", ["nba", "nfl"])
def test_last_allowed_send_completes_discovery_without_an_extra_request(clk, monkeypatch, lead):
    leagues = prior(clk, monkeypatch, lead)
    assert cycle.leagues(["nba", "nfl"]) == leagues
    first = cycle.order(lead, kalshi.SERIES[lead])[0][0]
    start, prices = clk.t, cycle.price_times()
    for age in (17, 11, 5):
        clk.t = start - age
        clk.call()
    clk.t = start
    before = len(clk.sent)
    sent, results, writes = play(clk, monkeypatch, leagues, window.scheduled(leagues, start))
    cycle.finish(start, 20)
    assert sent == [(first, None, None)] and len(clk.sent) == before + 1
    assert [r["series_checked"] for r in results] == [1, 0]
    assert all(not w[-1] for w in writes)
    assert cycle.price_times() == prices and not cycle.last_cycle()["next_retry"]
    assert pace.status()["props"]["sports"][lead]["series_6h"]["read"] == 1
    assert window.waiting({}, clk.t)
    clk.t += 1200
    assert not window.scheduled(leagues, clk.t).get("first_series")


@pytest.mark.parametrize("stop", [0, 1, 2])
def test_provider_rejection_stops_both_leagues_at_either_position(clk, monkeypatch, stop):
    leagues = prior(clk, monkeypatch)
    expected = cycle.order("nba", kalshi.SERIES["nba"])[0][0]
    sent, results, writes = play(clk, monkeypatch, leagues, window.scheduled(leagues, clk.t), stop)
    assert sent[0][0] == expected and len(sent) == stop + 1
    if stop:
        assert sent[1][0] == "batch"
    assert window.waiting({}, clk.t) and all(not w[-1] for w in writes)
    assert [r["series_checked"] for r in results] == [int(stop > 0), 0]


@pytest.mark.parametrize("change", [
    {"old": 21600}, {"last_price": 7200}, {"peer_price": 1543}, {"last_price": None},
    {"peer_price": None}, {"state": "failed"}, {"missing": True}, {"delay": 1.1},
    {"delay": -.01}, {"fresh_one": True}, {"peer_price": -1}])
def test_incomplete_recent_or_unrelated_data_keeps_the_batch_first(clk, monkeypatch, change):
    leagues = prior(clk, monkeypatch, **change)
    plan = window.scheduled(leagues, clk.t)
    assert plan["wanted"] and not plan.get("first_series")


@pytest.mark.parametrize("pages", [1, 2])
@pytest.mark.parametrize("enabled", [False, True])
def test_exact_same_series_pages_and_retry_limits_on_a_full_sweep(clk, monkeypatch, enabled, pages):
    leagues = prior(clk, monkeypatch)
    monkeypatch.setenv("SPORTS_KALSHI_PEER_FIRST_1229", "1" if enabled else "0")
    plan = window.scheduled(leagues, clk.t)
    keys = [k for lg in leagues for k, _ in cycle.order(lg, kalshi.SERIES[lg])[:9 if lg == leagues[0] else 10]]
    expected = [(k, None if n == 1 else str(n), None) for k in keys for n in range(1, pages + 1)]
    expected.insert(pages if enabled else 0, ("batch", None, 1))
    sent, results, writes = play(clk, monkeypatch, leagues, plan, pages=pages, spacing=16)
    assert sent == expected
    assert [r["series_checked"] for r in results] == [9, 10]
    assert results[0]["series_skipped"]["batch_replaced"] == 1
    assert all(not w[-1] for w in writes)


def test_one_shot_and_retry_after_still_take_precedence(clk, monkeypatch):
    leagues = prior(clk, monkeypatch)
    with pytest.raises(net.HttpError):
        clk.call(429, "960")
    cycle.finish(clk.t - 1, 20)
    due = cycle.last_cycle()["next_retry"]
    assert due >= clk.t + 960 and window.waiting({}, clk.t)
    assert window.scheduled(leagues, clk.t) is None
    clk.t = due
    plan = window.scheduled(leagues, clk.t)
    assert plan["recovery_only"] and not plan.get("first_series")
    sent, results, writes = play(clk, monkeypatch, leagues, plan)
    assert sent == [("batch", None, 1)]
    assert all(not r["series_checked"] for r in results)
    assert all(not w[-1] for w in writes)


def test_held_between_plan_and_first_send_changes_no_cursor_or_price(clk, monkeypatch):
    leagues = prior(clk, monkeypatch)
    plan = window.scheduled(leagues, clk.t)
    assert plan["first_series"][0] == leagues[0]
    with pytest.raises(net.HttpError):
        clk.call(429, "630")
    ages, prices = cycle._ages(), cycle.price_times()
    sent, results, writes = play(clk, monkeypatch, leagues, plan)
    assert not sent and all(not w[-1] for w in writes)
    assert results[0]["series_skipped"]["held"] == 1
    assert cycle._ages() == ages and cycle.price_times() == prices


def test_same_second_joint_quote_is_the_newer_receipt(clk, monkeypatch):
    leagues = prior(clk, monkeypatch)
    plan = window.scheduled(leagues, clk.t)
    later = captures()[0]
    earlier = deepcopy(later)
    earlier["markets"][0]["yes_ask_dollars"] = "0.9100"
    calls = []

    def get(url, params, **kw):
        calls.append(params.get("series_ticker", "batch"))
        if calls[-1] == "KXNBAPTS":
            return {"events": [earlier]}
        if calls[-1] == "batch":
            return {"events": [later]}
        raise net.HttpError(429, url, held=True)

    monkeypatch.setattr(net, "get_json", get)
    monkeypatch.setattr(cache, "fetch", lambda *a, **kw: a[-1]())
    monkeypatch.setattr(worker, "_check_budget", lambda: None)
    with store.opened() as con:
        out = worker.ingest_league(con, "nba", ("kalshi",), prop_plan=plan)["kalshi"]
        rows = list(store.offers(con, league="nba", platform="kalshi"))
    assert calls[:2] == ["KXNBAPTS", "batch"]
    assert out["repriced"] == 7 and out["series_checked"] == 1 and not out["removed"]
    assert out["inserted"] >= 7 and out["window"]["revision"] >= 1
    assert len(rows) == 7
    quotes = {o.offer_id: o.sides[0].ask for _, o in rows}
    assert quotes == {"kalshi:" + m["ticker"]: float(m["yes_ask_dollars"]) for m in later["markets"]}
    assert cycle.price_times()["nba"] == clk.t
