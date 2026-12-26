"""Price comparisons survive a cold or unavailable secondary card index."""
from types import SimpleNamespace
import time

import pytest

import card_books as cb
import server
import workspace_api as api
import workspace_market_edge as edge
from tests.test_card_books_1222 import ln


@pytest.fixture
def cold(monkeypatch):
    calls = []
    for flag in ("SCOUT_WEB_HEADROOM", "SCOUT_ONE_HEAVY", "SCOUT_BOOKS_ON_CARDS", "SCOUT_CARD_LINES_READY"):
        monkeypatch.setenv(flag, "1")
    monkeypatch.setattr(cb, "_IDX", {})
    monkeypatch.setattr(cb, "prepare", lambda srv, sport: calls.append(sport))
    monkeypatch.setattr(cb, "index", lambda *a: pytest.fail("a market reader waited on the full card index"))
    return calls


@pytest.mark.parametrize("age", [None, cb.READY_S + 1, -60])
def test_cold_summary_uses_board_quotes_without_waiting(cold, age):
    now = time.time()
    if age is not None:
        cb._IDX["nba"] = ({"wrong": [ln("novig", 19)]}, now - age)
    props = {"p": {"n": 2, "over": {"book": "underdog", "line": 7.5}}}
    assert cb.on_board(server, "nba", props, now) is props
    assert cold == ["nba"]


def test_publish_during_refresh_is_one_generation_and_does_not_revive_expired_rows(cold, monkeypatch):
    now = time.time()
    rows = {"p": [ln("novig", 5.5, 1.9, 1.9, end=now - 2),
                  ln("fanduel", 6.5, 1.9, 1.9, end=now + 360),
                  ln("draftkings", 7.5, 1.9, 1.9, end=now + 360)]}
    current = rows, now - 38
    cb._IDX["nba"] = ({"previous": []}, now - 50)
    monkeypatch.setattr(cb, "prepare", lambda srv, sport: cb._IDX.update(nba=current))
    baseline = {"p": {"ls": [], "bk": []}}
    price = cb.on_board(server, "nba", baseline, now - 8)
    assert price["p"]["n"] == 2 and price["p"]["over"]["line"] == 6.5
    assert price["p"]["under"]["book"] == "draftkings"
    assert cb.peek_ready(server, "nba") is current


def test_disabled_deferral_preserves_direct_reader(cold, monkeypatch):
    monkeypatch.setenv("SCOUT_WEB_HEADROOM", "0")
    data = {"x": []}, time.time()
    monkeypatch.setattr(cb, "ready", lambda *a: data)
    assert cb.peek_ready(server, "nba") is data
    assert cold == []


@pytest.mark.parametrize("outcome", ["refused", "timed_out"])
def test_real_board_unavailable_advises_paced_recovery(monkeypatch, outcome):
    monkeypatch.setattr(edge, "enabled", lambda: True)
    monkeypatch.setattr(api, "_sport_q", lambda *a: "nba")
    def unavailable(*a):
        if outcome == "timed_out":
            raise server.SharedWaitTimeout(("ws_market_edge", "nba"))
        return 503, b""
    monkeypatch.setattr(edge, "shared", unavailable)
    h = SimpleNamespace(send=lambda status, body, headers=None: (status, body, headers))
    assert api.get_market_edge(h, server, {}, None, None, None) == (
        503, {"error": "market_edge_unavailable"}, {"Retry-After": "4"})
