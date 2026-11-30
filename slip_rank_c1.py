"""Candidate c1 (registered 2026-11-30, research/autobuild_c1_2026_11_30/PREREG_C1.md): a MONOTONE research rank for Auto-build's NBA /
NFL / soccer / tennis legs. SHADOW ONLY: nothing here ranks a leg, builds a slip or changes a chance, side, letter, stake or record.
With AUTOBUILD_RANK_C1_LOG=1 the autobuild log writes rank_p_c1 beside the live rank_p (default off). Promoting it needs the owner.

Why: slip_quality.ranked_chance gives a research leg its sport band's settled record (sport-wide, one cell per stated-chance band,
stat:'all') shrunk by k picks toward 0.5 + (p - 0.5) * RESEARCH_WEIGHT. That is a step function of the stated chance: with the
2026-11-30 NBA bands a 0.650 leg ranks below a 0.649 leg (65%+ has won less than 60-65%) and a leg just over 60% ranks about 5
points above one just under.

c1, frozen definition (any change is a new candidate):
  1. For each band b present in table["sport_bands"][sport] (lo, hi, n, observed), the live shrunk value at the band's centre
     c_b = (lo + min(hi, 0.80)) / 2:  v_b = (n_b * observed_b + k * base(c_b)) / (n_b + k),  base(p) = 0.5 + (p - 0.5) * RESEARCH_WEIGHT,
     k = table["k"] or PRIOR_K - the same numbers ranked_chance uses.
  2. Pool-adjacent-violators over the bands in chance order, weights n_b + k: v'_b non-decreasing.
  3. c1(p) = linear interpolation of (c_b, v'_b) at the leg's ranking chance p (the same p_rank ranked_chance reads), held flat
     below the first centre and above the last. No band = the live rank's own base (identical to the live rule then).
  4. Clamped to [0.01, 0.99]; the soccer / tennis push factor (1 - p_push) applies as in make_leg; ties sort like the live rank
     (-rank, -p, key).
"""
import os

from slip_quality import PRIOR_K, RESEARCH_SPORTS, RESEARCH_WEIGHT, EXPANSION_SPORTS

CANDIDATE = "c1"
TOP_CENTRE = 0.80


def log_on():
    return os.environ.get("AUTOBUILD_RANK_C1_LOG") == "1"


def _base(p):
    return 0.5 + (p - 0.5) * RESEARCH_WEIGHT


def knots(sport, table):
    """[(centre, monotone value)] of one sport's bands, or [] when it has none."""
    bands = sorted(((table or {}).get("sport_bands") or {}).get(sport) or [], key=lambda b: b["lo"])
    k = (table or {}).get("k") or PRIOR_K
    blocks = []                                    # pool-adjacent violators: [weight, value, [centres]]
    for b in bands:
        if not b.get("n"):
            continue
        c = (b["lo"] + min(b["hi"], TOP_CENTRE)) / 2
        v = (b["n"] * b["observed"] + k * _base(c)) / (b["n"] + k)
        blocks.append([b["n"] + k, v, [c]])
        while len(blocks) > 1 and blocks[-2][1] > blocks[-1][1]:
            w2, v2, c2 = blocks.pop()
            w1, v1, c1 = blocks.pop()
            blocks.append([w1 + w2, (w1 * v1 + w2 * v2) / (w1 + w2), c1 + c2])
    return [(c, v) for w, v, cs in blocks for c in cs]


def rank_p(sport, p, p_push, table):
    """c1's ranking chance of a research leg (None for a sport the research rank does not cover or a chance that is not a number)."""
    if sport not in RESEARCH_SPORTS or not isinstance(p, (int, float)) or isinstance(p, bool):
        return None
    ks = knots(sport, table)
    if not ks:
        q = _base(p)
    elif p <= ks[0][0]:
        q = ks[0][1]
    elif p >= ks[-1][0]:
        q = ks[-1][1]
    else:
        q = ks[-1][1]
        for (c0, v0), (c1_, v1) in zip(ks, ks[1:]):
            if c0 <= p <= c1_:
                q = v0 + (v1 - v0) * ((p - c0) / (c1_ - c0) if c1_ > c0 else 0.0)
                break
    q = min(0.99, max(0.01, q))
    if sport in EXPANSION_SPORTS and isinstance(p_push, (int, float)) and 0 < p_push < 1:
        q *= 1 - p_push
    return q


def rank_leg(leg, table):
    """c1's ranking chance of one pool leg (slip_quality.make_leg's dict): research sports carry no p_raw, so the leg's own chance p is
    the p_rank the live rule reads. None for a sport c1 does not cover."""
    p = leg.get("p")
    r = rank_p(leg.get("sport"), p, leg.get("p_push"), table)
    return None if r is None else round(r, 4)
