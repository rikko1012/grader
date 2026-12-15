"""audit-1215 sportsmodel cluster: forward saved inputs, per-league isolation, quote sighting time, snapshot current
offers. No network; test fixtures only."""
import gc
import sqlite3

import pytest

from sports import config, store
from sports.model import forward
from sports.tests.test_fwd_speed_1212 import AT, _run, world  # noqa: F401 - fixture


class Killed(BaseException):
    """Stands in for the scheduler's SIGKILL at the 900 s timeout."""


def _inputs():
    con = sqlite3.connect(config.DATA_DIR / "model" / "forecasts.db")
    try:
        return {r[0]: tuple(r)[1:-1] for r in con.execute("SELECT * FROM inputs ORDER BY forecast_id")}   # - wall clock
    finally:
        con.close()


def _forecasts(scon):
    return {fc.forecast_id: fc.forecast_at for _, fc in store.forecasts(scon)}


# ------------------------------------------------------------------------------------------ #0 saved inputs heal
def test_0_a_lost_inputs_row_is_written_again_with_the_stored_forecast_time(world, tmp_path, monkeypatch):
    hcon, make = world
    scon = make(tmp_path / "canonical.db")
    _run(scon, hcon, monkeypatch)
    want = _inputs()
    fcs = _forecasts(scon)
    assert want and set(want) == set(fcs)
    lost = sorted(want)[::3]
    con = sqlite3.connect(config.DATA_DIR / "model" / "forecasts.db")
    con.executemany("DELETE FROM inputs WHERE forecast_id = ?", [(f,) for f in lost])
    con.commit()
    con.close()
    res = _run(scon, hcon, monkeypatch, "2026-01-31T21:05:00Z")      # same inputs: every forecast 'unchanged'
    assert sum(res["unchanged"].values()) == len(fcs) and not sum(res["written"].values())
    got = _inputs()
    assert got == want                                               # each row back, stored forecast_at, same bytes
    assert all(got[f][5] == fcs[f] == AT for f in lost)
    assert _forecasts(scon) == fcs                                   # no forecast written or changed


def test_0_a_run_killed_mid_market_leaves_no_forecast_without_inputs_after_the_next_run(world, tmp_path, monkeypatch):
    hcon, make = world
    clean = make(tmp_path / "clean.db")
    _run(clean, hcon, monkeypatch)
    want = _inputs()
    clean.close()
    (config.DATA_DIR / "model" / "forecasts.db").unlink()
    for x in ("-wal", "-shm"):
        p = config.DATA_DIR / "model" / ("forecasts.db" + x)
        if p.exists():
            p.unlink()
    monkeypatch.setenv("SPORTS_FORECAST_PUT_BATCH", "3")
    scon = make(tmp_path / "canonical.db")
    real, n = store.put, {"puts": 0}

    def put(con, rec, known_at=None, commit=True):
        if rec.KIND == "forecast":
            n["puts"] += 1
            if n["puts"] == 8:                                       # after two batch commits, inside the market
                raise Killed()
        return real(con, rec, known_at=known_at, commit=commit)
    monkeypatch.setattr(store, "put", put)
    with pytest.raises(Killed):
        _run(scon, hcon, monkeypatch)
    scon.rollback()                                                  # the kill drops the open batch ...
    gc.collect()                                                     # ... and the inputs connection's open writes
    stored = _forecasts(scon)
    assert len(stored) == 6
    assert len(set(stored) - set(_inputs())) <= 1        # inputs committed with each batch (main: all of the market's)
    monkeypatch.setattr(store, "put", real)
    _run(scon, hcon, monkeypatch, "2026-01-31T21:05:00Z")
    got = _inputs()
    assert set(got) == set(_forecasts(scon))                          # every stored forecast has its saved inputs
    assert {k: v for k, v in got.items() if k in want} == {k: v for k, v in want.items() if k in got}
