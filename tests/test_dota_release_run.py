"""dr-1209: owner-only trigger for the DOTA-REL-1 release check (export -> gradecore dota-release) on the server."""
import contextlib
import os
import subprocess
import sys
import time
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest

import dota_release_run as drr
import server
from tests.test_audit13_site import H, get, site  # noqa: F401  (site = the shared server fixture)

OK = {"allowed": True, "headroom_mb": 2500, "required_mb": 600, "reason": "ready"}


@pytest.fixture
def fresh(monkeypatch, tmp_path):
    monkeypatch.setattr(drr, "_S", {"running": False, "step": None, "started_at": None, "finished_at": None, "result": None,
                                    "tail": {}, "admission": None})
    monkeypatch.setenv("DOTA_RELEASE_DIR", str(tmp_path / "release"))
    return tmp_path / "release"


def _wait():
    for _ in range(200):
        if not drr._S["running"]:
            return
        time.sleep(0.01)
    raise AssertionError("run did not finish")


def bare(cmd):
    """Without the low-priority words in front of it (Linux)."""
    return cmd[3:] if cmd[0] == "nice" else cmd


def test_runs_the_two_registered_steps_on_the_wall_clock_into_the_loader_folder(fresh):
    seen = []

    def run(cmd, **kw):
        seen.append(bare(cmd))
        assert kw["cwd"] == str(drr.ROOT) and kw["timeout"] == drr.TIMEOUT_S
        return types.SimpleNamespace(returncode=0, stdout="{\"rows\": 3}", stderr="")
    r = drr.start(run=run, admission=lambda: OK)
    assert r["started"] is True
    _wait()
    assert [c[1:4] for c in seen] == [["-m", "dota_release_export", "--out"], ["-m", "gradecore", "dota-release"]]
    assert seen[0][-1] == "--db" and seen[1][-1] == str(fresh) and seen[0][4] == seen[1][5]   # same rows file
    assert not any("--now" in c for c in seen)                       # never a supplied clock: a real look or nothing
    assert drr._S["result"] == "ok" and drr._S["tail"]["check"]["exit"] == 0 and fresh.is_dir()


def test_a_failed_export_stops_before_the_check(fresh):
    seen = []

    def run(cmd, **kw):
        seen.append(bare(cmd)[2])
        return types.SimpleNamespace(returncode=2, stdout="", stderr="boom")
    drr.start(run=run, admission=lambda: OK)
    _wait()
    assert seen == ["dota_release_export"] and drr._S["result"] == "export failed (exit 2)"
    assert drr._S["tail"]["export"]["stderr"] == "boom"


def test_timeout_and_exceptions_are_reported_never_raised(fresh):
    def slow(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, 1)
    drr.start(run=slow, admission=lambda: OK)
    _wait()
    assert drr._S["result"].startswith("export timed out") and drr._S["running"] is False

    def bad(cmd, **kw):
        raise OSError("no python")
    drr.start(run=bad, admission=lambda: OK)
    _wait()
    assert drr._S["result"] == "OSError: no python"


def test_one_run_at_a_time_and_refused_under_memory_pressure(fresh):
    drr._S["running"] = True
    r = drr.start(run=lambda *a, **k: None, admission=lambda: OK)
    assert r["started"] is False and "already running" in r["reason"]
    drr._S["running"] = False
    r = drr.start(run=lambda *a, **k: None, admission=lambda: {"allowed": False, "reason": "memory pressure"})
    assert r["started"] is False and "memory" in r["reason"] and drr._S["running"] is False


@pytest.mark.parametrize("which", ["release", "legs"])
def test_the_children_wait_for_the_running_helper_job(fresh, monkeypatch, which):
    """Dec 23, 2026: this 600 MB export was the last large child that started on top of another one."""
    import dota_cal_run as dcr
    import membudget
    monkeypatch.setattr(membudget, "worker_headroom", lambda *a, **k: dict(OK))
    monkeypatch.setattr(dcr, "_S", dict(drr._S, tail={}))
    m, polled, seen = (drr if which == "release" else dcr), [], []
    first = membudget.take_turn("learning", 578)
    assert first.how == "turn"

    def pause(s):
        polled.append((m._S["step"], len(seen)))
        if len(polled) == 3:
            first.release()
    monkeypatch.setattr(membudget.job.__wrapped__, "__defaults__", (600, None, 5, pause, time.time))

    def run(cmd, **kw):
        seen.append(membudget.jobs()["dota-export"]["state"])
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")
    try:
        assert m.start(run=run, admission=lambda: OK)["started"] is True
        for _ in range(300):
            if not m._S["running"]:
                break
            time.sleep(0.01)
    finally:
        first.release()
    assert polled == [("waiting for its turn", 0)] * 3 and seen == ["running"] * 2 and m._S["result"] == "ok"
    # no turn for an hour: nothing runs, and the page says why
    monkeypatch.setattr(membudget, "job", lambda *a, **k: contextlib.nullcontext(None))
    m._S.update(running=True)
    m._run(run)
    assert len(seen) == 2 and "no room" in m._S["result"] and m._S["running"] is False


def test_endpoints_are_admin_only(site, fresh, monkeypatch):
    monkeypatch.setattr(server, "ADMIN_TOKEN", "tok123")
    calls = []
    monkeypatch.setattr(drr, "start", lambda: calls.append(1) or {"started": True})
    h = H("/admin/dota/release_run", headers={"Content-Length": "0"})
    h.do_POST()
    assert h.code == 403 and calls == []
    h = H("/admin/dota/release_run?token=tok123", headers={"Content-Length": "0"})
    h.do_POST()
    assert h.code == 403 and calls == []                             # header only, never a token in the URL
    h = H("/admin/dota/release_run", headers={"Content-Length": "0", "X-Admin-Token": "tok123"})
    h.do_POST()
    assert h.code == 200 and calls == [1]
    assert get("/admin/dota/release.json").code == 404
    b = get("/admin/dota/release.json", headers={"X-Admin-Token": "tok123"}).body()
    assert set(b) == {"run", "latest"} and b["latest"]["state"] in ("not_run", "ok", "unreadable")


def test_helpers_start_at_low_priority_without_code_between_fork_and_exec(monkeypatch):
    """The web process has many threads: preexec_fn can hang the start of a helper, and the request thread with it."""
    monkeypatch.setattr(drr.os, "name", "posix")
    assert drr.low(["python", "-m", "x"]) == ["nice", "-n", "10", "python", "-m", "x"]
    found = [p.name for p in drr.ROOT.glob("*.py") if "preexec_fn=" in p.read_text(encoding="utf-8", errors="replace")]
    assert not found, found
