"""An urgent slot is not permission to exhaust the web container."""
from pathlib import Path
from types import SimpleNamespace
import json

import pytest

import membudget as mb
from lol import lpf1_client as client


@pytest.fixture
def pressure(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_JOBS_DIR", str(tmp_path / "jobs"))
    monkeypatch.setenv("SCOUT_ONE_JOB", "1")
    monkeypatch.setenv("SCOUT_ANON_ADMISSION", "1")
    monkeypatch.setattr(client, "LOCK", tmp_path / "child.lock")
    monkeypatch.setattr(client, "_ANS", {"version": None, "map": {}})
    monkeypatch.setattr(mb, "_WAITS", {})
    memory = {"container_limit_mb": 4295.0, "container_mb": 4280.0,
              "container_anon_mb": 3800, "container_detail_mb": {"shmem": 200}}
    monkeypatch.setattr(mb, "process_memory", lambda: memory)
    clock, job = [1_800_000_000.0], mb.job

    def nap(seconds):
        assert seconds > 0
        clock[0] += client.TURN_LATE_S
        if clock[0] > 1_800_000_000.0 + 3 * client.TURN_LATE_S:
            pytest.fail("more than three bounded pressure waits")

    monkeypatch.setattr(mb, "job", lambda *a, **kw: job(*a, sleep=nap, clock=lambda: clock[0], **kw))
    return memory


def test_last_chance_rechecked_without_spawn_or_cached_failure_then_recovery(pressure, tmp_path):
    runs = []

    def runner(cmd, **kw):
        runs.append(cmd)
        Path(cmd[cmd.index("--out") + 1]).write_text(json.dumps({"answers": {"k": {"ok": True}}}))
        return SimpleNamespace(returncode=0)

    def ask():
        return client.run_child({"k": {}}, None, tmp_path / "center.db", runner=runner)

    answers, status = ask()
    assert not runs and answers == {"k": None}
    assert status["error"] == "memory pressure" and status["turn"] == "late"
    assert status["waited_s"] == client.TURN_LATE_S
    client.remember("test", answers)
    assert client.answers_for("test") == {}
    assert mb.jobs()["lol-lpf1"]["last"]["outcome"] == "deferred: memory"
    pressure["container_anon_mb"] = 1800
    # Neither the helper lock nor a stale urgent waiter can starve training.
    turn = mb.take_turn("learning", 578)
    assert turn is not None
    turn.release()
    answers, status = ask()
    assert len(runs) == 1 and answers["k"] == {"ok": True} and status["waited_s"] == 0
    assert not status.get("error")


@pytest.mark.parametrize("limit,held,deny", [(4295, 3700, False), (4295, 3800, True),
                                             (4295, 4000, True), (1024, 700, True)])
def test_projected_exhaustion_blocks_only_dangerous_spawns(pressure, tmp_path, limit, held, deny):
    pressure.update(container_limit_mb=limit, container_anon_mb=held, container_detail_mb={})
    runs = []

    def runner(*a, **kw):
        runs.append(1)
        raise OSError("fake child")

    ans, info = client.run_child({"job": {}}, None, tmp_path / "db", runner=runner)
    assert ans == {"job": None} and bool(runs) is not deny
    assert (info["error"] == "memory pressure") is deny


def test_rechecks_even_when_headroom_drops_after_the_turn(pressure, tmp_path, monkeypatch):
    pressure.update(container_anon_mb=1600, container_detail_mb={})
    popen = mb.Turn.popen

    def after_admission(turn):
        pressure["container_anon_mb"] = 4100
        return popen(turn)

    monkeypatch.setattr(mb.Turn, "popen", after_admission)
    ans, info = client.run_child({"k": {}}, None, tmp_path / "db", runner=lambda *a, **k: pytest.fail("spawn"))
    assert ans == {"k": None} and info["turn"] == "turn" and info["error"] == "memory pressure"


def test_pressure_never_writes_another_grade_then_real_answer_recovers(pressure, tmp_path, monkeypatch):
    from lol.center import forecast, store, markets
    from lol.tests.test_consolidation import _future_world
    from lol.tests.test_lpf1_live import _Stub
    monkeypatch.setenv("LOL_CENTER_DB", str(tmp_path / "center.db"))
    monkeypatch.setenv("LOL_LPF1", "1")
    monkeypatch.setenv("LOL_LPF1_STATS", "kills")
    calls = []

    def child(cmd, **kw):
        requests = json.loads(Path(cmd[cmd.index("--req") + 1]).read_text())
        answers = {k: _Stub().project(**request) for k, request in requests.items()}
        calls.append(len(answers))
        Path(cmd[cmd.index("--out") + 1]).write_text(json.dumps({"answers": answers}))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(client, "subprocess", SimpleNamespace(run=child, TimeoutExpired=TimeoutError))
    con = store.connect()
    try:
        db, _, raw = _future_world(con, tmp_path, monkeypatch)
        refused = forecast.run(con, db)
        assert not calls and refused["lpf1_error"] == "child: memory pressure"
        assert con.execute("SELECT COUNT(*) FROM lol_forecasts").fetchone()[0] == 0
        assert refused["skip: lpf-1 deferred for memory"] == 1
        pressure["container_anon_mb"] = 1500
        recovered = forecast.run(con, db)
        assert calls == [1] and recovered.get("saved") == 1
        stored = [tuple(row) for row in con.execute("SELECT id, model_version, inputs, p_over FROM lol_forecasts")]
        assert len(stored) == 1 and stored[0][1] == client.VERSION
        assert json.loads(stored[0][2])["lpf1"]["artifact"] == client.artifact_sha()
        client._ANS["map"].clear()
        pressure["container_anon_mb"] = 3800
        refused = forecast.run(con, db)
        assert not refused.get("saved") and refused["lpf1_child"]["deferred"] == "memory_pressure"
        assert calls == [1] and stored == [tuple(row) for row in con.execute(
            "SELECT id, model_version, inputs, p_over FROM lol_forecasts")]
        raw["over_under_lines"][0]["stat_value"] = "7.5"
        markets.poll(con, "underdog", fetcher=lambda p: (200, json.dumps(raw).encode()))
        moved = forecast.run(con, db)
        assert not moved.get("saved") and moved["skip: lpf-1 deferred for memory"] == 1
        assert con.execute("SELECT COUNT(*) FROM lol_forecasts").fetchone()[0] == 1
    finally:
        con.close()
