"""Only the worker may recheck a larger committed tail on the ordinary clock."""
import pytest

from sports.new_sports import nhl_pp_keep as keep, price_options, store
from sports.tests.test_nhl_pp_keep_1227 import sql
from sports.tests.test_nhl_pp_marks_1231 import observe
from sports.tests.test_nhl_pp_spare_1231 import run
from sports.tests.test_nhl_pp_tight_marks_1231 import replay, seed
from sports.tests.test_nhl_pp_turns_1230 import NOW, board, clock, db  # noqa: F401


@pytest.fixture(autouse=True)
def _three_second_turn(monkeypatch):
    monkeypatch.setenv("SPORTS_NHL_PP_LONG_0101", "0")      # these counts are what fits in the turn of before

SWITCH = "SPORTS_NHL_PP_WORKER_DUE_1231"


def test_slow_pages_can_still_finish_on_the_same_ordinary_clock(board, clock, monkeypatch):
    source = seed(board, 305)
    expected, payload, _, _, _ = replay(board, monkeypatch, source)
    lookup = keep.Kept.lookup

    def charge(reader, *args, **kwargs):
        clock[0] += .00024
        return lookup(reader, *args, **kwargs)

    monkeypatch.setattr(keep.Kept, "lookup", charge)
    slow = dict(lag=.00845, per_player=True, delay=.63)
    monkeypatch.setenv(SWITCH, "0")
    _, _, old, _, _ = replay(board, monkeypatch, source, **slow)
    assert old["nhl_pp_facts_waiting"] == 635 and old["nhl_pp_sent_logs"] < 1000
    monkeypatch.setenv(SWITCH, "1")
    actual, data, counts, wall, calls = replay(board, monkeypatch, source, **slow)
    assert actual == expected and data == payload
    assert counts["nhl_pp_fact_hits"] == counts["nhl_pp_sent_logs"] == 1525
    assert counts["nhl_pp_1p_sent_logs"] == 451 and not board.read
    assert not counts["nhl_pp_facts_waiting"] and not counts.get("nhl_pp_spare_rows")
    assert not counts.get("nhl_pp_finish_ms") and sum(calls) == 305 and 2.9 < wall < 3.
    # No worker signal, or an unchecked split, must retain the original route.
    assert replay(board, monkeypatch, source, until=None, **slow)[2]["nhl_pp_fact_hits"] == 890
    store.coverage(board.db / "splits" / "history.db", "2025020412", NOW.isoformat(), 40)
    assert replay(board, monkeypatch, source, **slow)[2]["nhl_pp_fact_hits"] == 890


def test_removed_skater_in_unchecked_tail_cannot_inherit_a_log(board, monkeypatch):
    source = seed(board, 305)
    sql(source[0], ("DELETE FROM observations WHERE player=?", ("nhl:nhl:4304",)))
    expected, payload, _, _, _ = replay(board, monkeypatch, source, delay=0)
    actual, data, counts, _, _ = replay(board, monkeypatch, source, lag=.00845, per_player=True, delay=0)
    assert board.read == ["nhl:nhl:4304"]
    assert actual == expected and data == payload and counts["nhl_pp_sent_logs"] == 1520
    assert all("research_log" not in actual[o["offer_id"]] for o in board.offers[-5:])


@pytest.fixture
def expiry(board, clock, monkeypatch):
    source = seed(board, 130)
    expected, payload, _, _, _ = replay(board, monkeypatch, source)
    box, saved = source
    lookup = keep.Kept.lookup

    def trial(*, between=False, enabled=True, **options):
        for p, raw in saved.items():
            p.write_bytes(raw)

        def delay(con, sql, args):
            # 104 verified skaters by the comparison stop. The 19th on-demand
            # read starts at 2.94s and finishes at 3.02s, too late to accept.
            clock[0] += 1.500001 / 104 * len(args) if clock[0] < 1.5 else .08

        def charged(reader, *args, **kwargs):
            result = lookup(reader, *args, **kwargs)
            if between and reader.hits == 610 and clock[0] < 3:
                clock[0] = 3.
            return result

        with monkeypatch.context() as m:
            m.setenv(SWITCH, str(int(enabled)))
            observe(m, box, delay)
            m.setattr(keep.Kept, "lookup", charged)
            rows, counts, wall = run(board, m, delay=.01, **options)
        assert counts["nhl_pp_fact_hits"] == 610
        missing = {k for k, row in rows.items() if "research_log" not in row}
        assert rows.keys() == expected.keys() and all(rows[k] == expected[k] for k in rows.keys() - missing)
        if not missing:
            assert price_options._encode(board.doc["research_prices"]) == payload
        return counts, missing, wall

    return trial


def test_spare_turns_recover_only_the_rows_after_a_blocking_mark(expiry, board):
    old, missing, _ = expiry(enabled=False)
    assert old["nhl_pp_sent_logs"] == 610 and len(missing) == 40 and not board.read
    counts, missing, wall = expiry()
    assert missing == {"21220"} and counts["nhl_pp_sent_logs"] == 649
    assert counts["nhl_pp_time_deferred"] == 1 and counts["nhl_pp_spare_rows"] == 39
    assert len(board.read) == 8 and 3 < wall < 4
    counts, missing, wall = expiry(between=True)
    assert not missing and counts["nhl_pp_sent_logs"] == 650 and 3 < wall < 4
    assert counts["nhl_pp_spare_rows"] == 40 and not counts.get("nhl_pp_time_deferred")


@pytest.mark.parametrize("options", [{"until": 3.}, {"rate": 1.}])
def test_no_new_turn_after_wall_or_cpu_stop(expiry, board, options):
    counts, missing, wall = expiry(**options)
    assert not counts.get("nhl_pp_spare_rows") and not board.read and 3. <= wall < 3.08
    assert counts["nhl_pp_sent_logs"] == 610 and counts["nhl_pp_time_deferred"] == len(missing) == 40
