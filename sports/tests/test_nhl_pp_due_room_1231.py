"""New full games keep their bytes, even after repeated box commits."""
import pytest
from datetime import timedelta

from offer_contracts import new_sports_prices as wire
from sports.new_sports import member_research as mr, nhl_pp_turns as turns, price_options, store
from sports.tests.test_nhl_pp_marks_1231 import observe
from sports.tests.test_nhl_pp_tight_marks_1231 import seed
from sports.tests.test_nhl_pp_turns_1230 import NOW, board, clock, db  # noqa: F401


@pytest.fixture(autouse=True)
def _three_second_turn(monkeypatch):
    monkeypatch.setenv("SPORTS_NHL_PP_LONG_0101", "0")      # these counts are what fits in the turn of before


def test_forty_new_full_games_survive_five_small_room_passes(board, clock, monkeypatch):
    box, _ = seed(board, 305)
    full = [o["offer_id"] for o in board.offers if o["scope"] == "full_game"]
    new = set(full[::27][:40])
    assert len(full) == 1074 and len(new) == 40
    assert len(board.work(0, [o for o in board.offers if o["offer_id"] not in new])) == 1485
    attach, history = price_options.attach, mr.attach

    def worker(*args, **kwargs):
        return attach(*args, **dict(kwargs, seconds=50., nhl_spare_until=12.))

    def limited(directory, sport, rows, now, room, seconds, **kwargs):
        return history(directory, sport, rows, now, min(room, 370_000), seconds, **kwargs)

    def delay(con, sql, args):
        clock[0] += 1.500001 / 170 * len(args) if clock[0] < 1.5 else .002

    observe(monkeypatch, box, delay)
    monkeypatch.setattr(price_options, "attach", worker)
    monkeypatch.setattr(mr, "attach", limited)
    monkeypatch.setattr(mr, "process_time", lambda: clock[0] * .1)
    # Scale the reservation to the fixture's one-game logs.
    monkeypatch.setattr(turns, "BYTES", 420)
    monkeypatch.setattr(turns, "DUE_BYTES", 506)
    board.price = .005
    for n in range(1, 6):
        at = NOW + timedelta(seconds=90 * n - 10)
        store.coverage(box, f"20250204{n:02d}", at.isoformat(), 40)
        linked = board.work(90 * n)
        assert len(new & linked) == 40
        assert len(set(full) & linked) == 1074
        assert len(linked) >= 1524


def test_new_full_games_after_the_first_48_keep_room_until_their_turn(tmp_path):
    def row(i):
        return dict(_ladder_key=f"{i:016x}" * 2, offer=dict(player_id=str(i), scope="full_game",
                    start=wire.iso(NOW.timestamp() + 7200)))

    queue = turns.Turns(tmp_path, NOW.isoformat())
    pending = [row(i) for i in range(450)]
    new = [row(i) for i in range(450, 490)]
    checks = {r["_ladder_key"] for r in pending}
    ordered = queue.order(new + pending, set(), lambda o: None, checks)
    assert ordered == pending + new
    assert queue.held() == (turns.FULL + len(new)) * 2048
    for r in ordered[:len(pending) + 1]:
        queue.turn(r)
    assert queue.held() == len(new) * 2048
    queue.turn(new[1])
    assert queue.held() == (len(new) - 1) * 2048
    queue.order(new + pending, set(), lambda o: None)
    assert queue.held() == turns.FULL * 1700
