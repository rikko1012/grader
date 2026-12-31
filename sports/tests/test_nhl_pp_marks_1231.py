"""PrizePicks box-index comparisons on a live WAL that lost its physical stamp."""
from collections import Counter
from contextlib import closing
from datetime import timedelta
import sqlite3
from types import SimpleNamespace

import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import nhl_pp_facts as facts, nhl_pp_keep as keep, source_archive, store
from sports.tests.test_nhl_pp_pin_1228 import commit_during_pin
from sports.tests.test_nhl_pp_turns_1230 import board, clock, db, NOW  # noqa: F401


SWITCH = "SPORTS_NHL_PP_MARKS_1231"


def observe(monkeypatch, path, on_mark):
    """Use the actual open reader and SQLite index. Only measure or interrupt a mark."""
    source = keep.Kept._source

    class Reader:
        def __init__(self, con):
            self.con = con

        def __getattr__(self, name):
            return getattr(self.con, name)

        def execute(self, sql, args=()):
            if "MAX(rowid)" in sql and "revision_latest" in sql:
                response = on_mark(self.con, sql, args)
                if response is not None:
                    return response
            return self.con.execute(sql, args)

    def opened(reader, where):
        view = source(reader, where)
        if view and where == path:
            view.con = Reader(view.con)
        return view
    monkeypatch.setattr(keep.Kept, "_source", opened)


def test_interrupted_box_open_can_verify_all_current_prices_with_fewer_index_round_trips(board, clock, monkeypatch):
    # 1,270 facts. A simulated delay per index statement leaves 860 unchecked
    # in the old pass. A per-page delay is covered separately below.
    start = len(board.boxes)
    for i in range(start, 254):
        board.offers.extend(board.skater(i))
    path = board.db / "history.db"
    store.append(path, board.boxes[start:])
    store.append(board.db / "splits" / "history.db", board.facts[start:])
    board.price = 0
    assert len(board.work(0)) == 1270
    saved = {p: p.read_bytes() for p in board.db.glob(".nhl-pp-*.bin")}
    commit_during_pin(monkeypatch, path, lambda: store.coverage(path, "2025020412", NOW.isoformat(), 40))
    calls = []

    def delay(con, sql, args):
        assert con.in_transaction
        calls.append(len(args))
        clock[0] += delay.seconds

    observe(monkeypatch, path, delay)
    board.price = 3  # a single cold read costs the rest of the pass

    def run(enabled, seconds):
        for file, raw in saved.items():
            file.write_bytes(raw)
        calls.clear()
        delay.seconds = seconds
        monkeypatch.setenv(SWITCH, str(int(enabled)))
        found = board.work(90)
        counts = board.doc["counts"]
        assert counts["nhl_pp_unstamped_box"] == 1
        return found, counts

    full, _ = run(False, 0)
    prices = board.doc["research_prices"]
    assert calls == [1] * 254
    _, short = run(False, .0184)
    assert short["nhl_pp_fact_hits"] == 410 and short["nhl_pp_facts_waiting"] == 860
    current, after = run(True, .0184)
    assert current == full and board.doc["research_prices"] == prices
    assert calls == [16] * 15 + [14] and not board.read
    assert after["nhl_pp_fact_hits"] == 1270 and after["nhl_pp_1p_fact_hits"] == 1016
    assert after["nhl_pp_facts_waiting"] == after["nhl_pp_facts_carried"] == 0
    assert not after.get("nhl_pp_finish_ms") and clock[0] < 1.5


@pytest.fixture
def compare(db, monkeypatch, clock):
    """Minimal saved frame per player. Keep the real per-player marks and WAL."""
    from sports.tests.nhl_period_case import details
    path = db / "history.db"
    stamp = NOW.isoformat()
    source = details()[0][0]
    people = [f"nhl:nhl:{i+4000}" for i in range(160)]
    store.append(path, [dict(source, player_id=pid) for pid in people])
    with store.history_batch(reuse_nhl=True) as history:
        reader = keep.Kept(db, history, stamp)
        split = reader.rink.stamp
        assert split
        games = [[source["event_id"], source["start"], 2]]
        marks = {pid: reader.box.mark(pid) for pid in people}
    monkeypatch.setattr(keep, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setenv(SWITCH, "1")
    commit_during_pin(monkeypatch, path, lambda: store.coverage(path, "2025020412", stamp, 40))

    def run(on_mark, *, prefix=0, missing_split=False, offers=1):
        stamps = [None, None if missing_split else split]
        if prefix:
            stamps = [None, None, prefix, *stamps]
        header = facts._raw([keep.VERSION, stamp, stamp, stamps])
        frames = [facts._raw([wire.digest(pid), pid, marks[pid], None, games,
                              {pid if not i else f"{pid}:{i}": [False, [1]] for i in range(offers)}])
                  for pid in people]
        facts._publish(db / facts.NAME, b"\n".join([header, *frames]) + b"\n")
        clock[0] = 0
        with monkeypatch.context() as m:
            observe(m, path, on_mark)
            with store.history_batch(reuse_nhl=True) as history:
                return keep.Kept(db, history, stamp, 1.5, ordinary_end=3)
    return run, people, path, source


@pytest.mark.parametrize("failure", ["interrupted", "partial", "expired", "revoked"])
def test_no_partial_group_or_retry_after_fault(compare, clock, failure):
    run, players, _, _ = compare
    calls = Counter()

    def fault(con, sql, args):
        if len(args) == 1:
            calls["single"] += 1
            return
        calls["group"] += 1
        if failure == "interrupted":
            clock[0] += .001
            # Force an actual SQLite interruption. The ordinary checks
            # below also require the progress handler to have been removed.
            con.set_progress_handler(lambda: 1, 1)
        rows = con.execute(sql, args).fetchall()
        if failure == "partial":
            rows = rows[:-1]
        if failure == "expired":
            clock[0] = 1.5
        if failure == "revoked":
            con.rollback()
        return SimpleNamespace(fetchall=lambda: rows)

    reader = run(fault)
    assert calls["group"] == 1
    if failure in ("partial", "interrupted"):
        assert set(reader.ready) == set(players) and calls["single"] == len(players)
    else:
        assert not reader.ready and not calls["single"]
        if failure == "expired":
            assert set(reader.spare) == set(players) and not reader.due_end


def test_per_skater_stall_keeps_order_and_does_not_cross_prefix(compare, clock, monkeypatch):
    run, players, _, _ = compare
    calls = []

    def delay(con, sql, args):
        calls.append(tuple(args))
        clock[0] += .0184 * len(args)
    monkeypatch.setenv(SWITCH, "0")
    prior = run(delay, prefix=17)
    calls.clear()
    monkeypatch.setenv(SWITCH, "1")
    current = run(delay, prefix=17)
    assert current.ready == prior.ready and current.spare == prior.spare
    assert list(current.ready) == players[:82]
    assert calls[:17] == [(pid,) for pid in players[:17]]
    assert len(calls[17]) == 16 and len(calls[-1]) == 1


def test_expired_group_keeps_only_the_checked_prefix_and_original_due_window(compare, clock):
    run, players, _, _ = compare

    def stall(con, sql, args):
        if players[-1] in args:
            clock[0] = 1.5
    reader = run(stall, offers=3)
    assert len(reader.ready) == 432 and list(reader.ready)[::3] == players[:-16]
    assert len(reader.spare) == 48 and list(reader.spare)[::3] == players[-16:]
    assert reader.unchecked == [True, False] and reader.due_end == 3
    assert not reader.box.marks.keys() & set(players[-16:])


def test_missing_or_corrected_skater_never_uses_an_obsolete_frame(compare):
    run, players, path, source = compare
    delta = wire.iso(NOW.timestamp() - 1)
    store.append(path, [dict(source, player_id=players[0], observed_at=delta, known_at=delta,
                             stats=dict(source["stats"], goals=9))])
    with closing(sqlite3.connect(path)) as con, con:
        con.execute("DELETE FROM observations WHERE player=?", (players[45],))
    reader = run(lambda *_: None)
    assert reader.stale == 2
    assert set(reader.ready) == set(players) - {players[0], players[45]}


def test_split_must_match_and_batch_never_outlives_its_transaction(compare):
    run, players, path, source = compare
    no_split = run(lambda con, sql, args: None if len(args) == 1 else pytest.fail("unverified split batched"),
                   missing_split=True)
    assert set(no_split.ready) == set(players)
    added = []

    def concurrent(con, sql, args):
        if not added:
            added.append(1)
            delta = wire.iso(NOW.timestamp() - 1)
            store.append(path, [dict(source, player_id=players[-1], observed_at=delta, known_at=delta,
                                     stats=dict(source["stats"], goals=9))])
    captured = run(concurrent)
    assert added and set(captured.ready) == set(players)
    after = run(lambda *_: None)
    assert set(after.ready) == set(players[:-1]) and after.stale == 1


def test_aggregate_is_not_proof_of_calendar_or_import_completeness(compare):
    _, players, path, source = compare
    future = wire.iso(NOW.timestamp() + 5)
    store.append(path, [dict(source, player_id=players[0], observed_at=future, known_at=future,
                             event_id="nhl:nhl:2026020001")])
    with closing(sqlite3.connect(path)) as con, con:
        con.execute("CREATE TABLE import_availability(revision TEXT PRIMARY KEY, imported_at TEXT, sha256 TEXT)")
        con.execute("INSERT INTO import_availability SELECT revision, ?, 'test' FROM observations WHERE player=?",
                    (future, players[1]))
    with store.history_batch(reuse_nhl=True) as history:
        source = keep.Kept(path.parent, history, NOW.isoformat()).box
        assert source.prime_marks(players[:16], float("inf"))
        assert not source.complete(players[1])
    with closing(sqlite3.connect(path)) as con, con:
        con.execute("UPDATE import_availability SET imported_at=?", (NOW.isoformat(),))
    with store.history_batch(reuse_nhl=True) as history:
        source = keep.Kept(path.parent, history, NOW.isoformat()).box
        assert source.prime_marks(players[:16], float("inf"))
        assert source.complete(players[1]) and not source.complete(players[0])


def test_segmented_history_never_uses_the_index_shortcut(db, monkeypatch):
    result = source_archive.rotate(db, "history", now=NOW + timedelta(days=600), max_rows=40)
    assert result["status"] == "archived"
    monkeypatch.setattr(keep.Source, "prime_marks", lambda *_: pytest.fail("segmented store"))
    with store.history_batch(reuse_nhl=True) as history:
        reader = keep.Kept(db, history, NOW.isoformat())
        assert reader.box is None and not reader.ready
