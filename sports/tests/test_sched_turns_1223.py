"""turns-1223: the table of due times survives a restart (SPORTS_SCHED_TABLE) and the small jobs leave a waiting board its
memory (SPORTS_SCHED_BOARD_TURN). Replays: sched_sim.night, the live table of 2026-12-23 on one shared CPU."""
import copy
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from sports import scheduler
from sports.tests import sched_sim as sim
from sports.tests.test_sched_sweep_1212 import mini  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]
REF = "441ea939d"                     # main before this change
OFF = {"SPORTS_SCHED_TABLE": "0", "SPORTS_SCHED_BOARD_TURN": "0"}
# seconds per run when alone: sched_sim.night_work(REF, NIGHT_1223_RUN_S) - with them the replay shows the live run times
ALONE = json.loads((Path(__file__).parent / "fixtures" / "night_1223_alone_s.json").read_text(encoding="utf-8"))
HOUR = 3600.0


@pytest.fixture(autouse=True)
def own_stats(monkeypatch):
    monkeypatch.setattr(scheduler, "STATS", copy.deepcopy(scheduler.STATS))


def ref_module():
    try:
        src = subprocess.run(["git", "show", f"{REF}:sports/scheduler.py"], cwd=ROOT, capture_output=True, text=True,
                             check=True, encoding="utf-8").stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip(f"git history with {REF} not available")
    name = f"sports._scheduler_{REF}"
    if name not in sys.modules:
        mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader=None))
        mod.__package__ = "sports"
        sys.modules[name] = mod
        exec(compile(src, f"scheduler_{REF}.py", "exec"), mod.__dict__)
    return sys.modules[name]


def good_gap(r, job):
    """Longest time (min) without a GOOD end of the job: a run the restart cut counts for nothing."""
    p = [0.0] + [t for t, code in r["ends"].get(job, []) if code == 0] + [r["end"]]
    return max(b - a for a, b in zip(p, p[1:])) / 60


# ------------------------------------------------------------------------------------------------------- the replay
def test_replay_shows_the_live_night(tmp_path):
    """Live, uptime 7,348 s: starts of every kind of job. The shared-CPU replay must land near them."""
    live = {"ui-snapshots-nba": 9, "ui-snapshots-nfl": 10, "ingest-nba": 12, "ingest-nfl": 6, "model-forward": 3,
            "settle": 2, "settle-post": 2, "sheets": 3, "results-public": 1, "prebuilt": 3, "history": 3,
            "new-sports-member": 95, "new-sports-import": 47, "books": 54, "new-sports-shadow": 6}
    r = sim.night(scheduler, tmp_path, hours=7348 / HOUR, work=ALONE, env=OFF)
    for job, n in live.items():
        assert abs(len(r["starts"][job]) - n) <= max(3, .2 * n), (job, len(r["starts"][job]), n)


@pytest.mark.parametrize("crash", [False, True])
def test_switches_off_is_the_old_scheduler(tmp_path, crash):
    kw = dict(hours=2, work=ALONE, restarts=(1500, 4000), crash=crash)
    old = sim.night(ref_module(), tmp_path / "old", **kw)
    new = sim.night(scheduler, tmp_path / "new", env=OFF, **kw)
    assert new["starts"] == old["starts"] and new["ends"] == old["ends"]
    assert not (tmp_path / "new" / scheduler.TABLE_FILE).exists()
    assert sim.night(scheduler, tmp_path / "on", **kw)["starts"] != old["starts"]


@pytest.fixture(scope="module")
def pairs(tmp_path_factory):
    """4 h of that night, both switches off and on, at that night's run times and at the shorter ones to come."""
    root, out = tmp_path_factory.mktemp("night"), {}
    short = {n: ALONE[n] * v / sim.NIGHT_1223_RUN_S[n] for n, v in sim.NIGHT_1223_SHORT.items()}
    for label, work in (("tonight", ALONE), ("short", short)):
        for seed in (1118, 2, 3):
            out[label, seed] = [sim.night(scheduler, root / f"{label}{seed}{i}", hours=4, seed=seed, work=work, env=env)
                                for i, env in enumerate((OFF, {}))]
    return out


@pytest.mark.parametrize("label", ["tonight", "short"])
def test_boards_come_round_sooner_and_everybody_keeps_a_turn(pairs, label):
    runs = [v for (k, _), v in pairs.items() if k == label]
    mean = lambda i, key, lg: sum(p[i][key][lg][0] for p in runs) / len(runs)       # noqa: E731
    for key in ("board", "age"):
        old, new = (sum(mean(i, key, lg) for lg in ("nba", "nfl")) for i in (0, 1))
        print(label, key, round(old / 2, 1), "->", round(new / 2, 1), "min")
        assert new < old
    for off, on in runs:
        assert on["reserved_ok"] and on["heavy_ok"] and on["locks_ok"] and on["kills"] == 0
        assert on["declared"] <= 1200 and on["peak_mb"] <= 1000
        assert set(on["starts"]) >= set(off["starts"])
    for job in runs[0][0]["gap"]:
        old, new = (sum(p[i]["gap"][job] for p in runs) / len(runs) / 60 for i in (0, 1))
        assert new <= max(old * 1.25, old + 12), (job, old, new)


# -------------------------------------------------------------------------------------------------- the board's turn
@pytest.fixture
def head(mini):  # noqa: F811
    """The production table cut down to a few jobs, both switches as shipped (on)."""
    def make(names, run_s, **kw):
        flags = dict({"SPORTS_SCHED_TABLE": "1", "SPORTS_SCHED_BOARD_TURN": "1"}, **kw.pop("flags", {}))
        return mini(scheduler, names, run_s, flags=flags, **kw)
    return make


def waiting_board(head, **flags):
    """The NBA build (640 MB) is overdue; a collector (320) and the results page (360) leave it 520 MB."""
    m = head({"ui-snapshots-nba", "ingest-nfl", "results-public", "soccer-history", "books"},
             {"ui-snapshots-nba": 100, "soccer-history": 5000, "books": 5000}, flags=flags)
    t = m.clock[0]
    for n in m.J:
        scheduler.JOBS[n]["next_start"] = t + 1e6
    for n in ("ingest-nfl", "results-public"):
        m.sch.running[n] = (sim.FakeChild(m.clock, 800), t)
    scheduler.JOBS["ui-snapshots-nba"]["next_start"] = t - 400
    m.sch.tick()
    assert "ui-snapshots-nba" not in m.sch.running
    scheduler.JOBS["soccer-history"]["next_start"] = scheduler.JOBS["books"]["next_start"] = t
    return m


def test_an_import_leaves_the_waiting_board_its_memory(head):
    m = waiting_board(head)
    m.sch.running["results-public"][0].end = m.clock[0] + 200
    m.run_until(195)
    assert "books" in m.sch.running and "soccer-history" not in m.sch.running      # prices never wait here
    m.run_until(203)
    assert "ui-snapshots-nba" in m.sch.running                                      # the page is done: the board's turn


def test_the_wait_for_a_board_is_bounded(head):
    m = waiting_board(head)
    m.run_until(scheduler.TURN_HOLD_S - 5)
    assert "soccer-history" not in m.sch.running
    m.run_until(scheduler.TURN_HOLD_S + 5)
    assert "soccer-history" in m.sch.running


def test_jobs_that_carry_prices_picks_or_grades_never_wait_for_a_board():
    assert not {n for n in scheduler.TURN_LIGHTS if any(k in n for k in ("quotes", "underdog", "books", "picks", "slips",
                                                                        "member", "learning", "shadow"))}


def test_board_turn_off_switch(head):
    m = waiting_board(head, SPORTS_SCHED_BOARD_TURN="0")
    m.run_until(3)
    assert "soccer-history" in m.sch.running


# ------------------------------------------------------------------------------------------------- the restart table
LONG = {"settle": 100.0, "results-public": 400.0, "archive": 500.0, "ui-snapshots-nba": 60.0, "ingest-nba": 80.0,
        "soccer-quotes": 3.0}


def table(m):
    return json.loads(m.runs.with_name(scheduler.TABLE_FILE).read_text(encoding="utf-8"))["jobs"]


def reboot(m, crash=False, down=30):
    if crash:
        m.sch.running.clear()
    else:
        m.sch.terminate_all(grace_s=0)
    m.clock[0] += down
    m.boot()
    return m.clock[0]


@pytest.mark.parametrize("crash", [False, True])
def test_a_finished_run_is_not_repeated_because_of_a_restart(head, crash):
    m = head({"settle"}, LONG)
    m.run_until(200)                                    # boot + 17 .. 117 s
    due, ok = scheduler.JOBS["settle"]["next_start"], scheduler.JOBS["settle"]["last_ok_at"]
    assert due > m.clock[0] + 500 and ok
    t = reboot(m, crash)
    st = scheduler.JOBS["settle"]
    assert st["next_start"] == pytest.approx(due, abs=.1) and st["last_ok_at"] == pytest.approx(ok, abs=.1)
    m.run_until(due - sim.T0 + 3)
    assert [n for x, n in m.starts if x > t - sim.T0] == ["settle"]


def test_the_app_collectors_read_right_after_a_start_as_before(head):
    m = head({"ingest-nba"}, LONG)
    m.run_until(200)
    assert scheduler.JOBS["ingest-nba"]["next_start"] > m.clock[0] + 60
    t = reboot(m)
    assert scheduler.JOBS["ingest-nba"]["next_start"] < t + 20 and scheduler.JOBS["ingest-nba"]["last_ok_at"]


@pytest.mark.parametrize("crash", [False, True])
def test_a_cut_run_starts_again_and_keeps_its_place(head, crash):
    m = head({"results-public"}, LONG)
    scheduler.JOBS["results-public"]["next_start"] = sim.T0 - 3000.0
    m.run_until(100)
    assert table(m)["results-public"]["started"] == sim.T0
    reboot(m, crash)
    assert m.sch._starve_ns("results-public") == sim.T0 - 3000.0        # not one more hour of waiting
    assert scheduler.JOBS["results-public"]["restart_cuts"] == 1
    assert m.clock[0] < scheduler.JOBS["results-public"]["next_start"] < m.clock[0] + 60    # still one after the other
    m.run_until(300)
    reboot(m, crash)                                                    # cut again: ordinary order from now on
    assert m.sch._starve_ns("results-public") == scheduler.JOBS["results-public"]["next_start"] > m.clock[0]
    m.run_until(900)
    assert scheduler.JOBS["results-public"]["last_ok_at"] and "cuts" not in table(m)["results-public"]


def test_a_failed_run_is_tried_at_once_by_the_next_release(head):
    m = head({"settle"}, LONG, rc={"settle": 1})
    m.run_until(200)
    assert scheduler.JOBS["settle"]["next_start"] > m.clock[0] + 900                # the back-off
    t = reboot(m)
    assert scheduler.JOBS["settle"]["next_start"] < t + 60
    assert t - m.sch._starve_ns("settle") < 200


def test_boards_quotes_and_the_forecast(head):
    m = head({"ui-snapshots-nba", "soccer-quotes", "model-forward"}, LONG)
    scheduler.JOBS["model-forward"]["next_start"] = sim.T0 + 60
    scheduler.JOBS["ui-snapshots-nba"]["next_start"] = sim.T0 + 1e5
    m.run_until(50)
    m.sch.running["ui-snapshots-nba"] = (sim.FakeChild(m.clock, 5000), m.clock[0])
    m.run_until(400)
    m.sch.running.clear()
    m.boot()
    # the boards and quotes run at every start as before; a waiting forecast keeps the clock of its drain
    assert "next_carry" not in scheduler.JOBS["ui-snapshots-nba"] and "due" not in table(m).get("soccer-quotes", {})


BAD = ["", "{", "[]", "null", '{"jobs": 5}', '{"jobs": {"settle": 7}}', '{"jobs": {"settle": {"due": "soon"}}}',
       '{"jobs": {"settle": {"due": NaN, "ok": NaN}}}', '{"jobs": {"settle": {"due": true, "cuts": "x"}}}',
       '{"jobs": {"settle": {"due": 1e12, "ok": 1e12}}}', '{"jobs": {"settle": {"due": 5, "ok": -1}}}',
       '{"jobs": {"nobody": {"due": 5}}}']


@pytest.mark.parametrize("text", BAD)
def test_an_odd_file_means_a_start_as_before(head, text):
    m = head({"settle"}, LONG)
    m.runs.with_name(scheduler.TABLE_FILE).write_text(text, encoding="utf-8")
    m.boot()
    assert scheduler.JOBS["settle"]["next_start"] == m.clock[0] + 17 and m.sch._starve_ns("settle") == m.clock[0] + 17
    assert scheduler.JOBS["settle"]["last_ok_at"] is None
    m.run_until(60)
    assert m.starts and table(m)["settle"]["started"]                   # and the file is whole again


def test_a_full_disk_never_stops_the_jobs(head, monkeypatch):
    m = head({"settle"}, LONG)

    def full(*_a):
        raise OSError("No space left on device")
    monkeypatch.setattr(scheduler.os, "replace", full)
    m.run_until(1200)
    assert len(m.starts) >= 2


def test_ten_restarts_in_six_hours(tmp_path):
    """The night's own restarts. Off: every start repeats what just ran; on: the forecast, the results page, the ledger
    and the report reach a good end sooner, and no board waits longer."""
    kw = dict(hours=22000 / HOUR, work=ALONE, restarts=sim.NIGHT_1223_RESTARTS)
    rs = [[sim.night(scheduler, tmp_path / f"{i}{s}", seed=s, env=env, **kw) for s in (1118, 2)]
          for i, env in enumerate((OFF, {}))]
    gap = lambda i, job: sum(good_gap(r, job) for r in rs[i]) / len(rs[i])          # noqa: E731
    for job in ("model-forward", "results-public", "results-ledger", "model-report"):
        print(job, round(gap(0, job)), "->", round(gap(1, job)), "min")
    total = [sum(gap(i, j) for j in ("model-forward", "results-public", "results-ledger", "model-report")) for i in (0, 1)]
    assert total[1] < total[0]
    for i in (0, 1):
        print([r["board"] for r in rs[i]])
    ages = [sum(r["age"][lg][0] for r in rs[i] for lg in ("nba", "nfl")) for i in (0, 1)]
    assert ages[1] < ages[0]
    for r in rs[1]:
        assert r["reserved_ok"] and r["heavy_ok"] and len(r["boots"]) == 10
        for job in rs[0][0]["gap"]:
            assert r["starts"].get(job), job                            # nobody is left out


def test_a_wait_from_before_the_restart_is_reported(monkeypatch):
    from sports import service
    import time
    t = time.time()
    job = {"enabled": True, "every_s": 900, "timeout_s": 1500, "queued_since": t - 60, "starts": 0,
           "starve_carry": t - 4000, "last_ok_at": t - 100}
    o = {"flags": {}, "scheduler": {"uptime_s": 70, "jobs": {"settle": job}}, "feeds": {}, "rss_mb": 0, "rss_max_mb": 400,
         "service": {"requests": 0}, "db_pool": {}}
    found = [a for a in service.alerts(o) if a["code"] == "job_starved"]
    assert found and found[0]["detail"]["waiting_s"] >= 3999
    job["starts"] = 1
    assert not [a for a in service.alerts(o) if a["code"] == "job_starved"]


def test_cpu_numbers_never_break_a_tick():
    assert scheduler.cpu_s(-1) is None and isinstance(scheduler.cpu_state(), dict)
    assert "cpu" in scheduler.state()
    if sys.platform == "linux":
        assert scheduler.cpu_s(os.getpid()) > 0
