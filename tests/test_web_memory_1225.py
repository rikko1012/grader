"""memory-1225: a failed read lets go of the boards its callers held, and the web process starts with a memory library that gives room
back (web_allocator.py). The numbers come from scripts/web_memory_bench.py."""
import gc
import os
import re
import subprocess
import sys
import threading
import time
import weakref
from pathlib import Path

import pytest

import memmap
import server
import spent
import web_allocator as wa
import workspace_api

ROOT = Path(server.__file__).parent


class Board(list):
    """Stands for the parsed rows a caller holds in a variable while he asks for something else."""


class Down(Exception):
    pass


@pytest.fixture
def no_cleaner():
    """Only what nobody holds any more leaves: a ring of objects would stay, as it did on the live site for up to an hour."""
    gc.collect()
    gc.disable()
    yield
    gc.enable()
    server._RESULTS.clear()


def ask(key, compute, seen, **kw):
    board = Board([1])
    seen.append(weakref.ref(board))
    try:
        server.shared(key, compute, **kw)
    except Down as e:
        return str(e)


def fail():
    raise Down("board.json")


def test_a_failed_read_does_not_keep_its_callers_boards(no_cleaner):
    seen = []
    assert ask("t1", fail, seen) == "board.json"               # the one who computes
    assert ask("t1", fail, seen) == "board.json"               # the kept failure, handed to the next ones for two seconds
    assert ask("t1", fail, seen) == "board.json"
    server._RESULTS.clear()                                    # what the store itself does when the two seconds are over
    assert [r() for r in seen] == [None] * 3


@pytest.mark.parametrize("path", ["member", "refresh", "discovery"])
def test_failure_telemetry_does_not_own_the_waiter_or_its_board(no_cleaner, monkeypatch, path):
    """The cache can own a traceback for two seconds. That traceback must never own its event."""
    import membudget
    monkeypatch.setenv("SCOUT_ONE_HEAVY", "1")
    monkeypatch.setenv("SCOUT_WEB_HEADROOM", "1")
    monkeypatch.setattr(membudget, "process_memory", lambda: {
        "container_limit_mb": 4295, "container_anon_mb": 1024, "container_mb": 1100})
    key = ("ws_sports", "nba", path)
    boards = []

    def broken():
        board = Board([1])
        boards.append(weakref.ref(board))
        raise Down("board reader unavailable")

    def attempt():
        ev = server._INFLIGHT[key] = threading.Event()
        if path == "member":
            try:
                server._lead(key, broken, 60, ev)
            except Down:
                pass
        elif path == "refresh":
            server._lead_quietly(key, broken, 60, ev, 10)
        else:
            server._discover_quietly(key, broken, 60, ev, 10)
        assert ev.is_set() and isinstance(ev.failed, Down)
        ref = weakref.ref(ev)
        del ev  # Do not retain the waiter in the frame of the test harness.
        return ref

    event = attempt()
    assert key not in server._INFLIGHT and event() is None
    assert len(boards) == 1 and boards[0]() is not None
    server._RESULTS.pop(("!fail", key))
    assert boards[0]() is None


def test_nor_those_of_the_callers_who_waited_for_it(no_cleaner):
    seen, said, go = [], [], threading.Event()

    def slow():
        go.wait(10)
        raise Down("away")
    ts = [threading.Thread(target=lambda: said.append(ask("t2", slow, seen))) for _ in range(6)]
    for t in ts:
        t.start()
    while len(seen) < 6:
        time.sleep(.01)
    time.sleep(.1)
    go.set()
    for t in ts:
        t.join(10)
    server._RESULTS.clear()
    assert said == ["away"] * 6 and [r() for r in seen] == [None] * 6


def test_nor_a_refresh_behind_a_reader(no_cleaner, capfd):
    held = []

    def refresh():
        board = Board([2])
        held.append(weakref.ref(board))
        raise Down("away")
    server.shared("t3", lambda: (200, b"old"), ttl=0, stale=60)
    assert server.shared("t3", refresh, ttl=0, stale=60) == (200, b"old")
    end = time.time() + 10
    while ("t3" in server._INFLIGHT or not held) and time.time() < end:
        time.sleep(.01)
    time.sleep(.2)
    server._RESULTS.clear()
    assert held[0]() is None and "Down: away" in capfd.readouterr().err


def test_the_error_itself_is_the_same_one_with_its_way_through_the_code(no_cleaner):
    with pytest.raises(Down, match="board.json") as e:
        server.shared("t4", fail)
    assert "fail" in [t.name for t in e.traceback]
    with pytest.raises(Down) as again:
        server.shared("t4", fail)
    assert again.value is e.value
    assert server.shared("t5", lambda: (503, b"busy")) == (503, b"busy") == server.shared("t5", lambda: 1 / 0)       # an answer that failed, handed on


def test_a_hit_rate_row_that_fails_does_not_keep_the_board(no_cleaner, monkeypatch, capfd):
    monkeypatch.setattr(workspace_api, "_history", lambda *a, **k: fail())
    monkeypatch.setattr(workspace_api, "_HITS_DOC", {"key": None, "body": b"", "at": 0.0, "ttl": 0})
    monkeypatch.setitem(workspace_api._HITS_FILL, "logged", None)
    items = Board([(("prizepicks", "1"), {"line": 1.5, "nick": "x", "prop": "kills"})])
    held = weakref.ref(items)
    body, complete, missing = workspace_api._hits_pass(None, items, ("k",), False, 5)
    del items
    assert (body, complete, missing) == (b'{"rows":{},"complete":true}', True, 1) and "Down: board.json" in capfd.readouterr().err
    assert held() is None


def test_equal_parts_leave_no_table_behind(no_cleaner):
    rows = [{"scout": {"a": [1, 2, {"b": str(i % 7)}]}, "x": ["same", "text"]} for i in range(500)]
    was = repr(rows)
    assert repr(spent.equal(rows)) == was
    assert not [o for o in gc.get_objects() if getattr(o, "__qualname__", "") == "equal.<locals>.walk"]


# ------------------------------------------------------------------------------------------------------------ the memory library
class Again(Exception):
    pass


SAYS = {"code": 0, "text": "good\n"}


@pytest.fixture
def there(monkeypatch):
    monkeypatch.setattr(wa, "library", lambda: "/lib/jemalloc.so.2")
    monkeypatch.setattr(wa, "STATE", {"on": False, "why": "not asked"})
    calls = []

    def execve(path, args, env):
        calls.append((path, args, env))
        raise Again

    def run(cmd, env, **kw):
        calls.append(("trial", cmd, env))
        return subprocess.CompletedProcess(cmd, SAYS["code"], SAYS["text"], "")
    monkeypatch.setitem(SAYS, "code", 0)
    return calls, run, execve


def test_it_starts_itself_once_more_with_the_same_arguments(there):
    calls, run, execve = there
    env = {"PATH": "/bin", "PORT": "8000"}
    with pytest.raises(Again):
        wa.start(env, run, execve)
    (_, _, tried), (path, args, new) = calls
    assert path == sys.executable and args == [sys.executable, *sys.orig_argv[1:]]
    assert new == {**env, "PYTHONMALLOC": "malloc", "LD_PRELOAD": "/lib/jemalloc.so.2", "MALLOC_CONF": wa.CONF, wa.MARK: "1"}
    assert tried == {k: v for k, v in new.items() if k != wa.MARK} and env == {"PATH": "/bin", "PORT": "8000"}
    wa.start(new, run, execve)                                 # the second start: never a third, and nothing left for the helper processes
    assert len(calls) == 2 and new == env


@pytest.mark.parametrize("value", ["0", "off", "No", " false "])
def test_the_switch_leaves_everything_as_before(there, value):
    env = {"SCOUT_JEMALLOC": value}
    wa.start(env, *there[1:])
    assert there[0] == [] and env == {"SCOUT_JEMALLOC": value} and wa.STATE == {"on": False, "why": "switched off"}


def test_without_the_library_or_with_another_setting_it_starts_as_before(there, monkeypatch):
    for k in wa.OURS:
        wa.start({k: "x"}, *there[1:])
        assert wa.STATE["why"] == "another setting is there"
    monkeypatch.setattr(wa, "library", lambda: None)
    wa.start({}, *there[1:])
    assert there[0] == [] and wa.STATE["why"] == "library not installed"


@pytest.mark.parametrize("code, says", [(1, ""), (-11, "good\n"), (0, "")])
def test_a_trial_that_does_not_work_starts_as_before(monkeypatch, there, code, says):
    calls, run, execve = there
    monkeypatch.setitem(SAYS, "code", code)
    monkeypatch.setitem(SAYS, "text", says)
    wa.start({}, run, execve)
    assert [c[0] for c in calls] == ["trial"] and wa.STATE["why"] == "the trial did not work"


def test_a_trial_that_hangs_or_a_start_that_is_refused_goes_on(there):
    def hangs(*a, **k):
        raise subprocess.TimeoutExpired("x", 20)

    def refused(*a):
        raise OSError("no")
    wa.start({}, hangs, there[2])
    assert wa.STATE["why"] == "the trial did not work"
    wa.start({}, there[1], refused)
    assert wa.STATE["why"] == "could not start again"


def test_the_server_asks_for_it_before_its_own_imports_and_the_image_has_it():
    src = (ROOT / "server.py").read_text(encoding="utf-8")
    assert src.index('__import__("web_allocator").start()') < src.index("\nimport collections")
    assert "libjemalloc2" in (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert not re.search(r"PYTHONMALLOC|LD_PRELOAD", (ROOT / "Dockerfile").read_text(encoding="utf-8"))     # an ENV there would reach every helper process
    assert set(memmap.allocator()["jemalloc"]) >= {"on", "why"}


@pytest.mark.skipif(wa.library() is None, reason="needs Debian's libjemalloc2 (it is in the image)")
def test_a_real_start_has_it_and_its_children_do_not(tmp_path):
    (tmp_path / "main.py").write_text(
        "import sys; sys.path.insert(0, %r)\nimport web_allocator; web_allocator.start()\nimport os, subprocess\n"
        "print(os.getpid(), sys.argv[1:], web_allocator.STATE['on'], web_allocator.stats()['in_use_mb'] > 1, sorted(set(os.environ) & {*web_allocator.OURS, web_allocator.MARK}))\n"
        "print(subprocess.run([sys.executable, '-c', 'import ctypes; print(hasattr(ctypes.CDLL(None), \"mallctl\"))'], capture_output=True, text=True).stdout)" % str(ROOT))
    p = subprocess.Popen([sys.executable, str(tmp_path / "main.py"), "a b", "-c"], stdout=subprocess.PIPE, text=True, env={k: v for k, v in os.environ.items() if k not in wa.OURS})
    out = p.communicate(timeout=60)[0].split("\n")
    assert out[0] == f"{p.pid} ['a b', '-c'] True True []" and out[1] == "False"


# ---------------------------------------------------------------------------------------------- a crash with the library, later on
def note(tmp_path, text, age=0.0):
    p = tmp_path / ".cache" / wa.CRASH
    p.parent.mkdir(exist_ok=True)
    p.write_text(text, encoding="utf-8")
    os.utime(p, (time.time() - age,) * 2)
    return {"CS2_DATA_DIR": str(tmp_path)}


def test_after_a_crash_with_it_the_next_starts_leave_it_alone_for_a_day(there, tmp_path, capsys):
    calls, run, execve = there
    env = note(tmp_path, "Fatal Python error: Segmentation fault\n", 3600)
    for _ in range(2):                                         # every start of that day, not only the next one
        wa.start(env, run, execve)
        assert calls == [] and wa.STATE == {"on": False, "why": "it crashed with it less than a day ago"} and env == {"CS2_DATA_DIR": str(tmp_path)}
        assert "Segmentation fault" in capsys.readouterr().out
    with pytest.raises(Again):
        wa.start(dict(env, SCOUT_JEMALLOC_REST="0"), run, execve)
    with pytest.raises(Again):
        wa.start(note(tmp_path, "Fatal Python error: Segmentation fault\n", wa.REST_S + 60), run, execve)


@pytest.mark.parametrize("env", [{}, {"CS2_DATA_DIR": "/not/there"}, None])
def test_no_note_or_an_empty_one_is_no_crash(there, tmp_path, env):
    with pytest.raises(Again):                                 # empty: that process was stopped, or killed because memory ran out
        wa.start(note(tmp_path, "") if env is None else env, *there[1:])


NATIVE = pytest.mark.skipif(wa.library() is None, reason="needs Debian's libjemalloc2 (it is in the image)")


@NATIVE
def test_a_real_crash_is_written_down_and_a_kill_is_not(tmp_path):
    (tmp_path / "main.py").write_text(
        "import sys; sys.path.insert(0, %r)\nimport web_allocator as wa; wa.start()\nimport ctypes, os, signal, threading\nprint('on', wa.STATE['on'], flush=True)\n"
        "t = threading.Thread(target={'crash': lambda: ctypes.string_at(0), 'abort': os.abort, 'kill': lambda: os.kill(os.getpid(), signal.SIGKILL), 'end': lambda: None}[sys.argv[1]])\n"
        "t.start(); t.join()" % str(ROOT))
    env = dict({k: v for k, v in os.environ.items() if k not in wa.OURS}, CS2_DATA_DIR=str(tmp_path))
    path = tmp_path / ".cache" / wa.CRASH

    def go(how):
        r = subprocess.run([sys.executable, str(tmp_path / "main.py"), how], env=env, capture_output=True, text=True, timeout=60)
        return r.returncode, "on True" in r.stdout, r.stdout
    assert go("kill")[:2] == (-9, True) and path.read_text() == ""
    assert go("end")[:2] == (0, True)
    for how, code in (("crash", -11), ("abort", -6)):
        assert go(how)[:2] == (code, True) and "Fatal Python error" in path.read_text()
        code, on, said = go("end")
        assert (code, on) == (0, False) and "started as before for a day" in said and "Fatal Python error" in said
        os.utime(path, (time.time() - wa.REST_S - 60,) * 2)    # a day later it is tried again
    assert go("end")[:2] == (0, True) and path.read_text() == ""


@NATIVE
def test_a_connection_that_waits_holds_little(tmp_path):
    """200 threads that each made one answer of 180 KB and wait. With the library's own setting: over 50 MB."""
    (tmp_path / "main.py").write_text(
        "import sys; sys.path.insert(0, %r)\nimport web_allocator as wa; wa.start()\nimport ctypes, json, threading\n"
        "v, n = ctypes.c_size_t(), ctypes.c_size_t(8)\nassert ctypes.CDLL(None).mallctl(b'opt.tcache_max', ctypes.byref(v), ctypes.byref(n), None, ctypes.c_size_t(0)) == 0\n"
        "rows = [{'id': i, 'name': f'player {i}', 'books': [{'b': f'book{k}', 'o': 1.8 + k / 100} for k in range(6)]} for i in range(600)]\n"
        "done, go = threading.Barrier(201), threading.Event()\n"
        "def visit():\n    json.dumps(json.loads(json.dumps(rows))).encode()\n    done.wait()\n    go.wait()\n"
        "was = wa.stats()['in_use_mb']\nts = [threading.Thread(target=visit) for _ in range(200)]\n[t.start() for t in ts]\ndone.wait()\n"
        "print(v.value, wa.stats()['in_use_mb'] - was)\ngo.set()" % str(ROOT))
    r = subprocess.run([sys.executable, str(tmp_path / "main.py")], env={k: v for k, v in os.environ.items() if k not in wa.OURS}, capture_output=True, text=True, timeout=60)
    most, mb = r.stdout.split()
    assert most == "1024" and float(mb) < 30 and "conf" not in r.stderr.lower(), (r.stdout, r.stderr)


# ------------------------------------------------------------------------------------------------------------- the memory map page
def test_the_map_page_tells_the_librarys_own_account_and_no_zeros_of_the_others(monkeypatch):
    monkeypatch.setattr(wa, "stats", lambda: {"in_use_mb": 1167.7, "pages_mb": 1300.0, "held_mb": 1584.0, "own_mb": 46.5})
    monkeypatch.setattr(wa, "STATE", {"on": True, "why": "started with it"})
    a = memmap.allocator()
    assert (a["told_by"], a["in_use_mb"], a["free_mb"], a["jemalloc"]["on"], a["jemalloc"]["held_mb"]) == ("jemalloc", 1167.7, 416.3, True, 1584.0)
    assert not {"python_blocks", "heap_mb", "large_mb"} & set(a)
    monkeypatch.setattr(wa, "stats", lambda: None)
    b = memmap.allocator()
    assert b["told_by"] == "glibc" and b["python_blocks"] > 1000 and b["jemalloc"] == {"on": True, "why": "started with it"}
