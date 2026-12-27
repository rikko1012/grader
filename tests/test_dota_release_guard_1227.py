"""The Dota release check never submits, changes a fit, or follows a redirect."""
import json
import re
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from scripts import dota_release_guard as g
from tests.test_release_both import world, sh  # real local Git remote, fake Render


NOW = 1_800_000_000
ORIGIN = "https://github.com/rikko1012/grader.git"


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def status(due=0):
    failed = NOW + due - 21600
    return {"enabled": True, "supervisor": {"running": True, "started_at": iso(NOW-900)},
            "status": {"updated_at": iso(NOW-5),
                       "fit_state": {"state": "failed", "failed_at": failed,
                                     "failures": 16, "reason": "interrupted"},
                       "last_pass": {"finished_at": iso(NOW-30), "listed": {},
                                     "fit_backoff": {"failures": 16, "reason": "interrupted", "wait_s": 21600}}}}


@pytest.mark.parametrize("offset,expected", [(181, False), (180, True), (1, True),
                                              (0, True), (-599, True), (-600, False)])
@pytest.mark.parametrize("failed", [False, True])
def test_upcoming_or_late_even_if_nothing_is_listed(offset, expected, failed):
    doc = status(offset)
    if not failed:
        doc["status"]["fit_state"] = {"state": "ok", "ok_at": NOW + offset - 21600}
    assert g.status(doc, NOW) == ("due" if expected else "clear")


@pytest.mark.parametrize("changes", [
    {"failures": 0}, {"failures": True}, {"reason": "pressure"}, {"wait_s": True},
    {"wait_s": float('inf')}, {"wait_s": -1}, {"wait_s": 100000}, {"wait_s": "21600"}])
def test_no_guessed_retry(changes):
    doc = status()
    doc["status"]["last_pass"]["fit_backoff"].update(changes)
    assert g.status(doc, NOW) == "unknown"


@pytest.mark.parametrize("bad", [None, "2027-01-01", [], iso(NOW-151), iso(NOW+11), True])
def test_unknown_stale_update(bad):
    doc = status()
    doc["status"]["updated_at"] = bad
    assert g.status(doc, NOW) == "unknown"


@pytest.mark.parametrize("result", ["running", "ok", "error"])
def test_direct_progress_leads_minute_snapshot_until_publication(result):
    doc = status(-800)
    s = doc["status"]
    s["fit_attempts"] = [{"started_at": NOW-20, "result": result}]
    assert g.status(doc, NOW) == "active"
    s["fit_state"] = {"state": "ok", "ok_at": NOW-14}
    assert g.status(doc, NOW) == "active"
    s["last_pass"]["finished_at"] = iso(NOW-9)
    assert g.status(doc, NOW) == "clear"


def test_only_a_live_fit_on_this_server_counts():
    doc = status(-800)
    doc["status"]["fit_attempts"] = [{"started_at": NOW-901, "result": "running"}]
    assert g.status(doc, NOW) == "clear"
    doc["status"]["fit_state"] = {"state": "running", "started_at": NOW-45}
    assert g.status(doc, NOW) == "active"
    doc["supervisor"]["running"] = False
    assert g.status(doc, NOW) == "unknown"
    doc["enabled"] = False
    assert g.status(doc, NOW) == "clear"


def active():
    doc=status()
    doc["status"]["fit_state"]={"state":"running","started_at": NOW-60}
    return doc


def stub(monkeypatch, home, replies):
    (home/".admin_token").write_text("fake-operator-value", encoding="utf-8-sig")
    reads = []
    tick = [0]
    def read(path):
        assert path == home/".admin_token" and not (home/"ship.lock").exists()
        reads.append(tick[0])
        return replies[min(len(reads) - 1, len(replies)-1)]
    monkeypatch.setattr(g, "_read", read)
    monkeypatch.setattr(g, "time", SimpleNamespace(time=lambda:NOW, monotonic=lambda:tick[0],
                                                   sleep=lambda n:tick.__setitem__(0, tick[0]+n)))
    return reads


@pytest.mark.parametrize("origin", ["file:///repo", ORIGIN+".fork", "https://github.com/example/grader.git",
                                     "https://evil.invalid/rikko1012/grader.git"])
def test_other_projects_never_read_key(tmp_path, monkeypatch, origin):
    calls = stub(monkeypatch, tmp_path, [status(-800)])
    assert g.wait(tmp_path, origin) is False and not calls


@pytest.mark.parametrize("code", [200, 301, 302, 307, 401, 500])
def test_single_fixed_destination_no_leaks(tmp_path, monkeypatch, capsys, code):
    path = tmp_path/".admin_token"
    path.write_text("fake-operator-value", encoding="utf-8-sig")
    calls = []
    class Conn:
        def __init__(self, host, timeout):
            assert host == "propsgrader.com" and 0 < timeout <= 10
        def request(self, method, url, headers):
            assert headers["X-Admin-Token"] == "fake-operator-value"
            calls.append((method, url))
        def getresponse(self):
            return SimpleNamespace(status=code, read=lambda n:json.dumps(status()).encode())
        def close(self):
            calls.append("closed")
    monkeypatch.setattr(g.http.client, "HTTPSConnection", Conn)
    assert g._read(path) == (status() if code == 200 else None)
    assert calls == [("GET","/admin/dota/capture.json"), "closed"]
    out = capsys.readouterr()
    assert "fake-operator-value" not in out.out + out.err


def test_timed_out_or_bad_token_does_not_surface_credentials(tmp_path, monkeypatch, capsys):
    path = tmp_path/".admin_token"
    called = []
    def broken(*args, **kwargs):
        called.append(1)
        raise TimeoutError("fake-operator-value")
    monkeypatch.setattr(g.http.client, "HTTPSConnection", broken)
    for value in ("", "fake-operator-value\r\nx", "a"*4097, "fake-operator-value"):
        path.write_text(value)
        assert g.wait(tmp_path, ORIGIN) is False
    assert len(called) == 1
    out = capsys.readouterr()
    assert "fake-operator-value" not in out.out + out.err


def routed(world, monkeypatch, replies):
    reads = stub(monkeypatch, world.ops, replies)
    local = sh(world.repo, "remote", "get-url", "--push", "origin")
    monkeypatch.setattr(g, "_TRUSTED", re.compile(re.escape(local)))
    return reads


@pytest.mark.parametrize('flag', [[], ['--web-only']])
def test_release_waits_outside_lock_then_publishes_once(world, monkeypatch, flag):
    calls = routed(world,monkeypatch,[active(), active(), status(-800)])
    assert world.run(world.new,*flag)[0]==0
    assert calls == [0,30,60]
    assert sh(world.remote, "rev-parse", "main")==world.new
    assert sum(m == "POST" for m,u in world.render.calls)==int(not flag)
    assert world.run(world.new,*flag)[0]==0 and len(calls)==3


@pytest.mark.parametrize("docs,expected,warning", [
    ([active(),None], [0,30], "unavailable"),
    ([None], [0], "unavailable"),
    ([status()], [0], "is due"),
    ([active()], list(range(0,1200,30)), "reached 20 minutes"),
])
def test_advisory_cannot_gate_a_release(tmp_path, monkeypatch, capsys, docs, expected, warning):
    calls=stub(monkeypatch,tmp_path,docs)
    waited=g.wait(tmp_path,ORIGIN)
    assert calls==expected and waited==(len(calls)>1)
    assert warning in capsys.readouterr().out


@pytest.mark.parametrize("arg", ["--urgent", "--no-wait"])
def test_emergency_and_rollback_skip_the_check(world,monkeypatch,arg):
    calls=routed(world,monkeypatch,[active()])
    assert world.run(world.new,arg)[0]==0 and not calls
    assert world.run("--web-back",world.old)[0]==0 and not calls


def test_release_finishes_after_a_long_active_fit(world,monkeypatch):
    calls=routed(world,monkeypatch,[active()])
    code,out=world.run(world.new)
    assert code==0 and "20 minutes" in out and calls==list(range(0,1200,30))
    assert sh(world.remote, "rev-parse", "main")==world.new


def test_release_that_changed_while_waiting_wins(world,monkeypatch):
    routed(world,monkeypatch,[status()])
    other = world.commit("later")
    reads = []
    def race(path):
        reads.append(True)
        if len(reads) == 1:
            return active()
        sh(world.repo,"push","-q","origin","main")
        return status(-800)
    monkeypatch.setattr(g, "_read", race)
    code,out=world.run(world.new)
    assert code==2 and "main changed" in out
    assert sh(world.remote,"rev-parse","main")==other
    assert not world.render.calls
