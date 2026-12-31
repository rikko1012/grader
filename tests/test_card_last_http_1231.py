"""last-1231 over the real handler: every sport's card has one kept answer, not only the NBA and NFL ones."""
import threading

import pytest

import card_ready as cr
from tests.test_cards_ready_1222 import cards, env, every_prop_graded, raw, still  # noqa: F401


@pytest.mark.parametrize("sport", ["cs2", "lol"])
def test_a_card_answers_while_its_board_is_graded_again(env, monkeypatch, sport):  # noqa: F811
    grades = every_prop_graded(monkeypatch)
    key = cards(env, sport, 1)[0]
    path = "line?sport={}&book={}&id={}".format(*key)
    status, first, _ = raw(env, path)
    assert status == 200 and cr._LAST.get(key) is not None
    make, hold, started = grades._make, threading.Event(), threading.Event()

    def blocked(*a, **k):
        started.set()
        assert hold.wait(60)
        return make(*a, **k)
    monkeypatch.setattr(grades, "_make", blocked)
    grades._OUT[sport, None]["funding"] = {"donor_until": 1.}
    assert grades.regrading(sport)
    out = []
    member = threading.Thread(target=lambda: out.append(raw(env, path)), daemon=True)
    try:
        member.start()
        member.join(30)
        assert started.is_set() and not hold.is_set()
        assert out and out[0][:2] == (200, first) and cr.STATS["last_served"] == 1
        assert raw(env, path, user=None)[0] != 200                   # a visitor never gets it
        research = raw(env, "player-research" + path[4:])
        assert research[0] == 200 and cr.STATS["last_served"] == 2 and not hold.is_set()
    finally:
        hold.set()
        member.join(30)
        for _ in range(600):
            if not cr._FLIGHTS:
                break
            threading.Event().wait(.05)
    assert not grades.regrading(sport)
    assert raw(env, path)[0] == 200 and cr.STATS["last_served"] == 2
