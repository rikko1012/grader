"""A missing box position must never be invented as a historical starter."""

from contextlib import closing
import json
import sqlite3
import time
import zlib

import pytest

from sports.model import td_split as td
from sports.model import td_report
from sports.tests.test_td_split_1214 import facts as verified_facts
from sports.tests.test_td_split_1214 import NOW, games, ledger, match_db, selection, source, ISO


def roster(folder, *, at=NOW - 10, group="offense", pos="RB", team="KC", club="12", extra=(), status="Active"):
    path = folder / "cache.db"
    records = [
        dict(
            id=str(pid),
            displayName="Example Player",
            position={"abbreviation": pos},
            status={"type": status.lower(), "name": status},
        )
        for pid in (85, 21, 22, 41, 42, *extra)
    ]
    blob = zlib.compress(
        json.dumps(
            dict(team=dict(abbreviation=team, id=club), athletes=[dict(position=group, items=records)])
        ).encode()
    )
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE IF NOT EXISTS kv(bucket,name,at,data)")
        db.execute("INSERT INTO kv VALUES (?,?,?,?)", ("espn:roster", "nfl:" + club, at, blob))
        db.commit()
    return path


def example(tmp_path, **kw):
    from sports.model import td_roles as roles

    found = roles.read(roster(tmp_path, **kw), NOW, time.monotonic() + 1)
    sample = games()
    for g in sample:
        g["unassigned"] = [(pid, None, c, o, data) for pid, r, c, o, data in g["players"]]
        g["players"] = []
    return found, sample


def test_box_without_positions_and_cache_from_previous_version(tmp_path):
    with closing(match_db(tmp_path)) as source_db, closing(ledger()) as dest:
        source_db.execute("UPDATE sports_game_players SET position=NULL")
        source_db.commit()
        stale = td.extract(
            source_db, source_db.execute("SELECT * FROM sports_game_games WHERE event_id='12'").fetchone(), NOW
        )
        assert stale["players"] == []
        stale.pop("unassigned", None)
        dest.execute(
            "INSERT INTO samples VALUES(?,?,?)", ("12", stale["known"], zlib.compress(td.op.encode(stale)))
        )
        dest.commit()
        keys, left = td.materialize(dest, source_db, NOW, time.monotonic() + 1)
        game = td.load_games(dest, keys)[0]
        assert game["players"] == [] and game["unassigned"][0] == [
            "85",
            None,
            "KC",
            "BUF",
            {"full_game": [1, 1, 0, 0], "first_half": [1, 1, 0, 0], "q1": [0, 0, 0, 0]},
        ]
        assert left == 0
        assert source_db.execute("SELECT position FROM sports_game_players").fetchone()[0] is None
        assert td.materialize(dest, source_db, NOW, time.monotonic() + 1) == (keys, 0)
        source_db.execute("UPDATE sports_game_players SET position='CB'")
        source_db.commit()
        data = td.extract(
            source_db, source_db.execute("SELECT * FROM sports_game_games WHERE event_id='12'").fetchone(), NOW
        )
        assert data["unassigned"] == [] and data["players"] == []


def test_current_role_proved_independently_not_written_into_original_sample(tmp_path, monkeypatch):
    from sports.model import td_roles as roles

    monkeypatch.setenv("RENDER_SERVICE_ID", "test")
    found, sample = example(tmp_path)
    assert len(found) == 5 and roles.on()
    q = selection(source())
    cohort, proof = roles.prepare(sample, found)
    assert all(not g["players"] for g in sample)
    assert all(len(g["players"]) == 5 for g in cohort)
    qq = roles.for_offer(q, found, proof)
    assert "role_source" not in q and qq["role_source"]["team"] == "KC"
    for key, val in (("player", "123"), ("role", "TE"), ("team", "DET")):
        assert roles.for_offer(dict(q, **{key: val}), found, proof) is None
    assert td.key(qq) != td.key(q)
    with closing(ledger()) as db:
        assert td.freeze(db, q, sample, lambda: NOW) == "limited_role_data"
        assert td.freeze(db, qq, cohort, lambda: NOW) == "saved"
        assert td.freeze(db, qq, cohort, lambda: NOW) == "duplicate"
        raw, receipt, k = db.execute("SELECT body,checksum,k FROM td").fetchone()
        d = td.decode(raw, receipt, k)
        assert d["protocol"] == roles.PROTOCOL and d["version"] != td.MODEL
        assert d["forecast"]["n"] == 13
        assert td_report.report(db)[1]["groups"][0]["captured"] == 1
        d["quote"]["role_source"]["position"] = "WR"
        with pytest.raises(ValueError):
            td.decode(zlib.compress(td.op.encode(d)), td.op.digest(d), k)


@pytest.mark.parametrize(
    "bad",
    [
        {"at": NOW + 1},
        {"at": NOW - 43200},
        {"at": None},
        {"group": "defense"},
        {"pos": "S"},
        {"status": "Inactive"},
        {"club": "NaN"},
    ],
)
def test_no_inferred_positions_on_invalid_cache(tmp_path, bad):
    found, _ = example(tmp_path, **bad)
    assert found == {}


@pytest.mark.parametrize("stamp", [ISO(NOW + 1), ISO(NOW - 43200), "unknown"])
def test_fresh_cache_does_not_rejuvenate_a_stale_response(tmp_path, stamp):
    from sports.model import td_roles as roles

    path = roster(tmp_path)
    with closing(sqlite3.connect(path)) as db:
        team = json.loads(zlib.decompress(db.execute("SELECT data FROM kv").fetchone()[0]))
        team["timestamp"] = stamp
        db.execute("UPDATE kv SET data=?", (zlib.compress(td.op.encode(team)),))
        db.commit()
    assert roles.read(path, NOW, time.monotonic() + 1) == {}


def test_transfer_dupes_conflicts(tmp_path):
    from sports.model import td_roles as roles

    found, sample = example(tmp_path, extra=(85,))
    assert len(found) == 4 and "85" not in found
    assert roles.read(roster(tmp_path, team="BUF", club="2"), NOW, time.monotonic() + 1) == {}
    for g in sample:
        g["unassigned"] = [("21", None, "DET", "BUF", {}), ("42", None, "KC", "BUF", {})]
        g["players"] = [("22", "WR", "KC", "BUF", {})]
    seen, _ = roles.prepare(sample, found)
    assert all([x[0] for x in g["players"]] == ["42"] for g in seen)


def test_newest_roster_cannot_rescue_postgame_and_mixed_positions(tmp_path):
    from sports.model import td_roles as roles

    found, samples = example(tmp_path)
    view, proof = roles.prepare(samples, found)
    q = roles.for_offer(selection(source()), found, proof)
    with closing(ledger()) as db:
        assert td.freeze(db, q, view, lambda: NOW) == "saved"
        d = td.decode(*db.execute("SELECT body,checksum,k FROM td").fetchone())
    facts = verified_facts()
    game = dict(samples[0], game="987", start=q["start"], teams=["BUF", "KC"], known=ISO(NOW + 45000))
    assert td.result(d, game, facts)["actual"] == 0
    assert (
        td.result(dict(d, quote=selection(source()), protocol=td.PROTOCOL), game, facts)["state"] == "pending"
    )
    for altered in (
        dict(game, players=[("85", "WR", "KC", "BUF", {})]),
        dict(game, unassigned=[]),
        dict(game, unassigned=[("85", None, "KC", "BUF", {"q1": (0, 0, 1, 1)})]),
    ):
        assert td.result(d, altered, facts)["state"] == "pending"


def test_recheck_roster_expiration_on_seal(tmp_path):
    from sports.model import td_roles as roles

    found, samples = example(tmp_path, at=NOW - 43195)
    view, proof = roles.prepare(samples, found)
    q = roles.for_offer(selection(source()), found, proof)
    with closing(ledger()) as db:
        assert td.freeze(db, q, view, lambda: NOW + 5) == "stale"
        assert td.freeze(db, q, view, iter([NOW, NOW + 5]).__next__) == "late"
        assert db.execute("SELECT COUNT(*) FROM td").fetchone()[0] == 0
