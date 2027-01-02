"""The admin page that says what keeps the server busy (cpumap). No network, no member data."""
import collections
import gc
import json
import sys
import threading
import time
import weakref

import pytest

import cpumap


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for name in ("THREADS", "CODE", "DOING", "WAITS"):
        monkeypatch.setattr(cpumap, name, collections.Counter())
    monkeypatch.setattr(cpumap, "ROUTES", {})
    monkeypatch.setattr(cpumap, "SLOW", collections.deque(maxlen=120))
    monkeypatch.setattr(cpumap, "MINUTES", collections.deque(maxlen=120))
    monkeypatch.setattr(cpumap, "LATE", collections.deque(maxlen=120))
    monkeypatch.setattr(cpumap, "_LAST", {})


def test_the_time_goes_to_the_thread_and_the_place_that_used_it():
    stop, inside = threading.Event(), threading.Event()

    def work():
        inside.set()
        stop.wait(10)
    t = threading.Thread(target=work, name="grade-every-nba")
    t.start()
    assert inside.wait(5)
    try:
        me = threading.current_thread()
        frames = sys._current_frames()
        cpumap.look(10.0, {t.native_id: 1.0, me.native_id: 5.0, 999999999: 1.0}, frames)
        assert not cpumap.THREADS                                   # the first look only remembers
        cpumap.look(11.0, {t.native_id: 1.9, me.native_id: 5.01, 999999999: 1.5}, frames)
    finally:
        stop.set()
        t.join()
    assert cpumap.THREADS["grade-every-nba"] == pytest.approx(.9) and cpumap.THREADS["outside Python"] == pytest.approx(.5)
    place = [k for k in cpumap.CODE]
    assert len(place) == 1 and place[0].startswith("grade-every-nba: test_cpumap_1223.work")     # this thread hardly worked: no place
    assert list(cpumap.DOING)[0].startswith("Lib/threading.wait") or "threading" in list(cpumap.DOING)[0]      # Python's own function shows
    doc = cpumap.view()
    json.dumps(doc)
    assert doc["threads"][0][0] == "grade-every-nba" and doc["minutes"][-1]["s"] == pytest.approx(1.4, abs=.05)


def test_an_answer_that_waits_shows_where_and_an_idle_connection_does_not():
    stop, ready = threading.Event(), threading.Barrier(3)

    def do_GET():
        ready.wait(5)
        stop.wait(10)

    def process_request_thread():
        do_GET()

    def handle_one_request():
        ready.wait(5)
        stop.wait(10)
    ts = [threading.Thread(target=f, name=f"Thread-{i} (process_request_thread)") for i, f in enumerate((process_request_thread, handle_one_request))]
    [t.start() for t in ts]
    ready.wait(5)
    time.sleep(.1)
    try:
        for at in (1.0, 2.0, 3.0):
            cpumap.look(at, {t.native_id: 1.0 for t in ts})             # neither works: only the one making an answer is counted
    finally:
        stop.set()
        [t.join() for t in ts]
    places = cpumap.view()["answers_stand_at"]["places"]
    assert len(places) == 1 and places[0][1] == 2 and "threading.wait" in places[0][0] and "test_cpumap_1223.do_GET" in places[0][0]


def test_sampler_releases_completed_request_without_waiting_for_cyclic_gc():
    """A real stack sample must not keep the finished request's board alive until the next full collection."""
    class Board:
        pass

    refs = []
    ready, done = threading.Event(), threading.Event()

    def do_GET():
        board = Board()
        refs.append(weakref.ref(board))
        ready.set()
        done.wait(5)

    thread = threading.Thread(target=do_GET, name="process_request_thread")
    enabled = gc.isenabled()
    gc.disable()
    try:
        thread.start()
        try:
            assert ready.wait(3)
            for n in range(4):
                cpumap.look(float(n), {thread.native_id: float(n)})
        finally:
            done.set()
            thread.join(5)
        assert not thread.is_alive()
        assert sum(cpumap.WAITS.values()) == 3
        assert refs[0]() is None
    finally:
        if enabled:
            gc.enable()


def test_request_threads_are_one_kind():
    assert cpumap.kind("Thread-396 (process_request_thread)") == "answers" == cpumap.kind("Thread-1 (process_request_thread)")
    assert cpumap.kind("sport-inventory_0") == cpumap.kind("sport-inventory_2")


def test_task_times_reads_the_systems_own_numbers(tmp_path, monkeypatch):
    monkeypatch.setattr(cpumap, "TICK", 100)
    for tid, line in (("7", "7 (a b) c) S " + " ".join(["1"] * 10) + " 250 50 0 0"), ("8", "broken"), ("x", "")):
        (tmp_path / tid).mkdir()
        (tmp_path / tid / "stat").write_text(line)
    assert cpumap.task_times(str(tmp_path)) == {7: 3.0}
    assert cpumap.task_times(str(tmp_path / "none")) == {}


def test_the_containers_own_numbers(tmp_path):
    (tmp_path / "cpu.stat").write_text("usage_usec 5000000\nnr_periods 10\nnr_throttled 2\nthrottled_usec 300000\n")
    (tmp_path / "cpu.max").write_text("200000 100000\n")
    (tmp_path / "io.pressure").write_text("some avg10=1.00 avg60=2.50 avg300=0.10 total=7000000\nfull avg10=0.00 avg60=0.25 avg300=0.00 total=1000000\n")
    d = cpumap.container(str(tmp_path))
    assert d["used_s"] == 5 and d["held_back_s"] == .3 and d["processors"] == 2.0
    assert d["waited"] == {"io_some": {"minute": 2.5, "s": 7.0}, "io_full": {"minute": .25, "s": 1.0}}
    (tmp_path / "stat").write_text("7 (a b) c) S 1 2 3 4 5 6 7 8 42 10 11")
    assert cpumap.faults(str(tmp_path / "stat")) == 42 and cpumap.container(str(tmp_path / "none")) is None


def test_answers_are_counted_by_route_without_who_asked_or_for_what():
    now = time.time()
    cpumap.answer("GET", "/api/upgrade/board?sport=nba&cursor=9&token=SECRET", 200, now - 2.0, 12.0)
    cpumap.answer("GET", "/api/upgrade/board?sport=nba", 200, now, 2.0)
    cpumap.answer("GET", "/api/upgrade/line?sport=nfl&book=underdog&id=abc-123-SECRET", 200, now)
    cpumap.answer("GET", "/img/9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08.webp", 200, now)
    cpumap.answer("GET", "/reviews/p/123456", 200, now)
    doc = cpumap.view()
    text = json.dumps(doc)
    assert "SECRET" not in text and "9f86" not in text and "123456" not in text
    r = {x["route"]: x for x in doc["routes"]}
    assert r["GET /api/upgrade/board nba"]["answers"] == 2 and r["GET /api/upgrade/board nba"]["over_1500_ms"] == 1
    assert r["GET /api/upgrade/board nba"]["cpu_ms"] == 7.0 and "GET /api/upgrade/line nfl underdog" in r and "GET /reviews/p/*" in r
    assert [x[1] for x in doc["slow"]] == ["GET /api/upgrade/board nba"]


def test_the_lists_stay_small_and_a_strange_address_never_breaks_an_answer(monkeypatch):
    monkeypatch.setattr(cpumap, "KEYS", 5)
    for i in range(50):
        cpumap.answer("GET", f"/a{'b' * (i % 20)}/{i % 3}", 200, time.time())
    assert len(cpumap.ROUTES) <= 6 and sum(r[0] for r in cpumap.ROUTES.values()) == 50
    cpumap.answer(None, None, None, None)


def test_a_look_is_cheap_and_the_switch_ends_it(monkeypatch):
    times = {t.native_id: 0.0 for t in threading.enumerate()}
    t0 = time.thread_time()
    for i in range(200):
        cpumap.look(float(i), {k: i * .9 for k in times})
    assert (time.thread_time() - t0) / 200 < .004                   # under half a percent of one processor at one look a second
    monkeypatch.setenv("SCOUT_CPU_MAP", "0")
    cpumap.run_forever(sleep=lambda s: pytest.fail("off"))


def test_late_turns_are_counted_by_minute():
    for ms in (0.2, 1.9, 2, 30, 4000):
        cpumap.late(ms, "10:00")
    cpumap.late(7, "10:01")
    m = cpumap.view()["late"]["minutes"]
    assert [x["at"] for x in m] == ["10:00", "10:01"] and m[0]["steps"] == [2, 1, 0, 0, 1, 0, 0, 0, 0, 1] and m[0]["worst_ms"] == 4000
    clock = iter([0.0, 0.0605, 0.1, 0.15]).__next__
    waits = []

    def sleep(s):
        waits.append(s)
        if len(waits) == 2:
            raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        cpumap.turns_forever(sleep=sleep, clock=clock)
    assert waits == [0.05, 0.05] and sum(x["n"] for x in cpumap.LATE) == 7


def test_the_admin_page_and_every_answer_use_it():
    import server
    assert set(server.memprof("cpu")) >= {"threads", "code", "routes", "slow", "container"}
    src = open(server.__file__, encoding="utf-8").read()
    assert "cpumap.answer(" in src and 'name="cpu-map"' in src


def test_clock_times_are_the_same_numbers_without_a_file(monkeypatch):
    if not sys.platform.startswith("linux"):
        assert cpumap.clock_times() == {}                     # the files, and where there are none, nothing
        return
    me = threading.current_thread()
    a, t = cpumap.clock_times(), time.thread_time()
    assert abs(a[me.native_id] - t) < .02 and a[cpumap.PROCESS] >= a[me.native_id] - .02
    end = time.thread_time() + .1
    while time.thread_time() < end:
        pass
    b = cpumap.clock_times()
    assert .09 < b[me.native_id] - a[me.native_id] < .2
    assert abs(b[me.native_id] - cpumap.task_times()[me.native_id]) < .05
    monkeypatch.setenv("SCOUT_CPU_CLOCKS_0102", "0")
    assert cpumap.clock_times() == {}


def test_what_no_living_thread_accounts_for_keeps_its_own_name():
    me, P = threading.current_thread(), cpumap.PROCESS
    cpumap.look(10.0, {me.native_id: 1.0, P: 5.0}, {})
    cpumap.look(11.0, {me.native_id: 1.5, P: 5.9}, {})
    assert cpumap.THREADS[cpumap.kind(me.name)] == pytest.approx(.5) and cpumap.THREADS["ended or outside Python"] == pytest.approx(.4)
