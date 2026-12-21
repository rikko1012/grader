"""The new-sport receipt writer reports its own live MB and effective write stops."""
import json

import pytest

from forecast_feedback import storage_runway as sr
from sports import config, service
from sports.new_sports.capture_health import shadow_status

USED = {"forecasts": 1456.534, "ledger": 59.109, "settlements": 112.206}
STOPS = {"forecasts": 5529.6, "ledger": 460.8, "settlements": 921.6}


def snapshot(shadow):
    return {"new_sports_shadow": shadow,
            "feeds": {"data_mb": {"new_sports": 5000}, "store_cap": {"cap_mb": 30000}}}


def summary():
    return {"now": "2026-12-21T09:46:30Z", "status": "ok",
            "store_live_mb": dict(USED), "store_write_stop_mb": dict(STOPS),
            "store_mb": {"forecasts": 2222}, "store_caps_mb": {"forecasts": 6144}}


def test_actual_receipt_pairs_are_decimal_live_mb_and_effective_stops(tmp_path):
    path = tmp_path / "shadow-runs.jsonl"
    path.write_text(json.dumps(summary()) + "\n", encoding="utf-8")
    sizes, limits = sr.sports_limits(snapshot(shadow_status(tmp_path)), 1, 1, 1)
    assert set(limits) == {"data_dir", "new_sports_forecasts", "new_sports_ledger", "new_sports_settlements"}
    for store in USED:
        key = "new_sports_" + store
        assert sizes[key] == USED[store]
        assert limits[key][0] == STOPS[store]
    assert sizes["data_dir"] == 5000  # no double counting


def test_existing_history_first_day_no_fake_rate_then_alert(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setenv("SCOUT_STORAGE_RUNWAY", "1")
    clock = [1797846390]
    monkeypatch.setattr(sr.time, "time", lambda: clock[0])
    before = [clock[0] - sr.DAY, {"data_dir": 4500, "area_new_sports": 4500}]
    path = tmp_path / sr.FILE
    path.write_text(json.dumps({"version": "runway-1", "samples": [before]}))
    shadow = summary()
    first = service.storage_runway_state(snapshot(shadow))
    assert first["mb_per_day"]["data_dir"] == 500
    for name, used in USED.items():
        row = first["stores"]["new_sports_" + name]
        assert row["mb"] == used and row["limit_mb"] == STOPS[name]
        assert row["days_left"] is None and row["state"] == "ok"
    assert not sr.alerts(first["stores"])
    clock[0] += sr.DAY
    shadow["store_live_mb"]["ledger"] += 60
    second = service.storage_runway_state(snapshot(shadow))
    row = second["stores"]["new_sports_ledger"]
    assert row["mb_per_day"] == 60 and row["days_left"] == 5.7
    assert [(a["code"], a["level"], a["detail"]["store"]) for a in sr.alerts(second["stores"])] == [
        ("storage_runway", "page", "new_sports_ledger")]
    assert len(sr.load(path)) == 3 and sr.load(path)[0] == before


@pytest.mark.parametrize("bad", [None, True, "123", [], {}, -1, float("nan"), float("inf"), 10**500])
def test_bad_measurements_do_not_hide_sibling_stores(bad):
    shadow = summary()
    shadow["store_live_mb"]["ledger"] = bad
    shadow["store_write_stop_mb"]["settlements"] = bad
    shadow["store_live_mb"]["foreign"] = shadow["store_write_stop_mb"]["foreign"] = 5
    sizes, limits = sr.sports_limits(snapshot(shadow), 1, 1, 1)
    assert set(limits) == {"data_dir", "new_sports_forecasts"}
    assert sizes["new_sports_forecasts"] == USED["forecasts"]


@pytest.mark.parametrize("bad", [None, [], "bad", {"store_live_mb": USED}, {"store_write_stop_mb": STOPS},
                                  {"store_live_mb": True, "store_write_stop_mb": STOPS, "workload": "bad"},
                                  {"store_live_mb": USED, "store_write_stop_mb": ["bad"], "one_side": 1}])
def test_malformed_or_pre_upgrade_report_has_no_inferred_limits(bad):
    sizes, limits = sr.sports_limits(snapshot(bad), 1, 1, 1)
    assert set(limits) == {"data_dir"}
    assert sizes["area_new_sports"] == 5000


def test_zero_usage_is_valid_but_no_zero_limit_and_no_cross_pair():
    shadow = {"store_live_mb": {"forecasts": 0, "ledger": 5, "settlements": 1},
              "store_write_stop_mb": {"forecasts": 70, "ledger": 0},
              "one_side": {"bytes": 1048576}}
    sizes, limits = sr.sports_limits(snapshot(shadow), 50 * 1048576, 1, 1)
    assert set(limits) == {"data_dir", "new_sports_forecasts", "new_sports_one_side"}
    assert sizes["new_sports_forecasts"] == 0 and sizes["new_sports_one_side"] == 1
