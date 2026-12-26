"""Use the measured local read for open incidents while preserving the original confirmation timer."""
from datetime import datetime, timezone
from types import SimpleNamespace
import sys

import pytest

import publication_watch as pub
import site_watch as watch
from tests.test_member_watch_1226 import NOW, sample, summary


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


def test_active_loss_while_a_scheduled_scan_is_in_flight(monkeypatch):
    monkeypatch.delenv("SPORTS_API_BASE", raising=False)
    monkeypatch.setattr(watch, "_read_checks_doc", lambda *a: {})
    monkeypatch.setitem(sys.modules, "book_providers", SimpleNamespace(health=lambda now: []))
    monkeypatch.setitem(sys.modules, "cs2_line_watch", SimpleNamespace(report=lambda *a: {}))
    for name in ("_site_jobs", "_routes", "_failing", "_audit", "_memory", "_counts", "_people"):
        monkeypatch.setattr(watch, name, lambda *args: None)
    clock = [0]
    monkeypatch.setattr(watch, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    def collect(now):
        doc = summary(sample("soccer"), sport="soccer", at=now)
        clock[0] += 40
        doc["publication"] = {"active": 1117, "since": now+38, "at": now+38}
        return {"soccer": doc}

    monkeypatch.setattr(watch, "_board_totals", collect)
    facts = watch.gather(SimpleNamespace(), NOW)
    assert facts["coverage_read_until"] == NOW+40
    seen = watch._coverage(facts, {}, 600, NOW)["coverage_soccer"]
    assert seen.level == "look" and "1117 unchanged offers" in seen.note and seen.still
    seen = watch._coverage(facts, {}, 600, NOW+100)["coverage_soccer"]
    assert seen.level == "wrong" and "1117 unchanged offers" in seen.note
    facts["coverage"]["soccer"]["publication"]["since"] = NOW+41
    seen = watch._coverage(facts, {}, 600, NOW)["coverage_soccer"]
    assert seen.level == "wrong" and "incomplete" in seen.note


def test_later_observation_does_not_start_or_shortcut_the_recovery_clock():
    mem = {}
    data = dict(publication=dict(closed=[[NOW-60, NOW+1, 6, 0]], at=NOW+2))
    pub.judge("nfl", data, mem, NOW, "good", "", False, 540, read_until=NOW+20)
    assert not mem.get("publication_clear") and not mem.get("coverage_recovered")


def test_major_sports_require_two_different_actual_source_builds_for_recovery():
    mem = {}

    def observe(dt, build):
        snap = dict(publication_watch={"closed": [(NOW-60, NOW-10, 7, 0)]}, built_at=build, at=NOW+dt)
        report = dict(publication=pub.summary(snap))
        pub.judge("nba", report, mem, NOW+dt, "look", "", False, 540)

    observe(0, iso(NOW-5))
    observe(600, iso(NOW-5))
    assert not mem.get("coverage_recovered")
    observe(900, iso(NOW+890))
    assert mem["coverage_recovered"]["coverage_nba"] == [[NOW-60, NOW+900]]


@pytest.mark.parametrize("stamp", ["bad date", "2026-12-26", "2026-12-26T11:00:00", iso(NOW+70)])
def test_invalid_or_future_build_cannot_use_the_local_cache_to_confirm_recovery(stamp):
    snap = dict(publication_watch={"closed": [(NOW-60, NOW-10, 5, 0)]}, built_at=stamp, at=NOW)
    mem = {}
    pub.judge("nba", {"publication": pub.summary(snap)}, mem, NOW, "good", "", False, 540)
    assert not mem.get("publication_clear") and not mem.get("coverage_recovered")
