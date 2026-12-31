"""An unchanged split file and a new box commit still require an exact check for each skater."""
from copy import deepcopy
import sqlite3

import pytest

from sports.new_sports import member_research as mr, nhl_pp_keep as keep, store
from sports.tests.test_nhl_pp_keep_1227 import LATER, sql
from sports.tests.test_nhl_pp_turns_1230 import NOW, board, clock, db  # noqa: F401


SWITCH = "SPORTS_NHL_PP_COMMITTED_DUE_1231"
TARGET = "nhl:nhl:4100"


@pytest.fixture
def replay(board, clock, monkeypatch):
    start = len(board.boxes)
    for i in range(start, 130):
        board.offers.extend(board.skater(i))
    box, split = board.db / "history.db", board.db / "splits" / "history.db"
    store.append(box, board.boxes[start:])
    store.append(split, board.facts[start:])
    board.price = 0
    assert len(board.work(0)) == 650
    saved = {p: p.read_bytes() for p in board.db.glob(".nhl-pp-*.bin")}
    store.coverage(box, "2025020412", NOW.isoformat(), 40)
    source, mark, readers = keep.Kept._source, keep.Source.mark, mr._nhl_readers

    def run(*, prefix=100, cold=0, fault=None):
        for p, raw in saved.items():
            p.write_bytes(raw)
        owners, checked, due = [], [], []
        board.price = cold

        def opened(reader, path):
            view = source(reader, path)
            if path == box:
                assert view.stamp
                owners.append(reader)
            return view

        def timed(view, pid):
            reader = owners[0]
            if view is not reader.box or pid in view.marks:
                return mark(view, pid)
            if len(checked) < prefix:
                checked.append(pid)
                if len(checked) == prefix:
                    clock[0] = 1.5
            elif reader.due_end is not None and pid not in board.read:
                # A cold read can also check an index later while saving the next pass.
                assert reader.read_until is None and reader.due_end == 3
                due.append(pid)
                if fault == "interrupt":
                    raise sqlite3.OperationalError("fixture interrupted")
                if fault == "revoked":
                    reader.pinned = reader.pinned[0], lambda: False
                clock[0] = 3 if fault == "late" else clock[0] + .005
            return mark(view, pid)

        def cold_reader(read, *args, **kwargs):
            def guarded(pid):
                if pid == TARGET and fault in ("corrected", "removed", "split", "interrupt", "revoked", "revision"):
                    return []
                return read(pid)
            return readers(guarded, *args, **kwargs)

        with monkeypatch.context() as m:
            m.setenv(SWITCH, "0" if fault == "disabled" else "1")
            m.setattr(keep.Kept, "_source", opened)
            m.setattr(keep.Source, "mark", timed)
            m.setattr(mr, "_nhl_readers", cold_reader)
            if fault == "split":
                store.coverage(split, "2025020412", NOW.isoformat(), 40)
            elif fault == "removed":
                sql(box, ("DELETE FROM observations WHERE player=?", (TARGET,)))
            elif fault == "corrected":
                row = deepcopy(board.boxes[100])
                row["stats"]["goals"] += 1
                store.append(box, [dict(row, observed_at=LATER, known_at=LATER)])
            offers = board.offers
            if fault == "revision":
                offers = [dict(o, revision="f" * 64) if o["player_id"] == "nhl:prizepicks:3100" else o
                          for o in offers]
            elif fault == "stale-prefix":
                offers = [dict(o, revision="f" * 64) if i < 500 else o for i, o in enumerate(offers)]
            result = board.work(90, offers)
        return result, board.doc["counts"], due
    return run


def test_pinned_commit_finishes_current_skaters_without_another_window(replay, board, clock):
    expected, _, _ = replay(prefix=130)
    reference = board.doc["research_prices"]
    short, old, due = replay(fault="disabled", cold=.2)
    assert not due and len(short) < 650 and old["nhl_pp_facts_waiting"] == 150
    actual, counts, due = replay(cold=.2)
    assert actual == expected and board.doc["research_prices"] == reference
    assert len(due) == len(set(due)) == 30 and not board.read and clock[0] < 1.66
    assert counts["nhl_pp_fact_hits"] == 650 and counts["nhl_pp_1p_fact_hits"] == 520
    assert counts["nhl_pp_facts_waiting"] == counts["nhl_pp_facts_carried"] == 0
    assert not counts.get("nhl_pp_finish_ms")


def test_unproductive_or_expired_turn_never_opens_more_time(replay, board, clock):
    assert not replay(prefix=97)[2]  # fewer than three quarters verified
    assert not replay(fault="stale-prefix")[2]  # no current hits
    result, counts, due = replay(fault="late")
    assert due == [TARGET] and clock[0] == 3 and not board.read
    assert len(result) == counts["nhl_pp_fact_hits"] == 500
    assert counts["nhl_pp_time_deferred"] == counts["nhl_pp_facts_carried"] == 150


@pytest.mark.parametrize("fault", ("split", "interrupt", "revoked", "removed", "corrected", "revision"))
def test_no_promotion_without_current_proof(replay, board, fault):
    target = {o["offer_id"] for o in board.offers if o["player_id"] == "nhl:prizepicks:3100"}
    result, counts, due = replay(fault=fault)
    assert len(target) == 5 and target.isdisjoint(result)
    assert TARGET in board.read and counts["nhl_pp_fact_hits"] <= 645
    if fault == "split":
        assert not due
    if fault == "interrupt":
        assert due == [TARGET]
