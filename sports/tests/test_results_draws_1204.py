"""Reuse RNG draws only: observations, order and all published intervals stay exact."""
import itertools
import json
import random

import pytest

from sports import results_public as rp


@pytest.mark.parametrize('seed', [0, 7, 91])
@pytest.mark.parametrize('n', [2, 9, 51])
def test_cached_draws_match_original_statistics_exactly(seed, n):
    reps = 101
    rng = random.Random(seed)
    per = [[rng.uniform(-1e6, 1e6) for _ in range(i % 7)] for i in range(n)]
    ratios = [(i % 3, i % 5) for i in range(n)]
    rng = random.Random(seed)
    means, rates = [], []
    for _ in range(reps):
        pick = [rng.randrange(n) for _ in range(n)]
        values = list(itertools.chain.from_iterable(per[i] for i in pick))
        if values:
            means.append(sum(values) / len(values))
        a, b = (sum(ratios[i][j] for i in pick) for j in (0, 1))
        if b:
            rates.append(a / b)
    assert rp.ci_mean(per, reps, seed) == rp._ci_end(means, reps)
    assert rp.ci_ratio(ratios, reps, seed) == rp._ci_end(rates, reps)
    # Cached indices must never cache a previous cohort's values.
    assert rp.ci_mean([[3.0] for _ in per], reps, seed) == [3.0, 3.0]


def test_draw_cache_reuses_stream_but_is_bounded():
    rp._bootstrap_draws.cache_clear()
    first = rp._bootstrap_draws(8, 20, 7)
    assert rp._bootstrap_draws(8, 20, 7) is first
    assert rp._bootstrap_draws(500_001, 1, 7) is None
    assert rp._bootstrap_draws.cache_info().currsize == 1


def test_large_cohort_uses_identical_uncached_stream(monkeypatch):
    monkeypatch.setattr(rp, '_bootstrap_draws', lambda *a: None)
    rng = random.Random(17)
    expected = [[rng.randrange(11) for _ in range(11)] for _ in range(9)]
    assert list(rp._bootstrap_samples(11, 9, 17)) == expected


def test_entropy_seed_never_reuses_cached_draws(monkeypatch):
    def forbidden(*a):
        raise AssertionError('None must not use cached entropy')
    monkeypatch.setattr(rp, '_bootstrap_draws', forbidden)
    assert len(list(rp._bootstrap_samples(2, 3, None))) == 3


def test_mutable_seed_keeps_random_compatibility():
    seed = bytearray(b'example')
    rng = random.Random(seed)
    expected = [[rng.randrange(3) for _ in range(3)] for _ in range(4)]
    assert [list(x) for x in rp._bootstrap_samples(3, 4, seed)] == expected


def test_timing_markers_preserve_errors_and_return_values(capsys):
    assert rp._timed('nba', 'read-and-spill', lambda: 42) == 42
    with pytest.raises(ValueError, match='expected'):
        rp._timed('nfl', 'read-and-spill', lambda: (_ for _ in ()).throw(ValueError('expected')))
    marks = [json.loads(x) for x in capsys.readouterr().err.splitlines()]
    assert [x['state'] for x in marks] == ['start', 'done', 'start', 'error']
