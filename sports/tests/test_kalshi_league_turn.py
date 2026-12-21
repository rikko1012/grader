"""A throttle on the other league's first series must not send it to the back again."""
from types import SimpleNamespace

import pytest

from sports import cache, kalshi, kalshi_cycle as cycle, net, worker
from sports.tests.test_kalshi_cycle_1213 import clock  # noqa: F401
from sports.tests.test_kalshi_pace_1213 import clock as pace_clock  # noqa: F401


@pytest.mark.parametrize("first,other", [("nba", "nfl"), ("nfl", "nba")])
def test_first_real_rejection_still_gets_next_normal_turn(clock, monkeypatch, first, other):
    """Model a provider admitting ten series per pass, refusing number eleven."""
    monkeypatch.setattr(worker, "_check_budget", lambda: None)
    monkeypatch.setattr(worker, "build_resolver", lambda *args: None)
    monkeypatch.setattr(worker, "time", SimpleNamespace(time=lambda: clock.t))
    monkeypatch.setattr(cache, "fetch", lambda *args, **kw: args[-1]())
    monkeypatch.setattr(worker, "_store_offers", lambda *args: {})
    calls = []

    def events(series):
        calls.append(series)
        clock.t += .1
        clock.call(429 if len(calls) == 11 else 200)
        return [{"series_ticker": series, "markets": []}]

    monkeypatch.setattr(kalshi, "_events", events)
    starts = []
    for i in range(4):
        calls.clear()
        started = clock.t
        lead, tail = cycle.leagues([first, other])
        starts.append(lead)
        a = worker.ingest_league(None, lead, ("kalshi",))["kalshi"]
        b = worker.ingest_league(None, tail, ("kalshi",))["kalshi"]
        assert (a["series_checked"], b["series_checked"]) == (10, 0)
        assert b["series_skipped"] == {"held": 0, "blocked_at": calls[-1], "not_reached": 9}
        cycle.finish(started, 20)
        assert cycle.last_cycle()["state"] == "partial"
        assert cycle.last_cycle()["next_retry"] == 0
        assert cycle.recovery(clock.t, started, 3600) == (3600, False)
        assert len(clock.sent) == (i + 1) * 11
        # The literal rejected series still rotates behind its nine peers.
        assert cycle.order(tail, kalshi.SERIES[tail])[-1][0] == calls[-1]
        clock.t += 3600
    assert starts == [first, other, first, other]


def test_empty_and_partly_successful_tail_do_not_bring_extra_retries(clock):
    cycle.record("nba", [("KXNBAPTS", 9980., "ok", 4)])
    cycle.record("nfl", [("KXNFLPASSYDS", 9984., "ok", 3), ("KXNFLPASSATT", 9988., "limited", 0)])
    cycle.finish(9978., 20)
    assert cycle.leagues(["nfl", "nba"]) == ["nba", "nfl"]
    assert cycle.recovery(clock.t, 9978., 3600.) == (3600., False)
    # A whole pass was blocked. Keep the existing order and a single early retry.
    clock.t += 3600
    cycle.record("nba", [("KXNBAREB", clock.t - 1, "limited", 0)])
    cycle.finish(clock.t - 3, 20)
    assert cycle.leagues(["nba", "nfl"]) == ["nfl", "nba"]
    assert cycle.recovery(clock.t, clock.t - 3, 3600.) == (360., True)


def test_no_change_to_failed_attempts_or_disabled_operation(clock, monkeypatch):
    cycle.record("nba", [("KXNBAPTS", 9980., "ok", 2)])
    cycle.record("nfl", [("KXNFLPASSYDS", 9988., "failed", 0)])
    cycle.finish(9978., 20)
    assert cycle.leagues(["nfl", "nba"]) == ["nba", "nfl"]
    assert cycle.leagues(["nfl"]) == ["nfl"]
    monkeypatch.setenv("SPORTS_KALSHI_RECOVERY", "0")
    assert cycle.leagues(["nfl", "nba"]) == ["nfl", "nba"]


def test_incremental_retry_does_not_promote_an_old_rejection(clock):
    cycle.record("nba", [("KXNBAPTS", 9980., "ok", 2)])
    cycle.record("nfl", [("KXNFLPASSYDS", 9988., "limited", 0)])
    # A wholly blocked pass gets a separate retry. That incremental refresh
    # does not advance a series and cannot revive the previous limit.
    with pytest.raises(net.HttpError) as err:
        clock.call(429)
    assert err.value.status == 429
    cycle.finish(clock.t - 1, 20)
    assert cycle.last_cycle()["state"] == "deferred"
    clock.t += 360
    cycle.finish(clock.t - 1, 20, refreshed=True)
    assert cycle.last_cycle()["state"] == "partial"
    assert cycle.leagues(["nfl", "nba"]) == ["nba", "nfl"]
