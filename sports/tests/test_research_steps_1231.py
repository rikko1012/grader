"""A league too large for one turn is read in steps: the same bytes as one read, and never a part of a league."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import os
import shutil
import sqlite3
from types import SimpleNamespace

import pytest

from offer_contracts.research import pack
from sports import research_catalog as reader, research_publish as pub, research_steps as steps
from sports.new_sports import history, store
from sports.tests.test_research_turns_1231 import HOUR, T0, World

NOW = datetime.fromtimestamp(T0, timezone.utc)
PLAYERS = 40


def _rows(sport, players=range(1, PLAYERS + 1), days=range(1, 26), seen=3, bump=0):
    out = []
    for pid in players:
        for day in days:
            start = NOW - timedelta(days=day)
            box = ({"min": 20, "pts": pid + day + bump, "reb": day % 7, "ast": 2} if sport == "cbb" else
                   {"rush_yds": pid + day + bump, "rush_att": 5, "rec": day % 3})
            out.append(history._row(sport, "espn", day * 10 + pid % 5, pid, f"Made Up {pid:03}", f"T{pid % 5}", f"O{(day + pid) % 5}",
                                    start.isoformat(), (start + timedelta(hours=seen)).isoformat(), box, completed=True,
                                    position="G" if sport == "cbb" else "RB", team_id=pid % 5 + 1, opponent_id=100 + (day + pid) % 5))
    return out


@pytest.fixture(scope="module")
def stores(tmp_path_factory):
    folder = tmp_path_factory.mktemp("leagues")
    for sport in steps.SPORTS:
        store.append(folder / (sport + ".db"), _rows(sport))
        with closing(sqlite3.connect(folder / (sport + ".db"))) as con:
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    return folder


@pytest.fixture
def world(monkeypatch, tmp_path, stores):
    """The fake clock moves one second per player read, so 40 players never fit into one turn."""
    w = World(monkeypatch, tmp_path)
    monkeypatch.setenv("SPORTS_RESEARCH_STEPS_1231", "1")
    monkeypatch.setattr(steps, "time", reader.time)
    for sport in steps.SPORTS:
        (tmp_path / "new_sports" / sport).mkdir(parents=True)
        shutil.copy(stores / (sport + ".db"), db(sport))
    w.pace, w.read = 1, []
    real = reader._adder

    def slow(*a):
        add = real(*a)

        def one(games):
            w.now += w.pace
            w.read.append(games[0]["player_id"] if games else None)
            add(games)
        return one
    monkeypatch.setattr(reader, "_adder", slow)
    w.folder = pub.folder()
    w.folder.mkdir(parents=True)
    return w


def db(sport="cbb"):
    return reader.config.DATA_DIR / "new_sports" / sport / "history.db"


def turn(w, sport="cbb", at=None, seconds=20, guard=None):
    w.read.clear()
    doc = steps.build(sport, int(w.now) if at is None else at, reader.time.monotonic() + seconds, guard, w.folder)
    return doc, reader.failed


def whole(monkeypatch, w, sport, at):
    """The former single read, given all the time it needs."""
    with monkeypatch.context() as m:
        m.setattr(w, "pace", 0)
        doc = _BUILD(sport, at, reader.time.monotonic() + 1000)
    assert doc and doc["defense"]
    return pack(doc)


_BUILD = reader.build


@pytest.mark.parametrize("sport", steps.SPORTS)
def test_steps_give_the_bytes_of_one_read_even_with_imports_between_them(world, monkeypatch, sport):
    at = int(world.now)
    expected = whole(monkeypatch, world, sport, at)
    seen, doc = [], None
    for n in range(1, 6):
        doc, word = turn(world, sport, at)
        seen += world.read
        if doc:
            break
        assert word == "step" and steps._file(world.folder, sport).stat().st_size < 1_000_000
        # New results of a player already read and of one still to come; the second also claims an earlier time.
        store.append(db(sport), _rows(sport, (n, 90 + n), range(1, 3), seen=20, bump=500))
        store.append(db(sport), _rows(sport, (95 + n,), range(3, 5), seen=4, bump=900))
    assert n == 3 and pack(doc) == expected
    assert len(seen) == len(set(seen)) == PLAYERS                       # every player read once
    # The next build has what was imported meanwhile.
    (world.folder / f"{sport}.json").write_bytes(b"{}")
    steps.published(world.folder, sport, at)
    world.now += 4 * HOUR
    world.pace = 0
    doc, word = turn(world, sport)
    assert any(row[2] == "Made Up 096" for row in doc["players"]) and word == ""


def test_the_job_publishes_only_a_complete_league_and_the_former_file_stays(world):
    for sp in pub.SPORTS:
        world.file(sp, 8 * HOUR)
    os.unlink(world.folder / "cfb.json")
    done = {}
    for n in range(1, 41):
        world.pass_()
        for sp in world.new() - set(done):
            done[sp] = n
        for sp in set(steps.SPORTS) - set(done):
            path = world.folder / (sp + ".json")
            assert not path.exists() if sp == "cfb" else path.read_bytes() == b"{}"
    assert set(done) == set(pub.SPORTS)
    assert max(p["took"] for p in world.passes) <= 27
    assert max(n for sp, n in done.items() if sp not in steps.SPORTS) <= 14     # a league in steps holds nobody up
    assert max(done.values()) <= 20
    for sp in steps.SPORTS:
        doc = json.loads((world.folder / (sp + ".json")).read_bytes())
        assert len(doc["players"]) == PLAYERS and doc["defense"]
        assert (world.folder / (sp + ".json")).stat().st_mtime == doc["at"]     # its age is the age of the data
        assert not steps._file(world.folder, sp).exists()
    assert all(any("roles" in p["order"] for p in pair) for pair in zip(world.passes, world.passes[1:]))


def _replaced(path):
    new = path.with_name("restored.db")
    with closing(sqlite3.connect(path)) as a, closing(sqlite3.connect(new)) as b:
        a.backup(b)
        b.execute("PRAGMA journal_mode=DELETE")
    with closing(sqlite3.connect(path)) as a:
        a.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        a.execute("PRAGMA journal_mode=DELETE")
    os.replace(new, path)


def _vacuumed(path):
    with closing(sqlite3.connect(path)) as con:
        con.execute("VACUUM")


def _cut(path):
    with closing(sqlite3.connect(path)) as con, con:
        con.execute("DELETE FROM observations WHERE rowid=(SELECT MAX(rowid) FROM observations)")


@pytest.mark.parametrize("change", [_replaced, _vacuumed, _cut])
def test_a_changed_source_file_starts_over(world, monkeypatch, change):
    at = int(world.now)
    assert turn(world) == (None, "step")
    first = list(world.read)
    change(db())
    later = at + 60
    assert turn(world, at=later) == (None, "step")
    assert world.read[:3] == first[:3]                                  # from the first player, not behind the last
    for _ in range(4):
        doc, word = turn(world, at=later + 60)
        if doc:
            break
    assert doc["at"] == later and pack(doc) == whole(monkeypatch, world, "cbb", later)


def test_a_stop_in_a_step_or_after_the_publication_never_mixes_builds(world, monkeypatch):
    at = int(world.now)
    turn(world)
    saved = steps._file(world.folder, "cbb").read_bytes()
    with monkeypatch.context() as m:
        m.setattr(steps, "_save", lambda *a: (_ for _ in ()).throw(KeyboardInterrupt()))
        with pytest.raises(KeyboardInterrupt):
            turn(world)
    assert steps._file(world.folder, "cbb").read_bytes() == saved
    for _ in range(3):
        doc, word = turn(world)
    assert pack(doc) == whole(monkeypatch, world, "cbb", at)
    # The catalog is on disk but its sums were not removed any more: they are not published a second time.
    path = world.folder / "cbb.json"
    path.write_bytes(pack(doc))
    os.utime(path, (world.now, world.now))
    world.now += 4 * HOUR
    assert steps._file(world.folder, "cbb").exists()
    assert turn(world) == (None, "step") and len(world.read) >= 15
    assert json.loads(steps._file(world.folder, "cbb").read_bytes().splitlines()[0])["at"] > at + HOUR


@pytest.mark.parametrize("damage", ["cut", "text", "other", "old", "empty"])
def test_a_damaged_foreign_or_old_step_file_starts_over(world, damage):
    turn(world)
    path = steps._file(world.folder, "cbb")
    lines = path.read_bytes().splitlines(keepends=True)
    if damage == "cut":
        path.write_bytes(b"".join(lines[:-1]))
    elif damage == "text":
        path.write_bytes(lines[0] + b'{"cells":[[0,0,0,0,"x",1,["y"]]]}\n' + lines[-1])
    elif damage == "other":
        path.write_bytes(b"".join(lines).replace(b'"sport":"cbb"', b'"sport":"cfb"', 1))
    elif damage == "empty":
        path.write_bytes(b"")
    else:
        world.now += steps.MAX_AGE
    first = world.read[0]
    assert turn(world) == (None, "step") and world.read[0] == first


def test_limits_keep_or_drop_the_sums_and_name_the_reason(world, monkeypatch):
    class Full(RuntimeError):
        pass
    calls = []

    def guard():
        calls.append(1)
        if len(calls) > 4:
            raise Full
    assert turn(world, guard=guard) == (None, "step") and len(world.read) == 4  # complete players are kept
    with pytest.raises(Full):
        turn(world, guard=guard)                                                # nothing read: the caller names it
    path = steps._file(world.folder, "cbb")
    kept = path.read_bytes()
    assert turn(world, seconds=0) == (None, "time") and path.read_bytes() == kept
    monkeypatch.setattr(steps, "MAX_BYTES", len(kept) + 10)
    assert turn(world) == (None, "size")
    assert not path.exists() and not list(world.folder.glob("*tmp*"))


def test_a_bad_row_is_named_and_its_repair_is_read_by_the_next_build(world):
    with closing(sqlite3.connect(db())) as con, con:
        good = con.execute("SELECT rowid,payload FROM observations WHERE player='cbb:espn:9' LIMIT 1").fetchone()
        con.execute("UPDATE observations SET payload='{' WHERE rowid=?", good[:1])
    world.pace = 0
    assert turn(world)[1] == "bad_row" and not steps._file(world.folder, "cbb").exists()
    with closing(sqlite3.connect(db())) as con, con:
        con.execute("UPDATE observations SET payload=? WHERE rowid=?", good[::-1])
    assert turn(world)[0]["players"]


def test_switch_off_is_one_read_and_other_sports_never_step(world, monkeypatch):
    assert steps.on("cbb") and steps.on("cfb") and not steps.on("nhl") and not steps.on("nba")
    monkeypatch.setenv("SPORTS_RESEARCH_STEPS_1231", "0")
    assert not steps.on("cbb")
    monkeypatch.setattr(pub, "SPORTS", ("cbb",))
    monkeypatch.setattr(reader, "build", _BUILD)
    assert pub.run(18) == {"cbb": "time"}
    world.now += 1000
    world.pace = 0
    assert pub.run(18) == {"cbb": "published"} and not list(world.folder.glob("*.steps*"))


def test_the_player_index_serves_every_step(stores):
    seen = []
    with closing(sqlite3.connect(stores / "cbb.db")) as con:
        con.row_factory = sqlite3.Row
        con.set_trace_callback(seen.append)
        c = SimpleNamespace(sport="cbb", min_time=T0 - 120 * 86400, at=T0)
        list(reader._players(con, c, float("inf"), "cbb:espn:1", 5))
        con.set_trace_callback(None)
        sql = next(s for s in seen if "FROM observations o" in s)
        plan = " ".join(r[3] for r in con.execute("EXPLAIN QUERY PLAN " + sql))
    # Not only this machine's choice: GitHub's SQLite took revision_latest, which cannot pass over earlier seasons.
    assert "INDEXED BY player_history" in sql and "player_history" in plan and "TEMP B-TREE" not in plan
