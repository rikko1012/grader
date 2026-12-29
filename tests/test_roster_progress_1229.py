"""First page files can be ready while a whole-slate portrait list is still building."""
import json
import threading
from types import SimpleNamespace

import pytest

import img_cache as cache
import img_index as index
import server
import workspace_api
import workspace_newsports as board
from tests.test_roster_portrait_generation_1229 import add, isolated, offer, publish, slate  # noqa: F401


SPORTS = ("cfb", "cbb", "nhl")


def forbidden(*args, **kwargs):
    pytest.fail("No duplicate lookup, remote fetch, register or storage read")


@pytest.fixture
def pending(slate, monkeypatch):
    monkeypatch.setenv("SCOUT_IMG_INDEX_BG", "1")
    monkeypatch.setenv("SCOUT_IMG_INDEX_BEHIND", "1")
    monkeypatch.delenv("SCOUT_IMG_ROSTER_PROGRESS", raising=False)
    monkeypatch.setattr(cache, "fetch_one", forbidden)
    monkeypatch.setattr(index, "_snap", forbidden)
    monkeypatch.setattr(workspace_api, "access", lambda *a: dict.fromkeys(SPORTS, True))
    for name, value in (("_RESULTS", {}), ("_RES_BYTES", [0, 0]), ("_SWEPT", [0]), ("STATS", dict(server.STATS))):
        monkeypatch.setattr(server, name, value)
    todo = []
    monkeypatch.setattr(threading, "Thread", lambda target, **kw: SimpleNamespace(start=lambda: todo.append(target)))
    yield todo
    for finish in todo:
        finish()


def request(sport, etag=None):
    h = server.Handler.__new__(server.Handler)
    h.path = "/img/index/" + sport + ".json"
    h.headers = {"If-None-Match": etag} if etag else {}
    h.allowed = h._v3_on = lambda: True
    h._upgrade_on = lambda q: True
    responses = []
    h._write_response = lambda code, data, ctype, headers: responses.append((code, data, headers))
    assert h._img_route(SimpleNamespace(path=h.path), {})
    assert len(responses) == 1
    return responses[0]


def board_with_preview(sport, monkeypatch, *, complete=False):
    a, b = offer(sport, 1, linked=True), offer(sport, 2, linked=True)
    ids = a["link"]["player_id"], b["link"]["player_id"]
    add(sport, ids[1])
    if not complete:
        cache.reset()  # the second file is on disk, still unknown to this process
    add(sport, ids[0])
    return publish(monkeypatch, sport, [a, b]), ids


@pytest.mark.parametrize("sport", SPORTS)
def test_partial_preview_is_transient_then_replaced_once(pending, monkeypatch, sport):
    snap, (a, b) = board_with_preview(sport, monkeypatch)
    with monkeypatch.context() as guard:
        for method in ("register", "ready", "enqueue"):
            guard.setattr(cache, method, forbidden)
        for _ in range(4):
            status, body, headers = request(sport, "*")
            assert status == 200 and headers == {"Cache-Control": "private, no-store"}
            assert json.loads(body) == dict(json.loads(snap["portrait_preview"]), warming=True)
            assert set(json.loads(body)["p"]) == {a}
        assert len(pending) == 1
        assert "warming" not in json.loads(index.index(None, sport))
        assert "warming" not in json.loads(snap["portrait_preview"])
        assert sport not in index._MEMO
    pending.pop()()
    assert sport not in index._BUILDING_ROSTER
    status, body, headers = request(sport)
    assert status == 200 and "warming" not in json.loads(body)
    assert set(json.loads(body)["p"]) == {a, b}
    assert request(sport, headers["ETag"])[0] == 304
    assert not pending


@pytest.mark.parametrize("sport", SPORTS)
@pytest.mark.parametrize("change", ["replace", "expire", "withdraw", "disable", "retire"])
def test_delayed_worker_never_authorizes_an_old_file(pending, slate, monkeypatch, sport, change):
    snap, (a, b) = board_with_preview(sport, monkeypatch)
    assert json.loads(request(sport)[1]).get("warming") and len(pending) == 1
    if change == "replace":
        replacement = offer(sport, 3, linked=True)
        add(sport, replacement["link"]["player_id"])
        publish(monkeypatch, sport, [replacement, offer(sport, 4, linked=True)])
    elif change == "expire":
        slate.now += 150
    elif change == "withdraw":
        snap["index"].clear()
    elif change == "disable":
        monkeypatch.delenv(board.switch_name(sport))
    else:
        snap["history_until"] = slate.now
    status, body, _ = request(sport)
    result = json.loads(body)
    assert "warming" not in result
    if change == "disable":
        assert status == 404 and "p" not in result
    else:
        assert status == 200
        assert set(result["p"]) == ({replacement["link"]["player_id"]} if change == "replace" else set())
    pending.pop()()
    assert sport not in index._MEMO and sport not in index._BUILDING_ROSTER


@pytest.mark.parametrize("sport", SPORTS)
@pytest.mark.parametrize("case", ["rollback", "full", "thread_failed", "immediate", "unrelated_lock", "failed_scan"])
def test_only_a_real_unfinished_build_can_signal(pending, monkeypatch, sport, case):
    _, (a, b) = board_with_preview(sport, monkeypatch, complete=case == "full")
    if case == "rollback":
        monkeypatch.setenv("SCOUT_IMG_ROSTER_PROGRESS", "0")
    if case in ("thread_failed", "immediate"):
        def start(target, **kw):
            if case == "thread_failed":
                raise RuntimeError("busy")
            return SimpleNamespace(start=target)
        monkeypatch.setattr(threading, "Thread", start)
    if case == "unrelated_lock":
        with index._SPORT_LOCKS[sport]:
            assert "warming" not in json.loads(request(sport)[1])
            assert not pending
        return
    if case == "failed_scan":
        def fail(*args, **kw):
            raise OSError("local file error")
        monkeypatch.setattr(index, "build", fail)
        assert json.loads(request(sport)[1])["warming"]
        pending.pop()()
    data = json.loads(request(sport)[1])
    assert "warming" not in data and set(data["p"]) == ({a, b} if case in ("full", "immediate") else {a})
    if case in ("immediate", "thread_failed", "failed_scan"):
        assert sport not in index._BUILDING_ROSTER and not pending
