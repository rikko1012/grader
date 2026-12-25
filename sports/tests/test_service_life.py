"""2026-11-18 sports service restart with no record of why: exit / boot records, the RSS ring, the stale-snapshot
refusal (no heavy slip-pool build inside the service) and the shared research=1 body."""
import json
from types import SimpleNamespace

import pytest

from sports import config, prebuilt, service, service_life, web


@pytest.fixture(autouse=True)
def data_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setenv("SPORTS_TOKEN_SECRET", "s" * 40)
    monkeypatch.setattr(prebuilt, "_MEM", __import__("collections").OrderedDict())
    monkeypatch.setattr(service_life, "_RING", __import__("collections").deque(maxlen=service_life.RING_MINUTES))
    monkeypatch.setattr(service_life, "_LAST", {"minute": None, "saved": 0.0})
    return tmp_path


def test_boot_without_an_exit_record_is_unclean_and_carries_the_rss_tail(data_dir):
    service_life.sample(250.0, now=1_000_000.0)
    service_life.sample(390.0, now=1_000_060.0)                     # second minute; ring saved on the first call
    service_life.sample(395.0, now=1_000_400.0)                     # past SAVE_EVERY_S: saved again
    rec = service_life.boot("svc-1")
    assert rec["previous_exit"] == "unclean" and [s["rss_mb"] for s in rec["previous_rss_tail"]] == [250.0, 390.0, 395.0]
    assert service_life.recent(10)[-1]["previous_exit"] == "unclean"


def test_watchdog_exit_record_is_named_on_the_next_boot(data_dir):
    service_life.exit_record("rss_over_max", **service._exit_detail(412.0))
    rec = service_life.boot("svc-1")
    prev = rec["previous_exit"]
    assert prev["reason"] == "rss_over_max" and prev["rss_mb"] == 412.0 and prev["max_mb"] == service.MAX_MB
    assert {"serving", "inflight", "web_cache", "encoded_bodies", "children"} <= set(prev)
    assert not (data_dir / "service_life/last_exit.json").exists()              # consumed once
    assert service_life.boot("svc-1")["previous_exit"] == "unclean"
    assert len(service_life.recent(10)) == 2


def test_exit_record_is_bounded_in_time_and_written_before_exit(data_dir, monkeypatch):
    import threading, time
    service._record_exit("rss_over_max", 401.0)
    assert json.loads((data_dir / "service_life/last_exit.json").read_text())["reason"] == "rss_over_max"
    gate = threading.Event()
    # Unblock after the timeout check. A successful wait returns True, which
    # is not a mapping and used to crash the test's thread in the next case.
    finished = threading.Event()

    def delayed_detail(mb):
        gate.wait(10)
        return {}

    monkeypatch.setattr(service, "_exit_detail", delayed_detail)
    monkeypatch.setattr(service_life, "exit_record", lambda *a, **kw: finished.set())
    t0 = time.time()
    service._record_exit("rss_over_max", 401.0, wait_s=0.2)
    assert time.time() - t0 < 2
    assert not finished.is_set()
    gate.set()
    assert finished.wait(2)


def test_records_never_raise_when_the_disk_write_fails(monkeypatch):
    monkeypatch.setattr(service_life, "_write", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    service_life.exit_record("rss_over_max", rss_mb=1)
    service_life.sample(1.0, now=5_000_000.0)
    assert service_life.trim() in (True, False)


def test_ops_lists_restarts_and_cgroup(data_dir):
    service_life.boot("svc-1")
    o = service.ops()
    assert o["restarts"] and "cgroup" in o


def test_stale_snapshot_answers_busy_instead_of_building_in_the_service(monkeypatch):
    monkeypatch.setitem(web.SNAPSHOTS, "tsnap", ("x:y", 10, 60))
    prebuilt.write("tsnap", {("tsnap", "a"): {"v": 1}})
    monkeypatch.setitem(web.SNAPSHOTS, "tsnap", ("x:y", 10, -1))                   # older than its max age
    calls = []
    with pytest.raises(web.Busy):
        web.cached(("tsnap", "a"), lambda: calls.append(1) or {"v": 2})
    assert calls == [] and web.cache_stats()["stale_snapshot_refused"] >= 1
    assert web.cached(("tsnap", "b"), lambda: calls.append(1) or {"v": 3}) == {"v": 3}   # never built: still built here
    monkeypatch.setenv("SPORTS_PREBUILT_STALE_BUILD", "1")                          # owner switch: old behaviour
    assert web.cached(("tsnap", "a"), lambda: calls.append(1) or {"v": 2}) == {"v": 2} and calls == [1, 1]


def test_research_body_is_byte_identical_to_the_former_per_request_encoding(monkeypatch, tmp_path):
    from datetime import datetime, timedelta, timezone
    from sports import expansion_board as eb, expansion_research as er
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SCOUT_SOCCER_ENABLED", "1")
    monkeypatch.setattr(eb, "_PREPARED", {})
    monkeypatch.setattr(eb, "_RESEARCH_BODIES", {})
    now = datetime.now(timezone.utc)
    iso = lambda d: d.strftime("%Y-%m-%dT%H:%M:%SZ")
    row = {"sport": "soccer", "platform": "prizepicks", "offer_id": "1", "revision": "r", "event_id": "e",
           "player_id": "p", "stat": "shots", "scope": "full_game", "line": 1.5, "start": iso(now + timedelta(hours=2)),
           "observed_at": iso(now)}
    eb.save("soccer", [row], {}, iso(now))
    (tmp_path / "soccer/research.json").write_text(json.dumps(
        {"sport": "soccer", "at": iso(now), "players": {er.key(row): {"identity": None, "games": []}}}))
    req = SimpleNamespace(query={"sport": "soccer", "research": "1"})
    code, body, ctype = eb.http_board(req)
    _, data = eb.board(SimpleNamespace(query={"sport": "soccer"}))
    assert code == 200 and ctype == "application/json"
    assert body == web._json(200, er.attach("soccer", data))[1]
    assert eb.http_board(req)[1] is body                                          # shared, not re-encoded
    (tmp_path / "soccer/research.json").write_text(json.dumps({"sport": "soccer", "at": "x", "players": {}}))
    assert eb.http_board(req)[1] != body                                          # new research file, new body


def test_so5_high_water_record_names_what_was_served_and_is_rate_limited(data_dir, monkeypatch):
    """sweep 2026-11-23 SO-5: the Nov 21 rss_over_max restart left only the exit record (7 min after RSS jumped). Crossing
    the trim threshold now writes one record (at most every 10 min) that ops lists as rss_high."""
    from types import SimpleNamespace
    monkeypatch.setattr(service, "_HIGH", {"at": 0.0})
    started = []
    monkeypatch.setattr(service.threading, "Thread", lambda **kw: started.append(kw) or SimpleNamespace(start=lambda: None))
    assert service._note_high(378.0, now=10_000.0) is True
    started[-1]["target"]()                                       # run the record synchronously for the check
    assert service._note_high(386.0, now=10_300.0) is False       # inside 10 min: nothing new
    assert service._note_high(390.0, now=10_700.0) is True
    started[-1]["target"]()
    recs = service_life.high_recent(5)
    assert [r["rss_mb"] for r in recs[-2:]] == [378.0, 390.0]
    assert {"serving", "inflight", "web_cache", "children", "rss_tail"} <= set(recs[-1])
    assert service.ops()["rss_high"][-1]["rss_mb"] == 390.0


def test_so5_high_water_never_raises(data_dir, monkeypatch):
    monkeypatch.setattr(service, "_HIGH", {"at": 0.0})
    monkeypatch.setattr(service_life, "_dir", lambda: (_ for _ in ()).throw(OSError("disk full")))
    assert service_life.high_water({"rss_mb": 1}) is None and service_life.high_recent() == []
    monkeypatch.setattr(service.threading, "Thread", lambda **kw: (_ for _ in ()).throw(RuntimeError("no threads")))
    assert service._note_high(390.0, now=1.0) is False


# ---------------------------------------------------------------------- Dec 25 2026: a stop that Render asks for, and what it proves

@pytest.fixture
def health(monkeypatch):
    import time
    h = {**service_life._HEALTH, "born": time.monotonic() - 3600, "answered": None, "gap": None, "kills": None, "killed": None, "door": time.monotonic(),
         "slow": None}
    monkeypatch.setattr(service_life, "_HEALTH", h)
    monkeypatch.setattr(service_life, "_CLAIMED", [])
    monkeypatch.setattr(service_life, "cgroup", lambda: {})
    return h


def test_the_stop_record_says_whether_the_service_was_answering(data_dir, health, monkeypatch):
    assert "not been answering" in service_life.stop_doubt()
    service_life.answered()
    assert service_life.stop_doubt() == ""
    health["answered"] -= 70
    assert "not been answering" in service_life.stop_doubt()
    service_life.answered()
    assert "not been answering" in service_life.stop_doubt(), "awake again after Render had already decided"
    health["gap"] = None
    for n in (0, 1):
        monkeypatch.setattr(service_life, "cgroup", lambda n=n: {"events": {"oom_kill": n}})
        assert ("killed" in service_life.stop_doubt()) == bool(n)
    monkeypatch.setattr(service_life, "cgroup", lambda: 1 / 0)
    assert "could not be checked" in service_life.stop_doubt()


def test_steady_answers_that_take_too_long_leave_a_doubt(data_dir, health, monkeypatch):
    """Render waits five seconds for an answer. A service that gives every one of them after six is restarted, although it never missed one."""
    import time
    now = [time.monotonic()]
    monkeypatch.setattr(service_life.time, "monotonic", lambda: now[0])

    def minutes(n, takes):
        for k in range(int(n * 60 / service_life.PULSE_S)):
            now[0] += service_life.PULSE_S
            service_life.answered()
            service_life.asked(200, takes)
    minutes(5, 0.01)
    assert service_life.stop_doubt() == ""
    minutes(2, 6.0)
    assert "too long" in service_life.stop_doubt()
    minutes(2, 0.01)
    assert "too long" in service_life.stop_doubt(), "quick again after Render had already decided"
    minutes(2, 0.01)
    assert service_life.stop_doubt() == ""
    for _ in range(3):                                               # its own question is still waiting: no result at all
        now[0] += service_life.PULSE_S
        service_life.answered()
    assert "too long" in service_life.stop_doubt()
    minutes(5, 0.01)
    service_life.asked(503, 0.01)
    assert "too long" in service_life.stop_doubt(), "refused is not answered"
    monkeypatch.setenv("SPORTS_STOP_ASK", "0")
    assert service_life.stop_doubt() == "", "switched off: only how often it was asked counts"


@pytest.mark.parametrize("slow", [0, 2.5])
def test_it_asks_its_own_front_door(data_dir, health, monkeypatch, slow):
    """The real web server and its real answer, with a disk that is slow or not."""
    import threading, time
    monkeypatch.setattr(service_life, "ASK_S", 1.5)
    monkeypatch.setattr(web.store, "db_path", lambda real=web.store.db_path: time.sleep(slow) or real())
    health["door"] = None
    srv = service.Server(("127.0.0.1", 0))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        service_life.ask(srv.server_address[1])
        assert health["answered"] is None, "its own question never stands in for Render's"
        service_life.answered()
        assert bool(service_life.stop_doubt()) == bool(slow) and (health["door"] is None) == bool(slow)
    finally:
        srv.shutdown()
        srv.server_close()
    health["slow"] = None
    service_life.ask(srv.server_address[1])
    assert health["slow"] is not None, "nobody listens any more"


SLOW_LIFE = """
import sys, time
from sports import service, service_life, web
service_life._HEALTH["born"] -= 3600                  # it has been up for an hour
service_life.PULSE_S, service_life.ASK_S = .5, 3.0
real, slow = web.store.db_path, float(sys.argv.pop())
web.store.db_path = lambda: time.sleep(slow) or real()
service.main([])
"""


@pytest.mark.skipif(__import__("os").name != "posix", reason="Render stops a Linux process with SIGTERM")
@pytest.mark.parametrize("slow", [0, 4.5])
def test_a_real_service_that_answers_steadily_but_too_slowly(tmp_path, slow):
    import os, signal, socket, subprocess, sys, time, urllib.request
    from pathlib import Path
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("SPORTS_", "SCOUT_", "RENDER"))}
    env.update(SPORTS_DATA_DIR=str(tmp_path), CS2_DATA_DIR=str(tmp_path), RENDER_GIT_COMMIT="aaa", PORT=str(port), SPORTS_TOKEN_SECRET="s" * 40,
               SPORTS_RECORD_WARM_1221="0")                         # nothing heavy starts beside the questions
    p = subprocess.Popen([sys.executable, "-c", SLOW_LIFE, str(slow)], cwd=Path(service.__file__).parents[1], env=env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        good, t0 = 0, time.time()
        while good < 4 and time.time() - t0 < 60:                    # Render's part: every one of these is answered
            try:
                good += urllib.request.urlopen(f"http://127.0.0.1:{port}/api/sports/health", timeout=10).status == 200
            except OSError:
                pass
            time.sleep(.5)
        assert good == 4
        p.send_signal(signal.SIGTERM)
        p.wait(25)
    finally:
        p.kill()
        p.wait()
    end = json.loads((tmp_path / "service_life/last_exit.json").read_text())
    assert end["reason"] == "sigterm" and ("too long" in end["doubt"] if slow else end["doubt"] == "")


def test_a_start_that_dies_early_has_used_the_exit_record_up(data_dir, health):
    service._record_exit("sigterm", doubt="")
    service_life.claim()
    assert not (data_dir / "service_life/last_exit.json").exists()
    service_life._CLAIMED.clear()                                    # that start died here, before boot()
    service_life.claim()
    assert service_life.boot("svc-1")["previous_exit"] == "unclean"
    service._record_exit("sigterm", doubt="")
    service_life.claim()
    prev = service_life.boot("svc-1")["previous_exit"]
    assert prev["reason"] == "sigterm" and prev["doubt"] == ""
    assert service_life.boot("svc-1")["previous_exit"] == "unclean"


@pytest.mark.skipif(__import__("os").name != "posix", reason="Render stops a Linux process with SIGTERM")
def test_the_real_service_stopped_and_killed(tmp_path):
    import os, signal, socket, subprocess, sys, time, urllib.request
    from pathlib import Path
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("SPORTS_", "SCOUT_", "RENDER"))}
    env.update(SPORTS_DATA_DIR=str(tmp_path), CS2_DATA_DIR=str(tmp_path), RENDER_GIT_COMMIT="aaa", PORT=str(port), SPORTS_TOKEN_SECRET="s" * 40)
    for sig in (signal.SIGTERM, signal.SIGKILL, signal.SIGKILL):
        p = subprocess.Popen([sys.executable, "-m", "sports.service"], cwd=Path(service.__file__).parents[1], env=env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(120):
                try:
                    if urllib.request.urlopen(f"http://127.0.0.1:{port}/api/sports/health", timeout=5).status == 200:
                        break
                except OSError:
                    time.sleep(.5)
            p.send_signal(sig)
            p.wait(25)
        finally:
            p.kill()
            p.wait()
    ends = [json.loads(x)["previous_exit"] for x in (tmp_path / "service_life/restarts.jsonl").read_text().splitlines()]
    assert ends[0] == "unclean" and (ends[1]["reason"], ends[1]["doubt"]) == ("sigterm", "") and ends[2] == "unclean"
