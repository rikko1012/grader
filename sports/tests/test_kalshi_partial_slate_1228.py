"""One new series must not stand in for an entire league during a rate-limited run."""
import pytest

from sports import cache, kalshi, kalshi_cycle as cycle, kalshi_pace as pace, kalshi_window as window, net, worker
from sports.tests.test_kalshi_discovery_slot_1226 import partial
from sports.tests.test_kalshi_player_window_1221 import clk, pace_clock  # noqa: F401


def patchy(clk, monkeypatch, lead, count, *, due=26400, **kw):
    # Reproduce the mixed coverage shape (1/10 or 3/10 refreshed), not real quotes.
    leagues = partial(clk, monkeypatch, lead, oldest=due, **kw)
    keys = list(kalshi.SERIES[lead])
    if count:
        cycle.record(lead, [(k, clk.t - 14900 + i, "ok", 5) for i, k in enumerate(keys[-count: ])])
    return leagues


@pytest.mark.parametrize("lead, n", [("nba", 3), ("nfl", 1)])
@pytest.mark.parametrize("limit", [False, True])
@pytest.mark.parametrize("enabled", [False, True])
def test_partial_series_in_one_normal_window(clk, monkeypatch, lead, n, limit, enabled):
    monkeypatch.setenv("SPORTS_KALSHI_MIXED_SERIES_1228", "1" if enabled else "0")
    leagues = patchy(clk, monkeypatch, lead, n)
    assert cycle.leagues(leagues) == leagues
    keys = list(kalshi.SERIES[lead])
    price_times = cycle.price_times()
    sent, wrote = [], []
    before = len(clk.sent)

    def get(url, params, **kw):
        # The other league can consult the already-held gate. Count only
        # actual transport calls, never a rejected local admission.
        n = len(clk.sent)
        try:
            clk.call(429 if limit and sent else 200)
        finally:
            if len(clk.sent) > n:
                sent.append(params.get("series_ticker", "batch"))
        return {"events": []}

    monkeypatch.setattr(net, "get_json", get)
    monkeypatch.setattr(cache, "fetch", lambda *a, **kw: a[-1]())
    monkeypatch.setattr(worker, "_store_offers", lambda *a: wrote.append(a) or {"invalid": 0})
    monkeypatch.setattr(worker, "_check_budget", lambda: None)
    start = clk.t
    plan = window.scheduled(leagues, start)
    results = [worker.ingest_league(None, lg, ("kalshi",), prop_plan=plan)["kalshi"] for lg in leagues]
    cycle.finish(start, 20)
    assert sent[0] == (keys[0] if enabled else "batch")
    assert len(clk.sent) - before == len(sent) == len(set(sent)) == (2 if limit else 20)
    assert cycle.price_times() == price_times
    if enabled:
        assert not cycle.last_cycle()["next_retry"]
    assert [r["series_checked"] for r in results] == ([int(enabled), 0] if limit else [9 + int(enabled), 10])
    if limit:
        assert window.waiting({}, clk.t) and all(not w[-1] for w in wrote)
        assert pace.status()["props"]["sports"][lead]["series_6h"]["read"] == n + int(enabled)


@pytest.mark.parametrize("kw", [
    {"due": 19000}, {"due": 21600}, {"second": None}, {"first": None},
    {"first": 6000}, {"second": 7200}, {"first": -1},
])
def test_preserve_the_known_player_window_without_two_new_prices_or_old_series(clk, monkeypatch, kw):
    leagues = patchy(clk, monkeypatch, "nfl", 1, **kw)
    assert window.scheduled(leagues, clk.t)["wanted"]


def test_mixed_priorities_leave_retries_limits_and_off_switch_intact(clk, monkeypatch):
    leagues = patchy(clk, monkeypatch, "nba", 3)
    with monkeypatch.context() as m:
        m.setenv("SPORTS_KALSHI_MIXED_SERIES_1228", "0")
        assert window.scheduled(leagues, clk.t)["wanted"]
    with pytest.raises(net.HttpError):
        clk.call(429, "620")
    cycle.finish(clk.t - 1, 20)
    due = cycle.last_cycle()["next_retry"]
    assert due >= clk.t + 620 and window.scheduled(leagues, clk.t) is None
    clk.t = due
    assert window.scheduled(leagues, clk.t)["recovery_only"]


def test_first_series_in_fair_order_may_be_recent_despite_a_very_old_rejection(clk, monkeypatch):
    leagues = patchy(clk, monkeypatch, "nfl", 9)
    # The oldest received a limit response. It goes to the back until a sibling succeeds.
    cycle.record("nfl", [(next(iter(kalshi.SERIES["nfl"])), clk.t - 2000, "limited", 0)])
    assert window.scheduled(leagues, clk.t)["wanted"]


@pytest.mark.parametrize("bad_stamp", [None, "future", "unknown", "order"])
def test_bad_or_partial_progress_cannot_remove_the_shared_read(clk, monkeypatch, bad_stamp):
    leagues = patchy(clk, monkeypatch, "nfl", 1)
    original = cycle._read

    def read(sql, fallback):
        if not sql.startswith("SELECT league,series,attempt,complete,state"):
            return original(sql, fallback)
        rows = [row for row in original(sql, fallback) if row[0] == "nfl"]
        if bad_stamp is None:
            return rows[1:]
        lg, key, at, ok, state = rows[0]
        if bad_stamp == "future":
            at = clk.t + 2
        if bad_stamp == "unknown":
            state = "stale"
        if bad_stamp == "order":
            ok = at + 1
        return [(lg, key, at, ok, state)] + rows[1:]

    monkeypatch.setattr(cycle, "_read", read)
    assert window.scheduled(leagues, clk.t)["wanted"]
