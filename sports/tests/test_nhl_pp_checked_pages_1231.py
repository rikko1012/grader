"""A slow receipt check must not drop already proven skater results on the following pass."""
from contextlib import closing
import sqlite3

import pytest

from sports.new_sports import nhl_pp_keep as keep
from sports.tests import test_nhl_pp_turns_1230 as turns
from sports.tests.test_nhl_pp_turns_1230 import clock, db  # noqa: F401


FLAG = "SPORTS_NHL_PP_FRESH_MARKS_1231"


@pytest.fixture
def prices(db, monkeypatch, clock):
    # 786 full-game and 416 first-period offers, 287 + 66 already checked.
    monkeypatch.setattr(turns, "SKATERS", 262)
    board = turns.Board(db, monkeypatch, clock)
    full, periods = [], []
    for i in range(262):
        first, *rest = board.offers[5*i:5*i+5]
        full.append(first)
        extra = 3 if 96 <= i < 164 else (1 if i >= 194 else 2)
        for j, market in enumerate(("assists", "points", "shots_on_goal")[:extra]):
            full.append(dict(first, stat=market, label=market.replace("_", " ").title(),
                             offer_id=str(60000 + i*10 + j)))
        if i < 208:
            periods.extend(rest[:2])
    board.offers = full + periods
    board.price = 0.
    assert len(board.work(0, full[:287] + periods[:66])) == 353
    return board


def slow_pass(board, monkeypatch, *, enabled=True, failure="", seek=.0067, missing=()):
    board.price = .035
    tick = board.clock
    lookup, prime = keep.Source._one, keep.Source.prime_marks
    batches = []
    failed = set()

    def one(source, sql, *args):
        if "MAX(rowid)" in sql:
            tick[0] += seek
            if args[0] in failed:
                raise sqlite3.OperationalError("index busy")
        return lookup(source, sql, *args)

    def grouped(source, players, stop):
        ids = sorted(players)
        assert 2 <= len(ids) <= keep.MARK_GROUP and source.con.in_transaction
        assert tick[0] < stop
        tick[0] += .012
        batches.append(ids)
        if failure == "busy":
            failed.add(ids[-1])
            return False
        if failure == "expired":
            tick[0] = stop
        ok = prime(source, ids, stop)
        if missing and ok:
            for pid in ids:
                assert (source.marks[pid] is None) == (pid in missing)
                if pid in missing:
                    assert not source.complete(pid)
        if failure == "pin":
            source.alive = lambda: False
        if failure == "expired":
            assert not ok and not any(k in source.marks for k in ids)
        return ok

    with monkeypatch.context() as patch:
        patch.setenv(FLAG, str(int(enabled)))
        patch.setattr(keep.Source, "_one", one)
        patch.setattr(keep.Source, "prime_marks", grouped)
        fresh = board.work(90)
    counts = board.doc["counts"]
    assert len(board.shown) == 1202
    if not missing:
        assert len(fresh) == 675 and counts["nhl_pp_time_deferred"] == 527
        assert counts["nhl_pp_fact_hits"] == 353 and counts["nhl_pp_box_reads"] == 86
    assert (counts["nhl_pp_facts_kept"] + counts.get("nhl_pp_unverified_lines", 0)
            + counts.get("nhl_pp_unstored_lines", 0)) == len(fresh)
    if missing:
        # A final cold read can start immediately before the three-second cutoff.
        assert tick[0] <= turns.PASS + board.price + keep.TAIL + seek
    else:
        assert tick[0] <= 3.26 + seek
    return fresh, counts, batches


def test_incomplete_pass_retains_newly_read_full_games(prices, monkeypatch):
    saved = {p: p.read_bytes() for p in prices.db.glob(".nhl-pp-*.bin")}
    before, old, calls = slow_pass(prices, monkeypatch, enabled=False)
    old_payload = prices.doc["research_prices"]
    assert not calls and old["nhl_pp_limited_keys"] > 0 and old["nhl_pp_facts_kept"] < len(before)
    assert old["nhl_pp_unverified_lines"] == len(before) - old["nhl_pp_facts_kept"]
    for path, raw in saved.items():
        path.write_bytes(raw)
    fresh, counts, groups = slow_pass(prices, monkeypatch)
    assert fresh == before and prices.doc["research_prices"] == old_payload
    assert counts["nhl_pp_facts_kept"] == len(fresh)
    assert counts["nhl_pp_grouped_keys"] == sum(map(len, groups))
    assert not counts.get("nhl_pp_limited_keys")
    assert prices.clock[0] < 3.20
    prices.price = 3.
    assert fresh <= prices.work(180)
    assert prices.doc["counts"]["nhl_pp_fact_hits"] == len(fresh)


@pytest.mark.parametrize("failure", ["pin", "busy", "expired"])
def test_failed_group_cannot_certify_a_partial_result(prices, monkeypatch, failure):
    fresh, counts, groups = slow_pass(prices, monkeypatch, failure=failure)
    assert len(groups) == 1 and counts["nhl_pp_facts_kept"] < len(fresh)
    prices.price = 0.
    prices.work(180)
    assert prices.doc["counts"]["nhl_pp_fact_hits"] == counts["nhl_pp_facts_kept"]
    assert groups[0][-1] in prices.read


@pytest.mark.parametrize("seek", [.002, .004, .0067])
def test_empty_player_does_not_discard_the_group(prices, monkeypatch, seek):
    # Remove only previously unread skaters, leaving the saved 353 intact.
    missing = {"nhl:nhl:" + str(4000 + i) for i in range(100, 181, 20)}
    with closing(sqlite3.connect(prices.db / "history.db")) as con, con:
        con.executemany("DELETE FROM observations WHERE player=?", [(pid,) for pid in missing])
    saved = {p: p.read_bytes() for p in prices.db.glob(".nhl-pp-*.bin")}
    before, old, calls = slow_pass(prices, monkeypatch, enabled=False, seek=seek, missing=missing)
    ungrouped_time = prices.clock[0]
    assert not calls and 353 < len(before) < 675
    old_payload = prices.doc["research_prices"]
    for path, raw in saved.items():
        path.write_bytes(raw)
    fresh, counts, groups = slow_pass(prices, monkeypatch, seek=seek, missing=missing)
    assert prices.clock[0] <= ungrouped_time
    assert fresh == before and prices.doc["research_prices"] == old_payload
    for key in ("nhl_pp_time_deferred", "nhl_pp_fact_hits", "nhl_pp_box_reads"):
        assert counts[key] == old[key] > 0
    assert any(missing.intersection(batch) for batch in groups[:-1])
    assert counts["nhl_pp_facts_kept"] >= old["nhl_pp_facts_kept"]
    assert counts["nhl_pp_grouped_keys"] == sum(map(len, groups))
    prices.price = 0.
    prices.work(180)
    assert prices.doc["counts"]["nhl_pp_fact_hits"] == counts["nhl_pp_facts_kept"]
    assert not any((row.get("research_log") or {}).get("player_id") in missing
                   for row in prices.shown.values())


def test_slow_per_skater_disk_uses_single_checks(prices, monkeypatch):
    _, counts, batches = slow_pass(prices, monkeypatch, seek=.017)
    assert not batches and counts["nhl_pp_facts_kept"] > 353
    assert counts["nhl_pp_limited_keys"] > 0


def test_fast_indexes_keep_single_checks(prices, monkeypatch):
    fresh, counts, batches = slow_pass(prices, monkeypatch, seek=.00015)
    assert not batches and counts["nhl_pp_facts_kept"] == len(fresh)
    assert not counts.get("nhl_pp_unstored_lines")


def test_unstored_is_distinct_from_unverified(prices, monkeypatch):
    save = keep.Kept.save

    def tight(reader, rows):
        with monkeypatch.context() as patch:
            patch.setattr(keep, "MAX_PLAYER", 1)
            return save(reader, rows)

    monkeypatch.setattr(keep.Kept, "save", tight)
    fresh, counts, _ = slow_pass(prices, monkeypatch)
    assert counts["nhl_pp_unstored_lines"] == len(fresh)
    assert not counts.get("nhl_pp_unverified_lines")
    assert counts["nhl_pp_facts_kept"] == 0


def test_changed_source_still_invalidates_preloaded_marks(prices, monkeypatch):
    fresh, _, groups = slow_pass(prices, monkeypatch)
    deleted = groups[1][0]
    expired = {k for k in fresh if prices.shown[k]["research_log"]["player_id"] == deleted}
    assert expired
    with closing(sqlite3.connect(prices.db / "history.db")) as con, con:
        con.execute("DELETE FROM observations WHERE player=?", (deleted,))
    prices.price = 0.
    assert expired.isdisjoint(prices.work(180))
    assert deleted in prices.read
