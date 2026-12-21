"""feeds-noblock-1221 (LoL): the lines board never waits on another reader's network read; the board and the center archive
share one Underdog read; the center's poll and lol.net honour the web service's shared gate. No network."""
import json
import os
import threading
import time

import pytest

import feedgate
from lol import lines, net
from lol.center import markets, store, worker

from lol.tests.conftest import FIXTURES

UD = "api.underdogfantasy.com"
PP = "partner-api.prizepicks.com"
_REAL_SEND = net._send            # captured at collection, before conftest swaps it for the offline stub


def fixture_bytes(name):
    return (FIXTURES / name).read_bytes()


@pytest.fixture
def gate_on(monkeypatch, tmp_path):
    monkeypatch.setenv("FEEDGATE", "1")
    monkeypatch.setenv("FEEDGATE_DB", str(tmp_path / "request-holds.db"))
    monkeypatch.setenv("FEEDGATE_GAP_PP", "0")
    monkeypatch.setenv("FEEDGATE_GAP_UD", "0")
    feedgate._GATES.clear()
    yield feedgate.gate("web")
    feedgate._GATES.clear()


@pytest.fixture
def con(tmp_path, monkeypatch):
    monkeypatch.setenv("LOL_CENTER_DB", str(tmp_path / "center.db"))
    c = store.connect()
    yield c
    c.close()


# ------------------------------------------------------------------ board() never blocks on the network under the lock

def test_a_stale_board_is_served_at_once_while_one_load_runs(monkeypatch):
    gate, started, calls = threading.Event(), threading.Event(), []
    rows = lines.pp_parse(json.loads(fixture_bytes("prizepicks_lol_2026-10-17.json")))

    def slow_read(book):
        calls.append(book)
        started.set()
        gate.wait(10)                                    # one member's slow network read
        return rows if book == "prizepicks" else []
    monkeypatch.setattr(lines, "_read", slow_read)
    monkeypatch.setattr(lines, "_BOARD", {"at": time.time() - 10 * lines.REFRESH, "rows": rows[:1], "status": {}})
    monkeypatch.setattr(lines, "_BUSY", [False])
    t0 = time.monotonic()
    first = lines.board()
    assert started.wait(5)
    others = []
    ts = [threading.Thread(target=lambda: others.append(lines.board())) for _ in range(20)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(5)
    assert time.monotonic() - t0 < 3 and len(others) == 20           # nobody waited for the read in flight
    assert first["rows"] == rows[:1] and all(o["rows"] == rows[:1] for o in others)
    assert calls == ["prizepicks"]                                   # ONE load for all 21 readers
    gate.set()
    for _ in range(100):
        if not lines._BUSY[0]:
            break
        time.sleep(0.05)
    assert lines.board()["rows"] == rows                             # the load landed


def test_the_lock_is_free_while_the_network_read_runs(monkeypatch):
    seen = []

    def read(book):
        seen.append(lines._LOCK.locked())
        return []
    monkeypatch.setattr(lines, "_read", read)
    monkeypatch.setattr(lines, "_BOARD", {"at": 0.0, "rows": [], "status": {}})
    monkeypatch.setattr(lines, "_BUSY", [False])
    lines.board(refresh=True)
    assert seen == [False, False]


def test_rollback_restores_the_locked_board(monkeypatch):
    monkeypatch.setenv("LOL_LINES_NOBLOCK", "0")
    seen = []
    monkeypatch.setattr(lines, "_read", lambda book: seen.append(lines._LOCK.locked()) or [])
    monkeypatch.setattr(lines, "_BOARD", {"at": 0.0, "rows": [], "status": {}})
    lines.board()
    assert seen == [True, True]


# ------------------------------------------------------------------ one Underdog read for the board and the archive

def test_lines_reuse_the_center_underdog_read(gate_on, monkeypatch):
    body = fixture_bytes("underdog_lol_2026-10-17.json")
    plain, net_calls = [], []
    monkeypatch.setattr(markets, "_plain_fetch", lambda platform, timeout: plain.append(platform) or (200, body))
    monkeypatch.setattr(net, "get", lambda *a, **k: net_calls.append(a) or (_ for _ in ()).throw(AssertionError("sent")))
    status, raw = markets.fetch("underdog")                           # the center archive's poll
    assert status == 200 and raw == body and plain == ["underdog"]
    rows = lines._read("underdog")                                    # the member board: no request of its own
    assert net_calls == [] and rows == lines.ud_parse(json.loads(body))


def test_the_center_reuses_a_fresh_board_read(gate_on, monkeypatch):
    body = fixture_bytes("underdog_lol_2026-10-17.json")

    class R:
        content = body
    sent = []
    monkeypatch.setattr(net, "get", lambda *a, **k: sent.append(1) or R())
    monkeypatch.setattr(markets, "_plain_fetch", lambda *a: (_ for _ in ()).throw(AssertionError("sent")))
    lines._read("underdog")
    assert markets.fetch("underdog") == (200, body) and sent == [1]


def test_prizepicks_is_not_shared_unless_switched_on(gate_on, monkeypatch):
    """The two PrizePicks queries differ (single_stat / game_mode): sharing them is opt-in (LOL_LINES_PP_SHARED=1)."""
    body = fixture_bytes("prizepicks_lol_2026-10-17.json")

    class R:
        content = body
    sent = []
    monkeypatch.setattr(net, "get", lambda url, params=None, **k: sent.append(dict(params)) or R())
    monkeypatch.setattr(markets, "_plain_fetch", lambda platform, timeout: (200, body))
    markets.fetch("prizepicks")
    lines._read("prizepicks")
    assert sent == [{"league_id": 121, "per_page": 1000}]              # its own query, as before
    monkeypatch.setenv("LOL_LINES_PP_SHARED", "1")
    lines._read("prizepicks")
    assert len(sent) == 1                                             # the center's exact query: reused


# ------------------------------------------------------------------ the center's poll and lol.net honour the shared gate

def test_a_held_center_poll_sends_nothing_and_writes_no_failure(gate_on, con, monkeypatch):
    gate_on.after(UD, 429, "600")                                     # e.g. the CS2 Underdog read was told 429
    monkeypatch.setattr(markets, "_plain_fetch", lambda *a: (_ for _ in ()).throw(AssertionError("sent")))
    out = markets.poll(con, "underdog")
    assert out["held"] and out["retry_after"] > 500
    assert con.execute("SELECT COUNT(*) FROM market_polls").fetchone()[0] == 0
    worker.MKT_BACKOFF.clear()
    monkeypatch.setattr(markets, "poll", lambda c, p: out)
    monkeypatch.setattr(worker, "store", type("S", (), {"connect": staticmethod(lambda: con),
                                                       "now_iso": staticmethod(store.now_iso)}))
    monkeypatch.setattr(worker.time, "sleep", lambda s: (_ for _ in ()).throw(StopIteration))
    with pytest.raises(StopIteration):
        worker.markets_loop()
    assert worker.MKT_BACKOFF["underdog"]["fails"] == 0                # not counted as a failure
    assert not worker.market_due("underdog", time.time() + 60)
    worker.MKT_BACKOFF.clear()


def test_lol_net_honours_a_hold_another_poller_was_given(gate_on, monkeypatch):
    class Sess:
        calls = 0

        def request(self, *a, **k):
            Sess.calls += 1
            return type("R", (), {"status_code": 403, "headers": {}, "text": ""})()
    with pytest.raises(net.HttpError) as e:
        _REAL_SEND("get", "https://api.underdogfantasy.com/v1/over_under_lines", sess=Sess(), tries=1)
    assert e.value.status == 403 and Sess.calls == 1
    with pytest.raises(net.HttpError) as e:
        _REAL_SEND("get", "https://api.underdogfantasy.com/v1/over_under_lines", sess=Sess(), tries=1)
    assert e.value.held and Sess.calls == 1                           # the 403 holds every poller: nothing sent
    assert os.environ["FEEDGATE"] == "1"
