"""speed-storage-1217: the soccer / tennis write stops and the ops runway alerts."""
import sys
from collections import namedtuple
from pathlib import Path

import pytest

from forecast_feedback import storage_runway as sr
from sports import expansion_forecasts as fc
from sports import pregame_calibration as pg
from sports import service, storage_room

MIB = 1024**2
USAGE = namedtuple("usage", "total used free")


@pytest.fixture
def old_limits(monkeypatch):
    monkeypatch.setattr(fc, "HARD_BYTES", fc.HARD_BYTES)
    monkeypatch.setattr(pg, "CAP", pg.CAP)


def disk(monkeypatch, free_gb):
    monkeypatch.setattr(storage_room.shutil, "disk_usage", lambda p: USAGE(100 * 1024**3, 0, int(free_gb * 1024**3)))


def test_write_stop_is_raised_only_with_room_and_the_switch_on(old_limits, monkeypatch, tmp_path):
    target = fc.MAX_BYTES
    disk(monkeypatch, 9)
    assert storage_room.apply(tmp_path) is False and fc.HARD_BYTES == 256 * MIB
    disk(monkeypatch, 50)
    monkeypatch.setenv("SPORTS_EXPANSION_ROOM", "0")
    assert storage_room.apply(tmp_path) is False and fc.HARD_BYTES == 256 * MIB and storage_room.pg04_cap(tmp_path) == 96 * MIB
    monkeypatch.delenv("SPORTS_EXPANSION_ROOM")
    assert storage_room.apply(tmp_path) and fc.HARD_BYTES == 512 * MIB and pg.CAP == 512 * MIB == storage_room.pg04_cap(tmp_path)
    assert fc.MAX_BYTES == target == 128 * MIB                                    # cleanup starts where it did
    from sports import expansion_archive as xa
    for mb, full in ((300, False), (512, True)):
        monkeypatch.setattr(xa, "live_bytes", lambda p: mb * MIB)
        assert fc.storage("soccer")["full"] is full


def test_the_learning_job_applies_it_before_the_cycle(old_limits, monkeypatch, tmp_path):
    from sports import expansion_learning as learn
    disk(monkeypatch, 50)
    seen = []
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(learn.boards, "enabled", lambda s: True)
    monkeypatch.setattr(learn, "cycle", lambda s: seen.append(fc.HARD_BYTES) or {})
    monkeypatch.setattr(sys, "argv", ["x", "tennis"])
    learn.main()
    assert seen == [512 * MIB]


def ops_row(data=50000.0, forecasts=173.4):
    return {"feeds": {"data_mb": {"model": data}, "store_cap": {"cap_mb": 68000.0, "free_floor_mb": 5000.0},
                      "disk": {"total_mb": 105583, "used_mb": 50106}},
            "expansion_storage": {"soccer": {"enabled": True, "other_mb": {"opportunity-1214.db": 11.5, "markets.db": 3.8},
                                             "side_stores": {"forecasts": {"live_mb": forecasts, "cap_mb": 128, "hard_mb": 256}}}},
            "new_sports_shadow": {"workload": {"bytes": 15 * MIB}}}


def test_limits_are_the_points_where_recording_stops():
    sizes, limits = sr.sports_limits(ops_row(), 48 * MIB, 96 * MIB, 50 * MIB)
    assert limits["data_dir"][0] == 68000 and limits["disk"][0] == 100583
    assert limits["soccer_forecasts"][0] == 256 and limits["soccer_trials"][0] == pytest.approx(38.4)
    assert sizes["new_sports_trials"] == 15 and sizes["area_model"] == 50000
    assert sr.sports_limits({}, 1, 1, 1) == ({}, {})


def test_ops_alerts_days_before_a_store_is_full(monkeypatch, tmp_path):
    from sports import config
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    clock = [1797465600.0]
    monkeypatch.setattr(sr.time, "time", lambda: clock[0])
    for h in range(0, 49, 3):
        got = service.storage_runway_state(ops_row(data=50000 + h * 40, forecasts=150 + h / 3))     # 960 MB and 8 MB a day
        clock[0] += 3 * 3600
    codes = {a["detail"]["store"]: a["level"] for a in sr.alerts(got["stores"])}
    assert codes == {"data_dir": "warn", "soccer_forecasts": "warn"}
    assert got["stores"]["data_dir"]["days_left"] == pytest.approx((68000 - 51920) / 960, abs=.2)
    monkeypatch.setenv("SCOUT_STORAGE_RUNWAY", "0")
    assert service.storage_runway_state(ops_row()) is None


def test_a_failure_never_breaks_ops(monkeypatch):
    monkeypatch.setattr(sr, "sports_limits", lambda *a: 1 / 0)
    assert service.storage_runway_state(ops_row()) is None


def test_raised_files_are_not_edited():
    """expansion_forecasts.py and opportunity.py are hashed into trial versions: the raises live outside them."""
    root = Path(__file__).resolve().parents[2]
    assert b"HARD_BYTES = 2 * MAX_BYTES" in (root / "sports/expansion_forecasts.py").read_bytes()
    assert b"CAP = 48 * 1024**2" in (root / "forecast_feedback/opportunity.py").read_bytes()
