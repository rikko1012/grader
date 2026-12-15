"""ns-shadow-sched-1212: new-sports-shadow reserves an explicit, unscaled 400 MB (its measured live peak + margin).

Live 2026-12-12 ~02:00-04:30Z (sports admin/ops, cs2_scout_ops/logs/ops_snap_shadow1.json + shadow_sampler_1212.jsonl):
new-sports-shadow (LIGHT, prio 8, every 300 s) had 0 starts 25-100 min after a restart, deferred 'budget' 5,285 ticks
(9,838 before an earlier restart). cap 320 x cap_scale 1.8 = 576 MB, so it fitted only while the other declared caps were
<= 624 MB of the 1,200 MB budget (live declared total 716-1,296). Its first two live runs ran 96.7 / 46.6 s and peaked at
345.0 / 341.1 MB, exit 0: the child's own guard (shadow.MAX_RSS_MB 280) does not bound it - one forecast loads a whole
sport's population between two guard checks. Fix (scheduler.py NS_SHADOW_CAP_MB / cap_fixed_mb): reserve 400 MB
(345 + 55), the same on every plan; an env override may only raise it.

Replay: the PRODUCTION table as live (the enabled job set, Render env caps settle 600 / NBA board 640, soccer / tennis and
the new-sports jobs on, NBA / NFL collectors every 600 s), each job's LONGEST recent run from that ops snapshot (NBA board
117 s - the brief's 85-117 s; the shadow 96.7 s, its longest live run; its fake child reports the live 345 MB peak, so a cap
under it would be killed), one process from boot for 90 min, warm run-times file, 1 s ticks (live 0.25 s). The shadow's
jitter draws come from a generator of their own here (both heads), so the comparison measures the reservation, not a
reshuffled jitter stream.

Measured, 90 min, seeds 1118 / 2-16 (REF da016498 -> this head):
  shadow starts 1-4 (mean 2.6; live 0 -> 2 in ~55 min, ~3.3 per 90 min) -> 4-6 (mean 5.1; 5 seeds at exactly 4): at the
  owner's bar of 4, not far above it. With the 46.6 s run: 4-6 (mean 4.9). 450 MB would give 3-6 (mean 4.75): fails;
  longest gap, mean / worst over seeds (min): ui-snapshots-nba 19.3 / 28.0 -> 19.0 / 22.0, ui-snapshots-nfl 18.6 / 22.8 ->
  19.0 / 21.9, ingest-nba 23.8 / 32.6 -> 23.4 / 27.6, ingest-nfl 25.1 / 29.6 -> 25.2 / 29.6; settle 45.7 / 52.2 -> 45.4 /
  57.1, model-forward 48.1 / 55.7 -> 47.1 / 54.3; peak reserved <= 1,200 on every seed; no over-cap kill.
  Per seed the gaps move both ways: read as no detectable change, not as an improvement.
Starve path (scratch, REF and head, shadow's starve_after_s forced to 300 s, 4 h): a starved shadow becomes `held` and
gets its starts; heavy jobs refused by _may_pass for it were never refused by the heavy-slot count alone (0 cases) - no
scheduling bug there, nothing changed.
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
    SHADOW: 96.7,                     # its longer live run (96.7 / 46.6 s, ops sampler 2026-12-12)
}
SHADOW_PEAK_MB = 345.0                # its higher live peak (345.0 / 341.1 MB) - before the population streaming (d91c86ee)
# ns-shadow-wait-1212: the head replays run the shadow at its post-streaming live peak (186.5 MB, 14 runs); the 345 MB child
# would be killed under the 240 MB option (sports/tests/test_ns_shadow_wait_1212.py). REF (da016498) keeps 345 MB.
# sweep-combined-1212: the shipped cap is 400 again (240 cost the collectors / the deploy NFL board: scheduler.py comment).
HEAD_PEAK_MB = 186.5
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


def replay(mod, mp, seed, minutes=MINUTES, shadow_peak=SHADOW_PEAK_MB):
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
        shadow_pids = set()

        def spawn(spec):
            name = next(n for n, s in J.items() if s is spec)
            child = sim.FakeChild(clock, LIVE_1212_RUN_S.get(name, 30), 0)
            if name == SHADOW:
                shadow_pids.add(child.pid)
            return child
        mod.spawn = spawn
        mod.rss_mb = lambda pid: shadow_peak if pid in shadow_pids else 10.0     # the live peak, every tick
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
        over_cap = mod.JOBS[SHADOW]["over_cap"]
    mp.setattr(mod.Scheduler, "_finish", orig)
    gaps = {}
    for n in J:
        pts = starts.get(n, []) + [minutes * 60]
        gaps[n] = max(b - a for a, b in zip([0.0] + pts[:-1], pts)) / 60
    return {"starts": starts, "gaps": gaps, "peak": peak, "budget": sch.budget, "reserved_ok": reserved_ok,
            "heavy_ok": heavy_ok, "cap": J[SHADOW]["cap_mb"], "deferred": deferred,
            "over_cap": over_cap}


@pytest.fixture(scope="module")
def mp():
    m = pytest.MonkeyPatch()
    yield m
    m.undo()


@pytest.fixture(scope="module")
def head(mp):
    return {s: replay(scheduler, mp, s, shadow_peak=HEAD_PEAK_MB) for s in SEEDS}


@pytest.fixture(scope="module")
def ref(mp):
    old = _old_scheduler()
    return {s: replay(old, mp, s) for s in SEEDS}


def _n(r):
    return len(r["starts"].get(SHADOW, []))


# ------------------------------------------------------------------------------------------------------ the replay
def test_ref_starves_the_shadow_on_its_budget_gate(ref):
    """REF: 576 MB reserved, 1-4 starts per 90 min (mean 2.6; 14 of 16 seeds under 4), held by 'budget' almost every
    tick. (Live: 0 starts, then 0 -> 2 in ~55 min.)"""
    assert statistics.mean(_n(r) for r in ref.values()) < 3
    assert sum(_n(r) < 4 for r in ref.values()) >= 12
    for s, r in ref.items():
        assert r["cap"] == 576 and r["over_cap"] == 0, (s, r["cap"])
        assert max(r["deferred"], key=r["deferred"].get) == "budget", (s, r["deferred"])


def test_shadow_runs_at_least_four_times_in_90_min_within_the_budget(head):
    """FAILS on REF (above). Measured 4-6 starts (mean 5.1) at cap 400 (sweep-combined-1212: the shipped cap again), at
    the 186.5 MB post-streaming peak, never killed."""
    for s, r in head.items():
        assert r["cap"] == scheduler.NS_SHADOW_CAP_MB
        assert _n(r) >= 4, (s, r["starts"].get(SHADOW))
        assert r["over_cap"] == 0, s
        assert r["reserved_ok"] and r["peak"] <= r["budget"] == 1200, (s, r["peak"])
        assert r["heavy_ok"], s


def test_member_snapshot_keeps_getting_turns_under_sustained_load(head):
    # 180s snapshot expiry. Account for the exclusive jobs that may already
    # be in flight when due, without changing a single freshness deadline.
    for seed, r in head.items():
        assert r["gaps"]["new-sports-member"] <= 5, (seed, r["gaps"])
        assert len(r["starts"]["new-sports-member"]) >= 45


def test_member_facing_gaps_hold_absolute_bounds(head):
    """Head only (no REF needed). Worst seed measured: boards 22.0 / 21.9, collectors 27.6 / 29.6, settle 57.1,
    model-forward 54.3 min (90 min window: one model-forward cycle sets most of these)."""
    for s, r in head.items():
        for n, g in (("ui-snapshots-nba", 30), ("ui-snapshots-nfl", 30), ("ingest-nba", 35), ("ingest-nfl", 35),
                     ("settle", 65), ("model-forward", 60)):
            assert r["gaps"][n] <= g, (s, n, r["gaps"][n])


def test_board_builds_and_collectors_not_worse_than_ref(head, ref):
    """Mean over the 16 seeds of each job's longest gap: board builds / collectors within +1 min of REF (measured
    -0.4..+0.4 min - no detectable change); settle / history / model-forward / settle-post within +5 min of REF."""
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
def test_cap_is_the_measured_peak_plus_margin_on_every_plan(monkeypatch, mem, budget):
    """ns-shadow-wait-1212: the same rule (measured peak + 55 MB) on the post-streaming peak 186.5 MB -> 240, now the FLOOR
    (cap_floor_mb); sweep-combined-1212: the shipped cap stays 400 (240 cost the collectors / the deploy NFL board, see
    scheduler.py). The child's own guard runs 20 MB under the final cap (--max-rss-mb), so it stops itself before the kill."""
    spec = _jobs(monkeypatch, SPORTS_MEMORY_MB=mem, SPORTS_CHILD_BUDGET_MB=budget)[SHADOW]
    assert spec["cap_mb"] == spec["cap_fixed_mb"] == scheduler.NS_SHADOW_CAP_MB == 400
    assert spec["cap_floor_mb"] == scheduler.NS_SHADOW_MIN_CAP_MB == 240
    assert spec["cap_floor_mb"] >= HEAD_PEAK_MB + 50     # even the floor sits well above the live peak since d91c86ee
    argv = spec["argv"]
    assert float(argv[argv.index("--max-rss-mb") + 1]) == spec["cap_mb"] - scheduler.NS_SHADOW_GUARD_MARGIN_MB


def test_env_override_never_goes_under_the_measured_floor(monkeypatch):
    assert _jobs(monkeypatch, SPORTS_JOB_NEW_SPORTS_SHADOW_CAP_MB="576")[SHADOW]["cap_mb"] == 576
    assert _jobs(monkeypatch, SPORTS_JOB_NEW_SPORTS_SHADOW_CAP_MB="400")[SHADOW]["cap_mb"] == 400
    assert _jobs(monkeypatch, SPORTS_JOB_NEW_SPORTS_SHADOW_CAP_MB="240")[SHADOW]["cap_mb"] == 240     # the 240 option
    assert _jobs(monkeypatch, SPORTS_JOB_NEW_SPORTS_SHADOW_CAP_MB="200")[SHADOW]["cap_mb"] == 240


def test_every_other_job_is_unchanged(monkeypatch):
    on = _jobs(monkeypatch)
    off = _jobs(monkeypatch, SCOUT_NEW_SPORTS_SHADOW="")
    on.pop(SHADOW)
    assert on == off
    assert not any("cap_fixed_mb" in s for s in off.values())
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


@pytest.mark.parametrize("cap,rss,killed", [("", 165.3, False), ("", HEAD_PEAK_MB, False), ("", SHADOW_PEAK_MB, False),
                                            ("", 399.0, False), ("", 401.0, True), ("240", HEAD_PEAK_MB, False),
                                            ("240", 239.0, False), ("240", 241.0, True)])
def test_a_run_at_the_live_peak_is_never_killed(monkeypatch, cap, rss, killed):
    """ns-shadow-wait-1212: the post-streaming live runs (165.3-186.5 MB) run to their end under the shipped 400 MB cap
    (sweep-combined-1212; the pre-streaming 341-345 MB runs too) and under the 240 MB option; above the cap the watchdog
    kills as before."""
    J = {SHADOW: _jobs(monkeypatch, SPORTS_JOB_NEW_SPORTS_SHADOW_CAP_MB=cap)[SHADOW]}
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



def test_quote_readers_stay_inside_the_existing_collector_slot(monkeypatch):
    for k, v in sim.prod_env(LIVE_1212_ENV).items():
        if v:
            monkeypatch.setenv(k, str(v))
        else:
            monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SPORTS_MEMORY_MB", "2048")
    monkeypatch.setenv("SCOUT_NEW_SPORTS_QUOTE_LANE", "1")
    monkeypatch.setenv("SCOUT_TENNIS_QUOTE_LANE", "1")
    jobs = scheduler.default_jobs()
    readers = ("new-sports-quotes", "new-sports-underdog")
    assert all(jobs[n].get("lane") and jobs[n]["cap_mb"] <= jobs["soccer-quotes"]["cap_mb"] for n in readers)
    assert not jobs["tennis-quotes"].get("lane")
    assert jobs["tennis-quotes"].get("rescue_lane") and jobs["tennis-quotes"]["cap_mb"] <= 144
    assert all(not jobs[n].get("lane") for n in ("new-sports-shadow", "new-sports-member",
                                                "tennis-history", "tennis-learning"))
    assert jobs["new-sports-member"]["starve_after_s"] == 30
    monkeypatch.setenv("SPORTS_JOB_NEW_SPORTS_UNDERDOG_CAP_MB", "180")
    assert not scheduler.default_jobs()[readers[1]].get("lane")
    for key, val in (("SPORTS_MEMORY_MB", "512"), ("SPORTS_COLLECTOR_LANE", "0"),
                     ("SCOUT_NEW_SPORTS_QUOTE_LANE", "0")):
        with monkeypatch.context() as m:
            m.setenv(key, val)
            off = scheduler.default_jobs()
            assert all(not off[n].get("lane") for n in readers)
            assert off["new-sports-member"]["starve_after_s"] == 60


def test_quote_readers_get_turns_during_heavy_board_work(head):
    # A turn checks for due work. Provider backoff may still prevent a request.
    for seed, result in head.items():
        for name, bound in (("new-sports-quotes", 40), ("new-sports-underdog", 60), ("soccer-quotes", 60)):
            assert result["gaps"][name] * 60 <= bound, (seed, name, result["gaps"][name])
