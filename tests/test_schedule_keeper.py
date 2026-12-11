import importlib.util
import io
import json
import pathlib
import urllib.error

import re

import pytest

_root = pathlib.Path(__file__).resolve().parents[1]
_p = _root / "scripts" / "schedule_keeper.py"
_spec = importlib.util.spec_from_file_location("schedule_keeper", _p)
sk = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sk)

T0 = sk._ts("2026-12-11T08:00:00Z")
quiet = lambda *_: None


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setenv("GITHUB_TOKEN", "ghs_SECRETVALUE")


def run(at, branch="main", rid=1):
    return {"id": rid, "created_at": at, "head_branch": branch, "status":"queued"}


# --- due / history -----------------------------------------------------------

def test_never_run_is_due():
    assert sk.due(None, 300, T0)


def test_recent_run_any_event_blocks_dispatch():
    runs = [run("2026-12-11T07:58:00Z"), run("2026-12-11T07:40:00Z")]
    assert not sk.due(sk.last_start(runs), 300, T0)


def test_branch_runs_do_not_postpone_main():
    runs = [run("2026-12-11T07:59:00Z", branch="claude/test"),
            run("2026-12-11T07:50:00Z")]
    assert sk.last_start(runs) == sk._ts("2026-12-11T07:50:00Z")
    assert sk.due(sk.last_start(runs), 300, T0)


def test_slack_and_hourly():
    assert sk.due(sk._ts("2026-12-11T07:55:15Z"), 300, T0)
    assert not sk.due(sk._ts("2026-12-11T07:56:00Z"), 300, T0)
    last = sk._ts("2026-12-11T07:17:00Z")
    assert not sk.due(last, 3600, T0)
    assert sk.due(last, 3600, sk._ts("2026-12-11T08:17:00Z"))


# --- _req never raises on transport faults -----------------------------------

@pytest.mark.parametrize("exc", [
    urllib.error.URLError("reset"), TimeoutError(), ConnectionResetError(),
    OSError("net down"),
])
def test_req_transport_errors_return_zero(monkeypatch, exc):
    def boom(*a, **k):
        raise exc
    monkeypatch.setattr(sk.urllib.request, "urlopen", boom)
    assert sk._req("GET", "/x") == (0, {})


def test_req_invalid_json_returns_zero(monkeypatch):
    class R(io.BytesIO):
        status = 200
        def __enter__(self): return self
        def __exit__(self, *a): return False
    monkeypatch.setattr(sk.urllib.request, "urlopen", lambda *a, **k: R(b"<html>"))
    assert sk._req("GET", "/x") == (0, {})


def test_req_query_uses_main_branch(monkeypatch):
    seen = []
    monkeypatch.setattr(sk, "_req", lambda m, p, b=None: (seen.append(p), (200, {"workflow_runs": []}))[1])
    sk._runs("hardrock-collector.yml")
    assert "branch=main" in seen[0]


# --- tick survives faults and next tick runs ---------------------------------

def test_tick_read_failure_never_dispatches(monkeypatch):
    calls = []
    monkeypatch.setattr(sk, "_req", lambda m, p, b=None: (calls.append(m), (0, {}))[1])
    out = sk.tick(T0, log=quiet)
    assert set(out.values()) == {"read_failed"}
    assert set(calls) == {"GET"}


def test_tick_malformed_body_is_read_failure(monkeypatch):
    monkeypatch.setattr(sk, "_req", lambda m, p, b=None: (200, {"workflow_runs": "oops"}))
    assert set(sk.tick(T0, log=quiet).values()) == {"read_failed"}


def test_tick_unexpected_error_then_next_tick_dispatches(monkeypatch):
    state = {"n": 0}

    def flaky(m, p, b=None):
        state["n"] += 1
        if state["n"] == 1:
            raise RuntimeError("surprise")
        if m == "GET":
            return 200, {"workflow_runs": []}
        return 204, {}

    monkeypatch.setattr(sk, "_req", flaky)
    first = sk.tick(T0, log=quiet)
    assert first["hardrock-collector.yml"] == "error"
    second = sk.tick(T0 + 60, log=quiet)
    assert second["hardrock-collector.yml"] == "dispatched"


def test_tick_dispatches_only_due_targets(monkeypatch):
    runs = {"hardrock-collector.yml": [run("2026-12-11T07:50:00Z")],
            "sport-history-backfill.yml": [run("2026-12-11T07:30:00Z")]}
    posts = []

    def fake(m, p, b=None):
        wf = p.split("/")[3]
        if m == "GET":
            return 200, {"workflow_runs": runs[wf]}
        posts.append((wf, b))
        return 204, {}

    monkeypatch.setattr(sk, "_req", fake)
    out = sk.tick(T0, log=quiet)
    assert posts == [("hardrock-collector.yml", {"ref": "main"})]
    assert out["sport-history-backfill.yml"] == "not_due"


# --- handoff -----------------------------------------------------------------

class Clock:
    def __init__(self, t): self.t = t
    def __call__(self): return self.t
    def sleep(self, s): self.t += s


def test_handoff_first_try():
    posts = []
    sk_req = sk._req
    try:
        sk._req = lambda m, p, b=None: (posts.append(p), (204, {}))[1]
        c = Clock(T0)
        assert sk.handoff("99", log=quiet, sleep=c.sleep, clock=c)
        assert len(posts) == 1
    finally:
        sk._req = sk_req


def test_handoff_retries_transient_then_succeeds(monkeypatch):
    codes = iter([503, 0, 204])
    posts = []

    def fake(m, p, b=None):
        if m == "GET":
            return 200, {"workflow_runs": [run("2026-12-11T07:00:00Z", rid=99)]}
        posts.append(p)
        return next(codes), {}

    monkeypatch.setattr(sk, "_req", fake)
    c = Clock(T0)
    assert sk.handoff("99", log=quiet, sleep=c.sleep, clock=c)
    assert len(posts) == 3


def test_ambiguous_post_confirmed_no_second_successor(monkeypatch):
    posts = []
    c = Clock(T0)

    def fake(m, p, b=None):
        if m == "POST":
            posts.append(p)
            return 0, {}  # timed out, but the run was actually created
        succ = {"id": 100, "created_at": "2026-12-11T08:00:02Z", "head_branch": "main", "status":"queued"}
        own = {"id": 99, "created_at": "2026-12-11T02:00:00Z", "head_branch": "main"}
        return 200, {"workflow_runs": [succ, own]}

    monkeypatch.setattr(sk, "_req", fake)
    assert sk.handoff("99", log=quiet, sleep=c.sleep, clock=c)
    assert len(posts) == 1


def test_own_run_is_not_a_successor(monkeypatch):
    monkeypatch.setattr(sk, "_req", lambda m, p, b=None: (
        200, {"workflow_runs": [run("2026-12-11T08:00:30Z", rid=99)]}))
    assert not sk.successor_exists(T0, "99")


@pytest.mark.parametrize('change',[
    {'status':'completed','conclusion':'cancelled'},
    {'status':'completed','conclusion':'failure'},
    {'id':None}, {'created_at':'invalid'}, {'head_branch':'another-branch'},
])
def test_stopped_or_invalid_successor_does_not_end_keeper_chain(monkeypatch,change):
    candidate=run('2026-12-11T08:00:02Z',rid=100)
    candidate.update(change)
    monkeypatch.setattr(sk,'_req',lambda *a,**kw:(200,{'workflow_runs':[candidate]}))
    assert not sk.successor_exists(T0,'99')


def test_handoff_bounded_and_reports_stop(monkeypatch):
    posts, logs = [], []

    def fake(m, p, b=None):
        if m == "GET":
            return 503, {}
        posts.append(p)
        return 503, {}

    monkeypatch.setattr(sk, "_req", fake)
    c = Clock(T0)
    assert not sk.handoff("99", log=logs.append, sleep=c.sleep, clock=c)
    assert len(posts) == sk.HANDOFF_TRIES
    assert any("CHAIN STOPPED" in l for l in logs)
    # retries fit inside the job's reserved time (355 min limit - RUN_S loop)
    assert c.t - T0 < 20 * 60


def test_main_loop_plus_handoff_fits_timeout():
    text = (_root / ".github/workflows/schedule-keeper.yml").read_text()
    timeout_min = int(re.search(r"timeout-minutes:\s*(\d+)", text).group(1))
    assert timeout_min * 60 >= sk.RUN_S + sk.TICK_S + 20 * 60
    assert re.search(r"cancel-in-progress:\s*false", text)
    assert "actions: write" in text


def test_token_never_logged(monkeypatch, capsys):
    monkeypatch.setattr(sk, "_req", lambda *a, **k: (204, {"workflow_runs": []}))
    sk.tick(T0)
    c = Clock(T0)
    sk.handoff("99", sleep=c.sleep, clock=c)
    assert "SECRETVALUE" not in capsys.readouterr().out
