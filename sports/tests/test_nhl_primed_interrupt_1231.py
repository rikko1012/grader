"""A cold suffix expiring must not lose earlier complete same-snapshot NHL histories."""
import sqlite3
import time
from types import SimpleNamespace

import pytest

from sports.new_sports import member_research, nhl_board_pages, nhl_sources, nhl_window, source_archive, store
from sports.tests.test_nhl_primed_first_1228 import ASOF, slate
from sports.tests.test_nhl_window_1213 import NOW, game

PLAYERS = [f"nhl:nhl:{i+100}" for i in range(128)]
SWITCH = "SPORTS_NHL_KEEP_PRIMED_1231"
PROBE = """WITH RECURSIVE seq(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM seq WHERE n<5000)
           SELECT max(n) FROM seq"""


@pytest.fixture
def roster(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORTS_NHL_LARGE_SLATE_1217", "1")
    monkeypatch.setenv("SPORTS_NHL_COLD_BATCH_1228", "1")
    monkeypatch.delenv(SWITCH, raising=False)
    path = tmp_path / "nhl" / "history.db"
    store.append(path, [game(p, 0, i) for i, p in enumerate(PLAYERS)])
    with source_archive.history_snapshot(path) as con:
        def trial(count, case="normal"):
            w = nhl_sources.Window(path, None, con)
            # Keep the warm skaters late in the priority order, as on a rotating slate.
            warm = PLAYERS[-count:]
            before = nhl_window.prime(con, warm, NOW, time.monotonic()+10, w)
            assert set(before) == set(warm) and all(before.values())
            seen = []
            clock = SimpleNamespace(now=20.)

            def stop(db, players, *_args, **_kwargs):
                seen.append(list(players))
                clock.now = 21.
                if case == "busy":
                    e = sqlite3.OperationalError("busy")
                    e.sqlite_errorcode = sqlite3.SQLITE_BUSY
                    raise e
                if case == "rollback":
                    db.rollback()
                # Exercise the real progress callback and SQLite interrupt result.
                db.execute(PROBE).fetchone()
                pytest.fail("The SQLite callback should have interrupted the query")

            with monkeypatch.context() as m:
                if case == "off":
                    m.setenv(SWITCH, "0")
                elif case == "no_groups":
                    m.setenv("SPORTS_NHL_COLD_BATCH_1228", "0")
                elif case == "other_view":
                    w.con = SimpleNamespace(in_transaction=True)
                ids = PLAYERS if case != "small" else PLAYERS[-88:]
                if case == "repeat":
                    ids = [PLAYERS[1]] + PLAYERS[1:]
                m.setattr(nhl_window, "time", SimpleNamespace(monotonic=lambda: clock.now))
                m.setattr(nhl_window, "_read", stop)
                got = nhl_window.prime(con, ids, NOW, 21., w, primary=case != "prices")
            assert len(seen) == 1 and not set(warm).intersection(seen[0])
            assert con.execute(PROBE).fetchone() == (5000,)  # handler always cleared
            return before, got, seen[0], w.before_interrupt

        yield trial


@pytest.mark.parametrize("n", [32, 33, 48, 64, 80, 104])
def test_warm_members_survive_a_real_sqlite_timeout(roster, n):
    before, result, asked, hints = roster(n)
    if n == 32:
        assert result == before and not hints
    else:
        assert not result and hints == set(before)
    assert len(asked) == (32 if n == 32 else 128-n)
    if n > 32:
        _, result, _, hints = roster(n, "off")
        assert not result and not hints


@pytest.mark.parametrize("case", ["busy", "rollback", "prices", "other_view", "no_groups", "small", "repeat"])
def test_no_recovery_outside_primary_live_source(roster, case):
    _, result, _, hints = roster(48, case)
    assert not result and not hints


def test_pinned_hints_neither_read_nor_survive_their_snapshot(tmp_path, monkeypatch):
    path = tmp_path / "nhl" / "history.db"
    split = path.parent / "splits" / "history.db"
    warm = PLAYERS[-33:]
    store.append(path, [game(p, 0) for p in PLAYERS])
    with store.history_batch(reuse_nhl=True) as reader:
        reader.prime_nhl(path, warm, NOW, time.monotonic()+5)
        assert reader.primed_nhl(path, NOW) == set(warm)

    def interrupt(db, players, *_args, **_kwargs):
        assert players == PLAYERS[:-33]
        db.set_progress_handler(lambda: 1, 1)
        db.execute(PROBE).fetchone()
        pytest.fail("Expected a cancelled read")

    monkeypatch.setattr(nhl_window, "_read", interrupt)
    with store.history_batch(reuse_nhl=True) as reader:
        reader.collect_nhl_splits(split, NOW)
        reader.prime_nhl(path, PLAYERS, NOW, time.monotonic()+5)
        db = reader.rate_snapshot(path)
        calls = []
        db.set_trace_callback(calls.append)
        assert not reader.primed_nhl(path, NOW)
        assert reader.nhl_before_interrupt(path, NOW) == set(warm)
        assert not reader.nhl_before_interrupt(path, ASOF)
        assert not reader.nhl_before_interrupt(split, NOW)
        assert not calls
        assert reader(path, "nhl", warm[0], 40, as_of=NOW)
        assert not calls
        db.rollback()
        assert not reader.nhl_before_interrupt(path, NOW)


@pytest.mark.parametrize("kind", ["both", "split", "boxes", "empty"])
def test_recovered_ready_groups_keep_the_original_disk_order(tmp_path, monkeypatch, kind):
    _, rows, boxes, _ = slate(tmp_path, monkeypatch)
    rows = rows[:120]
    ids = list(boxes)
    hot = set(ids[:6]) if kind != "empty" else set()
    tail = set(ids[-8:])
    full = hot | (tail if kind == "split" else set())
    extra = hot | (tail if kind == "boxes" else set())
    held = tail, tail  # interrupted IDs with their pinned reader counterparts

    def order(hints):
        return member_research._nhl_primed_first(rows, ASOF, full, extra, recovered=hints)

    original, current = order(None), order(held)
    assert sorted(map(id, current)) == sorted(map(id, original))

    def cold(sequence):
        return [id(r) for r in sequence if r["link"]["player_id"] not in tail | hot]

    assert cold(current) == cold(original)
    if hot:
        assert current[:15] == original[:15]  # keep the existing rotating turn
    assert current.index(rows[-1]) < original.index(rows[-1])
    assert order((tail, set())) == original  # a board-only split cannot promote the group
    assert order((set(), tail)) == original


def test_recovered_hints_use_the_regular_reader_without_extra_mark_queries(tmp_path):
    a, b, c = PLAYERS[:3]
    path = tmp_path / "nhl" / "history.db"
    reads, looked_up = [], []

    def history(db, sport, pid, limit, *, as_of):
        reads.append((db, sport, pid, limit, as_of))
        return ["from the pinned reader"]

    def lookup(pid, stop):
        looked_up.append(pid)
        return ["from the existing page"]

    pages = nhl_board_pages.Slate(history, NOW, time.monotonic()+5)
    pages.files[path] = SimpleNamespace(ready={b}, pending=set(), direct={a: 1}, get=lookup)
    pages.interrupted = {path: {a, b}}
    assert pages.read(path, a) == ["from the pinned reader"]
    assert a not in pages.files[path].direct
    assert pages.read(path, b) == ["from the existing page"]
    assert pages.read(path, c) == ["from the existing page"]
    assert reads == [(path, "nhl", a, 40, NOW)] and looked_up == [b, c]
