"""One ordinary due turn on a pre-receipt table. All clocks and replies are synthetic."""
import json

import pytest

from sports import kalshi_cycle as cycle, net, scheduler as sched
from sports.tests.test_kalshi_cycle_1213 import clock, pace_clock  # noqa: F401

K, MODEL = "ingest-kalshi", "model-forward"
OK, CHECKED, DUE = 1798263278.1, 1798274875.158, 1798275806.8
BOOT, TURN = 1798278649.4, 1798279370.


@pytest.fixture
def old(clock, tmp_path, monkeypatch):
    for key in ("SPORTS_API", "SPORTS_SCHED_TABLE", "SPORTS_SCHED_CATCHUP_1222"):
        monkeypatch.setenv(key, "1")
    monkeypatch.delenv("SPORTS_SCHED_KALSHI_TURN", raising=False)
    monkeypatch.setattr(sched, "JOBS", {})
    spec = dict(argv=["python"], every_s=3600, timeout_s=900, flag="SPORTS_API",
                cap_mb=432, cls=sched.HEAVY, prio=3, first_s=0, locks=("canonical",))
    jobs = {K: spec, MODEL: dict(spec, cls=sched.EXCLUSIVE)}
    stamp = tmp_path / sched.TABLE_FILE
    runs = tmp_path / "runs.json"
    rec = {"ok": OK, "due": DUE}
    for t in (CHECKED - 500, CHECKED):
        clock.t = t
        with pytest.raises(net.HttpError):
            clock.call(429)
        cycle.finish(clock.t - 1, 20)
    assert cycle.last_cycle() == dict(checked_at=CHECKED, state="deferred", next_retry=0)
    clock.t = BOOT
    def boot(change=None, recent=(8.7, 9.8, 12.2), saved=True):
        if saved:
            stamp.write_text(json.dumps({"v": 1, "at": BOOT - 65, "jobs": {K: {**rec, **(change or {})}}}))
            runs.write_text(json.dumps({K: recent}))
        return sched.Scheduler(jobs=jobs, budget=1200, now=lambda: clock.t, snap_root=tmp_path, runs_path=runs)
    return boot


def test_actual_pre_receipt_turn_can_run_once_and_keeps_the_old_due_time(clock, old, monkeypatch):
    sch = old()
    assert sched.JOBS[K]["deferred_scan_at"] == CHECKED
    sch._save_table(clock.t, force=True)
    sch = old(saved=False)
    job = sched.JOBS[K]
    assert job["last_exit"] is None and job["last_ok_at"] == OK and not job["starts"]
    assert job["starve_carry"] == DUE and sch._starve_after(K) == 1200
    assert sch._urgency(K, clock.t) == "starved"
    starts = []
    monkeypatch.setattr(sch, "start", starts.append)
    clock.t = TURN
    assert 1200 < clock.t - DUE < 3600
    assert not sch._kalshi_before(MODEL, {MODEL}, clock.t)
    assert sch._kalshi_before(MODEL, set(sch.due()), clock.t)
    assert not sch._kalshi_before(MODEL, set(sch.due()), clock.t)
    assert starts == [K] and len(clock.sent) == 2
    clock.t = CHECKED + 7200
    assert not sch._prior_kalshi(job, clock.t)
    assert sch._starve_after(K) > 1200


def test_a_later_provider_hold_and_operator_override_win(clock, old, monkeypatch):
    sch = old()
    clock.t = TURN
    monkeypatch.setenv("SPORTS_SCHED_KALSHI_TURN", "0")
    assert not sch._kalshi_before(MODEL, set(sch.due()), clock.t)
    monkeypatch.delenv("SPORTS_SCHED_KALSHI_TURN")
    with pytest.raises(net.HttpError):
        clock.call(429, "120")
    assert K not in sch.due()
    assert not sch._kalshi_before(MODEL, set(sch.due()), clock.t)
    assert not sched.JOBS[K]["starts"]


@pytest.mark.parametrize("change,recent", [
    ({"started": BOOT - 100}, [10] * 3), ({"cuts": 1}, [10] * 3), ({"ok": CHECKED + 1}, [10] * 3),
    ({"deferred_at": 0}, [10] * 3), ({"deferred_at": None}, [10] * 3), ({"due": CHECKED - 1}, [10] * 3),
    ({"due": BOOT + 10}, [10] * 3), ({}, [12.2]), ({}, [3, 4, 61])])
def test_no_bootstrap_without_local_evidence(old, change, recent):
    sch = old(change, recent)
    assert sched.JOBS[K].get("deferred_scan_at") is None
    assert sch._starve_after(K) > 1200


@pytest.mark.parametrize("ran", [0., 3.])
def test_normal_failed_attempt_cannot_bootstrap_after_a_second_restart(clock, old, ran):
    sch = old()
    job = sched.JOBS[K]
    job["last_start"] = clock.t - ran
    sch._finish(K, 1, ran)
    sch._save_table(clock.t, force=True)
    clock.t += 1
    restored = old(saved=False)
    assert not sched.JOBS[K].get("deferred_scan_at")
    assert restored._starve_after(K) > 1200


def test_new_legacy_wait_has_no_turn_until_twenty_minutes(clock, old):
    sch = old({"due": BOOT - 90})
    st = sched.JOBS[K]
    assert sch._starve_after(K) > 1200
    clock.t = st["starve_carry"] + 1199
    assert not sch._prior_kalshi(st, clock.t)
    clock.t += 1
    assert sch._prior_kalshi(st, clock.t) and sch._starve_after(K) == 1200
