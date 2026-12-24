"""hist-starve-1211 (SPORTS_SCHED_STARVE_CARRY, default ON; "0" = the scheduler exactly as before).

Live 2026-12-11 11:35-12:41Z (sports admin/ops): the NBA / NFL `history` job (heavy, prio 6, every 900 s, recent runs
49-58 s) was queued from 11:35:15Z with 0 starts at 12:41Z - deferred held 6,473 / excl_hold 2,351 / drain 1,270 /
exclusive_running 1,132 / heavy_slot 994 / lock 356 ticks. archive-verify ran 1,732 s, model-forward twice. The process
lived 68 min (restart 11:34:51 -> 12:43:30Z); the 1-h starve rule (the only way a non-urgent heavy job gets a slot on
this load) counted from next_start, which every restart resets to boot + a few seconds.

The replay below drives the PRODUCTION table (sched_sim.prod_env + LIVE_1211_ENV + new-sports-import, both leagues on
game-day cadence as live: NBA collector every 300 s, NFL 600 s) with today's longest recent run per job (ops
2026-12-11 12:43Z, scheduler.jobs.*.recent_ran_s) and restarts: each one stops every child (terminate_all), waits 30 s
and boots a new Scheduler on the same DATA_DIR files - as a deploy does.

Run times after PR211 (claude/int-1211b 45df96bf: results-ledger incremental inside --budget-s 1000, archive-verify
--fresh-for-s 86400), two tables:
  WARM - archive-verify finds every file verified < 24 h ago (10 s: manifest read only) and the ledger reads only the
         changed events (120 s - assumed; not yet measured live);
  COLD - worst case: archive-verify the full 1,732 s at every boot, the ledger its first full checkpoint build at every
         run (1,200 s = the 1,000 s budget + assembly, under its 1,500 s timeout).
On 45df96bf (REF, no carry), COLD: deploys every 30-45 min -> history 0 starts in 4 h; the incident's one deploy at 68
min -> first start 147-157 min after it first fell due. With the carry a queued wait survives the deploy."""
import copy
import importlib.util
import json
import math
import random
import subprocess
import sys
from pathlib import Path

import pytest

from sports import scheduler
from sports.tests import sched_sim as sim

ROOT = Path(__file__).resolve().parents[2]
REF = "45df96bf"                      # claude/int-1211b (PR211 final table: main 2c91f192 + ledger-incr + fresh-for-s)
SEEDS = (1118, 2, 3)
# ops 2026-12-11 12:43Z (2c91f192 boot, recent_ran_s persisted in scheduler_runs.json): the LONGEST recent run per job.
# results-ledger 1,500 s = killed at its timeout (modelled 0.5 s past it); lights: earlier tables (ops had none at boot).
LIVE_1211B_RUN_S = dict(sim.LIVE_1211_RUN_S, **{
    "prebuilt": 450.6, "ui-snapshots-nba": 31.0, "ui-snapshots-nfl": 144.0, "sheets": 190.3, "results-public": 522.5,
    "mapping-audit": 63.3, "ingest-nba": 136.4, "ingest-nfl": 142.5, "books": 60.0, "ingest-kalshi": 90.1,
    "settle": 351.3, "settle-post": 112.7, "results-ledger": 1500.5, "player-context": 46.6, "grades-daily": 650.7,
    "model-forward": 381.2, "model-report": 141.6, "history": 58.2, "archive": 77.4, "archive-verify": 1732.1,
    "new-sports-import": 10.0})
# PR211 (45df96bf): the two jobs it changes, re-modelled (module docstring)
WARM_RUN_S = dict(LIVE_1211B_RUN_S, **{"archive-verify": 10.0, "results-ledger": 120.0})
COLD_RUN_S = dict(LIVE_1211B_RUN_S, **{"archive-verify": 1732.1, "results-ledger": 1200.0})
TABLES = {"warm": WARM_RUN_S, "cold": COLD_RUN_S}
LIVE_1211B_ENV = dict(sim.LIVE_1211_ENV, SCOUT_NEW_SPORTS_IMPORT="1")
LIVE_1211B_CADENCE = {"gameday:nba": 300.0, "gameday:nfl": 600.0}
MEMBER = ("ui-snapshots-nba", "ui-snapshots-nfl", "ingest-nba", "ingest-nfl", "settle", "model-forward")


@pytest.fixture(autouse=True)
def isolated_scheduler_stats(monkeypatch):
    """Fake children must not leave process-lifetime telemetry in later real-child tests.

    The production scheduler intentionally retains its peaks across Scheduler instances.
    In particular, the unwritable-directory test starts a 360 MB fake history job;
    without isolation a later 200 MB scheduler test reads that unrelated peak.
    Keep nested timeout records isolated too, and restore the original object on teardown.
    """
    monkeypatch.setattr(scheduler, "STATS", copy.deepcopy(scheduler.STATS))


# ------------------------------------------------------------------------------------------------ restart replay
def _old_scheduler():
    try:
        src = subprocess.run(["git", "show", f"{REF}:sports/scheduler.py"], cwd=ROOT, capture_output=True,
                             text=True, check=True, encoding="utf-8").stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip(f"git history with {REF} not available")
    name = f"sports._scheduler_{REF}"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_loader(name, loader=None)
    mod = importlib.util.module_from_spec(spec)
    mod.__package__ = "sports"
    sys.modules[name] = mod
    exec(compile(src, f"scheduler_{REF}.py", "exec"), mod.__dict__)
    return mod


def replay(mod, mp, tmp, hours=4.0, restarts=(), seed=1118, carry="1", gap_s=30.0, tick_s=1.0, run_s=None):
    """The production table over `hours` with a deploy at each time in `restarts` (seconds since T0). The run-times file
    starts warm (each job's modelled run time), as in production. -> starts {job: [s since T0]}, boots, ok flags.
    run_s: the run-time table (default COLD_RUN_S)."""
    run_s = run_s or COLD_RUN_S
    mp.setenv("SPORTS_SCHED_STARVE_CARRY", carry)
    mp.setenv("SPORTS_SCHED_LAUNCH_1210", "1")
    mp.setenv("SPORTS_COLLECTOR_LANE", "1")
    mp.setenv("SPORTS_SCHED_YIELD_AGING", "1")
    for k in ("SPORTS_JOB_YIELD_MAX_S", "SPORTS_JOB_EXCL_DRAIN_S", "SPORTS_JOB_STARVE_S",
              "SPORTS_JOB_UI_SNAPSHOTS_NBA_TIMEOUT_S"):
        mp.delenv(k, raising=False)
    mp.setattr(mod, "_service_draining", lambda: False)
    mp.setattr(mod, "LANE_RANDOM", random.Random(seed))
    tmp.mkdir(parents=True, exist_ok=True)
    runs = tmp / "scheduler_runs.json"
    runs.write_text(json.dumps({n: [float(v)] for n, v in run_s.items()}), encoding="utf-8")
    (tmp / "scheduler_due.json").unlink(missing_ok=True)
    clock = [sim.T0]
    starts = {}
    box = {}
    reserved_ok = heavy_ok = True
    # carry="0" = the scheduler before this file: without the table of turns-1223 too
    env = dict(LIVE_1211B_ENV, **({"SPORTS_SCHED_TABLE": "0"} if carry == "0" else {}))
    with sim._Patched(mod, sim.prod_env(env), seed, LIVE_1211B_CADENCE):
        def spawn(spec):
            name = next(n for n, s in box["J"].items() if s is spec)
            return sim.FakeChild(clock, run_s.get(name, 30), 0)
        mod.spawn = spawn

        def boot():
            mod.JOBS.clear()
            box["J"] = mod.default_jobs()
            return mod.Scheduler(jobs=box["J"], now=lambda: clock[0], tick_s=tick_s, runs_path=runs)
        sch = boot()
        pending = sorted(restarts)
        boots = [0.0]
        end = sim.T0 + hours * 3600
        while clock[0] < end:
            if pending and clock[0] - sim.T0 >= pending[0]:
                pending.pop(0)
                sch.terminate_all(grace_s=0)
                clock[0] += gap_s
                sch = boot()
                boots.append(clock[0] - sim.T0)
            before = set(sch.running)
            sch.tick()
            for n in set(sch.running) - before:
                starts.setdefault(n, []).append(clock[0] - sim.T0)
            reserved_ok &= sch.reserved() <= sch.budget
            heavy_ok &= sum(1 for n in sch.running if box["J"][n]["cls"] == mod.HEAVY
                            and not box["J"][n].get("slotless")) <= sch.max_heavy
            clock[0] += tick_s
        jobs = {k: dict(v) for k, v in mod.JOBS.items()}
    return {"starts": starts, "boots": boots, "end": hours * 3600, "reserved_ok": reserved_ok, "heavy_ok": heavy_ok,
            "jobs": jobs}


def _every(minutes, hours=4.0):
    s = minutes * 60
    return [s * k for k in range(1, int(hours * 3600 // s) + 1)]


def _first_min(r, n, since=0.0):
    s = [x for x in r["starts"].get(n, []) if x >= since]
    return s[0] / 60 if s else math.inf


def _gap_min(r, n):
    pts = r["starts"].get(n, []) + [r["end"]]
    return max(b - a for a, b in zip([0.0] + pts[:-1], pts)) / 60


@pytest.fixture(scope="module")
def mp():
    m = pytest.MonkeyPatch()
    yield m
    m.undo()


@pytest.fixture(scope="module")
def tmpdir_mod(tmp_path_factory):
    return tmp_path_factory.mktemp("hist_starve")


def _deploy_runs(mod, mp, tmp, label, tables):
    out = {}
    for tab in tables:
        for every in (30, 40, 45):
            for s in SEEDS:
                r = out[(tab, every, s)] = replay(mod, mp, tmp / f"{label}_{tab}{every}_{s}", restarts=_every(every),
                                                  seed=s, run_s=TABLES[tab])
                print(f"\n{label} {tab} {every} {s}: history {[round(x / 60, 1) for x in r['starts'].get('history', [])]}"
                      " | " + " ".join(f"{n} {_gap_min(r, n):.1f}" for n in MEMBER))
    return out


@pytest.fixture(scope="module")
def deploys(mp, tmpdir_mod):
    """This head (carry on): deploys every 30 / 40 / 45 min, 4 h, three seeds, warm and cold. Never needs REF."""
    return _deploy_runs(scheduler, mp, tmpdir_mod, "on", TABLES)


@pytest.fixture(scope="module")
def ref_deploys(mp, tmpdir_mod):
    """The same on REF, cold table (skipped without that git history)."""
    return _deploy_runs(_old_scheduler(), mp, tmpdir_mod, "ref", ("cold",))


# ---------------------------------------------------------------------------------------------- the stall itself
def test_ref_reproduces_the_stall_with_deploys_every_30_to_45_min(ref_deploys):
    """Cold table. (Warm, REF starts history in some runs - first start 37-44 min - but still 0 at 30-min deploys.)"""
    for every in (30, 40, 45):
        for s in SEEDS:
            r = ref_deploys[("cold", every, s)]
            assert r["starts"].get("history", []) == [], (every, s, r["starts"].get("history"))


@pytest.mark.parametrize("tab", TABLES)
def test_history_starts_within_the_bound_across_deploys(deploys, tab):
    """FAILS without the carry (2c91f192 / REF: 0 starts). The bound: the 1-h starve rule + its turn among the urgent jobs, plus the boot
    (measured, both tables: first start 37-98 min, 2-4 starts, longest gap 60-105 min). turns-1223: the table keeps the other
    jobs' waits as well, so history is no longer alone in having one: first start up to 105.7 min (one seed), bound 105 -> 110."""
    for every in (30, 40, 45):
        for s in SEEDS:
            r = deploys[(tab, every, s)]
            assert _first_min(r, "history") <= 110, (tab, every, s, r["starts"].get("history"))
            assert len(r["starts"]["history"]) >= 2, (tab, every, s, r["starts"]["history"])
            assert _gap_min(r, "history") <= 115, (tab, every, s, _gap_min(r, "history"))


@pytest.mark.parametrize("tab", TABLES)
def test_member_facing_jobs_and_memory_hold_across_deploys(deploys, tab):
    """The jobs the carry lets run again take turns that went to the member-facing jobs on REF. Measured (both tables,
    30-45 min deploys): settle <= 75 min longest gap (REF 30-46), model-forward <= 65 (REF 30-46), board builds <= 35
    (REF <= 23), collectors <= 36 (REF <= 25). Bounds: the sched-launch-1210 pins (collectors <= 50, settle <= 120),
    board builds <= 40, model-forward <= 90; memory never over the child budget, never more than two heavy slots.
    turns-1223: model-forward <= 105 (100.7 on one seed with a deploy every 30 min for 4 h). It no longer runs again right after
    a deploy it ran just before, and its drain counts from the boot: kept over the boot, or kept until both app reads and
    both boards were done once, it made the boards and the NFL reads later (test_sched_turns_1223)."""
    for every in (30, 40, 45):
        for s in SEEDS:
            r = deploys[(tab, every, s)]
            assert r["reserved_ok"] and r["heavy_ok"], (tab, every, s)
            for n, g in (("ui-snapshots-nba", 40), ("ui-snapshots-nfl", 40), ("ingest-nba", 50), ("ingest-nfl", 50),
                         ("settle", 120), ("model-forward", 105)):
                assert _gap_min(r, n) <= g, (tab, every, s, n, _gap_min(r, n))


INCIDENT_S = 68 * 60                  # the process lived 68 min (11:34:51 -> 12:43:30Z)


def test_the_incidents_single_deploy(mp, tmpdir_mod):
    """FAILS without the carry. Cold table, one deploy at 68 min: the starve rule would have matured at ~60 min and the deploy
    cuts its turn. With the carry the new process starts history within ~10 min of the boot (measured 76.5-78 min after
    it first fell due). (Warm, the first process wins a turn at 37-44 min, REF and head alike.)"""
    for s in SEEDS:
        on = replay(scheduler, mp, tmpdir_mod / f"inc_on_{s}", hours=3.0, restarts=[INCIDENT_S], seed=s)
        print(f"\nincident seed {s}: on {[round(x / 60, 1) for x in on['starts'].get('history', [])]}")
        assert _first_min(on, "history") <= 85, (s, on["starts"].get("history"))


def test_the_incidents_single_deploy_on_ref(mp, tmpdir_mod):
    """REF on the same replay: the next process waits a fresh hour - first start 147-157 min. A worst case on the
    modelled table: live, the process after 12:43:30Z started history at uptime ~700 s (~12:55Z), ~80 min after it
    first queued, through a turn the replay does not give it."""
    old = _old_scheduler()
    for s in SEEDS:
        ref = replay(old, mp, tmpdir_mod / f"inc_ref_{s}", hours=3.0, restarts=[INCIDENT_S], seed=s)
        assert _first_min(ref, "history") >= 120, (s, ref["starts"].get("history"))


# ------------------------------------------------------------------------------------- unchanged where it should be
def _no_sweep_1212(monkeypatch):
    """These pins compare the carry with REF's rules: sched-sweep-1212's own changes (lock hand-off, next-start carry;
    pinned in test_sched_sweep_1212) are off here, as later flags are in the older pins (test_sports_stall_1108)."""
    monkeypatch.setenv("SPORTS_SCHED_CATCHUP_1222", "0")  # compare the original policy
    monkeypatch.setenv("SPORTS_SCHED_LOCK_HANDOFF", "0")
    monkeypatch.setenv("SPORTS_SCHED_NEXT_CARRY", "0")


@pytest.mark.parametrize("restarts", ([], _every(40, 3.0)))
def test_flag_off_starts_are_identical_to_ref(mp, tmpdir_mod, restarts, monkeypatch):
    _no_sweep_1212(monkeypatch)
    old = _old_scheduler()
    a = replay(old, mp, tmpdir_mod / f"off_ref_{len(restarts)}", hours=3.0, restarts=restarts, carry="0")
    b = replay(scheduler, mp, tmpdir_mod / f"off_head_{len(restarts)}", hours=3.0, restarts=restarts, carry="0")
    assert a["starts"] == b["starts"]
    assert not (tmpdir_mod / f"off_head_{len(restarts)}" / "scheduler_due.json").exists()


def test_flag_on_is_identical_to_ref_inside_one_process(mp, tmpdir_mod, monkeypatch):
    """No restart: the carry is never read, so admission is byte-identical (the file is still written)."""
    _no_sweep_1212(monkeypatch)
    old = _old_scheduler()
    a = replay(old, mp, tmpdir_mod / "one_ref", hours=3.0, seed=2)
    b = replay(scheduler, mp, tmpdir_mod / "one_head", hours=3.0, seed=2)
    assert a["starts"] == b["starts"]
    assert (tmpdir_mod / "one_head" / "scheduler_due.json").exists()


# ---------------------------------------------------------------------------------------------- the rule, unit tests
class _P:
    n = 0

    def __init__(self):
        _P.n += 1
        self.pid, self.rc = 70000 + _P.n, None

    def poll(self):
        return self.rc

    def terminate(self):
        self.rc = -15

    def wait(self, *_a):
        return self.rc

    def kill(self):
        self.rc = -9


T = 1_796_990_000.0


def _j(cls, cap, prio, every=900, **kw):
    return dict(argv=["x"], every_s=every, timeout_s=10_000, flag="SPORTS_API", cap_mb=cap, cls=cls, prio=prio, **kw)


JOBS = {"history": _j("heavy", 360, 6, locks=("canonical",)),
        "board": _j("heavy", 540, 2, every=60, urgent_after_s=300, locks=("snap",)),
        "fwd": _j("exclusive", 850, 5, every=1800),
        "light": _j("light", 60, 2, every=60)}


def _boot(monkeypatch, tmp_path, now, carry="1", jobs=None):
    monkeypatch.setenv("SPORTS_SCHED_STARVE_CARRY", carry)
    monkeypatch.setenv("SPORTS_API", "1")
    monkeypatch.delenv("SPORTS_JOB_STARVE_S", raising=False)
    monkeypatch.setenv("SPORTS_SCHED_TABLE", "0")      # this file is about the older scheduler_due.json alone
    monkeypatch.setattr(scheduler, "JOBS", {})
    monkeypatch.setattr(scheduler, "rss_mb", lambda pid: 1.0)
    monkeypatch.setattr(scheduler, "spawn", lambda spec: _P())
    clock = [now]
    sch = scheduler.Scheduler(jobs=jobs or JOBS, budget=1200, now=lambda: clock[0], max_heavy_n=2,
                              runs_path=tmp_path / "scheduler_runs.json")
    return sch, clock


def _due_file(tmp_path):
    return tmp_path / "scheduler_due.json"


def _wait(monkeypatch, tmp_path, overdue):
    """A first process where history (and fwd) have been due `overdue` s and cannot start (a board holds... nothing:
    we simply never tick them) - the shutdown save writes the anchors."""
    sch, clock = _boot(monkeypatch, tmp_path, T)
    for n in ("history", "fwd"):
        scheduler.JOBS[n]["next_start"] = T - overdue
    sch.terminate_all(grace_s=0)
    return sch


def test_a_starved_wait_survives_a_restart(monkeypatch, tmp_path):
    _wait(monkeypatch, tmp_path, 3000)
    saved = json.loads(_due_file(tmp_path).read_text(encoding="utf-8"))
    assert saved == {"history": T - 3000}                    # the exclusive job keeps its own (drain) clock
    sch, clock = _boot(monkeypatch, tmp_path, T + 30)        # boot: next_start = boot + 5 + 3 x prio
    assert scheduler.JOBS["history"]["next_start"] > clock[0]
    assert scheduler.JOBS["history"]["starve_carry"] == T - 3000
    assert sch._urgency("history", clock[0]) is None         # 3,030 s < 3,600
    clock[0] = T + 700
    assert sch._urgency("history", clock[0]) == "starved"    # 3,700 s since the anchor, ~670 s since the boot
    assert "fwd" not in sch._carry
    # its place among the urgent jobs counts from the anchor too: urgent, ahead of every job that is not
    due = sch.due()
    assert "history" in sch._due_urgent and due.index("history") < due.index("light") < due.index("fwd")


def test_without_the_carry_the_restart_resets_the_wait(monkeypatch, tmp_path):
    _wait(monkeypatch, tmp_path, 3000)
    sch, clock = _boot(monkeypatch, tmp_path, T + 700, carry="0")
    assert sch.due_path is None and sch._carry == {}
    assert sch._urgency("history", clock[0]) is None


def test_flag_off_writes_nothing(monkeypatch, tmp_path):
    sch, clock = _boot(monkeypatch, tmp_path, T, carry="0")
    scheduler.JOBS["history"]["next_start"] = T - 5000
    sch.tick()
    sch.terminate_all(grace_s=0)
    assert not _due_file(tmp_path).exists()


@pytest.mark.parametrize("content", [
    None,                                                    # missing
    "{not json",                                             # corrupt
    "[1, 2]",                                                # not an object
    json.dumps({"history": "x"}), json.dumps({"history": True}), json.dumps({"history": None}),
    '{"history": NaN}',
    '{"history": Infinity}',
    json.dumps({"history": T + 3600}),                       # in the future
    json.dumps({"history": T - 86400 - 1}),                # stale (CARRY_MAX_AGE_S, pinned below)
    json.dumps({"fwd": T - 5000, "light-gone": T - 5000}),   # exclusive / unknown jobs
])
def test_a_missing_corrupt_or_bad_file_falls_back_to_the_boot_clock(monkeypatch, tmp_path, content):
    if content is not None:
        _due_file(tmp_path).write_text(content, encoding="utf-8")
    sch, clock = _boot(monkeypatch, tmp_path, T)
    assert sch._carry == {}
    assert "starve_carry" not in scheduler.JOBS["history"]
    assert sch._starve_ns("history") == scheduler.JOBS["history"]["next_start"]
    clock[0] += 60
    sch.tick()                                               # never raises; the scheduler runs on
    assert sch.running


def test_a_future_anchor_is_ignored_but_a_valid_one_beside_it_is_kept(monkeypatch, tmp_path):
    jobs = dict(JOBS, other=_j("heavy", 100, 6, locks=("o",)))
    _due_file(tmp_path).write_text(json.dumps({"history": T + 10, "other": T - 4000}), encoding="utf-8")
    sch, clock = _boot(monkeypatch, tmp_path, T, jobs=jobs)
    assert sch._carry == {"other": T - 4000}


def test_a_disabled_job_is_not_carried(monkeypatch, tmp_path):
    jobs = dict(JOBS, off=_j("heavy", 100, 6, locks=("o",)))
    jobs["off"]["flag"] = "SPORTS_SOMETHING_OFF"
    monkeypatch.delenv("SPORTS_SOMETHING_OFF", raising=False)
    _due_file(tmp_path).write_text(json.dumps({"off": T - 4000}), encoding="utf-8")
    sch, clock = _boot(monkeypatch, tmp_path, T, jobs=jobs)
    assert sch._carry == {}


def test_the_carried_wait_ends_at_the_jobs_first_start(monkeypatch, tmp_path):
    _due_file(tmp_path).write_text(json.dumps({"history": T - 4000}), encoding="utf-8")
    sch, clock = _boot(monkeypatch, tmp_path, T)
    for n in ("board", "fwd", "light"):
        scheduler.JOBS[n]["next_start"] = T + 10_000          # only history is due
    clock[0] = T + 60
    sch.tick()
    assert "history" in sch.running and sch._carry == {}
    clock[0] += 58
    sch.running["history"][0].rc = 0
    sch.tick()                                               # a real exit: next_start + 900 s, no anchor left
    assert "history" not in sch.running
    clock[0] += 60
    sch.tick()
    assert json.loads(_due_file(tmp_path).read_text(encoding="utf-8")) == {}
    sch.terminate_all(grace_s=0)
    sch2, clock2 = _boot(monkeypatch, tmp_path, clock[0] + 30)
    assert sch2._carry == {}


def test_a_run_cut_by_the_restart_ends_the_carried_wait(monkeypatch, tmp_path):
    """Chosen on the replay (scheduler.py hist-starve-1211 "NOT shipped" (1)): a job that started is not carried, even
    when the deploy stops it mid-run. Carrying it made every long starved job (results-ledger, archive-verify,
    grades-daily) take the slots first at each boot and be cut again, and settle / model-forward waited 2+ h."""
    _due_file(tmp_path).write_text(json.dumps({"history": T - 4000}), encoding="utf-8")
    sch, clock = _boot(monkeypatch, tmp_path, T)
    for n in ("board", "fwd", "light"):
        scheduler.JOBS[n]["next_start"] = T + 10_000
    clock[0] = T + 60
    sch.tick()
    assert "history" in sch.running
    clock[0] += 20
    out = sch.terminate_all(grace_s=0)
    assert out["history"].startswith("stopped")
    assert json.loads(_due_file(tmp_path).read_text(encoding="utf-8")) == {}
    sch2, clock2 = _boot(monkeypatch, tmp_path, clock[0] + 30)
    assert sch2._carry == {} and sch2._urgency("history", clock2[0] + 600) is None


def test_short_waits_are_not_written_and_saves_are_throttled(monkeypatch, tmp_path):
    jobs = dict(JOBS, block=_j("heavy", 360, 1, every=10_000, locks=("canonical",)))
    sch, clock = _boot(monkeypatch, tmp_path, T, jobs=jobs)
    for n in ("board", "fwd", "light", "block"):
        scheduler.JOBS[n]["next_start"] = T + 10_000
    sch.running["block"] = (_P(), T)                         # holds canonical: history can only wait
    scheduler.JOBS["history"]["next_start"] = T - (scheduler.CARRY_MIN_S - 5)
    sch.tick()
    assert json.loads(_due_file(tmp_path).read_text(encoding="utf-8")) == {}     # under CARRY_MIN_S: not written
    clock[0] += 10
    sch.tick()                                               # crossed CARRY_MIN_S, < CARRY_SAVE_S after the last write
    assert json.loads(_due_file(tmp_path).read_text(encoding="utf-8")) == {}
    assert "history" not in sch.running
    clock[0] += scheduler.CARRY_SAVE_S
    sch.tick()
    want = T - (scheduler.CARRY_MIN_S - 5)
    assert json.loads(_due_file(tmp_path).read_text(encoding="utf-8")) == {"history": want}
    sch.terminate_all(grace_s=0)                             # a running job is never written
    assert json.loads(_due_file(tmp_path).read_text(encoding="utf-8")) == {"history": want}


def test_an_unwritable_directory_never_stops_the_scheduler(monkeypatch, tmp_path):
    monkeypatch.setenv("SPORTS_SCHED_STARVE_CARRY", "1")
    monkeypatch.setenv("SPORTS_API", "1")
    monkeypatch.setattr(scheduler, "JOBS", {})
    monkeypatch.setattr(scheduler, "spawn", lambda spec: _P())
    monkeypatch.setattr(scheduler, "rss_mb", lambda pid: 1.0)
    clock = [T]
    sch = scheduler.Scheduler(jobs=JOBS, budget=1200, now=lambda: clock[0], max_heavy_n=2,
                              runs_path=tmp_path / "missing" / "scheduler_runs.json")
    scheduler.JOBS["history"]["next_start"] = T - 5000
    sch.tick()
    sch.terminate_all(grace_s=0)
    assert not (tmp_path / "missing").exists()


def test_the_flag_defaults_on():
    assert scheduler.CARRY_MAX_AGE_S == 86400                # the stale case above
    assert scheduler.starve_carry_on({}) is True
    assert scheduler.starve_carry_on({"SPORTS_SCHED_STARVE_CARRY": "0"}) is False
    assert scheduler.starve_carry_on({"SPORTS_SCHED_STARVE_CARRY": "off"}) is False
