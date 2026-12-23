"""Dec 23, 2026: the admin's memory map (memmap.py): what every store of the server holds, without stopping the server."""
import collections
import functools
import json
import sys
import threading
import time
import types

import numpy as np
import pytest

import membudget
import memmap


def walk():
    return memmap.Walk(nap=lambda s: None)


@pytest.fixture
def module(tmp_path):
    made = []

    def make(name, **kept):
        m = types.ModuleType(name)
        m.__file__ = str(tmp_path / f"{name}.py")
        vars(m).update(kept)
        sys.modules[name] = m
        made.append(name)
        return m
    yield make
    for n in made:
        sys.modules.pop(n, None)


def test_sizes_are_right_for_what_the_server_keeps():
    text = "x" * 3_000_000
    assert abs(walk().size({"nba": {"body": text}}) - 3_000_000) < 2_000
    w = walk()
    assert w.size([text]) > 2.9e6 and w.size([text]) < 1_000                                      # counted once, at the first holder
    a = np.zeros((1000, 1000))
    assert abs(walk().size(a) - 8e6) < 1_000 and abs(walk().size({"v": a[:10]}) - 8e6) < 2_000    # a view keeps the whole array alive
    lru = membudget.BudgetLRU("t", 50)
    lru.put("k", "y" * 2_000_000, cost=10)
    assert abs(walk().size(lru) - 2e6) < 3_000

    class Slots:
        __slots__ = ("a", "b")
    s = Slots()
    s.a = "z" * 1_000_000                                                                       # b was never set
    assert abs(walk().size(collections.deque([s])) - 1e6) < 2_000


def test_a_large_store_is_judged_by_a_sample_and_quickly():
    rows = [{"id": i, "name": f"player number {i}", "line": i / 2, "deep": {"a": [i, i + 1], "b": f"text {i}"}} for i in range(60_000)]
    w, t = walk(), time.perf_counter()
    got = w.size(rows)
    assert time.perf_counter() - t < 0.5 and w.looked < 1_000 and w.left > 0
    full = sum(sys.getsizeof(r) + sys.getsizeof(r["name"]) + sys.getsizeof(r["deep"]) + sys.getsizeof(r["deep"]["a"]) + sys.getsizeof(r["deep"]["b"])
               + sum(sys.getsizeof(k) for k in list(r) + list(r["deep"])) for r in rows) + sys.getsizeof(rows)
    assert 0.8 < got / full < 1.25


def test_stores_with_one_entry_per_sport_are_seen_sport_by_sport(module, tmp_path):
    @functools.lru_cache
    def learned(n):
        return "w" * n
    learned(1_500_000)

    class Poller:
        written = {"a": "q" * 1_200_000}
    Poller.__module__ = "mm_app"
    module("mm_app", _BOARDS={"nba": ("n" * 4_000_000,), "nfl": ("f" * 2_000_000,)}, learned=learned, Poller=Poller, small={}, func=lambda: 0,
           lock=threading.Lock())
    module("mm_other", _KEPT={"nba": sys.modules["mm_app"]._BOARDS["nba"]})
    out = memmap.holders(str(tmp_path), walk())
    mb = {r["name"]: r["mb"] for r in out["stores"]}
    assert mb == {"mm_app._BOARDS[nba]": 4.0, "mm_app._BOARDS[nfl]": 2.0, "mm_app.learned": 1.5, "mm_app.Poller.written": 1.2}
    assert out["modules"] == {"mm_app": 8.7} and out["total_mb"] == 8.7 and out["not_reached"] == 0


def test_a_store_that_changes_or_breaks_never_ends_the_reading(module, tmp_path):
    class Odd(dict):
        def __iter__(self):
            raise RuntimeError("dictionary changed size during iteration")

    class Worse:
        @property
        def __dict__(self):
            raise ValueError("no")
    loop = []
    loop.append(loop)
    module("mm_odd", odd=Odd(a=1), worse=Worse(), loop=loop, good=["g" * 700_000])
    out = memmap.holders(str(tmp_path), walk())
    assert {r["name"]: r["mb"] for r in out["stores"]}["mm_odd.good"] == 0.7


def test_the_time_limit_says_what_it_left_out(module, tmp_path, monkeypatch):
    module("mm_many", a=["a" * 900_000], b=["b" * 900_000])
    monkeypatch.setattr(memmap, "TOTAL_S", -1.0)
    out = memmap.holders(str(tmp_path), walk())
    assert out["stores"] == [] and out["not_reached"] == 2


def test_the_admin_answer_comes_at_once_and_the_reading_follows(tmp_path, monkeypatch):
    go = threading.Event()
    monkeypatch.setattr(memmap, "STATE", {"running": False, "last": None})
    monkeypatch.setattr(memmap, "reading", lambda base: go.wait(5) and {"at": "now"})
    t = time.perf_counter()
    assert memmap.view(str(tmp_path)) == {"running": True, "error": None, "reading": None} and time.perf_counter() - t < 0.5
    go.set()
    for _ in range(100):
        if not memmap.STATE["running"]:
            break
        time.sleep(0.02)
    assert memmap.view(str(tmp_path))["reading"] == {"at": "now"} and not memmap.STATE["running"]      # younger than a minute: kept


def test_a_whole_reading_can_be_sent_as_json(tmp_path):
    import server
    doc = json.loads(json.dumps(memmap.reading(str(server.BASE))))
    assert doc["holders"]["not_reached"] == 0 and "allocator" in doc and "mappings" in doc


def test_kernel_mappings_are_told_by_kind(monkeypatch):
    text = ("55d0-56d0 rw-p 00000000 00:00 0                          [heap]\nRss:              100000 kB\nVmFlags: rd wr\n"
            "7f00-7f80 rw-p 00000000 00:00 0 \nRss:               20000 kB\n"
            "7f90-7fa0 r-xp 00000000 08:01 12                         /usr/lib/x.so.1\nRss:                3000 kB\n")
    import builtins
    import io
    real = builtins.open
    monkeypatch.setattr(builtins, "open", lambda p, *a, **k: io.StringIO(text) if p == "/proc/self/smaps" else real(p, *a, **k))
    got = memmap.mappings()
    assert got["kinds"] == {"heap": {"mb": 102.4, "n": 1}, "anonymous": {"mb": 20.5, "n": 1}, "code and libraries": {"mb": 3.1, "n": 1}}
    assert got["largest_anonymous"][0]["rss_mb"] == 20.5
