"""One slot for quote fetches on the combined sports service. No network."""

import copy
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
    monkeypatch.setattr(sched, "STATS", copy.deepcopy(sched.STATS))
    for k, v in sim.prod_env(ENV).items():
        if v:
            monkeypatch.setenv(k, str(v))
        else:
            monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SPORTS_MEMORY_MB", "2048")
    monkeypatch.delenv(FLAG, raising=False)


def test_deadline_under_dec14_load_and_rollback():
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
    assert {k: v for k, v in after["specs"][T].items() if k != "lane"} == before["specs"][T]
    assert after["starts"]["model-forward"] and after["starts"]["new-sports-shadow"]


def test_default_only_admits_the_small_price_reader():
    j = sched.default_jobs()
    assert j[T].get("lane") and 0 < j[T]["cap_mb"] <= 144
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
    assert not sched.default_jobs()[T].get("lane")


def test_no_other_expansion_feeds_keeps_existing_path(monkeypatch):
    for k in ("SCOUT_NEW_SPORTS_PRIZEPICKS", "SCOUT_NEW_SPORTS_UNDERDOG"):
        monkeypatch.setenv(k, "0")
    assert not sched.default_jobs()[T].get("lane")
