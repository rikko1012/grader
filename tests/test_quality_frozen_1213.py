"""Verify the read-only report path with both valid and broken upstream exports."""

from contextlib import closing
import json
import sqlite3
import pytest
from forecast_feedback import cs2_cache as cc, quality as q

T = 1797150000


def source(path, **overrides):
    data = dict(
        at=T - 60,
        challengers=[],
        rows=[
            dict(
                start=T - 3600,
                logged=T - 8000,
                forecast_id=42,
                book="prizepicks",
                match=29,
                prop="kills",
                scope="12",
                version="cm2",
                p=0.42,
                line=25.5,
                actual=20,
                lam=23,
                challengers={},
                memo="z" * 131073,
            )
        ],
        pushes=[{"start": T - 3600}],
    )
    data.update(overrides)
    with closing(sqlite3.connect(path)) as con:
        con.execute("create table meta(k text primary key,v text)")
        con.execute("create table forecast_copy(forecast_id,side,grade,line_type,units)")
        con.execute("insert into forecast_copy values(42,'Less','B','standard',0)")
        con.execute("insert into meta values('p1_units',?)", (json.dumps(data),))
        con.commit()


def test_read_exact_receipt_after_completed_child(tmp_path):
    db = tmp_path / "learning#1.db"
    source(db)
    before = db.read_bytes()
    first, second = sorted(list(cc.observations(db, T, 4)), key=lambda r: r["result"])
    assert first["result"] == "push" and second["result"] == "win" and second["p"] == pytest.approx(0.58)
    assert cc.capture(db, now=T)["state"] == "ready"
    assert cc.capture(db, now=T)["state"] == "current"
    assert before == db.read_bytes()
    assert q.read(tmp_path, "cs2", now=T)["state"] != "missing"


@pytest.mark.parametrize(
    "bad", [{"at": T - 4000}, {"at": T + 1}, {"rows": None}, {"pushes": {}}, {"challengers": {}}]
)
def test_partial_or_stale_never_published(tmp_path, bad):
    db = tmp_path / "results.db"
    source(db, **bad)
    assert cc.capture(db, now=T)["state"] == "error"
    assert list(tmp_path.iterdir()) == [db]


def test_missing_never_created_and_off_is_no_op(tmp_path, monkeypatch):
    db = tmp_path / "missing.db"
    assert cc.capture(db, now=T)["state"] == "error"
    monkeypatch.setenv("SCOUT_QUALITY_1213", "0")
    assert cc.capture(db, now=T)["state"] == "off"
    assert not list(tmp_path.iterdir())
