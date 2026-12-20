"""svc-1220 (D8): the scheduled Kalshi prop sweep reports per league why series were not read (held by the shared pace
gate, the sweep stopped by a 429 / hold, series never reached). Telemetry only: the same requests, order and gates."""
from types import SimpleNamespace

from sports import cache, kalshi, net, worker
from sports.tests.test_kalshi_cycle_1213 import clock  # noqa: F401 - shared fixture
from sports.tests.test_kalshi_pace_1213 import clock as pace_clock  # noqa: F401 - the fixture's dependency


def _run(clock, monkeypatch, events):
    saved = []
    monkeypatch.setattr(worker, "_check_budget", lambda: None)
    monkeypatch.setattr(worker, "build_resolver", lambda *a: None)
    monkeypatch.setattr(worker, "time", SimpleNamespace(time=lambda: clock.t))
    monkeypatch.setattr(cache, "fetch", lambda *a, **kw: a[-1]())
    monkeypatch.setattr(worker, "_store_offers", lambda *a: saved.append(a) or {})
    monkeypatch.setattr(kalshi, "_events", events)
    return worker.ingest_league(None, "nba", ("kalshi",)), saved


def test_a_429_reports_where_the_sweep_stopped(clock, monkeypatch):
    fetched = []

    def events(series):
        fetched.append(series)
        if len(fetched) > 1:
            clock.call(429)
        return [{"series_ticker": series, "markets": []}]
    out, _ = _run(clock, monkeypatch, events)
    assert fetched[:2] == ["KXNBAPTS", "KXNBAREB"] and len(fetched) == 2            # requests unchanged
    assert out["kalshi"]["series_checked"] == 1
    assert out["kalshi"]["series_skipped"] == {"held": 0, "blocked_at": "KXNBAREB", "not_reached": 8}


def test_a_held_series_is_counted_and_not_recorded_as_an_attempt(clock, monkeypatch):
    fetched = []

    def events(series):
        fetched.append(series)
        raise net.HttpError(None, "https://api.elections.kalshi.com/x", not_before=clock.t + 60, held=True)
    out, _ = _run(clock, monkeypatch, events)
    assert len(fetched) == 1                                                     # the hold stops the sweep as before
    assert out["kalshi"]["series_skipped"] == {"held": 1, "blocked_at": fetched[0], "not_reached": 9}
    assert out["kalshi"]["series_checked"] == 0


def test_a_full_sweep_reports_nothing_skipped(clock, monkeypatch):
    out, _ = _run(clock, monkeypatch, lambda s: [{"series_ticker": s, "markets": []}])
    assert out["kalshi"]["series_checked"] == 10
    assert out["kalshi"]["series_skipped"] == {"held": 0, "blocked_at": None, "not_reached": 0}
