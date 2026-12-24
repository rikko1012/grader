"""sched-sweep-1212: the scheduler half of the 2026-12-12 production bug sweep (sports/scheduler.py "sched-sweep-1212").

Live (sports admin/ops 15:35-15:46Z on f08a9ae3, boot 15:29:08Z): for ~640 s after the boot every heavy job sat 'held'
behind settle, which was starved (its wait carried over the restart) but could not start - the NBA / NFL collectors ran
back to back on the "canonical" lock (settle deferred lock 1,460 then budget 582 ticks; first start at uptime ~553 s).
model-forward had run 15:18-15:23Z but was due again 8 s after boot; its exclusive drain then stopped every other heavy
start ('drain' +1,177 ticks). 17 min after boot prebuilt, history, results-ledger, Kalshi, sheets, results-public,
mapping-audit, archive, archive-verify, player-context, model-report and grades-daily had 0 starts.

The replay drives the PRODUCTION table as live (sched_sim.prod_env + the live Render caps settle 600 / NBA board 640,
soccer / tennis and the new-sports jobs on, NBA collector every 300 s, NFL 600 s, Kalshi 3,600 s) with each job's LONGEST
recent run from that ops sample (ops3, uptime 1,012 s), 1 s ticks (live 0.25 s), a warm run-times file, and restarts
the way a deploy does them: every child stopped (terminate_all), 30 s, a new Scheduler on the same DATA_DIR files.

Scenarios:
  LIVE  - the incident boot itself: scheduler_due.json seeded with the starve anchors ops showed at uptime 390 s
          (settle waiting 3,190 s, history 5,514 s, ...), model-forward's last run 11 min before the boot. On REF there is
          no next-start file (it did not exist); on this head the file holds what the previous process would have
          written for model-forward (its next start = its last start + 1,800 s) and nothing else - every other job is
          treated as on REF.
  DEPLOY - two processes: one from a cold boot, a deploy after 35 / 45 / 55 / 65 min, the second process for 60 min.
"""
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
REF = "f08a9ae3"                      # origin/main at the sweep (production)
SEEDS = (1118, 2, 3)
# ops 2026-12-12 15:46Z (f08a9ae3, uptime 1,012 s, scheduler.jobs.*.recent_ran_s): the LONGEST recent run per job
LIVE_1212B_RUN_S = {
    "archive": 89.0, "archive-verify": 1508.4, "books": 252.7, "games-backfill": 1.5, "grades-daily": 1187.7,
    "history": 149.6, "ingest-kalshi": 86.7, "ingest-nba": 118.2, "ingest-nfl": 209.4, "mapping-audit": 140.4,
    "model-forward": 675.5, "model-report": 193.4, "new-sports-history": 9.4, "new-sports-import": 0.8,
    "new-sports-member": 7.3, "new-sports-quotes": 1.3, "new-sports-shadow": 90.4, "new-sports-underdog": 4.2,
    "picks-ingest": 0.8, "picks-settle": 0.5, "player-context": 69.2, "prebuilt": 491.4, "pregame-news": 2.6,
    "results-ledger": 807.3, "results-public": 585.3, "settle": 412.9, "settle-post": 131.5, "sheets": 375.0,
    "slips-ingest": 1.4, "slips-settle": 1.3, "soccer-history": 100.0, "soccer-learning": 21.6, "soccer-quotes": 8.0,
    "tennis-history": 51.1, "tennis-learning": 20.2, "tennis-quotes": 5.5, "ui-snapshots-nba": 170.2,
    "ui-snapshots-nfl": 276.2,
}
LIVE_1212B_ENV = dict(sim.LIVE_1211_ENV, SCOUT_NEW_SPORTS_IMPORT="1", SCOUT_NEW_SPORTS_HISTORY="1",
                      SCOUT_NEWSPORT_MEMBER_SNAPSHOT="1", SCOUT_NEW_SPORTS_SHADOW="1",
                      SCOUT_NEW_SPORTS_PRIZEPICKS="1", SCOUT_NEW_SPORTS_UNDERDOG="1",
                      SCOUT_NEW_SPORTS_SOURCE_ARCHIVE="", SCOUT_EXISTING_HISTORY_IMPORT="",
                      SPORTS_JOB_NEW_SPORTS_SHADOW_CAP_MB="", SPORTS_SCHED_LAUNCH_1210="1", SPORTS_COLLECTOR_LANE="1",
                      SPORTS_SCHED_YIELD_AGING="1", SPORTS_SCHED_STARVE_CARRY="1")
# the next-start carry is opt-in (default off); looked at alone, without the table that took its place (turns-1223)
CARRY_ON = {"SPORTS_SCHED_NEXT_CARRY": "1", "SPORTS_SCHED_TABLE": "0"}
LIVE_1212B_CADENCE = {"gameday:nba": 300.0, "gameday:nfl": 600.0, "kalshi": 3600.0, "books": 60.0}
# ops 2026-12-12 15:35Z (uptime 390 s): scheduler.jobs.*.starve_carry minus the boot (s) - the waits carried over
LIVE_DUE_REL = {"prebuilt": -2998.6, "ui-snapshots-nfl": -1160.5, "sheets": -2672.2, "results-public": -2290.3,
                "mapping-audit": -2293.3, "ingest-nba": -449.0, "ingest-nfl": -582.4, "ingest-kalshi": -2293.3,
                "settle": -3190.0, "settle-post": -5980.3, "results-ledger": -3076.4, "player-context": -3798.6,
                "grades-daily": -2284.3, "model-report": -5576.0, "history": -5514.1, "archive": -2284.3,
                "new-sports-shadow": -1909.3}
MF_LAST_START_REL = -660.0            # model-forward started 15:18Z, 11 min before the 15:29Z boot
WATCH = ("settle", "history", "results-ledger", "ingest-kalshi", "prebuilt", "model-forward", "sheets",
         "results-public", "player-context", "settle-post")
BOARDS = ("ui-snapshots-nba", "ui-snapshots-nfl", "ingest-nba", "ingest-nfl")
NEW_SPORTS = ("new-sports-member", "new-sports-shadow", "new-sports-quotes", "new-sports-underdog")


@pytest.fixture(autouse=True)
def isolated_scheduler_stats(monkeypatch):
    monkeypatch.setattr(scheduler, "STATS", copy.deepcopy(scheduler.STATS))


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


def replay(mod, mp, tmp, seed=1118, restarts=(), minutes=60.0, run_s=None, flags=None, seed_due=None,
           seed_next=None, tick_s=1.0, gap_s=30.0):
    """The production table for `minutes` after T0 with a deploy at each time in `restarts` (s since T0). seed_due /
    seed_next: {job: s relative to T0} written to scheduler_due.json / scheduler_next.json before the first boot (the
    files the previous process left). -> starts {job: [s]}, ends {job: [s]}, boots, gaps, flags."""
    run_s = run_s or LIVE_1212B_RUN_S
    for k, v in dict(flags or {}).items():
        mp.setenv(k, v)
    for k in ("SPORTS_JOB_YIELD_MAX_S", "SPORTS_JOB_EXCL_DRAIN_S", "SPORTS_JOB_STARVE_S",
              "SPORTS_JOB_UI_SNAPSHOTS_NBA_TIMEOUT_S"):
        mp.delenv(k, raising=False)
    mp.setattr(mod, "_service_draining", lambda: False)
    mp.setattr(mod, "LANE_RANDOM", random.Random(seed))
    tmp.mkdir(parents=True, exist_ok=True)
    runs = tmp / "scheduler_runs.json"
    runs.write_text(json.dumps({n: [float(v)] for n, v in run_s.items()}), encoding="utf-8")
    for f, seeded in (("scheduler_due.json", seed_due), ("scheduler_next.json", seed_next)):
        p = tmp / f
        p.unlink(missing_ok=True)
        if seeded:
            p.write_text(json.dumps({n: sim.T0 + v for n, v in seeded.items()}), encoding="utf-8")
    clock = [sim.T0]
    starts, ends = {}, {}
    box = {}
    reserved_ok = heavy_ok = True
    env = dict(LIVE_1212B_ENV, **(flags or {}))
    with sim._Patched(mod, sim.prod_env(env), seed, LIVE_1212B_CADENCE):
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
        end = sim.T0 + minutes * 60
        while clock[0] < end:
            if pending and clock[0] - sim.T0 >= pending[0]:
                pending.pop(0)
                for n in list(sch.running):
                    ends.setdefault(n, []).append((clock[0] - sim.T0, "cut"))
                sch.terminate_all(grace_s=0)
                clock[0] += gap_s
                sch = boot()
                boots.append(clock[0] - sim.T0)
            before = set(sch.running)
            sch.tick()
            for n in before - set(sch.running):
                ends.setdefault(n, []).append((clock[0] - sim.T0, (mod.JOBS[n].get("last_exit") or {}).get("code")))
            for n in set(sch.running) - before:
                starts.setdefault(n, []).append(clock[0] - sim.T0)
            reserved_ok &= sch.reserved() <= sch.budget
            heavy_ok &= sum(1 for n in sch.running if box["J"][n]["cls"] == mod.HEAVY
                            and not box["J"][n].get("slotless")) <= sch.max_heavy
            clock[0] += tick_s
        jobs = {k: dict(v) for k, v in mod.JOBS.items()}
    return {"starts": starts, "ends": ends, "boots": boots, "end": minutes * 60, "reserved_ok": reserved_ok,
            "heavy_ok": heavy_ok, "jobs": jobs}


def first_after(r, n, since):
    """Minutes from `since` (s) to the job's first start at or after it (inf: none)."""
    s = [x for x in r["starts"].get(n, []) if x >= since]
    return (s[0] - since) / 60 if s else math.inf


def gap_after(r, n, since):
    """Longest start-to-start gap (min) from `since` to the end, counting the last start before `since` and the tail."""
    s = r["starts"].get(n, [])
    before = [x for x in s if x < since]
    pts = ([before[-1]] if before else [since]) + [x for x in s if x >= since] + [r["end"]]
    return max(b - a for a, b in zip(pts[:-1], pts[1:])) / 60


def ok_age_max(r, n, since):
    """Longest time (min) from `since` to the end that the job's output went without a fresh OK finish (the slips pool
    prebuilt writes: age at each instant = now - last OK finish)."""
    oks = [t for t, code in r["ends"].get(n, []) if code == 0]
    pts = ([t for t in oks if t < since][-1:] or [since]) + [t for t in oks if t >= since] + [r["end"]]
    return max(b - a for a, b in zip(pts[:-1], pts[1:])) / 60


# ------------------------------------------------------------------------------------------------- unit scenarios
class Mini:
    """The production job table (live env) reduced to `names`, fake children with `run_s` / `rc`, a manual clock."""

    def __init__(self, mod, mp, tmp, names, run_s, rc=None, flags=None, budget=None, extra=None):
        self.mod, self.clock, self.starts = mod, [sim.T0], []
        for k, v in dict(flags or {}).items():
            mp.setenv(k, v)
        mp.setattr(mod, "_service_draining", lambda: False)
        self.p = sim._Patched(mod, sim.prod_env(dict(LIVE_1212B_ENV, **(flags or {}))), 1118, LIVE_1212B_CADENCE)
        self.p.__enter__()
        J = mod.default_jobs()
        J = {n: s for n, s in J.items() if n in names}
        J.update(extra or {})
        self.J, self.run_s, self.rc = J, run_s, rc or {}

        def spawn(spec):
            name = next(n for n, s in J.items() if s is spec)
            self.starts.append((self.clock[0] - sim.T0, name))
            return sim.FakeChild(self.clock, run_s.get(name, 30), self.rc.get(name, 0))
        mod.spawn = spawn
        tmp.mkdir(parents=True, exist_ok=True)
        self.runs = tmp / "scheduler_runs.json"
        self.budget = budget
        self.boot()

    def boot(self):
        self.mod.JOBS.clear()
        self.sch = self.mod.Scheduler(jobs=self.J, now=lambda: self.clock[0], tick_s=1.0, runs_path=self.runs,
                                      budget=self.budget)
        return self.sch

    def run_until(self, s):
        while self.clock[0] - sim.T0 < s:
            self.sch.tick()
            self.clock[0] += 1.0

    def first(self, name, since=0.0):
        return next((t for t, n in self.starts if n == name and t >= since), None)

    def close(self):
        self.p.__exit__(None, None, None)


@pytest.fixture
def mini(monkeypatch, tmp_path):
    made = []

    def make(mod, names, run_s, **kw):
        m = Mini(mod, monkeypatch, tmp_path / f"m{len(made)}", names, run_s, **kw)
        made.append(m)
        return m
    yield make
    for m in made:
        m.close()


# (1) next-start carry -------------------------------------------------------------------------------------------
def test_model_forward_that_just_ran_is_not_due_again_at_boot(mini):
    m = mini(scheduler, {"model-forward"}, {"model-forward": 600.0}, flags=CARRY_ON)
    m.run_until(700)                                        # starts at boot + 5 + 3 x 5 = 20 s, ends at 620 s
    ns = scheduler.JOBS["model-forward"]["next_start"]
    assert m.first("model-forward") == 20 and ns - sim.T0 > 1500
    saved = json.loads((m.runs.with_name("scheduler_next.json")).read_text())
    assert saved == {"model-forward": round(ns, 3)}
    m.sch.terminate_all(grace_s=0)
    m.clock[0] += 30
    m.boot()                                                # a deploy 11 min after it ended
    assert scheduler.JOBS["model-forward"]["next_start"] == pytest.approx(ns, abs=0.01)
    assert scheduler.JOBS["model-forward"]["next_carry"] == pytest.approx(ns, abs=0.01)
    m.run_until(ns - sim.T0 - 1)
    assert m.first("model-forward", since=700) is None       # not before its own next start
    m.run_until(ns - sim.T0 + 2)
    assert m.first("model-forward", since=700) is not None


def test_ref_reruns_model_forward_right_after_boot(mini):
    ref = _old_scheduler()
    m = mini(ref, {"model-forward"}, {"model-forward": 600.0})
    m.run_until(700)
    m.sch.terminate_all(grace_s=0)
    m.clock[0] += 30
    m.boot()
    m.run_until(760)
    assert m.first("model-forward", since=700) == 750        # boot (730) + 20 s: the bug


@pytest.mark.parametrize("case", ("cut", "failed", "flag_off", "garbage"))
def test_next_carry_never_delays_a_run_that_did_not_finish_ok(mini, case):
    flags = dict(CARRY_ON, SPORTS_SCHED_NEXT_CARRY="0") if case == "flag_off" else CARRY_ON
    rc = {"model-forward": 1} if case == "failed" else {}
    m = mini(scheduler, {"model-forward"}, {"model-forward": 600.0}, rc=rc, flags=flags)
    m.run_until(300 if case == "cut" else 700)              # cut: the restart comes mid-run
    if case == "garbage":
        m.runs.with_name("scheduler_next.json").write_text(json.dumps(
            {"model-forward": "soon", "settle": sim.T0 + 99999, "nope": 1}))
    m.sch.terminate_all(grace_s=0)
    m.clock[0] += 30
    boot = m.clock[0]
    m.boot()
    assert scheduler.JOBS["model-forward"]["next_start"] == boot + 20     # at boot, as before
    if case in ("cut", "failed", "flag_off"):
        p = m.runs.with_name("scheduler_next.json")
        assert not p.exists() or "model-forward" not in json.loads(p.read_text())


def test_a_wait_cut_by_a_deploy_keeps_its_drain_clock(mini):
    """model-forward fell due at its carried start, waited (draining) and the deploy came before it ran: it is due at boot
    as before, and its exclusive drain counts from that carried start, not from the boot (deploys every 30 min reset
    it each time: test_sched_hist_starve_1211's model-forward gap 93.6 min, bound 90)."""
    m = mini(scheduler, {"model-forward"}, {"model-forward": 600.0}, flags=CARRY_ON)
    m.runs.parent.mkdir(parents=True, exist_ok=True)
    m.runs.with_name("scheduler_next.json").write_text(json.dumps({"model-forward": m.clock[0] - 700}))
    boot = m.clock[0]
    m.boot()
    assert scheduler.JOBS["model-forward"]["next_start"] == boot + 20               # due at boot, as before
    assert m.sch._next_drain == {"model-forward": boot - 700}
    scheduler.JOBS["model-forward"]["queued_since"] = boot + 20
    assert m.sch._draining(["model-forward"], boot + 21) == "model-forward"       # REF: not before boot + 620
    m.runs.with_name("scheduler_next.json").write_text(json.dumps({"model-forward": boot - 5000}))
    m.boot()
    assert m.sch._next_drain == {}                                               # older than its interval: boot clock


# (2) lock hand-off ----------------------------------------------------------------------------------------------
HANDOFF_RUN_S = {"settle": 400.0, "ingest-nba": 118.0, "ingest-nfl": 209.0, "blocker": 3000.0}


def _starved_settle(m):
    """settle falls due at boot + 17 s; its wait carried over the deploy makes it starved (urgent) 10 s after the boot,
    with almost no aging - so the collectors (prio 1, urgent 60 s overdue) still sort ahead of it, as live."""
    m.sch._carry["settle"] = m.clock[0] - 3600 + 10


def test_starved_settle_gets_the_canonical_lock_when_the_collector_ends(mini):
    head = mini(scheduler, {"settle", "ingest-nba", "ingest-nfl"}, HANDOFF_RUN_S)
    _starved_settle(head)
    head.run_until(900)
    nba_end = 8 + 118
    # settle gets the lock the NBA collector hands back; the NFL collector runs right after it (one settle run later)
    assert head.first("ingest-nba") == 8
    assert head.first("settle") == nba_end and head.first("ingest-nfl") == nba_end + 400
    assert scheduler.JOBS["ingest-nfl"]["deferred_by"]["handoff"] > 0


def test_ref_gives_the_lock_to_the_next_collector(mini):
    """REF (f08a9ae3): the NFL collector takes the lock the NBA one hands back and settle waits for it too (live: 1,460
    'lock' ticks after the 15:29Z boot)."""
    ref = mini(_old_scheduler(), {"settle", "ingest-nba", "ingest-nfl"}, HANDOFF_RUN_S)
    _starved_settle(ref)
    ref.run_until(900)
    nba_end = 8 + 118
    assert ref.first("ingest-nba") == 8
    assert ref.first("ingest-nfl") == nba_end and ref.first("settle") == nba_end + 209


def test_no_hand_off_while_settle_waits_on_memory(mini):
    """settle (600 MB) cannot fit beside a 500 MB job in 1,000 MB: holding the collectors would only starve them."""
    blocker = dict(argv=["x"], every_s=3600, timeout_s=4000, flag="SPORTS_INGEST", cap_mb=500, cls=scheduler.HEAVY,
                   prio=0, locks=("blocker",), first_s=0)
    m = mini(scheduler, {"settle", "ingest-nba", "ingest-nfl"}, HANDOFF_RUN_S, budget=1000, extra={"blocker": blocker})
    _starved_settle(m)
    m.run_until(1200)
    assert m.first("blocker") == 0 and m.first("settle") is None
    assert m.first("ingest-nfl") == 8 + 118 and scheduler.JOBS["ingest-nfl"]["deferred_by"]["handoff"] == 0


def test_hand_off_hold_is_bounded(mini):
    """A collector gives way at most HANDOFF_MAX_S per wait of its own (its scheduled start), then starts as before; a
    board build or a job on other stores is never held."""
    m = mini(scheduler, {"settle", "ingest-nfl", "ui-snapshots-nfl"}, HANDOFF_RUN_S)
    t0 = m.clock[0]
    holds = m.sch._handoff_holds
    assert holds("ingest-nfl", "settle", t0) and holds("ingest-nfl", "settle", t0 + scheduler.HANDOFF_MAX_S - 1)
    assert not holds("ingest-nfl", "settle", t0 + scheduler.HANDOFF_MAX_S)
    scheduler.JOBS["ingest-nfl"]["next_start"] += 300            # its next wait: a fresh, equally bounded turn
    assert holds("ingest-nfl", "settle", t0 + 400)
    assert not holds("ui-snapshots-nfl", "settle", t0) and not holds("settle", "settle", t0)
    assert not holds("ingest-nfl", None, t0)


def test_a_member_urgent_settle_that_is_not_starved_holds_nobody(mini):
    """Only the starve rule (the live failure) hands the lock over: a settle merely past urgent_after_s takes its usual
    turn (replay test_sched_launch_1210: holding the collectors for it aged the NBA board past 30 min)."""
    m = mini(scheduler, {"settle", "ingest-nba", "ingest-nfl"}, HANDOFF_RUN_S)
    scheduler.JOBS["settle"]["next_start"] = m.clock[0] - scheduler.JOBS["settle"].get("urgent_after_s", 600) - 900
    m.sch._carry.pop("settle", None)
    assert m.sch._urgency("settle", m.clock[0]) == "member"
    assert m.sch._handoff_target(["settle"], m.clock[0]) is None


def test_hand_off_flag_off_is_the_old_order(mini):
    m = mini(scheduler, {"settle", "ingest-nba", "ingest-nfl"}, HANDOFF_RUN_S, flags={"SPORTS_SCHED_LOCK_HANDOFF": "0"})
    _starved_settle(m)
    m.run_until(900)
    assert m.first("ingest-nfl") == 8 + 118 and m.first("settle") == 8 + 118 + 209


# ------------------------------------------------------------------------------------------- replay: today's restart
# The 2026-12-12 deploy, replayed: the previous process's files (scheduler_runs.json warm, scheduler_due.json carried
# waits from ops3, scheduler_next.json with model-forward's next start - it began 11 min before the deploy).
# SHIPPED DEFAULT (hand-off on, next-start carry off): every start identical to f08a9ae3 - the hand-off never fires here
# (the harness starts settle at 3 min on both; live it waited ~9 min behind the collectors, pinned by the unit
# scenarios above), so boards and collectors are exactly as before.
# NEXT-START CARRY ON (opt-in, SPORTS_SCHED_NEXT_CARRY=1), measured by hand on seeds 1118 / 2-6 (1118 / 2 / 3 here; min
# after boot, f08a9ae3 -> carry): results-ledger first 44.7 -> 25.9, slips pool (prebuilt) first 38.6 -> 24.1 and longest
# stale 46.8 -> 32.3, Kalshi never -> 39.5 (4 of 6 seeds), model-forward 19.9 (a re-run of the one it had just finished)
# -> 46.3; but in this hour its exclusive run lands on the board builds: NBA / NFL board longest gap 18.7 / 18.8 ->
# 22.5 / 28.4, collectors 20.4 / 25.9 -> 23.9 / 34.3 (over two hours: boards 48.6 / 48.6 -> 33.9 / 45.3). Default off.
def _live(mod, mp, tmp, seed, carry):
    nxt = {"model-forward": MF_LAST_START_REL + 1800}       # the file the previous process left (read only when on)
    return replay(mod, mp, tmp, seed=seed, minutes=60, seed_due=LIVE_DUE_REL, seed_next=nxt,
                  flags=CARRY_ON if carry else {"SPORTS_SCHED_NEXT_CARRY": ""})


@pytest.fixture(scope="module")
def live_runs(tmp_path_factory):
    mp = pytest.MonkeyPatch()
    tmp = tmp_path_factory.mktemp("sweep_live")
    try:
        head = {s: _live(scheduler, mp, tmp / f"head{s}", s, False) for s in SEEDS}
        carry = {s: _live(scheduler, mp, tmp / f"carry{s}", s, True) for s in SEEDS}
        try:
            old = _old_scheduler()
            ref = {s: _live(old, mp, tmp / f"ref{s}", s, False) for s in SEEDS}
        except pytest.skip.Exception:
            ref = None
    finally:
        mp.undo()
    return head, carry, ref


def test_next_carry_is_off_by_default():
    assert scheduler.next_carry_on({}) is False and scheduler.next_carry_on({"SPORTS_SCHED_NEXT_CARRY": "1"}) is True
    assert scheduler.lock_handoff_on({}) is True


def test_shipped_default_is_identical_to_ref_after_the_restart(live_runs):
    """Boards and collectors no worse than f08a9ae3: with the shipped defaults every job starts exactly as on REF."""
    head, _, ref = live_runs
    for s, r in head.items():
        assert r["reserved_ok"] and r["heavy_ok"], s
        for n, bound in (("ui-snapshots-nba", 20), ("ui-snapshots-nfl", 20), ("ingest-nba", 21), ("ingest-nfl", 27)):
            assert gap_after(r, n, 0) <= bound, (s, n, gap_after(r, n, 0))       # REF: 18.7 / 18.8 / 20.4 / 25.9
    if ref is None:
        pytest.skip("REF history not available")
    for s in SEEDS:
        assert head[s]["starts"] == ref[s]["starts"], s


def test_carry_on_runs_results_and_slips_pool_sooner(live_runs):
    _, carry, ref = live_runs
    for s, r in carry.items():
        assert r["reserved_ok"] and r["heavy_ok"], s
        assert first_after(r, "results-ledger", 0) <= 30, (s, first_after(r, "results-ledger", 0))
        assert first_after(r, "prebuilt", 0) <= 30, (s, first_after(r, "prebuilt", 0))
        assert ok_age_max(r, "prebuilt", 0) <= 35, s
        assert first_after(r, "model-forward", 0) >= (MF_LAST_START_REL + 1800) / 60 - 0.1      # not re-run at boot
        assert first_after(r, "model-forward", 0) <= 50, s
        for n, bound in (("ui-snapshots-nba", 30), ("ui-snapshots-nfl", 30), ("ingest-nba", 35), ("ingest-nfl", 40)):
            assert gap_after(r, n, 0) <= bound, (s, n, gap_after(r, n, 0))       # its measured cost (see above)
        assert len(r["starts"].get("new-sports-member", [])) >= 30, s
        assert len(r["starts"].get("new-sports-shadow", [])) >= 3, s
    if ref is None:
        pytest.skip("REF history not available")
    for s, r in ref.items():                    # REF: model-forward re-runs first, results / slips wait 38-45 min
        assert first_after(r, "results-ledger", 0) >= 40 and first_after(r, "prebuilt", 0) >= 35, s
