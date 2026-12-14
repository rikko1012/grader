import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from forecast_feedback import esports_single as one, event_clock, workload_evidence as export
from forecast_feedback import opportunity as op, cs2_rounds as cs, dota_duration as d
from lol.center import role_pressure as rp
from lol.tests import test_role_pressure_1214 as lfix
from scripts import opportunity_report as report
from tests import test_cs2_rounds_1214 as cfix, test_dota_duration_1214 as dfix


def test_registration():
    doc = json.loads(
        (Path(__file__).resolve().parents[1] / "gradecore" / "esports_single_1214.json").read_text()
    )
    assert op.digest(doc) == one.PROTOCOL and doc["registered"] == one.REGISTERED
    assert doc["parent"] == op.PROTOCOL and set(doc["sports"]) == one.SPORTS


def dota():
    doc, ps = dfix.fixture()
    i = doc["identity"]
    i.update(event_id="eid", player_id="pid")
    doc["offered_sides"] = ["over"]
    doc["provenance"]["offer"]["state_id"] = "exact"
    doc["one_way_source"] = dict(
        i, state_id="exact", variant="standard", sides=dict(over={"offered": True}, under={"offered": False})
    )
    return doc, ps


def test_dota_single(tmp_path, monkeypatch):
    monkeypatch.setenv("RENDER_SERVICE_ID", "test-run")
    t = dfix.T
    doc, ps = dota()
    games = [dfix.game(ps, j) for j in range(12)]
    a, b, _ = d._index(games, [doc], t + 1)
    assert d.prediction(doc, a, b) is None
    row = d.prediction(doc, a, b, single=True)
    assert row["candidate"] > 0 and row["evidence"]["opposite_players"] == ["8", "9"]
    assert one.valid(row) and not one.valid(dict(row, ev=0.6))
    baseline = d.prediction(dict(doc, offered_sides=["over", "under"]), a, b)
    assert row["candidate"] == baseline["candidate"]
    with closing(sqlite3.connect(tmp_path / "forecasts.db")) as db:
        db.execute("CREATE TABLE forecasts(id TEXT PRIMARY KEY, body TEXT)")
        db.execute(
            "INSERT INTO forecasts VALUES (?,?)",
            ("r", json.dumps({k: v for k, v in doc.items() if k != "one_way_source"})),
        )
        assert d.observe(tmp_path, db, games, [doc], single=True, clock=lambda: t + 1)["forecast"] == 1
        assert d.observe(tmp_path, db, games, [doc], single=True, clock=lambda: t + 2)["repeat"] == 1
        assert not (tmp_path / op.FILE).exists()
        series = [
            dict(
                dfix.game(ps, j),
                series_id="next",
                number=j,
                started_at=op.iso(t + 3600 * j),
                ended_at=op.iso(t + 3600 * j + 3000),
                observed_at=op.iso(t + 3600 * j + 3100),
                map_id=100 + j,
            )
            for j in (1, 2)
        ]
        assert event_clock.game_clocks(tmp_path / one.STORE, "dota", series, clock=lambda: t + 10900) == 1
        assert d.observe(tmp_path, db, games + series, [], single=True, clock=lambda: t + 11000)["settled"] == 1
        series[1]["players"][0]["kills"] += 1
        assert (
            d.observe(tmp_path, db, games + series, [], single=True, clock=lambda: t + 15000)["corrected"] == 1
        )
    code, data = export.response(tmp_path, "dota", {"basis": "single"})
    assert code == 200 and data["single_protocol"] == one.PROTOCOL
    out = report.evaluate([data], now=t + 15001)
    assert out["total"] == out["selected"] == 1 and not out["automatic_release"]
    assert out["groups"][0]["played"] == 1 and not out["groups"][0]["projection_review"]
    assert data["rows"][0]["row"]["sides_offered"] == ["over"]
    with closing(op.reader(tmp_path / one.STORE)) as con:
        assert con.execute("SELECT actual FROM results ORDER BY id").fetchall() == [(19,), (20,)]
    data["single_protocol"] = "wrong"
    with pytest.raises(ValueError):
        report.evaluate([data], now=t + 15002)


@pytest.mark.parametrize(
    "bad",
    [
        dict(variant="adjusted"),
        dict(line=14),
        dict(offer_id="1"),
        dict(revision="other"),
        dict(event_id="diff"),
        dict(player_id="diff"),
        dict(state_id="older"),
        dict(graded_by="low_score"),
        dict(sides=dict(over={"offered": True})),
        dict(sides=dict(over={"offered": True, "payout": 0.9}, under={"offered": False})),
        dict(sides=dict(over={"offered": True}, under={"offered": True})),
    ],
)
def test_dota_reject(bad):
    doc, _ = dota()
    doc["one_way_source"].update(bad)
    assert one.dota_side(doc) is None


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


def shooter(stat="kills"):
    r = cfix.sample(stat)
    r["book"].update(book="underdog", market_id="ud:1")
    r["book"]["quote"].update(under_available=False, payout_over="1")
    return r


@pytest.mark.parametrize(
    "bad",
    [
        {"over_available": 1},
        {"under_available": None},
        {"under_available": True},
        {"payout_under": 1.0},
        {"payout_over": 1.3},
        {"feed_odds_type": "promo"},
    ],
)
def test_cs_bad(bad):
    r = shooter()
    r["book"]["quote"].update(bad)
    assert one.cs_prediction(r, dict(state="GRADE"), "m", cfix.T, "hltv:123") is None


def test_cs2_rounds_original_and_private(tmp_path, monkeypatch):
    monkeypatch.setenv("RENDER_SERVICE_ID", "test-run")
    t = op.ts(cfix.T)
    for stat in ("kills", "hs"):
        r = shooter(stat)
        assert cfix.p(r) is None
        assert one.cs_prediction(r, dict(state="GRADE"), "m", cfix.T, "hltv:124") is None
        row = one.cs_prediction(r, dict(state="GRADE"), "m", cfix.T, "hltv:123")
        assert one.valid(row) and row["candidate"] == cfix.p(cfix.sample(stat))["candidate"]
        assert "tail" not in row
        assert op.write(one.journal(tmp_path, "cs2", True), [row], clock=lambda: t + 1)["forecast"] == 1
    assert export.response(tmp_path, "cs2", {})[1]["status"] == "no_capture"
    _, page = export.response(tmp_path, "cs2", {"basis": "single"})
    assert report.evaluate([page], now=t + 2)["total"] == 2
    assert not (tmp_path / op.FILE).exists()
    assert cs.finish([], tmp_path / "picks.db") == {}
    assert one.finish([], tmp_path / "picks.db") == {}


@pytest.mark.parametrize(
    "flag", ["SCOUT_SETTLED_FEEDBACK", "SCOUT_OPPORTUNITY_ONE_SIDE", "SCOUT_ESPORTS_ONE_SIDE"]
)
def test_stops(flag, tmp_path, monkeypatch):
    monkeypatch.setenv(flag, "0")
    for sport in one.SPORTS:
        assert one.journal(tmp_path, sport, True) is None
    assert not (tmp_path / one.STORE).exists()


def test_cs_single_clock_alone_uses_provider_once(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from unittest.mock import MagicMock

    t = op.ts(cfix.T)
    folder = one.journal(tmp_path, "cs2", True)
    row = one.cs_prediction(shooter(), {"state": "GRADE"}, "m", cfix.T, "hltv:123")
    assert op.write(folder, [row], clock=lambda: t + 1)["forecast"] == 1
    connect = MagicMock()
    cur = connect.return_value.cursor.return_value.__enter__.return_value
    cur.fetchall.return_value = [
        (
            123,
            datetime.fromtimestamp(op.ts(row["start"]), timezone.utc),
            False,
            datetime.fromtimestamp(t + 60, timezone.utc),
        )
    ]
    monkeypatch.setattr(event_clock, "_last_check", 0.0)
    assert event_clock.hltv_clock(tmp_path, connect, clock=lambda: t + 90) == 1
    assert event_clock.hltv_clock(tmp_path, connect, clock=lambda: t + 150) == 0
    connect.assert_called_once()
    assert not (tmp_path / op.FILE).exists()
    with closing(op.reader(folder)) as db:
        assert event_clock.find(db, "cs2", "hltv:123", t + 160)["source"]["observed"] == op.iso(t + 60)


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
