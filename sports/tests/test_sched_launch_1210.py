"""sched-launch-1210 (SPORTS_SCHED_LAUNCH_1210, default ON, rollback "0" = the old scheduler exactly).

Live 2026-12-10 23:00Z - 2026-12-11 00:50Z (0262f17f, sports admin/ops, tonight's NBA + NFL slate): ingest-nba / ingest-nfl
sat queued 14-50 min (deferred held / exclusive_running / heavy_slot / drain) behind model-forward (EXCLUSIVE, 843-900 s),
archive-verify (canonical lock, 1,683-1,751 s), results-ledger / results-public and the board builds; PrizePicks /
Underdog reads went 45-70 min old and ui-snapshots-nba hit its 420 s timeout. sched_sim.LIVE_1211_RUN_S is that night's
longest recent run per job (model-forward / books / results-ledger modelled just past their kills).

Measured on that table (6 h, both leagues hot: NBA collector every 180 s, NFL 300 s; seeds 1118 / 2-6), OFF -> ON:
  NBA board age from its last good build's FINISH (what the hub now measures, built_at)   88-90 -> 27.2-29.4 min
  share of the slate that board is over 30 min old                                         31-33% -> 0%
  NFL board, same measure                                                                   60-61 -> 26.8-28.4 min,
                                                                                           42.9 on seed 5 (unmet there)
  pick'em collectors' starts per league                                                    8-9 -> 21-25
  their longest start-to-start gap                                                         82-89 -> 35-48 min
  age of the pick'em read the NBA board carries, longest                                   118-119 -> 45-61 min
  share of the slate that read is over 30 min old (the hub's new source rule hides it)    69-83% -> 33-56% (NBA),
                                                                                           65-80% -> 15-39% (NFL)
COSTS (seeds 1118 / 2 / 3 in this file's replay): settle 6-7 -> 4-5 starts, its longest gap 86 -> 106-113 min (it
shares the canonical lock with the collectors, which now run 2.5x as often and are never held behind it); model-forward
8 -> 6-7 starts (it waits for one bounded pass of the collectors / builds).
The brief's "a collector at least every ~5 min" is NOT reached on this table and cannot be by ordering: both collectors
share the canonical store lock with settle / history / Kalshi / the archive, and neither a collector (320 MB, with the
light jobs) nor the NBA build (640) fits beside model-forward (850) in the 1,200 MB child budget, so model-forward's
900 s runs (all killed at the timeout that night) are a floor on both gaps.
The tests below pin what the change does reach, with margin, and every safety property of the earlier replays: memory
never over the child budget, every job runs, settle / model-forward keep their starts within a bound."""
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

from sports import scheduler
from sports.tests import sched_sim as sim

SEEDS = (1118, 2, 3)
WARM_S = 1800                       # measured after the first 30 min (the boot stagger)
ROOT = Path(__file__).resolve().parents[2]


def _metrics(r, lg):
    """-> (board age from the last good build's finish, longest; the same from its start (as_of); the age of the
    collector read that board carried, longest; the collector's longest start-to-start gap) in minutes, after WARM_S."""
    end = r["end"]
    b_st = r["starts"].get(f"ui-snapshots-{lg}", [])
    c_ok = [t for t, c in r["ends"].get(f"ingest-{lg}", []) if c == 0]
    builds = []
    for t, c in r["ends"].get(f"ui-snapshots-{lg}", []):
        if c == 0:
            s = max(x for x in b_st if x <= t)
            builds.append((s, t, max([x for x in c_ok if x <= s], default=None)))

    def worst(fn):
        w = 0.0
        for i, (s, e, src) in enumerate(builds):
            nxt = builds[i + 1][1] if i + 1 < len(builds) else end
            if nxt >= WARM_S:
                v = fn(s, e, src, nxt)
                w = max(w, v if v is not None else 0.0)
        return w / 60
    built = worst(lambda s, e, src, nxt: nxt - e)
    as_of = worst(lambda s, e, src, nxt: nxt - s)
    src = worst(lambda s, e, src, nxt: None if src is None else nxt - src)
    cs = [x for x in r["starts"].get(f"ingest-{lg}", []) if x >= WARM_S]
    gap = max((b - a for a, b in zip(cs, cs[1:] + [end])), default=end) / 60
    return built, as_of, src, gap


def _replay(mp, mod, flag, seed, run_s=None):
    mp.setenv("SPORTS_SCHED_LAUNCH_1210", flag)
    mp.setenv("SPORTS_COLLECTOR_LANE", "1")
    mp.setenv("SPORTS_SCHED_YIELD_AGING", "1")
    for k in ("SPORTS_JOB_YIELD_MAX_S", "SPORTS_JOB_EXCL_DRAIN_S", "SPORTS_JOB_UI_SNAPSHOTS_NBA_TIMEOUT_S"):
        mp.delenv(k, raising=False)
    mp.setattr(mod, "_service_draining", lambda: False)
    import random as stdlib_random
    mp.setattr(mod, "LANE_RANDOM", stdlib_random.Random(seed))
    return sim.simulate(mod, hours=6, seed=seed, env=sim.LIVE_1211_ENV, run_s=run_s or sim.LIVE_1211_RUN_S,
                        cadence=sim.LIVE_1211_CADENCE, warm=True, first_settle_post_s=104)


@pytest.fixture(scope="module")
def mp():
    m = pytest.MonkeyPatch()
    yield m
    m.undo()


@pytest.fixture(scope="module")
def tonight(mp):
    off = {s: _replay(mp, scheduler, "0", s) for s in SEEDS}
    on = {s: _replay(mp, scheduler, "1", s) for s in SEEDS}
    for label, rr in (("off", off), ("on", on)):
        for s, r in rr.items():
            print(f"\n{label} {s}: " + " | ".join(
                "{} built {:.1f} as_of {:.1f} src {:.1f} gap {:.1f} starts {}".format(
                    lg, *_metrics(r, lg), len(r["starts"].get(f"ingest-{lg}", []))) for lg in ("nba", "nfl")))
    return off, on


# --------------------------------------------------------------------------------------------- tonight's replay
def test_flag_off_reproduces_tonights_starvation(tonight):
    off, _ = tonight
    for s in SEEDS:
        for lg in ("nba", "nfl"):
            built, _, src, gap = _metrics(off[s], lg)
            assert gap >= 60 and src >= 60, (s, lg, gap, src)               # live: sources 45-70 min unread
        assert _metrics(off[s], "nba")[0] >= 60                             # live: NBA board > 30 min, lines blanked


def test_the_nba_board_stays_under_30_min_from_its_last_build(tonight):
    """The hub's snapshot rule (workspace_sports STALE_S 30 min, measured from built_at with the flag on)."""
    _, on = tonight
    for s in SEEDS:
        assert _metrics(on[s], "nba")[0] <= 30, (s, _metrics(on[s], "nba"))


def test_collectors_run_twice_as_often_and_their_gap_is_bounded(tonight):
    off, on = tonight
    for s in SEEDS:
        for lg in ("nba", "nfl"):
            n_on, n_off = len(on[s]["starts"][f"ingest-{lg}"]), len(off[s]["starts"][f"ingest-{lg}"])
            assert n_on >= 2 * n_off and n_on >= 18, (s, lg, n_on, n_off)     # 6 h: at least one every 20 min
            assert _metrics(on[s], lg)[3] <= 50, (s, lg, _metrics(on[s], lg))   # measured 35-47 (OFF 83-90)
            assert _metrics(on[s], lg)[2] < _metrics(off[s], lg)[2] - 30     # the read the board carries: 30+ min newer


def test_memory_and_every_other_job_hold(tonight):
    """Budget 1,200 MB (lane caps on top: 1,200 + 144), every enabled job runs. settle and model-forward lose turns (the
    cost stated in the module docstring) but keep running: settle at least every 2 h, model-forward at least 6 runs."""
    off, on = tonight
    for s in SEEDS:
        r = on[s]
        assert r["reserved_ok"] and r["heavy_ok"]
        assert r["stats"]["peak_reserved_mb"] <= 1200 and r["stats"]["peak_declared_mb"] <= 1200 + 144
        for n in r["waits"]:
            assert r["starts"].get(n), (s, n)
        assert len(r["starts"]["model-forward"]) >= 6, s
        assert len(r["starts"]["settle"]) >= 4 and r["max_gap"]["settle"] <= 120 * 60, (s, r["max_gap"]["settle"])
    # lights: tonight they wait on the budget beside model-forward with the flag off too (worst 3-7 min per seed); the
    # light reserve keeps the mean of the per-seed worst within 2 min of OFF (measured 317 -> 415 s)
    lights = ("picks-ingest", "slips-ingest", "picks-settle", "slips-settle", "books")
    worst = lambda rr: sum(max(r["waits"].get(n, 0) for n in lights) for r in rr.values()) / len(rr)
    assert worst(on) <= worst(off) + 120, (worst(on), worst(off))


def test_nba_builds_finish_under_the_new_timeout(mp):
    """418 s builds (tonight) - and a slower 560 s one - finish under 600 s; with the flag off 560 s is killed at 420."""
    rs = dict(sim.LIVE_1211_RUN_S, **{"ui-snapshots-nba": 560})
    on, off = _replay(mp, scheduler, "1", 1118, run_s=rs), _replay(mp, scheduler, "0", 1118, run_s=rs)
    assert all(c == 0 for _, c in on["ends"]["ui-snapshots-nba"])
    assert all(c == "timeout" for _, c in off["ends"]["ui-snapshots-nba"])


# ------------------------------------------------------------------------------------------------ flag OFF = 0262f17f
def _old_scheduler():
    try:
        src = subprocess.run(["git", "show", "0262f17f:sports/scheduler.py"], cwd=ROOT, capture_output=True,
                             text=True, check=True, encoding="utf-8").stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("git history with 0262f17f not available")
    spec = importlib.util.spec_from_loader("sports._scheduler_0262f17f", loader=None)
    mod = importlib.util.module_from_spec(spec)
    mod.__package__ = "sports"
    sys.modules[spec.name] = mod
    exec(compile(src, "scheduler_0262f17f.py", "exec"), mod.__dict__)
    return mod


@pytest.mark.parametrize("seed", (1118, 2))
def test_flag_off_starts_are_identical_to_0262f17f(mp, seed, monkeypatch):
    monkeypatch.setenv("SPORTS_SCHED_CATCHUP_1222", "0")  # compare the original policy
    old = _old_scheduler()
    a = _replay(mp, old, "0", seed)
    b = _replay(mp, scheduler, "0", seed)
    assert a["starts"] == b["starts"]
    assert {k: v["timeout_s"] for k, v in a["specs"].items()} == {k: v["timeout_s"] for k, v in b["specs"].items()}


# ---------------------------------------------------------------------------------------------------- job table
def _table(monkeypatch, **env):
    base = {"SPORTS_MEMORY_MB": "2048", "SPORTS_CHILD_BUDGET_MB": "1200", "SPORTS_LEAGUES": "nba nfl",
            "SPORTS_MAX_HEAVY": "", "SPORTS_HEAVY_SLOTS": "", "SPORTS_BOOKS_JOB": "1"}
    base.update(env)
    for k, v in base.items():
        if v == "":
            monkeypatch.delenv(k, raising=False)
        else:
            monkeypatch.setenv(k, v)
    for k in ("SPORTS_JOB_UI_SNAPSHOTS_NBA_TIMEOUT_S", "SPORTS_JOB_UI_SNAPSHOTS_NFL_TIMEOUT_S", "SPORTS_JOB_INGEST_NBA_CAP_MB", "SPORTS_JOB_SETTLE_TIMEOUT_S"):
        if k not in env:
            monkeypatch.delenv(k, raising=False)
    return scheduler.default_jobs()


def test_flag_on_table(monkeypatch):
    J = _table(monkeypatch, SPORTS_SCHED_LAUNCH_1210="")                    # unset = on
    assert J["ui-snapshots-nba"]["timeout_s"] == 600 and J["ui-snapshots-nfl"]["timeout_s"] == 600
    for lg in ("nba", "nfl"):
        c = J[f"ingest-{lg}"]
        assert c["cls"] == scheduler.HEAVY and c["slotless"] and c["cap_mb"] == 320
        assert not c.get("beside_exclusive")                                # never beside model-forward
        assert c["urgent_after_s"] == 60 and c["prio"] == 1
    assert J["ui-snapshots-nba"]["cap_mb"] + J["ingest-nba"]["cap_mb"] <= 1200 - 240   # a collector beside the NBA build
    assert J["archive-verify"]["locks"] == ("archive",)
    assert "urgent_after_s" not in J["prebuilt"]


def test_new_nfl_limit_still_obeys_an_explicit_override(monkeypatch):
    j = _table(monkeypatch, SPORTS_SCHED_LAUNCH_1210="", SPORTS_JOB_UI_SNAPSHOTS_NFL_TIMEOUT_S="498")
    assert j["ui-snapshots-nfl"]["timeout_s"] == 498
    assert j["ui-snapshots-nba"]["timeout_s"] == 600


def test_flag_off_table_and_starter_unchanged(monkeypatch):
    J = _table(monkeypatch, SPORTS_SCHED_LAUNCH_1210="0")
    assert J["ui-snapshots-nfl"]["timeout_s"] == 420
    assert J["ui-snapshots-nba"]["timeout_s"] == 420 and J["ingest-nba"]["cap_mb"] == 540
    assert not J["ingest-nba"].get("slotless") and J["archive-verify"]["locks"] == ("canonical", "archive")
    S = _table(monkeypatch, SPORTS_SCHED_LAUNCH_1210="1", SPORTS_MEMORY_MB="512", SPORTS_CHILD_BUDGET_MB="")
    assert S["ingest-nba"]["cls"] == scheduler.EXCLUSIVE and not S["ingest-nba"].get("slotless")
    assert S["ui-snapshots-nba"]["timeout_s"] == 240


def test_every_timeout_is_env_overridable_with_either_flag(monkeypatch):
    for flag in ("0", "1"):
        J = _table(monkeypatch, SPORTS_SCHED_LAUNCH_1210=flag, SPORTS_JOB_UI_SNAPSHOTS_NBA_TIMEOUT_S="700",
                   SPORTS_JOB_SETTLE_TIMEOUT_S="1600", SPORTS_JOB_INGEST_NBA_CAP_MB="400")
        assert J["ui-snapshots-nba"]["timeout_s"] == 700 and J["settle"]["timeout_s"] == 1600
        assert J["ingest-nba"]["cap_mb"] == 400                             # the cap env still wins over the 320


def test_the_flag_defaults_on():
    assert scheduler.launch_1210_on({}) is True
    assert scheduler.launch_1210_on({"SPORTS_SCHED_LAUNCH_1210": "0"}) is False
    assert scheduler.launch_1210_on({"SPORTS_SCHED_LAUNCH_1210": "off"}) is False
