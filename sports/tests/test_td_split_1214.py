import base64
import json
import sqlite3
import time
import zlib
from contextlib import closing

import pytest

from forecast_feedback import opportunity as op
from sports import listed, listed_research as lr, store
from sports.model import td_split as td

NOW = op.ts("2026-12-15T00:00:00Z")
ISO = listed.iso
EID = "nfl:espn:987"
PLAYER = "nfl:player:espn:85"


def sample(i, n, opp="BUF"):
    return {
        "game": str(i),
        "start": ISO(NOW - i * 86400),
        "ended": ISO(NOW - i * 86400 + 12000),
        "known": ISO(NOW - i * 86400 + 12100),
        "players": [
            (
                str(pid),
                "RB",
                "KC",
                opp,
                {
                    p: (6 + j, int((pid * i) % 11 == 0), 2, int(pid == 85 and n > 3 and j > 0))
                    for j, p in enumerate(td.PERIODS)
                },
            )
            for pid in [85, 21, 22, 41, 42]
        ],
    }


def games():
    return [sample(i, i, "BUF" if i <= 5 else "JAX") for i in range(1, 14)]


def source():
    return listed.make_row(
        "offer",
        NOW + 2700,
        "game",
        "book-85",
        "Real Name",
        "KC",
        "BUF",
        "RB",
        "rush_rec_td",
        "Anytime TD",
        "full_game",
        0.5,
        1.41,
        None,
    )


def selection(r):
    return td.quote(
        (r, "85", {"projection": 0.21, "model": "history-p1"}, NOW - 200, NOW - 100),
        {PLAYER: "KC"},
        {(r[1], frozenset(("KC", "BUF"))): {EID}},
    )


def test_forecasts_usage_and_splits_change_independently():
    def forecast(data, p):
        return td.opportunity(data, "85", "RB", p, "BUF", NOW)

    g = games()
    base = forecast(g, "full_game")
    split = forecast(g, "q1")
    assert 0 < base["over"] < 1 and split["over"] != base["over"]
    assert base["opponent_games"] == 5 and base["n"] == 13
    g[0]["players"][0][4]["full_game"] = (20, 0, 2, 0)
    assert forecast(g, "full_game")["mean"] > base["mean"]
    assert forecast(g, "q1") == split
    assert forecast(g[:2], "full_game")["missing"] == "limited_role_data"
    with pytest.raises(ValueError):
        forecast(g + [g[0]], "q1")
    with pytest.raises(ValueError):
        forecast([dict(g[0], known=ISO(NOW + 5))] + g[1:], "q1")


@pytest.mark.parametrize(
    "field,value",
    [
        (7, "CB"),
        (8, "first_td_scorer"),
        (9, "Scorer"),
        (10, "q2"),
        (11, 1.5),
        (12, None),
        (14, 1),
        (1, NOW),
        (13, -1),
        (3, ""),
        (0, None),
    ],
)
def test_only_supported_offensive_markets(field, value):
    r = source()
    assert td.eligible(r, NOW)
    r[field] = value
    assert not td.eligible(r, NOW)


def test_one_sided_identity_and_trade():
    r = source()
    e = selection(r)
    assert e["sides"] == ["over"] and e["prices"] == {"over": 1.41, "under": None}
    assert td.quote((r, "85", {}, NOW, NOW), {PLAYER: "DAL"}, {(r[1], frozenset(("KC", "BUF"))): {EID}}) is None
    assert (
        td.quote(
            (r, "85", {}, NOW, NOW), {PLAYER: "KC"}, {(r[1], frozenset(("KC", "BUF"))): {EID, "nfl:espn:2"}}
        )
        is None
    )
    r.append(NOW + 2)
    assert not td.eligible(r, NOW)


def ledger():
    con = sqlite3.connect(":memory:")
    td.schema(con)
    return con


def test_first_seal_stale_and_mutation():
    q = selection(source())
    with closing(ledger()) as db:
        assert td.freeze(db, q, games(), lambda: NOW + 730) == "stale"
        assert td.freeze(db, q, games(), lambda: NOW) == "saved"
        assert td.freeze(db, dict(q, offer="new"), games(), lambda: NOW + 1) == "duplicate"
        k, raw, check = db.execute("SELECT k,body,checksum FROM td").fetchone()
        saved = td.decode(raw, check, k)
        assert saved["forecast"]["n"] == 13 and saved["quote"] == q
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE td SET sealed=0")
        with pytest.raises(ValueError):
            td.decode(raw, "bad", k)
        with pytest.raises(ValueError):
            td.decode(raw, check, k[::-1])


def facts():
    return {
        "status": "final",
        "start_utc": ISO(NOW + 2700),
        "not_started": {"record_id": "a", "observed_at": ISO(NOW + 150), "seen_at": ISO(NOW + 200)},
        "first_live": {"record_id": "b", "observed_at": ISO(NOW + 2820), "status": "in_progress"},
    }


def test_corrected_splits_and_unresolved_results(tmp_path, monkeypatch):
    from sports.model import fwdrec

    q = selection(source())
    whole = {
        "game": "987",
        "start": q["start"],
        "known": ISO(NOW + 13500),
        "teams": ["BUF", "KC"],
        "players": [["85", "RB", "KC", "BUF", {"full_game": [8, 1, 3, 1]}]],
    }
    with closing(ledger()) as db:
        assert td.freeze(db, q, games(), lambda: NOW) == "saved"
        k, raw, check = db.execute("SELECT k,body,checksum FROM td").fetchone()
        d = td.decode(raw, check, k)
        assert td.result(d, whole, facts())["actual"] == 2
        assert td.result(d, dict(whole, players=[]), facts())["state"] == "pending"
        assert td.result(d, dict(whole, teams=["BUF", "SEA"]), facts())["state"] == "pending"
        assert td.result(d, whole, dict(facts(), not_started=None))["state"] == "diagnostic"
        assert td.result(d, dict(whole, game="78"), facts()) is None
        assert td.result(dict(d, quote=dict(q, period="q1")), whole, facts())["state"] == "pending"
        monkeypatch.setattr(fwdrec, "_event_facts", lambda c, e: facts())

        def visit(n):
            return td.review(db, None, {"987": whole}, NOW + 16000 + n * 8500, time.monotonic() + 2)

        assert visit(0) == 1 and visit(1) == 0
        whole["players"][0][4]["full_game"] = [5, 0, 2, 0]
        assert visit(2) == 1
        assert [json.loads(r[0])["actual"] for r in db.execute("SELECT result FROM outcomes ORDER BY seq")] == [
            2,
            0,
        ]
        assert db.execute("SELECT checksum FROM td").fetchone()[0] == check


def match_db(tmp_path):
    from sports.tests.test_period_inventory_1213 import game_db

    con = game_db(tmp_path / "games.db")
    con.executescript("""ALTER TABLE sports_game_players ADD COLUMN position TEXT;
        CREATE TABLE sports_game_teams(league,event_id,team_id,opp_id,stats);
        CREATE TABLE sports_game_plays_z(league,event_id,cols,data);""")
    con.execute(
        "INSERT INTO sports_game_games VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            "nfl",
            "12",
            ISO(NOW - 70000),
            "h",
            "a",
            "KC",
            "BUF",
            4,
            "full",
            1,
            ISO(NOW - 65000),
            ISO(NOW - 63000),
            "post",
            2,
            "full",
            1,
        ),
    )
    raw = {"rushing.rushingAttempts": 1, "rushing.rushingTouchdowns": 1, "rushing.rushingYards": 10}
    con.execute(
        "INSERT INTO sports_game_players VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        ("nfl", "12", "real name", "Real Name", "85", "h", "a", 1, json.dumps(raw), 1, "RB"),
    )
    for club, opp in (("h", "a"), ("a", "h")):
        con.execute(
            "INSERT INTO sports_game_teams VALUES(?,?,?,?,?)",
            ("nfl", "12", club, opp, json.dumps({"completions": 0, "rushingAttempts": int(club == "h")})),
        )
    plays = [
        [
            "p" + str(i),
            i,
            i,
            "Rushing Touchdown" if i == 2 else "Time Out",
            10,
            None,
            json.dumps([{"id": "85", "role": "rusher"}]),
        ]
        for i in range(1, 5)
    ]
    con.execute(
        "INSERT INTO sports_game_plays_z VALUES(?,?,?,?)",
        (
            "nfl",
            "12",
            "play_id,seq,period,type,yards,scoring_type,athletes",
            base64.b64encode(zlib.compress(json.dumps(plays).encode())).decode(),
        ),
    )
    con.commit()
    return con


def test_zero_proof_requires_complete_total_and_quarter_requires_full_pbp(tmp_path):
    with closing(match_db(tmp_path)) as raw:

        def boxes():
            g = raw.execute("SELECT * FROM sports_game_games WHERE league='nfl'").fetchone()
            return td.extract(raw, g, NOW)["players"]

        parts = boxes()[0][-1]
        assert parts == {"full_game": (1, 1, 0, 0), "q1": (0, 0, 0, 0), "first_half": (1, 1, 0, 0)}
        raw.execute("UPDATE sports_game_games SET n_plays=5")
        assert boxes()[0][-1] == {"full_game": (1, 1, 0, 0)}
        raw.execute("UPDATE sports_game_teams SET stats='{}' WHERE team_id='h'")
        assert not boxes()


def test_real_cache_and_match_correction(tmp_path):
    with closing(match_db(tmp_path)) as source, closing(ledger()) as dest:

        def load():
            keys, left = td.materialize(dest, source, NOW, time.monotonic() + 3)
            assert left == 0
            return td.load_games(dest, keys)

        assert len(load()) == 1 and load()[0]["players"][0][-1]["first_half"][1] == 1
        source.execute("UPDATE sports_game_games SET fetched_at=? WHERE league='nfl'", (ISO(NOW + 20),))
        source.commit()
        assert not load()


def test_offer_cache_requires_matching_id_and_clock(tmp_path):
    r = source()
    p = listed._path(tmp_path, "nfl", "underdog")
    p.write_text(json.dumps(dict(v=1, league="nfl", book="underdog", rows=[r], at=NOW)))
    t = tmp_path / "listed-nfl-stats.json"
    record = dict(v=1, league="nfl", at=NOW, series={lr.binding("nfl", r): ["85", [], {"projection": 0}]})
    t.write_text(json.dumps(record))
    assert td.slate(tmp_path, NOW)[0][1] == "85"
    assert not td.slate(tmp_path, NOW + 901)
    t.write_text(json.dumps(dict(record, at=NOW + 1)))
    assert not td.slate(tmp_path, NOW)


def test_canonical_mapping_and_time(tmp_path):
    from sports.contracts import Team, Membership, Event

    t = ISO(NOW - 180)
    records = [
        Team(team_id="nfl:team:espn:" + team, league="nfl", abbr=abbr, name=abbr, observed_at=t, known_at=t)
        for team, abbr in (("20", "KC"), ("40", "BUF"))
    ]
    records.append(
        Membership(player_id=PLAYER, team_id=records[0].team_id, valid_from=t, observed_at=t, known_at=t)
    )
    records.append(
        Event(
            EID,
            "nfl",
            2026,
            "regular",
            records[0].team_id,
            records[1].team_id,
            ISO(NOW + 2700),
            "espn",
            status="scheduled",
            observed_at=t,
            known_at=t,
        )
    )
    path = tmp_path / "canonical.db"
    with closing(store.connect(path)) as db:
        store.put_many(db, records)
    with closing(store.connect(path, read_only=True)) as db:
        clubs, events = td.current(db, NOW)
    with closing(store.connect(path, read_only=True)) as db:
        assert td.current(db, NOW, [85, "85"]) == (clubs, events)
        assert not td.current(db, NOW, ["256"])[0]
    assert clubs[PLAYER] == "KC" and td.quote((source(), "85", {}, NOW, NOW), clubs, events)["event"] == EID


def test_turn_off_without_creating_storage(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORTS_NFL_TD_TRIAL", "0")
    assert td.run(tmp_path) == {"status": "off"}
    assert not list(tmp_path.iterdir())


def test_report_is_private_and_compares_on_played_rows_only(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from sports import api_model
    from sports.model import fwdrec

    monkeypatch.setattr(api_model.config, "DATA_DIR", tmp_path)
    monkeypatch.setenv("RENDER_SERVICE_ID", "test")

    def fetch(role):
        return api_model.admin_model(
            SimpleNamespace(rest="workload-evidence", role=role, query={"sport": "nfl", "basis": "touchdowns"})
        )

    assert fetch("member")[0] == 403
    assert fetch("admin")[1]["status"] == "no_capture"
    assert list(tmp_path.iterdir()) == []
    root = tmp_path / "new_sports" / td.FOLDER
    root.mkdir(parents=True)
    with closing(sqlite3.connect(root / td.FILE)) as con:
        td.schema(con)
        q = selection(source())
        assert td.freeze(con, q, games(), lambda: NOW) == "saved"
        assert fetch("admin")[1]["groups"][0]["status"] == {"unresolved": 1}
        monkeypatch.setattr(fwdrec, "_event_facts", lambda c, e: facts())
        g = {
            "game": "987",
            "start": q["start"],
            "known": ISO(NOW + 13500),
            "teams": ["BUF", "KC"],
            "players": [["85", "RB", "KC", "BUF", {"full_game": [6, 0, 3, 1]}]],
        }
        td.review(con, None, {"987": g}, NOW + 16000, time.monotonic() + 3)
    code, result = fetch("admin")
    assert code == 200 and not result["automatic_release"]
    (group,) = result["groups"]
    assert group["observed"] == group["events"] == 1 and group["sides"] == ("over",)
    assert group["mae"]["line"] == 0.5 and group["mae"]["history_p1"] == pytest.approx(0.79)
    assert 0 < group["occurrence"]["over"]["brier"] < 1
    assert "player" not in json.dumps(result) and "source_event" not in json.dumps(result)


def test_study_validates_all_pregame_evidence_and_leaves_member_store_read_only(tmp_path, monkeypatch):
    # Real canonical schema, cached offers, one completed game with four plays
    # in compressed storage plus three verified dates. Exercise a cold start and a restart.
    from types import SimpleNamespace
    from sports.contracts import Team, Membership, Event

    monkeypatch.setattr(td.shutil, "disk_usage", lambda path: SimpleNamespace(free=3 * 1024**3))
    monkeypatch.setattr(td.time, "time", lambda: NOW)
    monkeypatch.setenv("RENDER_SERVICE_ID", "test")
    with closing(match_db(tmp_path)) as raw:
        for n in range(4):
            start = NOW - (n + 2) * 86400
            args = (str(n + 100), ISO(start), ISO(start + 10000), ISO(start + 11000))
            raw.execute(
                """INSERT INTO sports_game_games SELECT league,?,?,home_id,away_id,home_abbr,
                away_abbr,n_plays,pbp_source,participants,?,?,state,season_type,box_source,completed
                FROM sports_game_games WHERE league='nfl' AND event_id='12'""",
                args,
            )
            for pid in ("85", "111", "112", "113"):
                raw.execute(
                    """INSERT INTO sports_game_players SELECT league,?,player_key,player,?,team_id,
                    opp_id,starter,stats,played,position FROM sports_game_players WHERE league='nfl' AND event_id='12'""",
                    (str(n + 100), pid),
                )
            raw.execute(
                """INSERT INTO sports_game_teams SELECT league,?,team_id,opp_id,stats FROM sports_game_teams
                       WHERE event_id='12'""",
                (str(n + 100),),
            )
        raw.commit()
    t = ISO(NOW - 180)
    records = [
        Team(team_id="nfl:team:espn:" + team, league="nfl", abbr=abbr, name=abbr, observed_at=t, known_at=t)
        for team, abbr in (("20", "KC"), ("40", "BUF"))
    ]
    records.append(
        Membership(player_id=PLAYER, team_id=records[0].team_id, valid_from=t, observed_at=t, known_at=t)
    )
    records.append(
        Event(
            EID,
            "nfl",
            2026,
            "regular",
            records[0].team_id,
            records[1].team_id,
            ISO(NOW + 2700),
            "espn",
            status="scheduled",
            observed_at=t,
            known_at=t,
        )
    )
    with closing(store.connect(tmp_path / "canonical.db")) as db:
        store.put_many(db, records)
    root = tmp_path / "new_sports"
    root.mkdir()
    r = source()
    listed._path(root, "nfl", "underdog").write_text(
        json.dumps(dict(v=1, league="nfl", book="underdog", rows=[r], at=NOW))
    )
    record = dict(v=1, league="nfl", at=NOW, series={lr.binding("nfl", r): ["85", [], {"projection": 0.5}]})
    (root / "listed-nfl-stats.json").write_text(json.dumps(record))

    def digests():
        return {
            p.name: td.hashlib.sha256(p.read_bytes()).hexdigest()
            for d in (tmp_path, root)
            for p in d.iterdir()
            if p.suffix in (".db", ".json")
        }

    original = digests()
    first = td.run(root)
    assert first["counts"]["saved"] == 1
    assert td.run(root)["counts"]["duplicate"] == 1
    assert digests() == original
    assert first["members"] == 1 and first["canonical_events"] == 1
    assert first["stage_ms"]["membership"] >= 0
    from sports.model import td_report

    def interrupted(*args, **kwargs):
        args[-1]("membership")
        raise sqlite3.OperationalError("sensitive fixture must never leave the process")

    monkeypatch.setattr(td, "current", interrupted)
    second = td.run(root)
    assert second["status"] == "error" and second["failed_stage"] == "membership"
    with closing(
        sqlite3.connect((root / td.FOLDER / td.FILE).resolve().as_uri() + "?mode=ro", uri=True)
    ) as con:
        doc = td_report.report(con)[1]
        assert doc["worker"]["error"] == "OperationalError" and doc["rows"] == 1
        assert "sensitive" not in json.dumps(doc) and not doc["worker"]["stale"]
        monkeypatch.setattr(td.time, "time", lambda: NOW + 1300)
        assert td_report.report(con)[1]["worker"]["stale"]
    assert digests() == original


def test_bounded_slate_keeps_conflicting_and_closed_memberships(tmp_path):
    from sports.contracts import Membership, Team

    path = tmp_path / "canonical.db"
    a, b = "nfl:team:espn:12", "nfl:team:espn:22"
    t = ISO(NOW - 10000)
    with closing(store.connect(path)) as con:
        store.put_many(
            con,
            [
                Team(team_id=c, league="nfl", abbr=name, name=name, observed_at=t, known_at=t)
                for c, name in ((a, "KC"), (b, "BUF"))
            ]
            + [
                Membership(player_id=PLAYER, team_id=c, valid_from=t, observed_at=t, known_at=t) for c in (a, b)
            ],
        )
        assert PLAYER not in td.current(con, NOW, ["85"])[0]
        store.put_many(
            con,
            [
                Membership(
                    player_id=PLAYER,
                    team_id=a,
                    valid_from=t,
                    valid_to=ISO(NOW - 500),
                    observed_at=ISO(NOW - 100),
                    known_at=ISO(NOW - 100),
                )
            ],
        )
        assert PLAYER not in td.current(con, NOW - 200, ["85"])[0]
        assert td.current(con, NOW, ["85"])[0] == {PLAYER: "BUF"}
