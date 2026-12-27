"""Read only complete PP groups on the fresh NHL snapshot. No clock or budget changes."""
from datetime import timedelta
from types import SimpleNamespace
import time

import pytest

from sports.new_sports import nhl_sources, nhl_window, store
from sports.tests.test_nhl_pp_cold_1226 import _seed
from sports.tests.test_nhl_window_1213 import AT, IDS, NOW


@pytest.mark.parametrize("primed", ["some", "interrupted"])
def test_miss_on_a_price_pass_prime_can_still_batch(tmp_path, monkeypatch, primed):
    db = tmp_path / "nhl" / "history.db"
    _seed(db)
    earlier = IDS[10:] + [f"nhl:nhl:{i}" for i in range(100, 104)]
    metrics = {}
    monkeypatch.setenv("SPORTS_NHL_WINDOW_REUSE", "1")
    with store.history_batch(reuse_nhl=True) as read:
        read.bind_nhl({}, NOW, True, metrics)
        read.plan_nhl(db, earlier + IDS[:10], NOW, time.monotonic() + 5)
        read.prime_nhl(db, earlier, NOW, time.monotonic() + (3 if primed == "some" else -1))
        if primed == "some":
            assert read(db, "nhl", IDS[-1], 40, as_of=NOW) == store.history(db, "nhl", IDS[-1], 40, as_of=NOW)
        else:
            assert not metrics
        for pid in IDS[:10]:
            assert read(db, "nhl", pid, 40, as_of=NOW) == store.history(db, "nhl", pid, 40, as_of=NOW)
    assert metrics.get("nhl_bulk_players") == 10


@pytest.mark.parametrize("overrun", [False, True])
def test_cold_full_group_avoids_second_random_observation_fetch(tmp_path, monkeypatch, overrun):
    # Real WAL, revisions and future import. Reproduce the observed 264ms
    # miss with simulated SQL costs, never by sleeping on machine timing.
    db = tmp_path / "nhl" / "history.db"
    _seed(db)
    expected = [store.history(db, "nhl", p, 40, as_of=NOW) for p in IDS]
    clock = SimpleNamespace(tick=0.0)
    clock.monotonic = lambda: clock.tick
    monkeypatch.setattr(nhl_window, "time", clock)
    original = nhl_sources.open_window
    visits, metrics = [], {}
    def opened(path, stamp, con):
        window = original(path, stamp, con)
        def trace(sql):
            sql = " ".join(sql.split())
            if "INDEXED BY revision_latest" in sql:
                visits.append(1)
                clock.tick += .264 if overrun else (.165 if "revision,payload" in sql else .146)
            elif "SELECT revision, imported_at FROM import_availability" in sql:
                clock.tick += .038
            elif "SELECT rowid,payload FROM observations" in sql:
                clock.tick += .080
        con.set_trace_callback(trace)
        return window
    monkeypatch.setattr(nhl_sources, "open_window", opened)
    with store.history_batch(reuse_nhl=True) as read:
        read.bind_nhl({}, NOW, True, metrics)
        read.plan_nhl(db, IDS, NOW, 2.309)
        assert [read(db, "nhl", pid, 40, as_of=NOW) for pid in IDS] == expected
    if overrun:
        assert len(visits) == 1 and metrics["nhl_bulk_players"] == 0
    else:
        assert metrics["nhl_bulk_players"] == len(IDS)
        assert len(visits) == 3 and metrics["nhl_bulk_ms"] <= 3 * 240


def test_pp_receipts_and_prime_share_slot_limit(monkeypatch):
    order = nhl_window.PPReads(None, IDS, NOW, time.monotonic() + 3, {})
    active = SimpleNamespace(wide=True, players={})
    calls = []
    def batch(window, group, *args):
        calls.append(group)
        return dict.fromkeys(group, ["hit"])
    monkeypatch.setattr(nhl_window, "pp_batch", batch)
    primed = dict.fromkeys([IDS[2]] + list(range(119)))
    relay = {IDS[1]: []}
    assert order.take(active, IDS[0], NOW, relay, primed) is None and not calls
    primed.pop(0)
    assert order.take(active, IDS[0], NOW, relay, primed) == ["hit"]
    assert not set(calls[0]).intersection(primed) and IDS[1] not in calls[0]
    assert len(calls[0]) + len(primed) + len(relay) == nhl_window.MAX_PLAYERS


def test_price_prime_with_another_cutoff_cannot_feed_the_plan(tmp_path):
    db = tmp_path / "nhl" / "history.db"
    _seed(db)
    later = (AT + timedelta(hours=2)).isoformat()
    metrics = {}
    with store.history_batch(reuse_nhl=True) as read:
        read.bind_nhl({}, NOW, True, metrics)
        read.plan_nhl(db, IDS, NOW, time.monotonic() + 5)
        read.prime_nhl(db, IDS[6:], later, time.monotonic() + 3)
        for pid in (IDS[0], IDS[-1]):
            assert read(db, "nhl", pid, 40, as_of=NOW) == store.history(db, "nhl", pid, 40, as_of=NOW)
    assert not metrics
