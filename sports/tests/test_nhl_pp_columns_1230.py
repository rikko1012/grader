"""Slow-board recovery must prove each current line, not carry a previous answer."""
from datetime import timedelta

import pytest

from sports.new_sports import nhl_pp_columns as columns
from sports.tests.test_nhl_pp_middle_1230 import AT, board, clock, db, wire, keep  # noqa: F401
from sports.tests.test_nhl_pp_turns_1230 import Board, NOW, SKATERS

SWITCH = "SPORTS_NHL_PP_COLUMNS_1230"


@pytest.mark.parametrize('cut,cost,seconds', [
    (543.5, .002, 9), (960.5, .0027, 9), (230.5, .0194, 9), (395.5, .004, 9), (543.5, .005, 5)])
def test_remains_exact_after_early_and_late_time_stops(board, monkeypatch, cut, cost, seconds):
    replay, _, _ = board
    args = dict(cut=cut, cost=cost, seconds=seconds)
    with monkeypatch.context() as mp:
        mp.setenv(SWITCH, "0")
        old, counts, issued = replay(**args)
    current, after, now = replay(**args)
    normal = replay(pressure=False)[0]
    assert issued == now  # no new worker lookup turns
    assert after["nhl_pp_sent_logs"] == 1555, after
    assert after["nhl_pp_1p_attempted"] == after["nhl_pp_1p_sent_logs"] == 607
    if seconds <= 6:
        # These are ordinary turns completed *within* the original
        # deadline. The batch also handled part of the original prefix.
        assert current == normal
        assert after["nhl_pp_column_logs"] >= 1555 - counts["nhl_pp_sent_logs"] > 0
    else:
        assert after["nhl_pp_sent_logs"] == counts["nhl_pp_sent_logs"] + after["nhl_pp_column_logs"]
    assert all(after[k] == counts[k] == 0 for k in ("nhl_pp_box_reads", "nhl_pp_detail_reads"))
    for a, b, good in zip(old["other"], current["other"], normal["other"], strict=True):
        if a[2] or not b[2]:
            assert a == b
            continue
        assert a[:2] == b[:2] == good[:2]
        _, stamp, lock, log = b[2]
        assert stamp == AT.isoformat() and lock is None
        if seconds <= 6:
            assert log == good[2][3]
        else:
            assert "point" not in log
            assert log == {k:v for k,v in good[2][3].items() if k != "point"}
        seen = current["seen"]
        live = wire.extra("nhl", seen, b, AT.timestamp(), wire.proof_life(current))[0]
        assert live["research_log"] == log and not live.get("forecast")
        assert not wire.extra("nhl", seen, b, wire.ts(seen)+wire.LIFE, wire.proof_life(current))


@pytest.mark.parametrize("lead", [1.55, .30])
def test_stall_near_local_cutoff_preserves_only_timely_verified_prefix(board, monkeypatch, clock, lead):
    replay, _, _ = board
    rate = (3 - lead) / 543.5
    args = dict(cut=543.5, lead=lead, cost=rate, seconds=5)
    with monkeypatch.context() as mp:
        mp.setenv(SWITCH, "0")
        _, off, _ = replay(**args)
    expected = replay(pressure=False)[0]
    original, read = columns.batch, columns._current
    timing = {}

    def pause(*args):
        clock[0] += rate * .8
        if not timing.get("paused") and clock[0] >= timing["pause_at"]:
            clock[0] += .05
            timing["paused"] = True
        return read(*args)

    def checked(*args, **kwargs):
        timing["pause_at"] = min(args[5], clock[0] + .60) - .03
        result = original(*args, **kwargs)
        assert clock[0] < args[5]
        return result

    monkeypatch.setattr(columns, "_current", pause)
    monkeypatch.setattr(columns, "batch", checked)
    result, on, _ = replay(**args)
    assert timing.get("paused") and on["nhl_pp_column_logs"] > 0
    assert on["nhl_pp_sent_logs"] >= off["nhl_pp_sent_logs"]
    assert all(a == b for a, b in zip(result["other"], expected["other"], strict=True) if a[2])


def test_unavailable_pin_correction_and_admission_do_not_produce_a_log(board, monkeypatch, clock):
    replay, offers, players = board
    args = dict(cut=230.5, cost=.0027)
    before = replay(False, **args)[0]
    original = columns._current
    for reason in ("expired", "revoked", "correction"):
        with monkeypatch.context() as mp:
            def check(*a, **kw):
                answer = original(*a, **kw)
                if reason == "expired":
                    clock[0] += 1
                return answer

            def no_source(reader, *args):
                if reason == "revoked":
                    # two initially live pins, one disappears before receipt
                    alive = iter([True, False])
                    reader.pinned = lambda: True, lambda: next(alive, False)
                elif reason == "correction":
                    reader.ready.clear()
                return remaining(reader, *args)

            remaining = columns.remaining
            mp.setattr(columns, "_current", check)
            mp.setattr(columns, "remaining", no_source)
            assert replay(**args)[0] == before
    offers[-1] = dict(offers[-1], revision="b"*64)
    players.append(dict(players[-2], id="nhl:nhl:99001"))
    players[-4]["role"] = "C"
    current, after, _ = replay(**args, changed=True)
    assert after["nhl_pp_column_logs"] > 200
    assert all(not x[2] for x in current["other"][-3:])
    assert current["other"][-1][0] != before["other"][-1][0]


def test_short_worker_resolves_unvisited_periods_twice_and_honors_a_revision(db, monkeypatch, clock):
    slate = Board(db, monkeypatch, clock)
    slate.price = 0
    assert len(slate.work(0)) == SKATERS*5
    saved = slate.doc
    real_init, lookup = keep.Kept.__init__, keep.Kept.lookup

    def init(reader, *a, **kw):
        clock[0] += 1
        return real_init(reader, *a, **kw)

    def slow(reader, *a, **kw):
        clock[0] += 2 / 103
        return lookup(reader, *a, **kw)

    monkeypatch.setattr(keep.Kept, "__init__", init)
    monkeypatch.setattr(keep.Kept, "lookup", slow)
    for elapsed in (90, 180):
        assert len(slate.work(elapsed)) == SKATERS*5
        assert slate.doc["counts"]["nhl_pp_column_logs"] >= 300
        assert clock[0] <= 3.
        assert not slate.read
        now = NOW + timedelta(seconds=elapsed)
        for e in slate.doc["research_prices"][wire.PP]["other"]:
            assert e[2][1] == now.isoformat()
    assert slate.doc is not saved
    slate.offers[-1] = dict(slate.offers[-1], revision="d"*64)
    slate.work(270)
    latest = slate.doc["research_prices"][wire.PP]
    assert latest["other"][-1][0] != saved["research_prices"][wire.PP]["other"][-1][0]
    assert not latest["other"][-1][2] or latest["other"][-1][2][1] == (NOW+timedelta(seconds=270)).isoformat()


def test_unmatched_skaters_do_not_suppress_the_verified_prefix(board):
    replay, offers, _ = board
    # A pair of genuinely unresolved rows was enough to prevent the
    # entire earlier skater column group from being admitted.
    for i in (-1, -2):
        offers[i] = dict(offers[i], player="Unlisted " + str(i), revision="c" * 64)
    current, after, _ = replay(cut=543.5, seconds=5, cost=.005, changed=True)
    assert after["nhl_pp_column_logs"] > 600
    assert after["nhl_pp_sent_logs"] == 1553
    assert all(not r[2] for r in current["other"][-2:])
    assert current == replay(pressure=False, changed=True)[0]


def test_ordinary_column_queue_never_passes_the_first_cold_or_locked_row():
    rows = [{"_ladder_key": str(i)} for i in range(500)]
    reader = type("Reader", (), {"ready": {str(i) for i in range(500)}})()
    rows[245]["source_lock"] = "closed"
    assert columns.prefix(rows, 42, reader, {}) == set(map(id, rows[42:245]))
    assert columns.prefix(rows, 53, reader, {}) is None
    del rows[245]["source_lock"]
    reader.ready.remove("270")
    assert columns.prefix(rows, 42, reader, {}) == set(map(id, rows[42:270]))
    assert columns.prefix(rows, 42, reader, {id(rows[49]): {}}) is None
