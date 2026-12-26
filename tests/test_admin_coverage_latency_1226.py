"""Bound owner diagnostics without touching providers or the live SQLite stores."""
from types import SimpleNamespace
import sys
import threading
import time

import pytest
import admin_coverage as ac

NOW = 1_798_317_000.0


@pytest.mark.parametrize("configured,breaker,want", [(True, True, "failing"), (True, False, "ok"), (False, False, "off")])
def test_hltv_coverage_never_opens_the_full_stored_copy(configured, breaker, want, monkeypatch):
    def expensive():
        pytest.fail("status opens SQLite and aggregates all cached blobs")

    fake = SimpleNamespace(status=expensive, public_status=lambda: {"configured": configured, "breaker_on": breaker},
                           _STATE={"last_error_at": NOW - 32, "last_error": "redacted"},
                           hltv_store=SimpleNamespace(STATS={"writes": 2, "hits": 1}))
    monkeypatch.setitem(sys.modules, "hltv", fake)
    r = ac._hltv(NOW)
    assert r["state"] == want and r["last_good"] is None and "redacted" not in str(r)
    assert "32s" in r["detail"] and "stored copy: yes" not in r["detail"]


def test_thunderpick_one_stalled_read_does_not_block_or_start_more_readers(monkeypatch):
    started, unlock, ended = threading.Event(), threading.Event(), threading.Event()
    calls = []

    def state(now):
        calls.append(now)
        started.set()
        unlock.wait(1.0)
        ended.set()
        return "ok"

    monkeypatch.setitem(sys.modules, "thunderpick", SimpleNamespace(
        enabled=lambda: True, POLLER=SimpleNamespace(state=state)))
    monkeypatch.setattr(ac, "_STATUS_WAIT", .025, raising=False)
    before = time.monotonic()
    try:
        first = ac._thunderpick(NOW)
        assert first["state"] == "unknown" and first["last_good"] is None
        assert started.wait(.3)
        assert ac._thunderpick(NOW)["state"] == "unknown"
        assert len(calls) == 1 and time.monotonic() - before < .7
    finally:
        unlock.set()
        assert ended.wait(1)
    stop = time.monotonic() + 1
    while time.monotonic() < stop:
        if ac._thunderpick(NOW + 1)["state"] == "ok":
            break
        time.sleep(.01)
    assert calls == [NOW, NOW + 1]


@pytest.mark.parametrize("status,want", [("not_configured", "off"), ("auth_failed", "failing"),
                                          ("rate_limited", "backoff"), ("starting", "starting")])
def test_owner_preserves_explicit_source_status(status, want, monkeypatch):
    monkeypatch.setitem(sys.modules, "thunderpick", SimpleNamespace(
        enabled=lambda: status != "not_configured", POLLER=SimpleNamespace(state=lambda ts: status)))
    assert ac._thunderpick(NOW)["state"] == want


def test_thunderpick_recovers_after_thread_start_failure(monkeypatch):
    monkeypatch.setitem(sys.modules, "thunderpick", SimpleNamespace(
        enabled=lambda: True, POLLER=SimpleNamespace(state=lambda ts: "ok")))

    def no_thread(*args):
        raise RuntimeError("private message")

    rows = []
    with monkeypatch.context() as mp:
        mp.setattr(threading.Thread, "start", no_thread)
        ac._safe(rows, "CS2", "Thunderpick", lambda: ac._thunderpick(NOW))
    assert rows[0]["state"] == "unknown" and "private message" not in str(rows)
    assert ac._thunderpick(NOW + 1)["state"] == "ok"


def test_only_numeric_timing_survives_slow_section_errors(monkeypatch):
    clock = iter([100., 118.4])
    monkeypatch.setattr(ac, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    rows = []
    ac._safe(rows, "CS2", "label", lambda: (_ for _ in ()).throw(ValueError("redacted")))
    assert rows[0]["read_ms"] == 18400 and rows[0]["state"] == "unknown" and "redacted" not in str(rows)


def test_board_updated_mid_diagnostic_uses_its_observation_clock(monkeypatch):
    clock = [NOW]
    monkeypatch.setattr(ac, "time", SimpleNamespace(time=lambda: clock[0], monotonic=lambda: clock[0]))

    def stall(now):
        clock[0] += 18
        return []

    monkeypatch.setattr(ac, "_hltv", stall)
    for key in ("_cs2", "_lol", "_moneyline", "_alerts", "_extra", "_thunderpick"):
        monkeypatch.setattr(ac, key, lambda *args: [])
    monkeypatch.setattr(ac, "_sports", lambda srv, lg, now: ac.freshness_row(lg, NOW-12, NOW-5, NOW+15, now))
    monkeypatch.setitem(sys.modules, "supplemental_quotes", SimpleNamespace(health=lambda now: {}))
    report = ac.build(None)
    assert report["at"] == ac._iso(NOW) and report["build_ms"] == 18000
    rows = report["rows"]
    assert len(rows) == 2 and all(row["page_age_s"] == 3 and row["state"] == "ok" for row in rows)
