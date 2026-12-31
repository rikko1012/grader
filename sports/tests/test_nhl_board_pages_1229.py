"""Recheck regular NHL player windows against an actual append-only history store."""
from contextlib import closing
from copy import deepcopy
from datetime import timedelta
import sqlite3
import time
from types import SimpleNamespace

import pytest

from sports.new_sports import member_research as mr, nhl_board_pages as pages, store
from sports.tests.test_nhl_pp_pin_1228 import commit_during_pin
from sports.tests.test_nhl_primed_first_1228 import ASOF, slate
from sports.tests.test_nhl_window_1213 import AT, NOW, IDS, game


PID, OTHER = IDS[:2]


def later(seconds):
    return (AT + timedelta(seconds=seconds)).isoformat()


@pytest.fixture
def source(tmp_path, monkeypatch):
    for name in ("SPORTS_NHL_WINDOW_REUSE", "SPORTS_NHL_LARGE_SLATE_1217", "SPORTS_NHL_PP_FACTS_1227",
                 "SPORTS_NHL_BOARD_PAGES_1229", "SPORTS_NHL_PP_PIN_1228"):
        monkeypatch.setenv(name, "1")
    path = tmp_path / "nhl" / "history.db"
    store.append(path, [game(pid, i) for pid in (PID, OTHER) for i in range(43)])
    return path


def read(path, at=NOW, ids=(PID,), budget=10):
    metrics = {}
    with store.history_batch(reuse_nhl=True) as get:
        reader = pages.Slate(get, at, time.monotonic() + budget)
        result = {p: reader.read(path, p) for p in ids}
    reader.finish(metrics)
    for p in ids:
        assert result[p] == store.history(path, "nhl", p, 40, as_of=at)
    return result, metrics


def sql(path, *statements):
    with closing(sqlite3.connect(path)) as con, con:
        for statement in statements:
            con.execute(*statement) if isinstance(statement, tuple) else con.execute(statement)


def test_other_players_and_coverage_do_not_erase_completed_players(source):
    data, m = read(source, ids=(PID, OTHER))
    assert len(data[PID]) == 40
    assert m["nhl_board_boxes_saved"] == 2
    data[PID][0]["stats"].clear()
    sql(source, "CREATE TABLE coverage_test (x)", "INSERT INTO coverage_test VALUES (42)")
    store.append(source, [game(OTHER, 0, value=4, offset=0)])
    players, m = read(source, later(30), ids=(OTHER, PID))
    assert m["nhl_board_boxes_hit"] == m["nhl_board_boxes_changed"] == 1
    assert any(g["stats"]["shots_on_goal"] == 4 for g in players[OTHER])
    assert read(source, later(40), (OTHER, PID))[1]["nhl_board_boxes_hit"] == 2
    # Even the exact same observed timestamp cannot hide a late correction.
    store.append(source, [game(PID, 1, value=3, offset=-1)])
    assert read(source, later(45))[1]["nhl_board_boxes_changed"] == 1


def test_unchanged_snapshot_avoids_mark_reads_but_never_restamps_an_unseen_player(source, monkeypatch):
    read(source, ids=(PID, OTHER))
    seen = []
    original = pages.nhl_pp_keep.Source.mark

    def trace(self, pid):
        seen.append(pid)
        return original(self, pid)

    monkeypatch.setattr(pages.nhl_pp_keep.Source, "mark", trace)
    assert read(source, later(10), (PID, OTHER))[1]["nhl_board_boxes_hit"] == 2
    assert not seen
    # Verify only PID against the changed DB. The untouched frame still
    # belongs to the previous file, including after the next cache write.
    store.append(source, [game(OTHER, 0, value=8, offset=-1)])
    assert read(source, later(20))[1]["nhl_board_boxes_hit"] == 1
    assert seen == [PID]
    seen.clear()
    players, m = read(source, later(30), (PID, OTHER))
    assert seen and set(seen) == {OTHER}
    assert m["nhl_board_boxes_changed"] == m["nhl_board_boxes_hit"] == 1
    assert any(g["stats"]["shots_on_goal"] == 8 for g in players[OTHER])
    seen.clear()
    assert read(source, later(40), (PID, OTHER))[1]["nhl_board_boxes_hit"] == 2
    assert not seen
    # Checking the newer DB did not renew the earlier player's receipt.
    assert read(source, later(900), (PID, OTHER))[1]["nhl_board_boxes_hit"] == 1


@pytest.mark.parametrize("coverage_write", [False, True])
def test_slow_new_player_marks_leave_room_for_a_resident_tail(source, monkeypatch, coverage_write):
    new = IDS[2:18]
    store.append(source, [game(p, 0) for p in new])
    read(source)
    if coverage_write:
        store.coverage(source, "other", NOW, 1)
    elapsed = [0.]
    monkeypatch.setattr(pages, "time", SimpleNamespace(monotonic=lambda: elapsed[0]))
    original = pages.nhl_pp_keep.Source.mark

    def slow(self, pid):
        if pid in new:
            elapsed[0] += .1
        return original(self, pid)

    monkeypatch.setattr(pages.nhl_pp_keep.Source, "mark", slow)
    _, m = read(source, later(15), (*new, PID))
    assert m["nhl_board_boxes_hit"] == 1
    assert 0 < m["nhl_board_boxes_saved"] < len(new)
    assert m["nhl_board_check_ms"] <= 1250
    assert not m.get("nhl_board_check_errors")


def test_interrupted_mark_does_not_publish_a_receipt(source, monkeypatch):
    original = pages.nhl_pp_keep.Source.mark

    def interrupt(self, pid):
        mark = original(self, pid)
        self.con.rollback()
        return mark

    with monkeypatch.context() as mp:
        mp.setattr(pages.nhl_pp_keep.Source, "mark", interrupt)
        assert read(source)[1]["nhl_board_boxes_saved"] == 0
    assert not source.with_name(pages.NAME).exists()
    assert read(source, later(2))[1]["nhl_board_boxes_hit"] == 0


def test_first_read_after_a_rule_change_rebuilds_without_a_check_error(source, monkeypatch):
    with monkeypatch.context() as mp:
        mp.setattr(pages, "VERSION", "previous-rules")
        old, counts = read(source)
        assert counts["nhl_board_boxes_saved"] == 1
    rebuilt, cold = read(source, later(1))
    fresh, warm = read(source, later(2))
    assert rebuilt == fresh == old
    assert cold["nhl_board_boxes_hit"] == 0 and cold["nhl_board_boxes_saved"] == 1
    assert not cold.get("nhl_board_check_errors") and not cold.get("nhl_board_mark_timeouts")
    assert warm["nhl_board_boxes_hit"] == 1


@pytest.mark.parametrize("stage", ["mark", "start", "import", "unrelated"])
def test_expired_optional_proof_stops_before_another_seek(tmp_path, monkeypatch, stage):
    path = tmp_path / "nhl" / "history.db"
    store.append(path, [game(PID, i) for i in range(2)])
    sql(path, "CREATE TABLE import_availability(revision TEXT PRIMARY KEY, imported_at TEXT NOT NULL)")
    # An unpinned file needs a separate mark, latest start and availability check.
    # With just two observations none need reach SQLite's 512-instruction poll.
    monkeypatch.setattr(pages.nhl_sources, "start", lambda *a, **kw: None)
    elapsed = [0.]
    monkeypatch.setattr(pages, "time", SimpleNamespace(monotonic=lambda: elapsed[0]))
    statements = []

    def tick(query):
        if "COUNT(*),MAX(rowid),MAX(observed)" in query:
            statements.append("mark")
        elif query.startswith("SELECT MAX(start) FROM observations INDEXED"):
            statements.append("start")
        elif query.startswith("SELECT 1 FROM observations o INDEXED"):
            statements.append("import")
        if statements and statements[-1] == stage:
            elapsed[0] = 1.256

    if stage == "unrelated":
        def failed(*args):
            raise TimeoutError("unrelated failure")
        monkeypatch.setattr(pages.nhl_pp_keep.Source, "mark", failed)

    with store.history_batch(reuse_nhl=True) as get:
        reader = pages.Slate(get, NOW, 17)
        con = get.rate_snapshot(path)
        con.set_trace_callback(tick)
        games = reader.read(path, PID)
        con.set_trace_callback(None)
        assert con.execute("SELECT SUM(rowid) FROM observations").fetchone()[0] > 0
    metrics = {}
    reader.finish(metrics)
    assert games == store.history(path, "nhl", PID, 40, as_of=NOW) and len(games) == 2
    assert not path.with_name(pages.NAME).exists()
    assert metrics["nhl_board_boxes_saved"] == 0 and metrics["nhl_board_check_errors"] == 1
    if stage == "unrelated":
        assert metrics["nhl_board_check_timeout"] == 1
        assert "unrelated failure" not in str(metrics)
    sequence = ["mark", "start", "import"]
    assert statements == ([] if stage == "unrelated" else sequence[:sequence.index(stage) + 1])
    assert metrics.get("nhl_board_mark_timeouts", 0) == int(stage != "unrelated")


@pytest.mark.parametrize("resident", [False, True])
def test_slow_mark_is_interrupted_and_normal_reader_is_restored(source, monkeypatch, resident):
    store.append(source, [game(PID, i) for i in range(43, 180)])
    if resident:
        read(source)
        store.coverage(source, "other", NOW, 1)
    elapsed = [0.]
    monkeypatch.setattr(pages, "time", SimpleNamespace(monotonic=lambda: elapsed[0]))

    def expired(sql):
        if "COUNT(*),MAX(rowid),MAX(observed)" in sql:
            elapsed[0] = .6

    with store.history_batch(reuse_nhl=True) as get:
        reader = pages.Slate(get, NOW, .5)
        con = get.rate_snapshot(source)
        con.set_trace_callback(expired)
        games = reader.read(source, PID)
        cache = reader.files[source]
        assert elapsed[0] == .6 and PID not in cache.source.marks
        assert cache.hit == cache.saved == 0
        # A leaked SQLite progress handler would abort the next ordinary query.
        assert con.execute("SELECT SUM(rowid) FROM observations").fetchone()[0] > 0
    assert games == store.history(source, "nhl", PID, 40, as_of=NOW)
    metrics = {}
    reader.finish(metrics)
    assert metrics["nhl_board_mark_timeouts"] == metrics["nhl_board_check_errors"] == 1


@pytest.mark.parametrize("seconds,expected", [(-1, 0), (1, 1), (899, 1), (900, 0)])
def test_no_renewal_on_read_or_earlier_queries(source, seconds, expected):
    read(source)
    read(source, later(15))
    assert read(source, later(seconds))[1]["nhl_board_boxes_hit"] == expected


def test_not_yet_eligible_rows_prevent_reuse(source):
    store.append(source, [game(PID, 1, value=3, offset=1)])
    assert read(source)[1]["nhl_board_boxes_saved"] == 0
    games, m = read(source, later(65))
    assert m["nhl_board_boxes_saved"] == 1 and not m["nhl_board_boxes_hit"]
    assert any(g["stats"]["shots_on_goal"] == 3 for g in games[PID])


def test_import_and_shifted_clock(source):
    sql(source, "CREATE TABLE import_availability (revision TEXT PRIMARY KEY, imported_at TEXT)",
        ("INSERT INTO import_availability SELECT revision, ? FROM observations WHERE player=?", (later(300), PID)))
    assert read(source)[1]["nhl_board_boxes_saved"] == 0
    assert read(source, later(301))[1]["nhl_board_boxes_saved"] == 1
    sql(source, "CREATE TABLE import_availability_corrections (revision TEXT PRIMARY KEY)",
        "INSERT INTO import_availability_corrections SELECT revision FROM import_availability",
        ("UPDATE import_availability SET imported_at=?", (later(800),)))
    assert not read(source, later(302))[0][PID]


def test_repeated_writes_during_pin_check_the_original_wal_and_catch_corrections(source, monkeypatch):
    changes = iter((lambda: store.coverage(source, "other", NOW, 1),
                    lambda: store.coverage(source, "other", NOW, 2),
                    lambda: store.append(source, [game(PID, 1, value=9, offset=-1)])))
    missed = commit_during_pin(monkeypatch, source, lambda: next(changes)())
    players, m = read(source)
    assert m["nhl_board_boxes_unstamped"] == m["nhl_board_boxes_saved"] == 1
    with store.history_batch(reuse_nhl=True) as get:
        # The real board primes before constructing the optional cache.
        get.prime_nhl(source, IDS, later(10), time.monotonic()+5)
        con = get.rate_snapshot(source)
        assert get.nhl_fact_source(source, later(10)) is None
        reader = pages.Slate(get, later(10), time.monotonic()+5)
        assert reader.read(source, PID) == players[PID]
        cache = reader.files[source]
        assert cache.source.con is con and cache.source.stamp is None
        assert cache.hit == 1 and cache.exact == 0 and PID in cache.source.marks
        con.rollback()
        assert get.nhl_board_pin(source) is None
        assert reader.read(source, PID) == players[PID] and cache.hit == 1
    changed, m = read(source, later(20))
    assert missed == [source]*3
    assert m["nhl_board_boxes_changed"] == 1 and not m["nhl_board_boxes_hit"]
    assert any(g["stats"]["shots_on_goal"] == 9 for g in changed[PID])


def test_missing_physical_stamp_is_never_an_exact_match(source, monkeypatch):
    monkeypatch.setattr(pages.nhl_sources, "start", lambda *a, **kw: None)
    assert read(source)[1]["nhl_board_boxes_saved"] == 1
    _, m = read(source, later(1))
    assert m["nhl_board_boxes_unstamped"] == m["nhl_board_boxes_hit"] == 1
    assert not m["nhl_board_boxes_exact"]
    store.append(source, [game(PID, 2, value=6, offset=-1)])
    assert read(source, later(2))[1]["nhl_board_boxes_changed"] == 1


@pytest.mark.parametrize("unstamped", [False, True])
def test_off_window_import_clocks_are_still_proved_for_overflow(source, monkeypatch, unstamped):
    # 301 observations for 43 games. The dormant revision is not even
    # present in the displayed top 40. It still blocks a completion proof.
    store.append(source, [game(PID, i, value=v) for v in range(2, 8) for i in range(43)])
    sql(source, "CREATE TABLE import_availability (revision TEXT PRIMARY KEY, imported_at TEXT)",
        ("INSERT INTO import_availability SELECT revision, ? FROM observations WHERE player=? AND event=? "
         "ORDER BY rowid LIMIT 1", (later(50), PID, game(PID, 42)["event_id"])))
    if unstamped:
        commit_during_pin(monkeypatch, source, lambda: store.coverage(source, "other", NOW, 1))
    assert not read(source)[1]["nhl_board_boxes_saved"]
    assert read(source, later(51))[1]["nhl_board_boxes_saved"] == 1
    _, m = read(source, later(52))
    assert m["nhl_board_boxes_hit"] == 1 and m["nhl_board_boxes_exact"] == int(not unstamped)
    sql(source, "CREATE TABLE import_availability_corrections (revision TEXT PRIMARY KEY)",
        "INSERT INTO import_availability_corrections SELECT revision FROM import_availability",
        ("UPDATE import_availability SET imported_at=?", (later(100),)))
    _, m = read(source, later(53))
    assert m["nhl_board_boxes_hit"] == m["nhl_board_boxes_saved"] == 0


@pytest.mark.parametrize("failure", ["replace", "segmented", "pin_disabled", "reuse_disabled"])
def test_unstable_file_still_requires_the_same_database_and_enabled_wal(source, monkeypatch, failure):
    read(source)
    if failure == "replace":
        new = source.with_name("replacement.db")
        store.append(new, [game(PID, i, value=8) for i in range(43)])
        commit_during_pin(monkeypatch, source, lambda: new.replace(source))
    elif failure == "segmented":
        monkeypatch.setattr(store.source_archive, "FORCE_COPY", True)
    elif failure == "pin_disabled":
        monkeypatch.setenv("SPORTS_NHL_PP_PIN_1228", "0")
        commit_during_pin(monkeypatch, source, lambda: store.coverage(source, "other", NOW, 1))
    else:
        monkeypatch.setenv("SPORTS_NHL_WINDOW_REUSE", "0")
    _, m = read(source, later(10))
    assert m["nhl_board_boxes_no_pin"] == 1 and "nhl_board_boxes_hit" not in m


def test_archiving_a_skater_disables_board_frames_and_reads_the_union(source):
    original, m = read(source)
    assert m["nhl_board_boxes_saved"] == 1 and read(source, later(1))[1]["nhl_board_boxes_hit"] == 1
    moved = store.source_archive.rotate(source.parent, "history", now=AT + timedelta(days=600), max_rows=40)
    assert moved["status"] == "archived"
    with closing(sqlite3.connect(source)) as con:
        assert con.execute("SELECT COUNT(*) FROM observations WHERE player=?", (PID,)).fetchone()[0] < 40
    after, m = read(source, later(2))
    assert after == original and m["nhl_board_boxes_no_pin"] == 1
    assert "nhl_board_boxes_hit" not in m
    store.append(source, [game(PID, 0, value=9, offset=1)])
    corrected, m = read(source, later(90))
    assert corrected[PID][0]["stats"]["shots_on_goal"] == 9
    assert len(corrected[PID]) == 40 and m["nhl_board_boxes_no_pin"] == 1


def test_unavailable_writer_or_interrupted_reader(source, monkeypatch):
    with monkeypatch.context() as mp:
        mp.setattr(pages.shutil, "disk_usage", lambda *_: SimpleNamespace(free=10))
        read(source)
        assert not source.with_name(pages.NAME).exists()
    assert "nhl_board_boxes_hit" not in read(source, budget=-1)[1]
    read(source)
    with store.history_batch(reuse_nhl=True) as get:
        reader = pages.Slate(get, NOW, time.monotonic()+10)
        first = reader.read(source, PID)
        assert reader.files[source].hit == 1
        reader.files[source].source.con.rollback()
        assert reader.read(source, PID) == first
        assert reader.files[source].hit == 1


@pytest.mark.parametrize("damage", ["partial", "checksum", "replace", "oversize"])
def test_cache_or_file_replacement_never_reuses_bad_answers(source, damage):
    read(source)
    cache = source.with_name(pages.NAME)
    if damage == "replace":
        new = source.with_name("other.db")
        store.append(new, [game(pid, i, value=5) for pid in (PID, OTHER) for i in range(43)])
        new.replace(source)
    elif damage == "oversize":
        cache.write_bytes(b"0" * (pages.LIMIT+1))
    elif damage == "checksum":
        cache.write_bytes(b"0" * 32 + cache.read_bytes()[32:])
    else:
        cache.write_bytes(cache.read_bytes()[:80])
    assert not read(source)[1]["nhl_board_boxes_hit"]


@pytest.mark.parametrize("during_open", [None, "boxes", "splits"])
def test_repeated_slate_uses_complete_windows_without_changing_one_offer(tmp_path, monkeypatch, during_open):
    root, rows, boxes, splits = slate(tmp_path, monkeypatch)
    store.append(root / "history.db", [r[0] for r in boxes.values()])
    store.append(root / "splits" / "history.db", [r[0] for r in splits.values()])
    # Repeated markets across the same skaters, plus 280 protected forecasts.
    fresh = [dict(deepcopy(r), offer=dict(r["offer"], offer_id=f"{n}_{r['offer']['offer_id']}"))
             for n in range(7) for r in rows[:120]] + rows[120:]

    def run(active):
        monkeypatch.setenv("SPORTS_NHL_BOARD_PAGES_1229", str(int(active)))
        board, metrics = deepcopy(fresh), {}
        count = mr.attach(root, "nhl", board, ASOF, 8_000_000, 30, metrics=metrics,
                          form_deadline=time.monotonic()+30)
        assert count == 840
        assert board[840:] == fresh[840:]
        assert [r["offer"] for r in board] == [r["offer"] for r in fresh]
        return board, metrics

    baseline, m = run(False)
    assert "nhl_board_check_ms" not in m
    if during_open:
        path = (root / "splits" if during_open == "splits" else root) / "history.db"
        missed = commit_during_pin(monkeypatch, path, lambda: store.coverage(path, "other", ASOF, 1))
    cold, m = run(True)
    assert cold == baseline
    assert m["nhl_board_boxes_saved"] == 40
    for folder in (root, root / "splits"):
        sql(folder / "history.db", "CREATE TABLE coverage_test (n)")
    warm, m = run(True)
    assert warm == baseline
    assert m["nhl_board_boxes_hit"] == m["nhl_board_splits_hit"] == 40
    if during_open:
        assert missed == [path, path]
        assert m[f"nhl_board_{during_open}_unstamped"] == 1
        assert m[f"nhl_board_{during_open}_exact"] == 0
    assert not m.get("nhl_board_check_errors")
