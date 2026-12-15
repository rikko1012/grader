"""PG-04 independent market evidence. This module never writes a grade or recommendation.

Prices are net decimal payouts per unit, already net of fees. Match moneylines,
single-leg multipliers, unverified settlement mappings and stale prices are not
player prop prices. The latest withdrawal wins even if the old odds were better.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass
import math
from statistics import median

from . import book_rules

VERSION = "pg-price-ref-v1"
EXCHANGES = {"kalshi", "polymarket"}


def finite(n):
    return type(n) in (int, float) and math.isfinite(n)


def present(x):
    return isinstance(x, str) and x.strip().lower() not in (
        "",
        "unknown",
        "unverified",
        "missing",
        "none",
        "n/a",
    )


@dataclass(frozen=True)
class Market:
    sport: str
    event: str
    player: str
    stat: str
    scope: str
    line: float
    basis: str
    settlement: str

    def __post_init__(self):
        if not all(
            present(x)
            for x in (self.sport, self.event, self.player, self.stat, self.scope, self.basis, self.settlement)
        ) or not finite(self.line):
            raise ValueError("unverified market identity")


@dataclass(frozen=True)
class Quote:
    key: Market
    platform: str
    # UTC seconds. checked is the provider observation, known is when this system had it.
    checked: float
    known: float
    rules_known: float
    over: float | None
    under: float | None
    active: bool
    rules_verified: bool
    # A tradeable, fee-adjusted exchange order with verified depth on both sides.
    exchange_verified: bool = False
    expires: float | None = None


@dataclass(frozen=True)
class Reference:
    key: Market
    target: str
    as_of: float
    # (family, source, no-vig p over, observed, available, valid until)
    prices: tuple
    drops: tuple

    @property
    def p(self):
        if self.reason is not None:
            return None
        return median(x[2] for x in self.prices)

    @property
    def reason(self):
        if not self.prices:
            return "no_verified_prices"
        if len(self.prices) < 2:
            return "one_independent_price"
        chance = [x[2] for x in self.prices]
        if max(chance) - min(chance) >= 0.08 - 1e-12:
            return "prices_disagree"
        return None


def _fair(q, as_of):
    book = book_rules.base_book(q.platform)
    if not finite(q.checked) or q.checked <= 0 or q.checked > q.known:
        return "bad_observation"
    if q.active is not True:
        return "suspended"
    if not finite(q.rules_known) or not 0 < q.rules_known <= as_of or q.rules_verified is not True:
        return "unverified_rules"
    if book in EXCHANGES and q.exchange_verified is not True:
        return "exchange_unverified"
    until = q.checked + (300 if book in EXCHANGES else 1800)
    if q.expires is not None:
        if not finite(q.expires):
            return "bad_expiry"
        until = min(q.expires, until)
    if until <= as_of:
        return "expired"
    if not all(finite(n) and n > 1 for n in (q.over, q.under)):
        return "missing_pair"
    tot = 1 / q.over + 1 / q.under
    if not 1.0 - 1e-12 <= tot <= 1.1 + 1e-12:
        return "crossed_or_wide"
    return 1 / q.over / tot, until


def consensus(key, target, as_of, quotes):
    if not isinstance(key, Market) or not present(target) or not finite(as_of) or as_of <= 0:
        raise ValueError("target and as-of required")
    drops = Counter()
    by_book = defaultdict(list)
    by_family = defaultdict(list)
    for q in quotes:
        if not isinstance(q, Quote) or q.key != key:
            drops["different_market"] += 1
            continue
        if not present(q.platform) or not finite(q.known) or not 0 < q.known <= as_of:
            drops["unavailable"] += 1
            continue
        book = book_rules.base_book(q.platform)
        family = book_rules.family_of(book)
        if family == book_rules.UNLISTED or book in book_rules.NEVER_A_SOURCE or book == "thunderpick":
            drops["source_unsupported"] += 1
        elif book == book_rules.base_book(target) or family == book_rules.family_of(target):
            drops["self"] += 1
        else:
            by_book[book].append(q)
    for book, history in sorted(by_book.items()):
        # A relay reporting an older observation late never reopens a withdrawn price.
        if any(not finite(q.checked) for q in history):
            drops["bad_observation"] += len(history)
            continue
        newest = max(q.checked for q in history)
        latest = [q for q in history if q.checked == newest]
        drops["superseded"] += len(history) - len(latest)
        pairset = {_fair(q, as_of) for q in latest}
        if len(pairset) != 1:
            drops["conflicting_latest"] += len(latest)
            continue
        pair = pairset.pop()
        if isinstance(pair, str):
            drops[pair] += len(latest)
            continue
        # Proportional price pairs can have identical no-vig probabilities
        # but different payouts. They are not interchangeable duplicates.
        if len(latest) > 1 and len({(q.over, q.under) for q in latest}) != 1:
            drops["conflicting_latest"] += len(latest)
            continue
        drops["duplicate_relay"] += len(latest) - 1
        p, expiry = pair
        q = min(latest, key=lambda x: x.known)
        by_family[book_rules.family_of(book)].append((book, p, newest, max(q.known, q.rules_known), expiry))
    prices = []
    for family, data in sorted(by_family.items()):
        # One freshest observation per family. Never cherry pick the most favorable price.
        data.sort(key=lambda x: (-x[2], x[0]))
        prices.append((family, *data[0]))
        drops["same_family"] += len(data) - 1
    return Reference(key, target, as_of, tuple(prices), tuple(sorted((k, n) for k, n in drops.items() if n)))
