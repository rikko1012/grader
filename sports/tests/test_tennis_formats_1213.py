"""Scoring invariants for the pre-registered short-set simulation."""

import numpy as np
import pytest

from sports.projection_candidates.tennis import Rules, Rates, simulate, summarize

RATE = Rates(0.635, 0.085, 0.027)


def test_short_set_deuce_is_a_break_point_and_one_point_decides(monkeypatch):
    # Every ordinary game reaches deuce before the receiver wins.
    # The tie-break always goes to the same player (alternating 1,2,2,2).
    class Stream:
        count = 0

        def random(self, n):
            offset = self.count % 49
            self.count += 1
            if offset < 42:
                value = 0.3 if offset % 7 < 3 else 0.9
            else:
                # Receiver wins first 6 service games. TB first server changes each set.
                serves_left = offset - 42 in (0, 3, 4)
                serve_wins = serves_left != ((self.count - 1) // 49 % 2 == 1)
                value = 0.3 if serve_wins else 0.9
            return np.full(n, value)

    monkeypatch.setattr(np.random, "default_rng", lambda seed: Stream())
    s = simulate(RATE, RATE, Rules.next_gen(), first_server=0, draws=100, max_points=147)
    assert np.all(s["sets_won"] == [3, 0])
    assert np.all(s["games_won"] == [12, 9])
    assert np.all(s["breakpoint_chances"] == [9, 9])
    assert np.all(s["breakpoints_won"] == [9, 9])
    assert np.all(s["service_points"].sum(axis=1) == 147)
    assert np.all(s["service_games"].sum(axis=1) == 18)
    assert np.all(s["tiebreaks_won"] == [3, 0])


def test_all_short_set_examples_are_possible_scores_and_research_only():
    s = simulate(RATE, RATE, Rules.next_gen(), draws=1024, seed=15)
    assert np.all(s["sets_won"].max(axis=1) == 3)
    assert np.all((s["games_played"] >= 4 * s["sets_played"]) & (s["games_played"] <= 7 * s["sets_played"]))
    assert np.all(s["games_won"].sum(axis=1) == (s["service_games"] + s["tiebreaks_won"]).sum(axis=1))
    assert np.all(
        s["games_won"]
        == s["service_games"] - s["breakpoints_won"][:, ::-1] + s["breakpoints_won"] + s["tiebreaks_won"]
    )
    assert np.all(s["service_points_won"] + s["return_points_won"][:, ::-1] == s["service_points"])
    assert np.all(s["tiebreaks_played"][:, 0] == s["tiebreaks_won"].sum(axis=1))
    assert not summarize(s, "games_played", 21)["eligible"]
    assert not summarize(s, "games_played", 21)["release_allowed"]


@pytest.mark.parametrize(
    "params",
    [
        (5, 3, 7, 3, 7, 4, False),
        (3, 3, 7, 3, 7, 4, True),
        (5, 3, 7, 3, 10, 4, True),
        (5, 6, 7, 6, 7, 4, True),
        (5, 3, 7, 3, 7, 6, True),
        (5, 6, 7, 6, 7, 6, 1),
        (3, 6, 7, 6, 7, 6, True),
        (3, 6, 7, 6, 7, 5, False),
    ],
)
def test_mixed_format_is_refused(params):
    with pytest.raises(ValueError):
        Rules(*params).validate()
