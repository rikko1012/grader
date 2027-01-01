"""A failed read is not a negative publication receipt."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import errno
import json
import os
from pathlib import Path
import sys
import threading
from types import SimpleNamespace

import pytest

import workspace_desk as desk
import workspace_desk_slates as feed
from tests.test_desk_slates_0101 import END, NO, NOW, PENDING, local, publish, read  # noqa: F401


@pytest.mark.parametrize("error,absent", [
    (OSError(errno.EMFILE, "full"), False), (OSError(errno.ENFILE, "full"), False),
    (OSError(errno.EIO, "read"), False), (OSError("unknown I/O"), False),
    (BlockingIOError(), False), (TimeoutError(), False), (MemoryError(), False),
    (PermissionError(), False), (OSError(errno.EACCES, "access"), False),
    (OSError(errno.EPERM, "permission"), False),
    (FileNotFoundError(), True), (NotADirectoryError(), True),
    (IsADirectoryError(), True), (OSError(errno.ELOOP, "link"), True),
    (OSError(errno.ENAMETOOLONG, "path"), True),
])
def test_config_probe_and_reader_agree(tmp_path, monkeypatch, error, absent):
    publish(tmp_path)
    assert read()["available"]
    stat = Path.lstat

    def failing(path):
        if path == tmp_path:
            raise error
        return stat(path)

    with monkeypatch.context() as m:
        m.setattr(Path, "lstat", failing)
        assert feed.configured() is (not absent)
        assert read() == (NO if absent else PENDING)
    assert read()["available"] and not feed._READERS


@pytest.mark.parametrize("call", [1, 2, 3, 4])
@pytest.mark.parametrize("leaf", ["nba-draftkings.csv", "nba-fanduel.json"])
def test_stat_before_after_decode_and_both_delivery_checks(tmp_path, monkeypatch, call, leaf):
    site = "draftkings" if "draftkings" in leaf else "fanduel"
    publish(tmp_path, site)
    assert read(site)["available"]
    count = 0
    stat = Path.lstat

    def intermittent(path):
        nonlocal count
        if path == tmp_path / leaf:
            count += 1
            if count == call:
                raise OSError(errno.EIO, "stat")
        return stat(path)

    with monkeypatch.context() as m:
        m.setattr(Path, "lstat", intermittent)
        assert feed.read("nba", site, NOW, encoded=call < 4) == PENDING
        assert count == call
    assert read(site)["available"]
    assert read(site, now=END) == NO


@pytest.mark.parametrize("stage", ["open", "fdopen", "fstat", "read", "short", "close"])
@pytest.mark.parametrize("nth", [1, 2, 3, 4])
def test_real_descriptor_and_both_files_on_each_pass(tmp_path, monkeypatch, stage, nth):
    publish(tmp_path, "fanduel")
    assert read("fanduel")["available"]
    opened, closed = [], []
    api = SimpleNamespace(**vars(os))

    def start(*args):
        if stage == "open" and len(opened)+1 == nth:
            raise OSError(errno.EMFILE, "open")
        fd = os.open(*args)
        opened.append(fd)
        return fd

    def finish(fd):
        os.close(fd)
        closed.append(fd)
        if stage == "close" and len(opened) == nth:
            raise OSError(errno.EIO, "close")

    def stat(fd):
        if stage == "fstat" and len(opened) == nth:
            raise OSError(errno.EIO, "fstat")
        return os.fstat(fd)

    @contextmanager
    def stream(*args, **kwargs):
        if stage == "fdopen" and len(opened) == nth:
            raise OSError(errno.EMFILE, "wrap")
        with os.fdopen(*args, **kwargs) as src:
            def grab(n):
                if len(opened) == nth:
                    if stage == "read":
                        raise OSError(errno.EIO, "read")
                    if stage == "short":
                        return src.read(n-2)
                return src.read(n)
            yield SimpleNamespace(read=grab)

    api.open, api.fdopen, api.fstat, api.close = start, stream, stat, finish
    with monkeypatch.context() as m:
        m.setattr(feed, "os", api)
        assert feed.read("nba", "fanduel", NOW, encoded=True) == PENDING
        assert opened == closed and len(opened) == nth - int(stage == "open")
    assert read("fanduel")["available"]


@pytest.mark.parametrize("stage", ["budget", "allocation", "exit"])
def test_optional_pressure_preserves_admission_and_releases_slots(tmp_path, monkeypatch, stage):
    publish(tmp_path)

    @contextmanager
    def busy(*args, **kwargs):
        if stage != "exit":
            raise MemoryError
        yield True
        raise OSError(errno.EIO, "read pressure")

    monkeypatch.setattr(feed, "_OPERATORS", threading.BoundedSemaphore(1))
    with monkeypatch.context() as m:
        if stage == "allocation":
            m.setattr(feed.background_turn, "allocation", busy)
        else:
            m.setattr(feed.membudget, "optional_turn", busy)
        assert read() == PENDING
        assert not feed._READERS
    assert read()["available"]


@pytest.mark.parametrize("code,expected", [
    (errno.EMFILE, PENDING), (errno.EIO, PENDING),
    (errno.ENOENT, NO), (errno.EACCES, PENDING), (errno.EPERM, PENDING),
])
def test_warm_flight_reports_same_disposition_to_leader_and_waiters(tmp_path, monkeypatch, code, expected):
    path = publish(tmp_path)
    assert read()["available"]
    entered, ready = threading.Event(), threading.Event()
    calls = []
    join, original = feed._join, feed._read_file

    def observe(key):
        group, leader = join(key)
        if group and group.waiters == 4:
            ready.set()
        return group, leader

    def fail_on_recheck(*args):
        calls.append(args[0])
        if len(calls) == 2:
            entered.set()
            assert ready.wait(5)
            raise OSError(code, "publication recheck")
        return original(*args)

    with monkeypatch.context() as m, ThreadPoolExecutor(5) as workers:
        m.setattr(feed, "_READ_WAIT_SECONDS", 10)
        m.setattr(feed, "_join", observe)
        m.setattr(feed, "_read_file", fail_on_recheck)
        jobs = [workers.submit(feed.read, "nba", "draftkings", NOW, encoded=True)]
        assert entered.wait(5)
        jobs.extend(workers.submit(read) for _ in range(4))
        assert [f.result(timeout=10) for f in jobs] == [expected]*5
        assert calls == [path, path] and not feed._READERS
    assert read()["available"]
    path.unlink()
    assert read() == NO


@pytest.mark.parametrize("code", [errno.EMFILE, errno.EACCES, errno.EPERM])
def test_auto_route_returns_202_without_switching_sites_or_leaking_a_stale_payload(tmp_path, monkeypatch, code):
    file = publish(tmp_path)
    publish(tmp_path, "fanduel")
    assert read()["available"] and read("fanduel")["available"]
    monkeypatch.setitem(sys.modules, "workspace_api", SimpleNamespace(_sport_q=lambda *args: "nba"))
    monkeypatch.setattr(desk, "time", feed.time)
    server = SimpleNamespace(studio_rate_ok=lambda *args, **kw: True)
    handler = SimpleNamespace(send=lambda code, data, headers: (code, data, headers))
    def get():
        return desk.get_desk(handler, server, {"desk_mode": "slate", "site": "auto"}, {}, None, None)
    with monkeypatch.context() as m:
        def transient(*args):
            assert args[0] == file
            raise OSError(code, str(file))
        m.setattr(feed, "_read_file", transient)
        assert get() == (202, PENDING, {"Cache-Control": "private, no-store", "Retry-After": "3"})
    assert json.loads(get()[1])["slate"]["site"] == "draftkings"
    file.unlink()
    assert json.loads(get()[1])["slate"]["site"] == "fanduel"


@pytest.mark.parametrize("stage", ["proof", "wire", "decoded"])
def test_permission_delay_never_reissues_or_extends_lease(tmp_path, monkeypatch, stage):
    file = publish(tmp_path, "fanduel").with_suffix(".json")
    before = read("fanduel")
    assert before["available"]
    original = Path.lstat
    count = 0

    def denied(path):
        nonlocal count
        if path == file:
            count += 1
            if count == {"proof": 1, "wire": 3, "decoded": 4}[stage]:
                raise PermissionError(errno.EACCES, "read", str(path))
        return original(path)

    with monkeypatch.context() as m:
        m.setattr(Path, "lstat", denied)
        assert feed.read("nba", "fanduel", NOW+50, encoded=stage != "decoded") == PENDING
    assert read("fanduel", now=NOW+55)["until"] == before["until"]
    assert read("fanduel", now=END) == NO
    file.unlink()
    assert read("fanduel") == NO


@pytest.mark.parametrize("replacement", ["", "elsewhere"])
def test_revoked_directory_beats_permission_retry(tmp_path, monkeypatch, replacement):
    publish(tmp_path)
    assert read()["available"]
    def revoked(*args):
        monkeypatch.setenv("SCOUT_DFS_SLATE_DIR", str(tmp_path / replacement) if replacement else "")
        raise PermissionError(errno.EPERM, "revoked")
    with monkeypatch.context() as m:
        m.setattr(feed, "_read_file", revoked)
        assert read() == NO
    monkeypatch.setenv("SCOUT_DFS_SLATE_DIR", str(tmp_path))
    monkeypatch.setattr(feed, "_root", revoked)
    assert not feed.configured()
