"""A slow on-demand index check must leave a tight worker time to read actual games."""
import pytest

from sports.new_sports import nhl_pp_keep as keep, price_options
from sports.tests.test_nhl_pp_marks_1231 import observe
from sports.tests.test_nhl_pp_spare_1231 import run
from sports.tests.test_nhl_pp_tight_marks_1231 import seed
from sports.tests.test_nhl_pp_turns_1230 import board, clock, db  # noqa: F401


@pytest.fixture(autouse=True)
def _three_second_turn(monkeypatch):
    monkeypatch.setenv("SPORTS_NHL_PP_LONG_0101", "0")      # these counts are what fits in the turn of before


@pytest.mark.parametrize("mark_seconds", [.011, .020, .080])
def test_tight_worker_stops_repeated_slow_marks_before_they_displace_payloads(board, clock, monkeypatch, mark_seconds):
    box, saved = seed(board, 305)
    assert len(board.offers) == 1525
    monkeypatch.setenv("SPORTS_NHL_PP_TIGHT_MARKS_1231", "1")
    monkeypatch.setenv("SPORTS_NHL_PP_DUE_ORDER_1231", "1")

    def trial(enabled):
        for path, raw in saved.items():
            path.write_bytes(raw)
        early, due, detached = [], [], []
        detach = keep.Kept.detach

        def finish(reader, **kwargs):
            detached.append(clock[0])
            return detach(reader, **kwargs)

        def delay(con, sql, args):
            assert con.in_transaction
            if clock[0] < 1.5:
                # 170 skaters x five markets proven before the comparison stop.
                early.extend(args)
                clock[0] += 1.500001 / 170 * len(args)
            else:
                # The ordinary turn ends before detached cache maintenance.
                if not detached:
                    due.append(len(args))
                clock[0] += mark_seconds

        with monkeypatch.context() as mp:
            mp.setenv("SPORTS_NHL_PP_WORKER_DUE_1231", enabled)
            mp.setattr(keep.Kept, "detach", finish)
            observe(mp, box, delay)
            rows, counts, _ = run(board, mp, delay=.010)
        assert len(early) == 170 and not counts.get("nhl_pp_spare_rows")
        return rows, price_options._encode(board.doc["research_prices"]), counts, detached[0], due

    expected, payload, baseline, _, _ = trial("0")
    actual, data, counts, elapsed, late = trial("1")
    assert counts["nhl_pp_sent_logs"] == baseline["nhl_pp_sent_logs"] == 1525
    assert actual == expected and data == payload
    assert late == [1] and board.read
    assert not counts.get("nhl_pp_finish_ms") and elapsed < 3.
