"""rp-1210 (qa-health-1210 health-3) is NOT in rel-1210b: results-public keeps its 900 s limit on every plan.

Live 2026-12-10 03:27-04:34Z (19d3a9cf): results-public recent runs 840.6 / 900.1 / 900.1 s, the last two killed at the 900 s timeout,
so member Results (NBA / NFL record) stay hours old. health-3 raised the Standard limit to 1,800 s. Its own replay on the live table
(sched_sim.LIVE_1210_RUN_S, 6 seeds) moved the mean longest ui-snapshots gap to 30.8 min (NBA) / 29.1 min (NFL): at or past the hub's
30-minute limits (workspace_sports.STALE_S marks the PrizePicks / Underdog feeds stale and Auto-build drops the legs; PRICE_MAX_AGE_S
holds every sportsbook quote as "Price too old"), which can change which lines carry a letter or stake. rel-1210b is display-only +
ops, so the limit stays as live has it; the lasting fix is a shorter full-season build (or a limit whose per-seed max gap stays under
those 30-minute limits), shipped on its own.
"""
import os

from sports import scheduler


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


def test_limit_is_unchanged_on_every_plan():
    for mem in (512, 2048):
        j = _spec(mem)
        assert j["every_s"] == 1800 and j["timeout_s"] == 900, (mem, j)
        assert set(j["locks"]) == {"results-public", "season-results"}      # never beside the ledger / settle-post builds
