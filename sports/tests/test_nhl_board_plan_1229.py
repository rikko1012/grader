"""A warm regular NHL page may avoid a duplicate bulk read on the same current pin."""
from copy import deepcopy
from types import SimpleNamespace
import time

import pytest

from sports.new_sports import member_research as mr, nhl_board_pages as pages, nhl_window, store
from sports.tests.test_nhl_board_pages_1229 import game, later, sql
from sports.tests.test_nhl_primed_first_1228 import ASOF, slate
from sports.tests.test_nhl_window_1213 import NOW


IDS = [f"nhl:nhl:{i+1000}" for i in range(72)]


@pytest.fixture
def source(tmp_path, monkeypatch):
    for flag in ("SPORTS_NHL_WINDOW_REUSE", "SPORTS_NHL_LARGE_SLATE_1217", "SPORTS_NHL_PP_FACTS_1227",
                 "SPORTS_NHL_BOARD_PAGES_1229", "SPORTS_NHL_BOARD_PLAN_1229"):
        monkeypatch.setenv(flag, "1")
    path = tmp_path / "nhl" / "history.db"
    store.append(path, [game(pid, n) for pid in IDS for n in range(5)])
    return path


def run(path, at=NOW, ids=IDS, *, select=None):
    calls, queries, metrics = [], [], {}
    with store.history_batch(reuse_nhl=True) as get:
        bulk = get.prime_nhl
        def trace(db, players, stamp, deadline):
            calls.extend(players)
            return bulk(db, players, stamp, deadline)
        get.prime_nhl = trace
        con = get.rate_snapshot(path)
        con.set_trace_callback(lambda sql: queries.append(sql) if "MAX(rowid)" in sql else None)
        start = time.monotonic()
        reader = pages.Slate(get, at, start+11)
        reader.prime(path, ids, start+2.8)
        hints = reader.primed(path)
        logs = {pid: reader.read(path, pid) for pid in (ids if select is None else select)}
    reader.finish(metrics)
    return logs, calls, queries, hints, metrics


@pytest.mark.parametrize("size", [24, 72, 128])
def test_primary_marks_match_all_untrimmed_rows_including_single_reads(source, monkeypatch, size):
    monkeypatch.setenv("SPORTS_NHL_BOARD_MARKS_1229", "1")
    ids = [f"nhl:nhl:{1000+i}" for i in range(size)]
    extra = "nhl:nhl:9999"
    store.append(source, [game(pid, i, offset=-2) for pid in (ids[0], extra) for i in range(5, 50)])
    store.append(source, [game(pid, 5, value=3, offset=-1) for pid in (ids[0], extra)])
    store.append(source, [game(pid, 50, offset=-3) for pid in (ids[0], extra)])
    with store.history_batch(reuse_nhl=True) as get:
        get.collect_nhl_splits(source.parent / "splits" / "history.db", NOW)
        con = get.rate_snapshot(source)
        exact = {pid: [n, rowid, seen] for pid, n, rowid, seen in con.execute(
            "SELECT player, COUNT(*), MAX(rowid), MAX(observed) FROM observations GROUP BY player")}
        queries = []
        con.set_trace_callback(lambda sql: queries.append(sql) if "MAX(rowid)" in sql else None)
        reader = pages.Slate(get, NOW, time.monotonic()+11, share=True)
        reader.prime(source, ids, time.monotonic()+3)
        for pid in (ids[0], extra):
            rows = reader.read(source, pid)
            assert len(rows) == 40 and rows == store.history(source, "nhl", pid, 40, as_of=NOW)
            assert reader.files[source].slots[pid][1] == exact[pid]
        assert not queries
    reader.finish({})
    store.append(source, [game(ids[0], 0, value=9, offset=1)])
    rows, _, _, _, m = run(source, later(90), ids, select=[ids[0]])
    assert rows[ids[0]] == store.history(source, "nhl", ids[0], 40, as_of=later(90))
    assert rows[ids[0]][0]["stats"]["shots_on_goal"] == 9
    assert m["nhl_board_boxes_changed"] == 1


@pytest.mark.parametrize("cause", ["import", "future", "overflow", "no_handoff", "late"])
def test_unavailable_or_incomplete_reads_cannot_supply_primary_marks(source, monkeypatch, cause):
    monkeypatch.setenv("SPORTS_NHL_BOARD_MARKS_1229", "1")
    pid = IDS[0]
    if cause == "import":
        sql(source, "CREATE TABLE import_availability (revision TEXT PRIMARY KEY, imported_at TEXT)",
            ("INSERT INTO import_availability SELECT revision, ? FROM observations WHERE player=? LIMIT 1",
             (later(90), pid)))
    if cause == "future":
        store.append(source, [game(pid, 1, value=9, offset=2)])
    if cause == "overflow":
        monkeypatch.setattr(nhl_window, "MAX_OBSERVATIONS", 8)
    with store.history_batch(reuse_nhl=True) as get:
        if cause != "no_handoff":
            get.collect_nhl_splits(source.parent / "splits" / "history.db", NOW)
        reader = pages.Slate(get, NOW, time.monotonic()+11, share=True)
        reader.prime(source, IDS, time.monotonic()+(-1 if cause == "late" else 3))
        assert pid not in get.nhl_board_marks.get(source, {})
        assert reader.read(source, pid) == store.history(source, "nhl", pid, 40, as_of=NOW)
        if cause in ("import", "future"):
            assert pid not in reader.files[source].slots


def test_cached_trimmed_frames_require_a_new_index_mark(source, monkeypatch):
    monkeypatch.setenv("SPORTS_NHL_BOARD_MARKS_1229", "1")
    pid = IDS[0]
    store.append(source, [game(pid, i) for i in range(5, 60)])
    with store.history_batch(reuse_nhl=True) as get:
        get.prime_nhl(source, IDS, NOW, time.monotonic()+3)
    with store.history_batch(reuse_nhl=True) as get:
        get.collect_nhl_splits(source.parent / "splits" / "history.db", NOW)
        con = get.rate_snapshot(source)
        queries = []
        con.set_trace_callback(lambda sql: queries.append(sql) if "MAX(rowid)" in sql else None)
        reader = pages.Slate(get, NOW, time.monotonic()+11, share=True)
        reader.prime(source, IDS, time.monotonic()+3)
        assert pid not in get.nhl_board_marks[source]
        assert len(reader.read(source, pid)) == 40 and len(queries) == 1
        assert reader.files[source].slots[pid][1][0] == 60


def test_same_view_and_coverage_churn_do_not_prime_already_verified_players(source):
    baseline, calls, _, _, _ = run(source)
    assert calls == IDS
    for seconds in (10, 20, 30):
        if seconds > 10:
            store.coverage(source, "coverage", later(seconds), seconds)
        got, calls, queries, hints, metrics = run(source, later(seconds))
        assert got == baseline and not calls and hints == set(IDS)
        assert metrics["nhl_board_boxes_prime_skipped"] == metrics["nhl_board_boxes_hit"] == len(IDS)
        assert metrics["nhl_board_boxes_saved"] == 0
        if seconds == 10:
            assert not queries and metrics["nhl_board_boxes_exact"] == len(IDS)
        else:
            # G8b (SPORTS_NHL_RESTART_0101): pure coverage churn (no new observation rows) verifies
            # unchanged skaters via the append-only rowid watermark without per-player GROUP BY scans.
            assert not queries
            assert metrics["nhl_board_boxes_delta_marks"] == len(IDS)
            assert metrics["nhl_board_boxes_exact"] == 0
    # Neither comparing nor serving a page refreshes its original age.
    got, calls, _, _, m = run(source, later(900))
    assert got == baseline and calls == IDS and not m["nhl_board_boxes_hit"]


def test_late_correction_future_revision_and_unvisited_frames(source):
    baseline = run(source)[0]
    store.append(source, [game(IDS[0], 0, value=5), game(IDS[1], 0, value=7, offset=1)])
    # Equal observed clocks still require a new row count/id comparison.
    got, calls, _, _, m = run(source, later(10), select=IDS[:4])
    assert calls[:2] == IDS[:2] and len(calls) == 24
    assert got[IDS[0]][0]["stats"]["shots_on_goal"] == 5
    assert got[IDS[1]] == baseline[IDS[1]]
    assert m["nhl_board_boxes_changed"] == 2
    # Only pages actually used may advance to the new stamp.
    got, _, _, _, m = run(source, later(70))
    assert m["nhl_board_boxes_exact"] == 3
    assert got[IDS[1]][0]["stats"]["shots_on_goal"] == 7
    for pid in IDS[:2]:
        assert got[pid] == store.history(source, "nhl", pid, 40, as_of=later(70))


@pytest.mark.parametrize("cause", ["disabled", "unstamped", "expired", "correction", "damaged"])
def test_original_prime_on_unavailable_or_untrusted_pages(source, monkeypatch, cause):
    baseline = run(source)[0]
    if cause == "disabled":
        monkeypatch.setenv("SPORTS_NHL_BOARD_PLAN_1229", "0")
    elif cause == "unstamped":
        monkeypatch.setattr(pages.nhl_sources, "start", lambda *a, **kw: None)
    elif cause == "correction":
        sql(source, "CREATE TABLE import_availability_corrections (revision TEXT PRIMARY KEY)",
            "INSERT INTO import_availability_corrections SELECT revision FROM observations LIMIT 1")
    elif cause == "damaged":
        source.with_name(pages.NAME).write_bytes(b"truncated")
    got, calls, _, _, m = run(source, later(901 if cause == "expired" else 5))
    assert calls == IDS and got == baseline and "nhl_board_boxes_prime_skipped" not in m


def test_interrupted_check_preserves_original_deadline_and_cleans_progress_handler(source, monkeypatch):
    baseline = run(source)[0]
    store.coverage(source, "other", later(1), 1)
    # Add one unrelated skater row so plan() executes its delta SQL check and hits the progress handler.
    store.append(source, [game("nhl:nhl:99999", 0)])
    wall = [0.]
    monkeypatch.setattr(pages, "time", SimpleNamespace(monotonic=lambda: wall[0]))
    with store.history_batch(reuse_nhl=True) as get:
        con = get.rate_snapshot(source)
        def slow(sql):
            if "GROUP BY player" in sql or "WHERE rowid >" in sql:
                wall[0] = .2
        con.set_trace_callback(slow)
        calls = []
        get.prime_nhl = lambda path, ids, at, deadline: calls.append((path, ids, at, deadline))
        reader = pages.Slate(get, later(2), 11)
        reader.prime(source, IDS, 2.8)
        assert calls == [(source, IDS, later(2), 2.8)]
        assert not reader.primed(source) and not reader.files[source].source.marks
        assert wall[0] == .2 and reader.left == pages.CHECK_SECONDS - .2
        assert con.execute("SELECT SUM(rowid) FROM observations").fetchone()[0] > 0
        assert reader.read(source, IDS[0]) == baseline[IDS[0]]


def handoff(path, at):
    transfers = {}
    with store.history_batch(reuse_nhl=True) as get:
        reader = pages.Slate(get, at, time.monotonic()+11, share=True)
        reader.prime(path, IDS, time.monotonic()+2.8)
        for pid in IDS:
            rows = reader.read(path, pid)
            rows[0]["stats"]["shots_on_goal"] = -99
        get.bind_nhl(transfers, at, False)
        reader.handoff(transfers)
    reader.finish({})
    return transfers


@pytest.mark.parametrize("change", ["same", "correction", "time", "import"])
def test_existing_handoff_is_preserved_including_imports_and_second_pin(source, change):
    sql(source, "CREATE TABLE import_availability (revision TEXT PRIMARY KEY, imported_at TEXT)",
        ("INSERT INTO import_availability SELECT revision, ? FROM observations WHERE player=?", (NOW, IDS[0])))
    baseline = run(source)[0]
    assert baseline[IDS[0]][0]["imported_at"] == NOW
    assert baseline[IDS[0]][0]["source_known_at"] != NOW
    transfers = handoff(source, later(2))
    assert set(transfers) == {source}
    assert set(transfers[source][2]) == set(IDS)
    for pid, packed in transfers[source][2].items():
        assert store._unpack(packed) == baseline[pid]
    if change == "correction":
        store.append(source, [game(IDS[0], 0, value=9)])
    if change == "import":
        sql(source, ("UPDATE import_availability SET imported_at=?", (later(90),)))
    at = later(3 if change == "time" else 2)
    metrics = {}
    with store.history_batch(reuse_nhl=True) as read:
        read.bind_nhl(transfers, at, True, metrics)
        actual = read(source, "nhl", IDS[0], 40, as_of=at)
    assert not transfers
    assert actual == store.history(source, "nhl", IDS[0], 40, as_of=at)
    assert metrics == ({"nhl_reused_box": 1} if change == "same" else {})


def test_partial_prime_keeps_capacity_and_batch_order(source, monkeypatch):
    baseline = run(source, ids=IDS[:32])[0]
    calls = []
    ordinary = nhl_window._read
    def trace(con, ids, *args, **kwargs):
        calls.extend(ids)
        return ordinary(con, ids, *args, **kwargs)
    monkeypatch.setattr(nhl_window, "_read", trace)
    store.coverage(source, "coverage", later(1), 1)
    transfers = handoff(source, later(3))
    assert calls == IDS[32:]
    primary = transfers[source][2]
    assert set(primary) == set(IDS)
    assert all(store._unpack(primary[pid]) == baseline[pid] for pid in IDS[:32])
    # A full price relay must never grow into a second batch.
    monkeypatch.setattr(nhl_window, "MAX_PLAYERS", 40)
    transfers = handoff(source, later(4))
    assert len(transfers[source][2]) <= 40
    monkeypatch.setattr(nhl_window, "MAX_TEXT", 1)
    _, calls, _, _, _ = run(source, later(5))
    assert not calls and not handoff(source, later(6))


def test_warm_prefix_does_not_expand_the_prefetch_roster(source, monkeypatch):
    run(source, ids=IDS[:24])
    monkeypatch.setattr(pages.nhl_sources, "NHL_SLATE", 50)
    _, calls, _, hints, _ = run(source, later(3), select=[])
    assert calls == IDS[24:50] and hints == set(IDS[:50])


def test_empty_split_prime_keeps_the_single_read_reserve(source, monkeypatch):
    path = source.parent / "splits" / "history.db"
    store.append(path, [game(pid, 0) for pid in IDS])
    run(path, ids=IDS[:24])
    def interrupted(con, players, cutoff, deadline, window, primary):
        assert primary
        window.priority = frozenset(players)
        return {}
    monkeypatch.setattr(nhl_window, "prime", interrupted)
    transfers = {}
    with store.history_batch(reuse_nhl=True) as get:
        get.collect_nhl_splits(path, NOW)
        reader = pages.Slate(get, NOW, time.monotonic()+11, share=True)
        reader.prime(path, IDS, time.monotonic()+2.8)
        for pid in IDS:
            assert reader.read(path, pid)
        get.bind_nhl(transfers, NOW, False)
        reader.handoff(transfers)
        assert not reader.files[path].shared
        assert set(transfers[path][2]) == set(IDS[24:])


@pytest.mark.parametrize("extra", [-10, 30])
def test_mixed_slate_skips_duplicate_payloads_and_preserves_quotes(tmp_path, monkeypatch, extra):
    root, rows, boxes, detail = slate(tmp_path, monkeypatch)
    for directory, source in ((root, boxes), (root / "splits", detail)):
        store.append(directory / "history.db", [r[0] for r in source.values()])
    board = [dict(deepcopy(r), offer=dict(r["offer"], offer_id=f"{i}_{r['offer']['offer_id']}"))
             for i in range(7) for r in rows[:120]] + rows[120:]
    def build():
        result, metrics = deepcopy(board), {}
        n = mr.attach(root, "nhl", result, ASOF, 8_000_000, 30, metrics=metrics,
                      form_deadline=time.monotonic()+extra, nhl_handoff={})
        if extra < 0:
            # A spent extension must not disable the regular pass's own
            # resident pages, nor grant extra time or an extra turn.
            assert metrics["nhl_wait_limit_ms"] == 11_000
            assert "nhl_finish_limit_ms" not in metrics and "history_wait_rechecked" not in metrics
        assert n == 840 and result[840:] == board[840:]
        assert [r["offer"] for r in result] == [r["offer"] for r in board]
        return result, metrics
    baseline = build()[0]
    # Simulate repeated coverage updates on both source files.
    for directory in (root, root / "splits"):
        store.coverage(directory / "history.db", "coverage", ASOF, 1)
    payloads = []
    ordinary = nhl_window._read
    def trace(con, ids, *args, **kwargs):
        payloads.extend(ids)
        return ordinary(con, ids, *args, **kwargs)
    monkeypatch.setattr(nhl_window, "_read", trace)
    for i in (1, 2):
        after, m = build()
        assert after == baseline and not payloads
        assert m["nhl_board_boxes_prime_skipped"] == m["nhl_board_splits_prime_skipped"] == 40
        for directory in (root, root / "splits"):
            store.coverage(directory / "history.db", "coverage", ASOF, i)
    monkeypatch.setenv("SPORTS_NHL_BOARD_PLAN_1229", "0")
    assert build()[0] == baseline and len(payloads) == 80
