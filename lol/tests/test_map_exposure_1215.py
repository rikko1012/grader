"""Locked pregame inputs, private comparison seals and native revisions for League."""

from __future__ import annotations

import copy
import sqlite3
from contextlib import closing
from datetime import UTC, datetime

import pytest

from forecast_feedback import event_clock
from forecast_feedback import moba_exposure as m
from forecast_feedback import opportunity as op
from lol import history, odds
from lol.center import forecast
from lol.center import map_exposure as l2
from lol.center import role_pressure as l1
from lol.tests import test_role_pressure_1214 as lol_fix
from scripts import opportunity_report as report
from tests.moba_exposure_fixture import END, MADE, SNAP, START, T, check_pair, read
from tests.moba_exposure_fixture import enabled as enabled  # noqa: PLC0414 - shared fixture

CLUBS = ("Golden Eagles", "Cobalt Stars")


def winner(f):
    saved = {
        "found": True,
        "p": 0.7,
        "price_source": "midpoint",
        "liquidity": 1100,
        "flags": [],
        "market_id": "series",
        "retrieved_at": op.iso(T - 40),
        "source": "polymarket",
    }
    f["inputs"]["team_win"]["market"] = saved
    market = {
        "sportsMarketType": "moneyline",
        "id": "series",
        "closed": False,
        "active": True,
        "acceptingOrders": True,
        "outcomes": list(reversed(CLUBS)),
        "gameStartTime": START,
        "liquidityNum": 1100,
        "bestBid": 0.29,
        "bestAsk": 0.31,
    }
    event = {
        "title": "Golden Eagles vs Cobalt Stars (BO3)",
        "closed": False,
        "live": False,
        "markets": [market],
    }
    return saved, event, market


def league():
    f = lol_fix.fixture()[0]
    f.update(role="top", scope="123", series_start=START, p_over=0.6, p_under=0.4, p_push=0)
    f["inputs"]["data_version"] = {"export_at": SNAP}
    return f


def test_winner_rechecks_series_price_direction_then_inverts_before_blending():
    f = league()
    _saved, event, _market = winner(f)
    p, kind, facts = l2.strength(f, T, CLUBS, (T - 40, [event]))
    assert kind == "elo_midpoint" and facts["side"] == 1
    q = facts["implied_map"]
    assert 0.5 < q < 0.7 and q * q * (3 - 2 * q) == pytest.approx(0.7)
    assert p == pytest.approx((q + 0.5) / 2)
    assert l2.strength(f, T, tuple(reversed(CLUBS)), (T - 40, [event]))[1] == "elo"
    assert l2.strength(f, T, CLUBS, (T - 40, [event, copy.deepcopy(event)]))[1] == "elo"
    assert l2.strength(f, T, CLUBS, (T - 39, [event]))[1] == "elo"
    assert l2.strength(f, T, CLUBS, None)[1] == "elo"
    assert l2.strength(f, T + 301, CLUBS, (T - 40, [event]))[1] == "elo"


@pytest.mark.parametrize(
    "part,changes",
    [
        ("saved", {"flags": ["warning"]}),
        ("saved", {"price_source": "last price"}),
        ("saved", {"p": 0.3}),
        ("saved", {"market_id": "other"}),
        ("saved", {"retrieved_at": START}),
        ("event", {"live": True}),
        ("event", {"title": "A vs B (BO5)"}),
        ("market", {"closed": True}),
        ("market", {"active": False}),
        ("market", {"acceptingOrders": False}),
        ("market", {"bestBid": 0.32, "bestAsk": 0.28}),
        ("market", {"bestBid": 0.21, "bestAsk": 0.39}),
        ("market", {"liquidityNum": 10}),
        ("market", {"gameStartTime": op.iso(T + 7201)}),
        ("market", {"outcomes": ["Other", "Another"]}),
        ("market", {"sportsMarketType": "child_moneyline"}),
    ],
)
def test_unproven_market_always_uses_elo(part, changes):
    f = league()
    saved, event, market = winner(f)
    {"saved": saved, "event": event, "market": market}[part].update(changes)
    p, kind, facts = l2.strength(f, T, CLUBS, (T - 40, [event]))
    assert p == 0.5 and kind == "elo" and facts["omitted"]


def game_rows(n):
    ids = ("a", "b")
    winning = n % 2
    counts = (22, 8) if not winning else (7, 18)
    base = {
        "game_key": f"g{n}",
        "match_key": f"m{n}",
        "game_number": 1,
        "source": "le",
        "duration_s": 1623 + n,
        "played_at": op.iso(T - (n + 3) * 86400),
        "league": "regional",
        "best_of": 3,
    }
    game = dict(
        base,
        blue_team=CLUBS[0],
        red_team=CLUBS[1],
        blue_team_id="a",
        red_team_id="b",
        blue_kills=counts[0],
        red_kills=counts[1],
        winner=CLUBS[winning],
        winner_basis="official",
        fetched_at=op.iso(T - 3700),
    )
    players = []
    for i in range(2):
        players.append(
            dict(
                base,
                player_key="p" if not i else "enemy",
                player="p" if not i else "enemy",
                player_id="p" if not i else "enemy",
                team=CLUBS[i],
                team_id=ids[i],
                opponent=CLUBS[1 - i],
                opponent_id=ids[1 - i],
                win=int(i == winning),
                team_kills=counts[i],
                opp_kills=counts[1 - i],
                role="top",
                champion="J" if n % 3 else "K",
                kills=8 if i == winning else 1,
                assists=4,
                deaths=2 if i == winning else 4,
            )
        )
    return game, players


@pytest.fixture
def local(tmp_path):
    with closing(history.DB(dsn="", path=tmp_path / "maps.db")) as db:
        history.save_games(db, [game_rows(i) for i in range(14)])
        yield forecast.History(db, ["p"], ["a", "b"], now=datetime.fromtimestamp(T, UTC))


@pytest.mark.parametrize("stat", ["kills", "deaths", "assists", "kills_assists"])
def test_lol_canonical_metadata_role_and_decider(local, stat):
    f = league()
    f["stat"] = stat
    target = l2.target(f, T)
    index = l2._index(local)
    control, dist, source = m.project(index, target, l2.strength(f, T, CLUBS, None))
    assert source == "elo" and dist["games"] == 2.5 and len(dist["counts"]) == 14
    data = control["evidence"]
    assert data["role_games"] == data["current_club"] == data["team_maps"] == 14
    assert data["picks"] == 2 and data["strength"]["omitted"] == "no_winner_quote"
    f["inputs"]["team_win"]["elo"] = 0.8
    shifted, other, _ = m.project(index, target, l2.strength(f, T, CLUBS, None))
    assert other["games"] == pytest.approx(2.32)
    assert shifted["evidence"]["states"] == data["states"]
    weighted = shifted["candidate"] / other["games"]
    initial = control["candidate"] / dist["games"]
    if stat == "deaths":
        assert weighted < initial
    elif stat in ("kills", "kills_assists"):
        assert weighted > initial
    f.update(scope="1", champion="unknown upcoming pick", winner="current", line=120)
    one, _, _ = m.project(index, l2.target(f, T), l2.strength(f, T, CLUBS, None))
    assert one["candidate"] == pytest.approx(weighted, abs=1e-6)


def test_lol_late_exports_and_unverified_teams_do_not_enter(local):
    f = league()
    target = l2.target(f, T)
    strength = l2.strength(f, T, CLUBS, None)
    local.db.execute("UPDATE lol_games SET fetched_at=? WHERE game_key='g1'", (START,))
    local.db.execute("UPDATE lol_games SET winner_basis='unverified' WHERE game_key='g2'")
    local.db.execute("UPDATE lol_games SET red_team_id='a' WHERE game_key='g3'")
    local.db.execute("UPDATE lol_games SET duration_s=0 WHERE game_key='g4'")
    index = l2._index(local)
    assert index.issues["unknown_clubs"] == 1
    pred, _, _ = m.project(index, target, strength)
    assert pred["evidence"]["team_maps"] == pred["evidence"]["role_games"] == 10
    f["inputs"]["data_version"]["export_at"] = START
    with pytest.raises(m.Missing, match="future_export"):
        l2.target(f, T)
    for row in local.by_player["p"]:
        row["role"] = "mid"
    with pytest.raises(m.Missing, match="short_role_history"):
        m.project(l2._index(local), target, strength)


@pytest.fixture
def center(tmp_path):
    with closing(sqlite3.connect(tmp_path / "lol.db")) as con:
        con.executescript("""
          CREATE TABLE market_state(platform,market_key,last_event_id,open,last_seen);
          CREATE TABLE market_events(id,platform,market_key,team,opponent,observed_at,line);
          CREATE TABLE lol_settlements(id INTEGER PRIMARY KEY,unit_key,sid,pid,stat,scope,status,actual,settled_at);
          CREATE TABLE c_games(sid,gid,start_utc,length_s,game_n,remake,chronobreak);
        """)
        con.execute("INSERT INTO market_state VALUES('prizepicks','mk',1,1,?)", (MADE,))
        con.execute("INSERT INTO market_events VALUES(1,'prizepicks','mk',?,?,?,7.5)", (*CLUBS, MADE))
        yield con


def test_lol_native_source_verified_parent_replay_and_void(tmp_path, center, local, monkeypatch):
    f = league()
    _, event, _ = winner(f)
    monkeypatch.setattr(odds, "_EV", {"at": T - 40, "data": [event]})
    monkeypatch.setattr(odds, "upcoming_events", lambda: pytest.fail("no data call"))
    frozen = copy.deepcopy(f)
    data = [(MADE, f)]
    assert l1.observe(center, local, data, clock=lambda: T + 1.0000002)["forecast"] == 1
    assert l2.observe(center, local, data, clock=lambda: T + 2)["forecast"] == 1
    page = read(tmp_path, "lol")
    row = check_pair(page, l2.VERSION)
    assert row["candidate_version"].endswith("+elo_midpoint")
    assert row["evidence"]["strength"]["market_id"] == "series"
    assert row["tail_method"] == "role_map_mixture" and row["raw_candidate_push"] == 0
    assert 0 < row["raw_candidate_over"] < 1 and f == frozen
    monkeypatch.setattr(odds, "_EV", {"at": T - 5, "data": []})
    assert not l2.observe(center, local, data, clock=lambda: T + 3).get("forecast")
    center.execute("INSERT INTO c_games VALUES('next','current-game',?,1700,1,0,0)", (START,))
    assert event_clock.lol(center, tmp_path, clock=lambda: T + 12000) == 1
    for i, (status, value) in enumerate((("graded", 11), ("void", None))):
        center.execute(
            """INSERT INTO lol_settlements VALUES(?,'prizepicks|mk|7.5','next','p','kills',
                          'maps_1_2_3',?,?,?)""",
            (i + 1, status, value, op.iso(T + 20000 + i)),
        )
        counts = l1.observe(center, local, [], clock=lambda i=i: T + 22000 + i)
        assert counts["settled" if i == 0 else "corrected"] == 1
        results = report.evaluate([read(tmp_path, "lol")], now=T + 23000)
        assert not results["automatic_release"] and len(results["groups"]) == 2
        for g in results["groups"]:
            assert g["verified_matched"]["n"] == 1 - i and g["voids"] == i
    with closing(op.reader(tmp_path)) as db:
        assert db.execute("SELECT status FROM results ORDER BY id").fetchall() == [("played",), ("void",)]
        assert db.execute("SELECT count(*) FROM pairs").fetchone() == (2,)


def test_closed_changed_and_mutated_lol_quotes_and_switches(center, local, monkeypatch, tmp_path):
    f = league()
    data = [(MADE, f)]
    l1.observe(center, local, data, clock=lambda: T + 1)
    for key in (
        "SCOUT_MOBA_EXPOSURE",
        "SCOUT_MOBA_EXPOSURE_LOL",
        "SCOUT_SETTLED_FEEDBACK",
        "SCOUT_OPPORTUNITY_LOL",
    ):
        with monkeypatch.context() as switch:
            switch.setenv(key, "0")
            assert not l2.observe(center, local, data, clock=lambda: T + 2)
    later = [(op.iso(T + 1), f)]
    assert not l2.observe(center, local, later, clock=lambda: T + 2).get("forecast")
    center.execute("UPDATE market_state SET open=0")
    assert not l2.observe(center, local, data, clock=lambda: T + 2).get("forecast")
    center.execute("UPDATE market_state SET open=1")
    for fields in ({"line": 8}, {"quote_event_id": 2}, {"series_start": END}, {"model_version": "other"}):
        assert not l2.observe(center, local, [(MADE, dict(f, **fields))], clock=lambda: T + 2).get(
            "forecast"
        )
    assert len(read(tmp_path, "lol")["rows"]) == 1
    assert l2.observe(center, local, data, clock=lambda: T + 2)["forecast"] == 1
    row = check_pair(read(tmp_path, "lol"), l2.VERSION)
    assert row["candidate_version"].endswith("+elo")
    page = read(tmp_path, "lol")
    page["rows"][1]["row"]["candidate"] += 1
    with pytest.raises(ValueError, match="changed batch"):
        report.evaluate([page], now=T + 30)


def test_worker_commits_original_before_optional_failure(tmp_path, monkeypatch):
    from lol.center import store
    from lol.tests.test_audit_g_lol import _world

    path = tmp_path / "center.db"
    monkeypatch.setenv("LOL_CENTER_DB", str(path))
    monkeypatch.setenv("PREGAME_NEWS_LOL_DB", str(tmp_path / "news.db"))
    monkeypatch.setenv("SCOUT_GRADECORE_SHADOW", "0")
    saved = []

    def fail(db, history, news):
        with closing(sqlite3.connect(path)) as connection:
            saved.extend(connection.execute("SELECT state_sha FROM lol_forecasts"))
        assert len(news) == 1
        raise RuntimeError("sensitive details")

    monkeypatch.setattr(l2, "observe", fail)
    with closing(store.connect()) as con:
        db, _, _ = _world(con, tmp_path, monkeypatch)
        with closing(db):
            status = forecast.run(con, db)
            assert status["saved"] == 1 and status["_map_exposure"] == {"error": "RuntimeError"}
            assert len(saved) == 1
            assert [tuple(r) for r in con.execute("SELECT state_sha FROM lol_forecasts")] == saved
            again = forecast.run(con, db)
            assert again["unchanged"] == 1 and "_map_exposure" not in again
