"""Project a complete distribution from independent observations at their OWN lines.

This estimates a distribution, never a price members could obtain at another
threshold. One correlated book family has one vote. The unpriced path still
combines the player's statistical forecast with the rotation or volume law.
"""
from collections import defaultdict
import math
from statistics import median

from . import book_rules, market_input as mi, market_snapshot as ms

PROTOCOL = "a5868373acf3238dc960daa9b7c831d2f4e66d14132878a2353234525840dc22"
REGISTERED = "2026-12-17T13:12:48Z"
STATS = {"nba": frozenset(("points", "assists", "rebounds", "threes")),
         "nfl": frozenset(("rec", "rec_yds", "pass_yds", "rush_yds", "rush_att"))}


def _market(terms, line):
    return ms.Market(terms["league"], terms["event_id"], terms["player_id"],
                     terms["stat"], terms["scope"], line, terms["variant"], terms["rule_version"])


def observations(target, constituents, at, start):
    """Collapse revisions *before* choosing a line. Use the existing book checks."""
    mi.reference(target, (), at, start)  # checks clocks, identity and target terms
    if (target.get("variant") not in ("standard", "balanced") or target["scope"] != "full_game"
            or target["stat"] not in STATS.get(target["league"], ())):
        raise ValueError("unsupported target")
    at = mi.instant(at)
    scope = mi._identity(target)[:-1]
    by_source = defaultdict(list)
    blocked = set()
    alternates = defaultdict(list)
    for item in constituents:
        src = item.get("source")
        if not ms.present(src):
            continue
        book = book_rules.base_book(src)
        terms = item.get("quote")
        if not isinstance(terms, dict) or terms.get("platform") != src:
            blocked.add(book)
            continue
        if mi._identity(terms)[:-1] != scope:
            continue
        known = mi.instant(terms.get("known_at"))
        if known is None:
            blocked.add(book)
            continue
        if known > at:
            continue
        line = terms.get("line")
        if (not ms.finite(line) or not float(2 * line).is_integer() or
                terms.get("variant") not in ("main", "alternate")):
            blocked.add(book)
            continue
        quote = mi._exact(target["league"], _market(target, line), src, terms)
        if terms["variant"] == "alternate":
            # A withdrawal at the same threshold can supersede an old main.
            # The capture adapter removes only independently verified products.
            alternates[book].append(quote)
            continue
        if not ms.finite(quote.checked):
            blocked.add(book)
            continue
        by_source[book].append(quote)
    chosen = {}
    for book in sorted(set(by_source) - blocked):
        history = by_source[book]
        newest = max(q.checked for q in history)
        current = [q for q in history if q.checked == newest]
        if len({q.key.line for q in current}) != 1:
            continue
        key = current[0].key
        same_line = [q for q in alternates[book] if q.key.line == key.line]
        proof = ms.consensus(key, target["platform"], at, current + same_line)
        if not proof.prices:
            continue
        family, source, probability, checked, available, until = proof.prices[0]
        record = (family, source, key.line, probability, checked, available, until)
        if family not in chosen or (-checked, source) < (-chosen[family][4], chosen[family][1]):
            chosen[family] = record
    return [chosen[name] for name in sorted(chosen)]


def _pmf(values, lo):
    import numpy as np
    v = np.asarray(values, dtype=float)
    if (type(lo) is not int or not -1000 <= lo <= 1000 or v.ndim != 1 or not 1 < len(v) <= 2048
            or not np.isfinite(v).all() or v.min() < -1e-12 or abs(v.sum() - 1.) > 1e-6):
        raise ValueError("invalid mass")
    v = np.maximum(0., v)
    return v / v.sum()


def _prior(plain, lo, role):
    import numpy as np
    p = _pmf(plain, lo)
    if role is None:
        return p, lo
    other, low = role
    q = _pmf(other, low)
    a, b = min(lo, low), max(lo + len(p), low + len(q))
    mixed = np.zeros(b-a)
    mixed[lo-a:lo-a+len(p)] += .5 * p
    mixed[low-a:low-a+len(q)] += .5 * q
    return mixed, a


def _tilt(p, x, theta):
    import numpy as np
    v = p * np.exp(np.clip(x * theta, -80., 80.))
    return v / v.sum()


def _price(p, k, line):
    above, below = float(p[k > line].sum()), float(p[k < line].sum())
    if min(above, below) < 1e-9:
        raise ValueError("unresolved tail")
    return above / (above + below)


def _solve(p, k, x, line, chance):
    """The conditional over price is monotone in the natural parameter."""
    if not ms.finite(chance) or not 0 < chance < 1:
        raise ValueError("source chance")
    left, right = -2., 2.
    for _ in range(24):
        mid = (left + right) / 2
        w = _tilt(p, x, mid)
        above = float(w[k > line].sum())
        below = float(w[k < line].sum())
        if above * (1. - chance) < chance * below:
            left = mid
        else:
            right = mid
    theta = (left + right) / 2
    if abs(_price(_tilt(p, x, theta), k, line) - chance) > 1e-5:
        raise ValueError("unsupported price")
    return theta


def _read(p, k, line):
    return dict(point=round(float(k @ p), 6), over=round(_price(p, k, line), 12),
                push=round(float(p[k == line].sum()), 12))


def project(pmf, lo, line, prices, role=None):
    """Prices come from observations(). No target payout enters this function."""
    import numpy as np
    if not ms.finite(line) or not float(2 * line).is_integer():
        raise ValueError("line")
    p, lo = _prior(pmf, lo, role)
    k = np.arange(lo, lo + len(p), dtype=float)
    diff = k - k @ p
    scale = math.sqrt(float(diff ** 2 @ p))
    if scale < 1e-5:
        raise ValueError("degenerate PMF")
    x = diff / scale
    initial = _read(p, k, line)
    result = dict(prior=initial, opportunity=role is not None, families=len(prices),
                  exact=sum(1 for item in prices if item[2] == line))
    if not prices:
        return dict(result, prediction=initial if role is not None else None, reason="no_price")
    if len(set(q[0] for q in prices)) != len(prices):
        raise ValueError("duplicate source family")
    slopes, translated = [], []
    for _, _, market_line, prob, *_ in prices:
        try:
            b = _solve(p, k, x, market_line, prob)
            translated.append(_price(_tilt(p, x, b), k, line))
            slopes.append(b)
        except ValueError:
            return dict(result, prediction=initial if role is not None else None, reason="unattainable")
    if max(translated) - min(translated) >= .08 - 1e-6:
        return dict(result, prediction=initial if role is not None else None, reason="disagreement")
    b = median(slopes)
    book = _read(_tilt(p, x, b), k, line)
    answer = _read(_tilt(p, x, b * len(slopes) / (len(slopes) + 1)), k, line)
    return dict(result, book=book, prediction=answer,
                reason="single_source" if len(prices) == 1 else "multiple_sources")
