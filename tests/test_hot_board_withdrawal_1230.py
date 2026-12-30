"""A confirmed app removal can arrive while the primary feed is already refreshing."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

import board_handoff as bh
import workspace_ready as wr
import workspace_sports as ws
import workspace_listings as lists
from tests.test_board_withdrawal_1229 import _case, _keys, _merge
from tests.test_primary_demand_turn_1230 import limits, quiet  # noqa: F401


def case(monkeypatch, sport):
    p = _case(monkeypatch, sport)
    p.snap["at"] = p.now - ws.BOARD_TTL - 1
    p.snap.update(price_due=p.now + 100, exchange_due=p.now + 100)
    p.srv._RG = threading.Lock()
    p.srv._INFLIGHT = {bh.primary_key(sport): threading.Event()}
    monkeypatch.setattr(wr, "WAIT_NEW_S", 2.)
    return p


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_already_running_feed_cannot_consume_the_repair_budget(monkeypatch, sport):
    p = case(monkeypatch, sport)
    t, seen = time.monotonic(), threading.Event()
    monkeypatch.setattr(wr, "time", SimpleNamespace(time=lambda: p.now + (time.monotonic() - t),
                                                    monotonic=time.monotonic, sleep=time.sleep))
    def snapshot(*_):
        seen.set()
        return p.snap
    monkeypatch.setattr(ws, "snapshot", snapshot)
    with ThreadPoolExecutor(max_workers=4) as pool:
        future = pool.submit(wr.refresh, p.srv, sport, p.make, True)
        try:
            assert seen.wait(1) and not p.made
            assert _merge(p, p.now - 58, p.rows)["omit"] == {p.key}
            readers = [pool.submit(p.answer) for _ in range(3)]
            for reader in readers:
                assert _keys(reader.result(1.5)) == _keys(p.old) - {p.key}
            assert future.result(1) and len(p.made) == 1
            assert not next(iter(p.srv._INFLIGHT.values())).is_set()
            assert wr.STATS["early_pulls"] == 1
        finally:
            p.snap["at"] = p.now


@pytest.mark.parametrize("reason", [
    "no withdrawal", "old generation", "expired list", "old publication",
    "future", "replaced", "near price", "near exchange", "near primary", "hold", "proof",
])
def test_ordinary_poll_waits_without_an_exact_current_removal(monkeypatch, reason):
    p = case(monkeypatch, "nba")
    v = _merge(p, p.now - 58, p.rows)
    assert wr._pull_ready(p.srv, p.lg, p.snap, p.now)
    if reason == "no withdrawal":
        v["omit"] = set()
    elif reason == "old generation":
        v["gen"] -= 1
    elif reason == "expired list":
        v["stop"] = p.now
    elif reason == "old publication":
        v["at"] = p.now - lists.READ_TTL
    elif reason == "future":
        v["at"] = p.now + 1
    elif reason == "replaced":
        monkeypatch.setitem(ws._SNAP, p.lg, dict(p.snap))
    elif reason == "near price":
        p.snap["price_due"] = p.now + 1
    elif reason == "near exchange":
        p.snap["exchange_due"] = p.now + 1
    elif reason == "near primary":
        p.snap["at"] = p.now - ws.BOARD_TTL - p.srv._board_stale(None) + 1
    elif reason == "hold":
        v["hold"] = p.now + 1
    else:
        v["proof_until"] = p.now + 1
    assert not wr._pull_ready(p.srv, p.lg, p.snap, p.now)


def test_speculative_card_for_removed_offer_waits_for_the_new_board(monkeypatch):
    p = _case(monkeypatch)
    observations = []
    monkeypatch.setattr(wr, "_cards", lambda *a: observations.append(_keys(wr._READY[p.lg])))
    assert _merge(p, p.now - 58, p.rows)["omit"] == {p.key}
    got = p.answer()
    assert observations == [_keys(got)] and p.key not in observations[0]
