"""Oversized NHL windows must agree with the authoritative reader on every clock."""
from contextlib import closing
from copy import deepcopy
from datetime import timedelta
import sqlite3

import pytest

from sports.new_sports import member_research as mr, nhl_sources, nhl_window, source_archive, splits, store
from sports.tests.test_nhl_exact_1226 import ASOF, AT as CHECKED, NEXT, UD, details
from sports.tests.test_nhl_shared_pages_1226 import _one
from sports.tests.test_nhl_window_1213 import AT, NOW, game


PID = "nhl:nhl:4"
FLAG = "SPORTS_NHL_RANK_OVERFLOW_1228"
ROSTER = [PID] + [f"nhl:nhl:{i}" for i in range(10, 33)]


@pytest.fixture
def many(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORTS_NHL_WINDOW_REUSE", "1")
    monkeypatch.setenv("SPORTS_NHL_LARGE_SLATE_1217", "1")
    monkeypatch.setenv(FLAG, "1")
    path = tmp_path / "nhl" / "history.db"
    # Four corrections for each of 72 games. Some starts coincide.
    store.append(path, [game(PID, g, rev, -8 + rev) for g in range(72) for rev in range(4)])
    return path


@pytest.mark.parametrize("mode", ["ordinary", "imported", "tie", "future", "before_all", "mixed_scope"])
def test_oversized_player_is_read_once_on_this_view_only(many, mode):
    asof = NOW
    if mode == "imported":
        with closing(sqlite3.connect(many)) as db, db:
            db.execute("CREATE TABLE import_availability(revision TEXT PRIMARY KEY, imported_at TEXT)")
            db.execute("INSERT INTO import_availability SELECT revision, ? FROM observations", (NOW,))
    if mode == "tie":
        store.append(many, [game(PID, 0, 8, -5), game(PID, 0, 15, -5)])
    if mode == "future":
        store.append(many, [game(PID, 0, 85, 5)])
    if mode == "before_all":
        asof = (AT - timedelta(hours=2)).isoformat()
    if mode == "mixed_scope":
        store.append(many, [game(PID, 1, 12, -1, "first_period")])
    expected = store.history(many, "nhl", PID, 40, as_of=asof)
    with source_archive.history_snapshot(many) as db:
        window = nhl_sources.Window(many, None, db)
        assert not nhl_window.prime(db, ROSTER, asof, 0, window, primary=True)
        sql = []
        db.set_trace_callback(sql.append)
        actual = window.single(PID, asof)
        assert actual is not None and store._unpack(actual) == expected
        assert len(expected) == (0 if mode == "before_all" else 40)
        assert not window.players and not window.complete_at and not window.dirty
        assert not any("revision,payload," in q for q in sql)
        assert sum("SELECT rowid,payload" in q for q in sql) == bool(expected)
        if mode == "tie":
            assert expected[0]["stats"]["shots_on_goal"] == 15
        if mode == "imported":
            assert expected[0]["known_at"] == NOW and expected[0]["source_known_at"] < NOW


@pytest.mark.parametrize("reason", ["late_import", "future_start", "too_many_games", "text_cap", "disabled",
                                     "ended", "missing_index", "unreadable"])
def test_unproven_selection_falls_back_without_retaining_source(many, monkeypatch, reason):
    if reason == "too_many_games":
        store.append(many, [game(PID, i) for i in range(72, nhl_sources.MAX_REVISIONS + 1)])
    if reason == "disabled":
        monkeypatch.setenv(FLAG, "0")
    if reason == "text_cap":
        monkeypatch.setattr(nhl_sources, "MAX_PLAYER_BYTES", 40)
    with closing(sqlite3.connect(many)) as db, db:
        if reason == "late_import":
            db.execute("CREATE TABLE import_availability(revision TEXT PRIMARY KEY, imported_at TEXT)")
            db.execute("INSERT INTO import_availability SELECT revision,? FROM observations WHERE rowid=4",
                       ((AT + timedelta(hours=1)).isoformat(),))
        if reason == "future_start":
            db.execute("UPDATE observations SET start=? WHERE rowid=4", (NOW,))
        if reason == "missing_index":
            db.execute("DROP INDEX revision_latest")
    with source_archive.history_snapshot(many) as db:
        w = nhl_sources.Window(many, None, db)
        nhl_window.prime(db, ROSTER, NOW, 0, w, primary=True)
        if reason == "ended":
            db.rollback()
        if reason == "unreadable":
            db.set_authorizer(lambda op, table, col, *_: sqlite3.SQLITE_DENY
                              if op == sqlite3.SQLITE_READ and col == "payload" else sqlite3.SQLITE_OK)
        assert w.single(PID, NOW) is None and not w.dirty and not w.players
    with store.history_batch(reuse_nhl=True) as read:
        read.collect_nhl_splits(many.parent / "splits" / "history.db", NOW)
        read.prime_nhl(many, ROSTER, NOW, 0)
        actual = read(many, "nhl", PID, 40, as_of=NOW)
    assert actual == store.history(many, "nhl", PID, 40, as_of=NOW)
    if reason in ("late_import", "future_start"):
        assert actual[0]["stats"]["shots_on_goal"] == 2


def test_new_wal_correction_cannot_change_an_open_snapshot(many):
    with store.history_batch(reuse_nhl=True) as read:
        read.collect_nhl_splits(many.parent / "splits" / "history.db", NOW)
        read.prime_nhl(many, ROSTER, NOW, 0)
        before = read(many, "nhl", PID, 40, as_of=NOW)
        store.append(many, [game(PID, 0, 10, -1)])
        assert before == read(many, "nhl", PID, 40, as_of=NOW)
    with store.history_batch(reuse_nhl=True) as read:
        read.collect_nhl_splits(many.parent / "splits" / "history.db", NOW)
        read.prime_nhl(many, ROSTER, NOW, 0)
        after = read(many, "nhl", PID, 40, as_of=NOW)
    assert before[0]["stats"]["shots_on_goal"] == 3 and after[0]["stats"]["shots_on_goal"] == 10


@pytest.mark.parametrize("case", ["prices", "different_time", "small"])
def test_only_this_large_member_read_can_use_the_index(many, case):
    with source_archive.history_snapshot(many) as db:
        window = nhl_sources.Window(many, None, db)
        roster = ROSTER[:10] if case == "small" else ROSTER
        stamp = NOW if case != "different_time" else (AT - timedelta(seconds=10)).isoformat()
        nhl_window.prime(db, roster, stamp, 0, window, primary=case != "prices")
        queries = []
        db.set_trace_callback(queries.append)
        assert window.single(PID, NOW) is None
        assert not any("INDEXED BY revision_latest" in q for q in queries)


def test_large_payloads_can_select_an_exact_card_without_keeping_a_partial_cache(tmp_path, monkeypatch):
    path = tmp_path / "nhl" / "history.db"
    monkeypatch.setattr(nhl_sources, "MAX_PLAYER_BYTES", 22_000)
    store.append(path, [game(PID, i) for i in range(110)])
    with source_archive.history_snapshot(path) as db:
        window = nhl_sources.Window(path, None, db)
        nhl_window.prime(db, ROSTER, NOW, 0, window, primary=True)
        actual = window.single(PID, NOW)
        assert not window.players and not window.complete_at and not window.dirty
        assert store._unpack(actual) == store.history(path, "nhl", PID, 40, as_of=NOW)


def test_four_standard_markets_recheck_live_identity_and_split_binding(tmp_path, monkeypatch):
    root = tmp_path / "nhl"
    boxes, extra = details()
    box = next(r for r in boxes if r["player_id"] == PID)
    split = next(r for r in extra if r["player_id"] == PID)
    box["stats"]["plus_minus"] = -2
    split["context"]["base"] = splits.binding(box)
    for path, row in [(root / "history.db", box), (root / "splits" / "history.db", split)]:
        store.append(path, [dict(row, context=dict(row["context"], sequence=i))
                            for i in range(nhl_sources.MAX_REVISIONS + 1)])
    fixture = dict(sport="nhl", id="nhl:nhl:900", source="nhl", observed_at=CHECKED, start=NEXT,
                   status="scheduled", teams=[dict(id=1, aliases=["AAA"]), dict(id=2, aliases=["BBB"])])
    player = dict(sport="nhl", id=PID, name="Skater 4", team_id=1, observed_at=CHECKED, role="D")
    monkeypatch.setattr(mr.discover, "load", lambda *args: ([fixture], [player]))
    rows = []
    for stat in ("first_goal_scorer", "plus_minus", "shots_on_goal", "power_play_points"):
        row = _one(UD, 4, scope="first_period" if stat == "shots_on_goal" else "full_game")
        row["offer"]["stat"] = stat
        rows.append(row)
    rows.append(deepcopy(rows[0]))
    rows[-1]["link"]["player_id"] = "nhl:nhl:5"
    rows.extend(_one(UD, pid, scope="first_period") for pid in range(10, 33))
    # Reproduce a cold primary batch that could not finish, then read singles.
    monkeypatch.setattr(nhl_window, "_read", lambda *a, **kw: {})
    reads = []
    original = nhl_sources.Window._nhl_overflow
    def observed(window, pid, cutoff, known):
        reads.append(window.source)
        return original(window, pid, cutoff, known)
    monkeypatch.setattr(nhl_sources.Window, "_nhl_overflow", observed)

    def run(mode):
        monkeypatch.setenv(FLAG, mode)
        data = deepcopy(rows)
        mr.attach(root, "nhl", data, ASOF, 100_000, 7, nhl_handoff={})
        assert not any("forecast" in r for r in data) and not any("research_log" in r for r in data[4:])
        return data[:5]
    baseline = run("0")
    assert not reads
    assert run("1") == baseline
    assert set(reads) == {root / "history.db", root / "splits" / "history.db"}
    assert [r["research_log"]["games"][0][3] for r in baseline[:4]] == [1, -2, 1, 1]
    broken = dict(split, context=dict(split["context"], base="invalid"))
    store.append(root / "splits" / "history.db", [broken])
    assert [bool(r.get("research_log")) for r in run("1")] == [False, True, False, False, False]
