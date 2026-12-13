"""Equivalence with the canonical store and bounded work for busy NHL slates."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import sqlite3
import time

import pytest

from sports.new_sports import member_research, source_archive, store

AT = datetime(2026, 12, 13, 18, tzinfo=timezone.utc)
NOW = AT.isoformat()
IDS = [f"nhl:nhl:{i}" for i in range(30)]


def game(pid, index, value=1, offset=-1, scope="full_game"):
    at = (AT + timedelta(minutes=offset)).isoformat()
    start = (AT - timedelta(days=1+index//2)).isoformat()
    return dict(sport="nhl", event_id=f"nhl:nhl:prev{index:03d}", player_id=pid, scope=scope,
                source="nhl", team=14, opponent=19, start=start, stats={"shots_on_goal": value},
                known_at=at, observed_at=at, context={"opponent_id": 19, "completed": True})


def warm(path, ids=IDS):
    expected = {p: store.history(path, "nhl", p, 40, as_of=NOW) for p in ids}
    with store.history_batch() as read:
        read.prime_nhl(path, ids, NOW, time.monotonic()+5)
        for p in reversed(ids):
            got = read(path, "nhl", p, 40, as_of=NOW)
            assert got == expected[p]
            got.clear()
            assert read(path, "nhl", p, 40, as_of=NOW) == expected[p]
        # A different limit, sport or point in time cannot hit this cache.
        for limit, clock in ((10, NOW), (40, (AT + timedelta(days=2)).isoformat()), (40, None)):
            assert read(path, "nhl", ids[0], limit, as_of=clock) == store.history(
                path, "nhl", ids[0], limit, as_of=clock)
        with pytest.raises(ValueError):
            read(path, "cbb", ids[0], 40, as_of=NOW)
        with pytest.raises(ValueError):
            read(path, "nhl", ids[0], 40, as_of=NOW[:19])
    return expected


@pytest.mark.parametrize("imports", [False, True])
def test_corrections_equal_times_ties_future_imports_and_limits(tmp_path, imports):
    path = tmp_path/"main.db"
    # Forty games straddling a duplicated start and another period.
    pid = IDS[0]
    store.append(path, [game(p, i, i, -4) for p in IDS[:-1] for i in range(50)])
    store.append(path, [game(pid, 0, 97, -3), game(pid, 0, 66, -3),
                        game(pid, 0, 99, 3), game(pid, 1, 88, -2), game(pid, 1, 28, -3, "period1")])
    if imports:
        with closing(sqlite3.connect(path)) as con, con:
            con.execute("CREATE TABLE import_availability(revision TEXT PRIMARY KEY, imported_at TEXT)")
            con.execute("""INSERT INTO import_availability SELECT revision,
                CASE WHEN observed=? THEN ? ELSE ? END FROM observations WHERE player=?""",
                        ((AT-timedelta(minutes=2)).isoformat(), (AT+timedelta(days=1)).isoformat(), NOW, pid))
    logs = warm(path)
    assert not logs[IDS[-1]] and len(logs[pid]) == 40
    assert [g["stats"]["shots_on_goal"] for g in logs[pid][:3]] == [66, 1 if imports else 88, 28]
    if imports:
        assert logs[pid][0]["known_at"] == NOW and logs[pid][0]["source_known_at"] < NOW


@pytest.mark.parametrize("failure", ["too_many", "too_large", "old_schema", "deadline", "segmented", "interrupt"])
def test_budget_legacy_and_archive_fallback_uses_unmodified_reads(tmp_path, monkeypatch, failure):
    from sports.new_sports import nhl_window
    path = tmp_path/"main.db"
    store.append(path, [game(p, i) for p in IDS for i in range(3)])
    if failure == "too_many":
        monkeypatch.setattr(nhl_window, "MAX_OBSERVATIONS", len(IDS))
    elif failure == "too_large":
        monkeypatch.setattr(nhl_window, "MAX_TEXT", 1)
    elif failure == "old_schema":
        with closing(sqlite3.connect(path)) as con, con:
            con.execute("DROP INDEX revision_latest")
    elif failure == "segmented":
        monkeypatch.setattr(source_archive, "FORCE_COPY", True)
    elif failure == "interrupt":
        def busy(*a):
            raise sqlite3.OperationalError("interrupted")
        monkeypatch.setattr(nhl_window, "_read", busy)
    original, calls = store.history, []
    def counted(*args, **kw):
        calls.append(args[2])
        return original(*args, **kw)
    monkeypatch.setattr(store, "history", counted)
    with store.history_batch() as read:
        read.prime_nhl(path, IDS, NOW, time.monotonic()+(-1 if failure == "deadline" else 2))
        for pid in IDS[:3]:
            assert read(path, "nhl", pid, 40, as_of=NOW) == original(path, "nhl", pid, 40, as_of=NOW)
    assert calls == IDS[:3]


def test_wal_view_does_not_move_and_uses_constant_query_count(tmp_path, monkeypatch):
    path = tmp_path/"main.db"
    store.append(path, [game(p, i) for p in IDS for i in range(6)])
    sql, op = [], source_archive.ra._ro
    def trace(p):
        con = op(p)
        con.set_trace_callback(sql.append)
        return con
    monkeypatch.setattr(source_archive.ra, "_ro", trace)
    with store.history_batch() as read:
        read.prime_nhl(path, IDS, NOW, time.monotonic()+5)
        store.append(path, [game(IDS[0], 0, 83, 0)])
        start = len(sql)
        for pid in IDS:
            assert read(path, "nhl", pid, 40, as_of=NOW)[0]["stats"]["shots_on_goal"] == 1
        assert len(sql) == start
    assert store.history(path, "nhl", IDS[0], 40, as_of=NOW)[0]["stats"]["shots_on_goal"] == 83


def test_card_rechecks_identity_even_after_successful_prefetch(tmp_path, monkeypatch):
    from sports.tests.test_nhl_research_1213 import OFFER, EVENT
    players = [dict(id=p, sport="nhl", name=f"Player Rink{i}", team_id=14, observed_at=NOW)
               for i, p in enumerate(IDS)]
    store.append(tmp_path/"history.db", [game(pid, i) for pid in IDS for i in range(8)])
    rows = [dict(offer=dict(OFFER, player=x["name"], player_id=f"nhl:underdog:p{i}", line=1.5,
                            stat="shots_on_goal", scope="full_game"),
                 link=dict(event_id=EVENT["id"], player_id=x["id"])) for i,x in enumerate(players)]
    monkeypatch.setattr(member_research.discover,"load",lambda *a:([dict(EVENT,observed_at=NOW)],players))
    rows[-1]["link"]["player_id"] = IDS[0]
    def miss(*a, **kw):
        pytest.fail("unexpected single-player seek")
    monkeypatch.setattr(store, "history", miss)
    assert member_research.attach(tmp_path,"nhl",rows,NOW,500000,7) == len(IDS)-1
    assert "research_log" not in rows[-1]
    assert all("forecast" not in r for r in rows)


def test_real_rotation_whole_board_survives_then_reads_correction(tmp_path, monkeypatch):
    from sports.new_sports import nhl_window
    directory = tmp_path/"nhl"
    path = directory/"history.db"
    store.append(path, [game(p, i) for p in IDS for i in range(3)])
    def slate():
        with store.history_batch() as read:
            read.prime_nhl(path, IDS, NOW, time.monotonic()+5)
            return {pid:read(path,"nhl",pid,40,as_of=NOW) for pid in IDS}
    before = slate()
    rotated = source_archive.rotate(directory, "history", now=AT+timedelta(days=500), max_rows=40)
    assert rotated["status"] == "archived" and not source_archive.verify(directory)
    def forbidden(*a):
        pytest.fail("a segmented store cannot use the live-only scan")
    monkeypatch.setattr(nhl_window, "_read", forbidden)
    assert slate() == before
    store.append(path, [game(IDS[0], 0, 25, 0)])
    after = slate()
    assert after[IDS[0]][0]["stats"]["shots_on_goal"] == 25
    assert all(after[p] == before[p] for p in IDS[1:])
