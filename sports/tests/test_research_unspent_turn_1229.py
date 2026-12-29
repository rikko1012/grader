"""A catch-up turn lost entirely to preparation still has no extra time or authority."""
import json
from types import SimpleNamespace

import pytest

from sports import listed_research as lr
from sports.tests.test_history_recovery_1226 import both, note
from sports.tests.test_listing_continuity_1213 import NOW as FIXTURE_NOW, UD, base, line, send  # noqa: F401
from sports.tests.test_period_inventory_1213 import read

NOW = int(FIXTURE_NOW)


def seed(root, *, next_league="nba"):
    # Last attempt before restart: NBA missed six times, NFL four.
    states = {lg: dict(state="TimeoutError", misses=n, catchup=lg != next_league)
              for lg, n in (("nba", 6), ("nfl", 4))}
    (root / "period-research.json").write_text(json.dumps(dict(at=NOW - 839, leagues=states)))


def replay(root, at, monkeypatch, *, prep=(0.618, 1.378), seconds=11.0):
    both(root, at)
    elapsed = [0.]
    calls = []
    original = lr._prepare

    def prepare(directory, league, *args):
        plan = original(directory, league, *args)
        elapsed[0] += prep[0 if league == "nba" else 1]
        return plan

    def compute(db, sport, rows, now, deadline, **kw):
        calls.append((sport, round(deadline - elapsed[0], 6)))
        assert elapsed[0] < deadline <= seconds
        elapsed[0] = deadline
        raise TimeoutError("stop at the actual deadline")

    with monkeypatch.context() as m:
        m.setattr(lr, "_prepare", prepare)
        m.setattr(lr, "compute", compute)
        m.setattr(lr, "time", SimpleNamespace(monotonic=lambda: elapsed[0]))
        assert lr.run(root, at, seconds) == {"nba": "TimeoutError", "nfl": "TimeoutError"}
    return calls


def test_restart_replays_an_unspent_turn_without_renewing_old_research(base, monkeypatch):
    root, _ = base
    # Original complete proof expires 34s after the next pass starts.
    stamp = NOW + 101 - lr.CACHE_AGE
    send(root, UD, stamp, [line("points")])
    assert lr.run(root, stamp)["nba"] == 1
    final = root / "listed-nba-stats.json"
    old = final.read_bytes()
    seed(root)
    # Observed preparation took .605s + 1.988s, leaving neither league time.
    # The shortened limit is not recorded. Use the latest possible cutoff
    # consistent with both passes getting zero database time.
    assert replay(root, NOW, monkeypatch, prep=(.605, 1.988), seconds=.605 + 1.988) == []
    first = note(root)
    assert [first[lg]["budget"] for lg in ("nba", "nfl")] == [0, 0]
    assert [first[lg]["misses"] for lg in ("nba", "nfl")] == [7, 5]
    assert not first["nba"].get("catchup") and first["nba"]["deferred_catchup_at"] == NOW
    # 67 seconds later 9.004s remain. Once actually attempted, NBA must yield.
    assert replay(root, NOW + 67, monkeypatch) == [("nba", 9.004)]
    assert note(root)["nba"]["catchup"] and "deferred_catchup_at" not in note(root)["nba"]
    assert final.read_bytes() == old
    assert read(root, "nba", NOW + 100)["research"]["at"] == stamp
    assert "research" not in read(root, "nba", NOW + 101)
    assert replay(root, NOW + 134, monkeypatch) == [("nfl", 9.004)]
    assert final.read_bytes() == old and not list(root.glob("*.part"))


def test_zero_only_repeats_hold_the_original_turn_and_never_reset_its_age(base, monkeypatch):
    root, _ = base
    seed(root, next_league="nfl")
    for offset in (0, 67, lr.CACHE_AGE - 1):
        assert replay(root, NOW + offset, monkeypatch, prep=(1., 1.), seconds=2.) == []
        assert note(root)["nfl"]["deferred_catchup_at"] == NOW
        assert not note(root)["nfl"].get("catchup")
    assert "research" not in read(root, "nba", NOW + lr.CACHE_AGE)
    # The outstanding turn expires despite the fresh note. NBA has more misses.
    assert replay(root, NOW + lr.CACHE_AGE, monkeypatch) == [("nba", 9.004)]


def test_a_positive_slice_rounding_to_zero_is_a_real_turn(base, monkeypatch):
    root, _ = base
    seed(root)
    assert replay(root, NOW, monkeypatch, prep=(1., .9999), seconds=2.) == [("nba", .0001)]
    assert note(root)["nba"]["budget"] == 0.0 and note(root)["nba"]["catchup"]
    assert replay(root, NOW + 67, monkeypatch) == [("nfl", 9.004)]


@pytest.mark.parametrize("invalid", [True, "invalid", float(NOW), NOW + 1, NOW - 1 - lr.CACHE_AGE])
def test_invalid_turn_time_never_sets_priority(base, monkeypatch, invalid):
    root, _ = base
    seed(root, next_league="nfl")
    replay(root, NOW, monkeypatch, prep=(1., 1.), seconds=2.)
    path = root / "period-research.json"
    data = json.loads(path.read_text())
    data["leagues"]["nfl"]["deferred_catchup_at"] = invalid
    path.write_text(json.dumps(data))
    assert replay(root, NOW + 67, monkeypatch) == [("nba", 9.004)]


@pytest.mark.parametrize("other", [{"state": "OperationalError"}, {"budget": .1}, {"budget": False},
                                  {"events_reused": 0}, {"deferred_catchup_at": NOW}])
def test_only_unambiguous_all_idle_telemetry_can_defer_a_turn(base, monkeypatch, other):
    root, _ = base
    seed(root, next_league="nfl")
    replay(root, NOW, monkeypatch, prep=(1., 1.), seconds=2.)
    path = root / "period-research.json"
    data = json.loads(path.read_text())
    data["leagues"]["nba"].update(other)
    path.write_text(json.dumps(data))
    assert replay(root, NOW + 67, monkeypatch) == [("nba", 9.004)]
