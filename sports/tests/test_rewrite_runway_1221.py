"""Measure rewrite reserve from observed worker metadata without changing any disk guard."""
import json

import pytest

from forecast_feedback import storage_runway as sr
from sports import config, service


def snapshot(data, largest, *, free=None, rule="disk_minus_rewrite_room"):
    cap = dict(rule=rule, cap_mb=95000 - 2 * largest, largest_file_mb=largest, rewrite_factor=2,
               disk_total_mb=100000, free_mb=100000 - data if free is None else free, free_floor_mb=5000)
    # Neither the largest file nor its growth can be inferred from a directory.
    return {"feeds": {"data_mb": {"canonical": 30000, "model": data - 30000}, "store_cap": cap,
                      "disk": {"total_mb": 100000, "used_mb": data}}}


def test_reserve_measurement_preserves_existing_history(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setenv("SCOUT_STORAGE_RUNWAY", "1")
    clock = [1797465600]
    monkeypatch.setattr(sr.time, "time", lambda: clock[0])
    path = tmp_path / sr.FILE
    # Existing pre-upgrade samples support data_dir but never a made-up rewrite rate.
    previous = [[clock[0] - sr.DAY, {"data_dir": 49300, "area_canonical": 28000}]]
    path.write_text(json.dumps({"version": "runway-1", "samples": previous}))
    first = service.storage_runway_state(snapshot(50000, 15000))
    assert first["mb_per_day"]["data_dir"] == 700
    assert first["mb_per_day"]["largest_file"] is None
    row = first["stores"]["rewrite_reserve"]
    assert row["basis"] == "current_size_only" and row["days_left"] is None
    assert row["worker_headroom_mb"] == row["physical_headroom_mb"] == 15000
    assert sr.load(path)[0] == previous[0]
    clock[0] += sr.DAY
    next_day = service.storage_runway_state(snapshot(50700, 15750))
    assert next_day["mb_per_day"]["area_canonical"] == 1000  # median of 2000 and 0, unrelated to file size
    assert next_day["mb_per_day"]["largest_file"] == 750
    row = next_day["stores"]["rewrite_reserve"]
    assert row["basis"] == "measured_growth" and row["largest_file_mb_per_day"] == 750
    assert row["rewrite_mb"] == 31500
    assert row["mb_per_day"] == 2200
    assert row["days_left"] == 5.8 and row["state"] == "page"
    assert next_day["stores"]["data_dir"]["days_left"] == 18.3
    alarms = {r["code"]: r["level"] for r in sr.alerts(next_day["stores"])}
    assert alarms == {"storage_rewrite_reserve": "page", "storage_runway": "warn"}
    # Repeated queries do not append duplicate measurements or reset old samples.
    service.storage_runway_state(snapshot(50700, 15750))
    assert len(sr.load(path)) == 3 and sr.load(path)[0] == previous[0]


def test_free_space_guard_and_reclaim_are_reported_separately():
    one, _ = sr.sports_limits(snapshot(55000, 16000, free=36000), 1, 1, 1)
    two, limits = sr.sports_limits(snapshot(55000, 15100, free=37000), 1, 1, 1)
    initial = sr.check([[0, one]], limits)["rewrite_reserve"]
    assert initial["state"] == "page" and initial["physical_headroom_mb"] == -1000
    assert initial["worker_headroom_mb"] == 8000
    row = sr.check([[0, one], [sr.DAY, two]], limits)["rewrite_reserve"]
    assert row["largest_file_mb_per_day"] == -900 and row["mb_per_day"] == -2800
    assert row["days_left"] is None
    assert row["physical_headroom_mb"] == 1800


@pytest.mark.parametrize("change", [{"rule": "SPORTS_STORE_CAP_MB"}, {"rule": "SPORTS_STORE_MAX_MB"},
                                    {"free_mb": None}, {"largest_file_mb": 0}, {"rewrite_factor": float("nan")}])
def test_no_fabricated_rewrite_margin_or_lost_ordinary_health(change):
    o = snapshot(50000, 15000)
    o["feeds"]["store_cap"].update(change)
    values, limits = sr.sports_limits(o, 1, 1, 1)
    assert "rewrite_reserve" not in values and "rewrite_reserve" not in limits
    assert set(limits) == {"data_dir", "disk"}
