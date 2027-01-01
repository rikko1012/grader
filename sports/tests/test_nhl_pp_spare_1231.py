"""A large cold worker slate can finish only in the unused form window."""
import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import member_research as mr, price_options
from sports.tests.test_nhl_pp_turns_1230 import NOW, SKATERS, board, clock, db  # noqa: F401
from sports.tests.test_pp_nhl_period_research_1226 import rows


@pytest.fixture(autouse=True)
def _three_second_turn(monkeypatch):
    monkeypatch.setenv("SPORTS_NHL_PP_LONG_0101", "0")      # these counts are what fits in the turn of before

SWITCH = "SPORTS_NHL_PP_SPARE_1231"


def run(board, monkeypatch, *, until=12., seconds=50., rate=.1, count=None, on=True, delay=.074,
        limited=False):
    # The real resolver, databases and publication envelope. The two clocks
    # can advance independently like the low-CPU, high-I/O worker samples.
    attach = price_options.attach
    with monkeypatch.context() as m:
        def worker(*args, **kwargs):
            kwargs.update(seconds=seconds)
            if limited:
                args = (*args[:3], wire.MAX_WIRE + 1024)
            if until is not None:
                kwargs.update(nhl_spare_until=until)
            return attach(*args, **kwargs)
        m.setattr(price_options, "attach", worker)
        m.setenv(SWITCH, "1" if on else "0")
        m.setattr(mr, "process_time", lambda: board.clock[0] * rate)
        board.price = delay
        board.work(0, board.offers[:count])
        result = {r["offer"]["offer_id"]: r for r in rows(board.doc, NOW)}
        return result, board.doc["counts"], board.clock[0]


def test_cold_ladder_matches_the_identical_fast_publication(board, monkeypatch):
    slow, stats, wall = run(board, monkeypatch)
    assert 6.5 < wall < 7 and stats["nhl_pp_spare_rows"] > 0
    assert sum("research_log" in r for r in slow.values()) == len(board.offers)
    assert len(board.read) == SKATERS
    quick, stats, _ = run(board, monkeypatch, on=False, delay=0.)
    assert slow == quick and not stats.get("nhl_pp_spare_rows")


@pytest.mark.parametrize("options", [{"on": False}, {"until": None}, {"until": 3.},
                                     {"seconds": 6.}, {"rate": 1.}, {"count": 390}, {"limited": True}])
def test_original_cutoff_when_no_job_room_or_cpu(board, monkeypatch, options):
    records, stats, wall = run(board, monkeypatch, **options)
    assert wall <= 3.08 and not stats.get("nhl_pp_spare_rows")
    assert 0 < sum("research_log" in r for r in records.values()) < len(records)


@pytest.mark.parametrize("options,limit", [({"until": 4.75}, 4.75), ({"seconds": 8.}, 5.),
                                          ({"rate": .52}, 5.4), ({"delay": .15}, 8.)])
def test_stop_on_shared_or_local_clock_and_cpu(board, monkeypatch, options, limit):
    _, stats, wall = run(board, monkeypatch, **options)
    assert stats["nhl_pp_spare_rows"] and 3.2 < wall <= limit + options.get("delay", .074)
    assert stats["nhl_pp_time_deferred"] > 0


def test_quick_needs_no_extra_time_or_different_offer(board, monkeypatch):
    got, stats, wall = run(board, monkeypatch, delay=.005)
    assert not stats.get("nhl_pp_spare_rows") and wall < 3
    assert len(got) == len(board.offers)
    assert all(r["offer"]["platform"] == wire.PP for r in got.values())
