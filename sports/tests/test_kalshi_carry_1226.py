"""Restore only the priority of the previous fully deferred scheduled pass."""
import json

import pytest

from sports import kalshi_cycle as cycle, net, scheduler as sched
from sports.tests.test_kalshi_cycle_1213 import clock, pace_clock  # noqa: F401


K = "ingest-kalshi"


@pytest.fixture
def restart(clock, tmp_path, monkeypatch):
    for key in ("SPORTS_API", "SPORTS_SCHED_TABLE", "SPORTS_SCHED_CATCHUP_1222"):
        monkeypatch.setenv(key, "1")
    monkeypatch.delenv("SPORTS_SCHED_KALSHI_TURN", raising=False)
    monkeypatch.setattr(sched, "JOBS", {})
    spec = dict(argv=["python"], every_s=3600, timeout_s=900, flag="SPORTS_API",
                cap_mb=432, cls=sched.HEAVY, prio=3, first_s=0, locks=("canonical",))
    jobs = {K: dict(spec, then=("snap",)), "snap": dict(spec, first_s=2000),
            "model-forward": dict(spec, cls=sched.EXCLUSIVE)}
    def boot():
        return sched.Scheduler(jobs=jobs, budget=1200, now=lambda: clock.t, snap_root=tmp_path,
                               runs_path=tmp_path / "runs.json")
    sch = boot()
    st = sched.JOBS[K]
    st.update(last_start=clock.t - 12.2, last_ok_at=clock.t - 7000, recent_ran_s=[8.7, 9.8])
    with pytest.raises(net.HttpError):
        clock.call(429)
    cycle.finish(clock.t - 1, 20)
    sch._finish(K, 0, 12.2)
    assert st["rate_deferred"] and st["next_start"] == clock.t + 360
    clock.t += 900
    sch._save_table(clock.t, force=True)
    return boot, sch.table_path


def test_due_completed_deferral_restores_aging_without_a_price_or_exit(clock, restart, monkeypatch):
    boot, _ = restart
    for i in range(2):
        sch = boot()
        st = sched.JOBS[K]
        assert st["deferred_carry_at"] == 10000
        assert st["starve_carry"] == 10360 and st["last_ok_at"] == 3000
        assert not st["last_exit"] and not st["starts"]
        assert sch._starve_after(K) == 300 and sch._urgency(K, clock.t) == "starved"
        assert len(clock.sent) == 1
        sch._save_table(clock.t, force=True)
        clock.t += 30
    clock.t += 121
    starts = []
    monkeypatch.setattr(sch, "start", starts.append)
    monkeypatch.setenv("SPORTS_SCHED_KALSHI_TURN", "0")
    assert not sch._kalshi_before("model-forward", {K}, clock.t)
    monkeypatch.delenv("SPORTS_SCHED_KALSHI_TURN")
    assert sch._kalshi_before("model-forward", {K}, clock.t)
    assert not sch._kalshi_before("model-forward", {K}, clock.t)
    assert starts == [K]
    assert len(clock.sent) == 1


def test_carried_turn_expires_and_never_overrides_the_shared_gate(clock, restart):
    boot, _ = restart
    sch = boot()
    assert K in sch.due()
    with pytest.raises(net.HttpError):
        clock.call(429, "900")
    assert K not in sch.due()
    assert not sch._kalshi_before("model-forward", set(sch.due()), clock.t)
    clock.t = 17200.
    assert sch._starve_after(K) > 300


@pytest.mark.parametrize("case", ["replaced", "cut", "missing", "late", "newer", "future", "type",
                                  "expired", "failing", "slow", "optout"])
def test_invalid_receipt_or_invalid_cycle_never_accelerates(clock, restart, case, monkeypatch):
    boot, path = restart
    doc = json.loads(path.read_bytes())
    rec = doc["jobs"][K]
    if case == "replaced":
        cycle.record("nba", [("KXNBAPTS", clock.t - 1, "ok", 2)])
        cycle.finish(clock.t - 2, 20)
    elif case == "cut":
        rec["started"] = 10100
    elif case == "missing":
        rec.pop("deferred_at")
    elif case == "late":
        rec["deferred_at"] = 10300
    elif case == "newer":
        rec["ok"] = 10001
    elif case == "future":
        rec["due"] = clock.t + 300
    elif case == "type":
        rec["deferred_at"] = True
    elif case == "expired":
        clock.t = 17201
    elif case == "failing":
        monkeypatch.setattr(cycle, "last_cycle", lambda: {})
    elif case == "slow":
        path.with_name("runs.json").write_text(json.dumps({K: [61., 12.2]}))
    elif case == "optout":
        monkeypatch.setenv("SPORTS_SCHED_CATCHUP_1222", "0")
    path.write_text(json.dumps(doc))
    sch = boot()
    assert not sched.JOBS[K].get("deferred_carry_at")
    assert sch._starve_after(K) > 300
