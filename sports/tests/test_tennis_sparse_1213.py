"""The independent larger-cohort fit has to reproduce the registered objective."""

import numpy as np
import pytest
from sports.projection_candidates import tennis_fit as tf

PARAMS = dict(competition="atp_challenger", surface="Hard", fitted_at="2026-12-14T00:00:00Z")
CTX = dict(
    competition="atp_challenger",
    surface="Hard",
    context_known_at="2026-12-14T00:15:00Z",
    forecast_at="2026-12-14T00:20:00Z",
    start_at="2026-12-14T03:20:00Z",
)


def observations(n=16):
    return [
        dict(
            competition=PARAMS["competition"],
            surface=PARAMS["surface"],
            known_at="2026-11-15T09:00:00Z",
            surface_known_at="2026-12-13T14:00:00Z",
            start_at="2026-11-15T03:25:00Z",
            event_id=f"game:{i}",
            player_id=f"p{a}",
            opponent_id=f"p{b}",
            service_points=75 + i % 4,
            service_points_won=39 + a % 10,
            aces=a % 6,
            double_faults=b % 5,
        )
        for i in range(n)
        for a, b in ((i, (i + 1) % n), ((i + 1) % n, i))
    ]


@pytest.mark.parametrize("zero", [False, True])
def test_same_estimator(zero):
    data = observations()
    if zero:
        for r in data:
            r["aces"] = r["double_faults"] = 0
    ref = tf.fit(data, **PARAMS)
    other = tf.fit_large(data, **PARAMS)
    assert ref["training_sha256"] == other["training_sha256"]
    assert ref["sha256"] != other["sha256"]
    assert ref["version"] == "tennis-point-matchup-1"
    assert other["version"] == "tennis-point-matchup-1-cg1"
    assert not other["release_allowed"]
    for target in ("serve", "ace_given_win", "fault_given_loss"):
        np.testing.assert_allclose(ref[target], other[target], rtol=1e-6, atol=1e-6)
    assert other == tf.fit_large(list(reversed(data)), **PARAMS)


def test_all_players_with_bounded_memory(monkeypatch):
    data = observations(500)
    with pytest.raises(ValueError, match="matrix size"):
        tf.fit(data, **PARAMS)

    def is_dense(*args, **kwargs):
        raise AssertionError("no dense solver")

    monkeypatch.setattr(np.linalg, "solve", is_dense)
    model = tf.fit_large(data, **PARAMS)
    assert len(model["players"]) == 500 and model["events"] == 500
    assert tf.matchup(model, "p9", "p3", **CTX) != tf.matchup(model, "p9", "p5", **CTX)
    with pytest.raises(ValueError):
        tf.matchup(model, "p9", "missing", **CTX)
    model["players"][0] = "missing"
    with pytest.raises(ValueError):
        tf.matchup(model, "p9", "p3", **CTX)


@pytest.mark.parametrize(
    "field,bad",
    [
        ("player_id", None),
        ("opponent_id", "p42"),
        ("surface_known_at", "2026-12-14T03:27:00Z"),
        ("surface", "Grass"),
        ("competition", "wta125"),
        ("aces", 999),
        ("double_faults", -1),
        ("service_points", 0),
        ("service_points_won", 45.2),
        ("known_at", "2026-11-15T02:00:00Z"),
        ("event_id", ""),
        ("player_id", ""),
        ("start_at", "2026-11-15T03:26:00Z"),
    ],
)
def test_guard_parity(field, bad):
    data = observations()
    data[0][field] = bad
    with pytest.raises(ValueError):
        tf.fit_large(data, **PARAMS)


def test_no_cross_date():
    data = observations()
    modified = dict(PARAMS, fitted_at="2026-12-13T14:02:00Z")
    with pytest.raises(ValueError):
        tf.fit_large(data, **modified)
    data[0]["start_at"] = data[1]["start_at"] = "2026-06-01T00:00:00Z"
    with pytest.raises(ValueError):
        tf.fit_large(data, **PARAMS)


def test_same_draws_for_full_and_set_scopes():
    import numpy as np
    from sports.projection_candidates.tennis import Rules, simulate

    model = tf.fit_large(observations(), **PARAMS)
    a = tf.matchup(model, "p1", "p2", **CTX)
    b = tf.matchup(model, "p2", "p1", **CTX)
    for rules in (Rules(3, 6, 7, 6, 7), Rules.next_gen()):
        base = simulate(a, b, rules, draws=200, seed=4242)
        extra = simulate(a, b, rules, draws=200, seed=4242, capture_sets=True)
        for k in base:
            np.testing.assert_array_equal(base[k], extra[k])
        for ix in (1, 2):
            played = extra[f"set{ix}:games_played"]
            won = extra[f"set{ix}:games_won"]
            np.testing.assert_array_equal(played[:, 0], played[:, 1])
            np.testing.assert_array_equal(won.sum(axis=1), played[:, 0])
            assert (won.min(axis=1) < won.max(axis=1)).all()
            assert np.min(won.max(axis=1)) >= rules.games_to_win
        two = extra["set1:games_played"] + extra["set2:games_played"]
        np.testing.assert_array_equal(two == extra["games_played"], extra["sets_played"] == 2)
