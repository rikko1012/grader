"""Exercise the one-minute sampler and the private diagnostic action only."""
from collections import deque
import json

import pytest

import membudget as mb


@pytest.fixture
def sample(monkeypatch, tmp_path):
    monkeypatch.setenv("SCOUT_JOBS_DIR", str(tmp_path))
    monkeypatch.setattr(mb, "HISTORY", deque(maxlen=12))
    monkeypatch.setattr(mb, "PEAK", {})
    memory = {"container_limit_mb": 4295, "container_mb": 4290, "container_anon_mb": 1900,
              "container_detail_mb": {"shmem": 20, "inactive_file": 2300}}
    monkeypatch.setattr(mb, "process_memory", lambda: memory)
    monkeypatch.setattr(mb, "processes", lambda: {"web": 3620, "dota": 84, "secret-label": 221})
    return memory, tmp_path / "pressure.sample"


def test_restart_keeps_pressure_separate_from_live_measurements(sample, monkeypatch):
    memory, path = sample
    assert mb.sample()["held"] == 1920 and not path.exists()
    memory["container_anon_mb"] = 4210
    mb.sample()
    assert path.exists() and "secret-label" not in path.read_text()
    assert not mb.jobs()
    mb.HISTORY.clear()
    mb.PEAK.clear()
    memory["container_anon_mb"] = 1900
    mb.sample()
    import server
    monkeypatch.setattr(server, "_memory_report", lambda: {})
    result = server.memprof("history")
    assert result["history"][0]["held"] == 1920 and len(result["history"]) == 1
    kept, = result["pressure_history"]
    assert kept["held"] == 4230 and kept["limit"] == 4295 and kept["rss_web"] == 3620 and kept["rss_dota"] == 84
    assert mb.PEAK["anon"]["mb"] == 1900


def test_retains_the_worst_and_latest_samples_but_no_free_text(sample, monkeypatch):
    memory, path = sample
    start = int(mb.time.time())
    for k in range(14):
        monkeypatch.setattr(mb.time, "time", lambda: start + k * 60)
        memory["container_anon_mb"] = 4260 if k == 0 else 3600 + k
        mb.sample()
    rows = mb.pressure_history()
    assert len(rows) == 8 and rows[0]["held"] == 4280 and rows[-1]["held"] == 3633
    rows[-1].update({"secret": "not-served", "rss_web": "not-served"})
    path.write_text(json.dumps(rows))
    assert "not-served" not in str(mb.pressure_history())
    monkeypatch.setattr(mb.time, "time", lambda: start + 90000)
    assert mb.pressure_history() == []


def test_malformed_or_inaccessible_evidence_never_stops_the_sampler(sample, monkeypatch):
    memory, path = sample
    memory["container_anon_mb"] = 4210
    for text in ("{bad", "{}", "[]" + " " * 12000, '[{"at": true}]'):
        path.write_text(text)
        assert mb.pressure_history() == []
    monkeypatch.setattr(mb.os, "replace", lambda *a: (_ for _ in ()).throw(OSError()))
    assert mb.sample()["held"] == 4230 and len(mb.HISTORY) == 1
    assert not list(path.parent.glob("*.tmp"))
