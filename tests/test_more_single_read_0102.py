"""Extra props must match every enabled book to one price publication per sport."""
import time

import pytest

import book_tabs as bt
import card_books as cb
import workspace_books as wb
import workspace_api
from tests.test_all_props_1222 import Srv, quiet, NOW, serve  # noqa: F401


@pytest.fixture
def grouped(quiet, monkeypatch):
    monkeypatch.setattr(bt, "_TAIL", {})
    monkeypatch.setenv("SCOUT_MORE_SINGLE_READ_0102", "1")
    monkeypatch.setattr(bt, "bp_enabled", lambda *_: True)
    monkeypatch.setattr(cb, "_IDX", {})
    monkeypatch.setattr(cb, "_EXTRA", {})
    monkeypatch.setattr(cb, "_BOARD", {})
    monkeypatch.setattr(cb, "_TAIL", {})
    monkeypatch.setattr(wb, "_LINES", {})


def test_saved_nhl_all_four_books_have_identical_results_with_one_attachment(grouped, monkeypatch):
    serve(monkeypatch)
    monkeypatch.setattr(workspace_api, "_held_body", lambda sport, body, s: body)
    srv = Srv()
    idx = cb.index(srv, "nhl")
    monkeypatch.setattr(cb, "peek_ready", lambda *_: (idx, NOW))
    original, calls = cb.attached, []
    def counted(*args):
        calls.append(args[1])
        return original(*args)
    monkeypatch.setattr(cb, "attached", counted)
    monkeypatch.setenv("SCOUT_MORE_SINGLE_READ_0102", "0")
    before = bt.more_props(srv, "nhl", NOW)
    assert len(calls) == len(bt.BOOKS) == 4
    assert before[0] == 200 and len(before[1]["records"]) > 0
    print("NHL extra props", len(before[1]["records"]))
    calls.clear()
    monkeypatch.setenv("SCOUT_MORE_SINGLE_READ_0102", "1")
    assert bt.more_props(srv, "nhl", NOW) == before
    assert calls == ["nhl"]


@pytest.mark.parametrize("sport", ["nba", "nfl", *bt.LEAGUES])
def test_no_cross_call_cache_or_stale_negative(grouped, sport, monkeypatch):
    monkeypatch.setattr(cb, "peek_ready", lambda *_: ({}, NOW))
    monkeypatch.setattr(wb, "records", lambda *_: ([], {}))
    calls = []
    def quote(srv, league, s, retry):
        calls.append(league)
        if len(calls) == 2:
            retry.update(retry_until=NOW + 5)
            return False
        return None
    monkeypatch.setattr(cb, "attached", quote)
    empty = (200, {"sport": sport, "records": []})
    assert bt.more_props(Srv(), sport, NOW) == empty
    assert bt.more_props(Srv(), sport, NOW) == (503, {"error": "prices_unavailable", "retry_until": NOW + 5})
    assert bt.more_props(Srv(), sport, NOW) == empty
    assert calls == [sport] * 3


def test_fallback_stays_on_its_original_clock(grouped, monkeypatch):
    past = time.time() - cb.STALE_S + 1
    by = {k: [k] for k in bt.BOOKS}
    bt._TAIL["nfl"] = (b"tail", by, past)
    monkeypatch.setattr(cb, "attached", lambda *_: False)
    batch = {}
    for pid in bt.BOOKS:
        assert bt._rows(Srv(), "nfl", None, pid, past + cb.STALE_S - 1, {}, batch) == [pid]
    assert bt._TAIL["nfl"][2] == past
    assert bt._rows(Srv(), "nfl", None, "fanduel", past + cb.STALE_S, {}, {}) is None
