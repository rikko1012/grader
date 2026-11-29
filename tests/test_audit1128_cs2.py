"""Audit 2026-11-28 (CS2 correctness): one reproducer per confirmed defect - each fails on origin/main ef3b2cd2."""
import json
from datetime import datetime, timedelta, timezone

import pytest


class _Stop(Exception):
    pass


class _FakeBO3:
    def __init__(self, *a, **k):
        pass

    def close(self):
        pass


def test_settlement_runs_when_the_slate_read_fails(monkeypatch):
    """Settlement ran once per preload pass, AFTER the slate fetch: a slate read that raised skipped it for the pass (and a
    slow regrade queue delayed it). It now has its own loop, independent of the slate."""
    import server
    calls = []
    monkeypatch.setattr(server.picklog, "settle", lambda b, mr: calls.append(1) or 2)
    monkeypatch.setattr(server, "BO3", _FakeBO3)
    monkeypatch.setattr(server, "cleanup", lambda: None)

    def bad_slate(*a, **k):
        raise RuntimeError("BO3.gg slate read failed")
    monkeypatch.setattr(server.cs2_scout, "slate", bad_slate)

    def stop(*a, **k):
        raise _Stop()
    monkeypatch.setattr(server.time, "sleep", stop)
    with pytest.raises(_Stop):
        server.preload_forever()
    loop = getattr(server, "settle_forever", None)
    if loop is not None:
        with pytest.raises(_Stop):
            loop()
    assert calls, "no settlement pass ran while the slate read was failing"
    assert server.PRELOAD_STATUS.get("settled_last_pass") == 2


def test_settle_pass_is_single_flight(monkeypatch):
    import server
    monkeypatch.setattr(server, "BO3", _FakeBO3)
    monkeypatch.setattr(server.picklog, "settle", lambda b, mr: 1)
    assert server._SETTLE_LOCK.acquire(blocking=False)
    try:
        assert server.settle_pass() is None            # another pass is running: this one does nothing
    finally:
        server._SETTLE_LOCK.release()
    assert server.settle_pass() == 1


@pytest.fixture
def pdb(monkeypatch, tmp_path):
    import picklog
    monkeypatch.setattr(picklog, "DB", tmp_path / "picks.db")
    monkeypatch.setattr(picklog, "_SCHEMA_OK", [False])
    monkeypatch.setattr(picklog, "data_revision", lambda: None)
    monkeypatch.setattr(picklog, "_UNRES_CHECKED", {}, raising=False)
    con = picklog._db()
    con.close()
    return tmp_path


def _open_pick(picklog, pid, start, result=None):
    con = picklog._db()
    con.execute("INSERT INTO picks (id, key, logged_at, player, match_slug, match_start, prop, scope, line, pick, book, status, "
                "test, result) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (pid, f"k{pid}", start, "ZywOo", f"m{pid}", start, "kills", "123", 40.5, "Less", "prizepicks", "open", 0,
                 json.dumps(result) if result else None))
    con.commit()
    con.close()


def test_pending_settlement_becomes_unresolved_counted_never_voided(pdb, monkeypatch):
    """Pending settlements never timed out: picks open since 2026-10-25 sat outside every count and were re-queried every
    pass. Past UNRESOLVED_AFTER_D they are now marked 'unresolved' once (audit line + result mark), counted in
    settlement_lag, re-checked daily - still open, never a void or a miss."""
    import picklog
    now = datetime(2026, 11, 28, 12, tzinfo=timezone.utc)
    old = (now - timedelta(days=20)).isoformat(timespec="seconds")
    new = (now - timedelta(days=2)).isoformat(timespec="seconds")
    _open_pick(picklog, 1, old, {"rule_pending": {"reason": "PrizePicks publishes no CS2 forfeit rule", "rule": "forfeit"}})
    _open_pick(picklog, 2, new)
    seen = []
    monkeypatch.setattr(picklog, "_settle_one", lambda b, mr, r, n: seen.append(r["id"]) or 0)
    for f in ("backfill_obs", "revert_full_scoreboard_corrections"):
        monkeypatch.setattr(picklog, f, lambda *a, **k: None)
    monkeypatch.setattr(picklog, "recheck_bo3_quick", lambda *a, **k: None)
    monkeypatch.setattr(picklog, "recheck_bo3_with_hltv", lambda *a, **k: None)

    class FrozenDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return now
    monkeypatch.setattr(picklog, "datetime", FrozenDT)
    picklog.settle(None, None)
    picklog.settle(None, None)                          # second pass: the unresolved pick is not re-queried within 24 h
    assert seen.count(1) == 1 and seen.count(2) == 2
    lag = picklog.settlement_lag(now)
    assert lag.get("unresolved") == 1 and lag["unresolved_after_days"] == picklog.UNRESOLVED_AFTER_D
    page = picklog.unresolved_page()
    assert [r["id"] for r in page["rows"]] == [1]
    assert page["rows"][0]["unresolved"]["reason"] == "PrizePicks publishes no CS2 forfeit rule"
    con = picklog._db()
    st, hit, actual = con.execute("SELECT status, hit, actual FROM picks WHERE id = 1").fetchone()
    con.close()
    assert (st, hit, actual) == ("open", None, None)    # never a void, never a miss
    lines = (pdb / "settlement_unresolved.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["pick_id"] == 1      # marked once, appended once
