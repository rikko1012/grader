"""Exact cluster draws, confidence intervals and a warm SQLite reduction."""
import itertools
import json
import random
from contextlib import closing

import pytest

from sports import config, results_cache as rc, results_public as rp


def draws(n, reps, seed):
    rng = random.Random(seed)
    for _ in range(reps):
        yield [rng.randrange(n) for _ in range(n)]


def mean(per, reps=1000, seed=7):
    if len(per) < 2:
        return None
    vals = []
    for pick in draws(len(per), reps, seed):
        v = list(itertools.chain.from_iterable(per[i] for i in pick))
        if v:
            vals.append(sum(v) / len(v))
    return rp._ci_end(vals, reps)


def ratio(per, reps=1000, seed=7):
    if len(per) < 2:
        return None
    vals = []
    for pick in draws(len(per), reps, seed):
        a = b = 0
        for i in pick:
            x, y = per[i]
            a += x
            b += y
        if b:
            vals.append(a / b)
    return rp._ci_end(vals, reps)


@pytest.mark.parametrize("n", [1, 2, 3, 7, 8, 9, 255, 256, 257, 499, 500, 501, 1024, 1025, 65536, 65537])
def test_every_rng_index_matches_native_randrange(n):
    reps = 29 if n < 2048 else 2
    for seed in (7, 0, b"games"):
        want = draws(n, reps, seed)
        for got, expected in zip(rp._bootstrap_samples(n, reps, seed), want, strict=True):
            assert list(got) == expected


def test_draw_bank_stays_bounded_and_fallback_is_identical(monkeypatch):
    rp._bootstrap_draws.cache_clear()
    bank = rp._bootstrap_draws(1000, 1000, 7)
    assert memoryview(bank).nbytes <= 2_000_000
    assert rp._bootstrap_draws(1001, 1000, 7) is None
    assert rp._bootstrap_draws.cache_info().maxsize == 1
    # Subclasses with a different integer implementation keep native calls.
    class Fixed(random.Random):
        def _randbelow(self, n):
            return n - 1
    with monkeypatch.context() as mp:
        mp.setattr(rp.random, "Random", Fixed)
        assert list(rp._bootstrap_draws(9, 4, "mixed")) == [8] * 36
    rp._bootstrap_draws.cache_clear()


@pytest.mark.parametrize("n", [2, 7, 16, 131, 1024, 1025])
def test_intervals_preserve_every_observation_and_order(n, monkeypatch):
    # Compare every unrounded draw, including order-sensitive cancellation,
    # missing values, uneven sizes, negative numerators and empty groups.
    monkeypatch.setattr(rp, "_ci_end", lambda vals, reps: vals)
    group = [[1e15, i / 11, -1e15, -0.001] * (i % 3) for i in range(n)]
    per = [(i % 4 - 2, i % 5) for i in range(n)]
    for seed in (7, bytearray(b"mutable")):
        assert rp.ci_mean(group, 53, seed) == mean(group, 53, seed)
        assert rp.ci_ratio(per, 53, seed) == ratio(per, 53, seed)
    mixed = [(1e16, 3), (0.25, 1), (-1e16, 5)]
    assert rp.ci_ratio(mixed, 89, 3) == ratio(mixed, 89, 3)
    assert rp.ci_ratio([(1, 0)] * n, 8, 1) == []
    assert rp.ci_mean([[]] * n, 8, 1) == []


def test_warm_reduction_report_bytes_records_and_chunk_identity(tmp_path, monkeypatch):
    from sports.tests.test_sports_jobs_1108 import _hand_rows

    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    now = "2026-12-27T00:21:20Z"
    code = rc._code()
    with closing(rc._open()) as cc:
        for g in range(2):
            rows = _hand_rows(g)
            for row in rows:
                row["event_id"] += f"-part-{g}"
            reduced = rc._pack(rc.reduce_rows("nba", rows))
            cc.execute("INSERT INTO entry(lg,bkey,ctx,sig,fp,n,made_at,data) VALUES (?,?,?,?,?,?,?,?)",
                       ("nba", str(g), code, "sig", "fp", len(rows), 1.0, reduced))

        def records():
            return cc.execute("SELECT * FROM entry ORDER BY id").fetchall()

        def build():
            return rp.league_block(None, "nba", now, None, prepared=lambda sp: rc.assemble(sp, [1, 2]))

        saved = records()
        actual = build()
        with monkeypatch.context() as mp:
            mp.setattr(rp, "ci_mean", mean)
            mp.setattr(rp, "ci_ratio", ratio)
            assert rc._code() == code
            expected = build()
        assert actual["head_to_head"]["rows"] and actual["recent"]
        assert json.dumps(actual).encode() == json.dumps(expected).encode()
        assert records() == saved
