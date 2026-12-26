"""Owner diagnostics distinguish withdrawals from an empty slate or a missed recheck."""
import pytest

import site_watch as sw


NOW = 1798278519.


def seen(row, mem=None):
    r = dict(id="epick", enabled=True, state="backoff")
    r.update(row)
    return sw.read_apps([r], mem if mem is not None else {}, NOW, 2)["app_" + r["id"]]


def test_monitor_reports_a_withdrawn_board_during_boot_and_clears_stale_time():
    mem = {"site": {"app_epick": NOW - 1}}
    s = seen({"withdrawn": True, "withdrawn_retry_at": NOW + sw.DAY}, mem)
    assert s.level == "off" and "410" in s.note
    assert "app_epick" not in mem["site"]
    assert seen({"last_status": 410}).level == "off"
    assert "withdrew" in sw.off_text("app_epick")
    assert seen({"state": "ok", "last_ok": NOW}, mem).level == "good"


@pytest.mark.parametrize("late,level", [(0, "off"), (46 * 60, "look"), (4 * 3600, "wrong")])
def test_monitor_tracks_overdue_rechecks(late, level):
    row = {"withdrawn": True, "withdrawn_retry_at": NOW - late, "state": "failing"}
    assert seen(row).level == level


def test_other_failures_and_disabled_sources_keep_their_meaning():
    assert seen({"last_status": 403}).level == "refused"
    assert seen({"last_status": 503}).level == "unknown"
    assert seen({"last_status": 410, "id": "dabble"}).level == "unknown"
    assert seen({"withdrawn": True, "enabled": False}) == sw.SWITCHED_OFF
    assert seen({"withdrawn": "false"}).level == "unknown"
