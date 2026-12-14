"""Prove the 60-80% window preserves every historical value and admits new alternates."""
import sqlite3
from contextlib import closing

import pytest

from sports import expansion_board as board, expansion_archive as xa
from sports.tests.test_sg_stability_1120 import row, _all_revisions, NOW

OLD = "2026-11-16T09:00:00Z"


def current(directory):
    board.ensure_quote_history(directory, "soccer")
    changes = [row("moving", line=1.5, now=OLD), row("moving", line=2.5, now=OLD),
               row("still-offered", now=OLD), row("starts-soon", now=OLD)]
    board.record_quote_history(directory, changes, OLD, now=OLD)
    return [changes[1], changes[2], dict(row("new"),variant="demon")]


def full(d):
    db = d/"quotes.db"
    hot = _all_revisions(db)
    with closing(sqlite3.connect(db)) as con:
        back = list(xa.read(con, d/"archive"/"quotes","revisions"))
        assert xa.verify(con, d/"archive"/"quotes")["bad"] == []
    return sorted(hot+[tuple(r[k] for k in ("id","platform","offer_id","revision","observed_at","payload")) for r in back])


def test_pressure_retains_all_rows_and_future_starts(tmp_path,monkeypatch):
    batch = current(tmp_path)
    original = full(tmp_path)
    assert len(original)==4
    cap = board.QUOTES_CAP_MB*1048576
    monkeypatch.setattr(xa,"live_bytes",lambda db: int(.65*cap))
    status = board.record_quote_history(tmp_path,batch,NOW,now=NOW)
    assert status["archive"]["cold_h"]==24
    assert status["archive"]["rows"]==1
    assert status["written"]==1 and not status.get("alt_skipped")
    assert {r[2] for r in _all_revisions(tmp_path/"quotes.db")}=={"new","moving","starts-soon","still-offered"}
    assert len(full(tmp_path))==5 and full(tmp_path)[:4]==original
    assert board.record_quote_history(tmp_path,batch,NOW,now=NOW)["written"]==0


@pytest.mark.parametrize("ratio",[.81,1.01])
def test_busy_store_rechecks_before_skipping(tmp_path,monkeypatch,ratio):
    batch = current(tmp_path)
    original = full(tmp_path)
    def preflight(db):
        n = len([r for r in _all_revisions(db) if r[2]=="moving"])
        return int((ratio if n==2 else .7)*board.QUOTES_CAP_MB*1048576)
    monkeypatch.setattr(xa,"live_bytes",preflight)
    status = board.record_quote_history(tmp_path,batch,NOW,now=NOW)
    assert status["state"]=="ok" and status["written"]==1 and not status.get("alt_skipped")
    assert full(tmp_path)[:4]==original
    assert len(full(tmp_path))==5


def test_archive_failure_never_discards_or_lies_about_room(tmp_path,monkeypatch):
    batch = current(tmp_path)
    original = full(tmp_path)
    monkeypatch.setattr(xa,"live_bytes",lambda db:int(.82*board.QUOTES_CAP_MB*1048576))
    def failed(*args,**kwargs):
        raise OSError("low storage")
    monkeypatch.setattr(xa,"archive_part",failed)
    status = board.record_quote_history(tmp_path,batch,NOW,now=NOW)
    assert status["alt_skipped"]==1 and not status["written"]
    assert "low storage" in status["archive"]["error"]
    assert full(tmp_path)==original


def test_rolled_back_writes_are_not_successes(tmp_path):
    batch = current(tmp_path)
    original = full(tmp_path)
    with closing(sqlite3.connect(tmp_path/"quotes.db")) as con,con:
        con.execute("CREATE TRIGGER crash BEFORE INSERT ON revisions WHEN NEW.offer_id='bad' "
                    "BEGIN SELECT RAISE(ABORT,'reject'); END")
    status = board.record_quote_history(tmp_path,batch+[dict(row("bad"),offer_id="bad")],NOW,now=NOW)
    assert status["state"]=="error" and status["written"]==0
    assert full(tmp_path)==original
