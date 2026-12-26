"""Cold card-lines readers only use a completed index and its own timestamp."""
from contextlib import nullcontext
import time
from types import SimpleNamespace

import pytest
import background_turn
import card_books as cb
import server

from tests.test_card_books_1222 import ln

PROP = "g|p|points|game"


@pytest.fixture
def cold(monkeypatch):
    monkeypatch.setenv("SCOUT_CARD_LINES_READY", "1")
    monkeypatch.setenv(cb.FLAG, "1")
    monkeypatch.setattr(cb, "_IDX", {})
    monkeypatch.setattr(cb, "_trackable", lambda *a: set())
    monkeypatch.setattr(cb, "prepare", lambda *a: False)
    monkeypatch.setattr(server, "_RESULTS", {})
    monkeypatch.setattr(server, "_INFLIGHT", {})
    monkeypatch.setattr(server, "_RES_BYTES", [0., 0.])
    return SimpleNamespace(send=lambda code, doc, headers=None: (code, doc, headers or {}))


def made(n, age=0):
    now = time.time()
    return {PROP: [ln("fanduel", n, end=now + 100), ln("betrivers", 2.5, end=now - 1)]}, now - age


def test_busy_is_a_real_503_and_new_asks_can_use_the_completed_build(cold, monkeypatch):
    monkeypatch.setattr(background_turn, "allocation", lambda *a, **kw: nullcontext(False))
    monkeypatch.setattr(cb.wb, "records", lambda *a: pytest.fail("no work under a refused allocation"))
    for _ in range(2):
        status, doc, headers = cb.get(cold, server, "nba", PROP)
        assert (status, doc) == (503, {"error": "lines_unavailable"})
        assert headers["Retry-After"] == str(cb.AGAIN_S)
    assert not cb._IDX and not server._INFLIGHT
    cb._IDX["nba"] = made(9.5)
    status, doc, headers = cb.get(cold, server, "nba", PROP)
    assert status == 200 and [x["line"] for x in doc["lines"]] == [9.5]
    assert not headers


@pytest.mark.parametrize("outcome", ["timeout", "missing", "replaced"])
def test_result_published_during_a_cold_read_wins_without_restamping(cold, monkeypatch, outcome):
    old, fresh = made(7.5, cb.READY_S + 1), made(9.5, 60)
    cb._IDX["nba"] = old

    def finish(srv, sport):
        cb._IDX[sport] = fresh
        if outcome == "timeout":
            raise server.SharedWaitTimeout("waiter")
        return None if outcome == "missing" else old[0]
    monkeypatch.setattr(cb, "index", finish)
    assert cb.ready(server, "nba") == fresh
    cb._IDX["nba"] = old
    status, doc, _ = cb.get(cold, server, "nba", PROP)
    assert status == 200 and doc["again"] == cb.AGAIN_S
    assert [x["line"] for x in doc["lines"]] == [9.5]


@pytest.mark.parametrize("age", [-10, cb.READY_S + 1])
def test_a_cached_success_token_cannot_revive_an_expired_or_future_index(cold, age):
    cb._IDX["nba"] = made(7.5, age)
    fake = SimpleNamespace(shared=lambda *a, **kw: (200, b"prior"))
    status, doc, _ = cb.get(cold, fake, "nba", PROP)
    assert status == 503 and doc == {"error": "lines_unavailable"}


def test_no_snapshot_timeout_or_disabled_recovery_stays_unavailable(cold, monkeypatch):
    monkeypatch.setattr(cb.wb, "records", lambda *a: (None, None))
    assert cb.get(cold, server, "nba", PROP)[0] == 503
    assert not cb._IDX

    def timeout(*args):
        raise server.SharedWaitTimeout("waiter")
    monkeypatch.setattr(cb, "index", timeout)
    assert cb.get(cold, server, "nba", PROP)[0] == 503
    monkeypatch.setenv("SCOUT_CARD_LINES_READY", "0")
    cb._IDX["nba"] = made(8.5)
    assert cb.get(cold, server, "nba", PROP)[0] == 503
    assert cb.get(cold, server, None, PROP)[0] == 404
    assert cb.get(cold, server, "nba", "bad")[0] == 400
