"""repair-1222 (the unreviewed 5ee1e7210 push): the sports-books parts that were put back, pinned.
- Hard Rock: only SPORTS_HARDROCK=1 turns the book on (6336afe3a, HARDROCK_COLLECTOR.md "Rollback: SPORTS_HARDROCK=0").
- NBA/NFL price hand-off: the four reviewed books only (no Unibet AU written into prices.json).
- ledger.db / book_heads.db: set-up runs once per process, AND again for a file that was deleted and re-created empty.
- expansion quote history: one indexed lookup per current row, never a scan of the whole revisions table."""
import inspect
import sqlite3

from sports import books, config, expansion_board
from sports.books import heads, ledger, live_prices


def test_hardrock_is_on_only_with_its_own_switch():
    assert books.hardrock_on({"SPORTS_HARDROCK": "1"}) is True
    assert books.hardrock_on({"SPORTS_HARDROCK": "1", "SPORTS_HARDROCK_RELAY": "1"}) is True
    assert books.hardrock_on({"SPORTS_HARDROCK_RELAY": "1"}) is False                  # the relay flag alone never turns it on
    assert books.hardrock_on({"SPORTS_HARDROCK": "0", "SPORTS_HARDROCK_RELAY": "1"}) is False   # the documented rollback works
    assert books.hardrock_on({}) is False


def test_price_handoff_books_are_the_reviewed_four():
    assert live_prices.BOOKS == ("fanduel", "betrivers", "bovada", "hardrockbet")


def _empty_again(path):
    for extra in ("", "-wal", "-shm"):
        p = path.with_name(path.name + extra)
        if p.exists():
            p.unlink()
    path.write_bytes(b"")                                # re-created empty by something else, before any table exists
    assert path.stat().st_size == 0


def test_ledger_recreated_empty_still_gets_its_tables(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    con = ledger.connect()
    con.execute("INSERT INTO log(source, at, month, cost, outcome, detail) VALUES ('x', 1.0, '2026-12', 0, 'sent', 'a')")
    con.close()
    path = ledger._path()
    assert str(path) in ledger._INIT_PATHS                # this process has already set the file up once
    _empty_again(path)
    con = ledger.connect()
    try:
        names = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"log", "state"} <= names
        assert con.execute("SELECT COUNT(*) FROM log").fetchone()[0] == 0
        assert con.execute("SELECT COUNT(*) FROM state").fetchone()[0] == 0
    finally:
        con.close()
    assert ledger.last_sent("x", ["a"]) == {"a": None}    # a real caller no longer raises "no such table"


def test_ledger_missing_file_and_second_connect(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    ledger.connect().close()
    con = ledger.connect()                                # second open in the same process: tables are there
    try:
        assert con.execute("SELECT COUNT(*) FROM log").fetchone()[0] == 0
    finally:
        con.close()


def test_heads_cache_recreated_empty_still_gets_its_table(tmp_path):
    path = tmp_path / heads.FILE
    side = heads._open(path)
    side.execute("INSERT INTO heads(event_id, platform, built, body) VALUES ('e', 'p', 1.0, ?)", (b"x",))
    side.commit()
    side.close()
    assert str(path) in heads._HEADS_INIT
    _empty_again(path)
    side = heads._open(path)
    try:
        assert side.execute("SELECT COUNT(*) FROM heads").fetchone()[0] == 0
    finally:
        side.close()
    assert isinstance(side, sqlite3.Connection)


def test_quote_history_looks_up_each_current_row_by_index():
    src = inspect.getsource(expansion_board.record_quote_history)
    assert "WHERE platform=? AND offer_id=? ORDER BY id DESC LIMIT 1" in src
    assert "GROUP BY platform, offer_id" not in src          # the whole-table read of 5ee1e7210 (0.1 s -> 1.2 s at 300 MB)

