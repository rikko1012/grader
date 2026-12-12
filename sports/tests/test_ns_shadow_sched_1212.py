"""ns-shadow-sched-1212: new-sports-shadow's reservation = its own RSS guard + margin, not the plan-scaled cap.

Live 2026-12-12 ~02:00-04:00Z (sports admin/ops, cs2_scout_ops/logs/ops_snap_shadow1.json + shadow_sampler_1212.jsonl):
new-sports-shadow (LIGHT, prio 8, every 300 s) had 0 starts 25-100 min after a restart, deferred 'budget' 5,285 ticks
(9,838 before an earlier restart). cap 320 x cap_scale 1.8 = 576 MB, so it fitted only while the other declared caps were
<= 624 MB of the 1,200 MB budget; the NBA board build (640) alone, model-forward (850) and most heavy pairs block that.
The child stops itself at shadow.MAX_RSS_MB (280) on any plan (measured peak 241 MB synthetic), so ~300 MB of the 576 could
never be used. Fix (scheduler.py SELF_GUARD_MARGIN_MB / rss_guard_mb): reserve 280 + 40 = 320 MB, unscaled.

Replay: the PRODUCTION table as live (the enabled job set, Render env caps settle 600 / NBA board 640, soccer / tennis and
the new-sports jobs on, NBA / NFL collectors every 600 s), each job's LONGEST recent run from that ops snapshot (NBA board
117 s - the brief's 85-117 s), one process from boot for 90 min, warm run-times file, 1 s ticks (live 0.25 s). The shadow's
own run is modelled at 120 s = its BUDGET_S (it has never run live: no measured time). Its jitter draws come from a
generator of their own here (both heads), so the comparison measures the reservation, not a reshuffled jitter stream.

Measured, 90 min, seeds 1118 / 2-16 (REF da016498 -> this head):
  shadow starts 1-3 (mean 2.3) -> 5-9 (mean 6.8); the replay is kinder than live (0 starts) but REF never reaches 4;
  longest gap, mean / worst over seeds (min): ui-snapshots-nba 19.9 / 23.5 -> 19.1 / 25.8, ui-snapshots-nfl 19.5 / 23.5 ->
  18.3 / 22.8, ingest-nba 24.2 / 29.1 -> 23.8 / 31.6, ingest-nfl 25.6 / 29.7 -> 25.0 / 29.6; settle 44.5 -> 46.3 (mean),
  model-forward 47.6 -> 46.8; peak reserved <= 1,200 on every seed. Per seed the gaps move both ways (+-6 min).
  6 h, 32 seeds (scratch replay, not pinned): shadow 10.4 -> 28.9 starts; board builds +0.45-0.50 min mean longest gap
  (standard error 0.37-0.38; NBA board worst seed 25.8 -> 27.1), collectors +0.20-0.65 (0.32-0.41), settle +0.75 (1.02),
  model-forward -0.76 (0.48). The 90-min "shorter" is seed noise: no detectable change either way; the shadow now holds
  320 MB ~29 x 120 s per 6 h, so a small real cost cannot be excluded.
Starve path (scratch, REF and head, shadow's starve_after_s forced to 300 s, 4 h): a starved shadow becomes `held` and
gets its starts; heavy jobs refused by _may_pass for it were never refused by the heavy-slot count alone (0 cases) - no
scheduling bug there, nothing changed. With the live 3,600 s rule the head never starves it (its longest gap <= 33 min over 32 seeds).
"""
import copy
import importlib.util
import random
import statistics
import subprocess
import sys
from pathlib import Path

import pytest

from sports import scheduler
from sports.new_sports import shadow
from sports.tests import sched_sim as sim

ROOT = Path(__file__).resolve().parents[2]
REF = "da016498"                      # origin/main before this change (shadow reserved 320 x 1.8 = 576 MB)
SHADOW = "new-sports-shadow"
SEEDS = (1118,) + tuple(range(2, 17))
MINUTES = 90
# ops 2026-12-12 (uptime 1,369 s, scheduler.jobs.*.recent_ran_s): the LONGEST recent run per job; NBA board 117 s (brief)
LIVE_1212_RUN_S = {
    "archive": 362.4, "archive-verify": 123.8, "books": 64.0, "games-backfill": 2.3, "grades-daily": 302.0,
    "history": 177.1, "ingest-kalshi": 83.4, "ingest-nba": 82.1, "ingest-nfl": 158.2, "mapping-audit": 88.4,
    "model-forward": 563.5, "model-report": 159.5, "new-sports-history": 15.1, "new-sports-import": 0.8,
    "new-sports-member": 1.3, "new-sports-quotes": 1.8, "new-sports-underdog": 2.3, "picks-ingest": 1.1,
    "picks-settle": 1.8, "player-context": 88.0, "prebuilt": 430.6, "pregame-news": 4.1, "results-ledger": 572.5,
    "results-public": 510.1, "settle": 342.7, "settle-post": 116.6, "sheets": 58.3, "slips-ingest": 1.3,
    "slips-settle": 2.1, "soccer-history": 81.8, "soccer-learning": 22.2, "soccer-quotes": 6.8, "tennis-history": 63.3,
    "tennis-learning": 35.0, "tennis-quotes": 4.5, "ui-snapshots-nba": 117.0, "ui-snapshots-nfl": 182.1,
    SHADOW: float(shadow.BUDGET_S),
}
LIVE_1212_ENV = dict(sim.LIVE_1211_ENV, SCOUT_NEW_SPORTS_IMPORT="1", SCOUT_NEW_SPORTS_HISTORY="1",
                     SCOUT_NEWSPORT_MEMBER_SNAPSHOT="1", SCOUT_NEW_SPORTS_SHADOW="1",
                     SPORTS_SCHED_LAUNCH_1210="1", SPORTS_COLLECTOR_LANE="1", SPORTS_SCHED_YIELD_AGING="1",
                     SPORTS_SCHED_STARVE_CARRY="1", SCOUT_NEW_SPORTS_PRIZEPICKS="", SCOUT_NEW_SPORTS_UNDERDOG="",
                     SCOUT_NEW_SPORTS_SOURCE_ARCHIVE="", SCOUT_EXISTING_HISTORY_IMPORT="",
                     SPORTS_JOB_NEW_SPORTS_SHADOW_CAP_MB="")
LIVE_1212_CADENCE = {"gameday:nba": 600.0, "gameday:nfl": 600.0, "kalshi": 3600.0, "books": 60.0}
BOARDS = ("ui-snapshots-nba", "ui-snapshots-nfl", "ingest-nba", "ingest-nfl")


@pytest.fixture(autouse=True)
def isolated_scheduler_stats(monkeypatch):
    """Fake children must not leave process-lifetime telemetry (peaks, over_cap_kills) in later scheduler tests."""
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


def replay(mod, mp, seed, minutes=MINUTES):
    mp.setattr(mod, "_service_draining", lambda: False)
    mp.setattr(mod, "LANE_RANDOM", random.Random(seed))
    for k in ("SPORTS_JOB_YIELD_MAX_S", "SPORTS_JOB_EXCL_DRAIN_S", "SPORTS_JOB_STARVE_S",
              "SPORTS_JOB_UI_SNAPSHOTS_NBA_TIMEOUT_S"):
        mp.delenv(k, raising=False)
    clock = [sim.T0]
    starts, peak = {}, 0
    reserved_ok = heavy_ok = True
    own = random.Random(seed * 7919)                    # the shadow's jitter: its own draws (module docstring)
    orig = mod.Scheduler._finish

    def finish(self, name, rc, ran):
        if name != SHADOW:
            return orig(self, name, rc, ran)
        shared, mod.random = mod.random, own
        try:
            return orig(self, name, rc, ran)
        finally:
            mod.random = shared
    with sim._Patched(mod, sim.prod_env(LIVE_1212_ENV), seed, LIVE_1212_CADENCE):
        mp.setattr(mod.Scheduler, "_finish", finish)
        J = mod.default_jobs()
        mod.spawn = lambda spec: sim.FakeChild(clock, LIVE_1212_RUN_S.get(next(n for n, s in J.items() if s is spec),
                                                                          30), 0)
        sch = mod.Scheduler(jobs=J, now=lambda: clock[0], tick_s=1.0)
        for n, st in mod.JOBS.items():
            if n in LIVE_1212_RUN_S and J[n]["cls"] != mod.LIGHT:
                st["recent_ran_s"] = [float(LIVE_1212_RUN_S[n])]      # warm: scheduler_runs.json, as live
        end = sim.T0 + minutes * 60
        while clock[0] < end:
            before = set(sch.running)
            sch.tick()
            for n in set(sch.running) - before:
                starts.setdefault(n, []).append(clock[0] - sim.T0)
            peak = max(peak, sch.reserved())
            reserved_ok &= sch.reserved() <= sch.budget
            heavy_ok &= sum(1 for n in sch.running if J[n]["cls"] == mod.HEAVY
                            and not J[n].get("slotless")) <= sch.max_heavy
            clock[0] += 1.0
        deferred = dict(mod.JOBS[SHADOW]["deferred_by"])
    mp.setattr(mod.Scheduler, "_finish", orig)
    gaps = {}
    for n in J:
        pts = starts.get(n, []) + [minutes * 60]
        gaps[n] = max(b - a for a, b in zip([0.0] + pts[:-1], pts)) / 60
    return {"starts": starts, "gaps": gaps, "peak": peak, "budget": sch.budget, "reserved_ok": reserved_ok,
            "heavy_ok": heavy_ok, "cap": J[SHADOW]["cap_mb"], "deferred": deferred}


@pytest.fixture(scope="module")
def mp():
    m = pytest.MonkeyPatch()
    yield m
    m.undo()


@pytest.fixture(scope="module")
def head(mp):
    return {s: replay(scheduler, mp, s) for s in SEEDS}


@pytest.fixture(scope="module")
def ref(mp):
    old = _old_scheduler()
    return {s: replay(old, mp, s) for s in SEEDS}


def _n(r):
    return len(r["starts"].get(SHADOW, []))


# ------------------------------------------------------------------------------------------------------ the replay
def test_ref_starves_the_shadow_on_its_budget_gate(ref):
    """REF: 576 MB reserved, 1-3 starts per 90 min on every seed (live: 0), held by 'budget' almost every tick."""
    for s, r in ref.items():
        assert r["cap"] == 576, r["cap"]
        assert _n(r) < 4, (s, r["starts"].get(SHADOW))
        assert max(r["deferred"], key=r["deferred"].get) == "budget", (s, r["deferred"])


def test_shadow_runs_at_least_four_times_in_90_min_within_the_budget(head):
    """FAILS on REF (above). Measured 5-9 starts (mean 6.8), cap 320."""
    for s, r in head.items():
        assert r["cap"] == 320
        assert _n(r) >= 4, (s, r["starts"].get(SHADOW))
        assert r["reserved_ok"] and r["peak"] <= r["budget"] == 1200, (s, r["peak"])
        assert r["heavy_ok"], s


def test_member_facing_gaps_hold_absolute_bounds(head):
    """Head only (no REF needed). Worst seed measured: boards 25.8 / 22.8, collectors 31.6 / 29.6, settle 56.6,
    model-forward 55.5 min (90 min window: one model-forward cycle sets most of these)."""
    for s, r in head.items():
        for n, g in (("ui-snapshots-nba", 30), ("ui-snapshots-nfl", 30), ("ingest-nba", 35), ("ingest-nfl", 35),
                     ("settle", 65), ("model-forward", 60)):
            assert r["gaps"][n] <= g, (s, n, r["gaps"][n])


def test_board_builds_and_collectors_not_worse_than_ref(head, ref):
    """Mean over the 16 seeds of each job's longest gap: board builds / collectors within +1 min of REF (measured here
    0.4-1.2 min shorter - seed noise: 6 h x 32 seeds gave +0.2-0.65, about 1-1.6 standard errors, i.e. no detectable
    change); settle / history / model-forward / settle-post within +5 min of REF (settle +1.8, the rest shorter)."""
    mean = lambda d, n: statistics.mean(d[s]["gaps"][n] for s in SEEDS)
    for n in BOARDS:
        assert mean(head, n) <= mean(ref, n) + 1.0, (n, mean(head, n), mean(ref, n))
    for n in ("settle", "history", "model-forward", "settle-post"):
        assert mean(head, n) <= mean(ref, n) + 5.0, (n, mean(head, n), mean(ref, n))


# --------------------------------------------------------------------------------------------------- the job spec
def _jobs(monkeypatch, **env):
    base = {"SPORTS_MEMORY_MB": "2048", "SPORTS_CHILD_BUDGET_MB": "1200", "SCOUT_NEW_SPORTS_SHADOW": "1",
            "SPORTS_MAX_HEAVY": "", "SPORTS_HEAVY_SLOTS": "", "SPORTS_JOB_NEW_SPORTS_SHADOW_CAP_MB": ""}
    base.update(env)
    for k, v in base.items():
        if v == "":
            monkeypatch.delenv(k, raising=False)
        else:
            monkeypatch.setenv(k, v)
    return scheduler.default_jobs()


@pytest.mark.parametrize("mem,budget", [("2048", "1200"), ("2048", ""), ("512", ""), ("4096", "")])
def test_cap_is_the_childs_guard_plus_margin_on_every_plan(monkeypatch, mem, budget):
    spec = _jobs(monkeypatch, SPORTS_MEMORY_MB=mem, SPORTS_CHILD_BUDGET_MB=budget)[SHADOW]
    assert spec["rss_guard_mb"] == shadow.MAX_RSS_MB == 280.0
    assert spec["cap_mb"] == 320 == int(shadow.MAX_RSS_MB) + scheduler.SELF_GUARD_MARGIN_MB
    assert spec["cap_mb"] > shadow.MAX_RSS_MB            # the scheduler's kill sits above the child's own stop
    assert "--max-rss-mb" not in spec["argv"]            # the child runs with its own default guard


def test_env_override_is_honoured_above_the_floor_only(monkeypatch):
    assert _jobs(monkeypatch, SPORTS_JOB_NEW_SPORTS_SHADOW_CAP_MB="400")[SHADOW]["cap_mb"] == 400
    assert _jobs(monkeypatch, SPORTS_JOB_NEW_SPORTS_SHADOW_CAP_MB="200")[SHADOW]["cap_mb"] == 320


def test_every_other_job_is_unchanged(monkeypatch):
    on = _jobs(monkeypatch)
    off = _jobs(monkeypatch, SCOUT_NEW_SPORTS_SHADOW="")
    on.pop(SHADOW)
    assert on == off
    assert not any("rss_guard_mb" in s for s in off.values())
    old = _old_scheduler()
    _jobs(monkeypatch)
    ref_jobs = old.default_jobs()
    assert ref_jobs[SHADOW]["cap_mb"] == 576
    assert {n: s["cap_mb"] for n, s in ref_jobs.items() if n != SHADOW} == {n: s["cap_mb"] for n, s in off.items()}


class _Child:
    pid, rc, killed = 4242, None, False

    def poll(self):
        return self.rc

    def kill(self):
        self.killed, self.rc = True, -9

    def wait(self, *_a):
        return self.rc


@pytest.mark.parametrize("rss,killed", [(shadow.MAX_RSS_MB + 1, False), (319.0, False), (321.0, True)])
def test_the_child_stops_itself_before_the_scheduler_kills_it(monkeypatch, rss, killed):
    """Between the child's guard (280) and the kill cap (320) the scheduler leaves it alone: the child's own check (before
    every forecast) ends the run cleanly with status 'memory'; above 320 the watchdog kills it as before."""
    J = {SHADOW: _jobs(monkeypatch)[SHADOW]}
    monkeypatch.setattr(scheduler, "JOBS", {})
    child = _Child()
    monkeypatch.setattr(scheduler, "spawn", lambda spec: child)
    monkeypatch.setattr(scheduler, "rss_mb", lambda pid: rss)
    clock = [sim.T0]
    sch = scheduler.Scheduler(jobs=J, budget=1200, now=lambda: clock[0], max_heavy_n=2)
    clock[0] += 60
    sch.tick()
    assert SHADOW in sch.running
    clock[0] += 1
    sch.tick()
    assert child.killed is killed and (SHADOW in sch.running) is (not killed)
