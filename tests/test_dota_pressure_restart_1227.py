"""An exit 73 right before supervisor loss is still a pressure deferral."""
import os
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

import dota_forecast_worker as worker
import membudget


@pytest.fixture
def stopped(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_ANON_ADMISSION", "1")
    monkeypatch.setattr(worker.cap, "journal_dir", lambda: tmp_path)
    monkeypatch.setattr(membudget, "process_memory", lambda: {
        "container_limit_mb": 4295, "container_mb": 4280, "container_anon_mb": 4000})
    start = time.time() - 5
    old = dict(state="running", started_at=start, failures=15, pid=os.getpid(), version="test")
    worker._write_json(worker._fit_state_path(), old)
    worker.fit_progress.begin(tmp_path, start, worker._write_json, lambda: (120, 121))
    try:
        exits = []
        assert worker.watch_once(lambda: (150, 161), exit=exits.append)
        assert exits == [worker.PRESSURE_EXIT]
    finally:
        worker.fit_progress.detach()
    return tmp_path / "pass_watch.json"


def test_restart_observes_the_same_pressure_cooldown_as_the_parent(stopped, monkeypatch):
    monkeypatch.setattr(worker, "admission", lambda reserve: {"allowed": True})
    monkeypatch.setattr(worker, "forecasts_db", lambda: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(worker, "_listed", lambda *a: ([], time.time()))
    monkeypatch.setattr(worker, "load_bundle", lambda: None)
    monkeypatch.setattr(worker, "model_version", lambda: "test")
    monkeypatch.setattr(worker, "_fit", lambda *a: pytest.fail("premature fit"))
    st = worker.run_pass()
    assert st["fit_interrupted_before"] and st["idle"]
    assert st["fit_backoff"] == dict(reason="memory_admission", failures=15, wait_s=1800)
    assert worker.fit_progress.history(stopped.parent)[-1]["result"] == "pressure"
    assert not worker._mark_fit_interrupted("interrupted")
    assert worker.run_pass()["fit_backoff"] == st["fit_backoff"]


@pytest.mark.parametrize("fault", ["old", "process", "reason", "time", "future", "limit", "held", "rss",
                                   "invalid", "oversize", "missing", "timeout", "hard", "crash"])
def test_only_current_confirmed_pressure_can_defer_a_restart(stopped, fault):
    proof = worker._read_json(stopped)
    if fault == "missing":
        stopped.unlink()
    elif fault == "invalid":
        stopped.write_bytes(b"{")
    elif fault == "oversize":
        stopped.write_bytes(stopped.read_bytes() + b" " * 4096)
    else:
        changes = dict(old=("fit_started_at", 1), process=("pid", os.getpid() + 1),
                       reason=("reason", "watchdog"), time=("at", "unreadable"),
                       future=("at", datetime.fromtimestamp(time.time()+300, timezone.utc).isoformat()),
                       limit=("limit_mb", 0), held=("held_mb", 500), rss=("rss_mb", worker.MAX_RSS_MB+1))
        if fault in changes:
            key, value = changes[fault]
            proof[key] = value
        worker._write_json(stopped, proof)
    reason = {"timeout": "pass_timeout_kill", "hard": "pass_exit_71", "crash": "pass_exit_137"}.get(fault, "interrupted")
    assert worker._mark_fit_interrupted(reason)
    fs = worker.fit_state()
    assert fs["reason"] == reason and fs["failures"] == 16
    assert worker.fit_backoff_s(fs["failures"]) == 21600
