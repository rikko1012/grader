"""A transient NFL roster miss cannot re-date proof or hide fresh offers."""
from contextlib import closing
import json
import sqlite3
from types import SimpleNamespace
import zlib

import pytest
from sports import listed, listed_defense as defense, listed_research as research
from sports.tests.test_receiving_namesakes_1215 import RECEIVER, games, offer
from sports.tests.test_nfl_transfer_1214 import body
from sports.tests.test_period_inventory_1213 import NOW, read


def prepare(tmp_path, at=NOW):
    root = tmp_path / "new_sports"
    root.mkdir(exist_ok=True)
    cache = tmp_path / "cache.db"
    data = body()
    data["team"] = {"id": "16", "abbreviation": "MIN"}
    data["athletes"][0]["items"][0].update(id=RECEIVER, displayName="Justin Jefferson",
                                         position={"abbreviation": "WR"})
    with closing(sqlite3.connect(cache)) as db, db:
        db.execute("CREATE TABLE kv(bucket,name,at,data)")
        db.execute("INSERT INTO kv VALUES('espn:roster','nfl:16',?,?)",
                   (at - 40, zlib.compress(json.dumps(data).encode())))
    send(root, at, [offer()])
    return root, cache


def send(root, at, rows):
    listed.write(root, "nfl", "underdog", dict(v=1, league="nfl", book="underdog", at=at, rows=rows))


@pytest.mark.parametrize("pause,cpu,result", [(.8, .2, "ok"), (1.66, .1, "deadline"), (.8, .66, "deadline")])
def test_same_read_waits_only_for_spare_io(tmp_path, monkeypatch, pause, cpu, result):
    _, path = prepare(tmp_path)
    wall = iter([0.0])
    spent = iter([0.0])
    monkeypatch.setattr(defense, "time", SimpleNamespace(monotonic=lambda: next(wall, pause),
                                                       process_time=lambda: next(spent, cpu)))
    stats = {}
    rows = defense.read(path, NOW, publish_ttl=2400, include_offense=True, diagnostics=stats)
    assert bool(rows) == (result == "ok")
    assert stats == {"roster_read": result}


@pytest.mark.parametrize("cause", ["deadline", "busy"])
def test_damaged_read_leaves_original_clock_and_live_quotes(games, tmp_path, monkeypatch, cause):
    monkeypatch.setenv("SPORTS_NFL_ROSTER_WAIT", "1")
    root, path = prepare(tmp_path)
    target = root / "listed-nfl-stats.json"
    assert research.run(root, NOW)["nfl"] == 1
    saved = target.read_bytes()
    key = research.binding("nfl", offer())
    assert json.loads(saved)["series"][key][0] == RECEIVER
    at = NOW + 827
    other = offer("rec", "Receptions", "q1")
    other[0] = "new"
    send(root, at, [other])
    with monkeypatch.context() as patch, closing(sqlite3.connect(path)) as db:
        if cause == "busy":
            db.execute("BEGIN EXCLUSIVE")
        else:
            times = iter([0.0])
            patch.setattr(defense, "time", SimpleNamespace(monotonic=lambda: next(times, 2.0),
                                                          process_time=lambda: 0.1))
        assert research.run(root, at)["nfl"] == "roster_deferred"
        metrics = json.loads((root/"period-research.json").read_bytes())["leagues"]["nfl"]
        assert metrics["roster_read"] == cause and metrics["roster_ids"] == 0
        assert target.read_bytes() == saved
        current = read(root, "nfl", at)
        assert current["books"][0]["rows"] == [other]
        assert current["research"]["at"] == NOW
        assert research.binding("nfl", other) not in current["research"]["series"]
    # A genuine withdrawal is effective on the next clean run.
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DELETE FROM kv")
    send(root, at + 1, [offer()])
    assert research.run(root, at + 1)["nfl"] == 0
    assert not json.loads(target.read_bytes())["series"]


@pytest.mark.parametrize("mode", ["absent", "expired", "future", "disabled", "invalid", "empty", "wrong_league"])
def test_no_hold_when_not_allowed(games, tmp_path, monkeypatch, mode):
    monkeypatch.setenv("SPORTS_NFL_ROSTER_WAIT", "0" if mode == "disabled" else "1")
    root, path = prepare(tmp_path)
    target = root / "listed-nfl-stats.json"
    assert research.run(root, NOW)["nfl"] == 1
    original = json.loads(target.read_bytes())
    at = NOW + (1200 if mode == "expired" else 700)
    if mode == "absent":
        target.unlink()
    elif mode in ("wrong_league", "future", "empty"):
        if mode == "wrong_league":
            original["league"] = "nba"
        if mode == "future":
            original["at"] = at + 1
        if mode == "empty":
            original["series"] = {}
        target.write_text(json.dumps(original, separators=(",", ":")))
    send(root, at, [offer()])
    with closing(sqlite3.connect(path)) as db:
        if mode == "invalid":
            db.execute("UPDATE kv SET data=?", (b"bad",))
            db.commit()
        else:
            db.execute("BEGIN EXCLUSIVE")
        assert research.run(root, at)["nfl"] == 0
    assert json.loads(target.read_bytes())["at"] == at
    assert not json.loads(target.read_bytes())["series"]
