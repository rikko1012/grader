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
