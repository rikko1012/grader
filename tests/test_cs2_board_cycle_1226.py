"""Interrupt only idle time and optional maintenance when a quote changes."""
from datetime import datetime, timezone
import threading
import time

import pytest

import cs2_board_cycle as jobs
import server


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setenv("SCOUT_CS2_QUOTE_PRIORITY", "1")
    monkeypatch.setattr(server, "BOARD", {})
    for module, attr in [(server.underdog,"_BOARD"), (server.prizepicks,"_S")]:
        monkeypatch.setattr(module, attr, {})
        monkeypatch.setattr(module, "board", lambda *a, **kw: pytest.fail("a cache check never polls"))


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


@pytest.mark.parametrize("book",["underdog", "prizepicks"])
@pytest.mark.parametrize("reason", ["new","move","opened","started","unmoved","seen","stale","failed","held"])
def test_only_changed_active_lines_wake_a_pass(book,reason):
    now=time.time()
    before={book:now-60}
    r=dict(book=book,id="x",start=iso(now+3600),line=17.5,alt=False,under_available=True)
    b=server.underdog._BOARD if book=="underdog" else server.prizepicks._S
    b.update(at=now, status=dict(ok=True,last_ok=now), rows=[r])
    if reason in ("move","opened","unmoved"):
        server.BOARD["x"]=dict(graded_line=18.5 if reason=="move" else 17.5, graded_sides=dict(under=reason!="opened"))
    elif reason=="seen":
        before[book]=now
    elif reason=="started":
        r["start"]=iso(now-1)
    elif reason=="stale":
        before[book]=now-1000000
        b.update(at=now-990000,status=dict(ok=True,last_ok=now-990000))
    elif reason=="failed":
        b["error"]="bad"
    elif reason=="held":
        b["held"]=True
    cycle,pauses=jobs.Cycle(),[]
    cycle.idle(60,pauses.append,lambda:server._cs2_ungraded_since(before))
    expected=reason in ("new","move","opened")
    assert sum(pauses)==(5 if expected else 60)
    assert cycle.status()["early"]==int(expected)


def test_open_but_nonstandard_underdog_line_does_not_wake_a_pass():
    now=time.time()
    server.underdog._BOARD.update(at=now,rows=[dict(id="x",alt=True,start=iso(now+810))])
    assert not server._cs2_ungraded_since({})


def test_failed_prizepicks_read_does_not_prevent_successful_underdog():
    now=time.time()
    server.prizepicks._S.update(at=now,status={"ok":False},rows=[dict(id="y",alt=False)])
    assert not server._cs2_ungraded_since({})
    server.underdog._BOARD.update(at=now,rows=[dict(id="x",alt=False,start=iso(now+810))])
    assert server._cs2_ungraded_since({})


def test_support_work_can_never_hold_up_quotes_or_spawn_a_second_task():
    started, finish, done = threading.Event(), threading.Event(), threading.Event()
    seen, cycle=[],jobs.Cycle()
    def worker():
        seen.append("old")
        started.set()
        finish.wait(10)
        done.set()
    try:
        cycle.support(worker)
        assert started.wait(2) and not done.is_set()
        for _ in range(700):
            cycle.support(lambda:seen.append("queue"))
        cycle.idle(60,lambda _:None,lambda:True)
        assert cycle.status()["early"]==1 and cycle.status()["joined"]==700
        assert seen==["old"] and not done.is_set()
    finally:
        finish.set()
    assert done.wait(2)
    assert cycle._busy.acquire(timeout=2)
    cycle._busy.release()
    assert seen==["old"]


def test_failed_thread_and_malformed_cache_recover(monkeypatch):
    c=jobs.Cycle()
    monkeypatch.setattr(threading.Thread, "start", lambda _: (_ for _ in ()).throw(RuntimeError("busy")))
    c.support(lambda:None)
    assert not c._busy.locked()
    pauses=[]
    c.idle(60,pauses.append,lambda:1/0)
    assert sum(pauses)==60 and c.status()["failures"]==2
    for _ in range(80):
        c.phase("clock")
    assert len(c.status()["recent"])==30


def test_rollback_keeps_the_previous_sleep_and_support(monkeypatch):
    monkeypatch.setenv("SCOUT_CS2_QUOTE_PRIORITY","0")
    c=jobs.Cycle()
    calls=[]
    c.idle(60,calls.append,lambda:True)
    c.support(lambda:calls.append("sync"))
    assert calls==[60,"sync"]
