"""Admin-only monitoring from the original immutable store, no live access."""

import hashlib
import json
import sqlite3
from datetime import timedelta

import pytest

import ml_store
import moneyline
import storage_ops
from tests import test_ml_store as fx

store = fx.store


def put(ids):
    con = moneyline._connect()
    try:
        con.executemany(
            "INSERT INTO ml_forecasts (rowid,match_id,model_version,logged_ts,start,reason) VALUES(?,?,?,?,?,?)",
            [
                (i, f"hltv:{i}", "fixture", fx.iso(fx.NOW), "2026-11-01", "private fixture value")
                for i in ids
            ],
        )
        con.commit()
    finally:
        con.close()


def refresh(seconds=0):
    return ml_store.refresh_state(sources={}, now_ts=(fx.NOW + timedelta(seconds=seconds)).timestamp())


def test_exact_sparse_rate_and_canonical_sample_exclude_private_payload(store):
    put([1, 3, 5])
    prior = refresh()
    assert prior["forecast_ledger"]["high_rowid"] == 5
    assert prior["forecast_ledger"]["growth"] is None
    put([7, 10003, 10300])
    after = refresh(seconds=300)
    led = after["forecast_ledger"]
    assert led["high_rowid"] == 10300
    assert led["growth"]["rows"] == 3 and led["growth"]["rows_per_hour"] == 36
    assert led["growth"]["elapsed_s"] == 300
    assert "private fixture" not in json.dumps(after, allow_nan=False)
    con = sqlite3.connect(moneyline.db_path())
    try:
        raw = sum(len(storage_ops.canonical(r)) for r in con.execute("SELECT rowid,* FROM ml_forecasts"))
    finally:
        con.close()
    assert led["canonical_sample"] == {"rows": 6, "bytes": raw, "mean_bytes": round(raw / 6, 1)}
    assert refresh(seconds=600)["forecast_ledger"]["growth"]["rows_per_hour"] == 0


def test_forecast_sample_and_rate_bounded_on_large_ledger(store, monkeypatch):
    put([1])
    refresh()
    put(range(2, 10002))
    real = sqlite3.connect
    queries = []
    calls = []

    def ro(*args, **kwargs):
        assert "mode=ro" in str(args[0])
        con = real(*args, **kwargs)
        con.set_trace_callback(queries.append)
        con.set_progress_handler(lambda: calls.append(1) or int(len(calls) > 120), 1000)
        return con

    monkeypatch.setattr(ml_store.sqlite3, "connect", ro)
    led = refresh(seconds=300)["forecast_ledger"]
    assert led["high_rowid"] == 10001
    assert led["canonical_sample"]["rows"] == 64
    assert led["growth"]["rows"] is None and led["growth"]["rows_at_least"] == 4097
    assert led["growth"]["rows_per_hour"] is None
    assert all(
        "WHERE ROWID" in q.upper() or "LIMIT" in q.upper()
        for q in queries
        if "FROM ML_FORECASTS" in q.upper()
    )
    assert not any(
        q.lstrip().upper().startswith(("INSERT", "DELETE", "UPDATE", "ALTER", "DROP", "CREATE"))
        for q in queries
    )


def test_growth_is_unknown_after_clock_reversal_or_replaced_db(store, monkeypatch):
    put([1])
    refresh(30)
    assert refresh(29)["forecast_ledger"]["growth"] is None
    other = store / "second"
    monkeypatch.setenv("CS2_DATA_DIR", str(other))
    put([1, 2, 3])
    assert refresh(600)["forecast_ledger"]["growth"] is None


def test_empty_table_boot_and_no_rows_then_first_arrival(store):
    put([])
    assert refresh()["forecast_ledger"]["high_rowid"] == 0
    put([7])
    led = refresh(600)["forecast_ledger"]
    assert led["growth"]["rows"] == 1 and led["growth"]["rows_per_hour"] == 6


@pytest.mark.parametrize(
    "live,free,reasons",
    [
        (1800, 400, []),
        (2000, 400, []),
        (2000.01, 400, ["live_cap"]),
        (1732.02, 399.9, ["disk_floor"]),
        (2001, 399.9, ["live_cap", "disk_floor"]),
        (1732.02, None, []),
    ],
)
def test_quote_stop_matches_writer_not_generic_size_warning_or_rounded_disk(
    store, monkeypatch, live, free, reasons
):
    put([1])
    monkeypatch.setattr(moneyline, "SNAPSHOT_MAX_MB", 2000)
    monkeypatch.setattr(moneyline, "DISK_FLOOR_MB", 400)
    monkeypatch.setattr(moneyline, "store_sizes", lambda con: {"live_mb": live, "disk_free_mb": free})
    monkeypatch.setattr(ml_store, "_disk_free_mb", lambda *a: 400.0)
    info = refresh()
    guard = info["alerts"]["quote_write_guard"]
    assert guard["on"] == bool(reasons) and guard["blocked_by"] == reasons
    assert guard["cap_margin_mb"] == round(2000 - live, 2)
    assert guard["disk_margin_mb"] == (None if free is None else round(free - 400, 1))
    assert ("quote_write_guard" in ml_store.alerts(now_ts=fx.NOW.timestamp())["on"]) == bool(reasons)


def test_bad_export_value_does_not_take_down_ordinary_telemetry(store):
    put([1])
    con = sqlite3.connect(moneyline.db_path())
    try:
        con.execute(
            "INSERT INTO ml_forecasts(match_id,model_version,logged_ts,reason) VALUES('h','v','now',?)",
            (b"not canonical",),
        )
        con.commit()
    finally:
        con.close()
    a = refresh()
    assert a["forecast_ledger"]["high_rowid"] == 2 and a["forecast_ledger"]["canonical_sample"] is None
    assert a["live_mb"] >= 0 and "quote_write_guard" in a["alerts"]


def test_refresh_keeps_canonical_forecasts_and_schema_unchanged(store):
    put(range(1, 101))

    def snapshot():
        con = sqlite3.connect(moneyline.db_path())
        try:
            rows = b"".join(
                storage_ops.canonical(x)
                for x in con.execute("SELECT rowid,* FROM ml_forecasts ORDER BY rowid")
            )
            return hashlib.sha256(rows).hexdigest(), con.execute(
                "SELECT name,sql FROM sqlite_master ORDER BY name"
            ).fetchall()
        finally:
            con.close()

    before = snapshot()
    refresh()
    refresh(600)
    assert snapshot() == before


def test_old_row_boundary_must_match_after_a_rollback(store, monkeypatch):
    put([1, 2])
    original = refresh()
    put([3, 4])
    forged = dict(original["forecast_ledger"], key_sha256="wrong")
    monkeypatch.setitem(ml_store._STATE, "forecast_ledger", forged)
    assert refresh(300)["forecast_ledger"]["growth"] is None
    monkeypatch.setitem(ml_store._STATE, "forecast_ledger", dict(forged, high_rowid=99))
    assert refresh(600)["forecast_ledger"]["growth"] is None


def test_huge_row_cannot_force_an_unbounded_sample(store, monkeypatch):
    put([1])
    con = sqlite3.connect(moneyline.db_path())
    try:
        con.execute(
            "INSERT INTO ml_forecasts(match_id,model_version,logged_ts,reason) VALUES('h','v','now',?)",
            ("x" * 4096,),
        )
        con.commit()
    finally:
        con.close()
    monkeypatch.setattr(storage_ops, "ROWS_BYTES_MAX", 1024)
    result = refresh()["forecast_ledger"]
    assert result["high_rowid"] == 2 and result["canonical_sample"] is None
