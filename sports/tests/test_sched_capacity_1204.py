"""sched-capacity-1204: bounded archive-verify slices (SPORTS_ARCHIVE_VERIFY_BUDGET_S, DEFAULT OFF, rollback "0").

Live 2026-12-04 (ops GETs 22:06-22:14Z, 7cdff8fa): archive-verify's three recorded runs were 1,800.0 / 1,800.2 /
1,800.1 s - all killed at timeout_s 1,800. `python -m sports.archive verify` re-read all ~3,430 manifest files with no
budget or resume and stamped verified_at only after a clean full pass, so verification never completed while each run held
the 'canonical' lock (ingest-nba / -nfl / -kalshi, settle, history, archive) and 'archive' for 30 min. every_s 86,400 is
not persisted, so it is due 29 s after each boot and 'starved' (urgent) at 3,600 s overdue: a 30-min canonical block
~1-1.6 h after every deploy and once a day.

With the flag (e.g. "300") the scheduler appends `--time-budget-s 300` to the archive-verify argv and NOTHING else changes
in the scheduler; the worker verifies one slice (never-verified / oldest-verified files first, each good file stamped on
its own, no new file after the budget). Unset / "0" / garbage: argv and admission exactly as on main (tests below).

Replay (sched_sim, 6 h, yield aging + collector lane ON = the shipped defaults, seeds 1118 / 2-12, LIVE_1204 longest-run
and typical tables; the sim ends a budgeted archive-verify child at its budget). Mean over seeds, worst lateness, flag
off -> on (minutes):
  longest-run table: ingest-nba 47.1 -> 28.6, ingest-nfl 46.9 -> 30.3, settle 36.2 -> 27.6, history 80.6 -> 66.9,
    model-report 127.4 -> 107.9, settle-post 96.6 -> 89.1, model-forward 27.9 -> 27.4; boards / prebuilt -1.5 to -2.2;
  typical table: ingest-nba 39.6 -> 25.8, ingest-nfl 43.3 -> 25.9, settle 39.9 -> 25.8, history 62.6 -> 43.9,
    model-forward 24.4 -> 21.3; boards / prebuilt -1.1 to -3.7 - BUT model-report 99.6 -> 112.7 (its longest gap 150.7 ->
    136.6, starts 2.3 -> 2.5) and settle-post 58.4 -> 64.2 get LATER there (two of the five target jobs on that table).
No member-facing job (board builds, prebuilt, every urgent_after_s job) is worse on the mean on either table, in the warm
arm (recent run 300 s) or the cold one (the first boot: recent run still 1,800 s, the child runs the slice). Over +5 min,
all non-member and named below: grades-daily's longest gap +302.5 s (longest-run table), settle-post (typical, 2 x
bound as in sched-1204), model-report's lateness (typical). Memory unchanged: peak_declared 1,338 <= 1,200 + 144 MB.

NOT shown here: that a real slice fits 300 s (the per-file read rate is unmeasured), the 24-h one-slice-a-day replay; it
does not explain the 22:04Z reading (archive-verify had 0 starts then) and does not change the steady heavy-slot /
canonical shortfall - archive-verify starts once per 6 h at the same time in both arms, only its hold is shorter."""
import statistics
import types

import pytest

from sports import archive, scheduler
from sports.tests import sched_sim as sim
from sports.tests.test_archive import NOW, world  # noqa: F401  (fixture)

SEEDS = (1118, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12)
BOUND_S = 300
BOARDS = ("ui-snapshots-nba", "ui-snapshots-nfl", "prebuilt")
FLAG = "SPORTS_ARCHIVE_VERIFY_BUDGET_S"
BASE_ARGV = ["-m", "sports.archive", "verify"]


# --------------------------------------------------------------------------------------------- the flag / rollback
def _jobs(monkeypatch, value):
    for k, v in sim.prod_env(sim.LIVE_1118_ENV).items():
        if v == "":
            monkeypatch.delenv(k, raising=False)
        else:
            monkeypatch.setenv(k, v)
    if value is None:
        monkeypatch.delenv(FLAG, raising=False)
    else:
        monkeypatch.setenv(FLAG, value)
    return scheduler.default_jobs()


def test_the_flag_defaults_off_and_reads_only_a_positive_whole_number():
    assert scheduler.archive_verify_budget_s({}) == 0
    for v in ("", "0", " 0 ", "-5", "abc", "1.5"):
        assert scheduler.archive_verify_budget_s({FLAG: v}) == 0, v
    assert scheduler.archive_verify_budget_s({FLAG: "300"}) == 300
    assert scheduler.archive_verify_budget_s({FLAG: " 120 "}) == 120


@pytest.mark.parametrize("value", ["0", "", "-1", "off"])
def test_rollback_values_give_mains_job_table_exactly(monkeypatch, value):
    base = _jobs(monkeypatch, None)
    assert base["archive-verify"]["argv"][1:] == BASE_ARGV                  # main's argv
    assert _jobs(monkeypatch, value) == base


def test_flag_on_changes_only_the_archive_verify_argv(monkeypatch):
    base = _jobs(monkeypatch, None)
    on = _jobs(monkeypatch, "300")
    assert set(on) == set(base)
    for n in base:
        if n != "archive-verify":
            assert on[n] == base[n], n
    a, b = dict(on["archive-verify"]), dict(base["archive-verify"])
    assert a.pop("argv")[1:] == BASE_ARGV + ["--time-budget-s", "300"]
    b.pop("argv")
    assert a == b                                   # cadence, timeout, cap, class, prio, locks unchanged


def _replay(mp, seed, table, budget=None, av_run_s=None, hours=6):
    mp.setenv("SPORTS_SCHED_YIELD_AGING", "1")
    mp.setenv("SPORTS_COLLECTOR_LANE", "1")
    mp.delenv("SPORTS_JOB_YIELD_MAX_S", raising=False)
    mp.delenv("SPORTS_JOB_EXCL_DRAIN_S", raising=False)
    mp.setattr(scheduler, "_service_draining", lambda: False)
    import random as stdlib_random
    mp.setattr(scheduler, "LANE_RANDOM", stdlib_random.Random(seed))
    rs = dict(sim.LIVE_1204_RUN_S if table == "worst" else sim.LIVE_1204_TYPICAL_RUN_S)
    if av_run_s is not None:
        rs["archive-verify"] = av_run_s
    env = dict(sim.LIVE_1118_ENV, **({FLAG: budget} if budget is not None else {}))
    return sim.simulate(scheduler, hours=hours, seed=seed, env=env, run_s=rs, cadence=sim.LIVE_1204_CADENCE, warm=True,
                        first_settle_post_s=rs["settle-post"])


def _trace(r):
    return (r["starts"], r["ends"], {n: (j.get("deferred_by"), j.get("late_max_s")) for n, j in r["jobs"].items()})


@pytest.mark.parametrize("seed", [1118, 7])
def test_flag_0_admission_is_identical_and_the_flag_alone_moves_no_decision(monkeypatch, seed):
    """'0' = unset, start for start. With the flag ON but every child running exactly as long (archive-verify 210 s, under
    the budget) the timeline is identical too: no admission rule reads it; only the child's shorter run moves anything."""
    unset = _replay(monkeypatch, seed, "worst")
    assert _trace(_replay(monkeypatch, seed, "worst", budget="0")) == _trace(unset)
    a = _replay(monkeypatch, seed, "worst", av_run_s=210)
    b = _replay(monkeypatch, seed, "worst", budget="300", av_run_s=210)
    assert b["specs"]["archive-verify"]["argv"][-2:] == ["--time-budget-s", "300"]
    assert _trace(b) == _trace(a)


# ---------------------------------------------------------------------------------- replays on the live job table
@pytest.fixture(scope="module")
def mp():
    m = pytest.MonkeyPatch()
    yield m
    m.undo()


@pytest.fixture(scope="module", params=["worst", "typical"])
def runs(request, mp):
    t = request.param
    base = {s: _replay(mp, s, t) for s in SEEDS}
    warm = {s: _replay(mp, s, t, budget="300", av_run_s=300) for s in SEEDS}     # recent run already the slice
    cold = {s: _replay(mp, s, t, budget="300") for s in SEEDS}                   # first boot: recent run still 1,800 s
    late = lambda rr, n: statistics.mean(r["jobs"][n]["late_max_s"] or 0 for r in rr.values()) / 60
    for n in ("ingest-nba", "ingest-nfl", "settle", "history", "model-forward", "model-report", "settle-post") + BOARDS:
        print(f"\n{t} {n:18} late {late(base, n):6.1f} -> {late(warm, n):6.1f} (cold {late(cold, n):6.1f}) min", end="")
    return t, base, warm, cold


late = lambda rr, n: statistics.mean(r["jobs"][n]["late_max_s"] or 0 for r in rr.values())
gap = lambda rr, n: statistics.mean(r["max_gap"][n] for r in rr.values())
nstarts = lambda rr, n: statistics.mean(len(r["starts"].get(n, [])) for r in rr.values())


def _member(rr):
    specs = next(iter(rr.values()))["specs"]
    return sorted(set(BOARDS) | {n for n, s in specs.items() if s.get("urgent_after_s")})


def test_the_slice_runs_once_at_the_same_time_and_ends_at_its_budget(runs):
    table, base, warm, cold = runs
    for s in SEEDS:
        for rr in (warm, cold):
            assert rr[s]["specs"]["archive-verify"]["argv"][-2:] == ["--time-budget-s", "300"]
            assert rr[s]["starts"]["archive-verify"] == base[s]["starts"]["archive-verify"], (table, s)
            (t0,), ((t1, code),) = rr[s]["starts"]["archive-verify"], rr[s]["ends"]["archive-verify"]
            assert code == 0 and t1 - t0 <= 301, (table, s)                    # never the 1,800 s kill
        assert "--time-budget-s" not in base[s]["specs"]["archive-verify"]["argv"]


def test_member_facing_jobs_are_never_worse_on_the_mean(runs):
    table, base, warm, cold = runs
    member = _member(base)
    assert {"ingest-nba", "ingest-nfl", "settle", "prebuilt", "ui-snapshots-nba", "ui-snapshots-nfl"} <= set(member)
    for rr in (warm, cold):
        for n in member:
            assert late(rr, n) <= late(base, n), (table, n, late(rr, n) / 60, late(base, n) / 60)
            assert gap(rr, n) <= gap(base, n), (table, n, gap(rr, n) / 60, gap(base, n) / 60)
            assert nstarts(rr, n) >= nstarts(base, n), (table, n)


def test_the_measured_gain_on_ingest_settle_history(runs):
    """Pins the replay: worst lateness (mean over 12 seeds) at least this many minutes earlier."""
    table, base, warm, _cold = runs
    pins = ({"ingest-nba": 15, "ingest-nfl": 13, "settle": 6, "history": 10, "model-report": 15, "settle-post": 5}
            if table == "worst" else
            {"ingest-nba": 11, "ingest-nfl": 14, "settle": 11, "history": 15, "model-forward": 2})
    for n, m in pins.items():
        assert late(warm, n) <= late(base, n) - 60 * m, (table, n, late(warm, n) / 60, late(base, n) / 60)
    assert late(warm, "model-forward") <= late(base, "model-forward")


def test_every_other_job_within_bounds_and_the_named_exceptions(runs):
    """+5 min (mean worst lateness / longest gap) for every job, except, named: grades-daily's longest gap on the
    longest-run table (+302.5 s: at the bound, +360 s allowed); on the typical table settle-post (+347 s late, 2 x bound
    as in sched-1204) and model-report's lateness (+786 s, at most +900 s - its longest gap shorter and starts not fewer)."""
    table, base, warm, cold = runs
    for rr in (warm, cold):
        for n in base[SEEDS[0]]["waits"]:
            bl = bg = BOUND_S
            if n == "grades-daily":
                bg = 360
            if table == "typical" and n == "settle-post":
                bl = bg = 2 * BOUND_S
            if table == "typical" and n == "model-report":
                bl = 900
                assert gap(rr, n) <= gap(base, n) and nstarts(rr, n) >= nstarts(base, n)
            assert late(rr, n) <= late(base, n) + bl, (table, n, late(rr, n) / 60, late(base, n) / 60)
            assert gap(rr, n) <= gap(base, n) + bg, (table, n, gap(rr, n) / 60, gap(base, n) / 60)


def test_memory_is_unchanged(runs):
    table, base, warm, cold = runs
    for rr in (base, warm, cold):
        for s in SEEDS:
            assert rr[s]["reserved_ok"] and rr[s]["heavy_ok"]
            assert rr[s]["stats"]["peak_reserved_mb"] <= 1200
            assert rr[s]["stats"]["peak_declared_mb"] <= 1200 + 144
    assert max(r["stats"]["peak_declared_mb"] for r in warm.values()) == \
        max(r["stats"]["peak_declared_mb"] for r in base.values())


# ------------------------------------------------------------------------------------------ the worker: verify slices
def _many_files(con, monkeypatch):
    monkeypatch.setattr(archive, "PART_ROWS", 10)
    out = archive.run_pass(con, now=NOW)
    assert out["error"] is None
    n = con.execute("SELECT COUNT(*) FROM archive_files").fetchone()[0]
    assert n >= 5, n
    return n


def _fake_clock(monkeypatch, per_file_s):
    clk = [1000.0]
    real = archive._verify_one

    def one(con, *a):
        assert not con.in_transaction           # no write lock held across a file read (stamps are batched)
        clk[0] += per_file_s
        return real(con, *a)
    monkeypatch.setattr(archive, "time", types.SimpleNamespace(monotonic=lambda: clk[0], time=lambda: clk[0]))
    monkeypatch.setattr(archive, "_verify_one", one)
    return clk


def test_without_a_budget_verify_is_the_full_pass_as_before(world, monkeypatch):
    con = world[0]
    n = _many_files(con, monkeypatch)
    out = archive.verify(con)
    assert set(out) == {"files", "rows", "bad"} and out["files"] == n and out["bad"] == []
    stamps = {r[0] for r in con.execute("SELECT verified_at FROM archive_files")}
    assert len(stamps) == 1 and None not in stamps                           # one UPDATE for every file
    assert archive.verify(con, time_budget_s=0).keys() == out.keys()


def test_a_slice_stops_at_its_budget_and_slices_rotate_through_every_file(world, monkeypatch):
    con = world[0]
    n = _many_files(con, monkeypatch)
    _fake_clock(monkeypatch, 10.0)                                          # 10 s per file, budget 25 s -> 3 files
    seen = []
    for _ in range(-(-n // 3)):
        before = {fid for fid, v in con.execute("SELECT id, verified_at FROM archive_files") if v is None}
        out = archive.verify(con, time_budget_s=25)
        assert out["files"] == out["stamped"] == 3 and out["bad"] == [] and out["total_files"] == n
        assert out["stopped"] == "time budget" and out["remaining"] == n - 3
        after = {fid for fid, v in con.execute("SELECT id, verified_at FROM archive_files") if v is None}
        assert before - after and len(before - after) == min(3, len(before))   # never-verified files first
        seen += sorted(before - after)
    assert sorted(seen) == sorted(r[0] for r in con.execute("SELECT id FROM archive_files"))
    assert con.execute("SELECT COUNT(*) FROM archive_files WHERE verified_at IS NULL").fetchone()[0] == 0
    # next lap: oldest stamp first
    con.execute("UPDATE archive_files SET verified_at = '2026-01-01T00:00:00Z' WHERE id = ?", (seen[-1],))
    con.execute("UPDATE archive_files SET verified_at = '2027-01-01T00:00:00Z' WHERE id = ?", (seen[0],))
    con.commit()
    order = [r[0] for r in con.execute("SELECT id FROM archive_files ORDER BY verified_at IS NOT NULL, verified_at, id")]
    assert order[0] == seen[-1] and order[-1] == seen[0]
    out = archive.verify(con, time_budget_s=5)
    assert out["files"] == 1 and out["stopped"] == "time budget" and out["remaining"] == n - 1


def test_a_bad_file_is_never_stamped_and_the_cli_exits_1(world, monkeypatch, capsys):
    import lzma
    con = world[0]
    _many_files(con, monkeypatch)
    fid, name = con.execute("SELECT id, file FROM archive_files ORDER BY id LIMIT 1").fetchone()
    f = archive.archive_dir() / name
    f.write_bytes(lzma.compress(lzma.decompress(f.read_bytes()) + b'{"rid": 999999999}\n'))
    out = archive.verify(con, time_budget_s=600)
    assert out["stopped"] == "done" and [b["file"] for b in out["bad"]] == [name]
    assert con.execute("SELECT verified_at FROM archive_files WHERE id = ?", (fid,)).fetchone()[0] is None
    assert con.execute("SELECT COUNT(*) FROM archive_files WHERE verified_at IS NULL").fetchone()[0] == 1
    con.commit()
    assert archive.main(["verify", "--time-budget-s", "600"]) == 1
    capsys.readouterr()


def test_the_cli_keeps_pass_at_1200_s_and_verify_full_without_the_option(monkeypatch):
    got = {}
    monkeypatch.setattr(archive, "run_pass", lambda **kw: got.setdefault("pass", kw) and {})
    monkeypatch.setattr(archive, "verify", lambda **kw: got.setdefault("verify", []).append(kw) or {})
    monkeypatch.setenv("SPORTS_INGEST", "1")
    archive.main(["pass"])
    archive.main(["verify"])
    archive.main(["verify", "--time-budget-s", "300"])
    assert got["pass"]["time_budget_s"] == 1200
    assert got["verify"] == [{"time_budget_s": None}, {"time_budget_s": 300}]
