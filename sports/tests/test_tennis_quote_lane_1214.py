"""One slot for quote fetches on the combined sports service. No network."""

import copy
import random
import pytest
from sports import scheduler as sched
from sports.tests import sched_sim as sim
from sports.tests.test_member_boot_1213 import ENV, CADENCE

# Longest of the three most recent durations at 23:41 UTC on Dec 14, with
# Dec 13 replay values for jobs without an elapsed sample. These aren't SLAs.
DURATIONS = {
    "prebuilt": 153.9,
    "ui-snapshots-nba": 262.6,
    "ui-snapshots-nfl": 96.2,
    "sheets": 155.1,
    "results-public": 199.4,
    "mapping-audit": 173.3,
    "slips-ingest": 0.9,
    "ingest-nba": 185.3,
    "ingest-nfl": 142.1,
    "books": 248.3,
    "ingest-kalshi": 57.4,
    "settle": 829.1,
    "settle-post": 173.6,
    "results-ledger": 95,
    "pregame-news": 6.1,
    "picks-ingest": 1,
    "picks-settle": 0.5,
    "player-context": 92.3,
    "games-backfill": 2.1,
    "slips-settle": 1.6,
    "grades-daily": 4.5,
    "model-forward": 727.3,
    "model-report": 277.3,
    "history": 141,
    "archive": 143.8,
    "archive-verify": 1149.9,
    "soccer-quotes": 6.7,
    "soccer-history": 92.1,
    "soccer-learning": 18.5,
    "tennis-quotes": 5.1,
    "tennis-history": 64.6,
    "tennis-learning": 24,
    "new-sports-import": 1.3,
    "new-sports-history": 20.7,
    "new-sports-quotes": 5,
    "new-sports-underdog": 3.4,
    "new-sports-shadow": 71.1,
    "new-sports-member": 27.9,
    "paired-prices": 34,
}
T = "tennis-quotes"
FLAG = "SCOUT_TENNIS_QUOTE_LANE"


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(sched, "LANE_RANDOM", random.Random(1214))
    monkeypatch.setattr(sched, "STATS", copy.deepcopy(sched.STATS))
    for k, v in sim.prod_env(ENV).items():
        if v:
            monkeypatch.setenv(k, str(v))
        else:
            monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SPORTS_MEMORY_MB", "2048")
    monkeypatch.delenv(FLAG, raising=False)


def test_deadline_under_dec14_load_and_rollback(monkeypatch):
    # Emulate the on-disk publication timestamp without contacting a provider.
    def published(self, now):
        previous = sched.JOBS[T]["last_start"]
        return previous is None or now - previous >= 210

    monkeypatch.setattr(sched.Scheduler, "_tennis_board_expiring", published)

    def run(mode):
        r = sim.simulate(
            sched,
            hours=3,
            seed=123,
            warm=True,
            tick_s=2,
            run_s=DURATIONS,
            cadence=CADENCE,
            env=dict(ENV, **{FLAG: mode}),
        )
        assert r["reserved_ok"] and r["heavy_ok"] and r["stats"]["peak_declared_mb"] <= 1344
        return r

    before, after = run("0"), run("1")
    assert before["max_gap"][T] > 300
    assert after["max_gap"][T] < 235
    for job, limit in (("soccer-quotes", 60), ("new-sports-quotes", 40), ("new-sports-underdog", 60)):
        assert after["max_gap"][job] <= limit
    assert {k: v for k, v in after["specs"][T].items() if k != "rescue_lane"} == before["specs"][T]
    assert after["starts"]["model-forward"] and after["starts"]["new-sports-shadow"]


def test_default_only_admits_the_small_price_reader():
    j = sched.default_jobs()
    assert not j[T].get("lane") and j[T].get("rescue_lane") and 0 < j[T]["cap_mb"] <= 144
    assert j[T]["every_s"] == 180 and j[T]["timeout_s"] == 90 and j[T]["locks"] == (T,)
    assert not any(
        j[n].get("lane")
        for n in ("tennis-history", "tennis-learning", "new-sports-member", "new-sports-shadow")
    )
    assert "fail_wait_max_s" not in j[T]


@pytest.mark.parametrize(
    "key,val",
    [
        (FLAG, "0"),
        ("SPORTS_COLLECTOR_LANE", "0"),
        ("SCOUT_NEW_SPORTS_QUOTE_LANE", "0"),
        ("SPORTS_JOB_TENNIS_QUOTES_CAP_MB", "145"),
        ("SPORTS_MEMORY_MB", "1024"),
    ],
)
def test_tennis_stays_on_regular_budget_if_slot_unavailable(monkeypatch, key, val):
    monkeypatch.setenv(key, val)
    assert not sched.default_jobs()[T].get("rescue_lane")


def test_no_other_expansion_feeds_keeps_existing_path(monkeypatch):
    for k in ("SCOUT_NEW_SPORTS_PRIZEPICKS", "SCOUT_NEW_SPORTS_UNDERDOG"):
        monkeypatch.setenv(k, "0")
    assert not sched.default_jobs()[T].get("rescue_lane")


def test_expiring_board_needs_waiting_job_and_available_slot(tmp_path, monkeypatch):
    import os

    clock = [sim.T0]
    monkeypatch.setattr(sched, "JOBS", {})
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path / "alternate"))
    monkeypatch.setattr(sched, "spawn", lambda spec: sim.FakeChild(clock, 6))
    worker = sched.Scheduler(
        jobs=sched.default_jobs(), now=lambda: clock[0], runs_path=tmp_path / "scheduler_runs.json"
    )
    board = tmp_path / "alternate" / "tennis" / "board.json"
    board.parent.mkdir(parents=True)
    st = sched.JOBS[T]
    st["next_start"] = clock[0] - 10
    st["queued_since"] = clock[0] - 10

    def borrow():
        return worker._tennis_rescue(T, clock[0])

    assert not borrow()
    board.write_bytes(b"{}")
    os.utime(board, (clock[0] - 209, clock[0] - 209))
    assert not borrow()
    clock[0] += 1
    worker.running["soccer-quotes"] = (sim.FakeChild(clock, 3), clock[0])
    assert not borrow()
    worker.running.clear()
    st["queued_since"] = None
    assert not borrow()
    st["queued_since"] = clock[0] - 10
    worker.stop_ev.set()
    assert not borrow()
    worker.stop_ev.clear()
    assert borrow() and not borrow()
    assert worker.reserved() == 0 and worker.lane_reserved() == worker.specs[T]["cap_mb"]
    assert worker._lane_gate("soccer-quotes") == "lane_busy" and st["rescue_starts"] == 1
    del worker.running[T]
    clock[0] += 6
    worker._finish(T, 0, 6)
    assert T not in worker.lane and not st["lane"] and st["next_start"] > clock[0]
    assert worker._lane_gate("soccer-quotes") is None

    def fail(spec):
        raise OSError("failed spawn")

    monkeypatch.setattr(sched, "spawn", fail)
    clock[0] = st["next_start"] + 5
    st["queued_since"] = clock[0] - 5
    assert borrow()
    assert T not in worker.lane and T not in worker.running
    assert st["failures_in_a_row"] == 1 and st["next_start"] >= clock[0] + 360


def test_short_job_ending_cannot_free_more_than_its_own_memory(monkeypatch):
    monkeypatch.setattr(sched, "JOBS", {})
    clock = [sim.T0]
    worker = sched.Scheduler(jobs=sched.default_jobs(), now=lambda: clock[0])
    worker._member_until = clock[0] + 180
    sched.JOBS["new-sports-member"]["last_start"] = clock[0] - 30
    for key, cap, ran in [("books", 108, 204), ("ui-snapshots-nfl", 540, 24), ("grades-daily", 540, 0)]:
        worker.specs[key]["cap_mb"] = cap
        sched.JOBS[key]["recent_ran_s"] = [DURATIONS[key] if key == "books" else 320]
        if ran:
            worker.running[key] = (sim.FakeChild(clock, 320), clock[0] - ran)
    assert worker._fit_gate("grades-daily") == "budget"
    worker.specs["grades-daily"]["cap_mb"] = 440
    assert worker._fit_gate("grades-daily") is None


@pytest.mark.parametrize("seed", [123, 2])
def test_simultaneous_active_boards_keep_capacity_for_each_refresh(monkeypatch, seed):
    class Active(sched.Scheduler):
        def _track_member_window(self, rc):
            self._member_until = self.now() + 180 if not rc else 0.0

        def _tennis_board_expiring(self, t):
            start = sched.JOBS[T]["last_start"]
            return start is None or t - start >= 210

    monkeypatch.setattr(sched, "Scheduler", Active)
    r = sim.simulate(sched, hours=3, seed=seed, warm=True, tick_s=2, run_s=DURATIONS, cadence=CADENCE, env=ENV)
    assert r["reserved_ok"] and r["heavy_ok"] and r["stats"]["peak_declared_mb"] <= 1344
    starts = r["starts"]["new-sports-member"]
    assert len(starts) > 30 and max(b - a for a, b in zip(starts, starts[1:])) < 180
    assert r["max_gap"][T] < 235 and r["jobs"][T]["rescue_starts"] > 0
    for n in (
        "history",
        "ui-snapshots-nfl",
        "ui-snapshots-nba",
        "settle",
        "settle-post",
        "new-sports-shadow",
        "model-forward",
    ):
        assert r["starts"].get(n)
