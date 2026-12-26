"""Watchdog checks without starting a child or reading from any remote store."""
import json

import pytest
import membudget as mb
import dota_forecast_worker as worker


@pytest.fixture
def guard(tmp_path, monkeypatch):
    m = {"container_limit_mb": 4295, "container_mb": 4280,
         "container_anon_mb": 3800, "container_detail_mb": {"shmem": 65}}
    monkeypatch.setenv("SCOUT_ANON_ADMISSION", "1")
    monkeypatch.setattr(mb, "process_memory", lambda: m)
    monkeypatch.setattr(worker.cap, "journal_dir", lambda: tmp_path)
    monkeypatch.setattr(worker.fit_progress, "observe", lambda now, peak, stopping: {"stopped": stopping})
    return m, tmp_path / "pass_watch.json"


def test_running_child_yields_to_other_processes_not_to_file_cache(guard):
    m, path = guard
    exits = []
    assert not worker.watch_once(lambda: (150, 174), exits.append)
    assert not path.exists()
    m["container_detail_mb"]["shmem"] += 1
    assert worker.watch_once(lambda: (150, 174), exits.append)
    assert exits == [worker.PRESSURE_EXIT] and worker.PRESSURE_EXIT != worker.WATCH_EXIT
    stop = json.loads(path.read_text())
    assert stop["stopped"] and stop["rss_mb"] == 150 and stop["reason"] == "container_pressure"
    assert stop["held_mb"] == 3866 and stop["limit_mb"] == 4295


def test_old_measurements_or_false_signal_dont_stop_a_pass(guard, monkeypatch):
    m, path = guard
    m["container_anon_mb"] = 4200
    monkeypatch.setenv("SCOUT_ANON_ADMISSION", "0")
    assert worker.watch_once(lambda: (100, 115), pytest.fail) is False
    monkeypatch.setenv("SCOUT_ANON_ADMISSION", "1")
    m.clear()
    assert worker.watch_once(lambda: (100, 115), pytest.fail) is False
    monkeypatch.setattr(mb, "process_memory", lambda: 1/0)
    assert worker.watch_once(lambda: (100, 115), pytest.fail) is False
    assert not path.exists()
    exits = []
    assert worker.watch_once(lambda: (worker.MAX_RSS_MB + 1, 620), exits.append)
    assert exits == [worker.WATCH_EXIT] and "reason" not in json.loads(path.read_text())


def test_external_pressure_retries_without_multiplying_a_prior_model_failure(guard):
    import time
    old = {"state": "running", "started_at": time.time() - 120, "version": "frozen", "failures": 5}
    worker._write_json(worker._fit_state_path(), old)
    worker._write_json(worker.cache_dir() / "fit_progress.json",
                       [dict(old, result="running", stages=[{"stage": "load_maps", "rss_mb": 88}])])
    assert worker._mark_fit_interrupted("pass_exit_73")
    fs = worker.fit_state()
    assert fs["state"] == "failed" and fs["reason"] == "memory_admission" and fs["failures"] == 5
    assert fs["version"] == "frozen" and fs["started_at"] == old["started_at"]
    assert worker.fit_progress.history(worker.cap.journal_dir())[-1]["result"] == "pressure"
    assert not worker._mark_fit_interrupted("pass_exit_73") and worker.fit_state() == fs
    worker._write_json(worker._fit_state_path(), old)
    assert worker._mark_fit_interrupted("pass_exit_71")
    fs = worker.fit_state()
    assert fs["reason"] == "pass_exit_71" and fs["failures"] == 6


def test_pressure_on_second_cohort_is_refused_once_then_eligible_without_version_change(guard, monkeypatch):
    import dota_cohort2 as c2
    import time
    monkeypatch.setattr(c2, "model_version", lambda: "fixture")
    counts = []
    monkeypatch.setattr(c2, "count", lambda event, now=None: counts.append(event))
    old = {"state": "running", "started_at": time.time() - 30, "failures": 4}
    worker._write_json(c2._state_path(), old)
    worker._c2_mark("exit_73")
    fs = c2.fit_state()
    assert fs["reason"] == "memory_admission" and fs["failures"] == 4
    assert not c2.fit_due(fs["failed_at"] + c2.FIT_RETRY_S - 1)[0]
    assert c2.fit_due(fs["failed_at"] + c2.FIT_RETRY_S + 1)[0]
    worker._c2_mark("exit_73")
    assert counts == ["refused"] and c2.fit_state() == fs
