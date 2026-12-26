"""Read-only, configured series coverage in the existing Kalshi health snapshot."""
from contextlib import closing
import sqlite3

from sports import kalshi, kalshi_cycle as cycle, kalshi_pace as pace
from sports.tests.test_kalshi_cycle_1213 import clock, pace_clock  # noqa: F401


def test_health_counts_successful_series_only_within_six_hours(clock):
    clock.t = 120000.
    now = clock.t
    keys = list(kalshi.SERIES["nfl"])
    cycle.record("nfl", [(keys[0], now - 21600, "ok", 1), (keys[1], now - 21601, "ok", 1),
                         (keys[2], now - 100, "limited", 0), (keys[3], now - 50, "ok", 0)])
    cycle.record("nfl", [(keys[0], now - 3, "limited", 0)])
    cycle.finish(now - 30000, 10)
    before = cycle.summary()
    result = pace.status()["props"]["sports"]["nfl"]
    assert result["series_6h"] == {"at": now, "expected": len(keys), "read": 2}
    assert result["last_series_ok"] == now - 50
    assert cycle.summary() == before
    assert not clock.sent
    clock.t += 1
    assert pace.status()["props"]["sports"]["nfl"]["series_6h"]["read"] == 1


def test_unavailable_or_truncated_series_inventory_cannot_claim_a_count(clock):
    props = {"sports": {"nfl": {}}}
    with closing(sqlite3.connect(":memory:")) as c:
        pace._series_coverage(c, props, clock.t)
        assert props == {"sports": {"nfl": {}}}
        c.execute(cycle._SCHEMA)
        c.executemany("INSERT INTO prop_series_progress VALUES('nfl',?,1,1,'ok',1)",
                      [(str(i),) for i in range(65)])
        pace._series_coverage(c, props, clock.t)
        assert props == {"sports": {"nfl": {}}}
        c.execute("DELETE FROM prop_series_progress WHERE series='64'")
        pace._series_coverage(c, props, clock.t)
        assert props["sports"]["nfl"]["series_6h"]["read"] == 0
