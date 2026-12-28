"""Cleanup targets, blocked maintenance and stops for soccer and tennis stay independent."""
from copy import deepcopy

import pytest

from forecast_feedback import storage_runway
from sports import expansion_history, service


def _status(learning, forecasts):
    return {"enabled": True, "canonical_mb": 45.0, "state": "ok",
            "side_stores": {"learning": learning, "forecasts": forecasts}}


def _alerts(report, st=None, disk=40):
    ops = {"flags": {}, "service": {"requests": 0}, "db_pool": {}, "token_configured": True,
           "feeds": {"disk": {"used_pct": disk}},
           "expansion_storage": {"soccer": st or {}},
           "expansion_learning": {"soccer": {"enabled": True, "forecasts_age_s": 0, "report": report}}}
    return {item["code"]: item for item in service.alerts(ops)}


def test_ageing_stores_remain_visible_without_a_false_write_warning(monkeypatch):
    rows = {
        "soccer": _status(dict(live_mb=108.0, cap_mb=100, hard_mb=512, full=False),
                          dict(live_mb=225.7, cap_mb=128, hard_mb=1024, full=False)),
        "tennis": _status(dict(live_mb=83.8, cap_mb=100, hard_mb=200, full=False),
                          dict(live_mb=128.6, cap_mb=128, hard_mb=512, full=False))}
    monkeypatch.setattr(expansion_history, "storage_status", lambda sport: deepcopy(rows[sport]))
    monkeypatch.setattr(service, "_EXP_STORE", {"v": None, "t": 0.})
    shown = service.expansion_storage()
    for sport, state in shown.items():
        assert not service.expansion_side_alerts(sport, state)
        for name, detail in state["side_stores"].items():
            assert detail == dict(rows[sport]["side_stores"][name], archive_target_near=True)
    assert storage_runway.sports_limits({"expansion_storage": shown}, 1, 1, 1) == (
        storage_runway.sports_limits({"expansion_storage": rows}, 1, 1, 1))


@pytest.mark.parametrize("used,soft,hard,watch,near", [
    (69.9, 100, 200, False, False),
    (70.0, 100, 200, True, False),
    (139.9, 100, 200, True, False),
    (140.0, 100, 200, True, True),
    (70.0, 100, None, True, True),
    (70.0, 100, "invalid", True, True),
    (70.0, 100, 0, True, True),
    (140.0, None, 200, None, True),
])
def test_original_seventy_percent_trigger_for_both_measures(used, soft, hard, watch, near):
    detail = dict(live_mb=used, cap_mb=soft, hard_mb=hard, full=False)
    assert service._expansion_near(detail, "cap_mb") is watch
    signals = service.expansion_side_alerts("tennis", {"side_stores": {"learning": detail}})
    assert [(s["code"], s["level"]) for s in signals] == ([("expansion_store_cap_near", "warn")] if near else [])


def test_explicit_stops_bad_archives_and_disk_remain_urgent():
    st = _status({"full": True}, dict(live_mb=1024, cap_mb=128, hard_mb=1024, full=True))
    st.update(state="full", archive_verify={"n_bad": 2}, quotes_history={"state": "paused_at_cap"})
    alerts = _alerts({"forecasts": {"reason": "storage_full"},
                      "upkeep": {"repack": {"error": "LZMAError"}}}, st, disk=90)
    assert {a["detail"]["store"] for a in service.expansion_side_alerts("soccer", st)
            if a["code"] == "expansion_store_cap" and a["level"] == "page"} == {"learning", "forecasts"}
    for code in ("expansion_archive_bad", "disk_90", "expansion_quotes_full", "expansion_store_full"):
        assert alerts[code]["level"] == "page"
    for code in ("expansion_capture_storage_full", "expansion_learning_step_error"):
        assert alerts[code]["level"] == "warn"


def test_refused_new_forecasts_still_reported_after_space_recovers():
    st = _status(dict(live_mb=150, hard_mb=512), dict(live_mb=120, hard_mb=1024))
    alerts = _alerts({"published_model": {"pending": {"storage_full": 3}}}, st)
    assert "expansion_store_cap_near" not in alerts
    assert alerts["expansion_forecast_storage_full"]["level"] == "page"
    assert alerts["expansion_forecast_storage_full"]["detail"]["unsaved"] == 3
    assert "expansion_forecast_storage_full" not in _alerts({"published_model": {"pending": {"storage_full": 0}}})


@pytest.mark.parametrize("state", ["disk_floor", "disk_unknown", "has_trigger", "unexpected_columns"])
def test_blocked_repack_and_reclaim_have_a_distinct_signal(state):
    alerts = _alerts({"upkeep": {"learning": {"reclaim": {"state": "disk_floor"}},
                                 "repack": {"forecasts": {"state": state}}}})
    item = alerts["expansion_maintenance_blocked"]
    assert item["level"] == "warn"
    assert item["detail"]["steps"] == {"learning_reclaim": "disk_floor", "forecasts_repack": state}


def test_ordinary_budget_deferral_is_distinct_from_a_real_disk_error():
    upkeep = {"learning": {"reclaim": {"state": "deferred", "error": "interrupted"}},
              "repack": {"forecasts": {"state": "deferred_budget"}, "learning": {"state": "busy"}}}
    assert "expansion_maintenance_blocked" not in _alerts({"upkeep": upkeep})
    upkeep["learning"]["reclaim"]["error"] = "disk I/O error"
    assert _alerts({"upkeep": upkeep})["expansion_maintenance_blocked"]["detail"]["steps"] == {
        "learning_reclaim": "error"}
