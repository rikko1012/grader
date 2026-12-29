"""Price tapes are display evidence. Slow cold storage cannot block a CS2 card."""
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
import prizepicks
import workspace_linehist as lh
from tests.test_line_history import T0, iso, pp_event, pp_row, stores, ud_row, write_pp, write_ud  # noqa: F401


@pytest.mark.parametrize("warm", [False, True])
def test_slow_price_store_leaves_card_free_and_publishes_both_books_together(stores, monkeypatch, warm):
    monkeypatch.setenv("SCOUT_LINE_HISTORY_BACKGROUND", "1")
    p, u = pp_row(), ud_row()
    if warm:
        write_pp(prizepicks.HISTORY, [pp_event(p, T0 - 7200, "open", 35.5)])
        lh.refresh(T0-65, force=True)
    write_pp(prizepicks.HISTORY, [pp_event(p, T0 - 3600, "move", 37.5)])
    entered, allow = threading.Event(), threading.Event()
    calls = []

    def stall(now):
        calls.append(now)
        entered.set()
        allow.wait(timeout=5)

    monkeypatch.setattr(lh, "_tail_ud", stall)
    try:
        start = time.perf_counter()
        card = lh.block(None, p, [u], None, now=T0)
        assert time.perf_counter() - start < 1.0
        assert entered.wait(1)
        assert [a["platform"] for a in card["apps"]] == ["prizepicks", "underdog"]
        assert [pt["line"] for pt in card["apps"][0]["points"]] == ([35.5, 39.5] if warm else [39.5])
        with ThreadPoolExecutor(max_workers=8) as pool:
            rest = list(pool.map(lambda _: lh.block(None, p, [u], None, now=T0), range(64)))
        assert all(r == card for r in rest) and calls == [T0]
    finally:
        allow.set()
    with lh._LOCK:
        assert lh._IDX["at"] == T0
    refreshed = lh.block(None, p, [u], None, now=T0+1)
    assert [pt["line"] for pt in refreshed["apps"][0]["points"]] == ([35.5, 37.5, 39.5] if warm else [37.5, 39.5])
    assert calls == [T0]


def test_move_page_limits_and_scope_are_kept(stores, monkeypatch):
    r = ud_row()
    write_ud(stores, [(iso(T0-100+i), "vargo", "Home", "Away", r["start"], "kills",
                       30.5+i, 1, 1, "u1", scope) for i, scope in enumerate(["12", "1", None, "12", "12", "12"])])
    monkeypatch.setattr(lh, "MOVE_PAGE", 2)
    monkeypatch.setattr(lh, "READ_MAX_ROWS", 5)
    lh.refresh(T0, force=True)
    assert lh._IDX["ud_rowid"] == 5
    assert [m["line"] for m in lh._stored(r)] == [30.5, 33.5, 34.5]
    lh.refresh(T0+1, force=True)
    assert lh._IDX["ud_rowid"] == 6
    assert [m["line"] for m in lh._stored(r)] == [30.5, 33.5, 34.5, 35.5]


def test_read_boundary_does_not_consume_partial_offer(stores, monkeypatch):
    p = pp_row()
    encode = lambda v: (json.dumps(pp_event(p, T0 - 60, "move", v)) + "\n").encode()
    a, b = encode(34.5), encode(37.5)
    prizepicks.HISTORY.write_bytes(a+b)
    monkeypatch.setattr(lh, "READ_MAX_BYTES", len(a) + 2)
    lh.refresh(T0, force=True)
    assert lh._IDX["pp_pos"] == len(a)
    assert [m["line"] for m in lh._stored(p)] == [34.5]
    lh.refresh(T0 + 1, force=True)
    assert [m["line"] for m in lh._stored(p)] == [34.5, 37.5]


def test_background_failure_recovers_and_rollback_is_synchronous(stores, monkeypatch):
    p = pp_row()
    write_pp(prizepicks.HISTORY, [pp_event(p, T0 - 60, "move", 37.5)])
    def failed(self):
        raise RuntimeError("cannot start thread")
    monkeypatch.setenv("SCOUT_LINE_HISTORY_BACKGROUND", "1")
    monkeypatch.setattr(threading.Thread, "start", failed)
    cold = lh.block(None, p, [], None, now=T0)
    assert cold["apps"][0]["points"][0]["line"] == 39.5 and not lh._LOCK.locked()
    monkeypatch.setenv("SCOUT_LINE_HISTORY_BACKGROUND", "0")
    assert lh.block(None, p, [], None, now=T0)["apps"][0]["points"][0]["line"] == 37.5
