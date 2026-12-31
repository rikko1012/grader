"""The unverified end of a PP hockey comparison still has an ordinary turn."""
from copy import deepcopy
import sqlite3

from sports.new_sports import member_research as mr, nhl_pp_keep as keep, store
from sports.tests.test_nhl_pp_keep_1227 import LATER, sql
from sports.tests.test_nhl_pp_turns_1230 import board, clock, db  # noqa: F401


SWITCH = "SPORTS_NHL_PP_DUE_1231"
PLAYER = "nhl:nhl:4080"


def prepare(board, clock, monkeypatch):
    board.price = 0
    assert len(board.work(0)) == len(board.offers)
    saved = {path: path.read_bytes() for path in board.db.glob(".nhl-pp-*.bin")}
    source, mark, readers = keep.Kept._source, keep.Source.mark, mr._nhl_readers

    def replay(*, stop_after=80, fault=None, price=0):
        for path, value in saved.items():
            path.write_bytes(value)
        checked, owners, due = [], [], []
        board.price = price

        def open_source(reader, path):
            view = source(reader, path)
            if path == reader.db:
                owners.append(reader)
                view.stamp = None  # real open snapshot, no file-level box shortcut
            elif fault == "split":
                view.stamp = None
            return view

        def timed(view, pid):
            reader = owners[0]
            if view is not reader.box or pid in view.marks:
                return mark(view, pid)
            checked.append(pid)
            if len(checked) > stop_after and reader.due_end is not None:
                # Every additional aggregate must belong to the ordinary
                # queue, never a preview, optional finish or bulk retry.
                due.append(pid)
                assert reader.read_until is None and reader.due_end == 3
                if fault == "interrupt":
                    raise sqlite3.OperationalError("interrupted")
                if fault == "revoked":
                    reader.pinned = reader.pinned[0], lambda: False
                clock[0] = 3 if fault == "cutoff" else clock[0] + .005
            answer = mark(view, pid)
            if len(checked) == stop_after:
                clock[0] = 1.5  # exactly the end of the initial comparison
            return answer

        def cold(read, *args, **kwargs):
            # No ordinary payload available for this one player. A stale
            # match would otherwise be indistinguishable from a fresh read.
            def blocked(pid):
                if pid == PLAYER and fault in ("interrupt", "revoked", "split", "revision", "changed"):
                    return []
                return read(pid)
            return readers(blocked, *args, **kwargs)

        with monkeypatch.context() as m:
            m.setenv(SWITCH, "0" if fault == "disabled" else "1")
            m.setattr(keep.Kept, "_source", open_source)
            m.setattr(keep.Source, "mark", timed)
            m.setattr(mr, "_nhl_readers", cold)
            offers = board.offers
            if fault == "revision":
                offers = [dict(o, revision="d" * 64) if o["player_id"] == "nhl:prizepicks:3080" else o
                          for o in offers]
            if fault == "identity":
                m.setitem(next(p for p in board.roster if p["id"] == PLAYER), "id", "nhl:nhl:92807")
            result = board.work(90, offers)
        return result, board.doc["counts"], due

    return replay


def test_ordinary_turn_verifies_once_and_matches_uninterrupted_output(board, clock, monkeypatch):
    replay = prepare(board, clock, monkeypatch)
    ordinary, _, _ = replay(stop_after=90)
    expected = board.doc["research_prices"]
    short, counts, due = replay(price=.1875, fault="disabled")
    assert len(short) < 450 and counts["nhl_pp_facts_waiting"] == 50 and not due
    current, counts, due = replay(price=.1875)
    assert current == ordinary and board.doc["research_prices"] == expected
    assert len(due) == len(set(due)) == 10 and not board.read and clock[0] < 1.56
    assert counts["nhl_pp_fact_hits"] == 450 and counts["nhl_pp_1p_fact_hits"] == 360
    assert counts["nhl_pp_facts_carried"] == counts["nhl_pp_facts_waiting"] == 0
    assert not counts.get("nhl_pp_finish_ms")
    assert counts["nhl_pp_detail_reads"] == counts["nhl_pp_box_reads"] == 0


def test_expiry_and_low_coverage_never_expand_the_ordinary_budget(board, clock, monkeypatch):
    replay = prepare(board, clock, monkeypatch)
    result, counts, due = replay(fault="cutoff")
    assert len(result) == counts["nhl_pp_fact_hits"] == 400 and len(due) == 1
    assert clock[0] == 3 and not board.read and not counts.get("nhl_pp_finish_ms")
    assert counts["nhl_pp_time_deferred"] == counts["nhl_pp_facts_carried"] == 50
    _, counts, due = replay(stop_after=79)
    assert not due and counts["nhl_pp_fact_hits"] == 395


def test_only_small_unchecked_queues_are_eligible(board, clock, monkeypatch):
    for index in range(90, 97):
        board.offers.extend(board.skater(index))
    store.append(board.db / "history.db", board.boxes[90:])
    store.append(board.db / "splits" / "history.db", board.facts[90:])
    replay = prepare(board, clock, monkeypatch)
    _, counts, due = replay(stop_after=80)
    assert counts["nhl_pp_facts_waiting"] == 85 and not due
    _, counts, due = replay(stop_after=81)
    assert len(due) == 16 and counts["nhl_pp_facts_waiting"] == 0 and not board.read


def test_interruption_correction_lost_split_or_new_terms_reject_old_games(board, clock, monkeypatch):
    replay = prepare(board, clock, monkeypatch)
    target = {o["offer_id"] for o in board.offers if o["player_id"] == "nhl:prizepicks:3080"}
    assert len(target) == 5
    for fault in ("interrupt", "revoked", "split", "revision", "identity", "changed", "removed"):
        if fault == "changed":
            row = deepcopy(board.boxes[80])
            row["stats"]["goals"] += 1
            store.append(board.db / "history.db", [dict(row, observed_at=LATER, known_at=LATER)])
        if fault == "removed":
            sql(board.db / "history.db", ("DELETE FROM observations WHERE player=?", (PLAYER,)))
        result, counts, due = replay(fault=fault)
        expected = "nhl:nhl:92807" if fault == "identity" else PLAYER
        assert target.isdisjoint(result) and expected in board.read, fault
        assert counts["nhl_pp_fact_hits"] <= 445, fault
        if fault == "interrupt":
            assert due == [PLAYER]
        if fault == "split":
            assert not due
