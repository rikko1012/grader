"""Cold start under the observed paired board reservations. No network or disk history."""
from sports import scheduler as sched
from sports.tests import sched_sim as sim
import pytest
DURATIONS={"prebuilt":536.8,"ui-snapshots-nba":105.9,"ui-snapshots-nfl":292.8,"sheets":470.3,"results-public":753,"mapping-audit":158.7,"slips-ingest":2,"ingest-nba":134,"ingest-nfl":166.1,"books":242.7,"ingest-kalshi":113.2,"settle":488.6,"settle-post":179.7,"results-ledger":73.4,"pregame-news":2.4,"picks-ingest":1.6,"picks-settle":1,"player-context":84.4,"games-backfill":1.8,"slips-settle":3,"grades-daily":1260.3,"model-forward":838.2,"model-report":195.3,"history":327.2,"archive":107.7,"archive-verify":134.4,"soccer-quotes":7.7,"soccer-history":83.8,"soccer-learning":26.2,"tennis-quotes":6,"tennis-history":60.8,"tennis-learning":15.5,"new-sports-import":1,"new-sports-history":13,"new-sports-quotes":2.3,"new-sports-underdog":5.4,"new-sports-shadow":71.1,"new-sports-member":37.2,"paired-prices":34}
ENV=dict(sim.LIVE_1211_ENV, SCOUT_NEW_SPORTS_IMPORT="1", SCOUT_NEW_SPORTS_QUOTE_LANE="1", SCOUT_NEW_SPORTS_HISTORY="1",
                     SCOUT_NEWSPORT_MEMBER_SNAPSHOT="1", SCOUT_NEW_SPORTS_SHADOW="1",
                     SPORTS_SCHED_LAUNCH_1210="1", SPORTS_COLLECTOR_LANE="1", SPORTS_SCHED_YIELD_AGING="1",
                     SPORTS_SCHED_STARVE_CARRY="1", SCOUT_NEW_SPORTS_PRIZEPICKS="1", SCOUT_NEW_SPORTS_UNDERDOG="1",
                     SCOUT_NEW_SPORTS_SOURCE_ARCHIVE="", SCOUT_EXISTING_HISTORY_IMPORT="",
                     SPORTS_JOB_NEW_SPORTS_SHADOW_CAP_MB="")
CADENCE={"gameday:nba":300.0,"gameday:nfl":300.0,"kalshi":3600.0,"books":60.0}

def observe(warm, flag="1", **change):
    seen = {}
    def first(jobs):
        seen.update(jobs["new-sports-member"])
        return jobs
    replay = sim.simulate(sched, hours=.25, seed=123, warm=warm, tick_s=3,
                          run_s=DURATIONS, cadence=CADENCE, jobs_hook=first,
                          env=dict(ENV, SPORTS_MEMBER_FIRST_1213=flag, **change))
    assert replay["reserved_ok"] and replay["heavy_ok"]
    return seen,replay["starts"]


@pytest.fixture
def receipt(tmp_path, monkeypatch):
    import json
    path = tmp_path / "new_sports" / "nhl" / "member-status.json"
    path.parent.mkdir(parents=True)
    def put(**change):
        path.write_text(json.dumps(dict({"schema":"ns-member-status-1", "sport":"nhl",
                       "stage":"member_snapshot", "status":"written", "rows":490,
                       "checked_at":sim.T0-122}, **change)))
        return path
    import itertools
    seq=itertools.count()
    original = sched.Scheduler
    class Restart(original):
        def __init__(self, **kw):
            folder = tmp_path / str(next(seq))
            cached=folder / "new_sports" / "nhl"
            cached.mkdir(parents=True)
            (cached / path.name).write_bytes(path.read_bytes())
            super().__init__(**kw,runs_path=folder / "scheduler_runs.json")
    monkeypatch.setattr(sched,"Scheduler",Restart)
    put()
    return put


@pytest.mark.parametrize("warm",[False,True])
def test_rebuild_board_before_heavy_contention(warm, receipt):
    orig, before=observe(warm, "0")
    current, starts=observe(warm)
    assert before["new-sports-member"][0] >= 60
    assert starts["new-sports-member"][0] <= 3
    assert current == orig
    assert not current.get("lane") and current["cap_mb"] == 180
    assert len(starts["new-sports-member"]) >= 3
    for board in ("ui-snapshots-nba","ui-snapshots-nfl"):
        assert starts[board][0] <= before[board][0] + 3


def test_ordinary_lane_unchanged(receipt):
    for k in ("SCOUT_NEW_SPORTS_QUOTE_LANE","SPORTS_COLLECTOR_LANE"):
        _, starts = observe(True, **{k:"0"})
        assert starts["new-sports-member"][0] >= 23


def test_fresh_failed_empty_expired_and_damaged_skip_resume(receipt):
    for change in ({"rows":0},{"status":"failed"},{"checked_at":sim.T0-59},{"checked_at":sim.T0-900},
                   {"sport":"cfb"},{"checked_at":sim.T0+3},{"rows":True}):
        receipt(**change)
        assert observe(True)[1]["new-sports-member"][0] >= 23
    for raw in (b'not-json', b'{}', b'X'*4097):
        receipt().write_bytes(raw)
        assert observe(True)[1]["new-sports-member"][0] >= 23
