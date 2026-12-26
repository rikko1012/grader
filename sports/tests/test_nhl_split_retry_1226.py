"""A failed optional page is never permission to switch snapshots or infer a zero."""
import sqlite3
import time

import pytest

from sports.new_sports import member_research as mr, nhl_sources, store
from sports.tests.test_nhl_exact_1226 import details, AT, ASOF, NEXT, UD
from sports.tests.test_nhl_shared_pages_1226 import _one


def source(tmp_path, monkeypatch):
    root = tmp_path / "nhl"
    boxes, detail = details()
    store.append(root / "history.db", boxes)
    store.append(root / "splits" / "history.db", detail)
    event = dict(sport="nhl", id="nhl:nhl:900", source="nhl", observed_at=AT, start=NEXT,
                 status="scheduled", teams=[dict(id=1, aliases=["AAA"]), dict(id=2, aliases=["BBB"])])
    players = [dict(sport="nhl", id="nhl:nhl:4", name="Skater 4", team_id=1,
                    observed_at=AT, role="D")]
    monkeypatch.setattr(mr.discover, "load", lambda *args: ([event], players))
    monkeypatch.setenv("SPORTS_NHL_WINDOW_REUSE", "1")
    return root


@pytest.mark.parametrize("failure", ["busy", "locked", "interrupt", "decode",
                                      "corrupt", "os", "other", "end", "failed"])
def test_recheck_pinned_source_once_and_keep_actual_role_lock(tmp_path, monkeypatch, failure):
    root = source(tmp_path, monkeypatch)
    before = nhl_sources.Window.single
    calls = []
    def glitch(self, player, cutoff):
        if self.source.parent.name != "splits":
            return before(self, player, cutoff)
        calls.append(player)
        if failure == "decode":
            return [("not a row", None, "never a value")]
        if failure == "os":
            raise OSError("not public")
        if failure == "end":
            self.con.rollback()
        if failure == "failed":
            self.con.set_authorizer(lambda *args: sqlite3.SQLITE_DENY if args[0] == sqlite3.SQLITE_READ else sqlite3.SQLITE_OK)
        exc = sqlite3.OperationalError("not public")
        exc.sqlite_errorcode = dict(busy=sqlite3.SQLITE_BUSY, locked=sqlite3.SQLITE_LOCKED,
                                     interrupt=sqlite3.SQLITE_INTERRUPT, corrupt=sqlite3.SQLITE_CORRUPT,
                                     other=sqlite3.SQLITE_ERROR).get(failure, sqlite3.SQLITE_BUSY)
        raise exc
    monkeypatch.setattr(nhl_sources.Window,"single",glitch)
    rows = [_one(UD,4,scope="first_period") for _ in range(3)]
    rows[1]["offer"]["line"] = .5
    rows[2]["offer"]["role"] = "LW"
    n = {}
    mr.attach(root, "nhl", rows, ASOF, 300000, 3, metrics=n)
    assert calls == ["nhl:nhl:4"]
    assert n["split_read_errors"] == 1 and "not public" not in str(n)
    assert n["nhl_split_error_" + ("busy" if failure in ("end","failed") else failure)] == 1
    if failure in ("busy","locked","interrupt","decode"):
        assert n["nhl_split_rechecks"] == n["nhl_split_recovered_reads"] == 1
        for row in rows[:2]:
            assert row["research_log"]["games"][0][3] == 1
            assert not row.get("forecast")
        assert "research_log" not in rows[2]
    else:
        assert all("research_log" not in r for r in rows)
        assert "nhl_split_recovered_reads" not in n


def test_recheck_uses_only_original_wal_and_deadline(tmp_path, monkeypatch):
    root = source(tmp_path,monkeypatch)
    db = root / "splits" / "history.db"
    player = "nhl:nhl:4"
    with store.history_batch(reuse_nhl=True) as read:
        def retry(t=5):
            return read.retry_nhl(db,player,as_of=ASOF,deadline=time.monotonic()+t)
        assert retry() is None
        original = read(db, "nhl", player, 40, as_of=ASOF)
        assert original and retry(-1) is None
        writer = sqlite3.connect(db)
        try:
            with writer:
                writer.execute("DELETE FROM observations WHERE player=?", (player,))
        finally:
            writer.close()
        assert retry() == original
    assert store.history(db, "nhl", player, 40, as_of=ASOF) == []
    with store.history_batch(reuse_cfb=True) as read:
        assert not hasattr(read, "retry_nhl")
