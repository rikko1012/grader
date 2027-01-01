"""An oversized cold PrizePicks worker pass may use a small part of its own spare time."""
import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import member_research as mr, price_options
from sports.tests import test_nhl_pp_turns_1230 as turns
from sports.tests.test_nhl_pp_turns_1230 import clock, db  # noqa: F401


@pytest.fixture(autouse=True)
def _three_second_turn(monkeypatch):
    monkeypatch.setenv("SPORTS_NHL_PP_LONG_0101", "0")      # these counts are what fits in the turn of before

SWITCH = "SPORTS_NHL_PP_COLD_SPARE_1231"


@pytest.fixture
def slate(db, clock, monkeypatch):
    # Real identity joins, pinned history, split details and PP envelopes.
    # The first 86 skaters have one full game only, so a slow start can
    # reach just twenty verified rows by the ordinary three-second cutoff.
    monkeypatch.setattr(turns, "SKATERS", 410)
    board = turns.Board(db, monkeypatch, clock)
    full, periods = [], []
    for i in range(410):
        base, *first = board.offers[5*i:5*i+5]
        full.append(base)
        if i >= 86:
            for j, stat in enumerate(("assists", "points", "shots_on_goal"), 1):
                if i == 86 and j == 3:
                    continue
                full.append(dict(base, stat=stat, label=stat.replace("_", " ").title(),
                                 offer_id=str(30000 + i*10 + j)))
        if i >= 58:
            periods.extend(first[:1 if i == 58 else 2])
    assert len(full) == 1381 and len(periods) == 703
    board.offers = full + periods
    return board


def run(board, monkeypatch, *, at=0, delay=.1, rate=.1, until=12., seconds=50.,
        disabled=None, tight=False, offers=None):
    attach = price_options.attach
    with monkeypatch.context() as patch:
        def worker(*args, **kwargs):
            if tight:
                args = (*args[:3], wire.MAX_WIRE + 1024)
            return attach(*args, **dict(kwargs, seconds=seconds, nhl_spare_until=until))
        patch.setattr(price_options, "attach", worker)
        patch.setattr(mr, "process_time", lambda: board.clock[0] * rate)
        if disabled:
            patch.setenv(disabled, "0")
        board.price = delay
        shown = board.work(at, offers)
        return shown, board.doc["counts"], board.clock[0]


def test_cold_recovery_three_passes(slate, monkeypatch):
    seen = set()
    for at in (0, 90, 180):
        shown, counts, wall = run(slate, monkeypatch, at=at)
        assert counts["nhl_pp_candidates"] == len(slate.shown) == 2084
        assert counts["nhl_pp_1p_candidates"] == 703
        assert 4.49 <= wall < 4.61 and counts["nhl_pp_spare_rows"] > 0
        assert seen < shown and counts["nhl_pp_sent_logs"] == len(shown)
        assert all(not r.get("forecast") for r in slate.shown.values())
        seen = shown
    # A quick ordinary run at the same quote time must publish identical
    # offers, locks and logs for every verified row from the slow pass.
    before = slate.shown
    complete, _, _ = run(slate, monkeypatch, at=180, disabled=SWITCH, delay=0.)
    assert seen < complete
    assert all(before[key] == slate.shown[key] for key in seen)
    assert all(r["offer"] == slate.shown[key]["offer"] for key, r in before.items())


def test_cold_twenty_logs_and_short_shared_window(slate, monkeypatch):
    shown, counts, wall = run(slate, monkeypatch, delay=.15, until=3.55)
    assert counts["nhl_pp_spare_rows"] > 0 and 3.55 <= wall <= 3.70
    assert 20 < len(shown) < 26


@pytest.mark.parametrize("options,cap", [({"seconds": 7.}, 4.), ({"rate": .75}, 2.75 / .75)])
def test_spare_stops_for_publication_or_cpu(slate, monkeypatch, options, cap):
    _, counts, wall = run(slate, monkeypatch, **options)
    assert counts["nhl_pp_spare_rows"] > 0 and cap <= wall <= cap + .101


@pytest.mark.parametrize("options", [
    {"disabled": SWITCH}, {"disabled": "SPORTS_NHL_PP_SPARE_1231"},
    {"until": None}, {"until": 3.}, {"seconds": 6.}, {"tight": True},
    {"rate": 1.}, {"delay": .25},
])
def test_no_cold_turn_without_progress_or_worker_room(slate, monkeypatch, options):
    shown, counts, wall = run(slate, monkeypatch, **options)
    assert 3. <= wall <= 3.11 and not counts.get("nhl_pp_spare_rows")
    assert 0 < len(shown) <= 31


@pytest.mark.parametrize("kept", [1042, 1563, 1875, 1876, 1950])
def test_partially_kept_pass_stays_bounded(slate, monkeypatch, kept):
    seeded, _, _ = run(slate, monkeypatch, offers=slate.offers[:kept], delay=0.)
    assert len(seeded) == kept
    shown, counts, wall = run(slate, monkeypatch, at=90)
    assert counts["nhl_pp_fact_hits"] == kept and seeded <= shown
    assert wall <= 4.61
    if kept >= 1876:  # 90% of the 2084 lines are already present.
        assert wall <= 3.11 and not counts.get("nhl_pp_spare_rows")
    else:
        assert counts.get("nhl_pp_spare_rows") and wall >= 4.49


@pytest.mark.parametrize("limits,cap", [({"until": 3.5}, 3.5), ({"rate": .75}, 2.75 / .75)])
def test_partially_kept_respects_short_worker_window(slate, monkeypatch, limits, cap):
    seeded, _, _ = run(slate, monkeypatch, offers=slate.offers[:1042], delay=0.)
    shown, counts, wall = run(slate, monkeypatch, at=90, **limits)
    assert len(seeded) == 1042 and seeded <= shown
    assert counts["nhl_pp_spare_rows"] and cap <= wall <= cap + .101
