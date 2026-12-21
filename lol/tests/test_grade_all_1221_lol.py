"""ga-1 (owner 2026-12-21) LoL: a letter carries its published BANDS stake at the default; LOL_STAKE_OPEN=0 / GRADE_ALL_OPEN=0
restore 0U with the 300-settled restriction. A stale quote is still refused at slip time."""
from datetime import timedelta

import pytest

from lol.center import forecast, store
from lol.tests.test_consolidation import con, _future_world   # noqa: F401 - fixture


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for k in ("GRADE_ALL_OPEN", "LOL_STAKE_OPEN"):
        monkeypatch.delenv(k, raising=False)


def _rows(con):
    return [dict(r) for r in con.execute("SELECT * FROM lol_forecasts").fetchall()]


def test_default_letters_carry_their_bands_stake(con, tmp_path, monkeypatch):
    db, start, _ = _future_world(con, tmp_path, monkeypatch)
    forecast.run(con, db)
    rows = _rows(con)
    assert rows
    for r in rows:
        want = dict((g, u) for _, g, u in forecast.BANDS).get(r["grade"], 0.0)
        assert r["units"] == (want if r["side_offered"] == 1 else 0.0)
        assert r["stake_restriction"] is None
    assert any(r["units"] > 0 for r in rows)                 # the world has a lettered, offered side


@pytest.mark.parametrize("flag", ["LOL_STAKE_OPEN", "GRADE_ALL_OPEN"])
def test_rollback_restores_zero_units(con, tmp_path, monkeypatch, flag):
    monkeypatch.setenv(flag, "0")
    db, start, _ = _future_world(con, tmp_path, monkeypatch)
    forecast.run(con, db)
    for r in _rows(con):
        assert r["units"] == 0.0
        assert r["stake_restriction"] == (forecast.LOL_STAKE_RESTRICTION if r["units_policy"] > 0 else None)


def test_a_stale_quote_is_still_refused(con, tmp_path, monkeypatch):
    db, start, _ = _future_world(con, tmp_path, monkeypatch)
    forecast.run(con, db)
    f = con.execute("SELECT * FROM lol_forecasts LIMIT 1").fetchone()
    now = forecast.datetime.now(forecast.timezone.utc)
    con.execute("UPDATE market_state SET last_seen=?", (store.now_iso((now - timedelta(minutes=16)).timestamp()),))
    bad = forecast.slip_check(con, [f["id"]], now=now)
    assert not bad["eligible"] and any("older than 15 minutes" in r for r in bad["reasons"])
