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
REF = "441ea939d93555efa9d45a468fba953a56d28034"                     # main before this change
OFF = {"SPORTS_SCHED_TABLE": "0", "SPORTS_SCHED_BOARD_TURN": "0"}
TURN = {"SPORTS_SCHED_BOARD_TURN": "1"}
# seconds per run when alone: sched_sim.night_work(REF, NIGHT_1223_RUN_S) - with them the replay shows the live run times
ALONE = json.loads((Path(__file__).parent / "fixtures" / "night_1223_alone_s.json").read_text(encoding="utf-8"))
HOUR = 3600.0


@pytest.fixture(autouse=True)
def own_stats(monkeypatch):
    monkeypatch.setattr(scheduler, "STATS", copy.deepcopy(scheduler.STATS))


def ref_module():
    git = lambda *a: subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True, check=True, encoding="utf-8").stdout  # noqa: E731
    try:
        try:
            src = git("show", f"{REF}:sports/scheduler.py")
        except subprocess.CalledProcessError:
            if os.environ.get("GITHUB_ACTIONS") != "true":
                raise
            git("fetch", "-q", "--depth=1", "origin", REF)         # GitHub's copy holds only the newest commit
            src = git("show", f"{REF}:sports/scheduler.py")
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
def test_the_replays_run_the_scheduler_as_shipped(monkeypatch):
    """prod_env (every older replay) and NIGHT_1223_ENV pin what a start of the service without any setting gives."""
    from sports import service
    env = {}
    service.apply_default_flags(env)
    for e in (sim.prod_env(), sim.prod_env(sim.NIGHT_1223_ENV)):
        assert scheduler.table_on(e) is scheduler.table_on(env) is True
        assert scheduler.board_turn_on(e) is scheduler.board_turn_on(env) is False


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
    """4 h of that night without and with the board turn, at that night's run times and at the shorter ones to come."""
    root, out = tmp_path_factory.mktemp("night"), {}
    short = {n: ALONE[n] * v / sim.NIGHT_1223_RUN_S[n] for n, v in sim.NIGHT_1223_SHORT.items()}
    for label, work in (("tonight", ALONE), ("short", short)):
        for seed in (1118, 2, 3):
            out[label, seed] = [sim.night(scheduler, root / f"{label}{seed}{i}", hours=4, seed=seed, work=work, env=env)
                                for i, env in enumerate((OFF, TURN))]
    return out


@pytest.mark.parametrize("label", ["tonight", "short"])
def test_with_the_board_turn_boards_come_round_sooner_and_everybody_keeps_a_turn(pairs, label):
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
    """The production table cut down to a few jobs, both switches on."""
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


def test_a_waiting_forecast_is_reported_but_does_not_stop_the_others_sooner(head):
    """Each restart used to hand the forecast its old drain clock: every other heavy start stopped soon after the boot, and
    after several restarts in a row the NFL reads and board paid for it (test_ten_restarts_in_six_hours)."""
    m = head({"model-forward", "ingest-nfl", "results-ledger"}, LONG)
    scheduler.JOBS["model-forward"]["next_start"] = sim.T0 - 5000.0
    m.sch.running["results-ledger"] = (sim.FakeChild(m.clock, 5000), m.clock[0])
    m.run_until(20)
    t = reboot(m, crash=True)
    st = scheduler.JOBS["model-forward"]
    assert st["starve_carry"] == sim.T0 - 5000.0 and "model-forward" not in m.sch._next_drain        # ops, not admission
    m.sch.running["results-ledger"] = (sim.FakeChild(m.clock, 5000), m.clock[0])
    m.run_until(t - sim.T0 + 120)
    assert st["queued_since"] and m.sch._draining(["model-forward"], m.clock[0]) is None
    assert m.sch._draining(["model-forward"], st["queued_since"] + m.sch.drain_s) == "model-forward"  # its own clock
    t = reboot(m, crash=True)
    assert scheduler.JOBS["model-forward"]["starve_carry"] == sim.T0 - 5000.0                          # over a second one too


def test_another_model_version_forecasts_right_after_the_start(head, monkeypatch):
    monkeypatch.setattr(scheduler, "_model_code", lambda: "one")
    m = head({"model-forward", "settle"}, dict(LONG, **{"model-forward": 200.0}))
    m.run_until(400)
    due = scheduler.JOBS["model-forward"]["next_start"]
    assert due > m.clock[0] + 600
    reboot(m)
    assert scheduler.JOBS["model-forward"]["next_start"] == pytest.approx(due, abs=.1)      # the same model: at its time
    monkeypatch.setattr(scheduler, "_model_code", lambda: "two")
    t = reboot(m)
    assert scheduler.JOBS["model-forward"]["next_start"] <= t + 30 and scheduler.JOBS["model-forward"]["model_changed"]
    assert scheduler.JOBS["settle"]["next_start"] > t + 300                                 # nobody else
    m.run_until(m.clock[0] - sim.T0 + 300)
    due = scheduler.JOBS["model-forward"]["next_start"]
    reboot(m)
    assert scheduler.JOBS["model-forward"]["next_start"] == pytest.approx(due, abs=.1)      # once


def test_the_model_code_is_what_forecasts_are_made_with():
    from sports import model
    import gradecore
    scheduler._model_code.cache_clear()
    one = scheduler._model_code()
    assert one and one == scheduler._model_code.__wrapped__()
    assert Path(scheduler.__file__).parent / "model" == Path(model.__file__).parent
    assert Path(scheduler.__file__).parents[1] / "gradecore" == Path(gradecore.__file__).parent


def test_the_short_hourly_reads_repeat_after_a_start_as_before(head):
    m = head(set(scheduler.TABLE_AGAIN), {"ingest-kalshi": 17.0, "grades-daily": 4.0})
    m.run_until(900)
    assert all(scheduler.JOBS[n]["last_ok_at"] and scheduler.JOBS[n]["next_start"] > m.clock[0] + 300 for n in scheduler.TABLE_AGAIN)
    t = reboot(m)
    assert all(scheduler.JOBS[n]["next_start"] < t + 60 and scheduler.JOBS[n]["last_ok_at"] for n in scheduler.TABLE_AGAIN)


@pytest.mark.parametrize("away", [90000.0, -4000.0])
def test_a_table_from_another_time_is_ignored(head, away):
    """The service was off for a day, an older version ran, or the clock went back: its last successes say nothing now."""
    m = head({"settle"}, LONG)
    m.run_until(200)
    m.sch.terminate_all(grace_s=0)
    m.clock[0] += away
    m.boot()
    assert scheduler.JOBS["settle"]["last_ok_at"] is None and scheduler.JOBS["settle"]["next_start"] == m.clock[0] + 17


def test_the_switch_off_removes_the_table(head, monkeypatch):
    m = head({"settle"}, LONG)
    m.run_until(200)
    f = m.runs.with_name(scheduler.TABLE_FILE)
    assert f.exists()
    monkeypatch.setenv("SPORTS_SCHED_TABLE", "0")
    monkeypatch.setattr(scheduler, "table_on", lambda env=None: False)
    m.boot()
    assert not f.exists() and scheduler.JOBS["settle"]["last_ok_at"] is None


def test_boards_quotes_and_the_forecast(head):
    m = head({"ui-snapshots-nba", "soccer-quotes", "model-forward"}, LONG)
    scheduler.JOBS["model-forward"]["next_start"] = sim.T0 + 60
    scheduler.JOBS["ui-snapshots-nba"]["next_start"] = sim.T0 + 1e5
    m.run_until(50)
    m.sch.running["ui-snapshots-nba"] = (sim.FakeChild(m.clock, 5000), m.clock[0])
    m.run_until(400)
    m.sch.running.clear()
    m.boot()
    # the boards and quotes run at every start as before
    assert "next_carry" not in scheduler.JOBS["ui-snapshots-nba"] and "due" not in table(m).get("soccer-quotes", {})


BAD = ["", "{", "[]", "null", '{"jobs": 5}', '{"jobs": {"settle": 7}}', '{"jobs": {"settle": {"due": "soon"}}}',
       '{"jobs": {"settle": {"due": NaN, "ok": NaN}}}', '{"jobs": {"settle": {"due": true, "cuts": "x"}}}',
       '{"jobs": {"settle": {"due": 1e12, "ok": 1e12}}}', '{"jobs": {"settle": {"due": 5, "ok": -1}}}',
       '{"jobs": {"nobody": {"due": 5}}}']


@pytest.mark.parametrize("text", BAD)
def test_an_odd_file_means_a_start_as_before(head, text):
    m = head({"settle"}, LONG)
    text = text.replace('{"jobs"', f'{{"at": {m.clock[0] - 60}, "jobs"')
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
    """The night's own restarts at that night's run times. Off: every start repeats what just ran; on: the forecast, the
    results page, the ledger and the report together reach a good end sooner, and no board or app read waits longer - also
    not NFL's (review of Dec 23: with the forecast's kept drain clock its board was 20.4 -> 22.6 min old and its longest gap
    between two reads 30 -> 44 min)."""
    kw = dict(hours=22000 / HOUR, work=ALONE, restarts=sim.NIGHT_1223_RESTARTS)
    rs = [[sim.night(scheduler, tmp_path / f"{i}{s}", seed=s, env=env, **kw) for s in (1118, 2, 30, 31)]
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
    for lg in ("nba", "nfl"):
        old, new = (sum(r["board"][lg][0] for r in rs[i]) / len(rs[i]) for i in (0, 1))
        print(lg, "app lines", round(old, 1), "->", round(new, 1), "read gap", round(gap(0, f"ingest-{lg}")), "->",
              round(gap(1, f"ingest-{lg}")), "min")
        assert new <= old + .8 and gap(1, f"ingest-{lg}") <= gap(0, f"ingest-{lg}") + 4
    for r in rs[1]:
        assert r["reserved_ok"] and r["heavy_ok"] and len(r["boots"]) == 10
        for job in rs[0][0]["gap"]:
            assert r["starts"].get(job), job                            # nobody is left out


@pytest.mark.parametrize("crash", [False, True])
def test_a_restart_every_half_hour(tmp_path, crash):
    """Deploy after deploy for 8 h (the projected run times, every kept file lost each time): nobody is left out, and the
    hourly Kalshi read stays inside the 2 h of its alert (kalshi_props_stale)."""
    work = {n: ALONE[n] * v / sim.NIGHT_1223_RUN_S[n] for n, v in sim.NIGHT_1223_JOINED.items()}
    full = {n: (ALONE[n] * v / sim.NIGHT_1223_RUN_S[n], e) for n, (v, e) in sim.NIGHT_1223_FULL.items()}
    r = sim.night(scheduler, tmp_path, hours=8, seed=2, work=work, full=full, again=True, deploy=True, crash=crash,
                  restarts=tuple(range(1800, 28800, 1800)))
    print({j: round(good_gap(r, j)) for j in sorted(r["gap"])}, r["board"])
    assert good_gap(r, "ingest-kalshi") < 105 and good_gap(r, "grades-daily") < 90
    for job, limit in (("model-forward", 120), ("settle", 100), ("settle-post", 120), ("results-public", 150), ("sheets", 120)):
        assert good_gap(r, job) < limit, job
    late = [j for j in r["gap"] if not any(c == 0 for _, c in r["ends"].get(j, []))]
    assert not late and r["reserved_ok"] and r["heavy_ok"] and r["locks_ok"]


def ops(jobs, uptime=5000, **kw):
    return {"flags": {}, "scheduler": {"uptime_s": uptime, "jobs": jobs}, "feeds": {}, "rss_mb": 0, "rss_max_mb": 400,
            "service": {"requests": 0}, "db_pool": {}, **kw}


def late(o):
    from sports import service
    return [(a["code"], a["detail"]["job"]) for a in service.alerts(o) if a["code"] in ("grading_job_stale", "job_starved")]


def test_sheets_pages_when_something_is_wrong_and_not_every_day(monkeypatch):
    """Every 5 min on paper; about 40 min between good runs on the one CPU is its normal turn."""
    import time
    t = time.time()
    job = lambda s, **kw: {"sheets": dict({"enabled": True, "every_s": 300, "timeout_s": 900, "starts": 3,           # noqa: E731
                                           "last_ok_at": t - s, "queued_since": t - s}, **kw)}
    assert late(ops(job(45 * 60))) == []
    assert late(ops(job(61 * 60))) == [("grading_job_stale", "sheets"), ("job_starved", "sheets")]
    monkeypatch.setenv("SPORTS_ALERT_SHEETS_STALE_S", "7200")
    assert late(ops(job(61 * 60))) == []
    monkeypatch.setenv("SPORTS_ALERT_SHEETS_STALE_S", "soon")
    assert late(ops(job(61 * 60)))
    other = {"history": job(45 * 60)["sheets"]}
    assert late(ops(other)) == [("grading_job_stale", "history"), ("job_starved", "history")]                       # as before


def test_a_resting_slips_pool_does_not_page():
    import time
    t = time.time()
    job = {"prebuilt": {"enabled": True, "every_s": 600, "timeout_s": 600, "starts": 1, "last_ok_at": t - 9000,
                        "queued_since": t - 9000}}
    both = [("grading_job_stale", "prebuilt"), ("job_starved", "prebuilt")]
    rest = lambda **kw: {"snapshots": {}, "idle": {"slips_pool": dict({"why": "no page reads it", "research": False}, **kw)}}  # noqa: E731
    assert late(ops(job, prebuilt=rest())) == []
    assert late(ops(job, prebuilt=rest(research=True))) == both             # this run also makes the research pages
    assert late(ops(job, prebuilt={"snapshots": {"slips_pool": {"age_s": 1, "max_age_s": 1200}}})) == both
    assert late(ops(job)) == late(ops(job, prebuilt={"error": "OSError"})) == both
    from sports import service
    job["prebuilt"]["failures_in_a_row"] = 3
    assert "job_failing" in [a["code"] for a in service.alerts(ops(job, prebuilt=rest()))]


def test_a_known_old_success_pages_only_when_the_job_had_its_chance():
    """After an hour without the service every job is late; before the first one could run that says nothing."""
    import time
    t = time.time()
    job = lambda **kw: {"settle": dict({"enabled": True, "every_s": 900, "timeout_s": 1500, "starts": 0,            # noqa: E731
                                        "last_ok_at": t - 6000, "queued_since": None}, **kw)}
    page = [("grading_job_stale", "settle")]
    assert late(ops(job(), uptime=60)) == [] and late(ops(job(), uptime=901)) == page
    assert late(ops(job(starts=1), uptime=60)) == page and late(ops(job(last_ok_at=None), uptime=6000)) == page


def test_kept_offers_that_differ_from_the_store_are_reported(monkeypatch):
    from sports import config, service
    from sports.model import fwd
    run = lambda n: {"slate_read": {"kept": 1, "full": 1, "checked": 1, "mismatch": n}, "forecast_at": "2026-12-23T10:00:00Z"}  # noqa: E731
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    iso = lambda d: (now - d).strftime("%Y-%m-%dT%H:%M:%SZ")                                                        # noqa: E731
    jobs = {"model-forward": {"enabled": True, "every_s": 1800}}
    found = lambda: [a["detail"] for a in service.forward_alerts({"forward_leagues": fwd.league_stamps()}, jobs)    # noqa: E731
                     if a["code"] == "forward_slate_mismatch"]
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    fwd._stamp_league("nba", run(0), None, iso(timedelta(hours=2)))
    assert found() == []
    fwd._stamp_league("nba", run(7), None, iso(timedelta(hours=1)))
    fwd._stamp_league("nba", run(0), None, iso(timedelta(0)))               # the next run is clean: still said, for a day
    assert found()[0]["offers"] == 7 and found()[0]["league"] == "nba"
    fwd._stamp_league("nba", run(7), None, iso(timedelta(hours=25)))
    assert found() == []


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
