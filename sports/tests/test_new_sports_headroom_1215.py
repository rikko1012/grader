"""New-sport receipts keep capturing during their first 14 hot days without changing archive rules."""

import shutil

import pytest

from sports.new_sports import capture_health, forecast, receipt_archive, shadow
from sports.tests.test_new_sports_shadow_1211 import (
    NOW,
    ON,
    build,
    iso,
    offer,
    receipts,
)


def disk(tmp_path, monkeypatch, free_mb):
    sample = shutil.disk_usage(tmp_path)._replace(
        total=105583000000, free=int(free_mb * 1e6), used=int((105583 - free_mb) * 1e6)
    )
    monkeypatch.setattr(shutil, "disk_usage", lambda p: sample)


def at_pressure(tmp_path, monkeypatch):
    build(tmp_path, [offer("original")])
    shadow.run(tmp_path, env=ON, now=iso(NOW), rss=lambda: 50)
    before = receipts(tmp_path)
    assert before
    build(tmp_path, [offer("new", 16.5), offer("reversed", 11.5)])
    old = shadow._live_mb
    monkeypatch.setattr(
        shadow,
        "_live_mb",
        lambda path, connection=None: 461.4 if path.name == forecast.DB_NAME else old(path, connection),
    )
    return before


def test_real_headroom_keeps_all_open_forecasts_and_the_original_archive_threshold(tmp_path, monkeypatch):
    disk(tmp_path, monkeypatch, 57104)
    before = at_pressure(tmp_path, monkeypatch)
    out = shadow.run(tmp_path, env=ON, now=iso(NOW), rss=lambda: 50)
    assert not out["capture"].get("archive_required")
    assert out["capture"]["inserted:ok"] == 2
    assert receipts(tmp_path)[: len(before)] == before
    assert "forecasts" in out["archive"]
    assert receipt_archive.FORECAST_DAYS == receipt_archive.SETTLEMENT_DAYS == 14
    assert receipt_archive.QUEUE_DAYS == 60
    caps = out["limits"]["store_caps_mb"]
    # storage-room-1222: the limits are a share of the disk above its 20% floor; the fixed 6144 MB is the switch-off value
    assert caps["forecasts"] == pytest.approx(0.12 * (105583 - 21116.6), abs=1) and sum(caps.values()) < 0.2 * 84467
    off = shadow._run_limits(tmp_path, {**ON, "SPORTS_DISK_ROOM_1222": "0"}, None)
    assert 4096 <= off["forecasts"] <= 6144 and sum(off.values()) < 8000
    ops = capture_health.shadow_status(tmp_path)
    assert ops["store_caps_mb"] == caps
    assert ops["store_write_stop_mb"]["forecasts"] == pytest.approx(caps["forecasts"] * 0.9)


@pytest.mark.parametrize("case", ["missing", "floor", "override", "rollback"])
def test_no_extension_when_capacity_unknown_reserved_or_disabled(tmp_path, monkeypatch, case):
    disk(tmp_path, monkeypatch, 19500 if case == "floor" else 57104)
    before = at_pressure(tmp_path, monkeypatch)
    if case == "missing":

        def failed(*a):
            raise OSError("disk unavailable")

        monkeypatch.setattr(shutil, "disk_usage", failed)
    env = {**ON, "NS_RECEIPT_HEADROOM_1215": "0" if case == "rollback" else "1"}
    cap = {"forecasts": 512} if case == "override" else None
    out = shadow.run(tmp_path, env=env, now=iso(NOW), store_caps_mb=cap, rss=lambda: 50)
    assert out["capture"]["archive_required"] == 2
    assert out["limits"]["store_caps_mb"]["forecasts"] == 512
    assert receipts(tmp_path) == before


def test_no_further_growth_after_disk_drops_back_to_the_reserve(tmp_path, monkeypatch):
    disk(tmp_path, monkeypatch, 57104)
    before = at_pressure(tmp_path, monkeypatch)
    first = shadow.run(tmp_path, env=ON, now=iso(NOW), rss=lambda: 50)
    assert first["capture"].get("inserted:ok") == 2
    disk(tmp_path, monkeypatch, 2500)
    build(tmp_path, [offer("third", 13.5)])
    second = shadow.run(tmp_path, env=ON, now=iso(NOW), rss=lambda: 50)
    assert second["capture"]["archive_required"] == 1
    assert len(receipts(tmp_path)) == len(before) + 2


def test_owner_early_warning_and_archive_block_recovery():
    stats = {"store_write_stop_mb": {"forecasts": 460.8}, "store_live_mb": {"forecasts": 459.969}}
    assert capture_health.receipt_alerts(stats)[0]["level"] == "warn"
    # Skips matter even when reused pages bring the end-of-run reading below the stop.
    stats["capture"] = {"archive_required": 782}
    alert = capture_health.receipt_alerts(stats)[0]
    assert alert["level"] == "page" and alert["detail"]["skipped"] == 782
    stats["capture"] = {}
    stats["store_write_stop_mb"]["forecasts"] = 5529.6
    assert capture_health.receipt_alerts(stats) == []
    assert capture_health.receipt_alerts({}) == []
    assert capture_health.receipt_alerts({"status": "storage_corrupt"})[0]["level"] == "page"
