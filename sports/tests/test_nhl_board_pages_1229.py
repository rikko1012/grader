"""Recheck regular NHL player windows against an actual append-only history store."""
from contextlib import closing
from copy import deepcopy
from datetime import timedelta
import sqlite3
import time
from types import SimpleNamespace

import pytest

from sports.new_sports import member_research as mr, nhl_board_pages as pages, store
from sports.tests.test_nhl_primed_first_1228 import ASOF, slate
from sports.tests.test_nhl_window_1213 import AT, NOW, IDS, game


PID, OTHER = IDS[:2]


def later(seconds):
    return (AT + timedelta(seconds=seconds)).isoformat()


@pytest.fixture
def source(tmp_path, monkeypatch):
    for name in ("SPORTS_NHL_WINDOW_REUSE", "SPORTS_NHL_LARGE_SLATE_1217", "SPORTS_NHL_PP_FACTS_1227",
                 "SPORTS_NHL_BOARD_PAGES_1229"):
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


def test_repeated_slate_uses_complete_windows_without_changing_one_offer(tmp_path, monkeypatch):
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
    cold, m = run(True)
    assert cold == baseline
    assert m["nhl_board_boxes_saved"] == 40
    for path in (root, root / "splits"):
        sql(path / "history.db", "CREATE TABLE coverage_test (n)")
    warm, m = run(True)
    assert warm == baseline
    assert m["nhl_board_boxes_hit"] == m["nhl_board_splits_hit"] == 40
    assert not m.get("nhl_board_check_errors")
