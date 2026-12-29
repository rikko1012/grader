"""Keep verified soccer inputs stable and publish after an interrupted history run."""
import json
import os
import pytest

from sports import expansion_history as h, expansion_scope as scope
from sports.tests.test_sg_stability_1120 import _history_env


def test_compare_requires_exact_catalog_and_preserves_atomicity(tmp_path):
    path = tmp_path / "matches.json"
    value = {"foo": {"name": 'Žóé "/\n東京', "score": 1}, "a": {"time": None}}
    assert not h._same_catalog(path, value)
    h.atomic_json(path, value)
    raw = path.read_bytes()
    assert h._same_catalog(path, value)
    assert not h._same_catalog(path, dict(reversed(value.items())))
    for other in (True, 1.0, 2):
        assert not h._same_catalog(path, dict(value, foo=dict(value["foo"], score=other)))
    for bad in (raw[:-2], raw + b" ", b"", b"\xff"):
        path.write_bytes(bad)
        assert not h._same_catalog(path, value)
    assert path.read_bytes() == b"\xff"


def test_unchanged_stage_keeps_proof_and_change_reissues_it(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORTS_SOCCER_SAME_1229", "1")
    stage = tmp_path / "stages.json"
    scope.update_stages(tmp_path, {})
    old = 1700000000
    os.utime(stage, (old, old))
    scope.update_stages(tmp_path, {})
    assert stage.stat().st_mtime == old
    monkeypatch.setattr(scope, "outcome_code", lambda row: "R")
    changed = {"eng.1": {"1": {"event_id": "foo:701:1", "stage_type": "cup"}}}
    scope.update_stages(tmp_path, changed)
    assert stage.stat().st_mtime != old
    assert json.loads(stage.read_bytes())["stages"]["eng.1|cup"]["ev"]["701"] == "R"
    os.utime(stage, (old, old))
    monkeypatch.setenv("SPORTS_SOCCER_SAME_1229", "0")
    scope.update_stages(tmp_path, changed)
    assert stage.stat().st_mtime != old


@pytest.mark.parametrize("key", ["checkpoint_at", "stopped"])
def test_interruption_reserves_publish_time_then_returns_to_normal(key, monkeypatch):
    monkeypatch.setenv("SPORTS_SOCCER_WINDOW_1229", "1")
    state = {key: "sigterm" if key == "stopped" else "2026-12-29T00:24:00Z"}
    assert h._request_window("soccer", state, 150) == 100
    assert h._request_window("soccer", state, 30) == 30
    assert h._request_window("tennis", state, 150) == 150
    assert h._request_window("soccer", {}, 150) == 150
    assert h._request_window("soccer", {"request_window_s": 130, "elapsed_ms": 145012}, 150) == 110
    assert h._request_window("soccer", {"request_window_s": 107, "elapsed_ms": 149000}, 150) == 100
    assert h._request_window("soccer", {"request_window_s": 122, "elapsed_ms": 134000}, 150) == 122
    cap = 100
    for _ in range(8):
        cap = h._request_window("soccer", {"request_window_s": cap, "elapsed_ms": 98001}, 150)
    assert cap == 150
    monkeypatch.setenv("SPORTS_SOCCER_WINDOW_1229", "0")
    assert h._request_window("soccer", state, 150) == 150


def test_partial_progress_never_marks_the_job_complete_or_fresh(tmp_path, monkeypatch):
    path = _history_env(monkeypatch, tmp_path)
    root = tmp_path / "soccer"
    monkeypatch.setenv("SPORTS_SOCCER_SAME_1229", "1")
    monkeypatch.setenv("SPORTS_SOCCER_WINDOW_1229", "1")
    previous = "2026-12-28T22:30:00Z"
    saved = {"stored_at": previous, "finished_at": previous, "requests": 14, "research": {"offers": 39}}
    h.atomic_json(root / "history-state.json", saved)

    class Killed(BaseException):
        pass

    def interrupt(*a, **kw):
        raise Killed

    with monkeypatch.context() as mp:
        mp.setattr("sports.expansion_research.publish", interrupt)
        with pytest.raises(Killed):
            h.collect("soccer", max_requests=12)
    stalled = h.history_run_status(root)
    assert stalled["in_progress"]["phase"] == "publish"
    assert all(stalled[k] == v for k, v in saved.items())
    assert stalled["in_progress"]["request_window_s"] == 150
    assert stalled["in_progress"]["catalog_same"] >= 1
    assert h.results_at("soccer") == previous
    assert path.exists()
    h.collect("soccer", max_requests=12)
    done = h.history_run_status(root)
    assert done["request_window_s"] == 100
    assert "in_progress" not in done and "checkpoint_at" not in done
    assert done["finished_at"] != previous and done["stored_at"] == previous
    assert done["elapsed_ms"] >= done["before_research_ms"]
    assert not list(root.rglob("history-*.tmp"))
