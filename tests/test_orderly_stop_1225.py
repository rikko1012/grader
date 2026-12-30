"""Dec 25 2026: a restart that Render asked for (a saved setting, a restart by hand, its own maintenance) is no alarm; a crash, a process the
system killed and a site Render restarted because it had stopped answering are told as before (orderly_stop.py, start_order, site_watch.boot).

LIFE is one life of the website's process with the real parts of its start and its stop: real signals, a real web server, a real disk. It
runs on the code before the change too, where the orderly restarts below are told. The last test here starts the real server.py."""
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

import site_watch as sw
import start_order

try:
    import orderly_stop
except ImportError:                     # the code before the change: the tests of the course of things still run, and fail
    orderly_stop = None

ROOT = Path(__file__).resolve().parents[1]
linux = pytest.mark.skipif(os.name != "posix", reason="Render stops a Linux process with SIGTERM")

LIFE = r'''
import json, os, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
root, folder, how = sys.argv[1:4]
sys.path.insert(0, root)
import start_order, site_watch, board_handoff
try:
    import orderly_stop as note
except ImportError:
    note = None
if note:
    note.begin(folder)
start_order.on_signal()
if how == "dies early":
    os._exit(1)


class Site(BaseHTTPRequestHandler):
    def do_GET(self):
        if note and not hangs:
            note.answered()
        if hangs:
            time.sleep(60)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *a):
        pass


hangs = how == "hangs"
srv = ThreadingHTTPServer(("127.0.0.1", 0), Site)
srv.daemon_threads = True
if note:
    note.door(srv.server_address[1])
    if how != "young":
        note._ME["born"] -= 3600                          # it has been up for an hour
        note.answered()
    if how == "had stopped answering":
        note._ME["answered"] -= 70
    if how == "answers again":                            # Render had already decided when it woke up
        note._ME["answered"] -= 70
        note.answered()
    if how == "system killed a helper":
        note._ME["kills"], note._kills = 0, lambda: 1


def serve():
    try:
        srv.serve_forever()
    finally:
        start_order.ASKED.put("the server loop ended")


threading.Thread(target=serve, daemon=True).start()
if how != "asked before it is noted":
    site_watch.boot(SimpleNamespace(STATS={"since": time.time()}))
if how in ("slow stop", "never ends"):
    board_handoff.save = lambda *a: time.sleep(60)
    if how == "never ends":
        start_order.SAVE_S = 60.0
else:
    board_handoff.save = lambda *a: []
if how == "splits off a child":
    pid = os.fork()
    if not pid:
        start_order.wait_for_stop()
        time.sleep(1)
        os._exit(0)
    time.sleep(.5)
    os.kill(pid, 15)
    os.waitpid(pid, 0)
print("ready", srv.server_address[1], flush=True)
if how == "loop ends":
    threading.Timer(.2, srv.shutdown).start()
start_order.wait_for_stop()
start_order.stop(None, folder)
'''


def life(folder, how="", sig=signal.SIGTERM, then_kill=None):
    """One process from its start to its end. -> seconds from the signal to the end"""
    env_ = {**{k: v for k, v in os.environ.items() if not k.startswith("SCOUT_SITE")}, "CS2_DATA_DIR": str(folder), "RENDER_GIT_COMMIT": "aaa"}
    p = subprocess.Popen([sys.executable, "-c", LIFE, str(ROOT), str(folder), how], stdout=subprocess.PIPE, env=env_, cwd=ROOT)
    try:
        if how == "dies early":
            return p.wait(60)
        assert p.stdout.readline().startswith(b"ready"), how
        t0 = time.time()
        if how != "loop ends":
            p.send_signal(sig)
        if then_kill:
            with pytest.raises(subprocess.TimeoutExpired):
                p.wait(then_kill)
            p.kill()
        p.wait(20)
        return time.time() - t0
    finally:
        p.kill()
        p.wait()


def record(folder):
    """(how many restarts the owner is told about, the private lines about restarts) as they stand on the disk"""
    doc = json.loads((Path(folder) / "site_watch.json").read_text(encoding="utf-8"))
    return sum(e["kind"] == "wrong" for e in doc["log"]), [e["text"] for e in doc["log"] if e["kind"] == "restart"]


@linux
def test_a_restart_that_render_asked_for_is_not_told_and_a_killed_one_is(tmp_path):
    assert life(tmp_path) < 5.5, "asked to stop, as when the owner saves a setting"
    life(tmp_path, sig=signal.SIGKILL)                    # started without a word, then killed the way the kernel does it
    told, lines = record(tmp_path)
    assert told == 0 and len(lines) == 1 and "saved setting" in lines[0]
    life(tmp_path, sig=signal.SIGKILL)
    assert record(tmp_path)[0] == 1 and "Nobody had asked it to stop" in record(tmp_path)[1][-1]
    life(tmp_path)
    told, lines = record(tmp_path)
    assert told == 2 and lines[-1].startswith("The site restarted without a release"), "every one of them, as loudly as before"
    life(tmp_path)
    assert record(tmp_path)[0] == 2, "and the orderly one after two kills adds nothing"


@linux
@pytest.mark.parametrize("how", ["never ends", "slow stop", "young"])
def test_the_note_is_on_the_disk_before_anything_slow(tmp_path, how):
    """never ends: Render waits and then kills it. The stop was asked for all the same."""
    took = life(tmp_path, how, then_kill=2 if how == "never ends" else None)
    assert took < 6
    life(tmp_path, sig=signal.SIGKILL)
    assert record(tmp_path)[0] == 0 and len(record(tmp_path)[1]) == 1


@linux
@pytest.mark.parametrize("how, why", [
    ("hangs", "did not answer the health check"), ("had stopped answering", "had not been answering"), ("answers again", "had not been answering"),
    ("system killed a helper", "killed one of its processes"), ("loop ends", "Nobody had asked it to stop")])
def test_what_is_not_proven_orderly_is_told(tmp_path, how, why):
    """Render restarts a site that has not answered for a minute, and it asks that one to stop in the same way."""
    assert life(tmp_path, how) < 6, "a doubt never holds the stop up"
    life(tmp_path, sig=signal.SIGKILL)
    told, lines = record(tmp_path)
    assert told == 1 and why in lines[-1]


@linux
def test_a_start_that_dies_early_has_used_the_note_up(tmp_path):
    """The owner saves a setting that breaks the start: it dies before it is noted, again and again, until one start works."""
    life(tmp_path)
    life(tmp_path, "dies early")
    life(tmp_path)
    assert record(tmp_path)[0] == 1


@linux
def test_two_settings_saved_one_after_the_other(tmp_path):
    life(tmp_path)
    life(tmp_path, "asked before it is noted")
    life(tmp_path)
    told, lines = record(tmp_path)
    assert told == 0 and len(lines) == 1


@linux
def test_a_child_that_inherited_the_handler_leaves_no_note(tmp_path):
    life(tmp_path, "splits off a child", sig=signal.SIGKILL)
    assert not (tmp_path / "site_stop.json").exists()
    life(tmp_path, sig=signal.SIGKILL)
    assert record(tmp_path)[0] == 1, "the website itself was killed, whoever else was asked to stop"


# -------------------------------------------------------------------------------------------------- the note, on every machine

@pytest.fixture
def me(monkeypatch, tmp_path):
    # Never seed the fictitious process from the real Linux cgroup. Its
    # existing counter is unrelated to this test's memory.events file.
    monkeypatch.setattr(orderly_stop, "EVENTS", str(tmp_path / "memory.events"))
    monkeypatch.setattr(orderly_stop, "_ME", {**orderly_stop._ME, "born": time.monotonic(), "asked": False, "before": None, "answered": None,
                                              "stumbled": None, "killed": None, "kills": None})
    monkeypatch.setattr(orderly_stop, "_WRITTEN", orderly_stop.threading.Event())
    orderly_stop.begin(tmp_path)
    return orderly_stop


def test_the_note_is_read_once_and_counts_only_for_its_own_process(me, tmp_path):
    me.asked()
    me.wait(5)
    assert me.begin(tmp_path)["ids"] == [me.ID] and not (tmp_path / me.NAME).exists()
    assert me.doubt_about(me.ID) == "" and me.doubt_about("another") is None and me.doubt_about(None) is None
    assert me.begin(tmp_path) is None and me.doubt_about(me.ID) is None, "never twice"


@pytest.mark.parametrize("raw", ["", "{", "[]", "{}", '{"ids": "x", "doubt": ""}', '{"ids": [], "doubt": ""}', '{"ids": ["x"]}', '{"ids": ["x"], "doubt": null}', "\x00"])
def test_a_damaged_note_proves_nothing_and_is_taken_away(me, tmp_path, raw):
    (tmp_path / me.NAME).write_text(raw, encoding="utf-8")
    assert me.begin(tmp_path) is None and me.doubt_about("x") is None and not (tmp_path / me.NAME).exists()


def test_a_disk_that_takes_no_note_never_stops_the_stop(me, monkeypatch):
    monkeypatch.setattr(orderly_stop.os, "fsync", lambda fd: (_ for _ in ()).throw(OSError("full")))
    me.asked()
    t0 = time.time()
    me.wait(5)
    assert time.time() - t0 < 2 and not me._ME["path"].exists()
    monkeypatch.setitem(me._ME, "path", None)             # a PC without the service's disk
    monkeypatch.setitem(me._ME, "asked", False)
    me.asked()
    assert me._ME["asked"] is False


def test_a_steady_health_check_leaves_no_doubt(me, monkeypatch):
    now = [10_000.0]
    monkeypatch.setattr(orderly_stop.time, "monotonic", lambda: now[0])
    me._ME["born"] = 0.0
    assert me._seen_doubt(), "up for hours and never asked"
    for _ in range(60):                                   # Render asks every four seconds (35 answers in 135 s on Dec 25)
        now[0] += 4
        me.answered()
    assert me._seen_doubt() == ""
    me.stumbled()
    assert "health check" in me._seen_doubt()
    now[0] += me.LATELY_S
    me.answered()
    assert "health check" in me._seen_doubt(), "three minutes without one question is a gap"
    for _ in range(50):
        now[0] += 4
        me.answered()
    assert me._seen_doubt() == ""


def test_the_kernels_kills_are_counted_from_its_own_file(me, monkeypatch, tmp_path):
    f = tmp_path / "memory.events"
    monkeypatch.setattr(me, "EVENTS", str(f))
    assert me._kills() is None
    f.write_text("low 0\nhigh 0\nmax 4\noom 1\noom_kill 1\noom_group_kill 0\n")
    me.look()
    assert me._kills() == 1 and me._ME["killed"] is None, "what was there before says nothing"
    f.write_text("oom 2\noom_kill 2\n")
    me.look()
    assert me._ME["killed"] is not None and "killed" in me._seen_doubt()


def test_the_server_reads_the_note_before_anything_heavy_and_counts_its_health_answers():
    src = (ROOT / "server.py").read_text(encoding="utf-8")
    assert src.index("orderly_stop.begin(") < src.index("start_order.on_signal()") < src.index("import cpumap") < src.index("import cs2_scout")
    assert src.index('"orderly_stop").door(') > src.index("srv = ThreadingHTTPServer((HOST, PORT), Handler)")
    route = src.index('if u.path == "/health":')
    assert 0 < src.index('"orderly_stop").answered()') - route < 100
    assert start_order.SAVE_S + start_order.LAST_ANSWERS_S <= 5


# ------------------------------------------------------------------------------------------------------------- the real server

ALONE = """
import socket
_connect = socket.socket.connect
def connect(self, address):
    if isinstance(address, tuple) and address[0] not in ("127.0.0.1", "::1", "localhost"):
        raise OSError("no network in tests")
    return _connect(self, address)
socket.socket.connect = connect
def nowhere(host, *a, _real=socket.getaddrinfo, **k):
    if host not in (None, "", "127.0.0.1", "::1", "localhost", "0.0.0.0"):
        raise OSError("no network in tests")
    return _real(host, *a, **k)
socket.getaddrinfo = nowhere
"""


@linux
def test_the_real_server_stopped_and_killed(tmp_path):
    """python server.py three times on one disk: asked to stop, killed, killed. Only what follows a kill is told."""
    disk, site = tmp_path / "disk", tmp_path / "site"
    disk.mkdir()
    site.mkdir()
    (site / "sitecustomize.py").write_text(ALONE)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env_ = {k: v for k, v in os.environ.items() if not k.startswith(("RENDER", "RAILWAY", "SCOUT_SITE"))}
    env_.update(CS2_DATA_DIR=str(disk), RENDER_GIT_COMMIT="aaa", PORT=str(port), PRELOAD="0", PYTHONPATH=str(site), PYTHONIOENCODING="utf-8")
    told = []
    for sig in (signal.SIGTERM, signal.SIGKILL, signal.SIGKILL):
        began, up = time.time(), False
        with open(tmp_path / "out.txt", "wb") as log:
            p = subprocess.Popen([sys.executable, "server.py"], cwd=ROOT, env=env_, stdout=log, stderr=log)
        try:
            while time.time() - began < 90 and p.poll() is None and not up:
                time.sleep(.5)
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as r:
                        seen = json.loads((disk / "site_watch.json").read_text(encoding="utf-8"))
                        up = r.status == 200 and seen["boot"]["since"] > began      # its own record, not the one of the process before
                except (OSError, ValueError, KeyError):
                    pass
            assert up, (tmp_path / "out.txt").read_text(encoding="utf-8", errors="replace")[-3000:]
            told.append(record(disk)[0])
            p.send_signal(sig)
            assert p.wait(15) == (0 if sig == signal.SIGTERM else -9)
        finally:
            p.kill()
            p.wait()
    assert told == [0, 0, 1], record(disk)
