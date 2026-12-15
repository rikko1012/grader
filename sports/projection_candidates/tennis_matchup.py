"""Registered, private singles alternatives. One joint law per event and arm.

The set model integrates over uncertain set frequencies exactly. The point
model samples uncertain serve rates before the games begin. Neither uses
the book line, the native projection or the identity of the offered side.
"""

from __future__ import annotations

import math
from collections import Counter
from functools import lru_cache
from itertools import product

import numpy as np

from forecast_feedback import opportunity as op

REGISTERED = "2026-12-15T05:01:00Z"
PROTOCOL = "921ff3d005eacf13c4574cd6a091d490e0d8dad0f57734419a6295288ef38e49"
DRAWS = 8192
SCORES = tuple((6, x) for x in range(5)) + ((7, 5), (7, 6))
SCORES += tuple((b, a) for a, b in SCORES)
MARKETS = {
    "full_game": {"games_won", "games_played", "sets_won", "sets_played", "tie_breakers_played"},
    "set1": {"games_won", "games_played"},
}
FIELDS = {
    "sets": ("set1", ("games_won", "games_played")),
    "service": (
        "full_game",
        ("service_points", "service_points_won", "return_points", "return_points_won", "points_won"),
    ),
}


def counts(arm, values, mirror):
    """Winner/loser games or wins/losses for A serving and B serving, in canonical order."""
    if any(not op.number(v) or v < 0 or not float(v).is_integer() for v in values):
        return None
    if arm == "sets":
        won, total = map(int, values)
        pair = (won, total - won)
        if pair not in SCORES:
            return None
        return pair[::-1] if mirror else pair
    if arm != "service":
        raise ValueError("unknown matchup arm")
    served, own, received, returned, won = map(int, values)
    if min(served, received) <= 0 or own > served or returned > received or own + returned != won:
        return None
    server, rival = (own, served - own), (received - returned, returned)
    return rival + server if mirror else server + rival


@lru_cache(maxsize=1)
def _paths():
    """Enumerate all completed best-of-three sequences, stopping on the second win."""
    rows = []
    for i, j in product(range(14), repeat=2):
        if (i < 7) == (j < 7):
            rows.append((i, j, -1))
        else:
            rows.extend((i, j, k) for k in range(14))
    indices = np.asarray(rows, dtype=int)
    # The last, all-zero entry is padding only and never a played set.
    return indices.T, np.asarray(SCORES + ((0, 0),), dtype=np.int16)[indices]


def _sets(observations):
    """Pólya urn predictive probabilities, including the repeat-score terms."""
    freq = Counter(observations)
    alpha = np.asarray([freq[score] + 0.5 for score in SCORES])
    n = alpha.sum()
    (i, j, k), games = _paths()
    mass = (alpha[i] / n) * ((alpha[j] + (i == j)) / (n + 1))
    mass *= np.where(k < 0, 1.0, (alpha[k] + (k == i) + (k == j)) / (n + 2))
    return games, mass, {"legal_paths": len(mass)}


def _hold(p):
    q = 1 - p
    return p**4 * (1 + 4 * q + 10 * q * q) + 20 * p**3 * q**3 * p * p / (p * p + q * q)


def _tiebreak(a, b):
    """A's probability of winning a 7-point tiebreak, given service-point rates.

    Pad through 12 points. Each player serves six times, in either starting
    order. A seventh point by either player already decides that padded prefix.
    From 6-6 each pair has one serve each. A split returns to the same state.
    """
    x = [math.comb(6, k) * a**k * (1 - a) ** (6 - k) for k in range(7)]
    y = [math.comb(6, k) * b**k * (1 - b) ** (6 - k) for k in range(7)]
    lead = sum(x[k] * sum(y[:k]) for k in range(1, 7))
    deuce = sum(u * v for u, v in zip(x, y))
    return lead + deuce * a * (1 - b) / (a * (1 - b) + (1 - a) * b)


def _service(observations, seed):
    rng = np.random.default_rng(seed)
    n = len(observations)
    # One weight per real historical match. Preserve the correlation between
    # service and return in that match, including a past head-to-head.
    weights = rng.dirichlet(np.ones(n), size=DRAWS) * n
    aw, al, bw, bl = np.einsum("ij,jk->ki", weights, np.asarray(observations, float))
    a, b = rng.beta(aw + 0.5, al + 0.5), rng.beta(bw + 0.5, bl + 0.5)
    if not np.all((a > 0) & (a < 1) & (b > 0) & (b < 1)):
        raise ValueError("degenerate service probability")
    ha, hb, tie = _hold(a), _hold(b), _tiebreak(a, b)
    serving = rng.integers(2, size=DRAWS, dtype=np.int8)
    games = np.zeros((DRAWS, 3, 2), dtype=np.int16)
    sets = np.zeros((DRAWS, 2), dtype=np.int8)
    for k in range(3):
        live = sets.max(axis=1) < 2
        for _ in range(13):
            ix = np.flatnonzero(live)
            if not len(ix):
                break
            tiebreak = (games[ix, k, 0] == 6) & (games[ix, k, 1] == 6)
            p = np.where(tiebreak, tie[ix], np.where(serving[ix] == 0, ha[ix], 1 - hb[ix]))
            winner = (rng.random(len(ix)) >= p).astype(np.int8)
            games[ix, k, winner] += 1
            # The first server of a tiebreak receives to start the next set.
            serving[ix] ^= 1
            score = games[ix, k, winner]
            done = tiebreak | ((score >= 6) & (score - games[ix, k, 1 - winner] >= 2))
            sets[ix[done], winner[done]] += 1
            live[ix[done]] = False
        if live.any():
            raise ValueError("unfinished set")
    if not (sets.max(axis=1) == 2).all():
        raise ValueError("unfinished match")
    return (
        games,
        np.full(DRAWS, 1 / DRAWS),
        {
            "draws": DRAWS,
            "seed": seed,
            "serve_point_win": [round(float(x.mean()), 6) for x in (a, b)],
            "hold_probability": [round(float(x.mean()), 6) for x in (ha, hb)],
        },
    )


def distribution(arm, events, people, event, court, before):
    """Each entry is (date, latest observation time, court proof, canonical counts, input digest)."""
    if arm not in FIELDS or len(people) != 2 or len(set(people)) != 2 or len(events) != 2:
        raise ValueError("expected one pair")
    left, right = events
    if event in left or event in right:
        raise ValueError("target must be excluded")
    cutoff = op.ts(before)
    if (court and op.ts(court[1]) > cutoff) or any(
        not cutoff - 365 * 86400 <= v[0] < v[1] <= cutoff or (v[2] and op.ts(v[2][1]) > cutoff)
        for bag in events
        for v in bag.values()
    ):
        return op.skip("unavailable_history")
    overlap = set(left) & set(right)
    if any(left[k][0] != right[k][0] or left[k][2:4] != right[k][2:4] for k in overlap):
        return op.skip("conflicting_head_to_head")
    same = [{k: v for k, v in bag.items() if court and v[2] and v[2][0] == court[0]} for bag in events]
    used = same if all(same) else events
    details = {
        "arm": arm,
        "players": people,
        "all_matches": list(map(len, events)),
        "court_matches": list(map(len, same)),
        "input_cutoff": before,
        "target_court": court,
        "conditions": "same_surface"
        if all(same)
        else "no_verified_target_surface"
        if not court
        else "missing_same_surface_history",
    }
    if not all(used):
        return op.skip("missing_" + arm + "_history", **details)
    combined = {**used[0], **used[1]}
    observations = [combined[k][3] for k in sorted(combined)]
    if arm == "sets":
        games, mass, proof = _sets(observations)
    else:
        seed = int(op.digest([PROTOCOL, event, people])[:16], 16)
        games, mass, proof = _service(observations, seed)
    if not np.all(mass >= 0) or not math.isclose(float(mass.sum()), 1.0, abs_tol=1e-10):
        raise ValueError("invalid match mass")
    totals = games.sum(axis=1)
    won = (games > games[:, :, ::-1]).sum(axis=1)
    shared = {
        ("full_game", "games_played"): totals.sum(axis=1),
        ("full_game", "sets_played"): won.sum(axis=1),
        ("full_game", "tie_breakers_played"): (games.sum(axis=2) == 13).sum(axis=1),
        ("set1", "games_played"): games[:, 0].sum(axis=1),
    }
    margins = {}
    for i, player in enumerate(people):
        values = {
            **shared,
            ("full_game", "games_won"): totals[:, i],
            ("full_game", "sets_won"): won[:, i],
            ("set1", "games_won"): games[:, 0, i],
        }
        for key, v in values.items():
            margins[player, *key] = np.bincount(v, weights=mass).tolist()
    details.update(
        proof,
        used_matches=list(map(len, used)),
        unique_matches=len(combined),
        direct_meetings=len(set(used[0]) & set(used[1])),
        history_hash=op.digest(used),
        latest_stat=op.iso(max(v[1] for bag in used for v in bag.values())),
    )
    return {"event": event, "margins": margins, "evidence": details}


def _baseline_counts(f):
    """Invert only the documented single-uniform-pseudomatch histogram."""
    if (
        f.get("distribution") != "finite-score-dirichlet"
        or type(f.get("sample")) is not int
        or f.get("stat") not in MARKETS.get(f.get("scope"), ())
    ):
        return None
    if f["scope"] == "set1":
        support = range(8) if f["stat"] == "games_won" else range(6, 14)
    elif (f.get("context_used") or {}).get("best_of") == 3:
        support = {
            "games_won": range(21),
            "games_played": range(12, 40),
            "sets_won": range(3),
            "sets_played": range(2, 4),
            "tie_breakers_played": range(4),
        }.get(f["stat"])
    else:
        return None
    if not support or f["sample"] <= 0:
        return None
    hits = []
    for side, test in (
        ("over", lambda k: k > f["line"]),
        ("under", lambda k: k < f["line"]),
        ("push", lambda k: k == f["line"]),
    ):
        p = f.get("p_" + side)
        if not op.number(p) or not 0 <= p <= 1:
            return None
        observed = p * (f["sample"] + 1) - sum(map(test, support)) / len(support)
        if abs(observed - round(observed)) > 1e-7 or round(observed) < 0:
            return None
        hits.append(round(observed))
    return hits if sum(hits) == f["sample"] else None


def project(f, result):
    if "missing" in result:
        evidence = dict(result["evidence"], baseline_observed_over_under_push=_baseline_counts(f))
        return dict(result, evidence=evidence), None
    ident = f["identity"]
    key = (ident["player_id"], f["scope"], f["stat"])
    if ident["event_id"] != result["event"] or key not in result["margins"]:
        return op.skip("wrong_event_player_or_scope"), None
    mass = result["margins"][key]
    total = math.fsum(mass)
    mean = math.fsum(k * p for k, p in enumerate(mass)) / total
    over = math.fsum(p for k, p in enumerate(mass) if k > f["line"]) / total
    under = math.fsum(p for k, p in enumerate(mass) if k < f["line"]) / total
    push = math.fsum(p for k, p in enumerate(mass) if k == f["line"]) / total
    evidence = dict(result["evidence"], baseline_observed_over_under_push=_baseline_counts(f))
    return op.estimate(mean, **evidence), (over, under, push)
