"""Finished games of an unchanged PrizePicks line stay from one reading to the next.

The first refresh rule dropped every saved game when 300 s had passed, or when ANY write
touched one of the two history files. The collector stamps a coverage row for each box it
reads again, so a pass with no new row at all emptied hundreds of lines. A skater with more
than 256 stored split rows was never saved at all, and a pass that ran out of time threw
away the games of every line it had not reached.
"""
from contextlib import closing
from copy import deepcopy
from datetime import timedelta
import json
import shutil
import sqlite3
from types import SimpleNamespace

import pytest

from offer_contracts import new_sports_prices as wire, nhl_period
from sports.new_sports import member_research, nhl_pp_facts as facts, nhl_sources, source_archive, store
from sports.tests.nhl_period_case import details
from sports.tests.test_nhl_pp_facts_1227 import blocked, db, publish  # noqa: F401
from sports.tests.test_pp_nhl_period_research_1226 import NOW, attach, offer, rows as shown

try:
    from sports.new_sports import nhl_pp_keep as keeper
    RUNNING = keeper.Kept
except ImportError:             # the release before this one
    RUNNING = facts.Facts

LATER = wire.iso(NOW.timestamp() + 60)
SKATER = "nhl:nhl:4"


@pytest.fixture(autouse=True)
def keep(monkeypatch):
    monkeypatch.setenv("SPORTS_NHL_PP_KEEP_1227", "1")


def files(db):
    return db / "history.db", db / "splits" / "history.db"


def sql(path, *statements):
    with closing(sqlite3.connect(path)) as con, con:
        for statement in statements:
            con.execute(*statement) if type(statement) is tuple else con.execute(statement)


def other_skater(row, pid="nhl:nhl:77"):
    return dict(deepcopy(row), player_id=pid)


def logs(rows):
    return [(r.get("research_log") or {}).get("games") for r in rows]


def reread(db):
    """The collector read a finished game again and found nothing new."""
    store.coverage(db / "history.db", "2025020412", wire.iso(NOW.timestamp()), 40)


def add_someone_else(db):
    boxes, rows = details()
    store.append(db / "history.db", [other_skater(boxes[0])])
    store.append(db / "splits" / "history.db", [other_skater(rows[0])])


@pytest.mark.parametrize("write", [reread, add_someone_else])
def test_write_that_leaves_this_skater_alone_keeps_every_game(db, monkeypatch, write):
    _, old = publish(db)
    write(db)
    monkeypatch.setattr(nhl_sources.Window, "single", blocked)
    doc, new = publish(db, 150)
    assert doc["counts"].get("nhl_pp_fact_hits") == 5
    assert doc["counts"]["nhl_pp_1p_fact_hits"] == 4
    assert logs(new) == logs(old) and all(logs(new))


def many_versions(path):
    """Live skaters hold about four stored versions of every game. Only the newest one counts."""
    with closing(sqlite3.connect(path)) as con, con:
        row = con.execute("SELECT * FROM observations WHERE player=?", (SKATER,)).fetchone()
        for i in range(nhl_sources.MAX_REVISIONS + 8):
            seen = wire.iso(wire.ts(row[6]) - 60 - i)
            con.execute("INSERT INTO observations VALUES (?,?,?,?,?,?,?,?)",
                        (f"{i:064x}", *row[1:6], seen, json.dumps(dict(json.loads(row[7]), observed_at=seen, known_at=seen))))


def test_skater_with_many_stored_versions_is_kept_too(db):
    many_versions(db / "splits" / "history.db")
    first, old = publish(db)
    assert all(logs(old))
    assert first["counts"]["nhl_pp_facts_kept"] == 5
    doc, new = publish(db, 150)
    assert doc["counts"]["nhl_pp_1p_fact_hits"] == 4
    assert logs(new) == logs(old)


def test_long_pause_between_two_passes_keeps_every_game(db, monkeypatch):
    _, old = publish(db)
    monkeypatch.setattr(nhl_sources.Window, "single", blocked)
    doc, new = publish(db, 362)
    assert doc["counts"].get("nhl_pp_fact_hits") == 5
    assert logs(new) == logs(old)


def test_half_an_hour_without_a_pass_reads_everything_again(db):
    _, old = publish(db)
    doc, new = publish(db, 1800)
    assert not doc["counts"].get("nhl_pp_fact_hits")
    assert logs(new) == logs(old)


def test_write_during_a_pass_does_not_empty_the_next_one(db, monkeypatch):
    save, wrote = RUNNING.save, []

    def late(self, rows):
        reread(db)
        wrote.append(1)
        return save(self, rows)
    with monkeypatch.context() as m:
        m.setattr(RUNNING, "save", late)
        publish(db)
    assert wrote
    monkeypatch.setattr(nhl_sources.Window, "single", blocked)
    doc, _ = publish(db, 150)
    assert doc["counts"].get("nhl_pp_fact_hits") == 5


@pytest.fixture
def clock(monkeypatch):
    tick = [0.0]
    monkeypatch.setattr(member_research, "time", SimpleNamespace(monotonic=lambda: tick[0]))
    return tick


def test_line_the_clock_did_not_reach_keeps_its_games_for_the_next_pass(db, monkeypatch, clock):
    _, old = publish(db)
    look, seen = RUNNING.lookup, []

    def slow(self, *args):
        seen.append(1)
        if len(seen) == 2:
            clock[0] += 60
        return look(self, *args)
    with monkeypatch.context() as m:
        m.setattr(RUNNING, "lookup", slow)
        doc, short = publish(db, 100)
        assert sum(bool(x) for x in logs(short)) == 2
    monkeypatch.setattr(nhl_sources.Window, "single", blocked)
    doc, new = publish(db, 200)
    assert doc["counts"]["nhl_pp_fact_hits"] == 5
    assert logs(new) == logs(old)


def test_first_period_with_saved_games_does_not_wait_behind_a_full_game_read(db, monkeypatch, clock):
    _, old = publish(db)
    now = NOW + timedelta(seconds=100)
    seen = wire.iso(now.timestamp() - 1)
    offers = [offer("goals", scope="full_game", label="Goals", offer_id="8000")]
    offers.extend(offer(k) for k in nhl_period.LABELS)
    offers.append(offer("assists", scope="full_game", label="Assists", offer_id="8001"))     # a new line
    look = RUNNING.lookup

    def slow(self, row, *args):
        found = look(self, row, *args)
        if found is None:
            clock[0] += 60      # an ordinary read uses up this pass
        return found
    monkeypatch.setattr(RUNNING, "lookup", slow)
    doc = attach(db, [dict(o, observed_at=seen) for o in offers], now=now)
    new = shown(doc, now)
    assert logs(new)[:5] == logs(old)


def fresh(db, seconds, monkeypatch):
    """The same reading by the release before: no saved game, every row read."""
    copy = db.parent / ("copy%s" % seconds)
    shutil.copytree(db, copy)
    for path in (copy / facts.NAME, *copy.rglob("*-card-sources-v1.bin")):
        path.unlink(missing_ok=True)
    with monkeypatch.context() as m:
        m.setenv("SPORTS_NHL_PP_KEEP_1227", "0")
        return publish(copy, seconds)[1]


def box_correction(db):
    row = details()[0][0]
    row["stats"]["goals"] += 1
    store.append(db / "history.db", [dict(row, observed_at=LATER, known_at=LATER)])


def split_correction(db):
    row = next(r for r in details()[1] if r["player_id"] == SKATER)
    row["stats"]["first_period:shots_on_goal"] = 2
    row["context"]["first_period"][1] = 2
    store.append(db / "splits" / "history.db", [dict(row, observed_at=LATER, known_at=LATER)])


def new_game(db):
    for path, row in zip(files(db), (details()[0][0], next(r for r in details()[1] if r["player_id"] == SKATER))):
        start = wire.iso(wire.ts(row["start"]) + 86400)
        row.update(event_id="nhl:nhl:2025020430", start=start, observed_at=LATER, known_at=LATER)
        if path.parent.name == "splits":
            from sports.new_sports import splits
            box = details()[0][0]
            box.update(event_id="nhl:nhl:2025020430", start=start)
            row["context"]["base"] = splits.binding(box)
        store.append(path, [row])


def removed(db):
    sql(db / "splits" / "history.db", ("DELETE FROM observations WHERE player=?", (SKATER,)))


def replaced(db):
    removed(db)
    split_correction(db)


@pytest.mark.parametrize("change", [box_correction, split_correction, new_game, removed, replaced])
def test_new_corrected_or_removed_row_of_the_skater_shows_in_the_next_pass(db, monkeypatch, change):
    _, old = publish(db)
    change(db)
    assert logs(fresh(db, 100, monkeypatch)) != logs(old)
    for seconds in (100, 200):
        _, new = publish(db, seconds)
        assert logs(new) == logs(fresh(db, seconds + 1, monkeypatch))


@pytest.mark.parametrize("target", ["base", "splits"])
def test_archived_rows_send_the_line_back_to_the_ordinary_reader(db, monkeypatch, target):
    """Sealing moves a skater's rows out of the live table. Row numbers are never compared across that."""
    _, old = publish(db)
    folder = db if target == "base" else db / "splits"
    moved = source_archive.rotate(folder, "history", now=NOW + timedelta(days=600), max_rows=40)
    assert moved["status"] == "archived"
    with closing(sqlite3.connect(folder / "history.db")) as con:
        assert not con.execute("SELECT COUNT(*) FROM observations WHERE player=?", (SKATER,)).fetchone()[0]
    for seconds in (100, 200):
        doc, new = publish(db, seconds)
        # A box line never needed the split file. Every other line is read from the live and archived rows.
        assert (doc["counts"].get("nhl_pp_fact_hits") or 0) == (0 if target == "base" else 1)
        assert not doc["counts"].get("nhl_pp_1p_fact_hits")
        assert logs(new) == logs(fresh(db, seconds + 1, monkeypatch)) == logs(old)


def test_archived_split_rows_do_not_stop_a_box_line_from_being_kept(db):
    source_archive.rotate(db / "splits", "history", now=NOW + timedelta(days=600), max_rows=40)
    first, old = publish(db)
    assert first["counts"]["nhl_pp_facts_kept"] == 1 and all(logs(old))
    doc, new = publish(db, 100)
    assert doc["counts"]["nhl_pp_fact_hits"] == 1 and logs(new) == logs(old)


@pytest.mark.parametrize("end", ["base", "splits"])
def test_read_that_lost_its_snapshot_is_never_kept(db, monkeypatch, end):
    """Whatever the ordinary reader found after an interruption may be newer than the rows noted for it."""
    path, live, real = files(db)[end == "splits"], {}, nhl_sources.open_window

    def bind(where, before, con):
        if where == path:
            live["con"] = con
        return real(where, before, con)
    look = RUNNING.lookup

    def interrupt(self, *args):
        found = look(self, *args)
        live["con"].rollback()
        return found
    with monkeypatch.context() as m:
        m.setattr(nhl_sources, "open_window", bind)
        m.setattr(RUNNING, "lookup", interrupt)
        doc, rows = publish(db)
    assert all(logs(rows))
    assert doc["counts"]["nhl_pp_facts_kept"] == (0 if end == "base" else 1)


def test_delivery_that_is_not_released_yet_is_never_fixed_as_the_result(db, monkeypatch):
    """History deliveries publish rows first and release them in a second step."""
    publish(db)
    split_correction(db)
    path = db / "splits" / "history.db"
    sql(path, "CREATE TABLE import_availability (revision TEXT PRIMARY KEY, imported_at TEXT NOT NULL, sha256 TEXT NOT NULL)",
        ("INSERT INTO import_availability SELECT revision,'9999-12-31T23:59:59+00:00','x' FROM observations "
         "WHERE player=? AND observed=(SELECT MAX(observed) FROM observations)", (SKATER,)))
    waiting, before = publish(db, 100)
    assert waiting["counts"]["nhl_pp_1p_fact_hits"] == 0
    assert logs(before) == logs(fresh(db, 100, monkeypatch))
    sql(path, ("UPDATE import_availability SET imported_at=?", (wire.iso(NOW.timestamp() + 130),)))
    doc, after = publish(db, 200)
    assert doc["counts"]["nhl_pp_1p_fact_hits"] == 0
    assert logs(after) == logs(fresh(db, 200, monkeypatch)) != logs(before)


def test_rows_that_were_not_compared_in_time_are_not_used(db, monkeypatch, clock):
    _, old = publish(db)
    reread(db)
    load = RUNNING._load

    def slow(self):
        clock[0] += 1.6         # past half of the pass, before its end
        return load(self)
    with monkeypatch.context() as m:
        m.setattr(RUNNING, "_load", slow)
        doc, new = publish(db, 100, count=1)
        assert not doc["counts"]["nhl_pp_fact_hits"] and doc["counts"]["nhl_pp_facts_waiting"] == 5
        assert logs(new) == logs(old)[:1]


def test_uncompared_line_is_compared_by_the_next_pass_even_without_another_write(db, monkeypatch, clock):
    publish(db)
    split_correction(db)
    load, look = RUNNING._load, RUNNING.lookup

    def slow(self):
        clock[0] += 1.6
        load(self)
        clock[0] += 60          # the pass ends before its first line
    with monkeypatch.context() as m:
        m.setattr(RUNNING, "_load", slow)
        doc, nothing = publish(db, 100)
        assert not any(logs(nothing)) and doc["counts"]["nhl_pp_facts_carried"] == 5
    doc, new = publish(db, 200)
    assert doc["counts"]["nhl_pp_1p_fact_hits"] < 4
    assert logs(new) == logs(fresh(db, 200, monkeypatch))


@pytest.mark.parametrize("before,after", [("0", "1"), ("1", "0")])
def test_the_switch_can_be_turned_at_any_time(db, monkeypatch, before, after):
    monkeypatch.setenv("SPORTS_NHL_PP_KEEP_1227", before)
    _, old = publish(db)
    monkeypatch.setenv("SPORTS_NHL_PP_KEEP_1227", after)
    doc, new = publish(db, 100)
    assert not doc["counts"].get("nhl_pp_fact_hits") and logs(new) == logs(old)
    doc, new = publish(db, 200)
    assert doc["counts"]["nhl_pp_fact_hits"] == 5 and logs(new) == logs(old)


def test_switch_off_is_the_rule_of_before(db, monkeypatch):
    monkeypatch.setenv("SPORTS_NHL_PP_KEEP_1227", "0")
    publish(db)
    header = json.loads((db / facts.NAME).read_bytes()[32:].split(b"\n", 1)[0])
    assert len(header) == 4 and header[0] == wire.iso(NOW.timestamp())
    reread(db)
    doc, _ = publish(db, 100)
    assert not doc["counts"].get("nhl_pp_fact_hits")
    assert not {"nhl_pp_facts_changed", "nhl_pp_facts_waiting", "nhl_pp_facts_carried"} & set(doc["counts"])


def test_file_holds_only_finished_games_and_stays_small(db):
    publish(db)
    blob = (db / facts.NAME).read_bytes()
    assert len(blob) < 2500
    for word in (b"point", b"quote", b"price", b"forecast", b"stake", b"grade", b"sides", b"line", b"Fixture"):
        assert word not in blob


def test_games_read_by_another_reader_are_not_taken_over(db, monkeypatch):
    """A corrected reading rule reaches every line at once, also when the skater has no new row."""
    publish(db)
    monkeypatch.setattr(keeper, "VERSION", "keep-1-another-reader")
    doc, new = publish(db, 150)
    assert not doc["counts"].get("nhl_pp_fact_hits") and all(logs(new))


def test_the_version_names_the_reading_rules():
    assert keeper.VERSION.startswith("keep-1-") and len(keeper.VERSION) == len("keep-1-") + 12


def test_a_file_put_back_from_a_copy_does_not_pass_as_the_one_that_was_read():
    """Other rows can take the same numbers. The rows up to the last mark must still be the same ones."""
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("CREATE TABLE observations (sport, player, event, start, observed)")
        con.execute("CREATE INDEX revision_latest ON observations (sport, player, event, observed)")
        add = "INSERT INTO observations VALUES ('nhl', 'p', ?, 's', ?)"
        con.executemany(add, [("1", "2026-12-01"), ("2", "2026-12-03")])
        source = keeper.Source.__new__(keeper.Source)
        source.con, source.alive, source.marks = con, lambda: True, {}
        old = [2, 2, "2026-12-03"]
        con.execute(add, ("3", "2026-12-05"))
        assert [e for e, _ in source.added("p", old)] == ["3"]
        con.execute("UPDATE observations SET event='9', observed='2026-12-04' WHERE rowid=2")
        source.marks.clear()
        assert source.added("p", old) is None
