"""bugfix-1216 (live 2026-12-16: 83 switches to the public URL and 38 server errors on market-edge / sport-lines / board in 6 h).
1 a slow sports answer is not a broken private network: one more private try, no 5-minute switch to the public URL;
2 a market-edge build slower than its wait serves the last copy instead of a 503;
3 one failed read of a newer sport keeps the last good board inside its own age limit;
4 a sports board past its 20 s is served while one background build replaces it (the first member waited 5-11 s);
5 CS2 portraits: a list is kept while another builds unless a portrait was taken back; a half-written save never blocks the next."""
import json
import os
import socket
import threading
import time

import pytest

import server
import workspace_market_edge as wme
import workspace_newsports as wn
import workspace_sports as ws
from tests.test_bw_mem_1113 import routed  # noqa: F401


def test_a_slow_answer_retries_private_and_keeps_the_route(routed, monkeypatch):  # noqa: F811
    fake, seen = routed
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.delenv("SPORTS_API_INTERNAL", raising=False)
    slow = [1]

    def opener(url, head, timeout):
        if slow:
            slow.pop()
            seen.append(url)
            raise TimeoutError("timed out")
        return fake(url, head, timeout)
    monkeypatch.setattr(ws, "_open", opener)
    assert ws._service(None, "/api/sports/board", {"league": "nba"}, None, 5)[0] == 200
    assert len(seen) == 2 and all(u.startswith("http://scout-sports-api:10000/") for u in seen)
    t = ws.transport_status()
    assert t["mode"] == "private" and t["fallbacks"] == 0 and t["public_reads"] == 0 and t["slow_answers"] == 1 and t["state"] == "ok"


def test_two_slow_answers_fail_that_read_only(routed, monkeypatch):  # noqa: F811
    _fake, seen = routed
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.delenv("SPORTS_API_INTERNAL", raising=False)

    def opener(url, head, timeout):
        seen.append(url)
        raise TimeoutError("timed out")
    monkeypatch.setattr(ws, "_open", opener)
    with pytest.raises(ws.Down):
        ws._service(None, "/api/sports/board", {"league": "nba"}, None, 5)
    assert len(seen) == 2 and ws._INTERNAL["down_until"] == 0.0
    assert ws._hold("/api/sports/board", {"league": "nba"})["until"] > time.time()      # this board pauses, as any failed read
    with pytest.raises(ws.Down):
        ws._service(None, "/api/sports/history", {"league": "nba"}, None, 5)
    assert len(seen) == 3                                                               # still slow: no second try for SLOW_HOLD_S


def test_urllib_raises_a_bare_timeout_only_once_connected():
    """The rule above rests on this: a host that accepts and stays silent = TimeoutError, not URLError (a failed connection)."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    try:
        with pytest.raises(TimeoutError):
            ws._open(f"http://127.0.0.1:{s.getsockname()[1]}/", {}, 0.3)
    finally:
        s.close()


def test_market_edge_serves_the_last_copy_while_a_slow_build_runs(monkeypatch):
    for name, val in (("_RESULTS", {}), ("_INFLIGHT", {}), ("_RES_BYTES", [0, 0.0])):
        monkeypatch.setattr(server, name, val)
    monkeypatch.setattr(wme, "TTL", 0.05)
    monkeypatch.setattr(wme, "WAIT", 0.2)
    gate, builds = threading.Event(), []

    def build(srv, sport, now=None):
        builds.append(sport)
        if len(builds) > 1:
            gate.wait(10)
        return 200, {"sport": sport, "n": len(builds)}
    monkeypatch.setattr(wme, "build", build)
    first = wme.shared(server, "nba")
    time.sleep(0.1)
    t0 = time.time()
    try:
        assert [wme.shared(server, "nba") for _ in range(5)] == [first] * 5      # was: the first waits, the rest 503
        assert time.time() - t0 < 1
    finally:
        gate.set()
    end = time.time() + 5
    while wme.shared(server, "nba") == first and time.time() < end:
        time.sleep(0.05)
    assert wme.shared(server, "nba") != first and len(builds) >= 2


def test_market_edge_failed_refresh_keeps_the_last_copy(monkeypatch):
    for name, val in (("_RESULTS", {}), ("_INFLIGHT", {}), ("_RES_BYTES", [0, 0.0])):
        monkeypatch.setattr(server, name, val)
    monkeypatch.setattr(wme, "TTL", 0.05)
    answers = [(200, {"ok": 1})]
    monkeypatch.setattr(wme, "build", lambda srv, sport, now=None: answers[0])
    first = wme.shared(server, "nfl")
    answers[0] = (503, {"error": "board_unavailable"})
    time.sleep(0.1)
    for _ in range(3):
        assert wme.shared(server, "nfl") == first
        time.sleep(0.05)


def test_newer_sport_keeps_its_last_board_inside_the_age_limit(monkeypatch):
    monkeypatch.setenv(wn.switch_name("cbb"), "1")

    class Srv:
        @staticmethod
        def shared(*a, **k):
            raise ws.Down("TimeoutError")
    now = time.time()
    good = {"body": b"{}", "index": {}, "rows": 3, "at": now - 25, "built_at": now - 30}
    monkeypatch.setattr(wn, "_SNAP", {"cbb": good})
    assert wn.snapshot(Srv, "cbb") is good                                         # one failed read: the board stays
    good["built_at"] = now - wn.SNAPSHOT_MAX_AGE_S - 1
    assert wn.snapshot(Srv, "cbb") is None                                         # past its own limit: gone, as before
    monkeypatch.setattr(wn, "_SNAP", {})
    assert wn.snapshot(Srv, "cbb") is None                                         # never read: unavailable
    monkeypatch.setattr(wn, "_SNAP", {"cbb": dict(good, built_at=now)})
    monkeypatch.delenv(wn.switch_name("cbb"))
    assert wn.snapshot(Srv, "cbb") is None                                         # switched off: never served


@pytest.mark.parametrize("kind", server.STALE_BOARDS)
def test_a_sports_board_past_its_ttl_answers_at_once_and_one_build_replaces_it(monkeypatch, kind):
    for name, val in (("_RESULTS", {}), ("_INFLIGHT", {}), ("_RES_BYTES", [0, 0.0])):
        monkeypatch.setattr(server, name, val)
    gate, builds = threading.Event(), []

    def compute():
        builds.append(1)
        if len(builds) > 1:
            gate.wait(10)
        return 200, b"%d" % len(builds)
    key = (kind, "nba")
    assert server.shared(key, compute, ttl=0.05) == (200, b"1")
    time.sleep(0.1)
    t0 = time.time()
    try:
        assert [server.shared(key, compute, ttl=0.05) for _ in range(20)] == [(200, b"1")] * 20
        assert time.time() - t0 < 1 and len(builds) <= 2                    # one build for everyone, nobody waits for it
    finally:
        gate.set()


def test_board_stale_covers_only_the_sports_boards_and_has_an_off_switch(monkeypatch):
    monkeypatch.delenv("SCOUT_BOARD_STALE_S", raising=False)
    assert server._board_stale(("ws_expansion", "soccer")) == 60
    assert server._board_stale(("ws_sp_check", "x")) is None and server._board_stale(("ws_board",)) is None and server._board_stale("x") is None
    monkeypatch.setenv("SCOUT_BOARD_STALE_S", "0")
    assert server._board_stale(("ws_expansion", "soccer")) is None
    monkeypatch.setenv("SCOUT_BOARD_STALE_S", "9999")
    assert server._board_stale(("ws_sports", "nba")) == 60                   # never past the slip check's own 120 s limit


def test_added_portraits_keep_the_last_list_a_removed_one_never_shows(monkeypatch):
    import img_index as ix
    import img_restart as restart
    state = {"v": 1, "r": 1}
    monkeypatch.setattr(ix.ic, "start_warmer", lambda: None)
    monkeypatch.setattr(restart, "version", lambda: state["v"])
    monkeypatch.setattr(restart, "removals", lambda: state["r"])
    good = b'{"n":{},"p":{"1":["/img/a"]},"tn":{}}'
    monkeypatch.setattr(ix, "_MEMO", {})
    monkeypatch.setattr(ix, "build", lambda srv, sport: (b"board", good))
    assert ix.index(None, "cs2") == good
    state["v"] = 2                                                           # a portrait was added
    with ix._SPORT_LOCKS["cs2"]:
        assert ix.index(None, "cs2") == good                                 # another request is building: was EMPTY
    state.update(v=3, r=2)                                                   # one was taken back
    with ix._SPORT_LOCKS["cs2"]:
        assert ix.index(None, "cs2") == ix.EMPTY


def test_a_failed_portrait_rebuild_keeps_the_list(monkeypatch):
    import img_index as ix
    import img_restart as restart
    monkeypatch.setattr(ix.ic, "start_warmer", lambda: None)
    monkeypatch.setattr(restart, "version", lambda: 2)
    monkeypatch.setattr(restart, "removals", lambda: 1)
    monkeypatch.setattr(ix, "_MEMO", {"cs2": (1, (0, (1, 1)), time.time(), b"good")})

    def down(*_):
        raise OSError("down")
    monkeypatch.setattr(ix, "build", down)
    assert ix.index(None, "cs2") == b"good"


def test_a_half_written_portrait_save_never_blocks_the_next(tmp_path, monkeypatch):
    import img_restart as restart
    path = tmp_path / "p.json"
    monkeypatch.setattr(restart, "_path", lambda: path)
    left = path.with_name(f"p.json.{os.getpid()}.tmp")
    left.write_bytes(b"half")
    assert restart._save({1: [1, "a"]}) is True
    assert json.loads(path.read_bytes())["rows"] == [[1, "a"]] and not left.exists()


def _hint(monkeypatch, apps, listing, snap=True):
    """GET sport-lines?sport=nfl over a board showing `apps`; -> (status, body, how often the period listings were read)"""
    import datetime
    from types import SimpleNamespace

    import workspace_api as wa
    import workspace_listings as wl
    start = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=3)).isoformat()
    rec = {"event": {"start_utc": start, "lock_utc": start, "status": "scheduled"}, "state": {"kind": "fresh"}}
    board = {"index": {(a, "1"): {"rec": json.dumps(rec)} for a in apps}, "feeds": {}} if snap else None
    read, sent = [], []
    monkeypatch.setattr(wa, "_adapter", lambda s: SimpleNamespace(snapshot=lambda srv, lg: board))
    monkeypatch.setattr(wa, "_sport_q", lambda h, srv, q: "nfl")
    monkeypatch.setattr(wl, "view", lambda srv, lg, s: read.append(lg) or listing and {"cards": {(a, "9"): (json.dumps(rec), None) for a in listing}})
    wa.get_sport_lines(SimpleNamespace(send=lambda st, body: sent.append((st, body))), None, {}, None, None, None)
    return (*sent[0], len(read))


def test_the_availability_hint_reads_the_period_listings_only_when_an_app_is_missing(monkeypatch):
    """live 2026-12-16: NBA / NFL took 4-11 s (the page gives up at 7 s) rebuilding listings that could not change the answer"""
    assert _hint(monkeypatch, ["prizepicks", "underdog"], ["prizepicks"]) == (200, {"sport": "nfl", "books": ["prizepicks", "underdog"]}, 0)
    assert _hint(monkeypatch, ["prizepicks"], ["underdog"]) == (200, {"sport": "nfl", "books": ["prizepicks", "underdog"]}, 1)
    assert _hint(monkeypatch, [], ["underdog"], snap=False) == (200, {"sport": "nfl", "books": ["underdog"]}, 1)
    assert _hint(monkeypatch, [], None, snap=False)[0] == 503
