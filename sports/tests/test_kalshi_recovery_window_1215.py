"""Recovery may use cached event identity only. It cannot invent current prices."""

from types import SimpleNamespace

import pytest

from sports import cache, kalshi, kalshi_cycle, kalshi_pace, net, scheduler, worker
from sports.tests.test_kalshi_pace_1213 import clock as pace_clock  # noqa: F401 - pytest fixture


@pytest.fixture
def clk(request, monkeypatch):
    source = request.getfixturevalue("pace_clock")
    monkeypatch.setenv("SPORTS_KALSHI_RECOVERY", "1")
    monkeypatch.setenv("SPORTS_KALSHI_WINDOW_1215", "1")
    monkeypatch.setattr(kalshi_cycle, "time", kalshi_pace.time)
    return source


def test_due_waits_out_shared_backoff_without_consuming_the_recovery(clk, monkeypatch, tmp_path):
    monkeypatch.setenv("SPORTS_API", "1")
    key = "ingest-kalshi"
    job = {
        "argv": ["python"],
        "every_s": 3600,
        "timeout_s": 10,
        "flag": "SPORTS_API",
        "cap_mb": 55,
        "cls": "heavy",
        "prio": 3,
        "first_s": 1,
    }
    sch = scheduler.Scheduler(
        jobs={key: dict(job), "others": dict(job)}, now=lambda: clk.t, budget=400, snap_root=tmp_path
    )
    clk.t += 2
    with pytest.raises(net.HttpError):
        clk.call(429, "743")
    first = scheduler.JOBS[key]["next_start"]
    assert sch.due() == ["others"]
    assert scheduler.JOBS[key]["next_start"] == first
    assert scheduler.JOBS[key]["hold_until"] >= clk.t + 743
    assert scheduler.JOBS[key]["starts"] == 0
    clk.t += 500
    assert key not in sch.due()
    clk.t += 245
    assert key in sch.due()
    assert len(clk.sent) == 1
    assert not scheduler.JOBS[key].get("hold_until")


def _event(series, day="26DEC15"):
    eid = series + "-" + day + "LACCHI"
    return {
        "event_ticker": eid,
        "series_ticker": series,
        "markets": [{"event_ticker": eid, "ticker": eid + "-CHI12-5", "yes_bid_dollars": "0.12"}],
    }


def _fake(clk, monkeypatch):
    clk.t = 1797337642
    observed, calls, writes = [], [], []
    monkeypatch.setattr(worker, "time", kalshi_pace.time)
    monkeypatch.setattr(worker, "build_resolver", lambda *a: None)
    monkeypatch.setattr(worker, "_store_offers", lambda *a: writes.append(a) or {"invalid": 0})
    monkeypatch.setattr(worker, "now_utc", lambda: "2026-12-15T12:45:00Z")
    monkeypatch.setattr(
        kalshi_cycle,
        "last_cycle",
        lambda: {"state": "deferred", "next_retry": clk.t - 5, "checked_at": clk.t - 405},
    )
    monkeypatch.setattr(
        cache, "get", lambda bucket, s, age: [_event(s)] if s in ("KXNBAPTS", "KXNBAAST") else []
    )
    monkeypatch.setattr(kalshi, "_events", lambda s: pytest.fail("full discovery on the extra recovery"))

    def read(url, params, **kwargs):
        calls.append((url, params, kwargs))
        fresh = [_event(s) for s in ("KXNBAAST", "KXNBAPTS")]
        for ev in fresh:
            ev["markets"][0]["yes_bid_dollars"] = "0.48"
        return {"events": fresh, "cursor": ""}

    def parse(events, lg, at, market, resolver):
        for e in events:
            observed.append((market, e["markets"][0]["yes_bid_dollars"], at))
        return SimpleNamespace(
            records=[
                SimpleNamespace(availability="open", sides=[SimpleNamespace(offered=True)]) for _ in events
            ],
            quarantine=[],
        )

    monkeypatch.setattr(net, "get_json", read)
    monkeypatch.setattr(worker.adapters, "kalshi_offers", parse)
    return calls, observed, writes


def test_known_events_get_one_real_read_no_cache_quotes_no_withdrawal(clk, monkeypatch):
    calls, prices, saved = _fake(clk, monkeypatch)
    data = worker.ingest_league(None, "nba", ("kalshi",))["kalshi"]
    assert len(calls) == len(saved) == 1 and not saved[0][-1]
    assert calls[0][0] == kalshi.API + "/events" and calls[0][2]["tries"] == 1
    assert set(calls[0][1]["tickers"].split(",")) == {
        _event(s)["event_ticker"] for s in ("KXNBAPTS", "KXNBAAST")
    }
    assert sorted(prices) == [(m, "0.48", "2026-12-15T12:45:00Z") for m in ("assists", "points")]
    assert data["series_checked"] == 0 and data["series_total"] == 10 and data["repriced"] == 2
    assert kalshi_cycle._ages() == {}


@pytest.mark.parametrize("case", ["unknown", "series", "market", "duplicate", "cursor", "throttle", "empty"])
def test_refuse_cross_series_or_failed_batches(clk, monkeypatch, case):
    _, prices, saved = _fake(clk, monkeypatch)

    def read(*_, **kw):
        ev = _event("KXNBAPTS")
        if case == "unknown":
            ev = _event("KXNBAPTS", "26DEC16")
        if case == "series":
            ev["series_ticker"] = "KXNBAAST"
        if case == "market":
            ev["markets"][0]["event_ticker"] = "KXNBAAST-26DEC15LACCHI"
        if case == "throttle":
            raise net.HttpError(429, "", held=True, not_before=clk.t + 60)
        return {
            "events": [] if case == "empty" else [ev, ev] if case == "duplicate" else [ev],
            "cursor": "more" if case == "cursor" else "",
        }

    monkeypatch.setattr(net, "get_json", read)
    out = worker.ingest_league(None, "nba", ("kalshi",))["kalshi"]
    assert not prices and not any(args[-1] or args[3].records for args in saved)
    assert not out.get("repriced") and not out["series_checked"]


def test_normal_hourly_discovery_and_rollback_are_unchanged(clk, monkeypatch):
    calls, _, saved = _fake(clk, monkeypatch)
    scanned = []
    monkeypatch.setattr(kalshi, "_events", lambda s: scanned.append(s) or [])
    monkeypatch.setattr(cache, "fetch", lambda *a, **kw: a[-1]())
    monkeypatch.setenv("SPORTS_KALSHI_WINDOW_1215", "0")
    assert worker.ingest_league(None, "nba", ("kalshi",))["kalshi"]["series_checked"] == 10
    monkeypatch.setenv("SPORTS_KALSHI_WINDOW_1215", "1")
    monkeypatch.setattr(kalshi_cycle, "last_cycle", lambda: {"state": "complete", "next_retry": 0})
    assert worker.ingest_league(None, "nba", ("kalshi",))["kalshi"]["series_checked"] == 10
    assert len(scanned) == 20 and not calls and all(row[-1] for row in saved)


def test_true_archived_provider_shape_writes_fresh_usable_rows_to_private_store(clk, monkeypatch):
    from datetime import datetime

    from sports import kalshi_window, store
    from sports.tests import helpers as h
    from sports.tests.conftest import fixture

    doc = fixture("kalshi_nbapts.json")
    # The saved fixture deliberately includes a foreign eighth market.
    # Verify it blocks the incremental write, then exercise the seven valid rows.
    event = doc["events"][0]
    mixed = list(event["markets"])
    clk.t = datetime.fromisoformat("2026-10-23T12:00:00+00:00").timestamp()
    monkeypatch.setattr(worker, "time", kalshi_pace.time)
    monkeypatch.setattr(worker, "now_utc", lambda: h.T0)
    monkeypatch.setattr(worker, "build_resolver", lambda *a: h.resolver())
    monkeypatch.setattr(cache, "get", lambda b, s, a: doc["events"] if s == "KXNBAPTS" else None)
    monkeypatch.setattr(
        kalshi_cycle,
        "last_cycle",
        lambda: {"state": "deferred", "next_retry": clk.t - 4, "checked_at": clk.t - 375},
    )
    monkeypatch.setattr(net, "get_json", lambda *a, **kw: doc)
    with store.opened() as con:
        held = worker.ingest_league(con, "nba", ("kalshi",))["kalshi"]
        assert held.get("errors") and not held["inserted"] and not held["removed"]
        event["markets"] = [m for m in mixed if m["event_ticker"] == event["event_ticker"]]
        assert len(event["markets"]) == 7
        result = worker.ingest_league(con, "nba", ("kalshi",))["kalshi"]
        assert result["repriced"] > 0 and result["inserted"] > 0 and result["removed"] == 0, result
        assert result["series_checked"] == 0 and not kalshi_cycle._ages()
        assert not kalshi_window.targets("nba", clk.t + 5000)


def test_only_real_partial_prices_record_partial_progress(clk):
    kalshi_cycle.finish(clk.t - 1, 20, refreshed=True)
    assert kalshi_cycle.last_cycle()["state"] == "partial"
    assert kalshi_cycle.summary()["sports"] == {}
    assert kalshi_cycle.recovery(clk.t, clk.t - 1, 3600) == (3600, False)


def test_stale_foreign_corrupt_cached_id_and_no_outright_request_on_unknown(clk, monkeypatch):
    from sports import kalshi_window

    clk.t = 1797337642.0
    monkeypatch.setattr(
        kalshi_cycle,
        "last_cycle",
        lambda: {"state": "deferred", "next_retry": clk.t - 1, "checked_at": clk.t - 361},
    )
    monkeypatch.setattr(
        cache,
        "get",
        lambda *args: [
            None,
            {"event_ticker": []},
            _event("KXNBAPTS", "26OCT01"),
            _event("KXNFLPASSYDS"),
            _event("KXNBAPTS", "26DEC15,OTHER"),
        ],
    )
    assert kalshi_window.targets("nba", clk.t) == {}
    assert kalshi_window.targets("wnba", clk.t) == {}


def test_busy_recovery_budget_releases_once_and_cannot_shortcut_provider_hold(clk):
    from sports import kalshi_window

    with pytest.raises(net.HttpError):
        clk.call(429)
    clk.t += 61
    with pytest.raises(net.HttpError):
        clk.call(429)
    clk.t += 121
    for _ in range(4):
        clk.call()
    sent = len(clk.sent)
    job = {}
    assert kalshi_window.waiting(job, clk.t)
    expires = job["hold_until"]
    assert 0 < expires - clk.t <= 60
    from contextlib import closing

    with closing(kalshi_pace._open()) as c, c:
        c.execute("UPDATE holds SET until=?", (expires + 120,))
    assert kalshi_window.waiting(job, expires + 1)
    assert not kalshi_window.waiting(job, expires + 121)
    assert len(clk.sent) == sent


def test_discovery_never_assigns_another_games_quote_or_uses_its_price():
    from sports import adapters, config
    from sports.tests import helpers as h
    from sports.tests.conftest import fixture

    events = fixture("kalshi_nbapts.json")["events"]
    foreign = events[0]["markets"][-1]
    assert foreign["event_ticker"] != events[0]["event_ticker"]
    foreign["yes_bid_dollars"] = "0.47"
    foreign["yes_ask_dollars"] = "0.49"
    assert all(q["id"] != "kalshi:" + foreign["ticker"] for q in kalshi.parse(events, "nba", "points"))
    batch = adapters.kalshi_offers(events, config.league("nba"), h.T0, "points", h.resolver())
    assert len(batch.records) == 7 and len(batch.quarantine) == 1
    assert batch.quarantine[0]["reason"] == "event_ticker_mismatch"
