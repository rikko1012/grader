"""start-1223: the boards of the process before a restart (board_handoff), the order of the first minutes and the stop (start_order)."""
import json
import os
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import pytest

import board_handoff as bh
import self_audit
import server
import start_order
import supplemental_quotes as sq
import workspace_api
import workspace_expansion
import workspace_ready as wr
import workspace_sports as ws
from tests.test_workspace_api import API, call, env  # noqa: F401

ROOT = Path(server.__file__).resolve().parent


def _iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _body(lock_in=3600, n=40):
    lock = _iso(time.time() + lock_in)
    return json.dumps({"sport": "nba", "records": [{"id": i, "event": {"start_utc": lock, "lock_utc": lock}} for i in range(n)]}).encode()


class Srv:
    """What the kept boards need of the server module."""
    compress_br = staticmethod(server.compress_br)
    _RESULTS = {}

    @staticmethod
    def _board_stale(key):
        return 60


@pytest.fixture
def boards(monkeypatch):
    import league_ready
    ws.reset()
    bh.reset()
    league_ready.reset()
    workspace_expansion.reset()
    monkeypatch.setattr(self_audit, "enabled", lambda: False)
    monkeypatch.setattr(sq, "CACHE", {})
    monkeypatch.setattr(sq, "_inputs", lambda sport, now: ((), (), None, None, ()))
    monkeypatch.setattr(Srv, "_RESULTS", {})
    import card_books
    monkeypatch.setattr(card_books, "prepare", lambda *a: None)
    yield
    ws.reset()
    bh.reset()
    league_ready.reset()
    workspace_expansion.reset()


def _made(sport="nba", body=None, age=20.0, until=None):
    """A finished answer of the old process."""
    now = time.time()
    body = body or _body()
    etag, br = server.compress_br(body, "application/json")
    wr._READY[sport] = {"body": body, "etag": etag, "br": br, "at": now - age, "snap_at": now - age, "gen": 1,
                        "until": until if until is not None else float("inf"), "same": (), "have": set(), "prices": ()}
    return body


def _restart(tmp_path):
    """Save, forget everything the process knew, load."""
    bh.save(Srv, tmp_path)
    ws.reset()
    bh.reset()
    return bh.load(tmp_path)


def _slow(gate, body=b'{"own":1}' + b" " * 3000):
    n = []

    def make(srv, sport):
        n.append(sport)
        assert gate.wait(20)
        ws._SNAP[sport] = dict(ws._SNAP[sport], body=b"{}", gen=1, at=time.time())
        return body, ws._SNAP[sport], None
    make.n = n
    return make


@pytest.fixture
def quick_snapshot(monkeypatch):
    monkeypatch.setattr(ws, "snapshot", lambda srv, lg: None)


def test_the_first_readers_get_the_last_board_byte_for_byte_until_the_own_one_is_made(boards, quick_snapshot, tmp_path):
    body = _made()
    etag, br = wr._READY["nba"]["etag"], wr._READY["nba"]["br"]
    assert _restart(tmp_path) == ["nba"] and not (tmp_path / bh.NAME).exists()          # used once
    gate = threading.Event()
    make = _slow(gate)
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=60) as pool:
        got = list(pool.map(lambda _: wr.answer(Srv, "nba", make), range(700)))
    assert time.time() - t0 < 5 and make.n == ["nba"]                                    # nobody waits, one build
    assert all(g["body"] == body and g["etag"] == etag and g["br"] == br for g in got)
    gate.set()
    t0 = time.time()
    while ("nba" not in wr._READY or bh.state()["kept"]) and time.time() - t0 < 10:      # the kept one goes a moment after the new one is there
        time.sleep(.01)
    assert wr.answer(Srv, "nba", make)["body"].startswith(b'{"own":1}') and bh.state()["kept"] == []


@pytest.mark.parametrize("change, why", [("old", "too old"), ("lock", "a game started"), ("price", "a price ended"),
                                         ("switch", "switch or hold changed"), ("hold", "switch or hold changed"), ("code", "other program"),
                                         ("bytes", "damaged"), ("off", None)])
def test_a_board_in_doubt_is_never_carried_over(boards, monkeypatch, tmp_path, change, why):
    _made(body=_body(lock_in=30 if change == "lock" else 3600), until=time.time() + 5 if change == "price" else None)
    if change == "code":
        monkeypatch.setattr(bh, "code", lambda: "another release")
    bh.save(Srv, tmp_path)
    if change == "code":
        monkeypatch.undo()
        monkeypatch.setattr(self_audit, "enabled", lambda: False)
    ws.reset()
    bh.reset()
    later = time.time()
    if change == "old":
        later += wr.BOARD_S - 19
    elif change == "lock":
        later += 31
    elif change == "price":
        later += 6 + wr.GRACE_S
    elif change == "switch":
        monkeypatch.setenv("SCOUT_BOOK_NOVIG", "0")
    elif change == "hold":
        monkeypatch.setattr(self_audit, "holds_of", lambda sport: {("prizepicks", "1"): {"why": "x"}})
    elif change == "off":
        monkeypatch.setenv("SCOUT_BOARD_HANDOFF", "0")
    elif change == "bytes":
        raw = bytearray((tmp_path / bh.NAME).read_bytes())
        raw[-5] ^= 255
        (tmp_path / bh.NAME).write_bytes(raw)
    bh.load(tmp_path, now=later if change == "old" else None)
    assert bh.first("nba", now=later) is None and not (tmp_path / bh.NAME).exists()
    assert bh.STATS["refused"] == ({why: 1} if why else {})


def test_the_program_number_covers_every_module_that_makes_a_board(monkeypatch, tmp_path):
    """A release that changes only a chance, a letter or a table never shows the last release's grades; pages and tests may change."""
    files = ["workspace_api.py", "every_track.py", "letter_containment.py", "offer_contracts/expansion_px.py", "offer_contracts/expansion_cal_tier.py",
             "gradecore/chance_cal.py", "sports/model/artifacts/table.json", "lol/model.json.gz", "igl.csv", "requirements.txt"]
    free = ["web/v3/board.css", "web/v3/player.js", "tests/test_x.py", "sports/tests/test_y.py", "README.md", ".cache/a.json"]
    for name in files + free:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_bytes(b"one\n")
    monkeypatch.setattr(bh, "HERE", tmp_path)

    def number():
        monkeypatch.setattr(bh, "_CODE", [None])
        return bh.code()
    seen = [number()]
    for name in files:
        (tmp_path / name).write_bytes(b"two\n")
        seen.append(number())
    assert len(set(seen)) == len(files) + 1
    for name in free:
        (tmp_path / name).write_bytes(b"two\n")
    assert number() == seen[-1]
    (tmp_path / "igl.csv").write_bytes(b"two\r\n")
    assert number() == seen[-1]                            # the same text with another line end
    (tmp_path / "igl.csv").rename(tmp_path / "igm.csv")
    assert number() != seen[-1]


@pytest.mark.parametrize("name", ["offer_contracts/expansion_px.py", "offer_contracts/expansion_cal_tier.py", "every_track.py",
                                  "letter_containment.py", "gradecore/chance_cal.py"])
def test_a_board_of_another_release_is_refused_whatever_module_changed(boards, monkeypatch, tmp_path, name):
    real, changed = Path.read_bytes, ROOT / name
    assert changed.is_file()
    _made()
    monkeypatch.setattr(bh, "_CODE", [None])
    bh.save(Srv, tmp_path)
    ws.reset()
    bh.reset()
    monkeypatch.setattr(bh, "_CODE", [None])               # the next release's process
    monkeypatch.setattr(Path, "read_bytes", lambda p: real(p) + (b"# px-3\n" if p == changed else b""))
    assert bh.load(tmp_path) == [] and bh.first("nba") is None and bh.STATS["refused"] == {"other program": 1}


def test_the_number_is_ready_before_the_stop_needs_it(boards, monkeypatch, tmp_path):
    monkeypatch.setattr(bh, "_CODE", [None])
    assert bh.load(tmp_path) == []                         # nothing was left by a process before
    end = time.time() + 30
    while bh._CODE[0] is None and time.time() < end:
        time.sleep(.05)
    assert bh._CODE[0]


def test_a_price_that_ended_a_moment_ago_follows_the_rule_of_the_kept_boards(boards, monkeypatch, tmp_path):
    body = _made(until=time.time() + 5)
    _restart(tmp_path)
    assert bh.first("nba", now=time.time() + 20)["body"] == body
    monkeypatch.setenv("SCOUT_BOARD_GRACE", "0")
    assert bh.first("nba", now=time.time() + 20) is None


@pytest.mark.parametrize("raw", [b"", b"nonsense", bh.MAGIC + b"99\n{}", bh.MAGIC + b"2\n{}"])
def test_an_odd_file_is_deleted_and_the_start_is_as_before(boards, tmp_path, raw):
    (tmp_path / bh.NAME).write_bytes(raw)
    (tmp_path / (bh.NAME + ".tmp")).write_bytes(b"half")
    assert bh.load(tmp_path) == [] and list(tmp_path.iterdir()) == [] and bh.first("nba") is None


def test_the_file_is_bounded_and_carries_nothing_personal(boards, monkeypatch, tmp_path):
    now = time.time()
    proof_until = now + 30
    body = _made("nba", until=now + 20)
    wr._READY["nba"]["proof_until"] = proof_until
    _made("nfl")
    monkeypatch.setenv("SCOUT_BOARD_GRACE", "1")
    monkeypatch.setenv("SCOUT_TEST_SECRET", "very-secret-value")
    monkeypatch.setattr(bh, "MOST_BYTES", len(wr._READY["nba"]["br"]) + 5)
    wr._ASKED["nba"] = now
    assert len(bh.save(Srv, tmp_path, now=now)) == 1
    raw = (tmp_path / bh.NAME).read_bytes()
    head = json.loads(raw[len(bh.MAGIC):].split(b"\n", 1)[1][:int(raw[len(bh.MAGIC):].split(b"\n", 1)[0])])
    assert set(head) == {"saved_at", "code", "asked", "boards"} and head["asked"] == ["nba"] and b"very-secret-value" not in raw
    saved, = head["boards"]
    assert set(saved) == {"sport", "etag", "at", "snap_at", "until", "proof_until", "lock", "state", "size", "bytes", "sha"}
    assert saved["proof_until"] == proof_until and saved["until"] == now + 20
    # Price grace is still active when the independent research proof ends.
    assert bh.load(tmp_path, now=now) == ["nba"]
    assert bh.first("nba", now=proof_until - .001)["body"] == body
    assert bh.first("nba", now=proof_until) is None
    assert bh.STATS["refused"] == {"research expired": 1}


def test_a_reader_never_hangs_while_the_first_board_is_made(boards, quick_snapshot, monkeypatch):
    monkeypatch.setattr(bh, "FIRST_WAIT_S", 0.3)
    gate = threading.Event()
    make = _slow(gate)

    def ask(_):
        t0 = time.time()
        with pytest.raises(bh.NotYet):
            wr.answer(Srv, "nba", make)
        return time.time() - t0
    with ThreadPoolExecutor(max_workers=100) as pool:
        assert max(pool.map(ask, range(300))) < 3
    assert make.n == ["nba"]
    gate.set()
    monkeypatch.setattr(bh, "FIRST_WAIT_S", 9.0)
    assert wr.answer(Srv, "nba", make)["body"].startswith(b'{"own":1}') and make.n == ["nba"]


def _route(env, monkeypatch, sport):
    import http.client

    import whop_auth
    c = http.client.HTTPConnection("127.0.0.1", env.port, timeout=30)
    c.request("GET", API + "board?sport=" + sport, headers={"Cookie": whop_auth.COOKIE + "=good-m1", "Accept-Encoding": "br"})
    r = c.getresponse()
    out = r.status, r.read(), dict(r.getheaders())
    c.close()
    return out


@pytest.mark.parametrize("sport", ["nba", "soccer"])
def test_the_route_says_try_again_in_a_moment(env, boards, monkeypatch, sport):  # noqa: F811
    gate = threading.Event()
    monkeypatch.setenv("SCOUT_SOCCER_ENABLED", "1")
    monkeypatch.setattr(ws, "on", lambda h, q, owner: True)
    monkeypatch.setattr(workspace_api, "_v3_request", lambda h: True)
    monkeypatch.setattr(ws, "snapshot", lambda srv, lg: gate.wait(20) and None)
    monkeypatch.setattr(workspace_expansion, "snapshot", lambda srv, sp: gate.wait(20) and None)
    monkeypatch.setattr(bh, "FIRST_WAIT_S", 0.2)
    try:
        st, body, h = _route(env, monkeypatch, sport)
        assert st == 503 and json.loads(body) == {"error": "board_starting"} and h["Retry-After"] == str(bh.RETRY_S)
    finally:
        gate.set()


@pytest.mark.parametrize("ready", ["1", "0"])
def test_a_soccer_board_is_carried_over_too(env, boards, monkeypatch, tmp_path, ready):  # noqa: F811
    monkeypatch.setenv("SCOUT_LEAGUES_READY", ready)                          # kept by league_ready, or the way of before
    monkeypatch.setenv("SCOUT_SOCCER_ENABLED", "1")
    monkeypatch.setattr(ws, "on", lambda h, q, owner: True)
    monkeypatch.setattr(workspace_api, "_v3_request", lambda h: True)
    snap = {"body": _body().replace(b'"nba"', b'"soccer"'), "index": {}, "at": time.time() - 10, "feeds": {}}
    monkeypatch.setitem(workspace_expansion._SNAP, "soccer", snap)
    monkeypatch.setattr(workspace_expansion, "snapshot", lambda srv, sp: workspace_expansion._SNAP.get(sp))
    monkeypatch.setattr(workspace_api, "_comparison_body", lambda h, sport, s, body: body)
    old = _route(env, monkeypatch, "soccer")
    assert old[0] == 200 and old[2]["Content-Encoding"] == "br"
    folder = tmp_path / "disk"
    folder.mkdir()
    assert [r["sport"] for r in bh.save(server, folder)] == ["soccer"]
    import league_ready
    bh.reset()
    league_ready.reset()
    server._RESULTS.clear()
    workspace_expansion._SNAP.clear()
    assert bh.load(folder) == ["soccer"] and bh.FIRST == ["soccer"]
    gate = threading.Event()

    def slow(srv, sp):
        gate.wait(20)
        workspace_expansion._SNAP["soccer"] = snap
        return snap
    monkeypatch.setattr(workspace_expansion, "snapshot", slow)
    t0 = time.time()
    new = _route(env, monkeypatch, "soccer")
    assert time.time() - t0 < 5 and new[0] == 200 and new[1] == old[1] and new[2]["ETag"] == old[2]["ETag"]
    gate.set()
    t0 = time.time()
    while not ("soccer" in bh._DONE or "soccer" in league_ready._READY) and time.time() - t0 < 10:
        time.sleep(.01)
    again = _route(env, monkeypatch, "soccer")
    assert again[1] == old[1] and bh.state()["kept"] == [] and bh.STATS["sent"] == 1


def test_an_answer_that_left_the_store_is_not_saved_under_another_ones_age(boards, tmp_path):
    body = _body()
    bh.note("soccer", body, {"at": time.time()})
    other = bytes(bytearray(body))
    etag, br = server.compress_br(other, "application/json")
    Srv._RESULTS[("!br", ("ws_board", "soccer"))] = (time.time(), (other, etag), br, time.time() + 60)
    assert bh.save(Srv, tmp_path) == []


# --------------------------------------------------------------------------------------------------------- the order

@pytest.fixture
def order(monkeypatch):
    monkeypatch.setattr(start_order, "STATE", {"began": None, "steps": [], "over": False, "stopping": False})


def test_each_step_waits_for_the_one_before_it_and_none_can_hold_the_rest_for_ever(order):
    log, clock = [], [0.0]
    q = start_order.Queue(clock=lambda: clock[0], nap=lambda s: (clock.__setitem__(0, clock[0] + s), time.sleep(.002)))
    q.add("boards", lambda: log.append("boards"), done=lambda: clock[0] >= 30, most=90)
    q.add("broken", lambda: 1 / 0, most=5)
    q.add("stuck", threading.Thread(target=lambda: (log.append("stuck"), time.sleep(30)), daemon=True), most=40)
    q.add("last", lambda: log.append("last"), most=5)
    q.run()
    steps = {s["step"]: s for s in start_order.STATE["steps"]}
    assert log == ["boards", "stuck", "last"] and start_order.STATE["over"]
    assert steps["boards"]["why"] == "done" and steps["broken"]["at_s"] >= 30
    assert steps["stuck"]["why"] == "limit" and 40 <= steps["stuck"]["held_s"] < 42 and steps["last"]["at_s"] >= 70


def test_the_switch_starts_everything_at_once_as_before(order, monkeypatch):
    monkeypatch.setenv("SCOUT_START_ORDER", "0")
    log = []
    q = start_order.Queue()
    q.add("a", threading.Thread(target=lambda: log.append("a"), daemon=True), done=lambda: False, most=600)
    q.add("b", threading.Thread(target=lambda: log.append("b"), daemon=True), done=lambda: False, most=600)
    assert q.start() is None
    time.sleep(.3)
    assert sorted(log) == ["a", "b"]


def test_the_server_answers_before_anything_else_begins_and_every_loop_is_still_started():
    main = open(server.__file__, encoding="utf-8").read().split('if __name__ == "__main__":')[-1]
    first = main.index('name="http").start()')
    for early in ("apply_default_flags()", "apply_namesake_switch()", "tune_allocator()", "start_order.on_signal()"):
        assert main.index(early) < first
    for name in ("board-ready-warm", "underdog-board", "dota-pp-direct-poll", "lol-center", "spent-copies", "research", "warm-start",
                 "autobuild-warm", "dota-forecast", "role-averages", "preload", "settle", "settle-2399658", "cleanup", "pack-cache",
                 "research-index", "learning"):
        assert main.index(f'name="{name}"') > first, name
    for call_ in ("book_providers.start(", 'search_players("a")', '"potd").start(', "workspace_alerts.start(", '"bell_feed").start(',
                  '"self_audit").start(', "letter_containment.start(", "cs2_picks.start(", '"storage_ops").start(', "mark_live("):
        assert main.index(call_) > first, call_
    at = [main.index(f'later.add("{s}"') for s in ("nba-nfl", "other boards", "pictures", "warm-start", "preload", "learning", "self-audit")]
    assert at == sorted(at) and main.rindex("later.start()") > at[-1] and "start_order.stop(" in main


def test_the_other_boards_are_made_one_at_a_time_the_ones_in_use_first(boards, monkeypatch):
    got, now = [], []

    def snapshot(srv, sport):
        now.append(sport)
        assert len(now) == 1
        time.sleep(.01)
        now.remove(sport)
        got.append(sport)
        if sport == "tennis":
            raise OSError("down")
    monkeypatch.setenv("SPORTS_API", "1")
    monkeypatch.setenv("SCOUT_SOCCER_ENABLED", "1")
    monkeypatch.setenv("SCOUT_TENNIS_ENABLED", "1")
    monkeypatch.setattr(workspace_api, "_new_on", lambda: ("nhl", "cfb"))
    monkeypatch.setattr(workspace_api, "_adapter", lambda sport: type("A", (), {"snapshot": staticmethod(snapshot)}))
    bh.FIRST[:] = ["nba", "cfb", "tennis"]
    start_order.boards_with_games(None)
    assert got == ["cfb", "tennis", "soccer", "nhl"]


# ---------------------------------------------------------------------------------------------------------- the stop

def test_the_stop_never_waits_for_a_slow_disk(order, monkeypatch, tmp_path):
    monkeypatch.setattr(bh, "save", lambda srv, folder: time.sleep(30))
    monkeypatch.setattr(start_order, "SAVE_S", 0.3)
    ended, t0 = [], time.time()
    start_order.stop(None, tmp_path, end=ended.append, nap=lambda s: None)
    assert ended == [0] and time.time() - t0 < 3 and start_order.SAVE_S + start_order.LAST_ANSWERS_S <= 5


CHILD = r'''
import sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.path.insert(0, sys.argv[1])
import start_order
start_order.on_signal()
import board_handoff as bh, server, workspace_ready as wr
body = b'{"sport":"nba","records":[]}' + b" " * 5000
now = time.time()
etag, br = server.compress_br(body, "application/json")
wr._READY["nba"] = {"body": body, "etag": etag, "br": br, "at": now, "snap_at": now, "gen": 1, "until": float("inf")}
print("ready", flush=True)
start_order.wait_for_stop()
start_order.stop(server, sys.argv[2])
'''


@pytest.mark.skipif(os.name != "posix", reason="Render stops a Linux process with SIGTERM")
def test_sigterm_saves_the_boards_and_ends_the_process_within_five_seconds(tmp_path):
    env_ = dict(os.environ, CS2_DATA_DIR=str(tmp_path))
    p = subprocess.Popen([sys.executable, "-c", CHILD, str(ROOT), str(tmp_path)], stdout=subprocess.PIPE, env=env_, cwd=ROOT)
    try:
        for line in p.stdout:
            if line.strip() == b"ready":
                break
        t0 = time.time()
        p.send_signal(signal.SIGTERM)
        assert p.wait(10) == 0 and time.time() - t0 < 5.5
    finally:
        p.kill()
    bh.reset()
    assert bh.load(tmp_path) in (["nba"], [])             # [] = another environment here than in the child
    assert not (tmp_path / bh.NAME).exists()



MAIN = r'''
import json, os, sys, textwrap, threading, time, urllib.request
sys.path.insert(0, sys.argv[1])
import server, start_order, workspace_ready, workspace_alerts, book_providers
os.environ["SCOUT_DOTA_FORECAST_JOB"] = "1"
server.HOST, server.PORT = "127.0.0.1", 0
log, real, port = [], threading.Thread.start, []


class HTTP(server.ThreadingHTTPServer):
    def __init__(self, *a):
        super().__init__(*a)
        port.append(self.server_address[1])


def begin(t):                                            # only the web server really runs here: nothing asks anybody outside for anything
    if t.name in ("http", "start-order", "stop-save") or "process_request" in t.name or t.name == "health-diagnostics":
        return real(t)
    log.append(t.name)


threading.Thread.start = begin
server.ThreadingHTTPServer = HTTP
book_providers.start = lambda *a: log.append("book providers")
server.esports_cal.mark_live = lambda *a: log.append("mark live")
start_order.Queue.start = lambda q: log.append([s[0] for s in q.steps])
early = []


def wait():
    t0 = time.time()
    with urllib.request.urlopen(f"http://127.0.0.1:{port[0]}/health", timeout=10) as r:
        early.append([r.status, time.time() - t0])


start_order.wait_for_stop = wait
start_order.stop = lambda srv, folder: early.append([srv is server, str(folder) == str(server.DATA_DIR)])
src = open(server.__file__, encoding="utf-8").read().split('if __name__ == "__main__":\n')[-1]
exec(compile(textwrap.dedent(src), "main", "exec"), server.__dict__)
print("RESULT" + json.dumps({"log": log, "early": early}), flush=True)
os._exit(0)
'''


def test_the_whole_start_runs_and_health_answers_at_once(tmp_path):
    env_ = {k: v for k, v in os.environ.items() if not k.startswith(("RENDER", "RAILWAY"))}
    env_.update(CS2_DATA_DIR=str(tmp_path), PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, "-c", MAIN, str(ROOT)], capture_output=True, text=True, timeout=120, env=env_, cwd=ROOT, encoding="utf-8")
    assert "RESULT" in r.stdout, r.stderr[-3000:]
    got = json.loads(r.stdout.split("RESULT", 1)[1])
    assert got["early"][0][0] == 200 and got["early"][0][1] < 5 and got["early"][1] == [True, True]
    steps = next(x for x in got["log"] if isinstance(x, list))
    assert steps[:3] == ["nba-nfl", "other boards", "pictures"] and len(steps) == len(set(steps)) >= 18
    assert {"underdog-board", "dota-pp-direct-poll", "lol-center", "spent-copies", "book providers", "mark live"} <= {x for x in got["log"] if isinstance(x, str)}
    assert "Traceback" not in r.stderr, r.stderr[-3000:]


def test_700_readers_of_another_sport_make_one_board(boards, monkeypatch):
    n, gate = [], threading.Event()

    def read():
        n.append(1)
        gate.wait(20)
        workspace_expansion._SNAP["soccer"] = {"body": b"{}", "at": time.time()}
    monkeypatch.setattr(bh, "FIRST_WAIT_S", 0.2)

    def ask(_):
        try:
            return bh.early(None, "soccer", read)
        except bh.NotYet:
            return "again"
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=100) as pool:
        assert set(pool.map(ask, range(700))) == {"again"}
    assert n == [1] and time.time() - t0 < 15
    gate.set()
    monkeypatch.setattr(bh, "FIRST_WAIT_S", 9.0)
    assert ask(0) is None and n == [1] and ask(0) is None
