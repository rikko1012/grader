"""No thread of the site holds the others up for a second (short_turns.py, Dec 23 2026)."""
import gc
import sys
import types

import pytest

import short_turns as st


@pytest.fixture(autouse=True)
def as_before(monkeypatch):
    """The collector and the turn length of this test process come back unchanged."""
    was, turn, calls = gc.get_threshold(), sys.getswitchinterval(), list(gc.callbacks)
    monkeypatch.setattr(st, "PASSES", {g: {"passes": 0, "s": 0.0, "longest_ms": 0.0} for g in range(3)})
    monkeypatch.setattr(st, "STATE", {"started": 0.0, "full_at": 0.0, "full_mb": None, "full_ms": None, "fulls": 0, "found": 0, "aside": 0, "began": 0.0})
    monkeypatch.delenv("SCOUT_TURNS", raising=False)
    yield
    gc.unfreeze()
    gc.set_threshold(*was)
    sys.setswitchinterval(turn)
    gc.callbacks[:] = calls


class Ring:
    alive = 0

    def __init__(self):
        Ring.alive += 1
        self.me = self

    def __del__(self):
        Ring.alive -= 1


def test_a_pass_no_longer_looks_through_what_was_there_before():
    assert st.start() and sys.getswitchinterval() == pytest.approx(st.INTERVAL_S)
    held = [[i] for i in range(200_000)]
    now = st.STATE["full_at"]
    st.minute(1000, now + 60)
    assert st.STATE["aside"] >= 200_000 and st.STATE["fulls"] == 0
    st.PASSES[2]["longest_ms"] = 0.0
    before = gc.get_freeze_count()
    st.minute(1000, now + 120)
    after = st.PASSES[2]["longest_ms"]
    t = st.full()
    whole = st.PASSES[2]["longest_ms"]
    assert before >= 200_000 and after < whole / 3 and len(held) == 200_000 and t >= 0


def test_garbage_goes_and_a_ring_put_aside_alive_goes_with_the_next_full_look():
    st.start()
    now, Ring.alive = st.STATE["full_at"], 0
    Ring()                                                # garbage already: goes with the minute's own pass
    kept = Ring()
    st.minute(1000, now + 60)
    assert Ring.alive == 1
    del kept                                              # its ring was put aside while somebody still held it
    st.minute(1000, now + 120)
    assert Ring.alive == 1
    st.minute(1000 + st.GROWN_MB + 1, now + 180)          # grown, but the last full look was three minutes ago
    assert Ring.alive == 1 and st.STATE["fulls"] == 0
    st.minute(1000 + st.GROWN_MB + 1, now + 400)
    assert Ring.alive == 0 and st.STATE["fulls"] == 1 and st.STATE["full_mb"] is None
    st.minute(1100, now + 460)
    assert st.STATE["full_mb"] == 1100                    # what it held AFTER the look
    st.minute(1100, now + 400 + st.FULL_EVERY_S)          # without growth: once an hour
    assert st.STATE["fulls"] == 2


def test_a_process_that_grew_back_to_its_old_size_is_looked_through_again():
    """Live, Jan 2, 2027: cleaned at 3,058 MB to 2,274, grown back to 3,200 within twelve minutes, and not due below 3,308: five boards
    were refused for want of memory until an admin's look."""
    st.start()
    now = st.STATE["full_at"]
    st.minute(2400, now + 60)
    st.minute(3058, now + 600)
    assert st.STATE["fulls"] == 1
    st.minute(2274, now + 660)
    st.minute(3200, now + 800)                            # not more often than every five minutes
    assert st.STATE["fulls"] == 1
    st.minute(3200, now + 960)
    assert st.STATE["fulls"] == 2


def test_between_two_minutes_the_collector_comes_only_after_a_burst(monkeypatch):
    monkeypatch.setenv("SCOUT_GC_MINUTE_0102", "1")        # off unless asked for: see short_turns
    st.start()
    assert gc.get_threshold() == (st.YOUNG, 1_000_000, 1_000_000) and st.stats()["threshold"][0] == st.YOUNG
    gc.collect()
    st.PASSES[0]["passes"] = 0
    keep = [[i] for i in range(100_000)]                  # a board being read: 142 passes until now
    assert st.PASSES[0]["passes"] == 0
    keep += [[i] for i in range(150_000)]
    assert st.PASSES[0]["passes"] == 1 and len(keep) == 250_000
    Ring.alive = 0
    Ring()
    st.minute(1000, st.STATE["full_at"] + 60)             # and the minute's own pass still takes what is garbage
    assert Ring.alive == 0 and st.PASSES[2]["found"] >= 1


def test_the_oldest_generation_is_never_passed_through_on_its_own(monkeypatch):
    monkeypatch.delenv("SCOUT_GC_MINUTE_0102", raising=False)
    st.start()
    assert gc.get_threshold()[0] < 10_000
    n = st.PASSES[2]["passes"]
    keep = [[i] for i in range(400_000)]
    assert st.PASSES[2]["passes"] == n and st.PASSES[1]["passes"] > 0 and len(keep) == 400_000


def test_switched_off_everything_is_as_before(monkeypatch):
    monkeypatch.setenv("SCOUT_TURNS", "0")
    was, turn = gc.get_threshold(), sys.getswitchinterval()
    assert not st.start() and gc.get_threshold() == was and sys.getswitchinterval() == turn
    now = st.STATE["full_at"]
    aside = gc.get_freeze_count()
    assert [st.minute(1000, now + 60 * i) is not None and st.STATE["fulls"] for i in range(1, 11)] == [0, 0, 0, 0, 1, 1, 1, 1, 1, 2]
    assert gc.get_freeze_count() - aside < 5000           # nothing is put aside (Python itself moves its few immortal objects there)
    assert st.stats()["on"] is False


def test_the_page_shows_it_and_an_admins_look_still_counts_everything(monkeypatch):
    import cpumap
    import server
    st.start()
    held = [types.SimpleNamespace(a=i) for i in range(5000)]
    st.minute(500, st.STATE["full_at"] + 60)
    turns = cpumap.view()["turns"]
    assert turns["on"] and turns["turn_ms"] == pytest.approx(.5) and turns["put_aside"] >= 5000 and turns["passes"]["2"]["passes"] >= 1
    names = dict(server.memprof("report")["objects"])
    assert names.get("SimpleNamespace", 0) >= 5000 and len(held) == 5000


def test_the_trim_thread_calls_it_and_an_error_never_stops_the_trims(monkeypatch):
    import ctypes
    import membudget as mb
    seen = []

    class End(BaseException):
        pass
    libc = types.SimpleNamespace(mallopt=lambda *a: 1, malloc_trim=lambda n: seen.append("trim"))
    monkeypatch.setattr(ctypes, "CDLL", lambda name: libc)
    monkeypatch.setattr(mb, "process_memory", lambda: {"server_rss_mb": 900.0})
    monkeypatch.setattr(mb, "sample", lambda: None)

    def minute(x):
        seen.append(x)
        if len(seen) > 2:
            raise ValueError("odd")
        return 7
    monkeypatch.setattr(st, "minute", minute)
    naps = []

    def nap(s):
        naps.append(s)
        if len(naps) > 3:
            raise End
    monkeypatch.setattr(mb, "time", types.SimpleNamespace(sleep=nap, time=__import__("time").time, monotonic=__import__("time").monotonic))
    runs = []
    monkeypatch.setattr(mb, "threading", types.SimpleNamespace(Thread=lambda target, **k: types.SimpleNamespace(start=lambda: runs.append(target))))
    assert mb.tune_allocator()
    with pytest.raises(End):
        runs[0]()
    assert seen == [900.0, "trim", 900.0, "trim", 900.0, "trim"] and mb.ALLOC["gc_freed"] == 7


def test_an_admins_look_names_the_makers_and_frees_them_all_the_same(monkeypatch):
    st.start()

    class Odd:
        """A client's object that answers every question with an error of its own (live, Jan 2, 10:5xZ: the whole report was lost)."""
        def __getattr__(self, name):
            raise RuntimeError(name)

        @property
        def __class__(self):
            raise RuntimeError("class")

    def maker():
        held = [Ring() for _ in range(5)] + [Odd(), dict(player=[1], line=2, side=3)]

        def again(i):
            return again(i - 1) if i else len(held)
        return again(3)
    gc.collect()
    st.full()
    Ring.alive = 0
    assert maker() == 7 and st.look()["asked"] and Ring.alive == 5
    n = st.full()
    got = st.LOOK
    names = dict(got["makers"])
    assert n > 5 and Ring.alive == 0 and not gc.garbage and gc.get_debug() == 0 and not got["asked"]
    assert any(k.endswith("maker.<locals>.again") for k in names) and names[f"object {__name__}.Ring"] == 5 and names["dict player,line,side"] == 1
    st.full()
    assert st.LOOK["objects"] == n                        # asked once = looked at once


def test_the_recommended_slips_leave_nothing_for_the_collector():
    import slips
    rows = [dict(id=f"{i}{j}", nick=f"p{i}{j}", team=f"t{i}", opponent=f"o{i}", matchup=f"m{i}", start="2099-01-01T00:00:00+00:00", prop="kills",
                 line=20.5, side="over", p=.6 - i / 100 - j / 500, grade="B", units=1, state="OK", awp=False, igl=False) for i in range(8) for j in range(2)]
    gc.collect()
    gc.disable()
    try:
        made = slips.build_all(rows)
        assert [len(made[n]) for n in (2, 3, 4)] == [3, 2, 2] and gc.collect() == 0
    finally:
        gc.enable()
