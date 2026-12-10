"""rp-1210 (qa-health-1210 health-3): results-public gets a 1,800 s limit on Standard (was 900 s).

Live 2026-12-10 03:27-04:34Z (19d3a9cf): results-public recent runs 840.6 / 900.1 / 900.1 s, the last two killed at the 900 s
timeout (last_ok none since boot), so member Results (NBA / NFL record) stayed 4.5 h old and each run was a wasted heavy slot.
Replayed on the live table (sched_sim.LIVE_1210_RUN_S): every run now finishes; the board builds pay for the finished runs
(mean longest gap over 6 seeds +5.7 min NBA / +3.3 min NFL) - bounded here so a further slide fails.
"""
import os
from statistics import mean

import pytest

from sports import scheduler
from sports.tests import sched_sim as sim


def _spec(mem):
    saved = os.environ.get("SPORTS_MEMORY_MB")
    os.environ["SPORTS_MEMORY_MB"] = str(mem)
    try:
        return scheduler.default_jobs()["results-public"]
    finally:
        if saved is None:
            os.environ.pop("SPORTS_MEMORY_MB", None)
        else:
            os.environ["SPORTS_MEMORY_MB"] = saved


def test_standard_gives_it_room_to_finish():
    j = _spec(2048)
    assert j["every_s"] == 1800 and j["timeout_s"] == 1800
    assert j["timeout_s"] > 900.1                                       # the live runs that were killed
    assert set(j["locks"]) == {"results-public", "season-results"}      # never beside the ledger / settle-post builds


def test_starter_is_unchanged():
    j = _spec(512)
    assert j["every_s"] == 1800 and j["timeout_s"] == 900


def _old(J):
    J["results-public"]["timeout_s"] = 900
    return J


SEEDS = (1118, 2, 3, 4)


@pytest.fixture(scope="module")
def runs():
    saved = dict(scheduler.STATS)
    out = {}
    try:
        for label, hook in (("old", _old), ("new", None)):
            out[label] = [sim.simulate(scheduler, hours=6.0, run_s=sim.LIVE_1210_RUN_S, env=dict(sim.LIVE_1118_ENV), seed=s,
                                       warm=True, cadence=sim.LIVE_1204_CADENCE, jobs_hook=hook) for s in SEEDS]
    finally:
        scheduler.STATS.clear()
        scheduler.STATS.update(saved)
    return out


def test_every_run_finishes_on_the_live_table(runs):
    for r in runs["old"]:
        assert [c for _, c in r["ends"]["results-public"]] and all(c == "timeout" for _, c in r["ends"]["results-public"])
    for r in runs["new"]:
        codes = [c for _, c in r["ends"]["results-public"]]
        assert len(codes) >= 3 and all(c == 0 for c in codes), codes


def test_board_builds_pay_a_bounded_cost_for_the_finished_runs(runs):
    """Measured on these 4 seeds (mean longest gap): NBA 24.6 -> 28.1 min, NFL 26.3 -> 28.4 min. Bounds = measured + ~1.5-2.5 min."""
    for job in ("ui-snapshots-nba", "ui-snapshots-nfl"):
        old = mean(r["max_gap"][job] for r in runs["old"])
        new = mean(r["max_gap"][job] for r in runs["new"])
        assert new <= old + 300, (job, old / 60, new / 60)
        assert new <= 30 * 60, (job, new / 60)
    for r in runs["new"]:
        assert r["heavy_ok"] and r["reserved_ok"]
