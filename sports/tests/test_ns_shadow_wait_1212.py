"""ns-shadow-wait-1212: at 240 MB (its post-streaming measured peak + 55 MB) new-sports-shadow fits beside model-forward and
the books job and gets a turn about every 15 min under live load.

sweep-combined-1212: 240 is NOT the shipped default. The sched-sweep-1212 replays (sports/scheduler.py comment at
NS_SHADOW_CAP_MB) showed it costs the collectors (live ingest-nba worst 20.4 -> 26.7, ingest-nfl 25.9 -> 32.2 min) and the
deploy NFL board (29.2 -> 39.3), so the shipped cap stays 400 and 240 is the env option SPORTS_JOB_NEW_SPORTS_SHADOW_CAP_MB=240.
Here the shipped default replays IDENTICAL to REF 15a5f73c (400 MB: every gap below, 3-6 starts); the 240 numbers below
are the override's, kept as its measured cadence and cost.

Live 2026-12-12 12:00-14:30Z on 15a5f73c (sports admin/ops, uptime 9,888 s): 14 shadow starts, late_max_s 1,527 s, deferred
'budget' 20,814 ticks / 'drain' 867 / 'excl_hold' 435. 400 MB never fits beside model-forward (850, live 575-675 s every
1,800 s) + books (108): 1,358 > 1,200 - neither during its run nor in its drain (beside check). Every live run since the
population streaming (d91c86ee) peaked at 165.3-186.5 MB (14 runs; Codex: 182.7 MB on the first). Fix: NS_SHADOW_CAP_MB 240
(186.5 + 55, the 1212 rule), 850 + 108 + 240 = 1,198; the child's guard runs 20 MB under the final cap.

Replay: the PRODUCTION table (sched_sim + test_ns_shadow_sched_1212.LIVE_1212_ENV), each job's LONGEST recent run from the
live ops of 2026-12-12 ~14:20Z (LIVE_1420_RUN_S; books 239.5 s, results-ledger 807.3 s, model-forward 675.5 s, grades-daily
1,187.7 s), shadow 118 s (its longest live run), its fake child at the live 186.5 MB peak every tick (a cap under it would
be killed), 90 min from boot, 16 seeds, warm run-times file, 1 s ticks. REF = 15a5f73c (origin/main before this change).
The shadow's jitter comes from its own generator in both heads. Gap = longest start-to-start gap, boot to first start and
the tail included (the live symptom is the first start after a restart too).

Measured (REF -> the 240 override), mean / worst over the 16 seeds, min:
  shadow gap 34.6 / 44.2 -> 14.2 / 18.0; starts 5.1 (3-) -> 10.6 (9-) per 90 min; no over-cap kill; reserved <= 1,200.
  ui-snapshots-nba 25.8 / 28.2 -> 25.5 / 27.1, ui-snapshots-nfl 26.0 / 28.2 -> 26.2 / 31.2, ingest-nba 30.6 / 32.9 ->
  30.3 / 35.4, ingest-nfl 31.7 / 32.2 -> 31.5 / 33.3, new-sports-member 4.1 / 5.2 -> 3.8 / 5.1, history 73.7 / 90 ->
  65.7 / 90, settle 50.3 / 63.0 -> 57.0 / 63.0, model-forward 50.1 / 58.5 -> 54.4 / 60.2.
  Settle and model-forward wait longer on this table (settle's mean longest gap +6.7 min, worst unchanged): the shadow
  takes 240 MB for ~2 min about every 8 min instead of every 18. Read as a cost, not noise.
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
from sports.tests import sched_sim as sim
from sports.tests.test_ns_shadow_sched_1212 import LIVE_1212_CADENCE, LIVE_1212_ENV

ROOT = Path(__file__).resolve().parents[2]
REF = "15a5f73c"
SHADOW = "new-sports-shadow"
SEEDS = (1118,) + tuple(range(2, 17))
MINUTES = 90
PEAK_MB = 186.5                       # the highest live peak since the population streaming (14 runs, 165.3-186.5 MB)
# sports admin/ops 2026-12-12 ~14:20Z (uptime 9,888 s on 15a5f73c): max(scheduler.jobs.<job>.recent_ran_s) per job
LIVE_1420_RUN_S = {
    "archive": 89.0, "archive-verify": 129.2, "books": 239.5, "games-backfill": 1.9, "grades-daily": 1187.7,
    "history": 149.6, "ingest-kalshi": 86.7, "ingest-nba": 126.0, "ingest-nfl": 225.7, "mapping-audit": 134.1,
    "model-forward": 675.5, "model-report": 193.4, "new-sports-history": 6.5, "new-sports-import": 10.4,
    "new-sports-member": 4.2, "new-sports-quotes": 2.5, "new-sports-underdog": 2.3, "picks-ingest": 1.3,
    "picks-settle": 1.2, "player-context": 69.2, "prebuilt": 457.7, "pregame-news": 3.2, "results-ledger": 807.3,
    "results-public": 550.0, "settle": 440.5, "settle-post": 131.5, "sheets": 249.8, "slips-ingest": 0.8,
    "slips-settle": 3.3, "soccer-history": 97.7, "soccer-learning": 22.8, "soccer-quotes": 16.2, "tennis-history": 60.3,
    "tennis-learning": 17.4, "tennis-quotes": 7.2, "ui-snapshots-nba": 115.7, "ui-snapshots-nfl": 273.4,
    SHADOW: 118.0,
}
BOARDS = ("ui-snapshots-nba", "ui-snapshots-nfl", "ingest-nba", "ingest-nfl")
FAST_ENV = {"SPORTS_JOB_NEW_SPORTS_SHADOW_CAP_MB": "240"}


@pytest.fixture(autouse=True)
def isolated_scheduler_stats(monkeypatch):
    monkeypatch.setattr(scheduler, "STATS", copy.deepcopy(scheduler.STATS))


def _ref_scheduler():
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


def replay(mod, mp, seed, minutes=MINUTES, run_s=None, peak=PEAK_MB, env=None):
    run_s = run_s or LIVE_1420_RUN_S
    mp.setattr(mod, "_service_draining", lambda: False)
    mp.setattr(mod, "LANE_RANDOM", random.Random(seed))
    for k in ("SPORTS_JOB_YIELD_MAX_S", "SPORTS_JOB_EXCL_DRAIN_S", "SPORTS_JOB_STARVE_S",
              "SPORTS_JOB_UI_SNAPSHOTS_NBA_TIMEOUT_S"):
        mp.delenv(k, raising=False)
    clock = [sim.T0]
    starts, peak_res = {}, 0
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
    with sim._Patched(mod, sim.prod_env(dict(LIVE_1212_ENV, **(env or {}))), seed, LIVE_1212_CADENCE):
        mp.setattr(mod.Scheduler, "_finish", finish)
        J = mod.default_jobs()
        shadow_pids = set()

        def spawn(spec):
            name = next(n for n, s in J.items() if s is spec)
            child = sim.FakeChild(clock, run_s.get(name, 30), 0)
            if name == SHADOW:
                shadow_pids.add(child.pid)
            return child
        mod.spawn = spawn
        mod.rss_mb = lambda pid: peak if pid in shadow_pids else 10.0
        sch = mod.Scheduler(jobs=J, now=lambda: clock[0], tick_s=1.0)
        for n, st in mod.JOBS.items():
            if n in run_s and J[n]["cls"] != mod.LIGHT:
                st["recent_ran_s"] = [float(run_s[n])]
        end = sim.T0 + minutes * 60
        while clock[0] < end:
            before = set(sch.running)
            sch.tick()
            for n in set(sch.running) - before:
                starts.setdefault(n, []).append(clock[0] - sim.T0)
            peak_res = max(peak_res, sch.reserved())
            reserved_ok &= sch.reserved() <= sch.budget
            heavy_ok &= sum(1 for n in sch.running if J[n]["cls"] == mod.HEAVY
                            and not J[n].get("slotless")) <= sch.max_heavy
            clock[0] += 1.0
        over_cap = mod.JOBS[SHADOW]["over_cap"]
    mp.setattr(mod.Scheduler, "_finish", orig)
    gaps = {}
    for n in J:
        pts = starts.get(n, []) + [minutes * 60]
        gaps[n] = max(b - a for a, b in zip([0.0] + pts[:-1], pts)) / 60
    return {"starts": starts, "gaps": gaps, "peak": peak_res, "budget": sch.budget, "reserved_ok": reserved_ok,
            "heavy_ok": heavy_ok, "cap": J[SHADOW]["cap_mb"], "argv": J[SHADOW]["argv"], "over_cap": over_cap}


@pytest.fixture(scope="module")
def mp():
    m = pytest.MonkeyPatch()
    yield m
    m.undo()


@pytest.fixture(scope="module")
def head(mp):
    return {s: replay(scheduler, mp, s) for s in SEEDS}


@pytest.fixture(scope="module")
def fast(mp):
    """The 240 MB option (env override; not shipped, see the module docstring)."""
    return {s: replay(scheduler, mp, s, env=FAST_ENV) for s in SEEDS}


@pytest.fixture(scope="module")
def ref(mp):
    old = _ref_scheduler()
    return {s: replay(old, mp, s) for s in SEEDS}


def _mean(d, n):
    return statistics.mean(r["gaps"][n] for r in d.values())


def _worst(d, n):
    return max(r["gaps"][n] for r in d.values())


def test_ref_leaves_the_shadow_without_a_turn_for_half_an_hour(ref):
    """REF (400 MB): the shadow's longest gap 34.6 / 44.2 min mean / worst - the live 1,527 s wait and worse."""
    assert all(r["cap"] == 400 for r in ref.values())
    assert _mean(ref, SHADOW) > 25 and _worst(ref, SHADOW) > 35


def test_shipped_cap_keeps_the_ref_cadence_and_boards(head, ref):
    """sweep-combined-1212: the shipped 400 MB replays identical to REF (400): shadow 34.6 / 44.2 min mean / worst, 3-6
    starts (mean 5.1) per 90 min, every board / collector gap per seed the same as REF; never killed at its 186.5 MB peak."""
    assert _mean(head, SHADOW) <= 36 and _worst(head, SHADOW) <= 46, (_mean(head, SHADOW), _worst(head, SHADOW))
    for s, r in head.items():
        assert r["cap"] == 400 and len(r["starts"][SHADOW]) >= 3, (s, r["cap"], r["starts"][SHADOW])
        assert r["over_cap"] == 0 and r["reserved_ok"] and r["heavy_ok"] and r["peak"] <= r["budget"] == 1200, s
        for n in BOARDS:
            assert r["gaps"][n] <= ref[s]["gaps"][n], (s, n, r["gaps"][n], ref[s]["gaps"][n])


def test_240_override_gets_a_turn_about_every_15_min(fast):
    """FAILS on REF and on the shipped 400 (above). The 240 option: measured 14.2 / 18.0 min mean / worst, 9+ starts per
    90 min, never killed at its 186.5 MB live peak, the child budget and the heavy slots held on every tick."""
    assert _mean(fast, SHADOW) <= 16 and _worst(fast, SHADOW) <= 20, (_mean(fast, SHADOW), _worst(fast, SHADOW))
    for s, r in fast.items():
        assert r["cap"] == 240 and len(r["starts"][SHADOW]) >= 8, (s, r["cap"], r["starts"][SHADOW])
        assert r["over_cap"] == 0 and r["reserved_ok"] and r["heavy_ok"] and r["peak"] <= r["budget"] == 1200, s


@pytest.mark.parametrize("which", ["head", "fast"])
def test_member_facing_jobs_are_not_starved(which, ref, request):
    """The member publisher keeps its minute cadence; board builds / collectors stay within +1.5 min of REF (mean of the
    per-seed longest gaps; measured -0.3..+0.2); settle / model-forward within +8 min of REF (measured settle +6.7,
    model-forward +4.3) and under absolute bounds (90-min window). history / settle-post run about every 1.5-2 h, so a 90-min
    window cannot see their gaps: test_slow_jobs_over_four_hours. Holds for the shipped 400 (= REF) and the 240 option."""
    head = request.getfixturevalue(which)
    for s, r in head.items():
        assert r["gaps"]["new-sports-member"] <= 6, (s, r["gaps"]["new-sports-member"])
    for n in BOARDS:
        assert _mean(head, n) <= _mean(ref, n) + 1.5, (n, _mean(head, n), _mean(ref, n))
    for n in ("settle", "model-forward"):
        assert _mean(head, n) <= _mean(ref, n) + 8.0, (n, _mean(head, n), _mean(ref, n))
    for n, bound in (("ui-snapshots-nba", 32), ("ui-snapshots-nfl", 35), ("ingest-nba", 38), ("ingest-nfl", 38),
                     ("settle", 66), ("model-forward", 65)):
        assert _worst(head, n) <= bound, (n, _worst(head, n))


LONG_SEEDS = (1118, 2, 3, 4)


def test_slow_jobs_over_four_hours(mp):
    """4 h x 4 seeds, mean / worst longest gap in minutes (REF -> the 240 override, measured): shadow 43.4/45.7 -> 18.8/22.1
    (~2.4x the starts); member 6.1/7.4 -> 5.8/6.4; settle 69.7/89.5 -> 76.4/95.0; settle-post 108.0/116.3 -> 120.2/136.6;
    history 100.0/111.0 -> 109.3/133.1; model-forward 60.1/62.7 -> 60.5/65.0. The cost lands on the slow 1.5-2 h jobs
    (history / settle-post +9..+12 min mean): reported, bounded here, none starved (each still runs, worst gap under 2.5 h).
    sweep-combined-1212: the shipped 400 keeps the REF cadence (shadow 43.4 / 45.7, 10+ starts in 4 h, no over-cap kill)."""
    old = _ref_scheduler()
    ref4 = {s: replay(old, mp, s, minutes=240) for s in LONG_SEEDS}
    ship4 = {s: replay(scheduler, mp, s, minutes=240) for s in LONG_SEEDS}
    assert _mean(ship4, SHADOW) <= _mean(ref4, SHADOW) + 1 and _worst(ship4, SHADOW) <= 47
    assert all(r["cap"] == 400 and r["over_cap"] == 0 and len(r["starts"][SHADOW]) >= 10 for r in ship4.values())
    head4 = {s: replay(scheduler, mp, s, minutes=240, env=FAST_ENV) for s in LONG_SEEDS}
    assert _mean(head4, SHADOW) <= 20 and _worst(head4, SHADOW) <= 23 and _mean(ref4, SHADOW) >= 40
    assert all(r["over_cap"] == 0 for r in head4.values())
    assert _worst(head4, "new-sports-member") <= 7
    for n, slack in (("settle", 8), ("model-forward", 3), ("history", 12), ("settle-post", 15)):
        assert _mean(head4, n) <= _mean(ref4, n) + slack, (n, _mean(head4, n), _mean(ref4, n))
    for n in ("settle", "history", "settle-post", "model-forward"):
        assert _worst(head4, n) <= 150, (n, _worst(head4, n))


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


def test_shipped_cap_is_400_and_the_guard_follows(monkeypatch):
    """sweep-combined-1212: the shipped reservation stays 400 (module docstring); the child stops itself at 380."""
    J = _jobs(monkeypatch)
    assert J[SHADOW]["cap_mb"] == scheduler.NS_SHADOW_CAP_MB == 400
    argv = J[SHADOW]["argv"]
    assert argv[argv.index("--max-rss-mb") + 1] == "380" and argv.count("--max-rss-mb") == 1


def test_240_option_fits_beside_model_forward_and_books(monkeypatch):
    J = _jobs(monkeypatch, **FAST_ENV)
    cap = J[SHADOW]["cap_mb"]
    assert cap == scheduler.NS_SHADOW_MIN_CAP_MB == 240 and cap >= PEAK_MB + 50
    assert J["model-forward"]["cap_mb"] + J["books"]["cap_mb"] + cap <= scheduler.budget_mb()
    argv = J[SHADOW]["argv"]
    assert argv[argv.index("--max-rss-mb") + 1] == "220" and argv.count("--max-rss-mb") == 1   # 20 MB under the kill
    assert _jobs(monkeypatch, SPORTS_JOB_NEW_SPORTS_SHADOW_CAP_MB="200")[SHADOW]["cap_mb"] == 240   # never lower


def test_the_guard_flag_reaches_the_child(monkeypatch, tmp_path):
    from sports.new_sports import shadow
    seen = {}
    monkeypatch.setenv("SCOUT_NEW_SPORTS_SHADOW", "1")
    monkeypatch.setattr(shadow, "run", lambda root, **kw: seen.update(kw) or {"status": "ok"})
    assert shadow.main(["--root", str(tmp_path), "--max-rss-mb", "220"]) == 0
    assert seen["max_rss_mb"] == 220.0


def _argv(name, argv):
    """svc-1220: mapping-audit's own in-child deadline (--budget-s) is the one later argv change; compared without it."""
    if name == "mapping-audit" and "--budget-s" in argv:
        i = argv.index("--budget-s")
        return argv[:i] + argv[i + 2:]
    return argv


def test_no_other_job_changes(monkeypatch):
    on = _jobs(monkeypatch)
    old = _ref_scheduler()
    ref_jobs = old.default_jobs()
    assert {n: (s["cap_mb"], s["argv"], s["every_s"], s["prio"]) for n, s in ref_jobs.items() if n != SHADOW} == \
        {n: (s["cap_mb"], _argv(n, s["argv"]), s["every_s"], s["prio"]) for n, s in on.items() if n != SHADOW}
