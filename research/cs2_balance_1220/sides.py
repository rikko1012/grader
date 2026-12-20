"""cs2-balance-1220: the live side / chance functions (PREREG section 2), shared by checks.py and score.py."""
from __future__ import annotations

import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, REPO)

import grader  # noqa: E402
import perf  # noqa: E402

C = 1.4756515691194962
CAP = (0.22, 0.78)
_HS = {}


def kills_three(lam, line):
    return grader.p_three(line, lam, C * math.sqrt(max(lam, 1.0)))


def hs_three(lam_k, hpk, line):
    key = (round(lam_k, 9), round(hpk, 9), line)
    v = _HS.get(key)
    if v is None:
        pmf = perf.hs_pmf(lam_k, "12", hpk, 100.0, c=C)
        o = sum(p for y, p in pmf.items() if y > line)
        u = sum(p for y, p in pmf.items() if y < line)
        v = _HS[key] = (o, u, max(0.0, 1.0 - o - u))
    return v


def three(prop, lam_k, hpk, line):
    return kills_three(lam_k, line) if prop == "kills" else hs_three(lam_k, hpk, line)


def side(prop, lam_k, hpk, line):
    """'More' / 'Less' / None (exact tie)."""
    o, u, _ = three(prop, lam_k, hpk, line)
    if o > u:
        return "More"
    if u > o:
        return "Less"
    return None


def chance(prop, lam_k, hpk, line, pick):
    """Stated chance of `pick` given no push (kills inside the 22-78% cap)."""
    o, u, _ = three(prop, lam_k, hpk, line)
    p = o / (o + u) if o + u > 0 else 0.5
    if prop == "kills":
        p = min(CAP[1], max(CAP[0], p))
    return p if pick == "More" else 1 - p
