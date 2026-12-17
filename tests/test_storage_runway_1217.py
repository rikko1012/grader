"""speed-storage-1217: days-left checks, the raised write stops and the LoL write-ahead-log trim."""
import subprocess
import sys
from collections import namedtuple
from contextlib import closing
from pathlib import Path

import pytest

import storage_runway as web
from forecast_feedback import storage_runway as sr

ROOT = Path(__file__).resolve().parents[1]
DAY, T0 = 86400.0, 1797465600.0


def history(values, step=3600.0, name="disk"):
    return [[T0 + i * step, {name: v}] for i, v in enumerate(values)]


def test_rate_is_the_median_day_so_one_jump_or_cleanup_does_not_move_it():
    steady = [1000 + 10 * h / 24 * 1.0 for h in range(24 * 6 + 1)]
    assert sr.mb_per_day(history(steady), "disk") == pytest.approx(10, abs=.05)
    jump = [v + (500 if h > 80 else 0) for h, v in enumerate(steady)]
    cleanup = [v - (700 if h > 80 else 0) for h, v in enumerate(steady)]
    assert sr.mb_per_day(history(jump), "disk") == pytest.approx(10, abs=.05)
    assert sr.mb_per_day(history(cleanup), "disk") == pytest.approx(10, abs=.05)


def test_no_rate_under_a_day_of_samples():
    rows = history([1, 2, 3])
    assert sr.mb_per_day(rows, "disk") is None
    assert sr.check(rows, {"disk": (100, "x")})["disk"]["state"] == "ok"
    assert sr.check(rows, {"disk": (3.1, "x")})["disk"]["state"] == "page"          # the share rule needs no history


@pytest.mark.parametrize("limit,state", [(1000, "ok"), (250, "warn"), (110, "page")])
def test_states_follow_days_left(limit, state):
    rows = history([10 * h / 24 for h in range(24 * 5 + 1)])                          # 50 MB now, 10 MB a day
    r = sr.check(rows, {"disk": (limit, "feeds")})["disk"]
    assert r["state"] == state and r["days_left"] == pytest.approx((limit - 50) / 10, abs=.1)
    assert sr.alerts({"disk": r}) == ([] if state == "ok" else [
        {"level": state, "code": "storage_runway", "detail": dict(r, store="disk")}])


def test_samples_are_hourly_bounded_and_survive_a_damaged_file(tmp_path):
    p = tmp_path / sr.FILE
    for i in range(0, int(12 * DAY), 1800):
        rows = sr.record(p, {"disk": i, "none": None}, T0 + i)
    saved = sr.load(p)
    assert len(saved) <= 24 * sr.KEEP_DAYS + 1 and "none" not in saved[0][1]
    assert min(b[0] - a[0] for a, b in zip(saved, saved[1:])) >= sr.EVERY_S
    assert rows[-1] == [T0 + i, {"disk": i}]                                          # the current size, not the last sample
    p.write_text("{broken")
    assert sr.record(p, {"disk": 5}, T0)[-1][1] == {"disk": 5} and sr.load(p)


def test_a_disk_that_cannot_be_written_still_gives_the_check(tmp_path):
    rows = sr.record(tmp_path / "missing" / sr.FILE, {"disk": 99}, T0)
    assert sr.check(rows, {"disk": (100, "x")})["disk"]["state"] == "page"


def test_website_reads_the_real_write_stops(tmp_path, monkeypatch):
    import shutil
    from forecast_feedback import opportunity as op
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda p: usage(1000 * 1048576, 400 * 1048576, 600 * 1048576))
    (tmp_path / op.FILE).write_bytes(b"x" * 2048)
    rows, sizes = web.website(tmp_path, tmp_path / "lol", tmp_path / "dota", T0)
    import comparison
    assert rows["disk"]["limit_mb"] == 1000 - comparison.DISK_FLOOR_MB
    assert rows["trials_cs2"]["limit_mb"] == pytest.approx(op.CAP * .8 / 1048576, abs=.1)
    assert "trials_lol" not in rows and set(rows) <= set(sizes)


def test_trial_journal_limit_is_raised_without_renaming_a_trial():
    """The version string of a trial hashes opportunity.py's bytes: the raise must not touch them."""
    code = ("from forecast_feedback import opportunity as op; import forecast_feedback.opportunity as o2;"
            "print(op.CAP, op.version('x', op.__file__))")

    def run(mb):
        env = dict(__import__("os").environ, SCOUT_TRIAL_JOURNAL_MB=mb)
        return subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, check=True).stdout.split()
    old, new, bad, small = run("0"), run(""), run("junk"), run("1")
    assert int(old[0]) == int(small[0]) == 48 * 1024**2 and int(new[0]) == int(bad[0]) == 512 * 1024**2
    assert old[1] == new[1]


def test_full_old_journal_takes_new_pairs_again(tmp_path, monkeypatch):
    from forecast_feedback import opportunity as op
    start = op.ts(op.REGISTERED) + 10 * DAY

    def row(i):
        return op.prediction(sport="cs2", event="e", player=str(i), stat="kills", period="m12", platform="p", offer=str(i), revision="r",
                             line=1.5, base=2.0, model="m", variant="v", baseline_at=op.iso(start - 100), known=op.iso(start - 90),
                             start=op.iso(start), ref=str(i), result=op.estimate(2.0))
    clock = lambda: start - 60
    monkeypatch.setattr(op, "CAP", 48 * 1024**2)
    assert op.write(tmp_path, [row(1)], clock=clock, budget=30)["forecast"] == 1
    size = (tmp_path / op.FILE).stat().st_size
    monkeypatch.setattr(op, "CAP", int(size / .8))                                   # the state the live file had reached
    assert op.write(tmp_path, [row(2)], clock=clock, budget=30).get("reserve_full") == 1
    monkeypatch.setattr(op, "CAP", 512 * 1024**2)
    assert op.write(tmp_path, [row(2)], clock=clock, budget=30)["forecast"] == 1
    with closing(op.reader(tmp_path)) as con:
        assert con.execute("SELECT count(*) FROM pairs").fetchone()[0] == 2


def test_ev_log_days_are_kept_unless_switched_back(tmp_path, monkeypatch):
    import workspace_ev_log as wl
    wl.configure(tmp_path)
    try:
        old = tmp_path / "ev-20200101.jsonl"
        for flag, kept in (("1", True), ("0", False)):
            monkeypatch.setenv("SCOUT_EV_LOG_KEEP", flag)
            old.write_text("{}\n")
            monkeypatch.setitem(wl._STATE, "last_prune", 0.0)
            wl._write([("ev", T0, {"id": 1})])
            assert old.exists() is kept
        monkeypatch.setenv("SCOUT_EV_LOG_KEEP", "1")
        monkeypatch.setattr(wl, "MAX_TOTAL_BYTES", 1)                                # the size rule is unchanged
        old.write_text("{}\n")
        monkeypatch.setitem(wl._STATE, "last_prune", 0.0)
        wl._write([("ev", T0, {"id": 1})])
        assert not old.exists()
    finally:
        wl.configure(None)
