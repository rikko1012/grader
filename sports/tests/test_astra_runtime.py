"""Offline transaction, lease and evidence boundaries for Astra's SQLite runtime."""

from contextlib import closing
from datetime import datetime, timedelta, timezone
import sqlite3

import pytest

from sports.model import pipeline_runtime as rt


NOW = datetime(2026, 12, 26, 12, tzinfo=timezone.utc)
ROW = dict(source="prizepicks", offer_id="o1", snapshot_ts=NOW.isoformat(), payload={"line": 5.5})
ALLOWED = dict(gradable=True, stake_allowed=True, autobuild_eligible=True)


@pytest.fixture
def db():
    with closing(sqlite3.connect(":memory:")) as con:
        rt.init_db(con)
        yield con


@pytest.mark.parametrize("isolation_level", ["", None])
def test_failure_reverts_all_stage_helpers_and_alerts(db, isolation_level):
    db.isolation_level = isolation_level
    rt.upsert_snapshots(db, [ROW, dict(ROW, source="underdog")], now=NOW)

    def fail_after_several_writes():
        rt.upsert_snapshots(db, [dict(ROW, payload={"line": 9.5})], now=NOW)
        rt.record_model_decision(db, "sm-2", "cfg", {"promote": False}, {}, now=NOW)
        rt.record_provider_status(db, "underdog", 410, now=NOW, provider_wide=True)
        rt.upsert_snapshots(db, [dict(ROW, offer_id="o2"), {}], now=NOW)

    status = rt.run_stage(db, "ingest", "a", fail_after_several_writes, source_on_fail="prizepicks", now=NOW)
    assert status["status"] == "failed"
    assert db.execute("SELECT payload_json, stale FROM stage_snapshots ORDER BY source").fetchall() == [
        ('{"line": 5.5}', 1), ('{"line": 5.5}', 0),
    ]
    assert db.execute("SELECT kind FROM pipeline_alerts").fetchall() == [("stage_failure",)]
    assert db.execute("SELECT status, rows_out FROM run_ledger").fetchall() == [("failed", 0)]
    assert not db.execute("SELECT * FROM model_decisions").fetchall()
    assert not db.execute("SELECT * FROM stage_locks").fetchall()
    assert rt.can_probe_provider(db, "underdog", now=NOW)
    assert not db.in_transaction

    def retry():
        return 1, rt.upsert_snapshots(db, [ROW], now=NOW)

    assert rt.run_stage(db, "ingest", "a", retry, now=NOW)["status"] == "ok"
    assert db.execute("SELECT sum(stale) FROM stage_snapshots").fetchone() == (0,)
    assert not db.in_transaction


@pytest.mark.parametrize("change", [
    {"snapshot_ts": "bad"}, {"snapshot_ts": (NOW + timedelta(microseconds=1)).isoformat()},
    {"offer_id": None}, {"payload": {"line": float("nan")}}, {"source": " "},
])
def test_standalone_batch_failure_preserves_caller_transaction(db, change):
    db.execute("BEGIN")
    rt.upsert_snapshots(db, [ROW], now=NOW)
    with pytest.raises(ValueError):
        rt.upsert_snapshots(db, [dict(ROW, payload={"line": 9.5}), dict(ROW, **change)], now=NOW)
    assert db.execute("SELECT payload_json FROM stage_snapshots").fetchall() == [('{"line": 5.5}',)]
    with pytest.raises(RuntimeError, match="idle"):
        rt.run_stage(db, "ingest", "worker", lambda: (1, 1), now=NOW)
    assert rt.acquire_lock(db, "ingest", "worker", now=NOW)
    assert not rt.acquire_lock(db, "ingest", "other", now=NOW)
    db.rollback()
    assert not db.execute("SELECT * FROM stage_snapshots").fetchall()
    assert not db.execute("SELECT * FROM stage_locks").fetchall()


def test_lost_lease_cannot_publish_or_stale_successor(tmp_path):
    path = tmp_path / "runtime.db"
    with closing(sqlite3.connect(path)) as first, closing(sqlite3.connect(path)) as second:
        rt.init_db(first)

        def lose_lease():
            blocked = rt.run_stage(second, "feed", "worker", lambda: pytest.fail("duplicate job"), now=NOW)
            assert blocked["status"] == "skipped_locked"
            newer = NOW + timedelta(seconds=300)
            assert rt.acquire_lock(second, "feed", "worker", now=newer)
            rt.upsert_snapshots(second, [ROW], now=newer)
            return 1, rt.upsert_snapshots(first, [dict(ROW, payload={"line": 9.5})], now=NOW)

        result = rt.run_stage(first, "feed", "worker", lose_lease, source_on_fail="prizepicks", now=NOW)
        assert result["status"] == "failed" and "lease expired" in result["error"]
        assert second.execute("SELECT owner_id FROM stage_locks").fetchall() == [("worker",)]
        assert second.execute("SELECT payload_json, stale FROM stage_snapshots").fetchall() == [('{"line": 5.5}', 0)]


def test_ledger_insert_failure_releases_lease(db):
    db.execute("DROP TABLE run_ledger")
    with pytest.raises(sqlite3.OperationalError):
        rt.run_stage(db, "feed", "worker", lambda: (0, 0))
    assert not db.in_transaction
    assert not db.execute("SELECT * FROM stage_locks").fetchall()


def test_duplicate_during_write_skips_instead_of_blocking(tmp_path):
    path = tmp_path / "runtime.db"
    with closing(sqlite3.connect(path)) as writer, closing(sqlite3.connect(path, timeout=0)) as other:
        rt.init_db(writer)

        def publish():
            rt.upsert_snapshots(writer, [ROW], now=NOW)
            assert not other.execute("SELECT * FROM stage_snapshots").fetchall()
            duplicate = rt.run_stage(other, "feed", "b", lambda: pytest.fail("duplicate job"), now=NOW)
            assert duplicate["status"] == "skipped_locked"
            return 1, 1

        assert rt.run_stage(writer, "feed", "a", publish, now=NOW)["status"] == "ok"
        assert other.execute("SELECT offer_id FROM stage_snapshots").fetchall() == [("o1",)]


@pytest.mark.parametrize("change", [
    {"updated_at": None}, {"updated_at": "2026-12-26T12:00:00"},
    {"updated_at": "2026-12-26T12:00:00.000001Z"}, {"updated_at": "2026-12-26T11:50:00Z"},
    {"snapshot_ts": "not-a-time"}, {"stale": True}, {"freshness": "stale"},
    {"lock_utc": NOW.isoformat(), "start_utc": "2026-12-26T14:30:00Z"},
    {"expires_at": "bad"}, {"source": "unknown"},
])
def test_bad_timing_vetoes_all_permissions(change):
    row = dict(ROW, updated_at=NOW.isoformat(), **ALLOWED)
    row.update(change)
    fresh, stale = rt.filter_fresh_for_downstream([row], now=NOW)
    assert not fresh
    assert stale[0]["stale"] and all(stale[0][k] is False for k in ALLOWED)
    assert all(row[k] is True for k in ALLOWED)


def test_freshness_only_restricts_permissions():
    fresh, stale = rt.filter_fresh_for_downstream([
        ROW, dict(ROW, **ALLOWED), dict(ROW, **dict(ALLOWED, stake_allowed="false")),
        dict(ROW, **dict(ALLOWED, gradable=1)),
    ], now=NOW)
    assert not stale
    assert all(fresh[0][k] is False for k in ALLOWED)
    assert all(fresh[1][k] is True for k in ALLOWED)
    assert fresh[2]["gradable"] and not fresh[2]["autobuild_eligible"]
    assert not fresh[3]["gradable"] and not fresh[3]["stake_allowed"]


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf"), None, "0", False, -0.1])
def test_invalid_measurements_never_improve_a_gate(bad):
    for current, candidate, tolerance in ((bad, .1, .01), (.1, bad, .01), (.1, .1, bad)):
        decision = rt.gated_calibration_refresh("old", current, "new", candidate, tolerance)
        assert not decision["accepted"] and decision["active_version"] == "old"
    assert rt.evaluate_freshness("foo", NOW.isoformat(), NOW, {"foo": bad})["stale"]


def test_nonfinite_feature_and_decision_inputs(db):
    health = rt.check_feature_health({"bad": [1, float("nan")], "bad_baseline": [1]},
                                     {"bad_baseline": (1, float("inf"))})
    assert health["missing_rates"]["bad"] == .5
    assert health["dropped_features"] == ["bad", "bad_baseline"]
    with pytest.raises(ValueError):
        rt.record_model_decision(db, "sm-2", "cfg", {"promote": True}, {"gap": float("nan")})
    assert not db.execute("SELECT * FROM model_decisions").fetchall()


def test_offer_status_cannot_modify_a_provider_circuit(db):
    for code in (403, 410, 500):
        assert rt.record_provider_status(db, "prizepicks", code, now=NOW)["active"]
    assert not db.execute("SELECT * FROM provider_circuits").fetchall()
    assert not db.execute("SELECT * FROM pipeline_alerts").fetchall()
    rt.record_provider_status(db, "prizepicks", 403, now=NOW, provider_wide=True)
    assert not rt.record_provider_status(db, "prizepicks", 200, now=NOW)["active"]
    assert rt.record_provider_status(db, "prizepicks", 410, now=NOW)["state"] == "cooldown"
    rt.record_provider_status(db, "prizepicks", 410, now=NOW, provider_wide=True)
    assert rt.record_provider_status(db, "prizepicks", 200, now=NOW, provider_wide=True)["state"] == "retired"
    assert not rt.can_probe_provider(db, "prizepicks", NOW + timedelta(days=10))
