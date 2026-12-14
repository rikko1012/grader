import sqlite3
from contextlib import closing

import pytest

from forecast_feedback import esports_single as one, event_clock, workload_evidence as export
from forecast_feedback import opportunity as op
from lol.center import role_pressure as rp
from lol.tests import test_role_pressure_1214 as lfix
from scripts import opportunity_report as report


def league():
    f, h = lfix.fixture()
    f.update(
        platform="underdog",
        sides={"lower": dict(status="active", payout_multiplier="1.0")},
        odds_type="balanced",
    )
    return f, h


@pytest.mark.parametrize(
    "terms",
    [
        dict(lower={}),
        dict(lower={"status": "suspended"}),
        dict(higher=dict(status="active"), lower=dict(status="suspended")),
        dict(lower={"offered": False}),
        dict(lower={"payout_multiplier": 0.95}),
        dict(lower={"payout_multiplier": "broken"}),
        dict(other={"status": "active"}),
    ],
)
def test_invalid_league(terms):
    f, h = league()
    assert rp.prediction(dict(f, sides=terms), h, lfix.AT, lfix.AT, single=True) is None


def test_league_ingest(tmp_path, monkeypatch):
    monkeypatch.setenv("RENDER_SERVICE_ID", "test-run")
    at, t = lfix.AT, op.ts(lfix.AT)
    f, h = league()
    assert rp.prediction(f, h, at, at) is None
    row = rp.prediction(f, h, at, at, single=True)
    assert one.valid(row) and row["candidate"] > 0 and row["sides_offered"] == ["under"]
    assert rp.prediction(f, h, op.iso(t + 901), at, single=True) is None
    with closing(sqlite3.connect(tmp_path / "lol.db")) as db:
        db.executescript("""
        CREATE TABLE market_state(platform,market_key,last_event_id,open,last_seen);
        CREATE TABLE lol_settlements(id INTEGER PRIMARY KEY,unit_key,sid,pid,stat,scope,status,actual,settled_at);
        CREATE TABLE c_games(sid,gid,start_utc,length_s,game_n,remake,chronobreak);
        """)
        db.execute("INSERT INTO market_state VALUES('underdog','mk',2,1,?)", (at,))
        assert "forecast" not in rp.observe(db, h, [(at, f)], clock=lambda: t + 5, single=True)
        db.execute("UPDATE market_state SET last_event_id=1")
        assert rp.observe(db, h, [(at, f)], clock=lambda: t + 6, single=True)["forecast"] == 1
        db.execute("INSERT INTO c_games VALUES('next','g1',?,1800,1,0,0)", (lfix.KICK,))
        db.execute(
            """INSERT INTO lol_settlements VALUES(1,'underdog|mk|7.5','next','p','kills',
                 'maps_1_2','graded',9,?)""",
            (lfix.END,),
        )
        assert event_clock.lol(db, tmp_path / one.STORE, clock=lambda: op.ts(lfix.END) + 3) == 1
        assert rp.observe(db, h, [], clock=lambda: op.ts(lfix.END) + 5, single=True)["settled"] == 1
    _, data = export.response(tmp_path, "lol", {"basis": "single"})
    out = report.evaluate([data], now=op.ts(lfix.END) + 7)
    assert out["selected"] == 1 and not (tmp_path / op.FILE).exists()
    assert out["groups"][0]["played"] == 1 and out["groups"][0]["offered_losses"] == 1
    assert not one.valid(dict(row, quote_until=op.iso(t + 1800)))

def test_too_late_at_seal_keeps_singles_out(tmp_path):
    f, h = league()
    t = op.ts(lfix.AT)
    row = rp.prediction(f, h, lfix.AT, lfix.AT, single=True)
    folder = one.journal(tmp_path, "lol", True)
    assert op.write(folder, [row], clock=lambda: t + 900)["late"] == 1
    assert not op.recorded(folder, [row])
    assert not one.valid(dict(row, sides_offered=["over", "under"]))
    assert not one.valid(dict(row, raw_candidate_over=0.8))
    assert not one.valid(dict(row, baseline_at=op.iso(op.ts(one.REGISTERED) - 1)))
