"""Preserve a board's first refresh when the writer checked it later than its data time."""
import json
from datetime import datetime, timezone

import pytest

from sports import scheduler as sched
from sports.tests import sched_sim as sim
from sports.tests.test_member_boot_1213 import CADENCE, ENV

MEMBER = "new-sports-member"
HISTORY = ("soccer-history", "tennis-history")
BOOT = 1798336606.3251522


def stamp(age):
    return datetime.fromtimestamp(BOOT - age, timezone.utc).isoformat()


@pytest.fixture
def boot(tmp_path, monkeypatch):
    monkeypatch.setattr(sched, "_service_draining", lambda: False)
    monkeypatch.setattr(sched, "cpu_s", lambda pid: None)
    clock = [BOOT]
    root = tmp_path / "new_sports" / "nhl"
    root.mkdir(parents=True)
    env = sim.prod_env(dict(ENV, SPORTS_MEMBER_BOOT_TIE_1227="1", SPORTS_MEMBER_FIRST_1213="1"))
    with sim._Patched(sched, env, 1227, CADENCE):
        def launch(*, active=True, lane=True, **changes):
            monkeypatch.setenv("SPORTS_MEMBER_BOOT_TIE_1227", str(int(active)))
            monkeypatch.setenv("SPORTS_COLLECTOR_LANE", str(int(lane)))
            doc = dict(schema="ns-member-status-1", sport="nhl", stage="member_snapshot",
                       status="written", rows=640, checked_at=BOOT-50,
                       built_at="2026-12-27T01:55:26.458120+00:00")
            (root / "member-status.json").write_text(json.dumps(dict(doc, **changes)))
            s = sched.Scheduler(now=lambda: clock[0], runs_path=tmp_path / "scheduler_runs.json")
            for n, st in sched.JOBS.items():
                st["enabled"] = n in (*HISTORY, MEMBER, "books", "ingest-nba", "ui-snapshots-nba",
                                       "soccer-quotes", "tennis-quotes", "new-sports-underdog")
            return s, clock
        yield launch


@pytest.mark.parametrize("active", [False, True])
def test_dec27_late_finish_fills_the_same_slot_after_first_quotes(boot, active):
    s, clock = boot(active=active)
    # Actual first free slot at +32.4s. NBA ingest + UI keep 960 MB.
    assert sched.JOBS[MEMBER]["next_start"] == BOOT + 23
    clock[0] += 32.4
    for name, age, left in (("ingest-nba",24.4,88.8), ("ui-snapshots-nba",21.2,78.3)):
        s.running[name] = (sim.FakeChild(clock, left), clock[0] - age)
    for n in ("books","soccer-quotes","new-sports-underdog","tennis-quotes"):
        sched.JOBS[n].update(starts=1, last_ok_at=clock[0], next_start=BOOT + 99)
    sched.spawn = lambda spec:sim.FakeChild(clock, 60 if spec is s.specs[MEMBER] else 100)
    s.tick()
    first = MEMBER if active else HISTORY[0]
    assert first in s.running
    assert s.reserved() == (1140 if active else 1176)
    assert sched.JOBS[first]["starts"] == 1
    assert sched.JOBS[first]["last_start"] == clock[0]
    assert sched.JOBS[first]["next_start"] == BOOT + 23
    if active:
        clock[0] += 60
        s.tick()
        assert sched.JOBS[MEMBER]["starts"] == 1
        assert sched.JOBS[MEMBER]["last_ok_at"] < datetime.fromisoformat("2026-12-27T01:58:26.458120+00:00").timestamp()
        assert HISTORY[0] in s.running and s.reserved() <= s.budget


@pytest.mark.parametrize("change", [
    {"built_at":stamp(59)}, {"built_at":stamp(181)}, {"built_at":None}, {"built_at":"invalid"},
    {"built_at":"2026-12-27T01:55:26"}, {"built_at":stamp(145)}, {"checked_at":BOOT+1},
    {"rows":0}, {"rows":True}, {"status":"failed"}, {"sport":"cod"}, {"lane":False}])
def test_no_tie_break_without_a_valid_nonempty_board(boot, change):
    s, clock = boot(**change)
    clock[0] += 24
    due = s.due()
    assert due.index(HISTORY[0]) < due.index(MEMBER)


@pytest.mark.parametrize("why", ["tie", "older", "starved", "second", "failed", "expired", "stopped"])
def test_only_one_exact_nonurgent_history_tie_can_move(boot, why):
    s, clock = boot()
    clock[0] += 24
    if why == "older":
        sched.JOBS[HISTORY[0]]["next_start"] -= .01
    elif why == "starved":
        s._carry[HISTORY[0]] = BOOT - 3700
    elif why == "second":
        sched.JOBS[MEMBER]["starts"] = 1
    elif why == "failed":
        sched.JOBS[MEMBER]["failures_in_a_row"] = 1
    elif why == "expired":
        clock[0] += 78
        s.specs[MEMBER]["starve_after_s"] = 600
    elif why == "stopped":
        s.stop_ev.set()
        s.tick()
        assert not s.running
        return
    due = s.due()
    if why == "tie":
        assert due.index(MEMBER) < due.index(HISTORY[0])
        for n in ("books","soccer-quotes","tennis-quotes","new-sports-underdog","ingest-nba"):
            assert due.index(n) < due.index(MEMBER)
    else:
        assert due.index(HISTORY[0]) < due.index(MEMBER)
