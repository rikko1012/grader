"""scripts/release_both.py against a real local git remote and a fake Render: no network, no real deploy."""
import importlib.util
import json
import subprocess
import urllib.error
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location("release_both", Path(__file__).resolve().parents[1] / "scripts" / "release_both.py")
SECRET = "https://api.render.example/deploy/srv-x?key=TOPSECRETKEY"


def sh(cwd, *a):
    return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class Render:
    """web follows the remote's main; sports follows its hook. `stuck` services never leave the commit they run."""
    def __init__(self, remote, start):
        self.remote, self.live, self.stuck, self.hook_error, self.calls = remote, {"web": start, "sports": start}, set(), None, []

        self.web_samples, self.web_response = 0, None

    def http(self, url, method="GET"):
        self.calls.append((method, url))
        if method == "POST":
            if self.hook_error:
                raise self.hook_error
            assert url.startswith(SECRET + "&ref=")
            if "sports" not in self.stuck:
                self.live["sports"] = url.rsplit("ref=", 1)[1]
            return 200, b"{}"
        s = "sports" if "sports" in url else "web"
        if s == "web" and "web" not in self.stuck:
            self.live["web"] = sh(self.remote, "rev-parse", "main")
        payload = {"ok": True, "commit": self.live[s]}
        if s == "web":
            self.web_samples += 1
            payload["warm_start"] = {"finished": True}
            if self.web_response:
                return self.web_response(payload)
        return 200, json.dumps(payload).encode()


@pytest.fixture
def world(tmp_path, monkeypatch, capsys):
    remote, repo, ops = tmp_path / "remote.git", tmp_path / "repo", tmp_path / "ops"
    ops.mkdir()
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    for k, v in (("user.name", "t"), ("user.email", "t@example.invalid"), ("core.autocrlf", "false")):
        sh(repo, "config", k, v)
    sh(repo, "remote", "add", "origin", str(remote))

    def commit(text):
        (repo / "f.txt").write_text(text, encoding="utf-8")
        sh(repo, "add", "f.txt")
        sh(repo, "commit", "-q", "-m", text)
        return sh(repo, "rev-parse", "HEAD")
    old = commit("old")
    sh(repo, "push", "-q", "origin", "main")
    new = commit("new")
    monkeypatch.chdir(repo)
    monkeypatch.setenv("SCOUT_OPS_DIR", str(ops))
    monkeypatch.setenv("RENDER_DEPLOY_HOOK_SPORTS", SECRET)
    rb = importlib.util.module_from_spec(SPEC)
    SPEC.loader.exec_module(rb)
    render = Render(remote, old)
    monkeypatch.setattr(rb, "http", render.http)

    def run(*args):
        code = rb.main([*args, "--timeout", "0.3", "--every", "0.05"])
        out = capsys.readouterr()
        assert "TOPSECRET" not in out.out + out.err and not (ops / "ship.lock").exists()
        return code, out.out
    return type("W", (), dict(run=staticmethod(run), render=render, old=old, new=new, commit=staticmethod(commit), remote=remote, repo=repo, ops=ops))


def test_both_services_get_the_commit(world):
    code, out = world.run(world.new)
    assert code == 0 and "RELEASED: cs2-scout" in out and world.render.live == {"web": world.new, "sports": world.new}
    assert sh(world.remote, "rev-parse", "main") == world.new
    assert world.run(world.new)[0] == 0                         # again: nothing to push, no second deploy
    assert sum(m == "POST" for m, _ in world.render.calls) == 1


def test_web_only_leaves_the_sports_service_alone_and_names_what_it_misses(world, monkeypatch):
    monkeypatch.delenv("RENDER_DEPLOY_HOOK_SPORTS")               # not needed: nothing is sent there
    (world.repo / "sports" / "tests").mkdir(parents=True)
    for name in ("sports/a.py", "sports/tests/test_a.py"):
        (world.repo / name).write_text("x", encoding="utf-8")
        sh(world.repo, "add", name)
    new = world.commit("web and sports")
    code, out = world.run(new, "--web-only")
    assert code == 0 and world.render.live == {"web": new, "sports": world.old} and "RELEASED: cs2-scout" in out
    assert f"stays on {world.old[:9]} without: sports/a.py" in out and "test_a.py" not in out
    assert not [c for c in world.render.calls if c[0] == "POST"]


def test_only_health_pages_and_the_hook_are_called(world):
    world.run(world.new)
    assert {u.split("?")[0] for m, u in world.render.calls} == {
        "https://cs2-scout.onrender.com/health", "https://scout-sports-api.onrender.com/api/sports/health", SECRET.split("?")[0]}


@pytest.mark.parametrize("stuck", ["sports", "web"])
def test_one_that_does_not_come_up_prints_the_way_back_and_it_works(world, stuck):
    world.render.stuck = {stuck}
    code, out = world.run(world.new)
    assert code == 1 and "NOT RELEASED on " in out
    undo = next(x for x in out.splitlines() if "--web-back" in x or "--sports-back" in x).split("release_both.py ")[1]
    assert undo == f"--web-back {world.old}" + (f" --sports-back {world.old}" if stuck == "sports" else "")
    assert sum(m == "POST" for m, _ in world.render.calls) == int(stuck == "sports")
    world.render.stuck = set()
    code, out = world.run(*undo.split())
    head = sh(world.remote, "rev-parse", "main")
    assert code == 0 and world.render.live == {"web": head, "sports": world.old}
    assert sh(world.remote, "show", "main:f.txt") == "old" and sh(world.remote, "rev-parse", "main~1") == world.new   # no history lost


def test_sports_going_back_waits_for_the_exact_commit(world):
    world.run(world.new)
    world.render.stuck = {"sports"}
    assert world.run("--sports-back", world.old)[0] == 1        # still on the newer commit, which contains the old one


def test_a_refused_hook_names_no_address_and_prints_the_way_back(world):
    world.render.hook_error = urllib.error.HTTPError(SECRET, 404, "gone " + SECRET, {}, None)
    code, out = world.run(world.new)
    assert code == 1 and "answered 404" in out and f"--web-back {world.old}" in out
    world.render.hook_error = OSError(SECRET)
    assert "could not be reached (OSError)" in world.run(world.new)[1]
    world.render.hook_error = None
    assert world.run(world.new)[0] == 0                         # the same command finishes the job


def test_nothing_is_pushed_when_main_moved_or_the_hook_is_missing(world, monkeypatch):
    monkeypatch.delenv("RENDER_DEPLOY_HOOK_SPORTS")
    code, out = world.run(world.new)
    assert code == 2 and "is not set" in out and sh(world.remote, "rev-parse", "main") == world.old
    monkeypatch.setenv("RENDER_DEPLOY_HOOK_SPORTS", SECRET)
    sh(world.repo, "checkout", "-q", "-b", "other", world.old)
    other = world.commit("other")
    sh(world.repo, "push", "-q", "origin", f"{other}:main")
    code, out = world.run(world.new)
    assert code == 2 and "main has moved on" in out and sh(world.remote, "rev-parse", "main") == other
    code, out = world.run(world.old)
    assert code == 2 and "already past" in out


def test_a_running_release_is_not_interrupted(world, capsys):
    (world.ops / "ship.lock").mkdir()
    rb = importlib.util.module_from_spec(SPEC)
    SPEC.loader.exec_module(rb)
    rb.http = world.render.http
    assert rb.main([world.new, "--timeout", "0.1", "--every", "0.05"]) == 2
    assert "another release is running" in capsys.readouterr().out
    assert sh(world.remote, "rev-parse", "main") == world.old and (world.ops / "ship.lock").exists()


def test_cold_web_keeps_the_previous_sports_worker_until_ready(world):
    def warming(payload):
        if payload["commit"] == world.new and world.render.web_samples <= 3:
            assert not any(m == "POST" for m, _ in world.render.calls)
            assert (world.ops / "ship.lock").exists()
            payload["warm_start"] = {"finished": False}
        return 200, json.dumps(payload).encode()

    world.render.web_response = warming
    assert world.run(world.new)[0] == 0
    assert world.render.web_samples >= 4
    assert sum(m == "POST" for m, _ in world.render.calls) == 1


@pytest.mark.parametrize("change", [
    {"ok": False}, {"warm_start": {"finished": False}}, {"warm_start": None},
    {"warm_start": {"finished": "false"}}, {"warm_start": {}}, {"warm_start": "bad"},
])
def test_cold_or_bad_health_never_rolls_the_second_service(world, change):
    def bad(payload):
        if payload["commit"] == world.new:
            payload.update(change)
        return 200, json.dumps(payload).encode()

    world.render.web_response = bad
    code, out = world.run(world.new)
    assert code == 1 and "--web-back" in out and "--sports-back" not in out
    assert not any(m == "POST" for m, _ in world.render.calls)
    assert world.render.live["sports"] == world.old
    world.render.web_response = None
    assert world.run(world.new)[0] == 0
    assert sum(m == "POST" for m, _ in world.render.calls) == 1


def test_external_release_during_warmup_cannot_trigger_old_hook_or_undo_newer_work(world):
    later = world.commit("later")

    def superseded(payload):
        if payload["commit"] == world.new:
            sh(world.repo, "push", "-q", "origin", f"{later}:main")
        return 200, json.dumps(payload).encode()

    world.render.web_response = superseded
    code, out = world.run(world.new)
    assert code == 1 and "main" in out and "--web-back" not in out
    assert sh(world.remote, "rev-parse", "main") == later
    assert not any(m == "POST" for m, _ in world.render.calls)
