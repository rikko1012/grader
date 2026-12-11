"""Deterministic simulation of the sports scheduler (sports/scheduler.py) with the PRODUCTION job table and fake
children whose run times come from live ops (2026-11-09 01:15 UTC, uptime 72 min on c31637d; LIVE_1118_* = 2026-11-18
22:40 UTC, uptime 36 min on c7e7114). Used by
test_sports_stall_1108.py and scripts/sim_sports_scheduler.py (incident replay).

Nothing here spawns a process: spawn() returns a fake child that exits after its modelled run time, the clock is a
counter, the game-day cadence is fixed (NBA hot 180 s, NFL game day 300 s, Kalshi 3,600 s, books 60 s - the intervals the
live ops showed) and random jitter is seeded."""
from __future__ import annotations

import copy
import os
import random

# run time (s) of each job in production. ops 2026-11-09 01:15 UTC (last_exit.ran_s) where the job ran; the rest from
# the RUNBOOK / earlier stages files. settle-post's first production run hit its 2,400 s kill (scorecards' first pass
# with no skip marks); later runs skip unchanged events. prebuilt: 400 s = its measured live run after the c7e7114
# memory fix (ops 2026-11-18 22:40 UTC: 362.6 / 419.0 s; it was 59 s on 2026-11-09 - NOV9_RUN_S keeps that incident's
# replay on the run times it happened with).
RUN_S = {
    "prebuilt": 400, "ui-snapshots-nba": 150, "ui-snapshots-nfl": 220, "sheets": 90, "results-public": 179,
    "mapping-audit": 170, "slips-ingest": 1, "ingest-nba": 290, "ingest-nfl": 360, "books": 25,
    "ingest-kalshi": 310, "settle": 120, "settle-post": 300, "pregame-news": 4, "picks-ingest": 1,
    "picks-settle": 1, "player-context": 60, "games-backfill": 120, "slips-settle": 3, "grades-daily": 15,
    "model-forward": 300, "history": 300, "archive": 600, "archive-verify": 300, "assistant": 30,
    "results-ledger": 200,            # settlepost-1120: the ledger's own job (LEDGER_S, formerly inside settle-post)
}
NOV9_RUN_S = {"prebuilt": 59}         # the 2026-11-09 stall and its review replays ran with this prebuilt time
# live 2026-11-18 22:03-22:40 UTC (c7e7114, ops_live3: last_exit / recent_ran_s, uptime 36 min): every heavy job slower
# on the grown store, books (light) 380-425 s a run, soccer / tennis on. LIVE_1118_ENV adds the live settle cap
# (600 MB: a Render override, the table gives 432) and LIVE_1118_CADENCE the NFL idle collector cadence (593 s live).
LIVE_1118_RUN_S = {
    "prebuilt": 400, "ui-snapshots-nba": 175, "ui-snapshots-nfl": 80, "sheets": 40, "results-public": 460,
    "mapping-audit": 160, "ingest-nba": 145, "ingest-nfl": 135, "books": 400, "ingest-kalshi": 80, "settle": 330,
    # settlepost-1120: the ledger (437 s in the 2026-11-18 20:10 stages) is its own job now; settle-post keeps its live
    # 860 s (conservative: its scorecards stop at the 600 s budget) - so this replay carries MORE load than the head has
    "settle-post": 860, "results-ledger": 440,
    "player-context": 40, "games-backfill": 2, "grades-daily": 2, "model-forward": 720,
    "history": 800, "archive": 1000, "archive-verify": 210, "soccer-quotes": 5, "tennis-quotes": 5,
    "soccer-history": 27, "tennis-history": 47, "soccer-learning": 22, "tennis-learning": 8, "slips-ingest": 1,
    "picks-ingest": 1, "pregame-news": 5, "picks-settle": 1, "slips-settle": 3,
}
LIVE_1118_ENV = {"SPORTS_JOB_SETTLE_CAP_MB": "600", "SCOUT_SOCCER_ENABLED": "1", "SCOUT_TENNIS_ENABLED": "1"}
LIVE_1118_CADENCE = {"gameday:nfl": 600.0}
# sched-1204: live 2026-12-04 16:58Z (aada4683, uptime 4,954 s, api/sports/admin/ops scheduler.jobs.*.recent_ran_s).
# LIVE_1204_RUN_S = the LONGEST of each job's three recent runs (results-public / archive-verify run into their 900 /
# 1,800 s kills), LIVE_1204_TYPICAL_RUN_S = the median. Cadence as live: NBA game day 300 s, NFL 600 s (every_s).
LIVE_1204_RUN_S = {
    "prebuilt": 340, "ui-snapshots-nba": 70, "ui-snapshots-nfl": 123, "sheets": 271, "results-public": 900,
    "mapping-audit": 82, "ingest-nba": 92, "ingest-nfl": 128, "books": 52, "ingest-kalshi": 110, "settle": 632,
    "settle-post": 88, "results-ledger": 1282, "player-context": 73, "games-backfill": 19, "grades-daily": 2,
    "model-forward": 370, "model-report": 129, "history": 106, "archive": 145, "archive-verify": 1800,
    "soccer-quotes": 15, "tennis-quotes": 5, "soccer-history": 106, "tennis-history": 79, "soccer-learning": 23,
    "tennis-learning": 14, "slips-ingest": 1, "picks-ingest": 2, "pregame-news": 4, "picks-settle": 1, "slips-settle": 5,
}
LIVE_1204_TYPICAL_RUN_S = dict(LIVE_1204_RUN_S, **{
    "prebuilt": 338, "ui-snapshots-nba": 66, "ui-snapshots-nfl": 113, "sheets": 20, "results-public": 834,
    "mapping-audit": 59, "ingest-nfl": 118, "books": 3, "ingest-kalshi": 99, "settle": 523, "settle-post": 71,
    "results-ledger": 1014, "player-context": 53, "history": 64, "model-forward": 353, "model-report": 114,
    "archive": 105})
LIVE_1204_CADENCE = {"gameday:nba": 300.0, "gameday:nfl": 600.0}
# rp-1210 (qa-health-1210 health-3): live 2026-12-10 04:29Z (19d3a9cf, uptime 3,562 s, sports admin/ops scheduler.jobs.*.recent_ran_s,
# cs2_scout_ops/logs/qa_1210/health/sports_ops_3.json) - the LONGEST of each job's three recent runs. results-public ran
# 840.6 / 900.1 / 900.1 s (killed at its 900 s timeout): modelled as 960 s, a run that finishes once the timeout allows it.
# results-ledger 1,080 s and archive-verify 1,496 s held both heavy slots 04:11-04:34 while the board builds waited.
LIVE_1210_RUN_S = {
    "prebuilt": 350, "ui-snapshots-nba": 100, "ui-snapshots-nfl": 106, "sheets": 166, "results-public": 960,
    "mapping-audit": 67, "ingest-nba": 95, "ingest-nfl": 103, "books": 188, "ingest-kalshi": 69, "settle": 469,
    "settle-post": 70, "results-ledger": 1080, "player-context": 51, "games-backfill": 3, "grades-daily": 6,
    "model-forward": 366, "model-report": 139, "history": 95, "archive": 578, "archive-verify": 1496,
    "soccer-quotes": 15, "tennis-quotes": 7, "soccer-history": 96, "tennis-history": 76, "soccer-learning": 22,
    "tennis-learning": 13, "slips-ingest": 1, "picks-ingest": 2, "pregame-news": 5, "picks-settle": 2, "slips-settle": 1,
}
# sched-launch-1210: live 2026-12-11 00:52Z (0262f17f, uptime 2,668 s, sports admin/ops scheduler.jobs.*.recent_ran_s) - the
# LONGEST of each job's recent runs, tonight's NBA / NFL slate. model-forward, books and results-ledger ran into their 900 /
# 600 / 1,500 s kills (modelled 0.5 s past the timeout: really killed); ui-snapshots-nba 418 s (its 420.1 s run was killed
# at 420; 417.9 s finished 2.1 s under it); archive-verify 1,751 s.
LIVE_1211_RUN_S = {
    "prebuilt": 450, "ui-snapshots-nba": 418, "ui-snapshots-nfl": 209, "sheets": 161, "results-public": 619,
    "mapping-audit": 240.5, "ingest-nba": 170, "ingest-nfl": 144, "books": 600.5, "ingest-kalshi": 166, "settle": 273,
    "settle-post": 104, "results-ledger": 1500.5, "player-context": 123, "games-backfill": 3, "grades-daily": 4,
    "model-forward": 900.5, "model-report": 156, "history": 182, "archive": 355, "archive-verify": 1751,
    "soccer-quotes": 6, "tennis-quotes": 5, "soccer-history": 76, "tennis-history": 79, "soccer-learning": 21,
    "tennis-learning": 20, "slips-ingest": 1, "picks-ingest": 2, "pregame-news": 8, "picks-settle": 1, "slips-settle": 4,
}
LIVE_1211_ENV = dict(LIVE_1118_ENV, SPORTS_JOB_UI_SNAPSHOTS_NBA_CAP_MB="640")   # the live Render cap (nba-snapshot-cap-1210)
LIVE_1211_CADENCE = {"gameday:nba": 180.0, "gameday:nfl": 300.0}                # both leagues hot (games on)
FIRST_SETTLE_POST_S = 2400.5          # the first run (no marks) - longer than its timeout
LEDGER_S = 200                        # results ledger, both leagues (settle_stages 2026-11-07: 263.5 - 64.3 s)
FIXED_CADENCE = {"gameday:nba": 180.0, "gameday:nfl": 300.0, "kalshi": 3600.0, "books": 60.0}
T0 = 1_794_182_000.0                  # 2026-11-09 ~00:00 UTC (the deploy)


class FakeChild:
    n = 0

    def __init__(self, clock, run_s, rc=0):
        FakeChild.n += 1
        self.pid = 90000 + FakeChild.n
        self.clock, self.end, self.rc = clock, clock[0] + run_s, rc
        self.killed = False

    def poll(self):
        return self.rc if self.clock[0] >= self.end else None

    def kill(self):
        self.killed = True
        self.end = self.clock[0]

    def wait(self, *_a):
        return self.rc


def prod_env(extra=None):
    """The production environment: Render Standard (cgroup 2 GB -> std / two heavy slots), owner budget 1,200 MB."""
    env = {"SPORTS_MEMORY_MB": "2048", "SPORTS_CHILD_BUDGET_MB": "1200", "SPORTS_LEAGUES": "nba nfl",
           "SPORTS_API": "1", "SPORTS_INGEST": "1", "SPORTS_FORECAST": "1", "SPORTS_TRAIN": "", "SPORTS_ASSISTANT": "",
           "SPORTS_MAX_HEAVY": "", "SPORTS_HEAVY_SLOTS": "", "SPORTS_BOOKS_JOB": "1",
           # heavy-1118: soccer / tennis pinned off (the Nov 9 replays had none; the runner's env no longer leaks in);
           # LIVE_1118_ENV turns them on as live
           "SCOUT_SOCCER_ENABLED": "", "SCOUT_TENNIS_ENABLED": ""}
    env.update(extra or {})
    return env


class _Patched:
    """Patch a scheduler module (the current one or an older copy) for one simulation and restore it afterwards."""

    def __init__(self, mod, env, seed=1108, cadence=None):
        self.mod, self.env, self.seed = mod, env, seed
        self.cadence = dict(FIXED_CADENCE, **(cadence or {}))

    def __enter__(self):
        self.saved_env = {k: os.environ.get(k) for k in self.env}
        for k, v in self.env.items():
            if v == "":
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.saved = {k: getattr(self.mod, k) for k in ("JOBS", "STATS", "spawn", "rss_mb", "cadence_every")}
        self.mod.JOBS = {}
        self.mod.STATS = copy.deepcopy(self.saved["STATS"])
        for k in self.mod.STATS:
            if isinstance(self.mod.STATS[k], (int, float)):
                self.mod.STATS[k] = 0
        self.mod.rss_mb = lambda pid: 10.0
        self.mod.cadence_every = lambda cad, t, root=None: self.cadence[
            cad[0] if cad[0] != "gameday" else f"gameday:{cad[1][0]}"]
        self.rstate = random.getstate()
        random.seed(self.seed)
        return self

    def __exit__(self, *exc):
        for k, v in self.saved.items():
            setattr(self.mod, k, v)
        for k, v in self.saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        random.setstate(self.rstate)
        return False


def simulate(mod, hours=6.0, tick_s=1.0, run_s=None, rc=None, env=None, jobs_hook=None, first_settle_post_s=None,
             warm=False, seed=1108, probe=False, cadence=None):
    """Run mod.Scheduler over `hours` of simulated time with the production table. warm=True starts with each job's
    recent run time known (the service persists them in DATA_DIR/scheduler_runs.json, so a deploy starts warm once the
    file exists); the default (cold) is the first deploy with the file, the worst case. Returns a dict:
    starts {job: [t...]} (seconds since T0), ends {job: [(t, code)]}, waits {job: longest due-but-not-started span},
    max_gap {job: longest start-to-start gap incl. the tail}, stats, jobs (final JOBS), reserved_ok, heavy_ok;
    probe=True adds idle_board_s: seconds a heavy slot sat empty (no exclusive job running) while a due board build
    fitted and, by its MODELLED run time, would have ended before every running heavy job (review 2026-11-09).
    cadence overrides FIXED_CADENCE entries (e.g. LIVE_1118_CADENCE)."""
    run_s = dict(RUN_S, **(run_s or {}))
    rc = rc or {}
    fsp = FIRST_SETTLE_POST_S if first_settle_post_s is None else first_settle_post_s
    clock = [T0]
    starts, ends = {}, {}
    with _Patched(mod, prod_env(env), seed, cadence):
        J = mod.default_jobs()
        if jobs_hook:
            J = jobs_hook(J) or J

        def spawn(spec):
            name = next(n for n, s in J.items() if s is spec)
            k = len(starts.get(name, ()))
            d = run_s.get(name, 30)
            if name == "settle-post" and k == 0:
                d = fsp
                argv = list(spec["argv"])
                if "--budget-s" in argv:        # the scorecards stop at the budget; the ledger (~200 s) follows,
                    # unless it is its own job (settlepost-1120: results-ledger)
                    d = min(fsp, float(argv[argv.index("--budget-s") + 1]) + (0 if "results-ledger" in J else LEDGER_S))
            code = rc.get(name, 0)
            code = code(k) if callable(code) else code
            return FakeChild(clock, d, code)
        mod.spawn = spawn
        sch = mod.Scheduler(jobs=J, now=lambda: clock[0], tick_s=tick_s)
        if warm:
            for n, st in mod.JOBS.items():
                if "recent_ran_s" in st:                # older scheduler copies have no fill-in rule
                    st["recent_ran_s"] = [float(run_s.get(n, 30))]
        enabled = sorted(n for n in J if mod.JOBS[n]["enabled"])
        due_since = {}
        waits = {n: 0.0 for n in enabled}
        reserved_ok = heavy_ok = True
        idle_board = 0.0
        steps = int(hours * 3600 / tick_s)
        for _ in range(steps):
            before = set(sch.running)
            sch.tick()
            t = clock[0] - T0
            for n in set(sch.running) - before:
                starts.setdefault(n, []).append(t)
            for n in before - set(sch.running):
                ends.setdefault(n, []).append((t, (mod.JOBS[n].get("last_exit") or {}).get("code")))
            # a job that ended and restarted inside one tick is not seen above: count from the job's own state
            for n in enabled:
                st = mod.JOBS[n]
                if st["last_start"] is not None and (not starts.get(n) or starts[n][-1] < st["last_start"] - T0 - 1e-6):
                    starts.setdefault(n, []).append(st["last_start"] - T0)
                ns = st["next_start"]
                is_due = n not in sch.running and ns is not None and clock[0] >= ns
                if is_due:
                    due_since.setdefault(n, clock[0])
                    waits[n] = max(waits[n], clock[0] - due_since[n])
                else:
                    due_since.pop(n, None)
            if probe:
                idle_board += tick_s * _board_slot_idle(mod, sch, clock[0], run_s)
            if sch.reserved() > sch.budget:
                reserved_ok = False
            # sched-launch-1210: a slotless job (the pick'em collectors, flag on) takes no heavy slot by design
            if sum(1 for n in sch.running if J[n]["cls"] == mod.HEAVY and not J[n].get("slotless")) > sch.max_heavy:
                heavy_ok = False
            clock[0] += tick_s
        end = clock[0] - T0
        max_gap = {}
        for n in enabled:
            s = starts.get(n, [])
            pts = s + [end]
            max_gap[n] = max(b - a for a, b in zip([0.0] + pts[:-1], pts)) if pts else end
        return {"starts": starts, "ends": ends, "waits": waits, "max_gap": max_gap, "end": end,
                "stats": dict(mod.STATS), "jobs": {k: dict(v) for k, v in mod.JOBS.items()}, "specs": J,
                "reserved_ok": reserved_ok, "heavy_ok": heavy_ok, "history": list(sch.history),
                "idle_board_s": idle_board if probe else None}


def _board_slot_idle(mod, sch, t, run_s):
    """1 when a heavy slot is empty, no exclusive job runs, and a due board build fits now and would end (by its
    modelled run time, two ticks of margin) before the running heavy jobs - a slot the drain wasted - else 0."""
    if any(sch.specs[n]["cls"] == mod.EXCLUSIVE for n in sch.running):
        return 0
    heavy = [n for n in sch.running if sch.specs[n]["cls"] == mod.HEAVY]
    if len(heavy) >= sch.max_heavy or not heavy:
        return 0
    left = max(run_s.get(n, 30) - (t - sch.running[n][1]) for n in heavy)
    for n in sch.due():
        if n.startswith("ui-snapshots-") and run_s.get(n, 30) + 2 < left and sch._fits(n):
            return 1
    return 0


def summary(res, names=None):
    names = names or sorted(res["waits"])
    rows = []
    for n in names:
        rows.append(f"{n:18} starts={len(res['starts'].get(n, [])):4d}  longest_wait={res['waits'].get(n, 0) / 60:6.1f} min"
                    f"  longest_gap={res['max_gap'].get(n, 0) / 60:6.1f} min")
    return "\n".join(rows)
