"""Admission regressions for the Jan 2 results queue. Synthetic children only."""
import json
from datetime import datetime, timezone

import pytest

from sports.model import daily

from sports import scheduler as m
from sports.tests import sched_sim as sim
from sports.tests.test_sched_sweep_1212 import LIVE_1212B_ENV

NOW = sim.T0 + 12000.
PUBLIC = ("settle", "settle-post", "results-public", "grades-daily")
NBA, NFL = "ui-snapshots-nba", "ui-snapshots-nfl"
MEMBER = "new-sports-member"


@pytest.fixture
def queue(tmp_path):
    env = sim.prod_env(dict(LIVE_1212B_ENV, SPORTS_SCHED_BOARD_TURN="0"))
    with sim._Patched(m, env, 102):
        specs = m.default_jobs()
        sch = m.Scheduler(jobs=specs, now=lambda: NOW, budget=1200, max_heavy_n=2, tick_s=.3)
        sch._member_until = NOW + 180
        sch._due_urgent = set()
        sch.boot_t = NOW - 180
        for name in (*PUBLIC, *m.REPORT_BOARDS, MEMBER):
            age = 8700 if name in PUBLIC else 350
            m.JOBS[name].update(enabled=True, last_ok_at=NOW - age, next_start=NOW - 20,
                                recent_ran_s=[110, 120], failures_in_a_row=0)
        m.JOBS["grades-daily"]["recent_ran_s"] = [1897.7, 7.2, 6.4]
        sch.runs_path = tmp_path / "scheduler_runs.json"
        sch.table_path = tmp_path / m.TABLE_FILE
        (tmp_path / "model").mkdir()
        day = daily.game_day(datetime.fromtimestamp(NOW, timezone.utc))
        (tmp_path / "model" / "daily_state.json").write_text(json.dumps({"last_day": day}))
        yield sch


@pytest.mark.parametrize("name", PUBLIC)
def test_old_success_survives_restart_and_preserves_other_orders(queue, name):
    due = [NBA, NFL, name, "books"]
    before = dict(m.JOBS[name])
    queue._publication_turn(due, NOW)
    assert due == [name, NBA, NFL, "books"]
    assert queue._due_urgent == {name}
    assert m.JOBS[name] == before
    assert not queue.running


def test_post_still_yields_to_due_settle(queue):
    due = [NBA, "grades-daily", "settle-post", "settle", "results-public"]
    queue._publication_turn(due, NOW)
    assert due[0] == "settle"
    assert queue._yield_blocked("settle-post", set(due), NOW)
    assert queue._due_urgent == {"settle"}


@pytest.mark.parametrize("reason", [
    "off", "disabled", "no window", "legacy", "board turn", "not owed", "never ran", "unknown cost", "failed",
    "full check", "one check", "collector late", "board late", "board failed", "first board",
])
def test_no_speculative_turn(queue, reason):
    name = "grades-daily"
    st = m.JOBS[name]
    if reason == "off":
        queue.publication_turn = False
    elif reason == "legacy":
        queue.table_path = None
    elif reason == "board turn":
        queue.board_turn = True
    elif reason == "disabled":
        queue.starve_s = 0
    elif reason == "no window":
        queue._member_until = NOW
    elif reason == "not owed":
        st["last_ok_at"] = NOW - 60
    elif reason == "never ran":
        st["last_ok_at"] = None
    elif reason == "unknown cost":
        st["recent_ran_s"] = []
    elif reason == "failed":
        st["failures_in_a_row"] = 1
    elif reason == "full check":
        st["recent_ran_s"] = [6, 1898, 7]
    elif reason == "one check":
        st["recent_ran_s"] = [6]
    elif reason == "collector late":
        m.JOBS["ingest-nfl"]["last_ok_at"] = NOW - 1100
    elif reason == "board late":
        m.JOBS[NBA]["last_ok_at"] = NOW - 1700
    elif reason == "board failed":
        m.JOBS[NFL]["failures_in_a_row"] = 1
    elif reason == "first board":
        m.JOBS[NBA]["last_ok_at"] = None
    due = [NBA, name]
    queue._publication_turn(due, NOW)
    assert due[0] == NBA
    assert not queue._due_urgent


def test_bypass_too_big_job_to_leave_room_for_member(queue, monkeypatch):
    monkeypatch.setattr(queue, "_fits", lambda n: n == MEMBER)
    queue.specs[MEMBER]["cap_mb"] = 180
    queue.specs["settle"]["cap_mb"] = 600
    queue.specs["results-public"]["cap_mb"] = 360
    monkeypatch.setattr(queue, "reserved", lambda: 550)
    due = [MEMBER, NBA, "settle", "results-public"]
    queue._publication_turn(due, NOW)
    assert due == ["results-public", MEMBER, NBA, "settle"]
    assert queue._due_urgent == {"results-public"}


def test_no_bypass_of_shared_writer_or_heavy_slot(queue):
    queue.running["ingest-nba"] = (None, NOW - 40)
    due = [NBA, "settle"]
    queue._publication_turn(due, NOW)
    assert due[0] == "settle"
    assert queue._fit_gate("settle") == "lock"
    queue.running = {NBA: (None, NOW - 30), NFL: (None, NOW - 70)}
    assert queue._fit_gate("results-public") == "heavy_slot"


@pytest.mark.parametrize("case", ("missing", "error", "publish", "different day", "damaged", "no path"))
def test_full_daily_fit_never_inherits_a_short_checks_turn(queue, case):
    file = queue.runs_path.parent / "model" / "daily_state.json"
    doc = json.loads(file.read_text())
    if case == "missing":
        file.unlink()
    elif case == "damaged":
        file.write_text("not json")
    elif case == "no path":
        queue.runs_path = None
    else:
        if case == "different day":
            doc["last_day"] = "1970-01-01"
        else:
            doc["last_error" if case == "error" else "publish_pending"] = True
        file.write_text(json.dumps(doc))
    due = [NBA, "grades-daily"]
    queue._publication_turn(due, NOW)
    assert due[0] == NBA


def test_cached_receipt_cannot_cross_a_game_day(queue):
    assert queue._daily_already_done(NOW - 2000, NOW)
    assert not queue._daily_already_done(NOW - 2000, NOW + 86400)


def test_no_extra_priority_while_every_publication_is_within_three_intervals(queue):
    m.JOBS["results-public"]["last_ok_at"] = NOW - 5300
    due = [NBA, "results-public"]
    queue._publication_turn(due, NOW)
    assert due == [NBA, "results-public"]


def test_settlement_inherits_an_overdue_dependent_turn(queue):
    m.JOBS["settle"]["last_ok_at"] = NOW - 950
    due = [NBA, "settle-post", "settle"]
    queue._publication_turn(due, NOW)
    assert due == ["settle", NBA, "settle-post"]
    assert queue._due_urgent == {"settle"}
