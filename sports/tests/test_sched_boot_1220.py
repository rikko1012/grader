"""sched-boot-1220: the post-boot order of the sports scheduler (sports/scheduler.py "sched-boot-1220") and the Kalshi
prop staleness alert (sports/service.py kalshi_alerts).

Live 2026-12-20 (sports admin/ops, deploys 00:44 / 01:42 / 02:17 / 03:54 / 04:49 / 05:56Z):
  * ingest-kalshi had 0 starts 33 min after the 05:56:46Z boot (deferred held 2,551 / exclusive_running 2,297 / lock
    1,134 / drain 254 ticks) and 0 starts in the whole 00:44Z and 01:42Z processes; Kalshi NBA prop series last read
    02:29Z at 06:30Z (4 h) while the feed-level Kalshi age said 93 min (alert limit 150) and nothing alerted;
  * after the 01:42:02Z boot the starve-carried archive held the canonical lock 01:46:40-01:56:30Z before the collectors'
    first read of that process.

Shipped: the kalshi_props_stale alert (on). Both scheduler parts are built and pinned here but DEFAULT OFF - each moves
its job ahead on the saturated canonical lock and the measured cost lands on boards / settle (scheduler.py comment):
  (1) SPORTS_SCHED_KALSHI_TURN=1: Kalshi's read right before model-forward's start;
  (2) SPORTS_SCHED_CORE_FIRST=1: the archive waits for the collectors' owed reads after the boot / model-forward.

The replay drives the PRODUCTION table (test_sched_sweep_1212.replay: live caps, soccer / tennis / new-sports jobs on)
with each job's LONGEST recent run from the 06:30Z ops sample (RUN_1220), the carried starve anchors that process
started with (DUE_0556) and, for the 01:42Z boot, the archive / Kalshi anchors carried from 00:44Z (DUE_0142).
REF = 677119666 (origin/main, live at the time)."""
import importlib.util
import json
import math
import subprocess
import sys
import time
from pathlib import Path

import pytest

from sports import scheduler, service
from sports.tests import sched_sim as sim
from sports.tests import test_sched_sweep_1212 as sw

ROOT = Path(__file__).resolve().parents[2]
REF = "677119666"
OFF = {"SPORTS_SCHED_KALSHI_TURN": "0", "SPORTS_SCHED_CORE_FIRST": "0"}
ON = {"SPORTS_SCHED_KALSHI_TURN": "1", "SPORTS_SCHED_CORE_FIRST": "0"}     # the Kalshi turn switched on
CORE = {"SPORTS_SCHED_KALSHI_TURN": "1", "SPORTS_SCHED_CORE_FIRST": "1"}   # core-first (default off) switched on
RUN_1220 = {
    "prebuilt": 172.7, "ui-snapshots-nba": 126.6, "ui-snapshots-nfl": 154.4, "sheets": 134.1, "results-public": 389.4,
    "mapping-audit": 213.7, "slips-ingest": 1.2, "ingest-nba": 134.5, "ingest-nfl": 174.1, "books": 82.3,
    "ingest-kalshi": 32.3, "settle": 195.0, "settle-post": 399.8, "results-ledger": 371.3, "pregame-news": 2.6,
    "picks-ingest": 1.7, "picks-settle": 1.1, "player-context": 55.7, "games-backfill": 1.9, "slips-settle": 1.9,
    "grades-daily": 4.4, "model-forward": 711.2, "model-report": 251.0, "history": 210.8, "archive": 591.0,
    "archive-verify": 1134.0, "soccer-quotes": 6.1, "soccer-history": 123.6, "soccer-learning": 32.2,
    "tennis-quotes": 6.2, "tennis-history": 67.7, "tennis-learning": 27.0, "new-sports-import": 28.8,
    "new-sports-history": 8.9, "new-sports-quotes": 1.7, "new-sports-underdog": 5.4, "new-sports-shadow": 134.3,
    "new-sports-member": 48.0}
DUE_0556 = {"prebuilt": -546.2, "ui-snapshots-nba": -773.0, "sheets": -3463.8, "results-public": -2076.6,
            "mapping-audit": -4030.8, "ingest-nba": -899.9, "ingest-nfl": -799.5, "settle": -1254.8,
            "settle-post": -1009.7, "player-context": -4024.8, "grades-daily": -402.1, "history": -455.8,
            "new-sports-shadow": -1719.7}
DUE_0142 = dict(DUE_0556, archive=-3447.0, **{"ingest-kalshi": -3456.0})
CADENCE_1220 = {"gameday:nba": 300.0, "gameday:nfl": 300.0, "kalshi": 3600.0, "books": 60.0}
SEEDS = (1118, 2, 3)
SEEDS8 = (1118, 2, 3, 4, 5, 6, 7, 8)      # head vs off after the 05:56Z boot: single seeds reshuffle, judge the mean
BOARDS = ("ui-snapshots-nba", "ui-snapshots-nfl", "ingest-nba", "ingest-nfl")


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    import copy
    monkeypatch.setattr(scheduler, "STATS", copy.deepcopy(scheduler.STATS))
    monkeypatch.setattr(sw, "LIVE_1212B_CADENCE", dict(sw.LIVE_1212B_CADENCE, **CADENCE_1220))
    for k in ("SPORTS_SCHED_KALSHI_TURN", "SPORTS_SCHED_CORE_FIRST", "SPORTS_JOB_CORE_FIRST_MAX_S",
              "SPORTS_ALERT_KALSHI_PROPS_STALE_S"):
        monkeypatch.delenv(k, raising=False)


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


# ---------------------------------------------------------------------------------------------------------- flags
def test_flags_defaults_and_roll_back():
    assert scheduler.kalshi_turn_on({}) is False and scheduler.core_first_on({}) is False      # both default off
    for v in ("0", "off", "false", "no"):
        assert scheduler.kalshi_turn_on({"SPORTS_SCHED_KALSHI_TURN": v}) is False
        assert scheduler.core_first_on({"SPORTS_SCHED_CORE_FIRST": v}) is False
    assert scheduler.kalshi_turn_on({"SPORTS_SCHED_KALSHI_TURN": "1"}) is True
    assert scheduler.core_first_on({"SPORTS_SCHED_CORE_FIRST": "1"}) is True
    assert {"core_first", "kalshi_turn"} <= set(scheduler.DEFER_GATES)


# ------------------------------------------------------------------------------------------- (1) Kalshi turn units
KT_RUN = {"ingest-kalshi": 32.0, "model-forward": 600.0, "settle": 195.0}


def _due(m, *names, rec=32.0):
    t = m.clock[0]
    for n in names:
        scheduler.JOBS[n]["next_start"] = t
    scheduler.JOBS["ingest-kalshi"]["recent_ran_s"] = [rec]
    return t


def test_kalshi_turn_goes_before_the_exclusive_start_once(mini):
    m = mini(scheduler, set(KT_RUN), KT_RUN, flags={"SPORTS_SCHED_KALSHI_TURN": "1"})
    t = _due(m, "ingest-kalshi", "model-forward")
    w = {"ingest-kalshi", "model-forward"}
    assert m.sch._kalshi_before("model-forward", w, t) is True
    assert "ingest-kalshi" in m.sch.running and m.sch._kalshi_hold == "model-forward"
    assert scheduler.JOBS["ingest-kalshi"]["kalshi_turns"] == 1
    m.sch.running.clear()
    assert m.sch._kalshi_before("model-forward", w, t + 40) is False          # once per wait of the exclusive job
    scheduler.JOBS["model-forward"]["next_start"] = t + 3600                  # its next wait: a new turn
    assert m.sch._kalshi_before("model-forward", w, t + 3600) is True


def test_kalshi_turn_needs_flag_short_runs_and_a_due_kalshi(mini):
    for flags, rec, w in ((OFF, 32.0, {"ingest-kalshi"}),
                          ({"SPORTS_SCHED_KALSHI_TURN": "1"}, scheduler.KALSHI_TURN_RUN_MAX_S + 1, {"ingest-kalshi"}),
                          ({"SPORTS_SCHED_KALSHI_TURN": "1"}, 32.0, set())):          # Kalshi not due (pace hold)
        m = mini(scheduler, set(KT_RUN), KT_RUN, flags=flags)
        t = _due(m, "ingest-kalshi", "model-forward", rec=rec)
        assert m.sch._kalshi_before("model-forward", w | {"model-forward"}, t) is False, (flags, rec, w)
        assert not m.sch.running
        m.close()
    m = mini(scheduler, set(KT_RUN), KT_RUN, flags={"SPORTS_SCHED_KALSHI_TURN": "1"})
    t = _due(m, "ingest-kalshi", "model-forward")
    scheduler.JOBS["ingest-kalshi"]["recent_ran_s"] = []                        # unknown run length: no turn
    assert m.sch._kalshi_before("model-forward", {"ingest-kalshi", "model-forward"}, t) is False


def test_the_exclusive_job_keeps_its_place_during_the_turn(mini):
    """Kalshi's ~30 s turn runs, settle (due, fits) does not take the freed slot, model-forward starts when Kalshi ends."""
    m = mini(scheduler, set(KT_RUN), KT_RUN, flags={"SPORTS_SCHED_KALSHI_TURN": "1"})
    t = _due(m, "ingest-kalshi", "model-forward")
    assert m.sch._kalshi_before("model-forward", {"ingest-kalshi", "model-forward"}, t)
    scheduler.JOBS["settle"]["next_start"] = t
    m.run_until(t - sim.T0 + 700)
    mf, se = m.first("model-forward"), m.first("settle")
    assert mf == pytest.approx(t - sim.T0 + 32, abs=1.5)
    assert se is not None and se > mf
    assert scheduler.JOBS["settle"]["deferred_by"]["kalshi_turn"] > 0
    assert m.sch._kalshi_hold is None


def test_the_hold_ends_when_the_kalshi_run_overruns(mini):
    m = mini(scheduler, set(KT_RUN), dict(KT_RUN, **{"ingest-kalshi": 900.0}),
             flags={"SPORTS_SCHED_KALSHI_TURN": "1"})
    t = _due(m, "ingest-kalshi", "model-forward")
    assert m.sch._kalshi_before("model-forward", {"ingest-kalshi", "model-forward"}, t)
    m.run_until(t - sim.T0 + scheduler.KALSHI_TURN_RUN_MAX_S + 5)
    assert m.sch._kalshi_hold is None


def test_the_turn_holds_from_its_own_tick(mini):
    """Review: model-forward first in the queue (overdue), Kalshi and results-public due behind it. Before the fix the
    hold applied only from the next tick, results-public (389 s) took the free heavy slot in the same tick and
    model-forward started at 390 s instead of right after Kalshi; Kalshi, reached again in that tick while running,
    was stamped queued / deferred 'lock' against itself."""
    run = {"ingest-kalshi": 32.0, "model-forward": 600.0, "results-public": 389.0, "settle": 195.0}
    m = mini(scheduler, set(run), run, flags={"SPORTS_SCHED_KALSHI_TURN": "1"})
    m.run_until(1)
    t = m.clock[0]
    for n in run:
        scheduler.JOBS[n]["next_start"] = t
    scheduler.JOBS["model-forward"]["next_start"] = t - 3000
    scheduler.JOBS["ingest-kalshi"]["recent_ran_s"] = [32.0]
    assert m.sch.due()[0] == "model-forward"
    m.sch.tick()
    assert sorted(m.sch.running) == ["ingest-kalshi"] and m.sch._kalshi_hold == "model-forward"
    k = scheduler.JOBS["ingest-kalshi"]
    assert k["queued_since"] is None and sum(k["deferred_by"].values()) == 0
    assert scheduler.JOBS["results-public"]["deferred_by"]["kalshi_turn"] == 1
    m.clock[0] += 1.0
    m.run_until(t - sim.T0 + 900)
    mf = m.first("model-forward")
    assert mf == pytest.approx(t - sim.T0 + 32, abs=1.5)
    assert m.first("results-public") > mf and m.first("settle") > mf


def test_flag_off_never_defers_for_a_kalshi_turn(mini):
    m = mini(scheduler, set(KT_RUN), KT_RUN, flags=OFF)
    _due(m, "ingest-kalshi", "model-forward", "settle")
    m.run_until(900)
    assert all(scheduler.JOBS[n]["deferred_by"]["kalshi_turn"] == 0 for n in KT_RUN)
    assert scheduler.JOBS["ingest-kalshi"].get("kalshi_turns") is None


# ------------------------------------------------------------------------------------------- (2) core first units
CF_RUN = {"ingest-nba": 134.0, "ingest-nfl": 174.0, "archive": 591.0, "ingest-kalshi": 32.0}


def _starved_archive(m):
    m.sch._carry["archive"] = m.clock[0] - 3447.0           # carried over the restart: starved at boot (live 01:42Z)


def test_archive_waits_for_the_boots_first_core_reads(mini):
    m = mini(scheduler, {"archive", "ingest-nba", "ingest-nfl", "ingest-kalshi"}, CF_RUN, flags=CORE)
    _starved_archive(m)
    m.run_until(1500)
    a, nba, nfl = (m.first(n) for n in ("archive", "ingest-nba", "ingest-nfl"))
    assert nba is not None and nfl is not None and a is not None and a >= max(nba, nfl)
    assert scheduler.JOBS["archive"]["deferred_by"]["core_first"] > 0


@pytest.mark.parametrize("flags", (OFF, ON))
def test_core_first_off_starved_archive_takes_the_lock_first(mini, flags):
    m = mini(scheduler, {"archive", "ingest-nba", "ingest-nfl", "ingest-kalshi"}, CF_RUN, flags=flags)
    _starved_archive(m)
    m.run_until(1500)
    a, nfl = m.first("archive"), m.first("ingest-nfl")
    assert a is not None and nfl is not None and a < nfl     # REF: the archive's 591 s lock before the NFL read
    assert scheduler.JOBS["archive"]["deferred_by"]["core_first"] == 0


def test_core_first_after_an_exclusive_run_and_bounded(mini):
    m = mini(scheduler, {"archive", "ingest-nba", "ingest-nfl", "ingest-kalshi"}, CF_RUN, flags=CORE)
    t = m.clock[0]
    sch = m.sch
    for n in ("ingest-nba", "ingest-nfl"):
        scheduler.JOBS[n]["last_start"] = t + 10              # read once since the boot
    waiting = {"archive", "ingest-nba"}
    assert not sch._core_owed("archive", waiting, t + 20)
    sch._core_ref = t + 100                                 # an exclusive run ended after those reads
    assert sch._core_owed("archive", waiting, t + 120)
    assert not sch._core_owed("archive", {"archive"}, t + 120)          # no core job due: no hold
    assert not sch._core_owed("archive", waiting, t + 100 + scheduler.CORE_FIRST_MAX_S)   # bounded
    assert not sch._core_owed("history", waiting, t + 120)               # the archive only


def test_exclusive_finish_moves_the_core_reference(mini):
    m = mini(scheduler, {"model-forward", "archive"}, {"model-forward": 50.0, "archive": 10.0})
    ref0 = m.sch._core_ref
    m.run_until(200)                                        # model-forward runs 20 -> 70 s
    assert m.first("model-forward") == 20 and m.sch._core_ref == pytest.approx(ref0 + 70, abs=1.0)


# --------------------------------------------------------------------------------------------------- replays
def _run(mod, mp, tmp, seed, due, flags):
    return sw.replay(mod, mp, tmp, seed=seed, minutes=60, run_s=RUN_1220, seed_due=due,
                     # This replay measures the two Dec 20 flags against 677119666.
                     # Later import turns have their own active and rollback replays.
                     flags=dict({"SPORTS_SCHED_NEXT_CARRY": "", "SPORTS_SCHED_CATCHUP_1222": "0",
                                 "SPORTS_IMPORT_RESULTS_FILL_1227": "0"}, **flags))


@pytest.fixture(scope="module")
def boot_runs(tmp_path_factory):
    mp = pytest.MonkeyPatch()
    mp.setattr(sw, "LIVE_1212B_CADENCE", dict(sw.LIVE_1212B_CADENCE, **CADENCE_1220))
    for k in ("SPORTS_SCHED_KALSHI_TURN", "SPORTS_SCHED_CORE_FIRST"):
        mp.delenv(k, raising=False)
    tmp = tmp_path_factory.mktemp("boot1220")
    out = {}
    try:
        for tag, due, seeds in (("0556", DUE_0556, SEEDS8), ("0142", DUE_0142, SEEDS)):
            out[("head", tag)] = {s: _run(scheduler, mp, tmp / f"h{tag}{s}", s, due, ON) for s in seeds}
            out[("off", tag)] = {s: _run(scheduler, mp, tmp / f"o{tag}{s}", s, due, OFF) for s in seeds}
            try:
                ref = _ref_scheduler()
                out[("ref", tag)] = {s: _run(ref, mp, tmp / f"r{tag}{s}", s, due, {}) for s in SEEDS}
            except pytest.skip.Exception:
                out[("ref", tag)] = None
        out[("core", "0142")] = {s: _run(scheduler, mp, tmp / f"c0142{s}", s, DUE_0142, CORE) for s in SEEDS}
    finally:
        mp.undo()
    return out


@pytest.mark.parametrize("tag", ("0556", "0142"))
def test_flags_off_is_identical_to_ref(boot_runs, tag):
    ref = boot_runs[("ref", tag)]
    if ref is None:
        pytest.skip("REF history not available")
    for s in SEEDS:
        assert boot_runs[("off", tag)][s]["starts"] == ref[s]["starts"], s


def test_ref_reproduces_the_live_kalshi_and_archive_failures(boot_runs):
    """REF on the live tables: no Kalshi start in the hour after the 05:56Z boot (live: 0 at 33 min), and the
    carried archive first on the canonical lock after the 01:42Z boot (live: 01:46:40Z, 4.6 min)."""
    ref = boot_runs[("ref", "0556")] or boot_runs[("off", "0556")]
    assert all(sw.first_after(r, "ingest-kalshi", 0) > 50 for r in ref.values())
    ref = boot_runs[("ref", "0142")] or boot_runs[("off", "0142")]
    assert all(sw.first_after(r, "archive", 0) < 5 for r in ref.values())


def test_head_reads_kalshi_with_the_model_forward_turn_after_the_0556_boot(boot_runs):
    for s, r in boot_runs[("head", "0556")].items():
        off = boot_runs[("off", "0556")][s]
        assert r["reserved_ok"] and r["heavy_ok"], s
        k, mf = sw.first_after(r, "ingest-kalshi", 0), sw.first_after(r, "model-forward", 0)
        assert k < 13 and mf - k == pytest.approx(RUN_1220["ingest-kalshi"] / 60, abs=0.05), s   # right before it
        assert mf <= sw.first_after(off, "model-forward", 0) + 1.0, s                            # ~30 s later
        for n in BOARDS:                    # boards / collectors: inside the 30-min bar (sched-launch-1210) every seed
            assert sw.gap_after(r, n, 0) <= 30.0, (s, n)
    # the 30 s shift reshuffles later admissions on single seeds (seed 3: settle takes the lock at 34.7 min, NBA board
    # 21.7 vs 14.4 min); over the 8 seeds the mean longest gap stays within 1.5 min (measured: NBA board +1.1)
    for n in BOARDS:
        head = [sw.gap_after(r, n, 0) for r in boot_runs[("head", "0556")].values()]
        off = [sw.gap_after(r, n, 0) for r in boot_runs[("off", "0556")].values()]
        assert sum(head) / len(head) <= sum(off) / len(off) + 1.5, (n, head, off)


def test_head_is_unchanged_after_the_0142_boot(boot_runs):
    """Kalshi was due at that boot (carried) and read before model-forward fell due: nothing to move."""
    for s in SEEDS:
        assert boot_runs[("head", "0142")][s]["starts"] == boot_runs[("off", "0142")][s]["starts"], s


def test_core_first_reads_the_collectors_before_the_archive_after_the_0142_boot(boot_runs):
    for s, r in boot_runs[("core", "0142")].items():
        assert r["reserved_ok"] and r["heavy_ok"], s
        a = sw.first_after(r, "archive", 0)
        assert a >= max(sw.first_after(r, "ingest-nba", 0), sw.first_after(r, "ingest-nfl", 0)), s


def test_the_kalshi_turn_cost_on_the_1212_restart_replay(tmp_path):
    """The 2026-12-12 restart replay (test_sched_sweep_1212, Kalshi run 86.7 s in that table): REF reads Kalshi at
    59.9 min at best (the 1-h starve rule) or not in the hour; the turn reads it at 19.9 min, right before model-forward, which starts one Kalshi run later. That run
    is the whole cost on the boards (NBA / NFL longest gap 18.7 / 18.8 -> 20.2 / 20.2 min on every seed); the
    collectors' longest gap moves with it and the reshuffle after it (seeds 1118 / 2 / 3: +3.2 / +1.1 / +2.7 NBA,
    +3.5 / +1.1 / +5.1 NFL; mean of seeds 1118 / 2-8 +2.0 / +2.3)."""
    k_run = sw.LIVE_1212B_RUN_S["ingest-kalshi"] / 60
    mp = pytest.MonkeyPatch()
    try:
        for s in SEEDS:
            r = {}
            for k in ("0", "1"):
                nxt = {"model-forward": sw.MF_LAST_START_REL + 1800}
                r[k] = sw.replay(scheduler, mp, tmp_path / f"{k}{s}", seed=s, minutes=60, seed_due=sw.LIVE_DUE_REL,
                                 seed_next=nxt, flags={"SPORTS_SCHED_NEXT_CARRY": "", "SPORTS_SCHED_KALSHI_TURN": k})
            on, off = r["1"], r["0"]
            assert on["reserved_ok"] and on["heavy_ok"], s
            assert sw.first_after(off, "ingest-kalshi", 0) > 55, s       # the 1-h starve rule at best (seed 2: 59.9)
            k1, mf = sw.first_after(on, "ingest-kalshi", 0), sw.first_after(on, "model-forward", 0)
            assert k1 < 21 and mf == pytest.approx(sw.first_after(off, "model-forward", 0) + k_run, abs=0.05), s
            for n in ("ui-snapshots-nba", "ui-snapshots-nfl"):
                assert sw.gap_after(on, n, 0) <= sw.gap_after(off, n, 0) + k_run + 0.05, (s, n)
            for n in ("ingest-nba", "ingest-nfl"):
                assert sw.gap_after(on, n, 0) <= 31.0, (s, n)         # inside the 1212 carry bar (35 / 40)
    finally:
        mp.undo()


# --------------------------------------------------------------------------------------------------- alert
def _ops_k(sports, enabled=True, now=None):
    now = now or time.time()
    return ({"kalshi_pacing": {"state": "observed", "hold_s": 0, "props": {"state": "partial", "sports": sports}}},
            {"ingest-kalshi": {"enabled": enabled, "starts": 0, "queued_since": now - 2000}})


def test_kalshi_props_stale_alert():
    now = 1_797_748_229.0
    sports = {"nba": {"last_series_ok": now - 14_447, "attempted": now - 14_447, "series": 10, "latest_ok": 9},
              "nfl": {"last_series_ok": now - 5_626, "attempted": now - 5_620, "series": 10, "latest_ok": 6}}
    o, jobs = _ops_k(sports, now=now)
    out = service.kalshi_alerts(o, jobs, now=now)
    assert [a["detail"]["league"] for a in out] == ["nba"]          # the live 06:30Z state: NBA 4 h, NFL 94 min
    a = out[0]
    assert a["code"] == "kalshi_props_stale" and a["level"] == "warn"
    assert a["detail"]["last_series_ok_age_s"] == 14_447 and a["detail"]["limit_s"] == 7200.0
    sports["nfl"]["last_series_ok"] = None                          # never read OK -> stale too
    assert [x["detail"]["league"] for x in service.kalshi_alerts(o, jobs, now=now)] == ["nba", "nfl"]


def test_kalshi_props_stale_alert_quiet_cases(monkeypatch):
    now = 1_797_748_229.0
    fresh = {"nba": {"last_series_ok": now - 60, "series": 10}}
    assert service.kalshi_alerts(*_ops_k(fresh, now=now), now=now) == []
    old = {"nba": {"last_series_ok": now - 99_999, "series": 10}}
    assert service.kalshi_alerts(*_ops_k(old, enabled=False, now=now), now=now) == []     # job off
    assert service.kalshi_alerts(*_ops_k({"nba": {"last_series_ok": now - 99_999, "series": 0}}, now=now),
                                 now=now) == []                      # no series known
    for junk in (None, "x", {"props": "x"}, {"props": {"sports": ["nba"]}}):
        assert service.kalshi_alerts({"kalshi_pacing": junk}, {"ingest-kalshi": {"enabled": True}}, now=now) == []
    monkeypatch.setenv("SPORTS_ALERT_KALSHI_PROPS_STALE_S", "0")
    assert service.kalshi_alerts(*_ops_k(old, now=now), now=now) == []
    monkeypatch.setenv("SPORTS_ALERT_KALSHI_PROPS_STALE_S", "100000")
    assert service.kalshi_alerts(*_ops_k(old, now=now), now=now) == []


def test_kalshi_alert_is_part_of_alerts(monkeypatch):
    seen = []
    monkeypatch.setattr(service, "kalshi_alerts", lambda o, jobs: seen.append(jobs) or [
        {"level": "warn", "code": "kalshi_props_stale", "detail": {}}])
    o = {"flags": {"SPORTS_INGEST": False}, "scheduler": {"jobs": {}}, "feeds": {}, "rss_mb": 1, "rss_max_mb": 400,
         "service": {"requests": 0, "rejected_busy": 0, "errors_5xx": 0}, "db_pool": {}}
    assert "kalshi_props_stale" in {a["code"] for a in service.alerts(o)} and seen


# --------------------------------------------------------------------------------------------------- fixture
@pytest.fixture
def mini(monkeypatch, tmp_path):
    made = []

    def make(mod, names, run_s, **kw):
        m = sw.Mini(mod, monkeypatch, tmp_path / f"m{len(made)}", names, run_s, **kw)
        made.append(m)
        return m
    yield make
    for m in made:
        try:
            m.close()
        except Exception:                                   # noqa: BLE001 - closed inside the test
            pass


def test_overdue_deferred_turn_only_after_gate_and_short_success(mini, monkeypatch):
    m = mini(scheduler, set(KT_RUN), KT_RUN, flags={})
    monkeypatch.delenv("SPORTS_SCHED_KALSHI_TURN", raising=False)
    k, f = "ingest-kalshi", "model-forward"
    t = _due(m, k, f)
    job = scheduler.JOBS[k]
    job.update(rate_deferred=True, last_exit={"code": 0})
    turn = m.sch._kalshi_before
    assert not turn(f, {k, f}, t+119)
    assert not turn(f, {f}, t+121)
    monkeypatch.setenv("SPORTS_SCHED_KALSHI_TURN", "0")
    assert not turn(f, {k, f}, t+121)
    monkeypatch.delenv("SPORTS_SCHED_KALSHI_TURN")
    job["recent_ran_s"] = [61]
    assert not turn(f, {k, f}, t+121)
    job["recent_ran_s"] = [32]
    assert turn(f, {k, f}, t+121)
    assert job["kalshi_turns"] == 1
