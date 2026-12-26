"""Per-read diagnostics for the existing quote worker. No raw IDs, names or calls."""
from collections import Counter
from datetime import datetime
import math
import re


MAX_GROUPS = 64
KEY = re.compile(r"[a-z0-9_]{1,64}")
EXTRA = ("_overflow", "_overflow")
MAX_PRICES = 16000


def _price(stat, scope, offer_id, line):
    try:
        value = float(line)
        if not math.isfinite(value):
            return None
    except (TypeError, ValueError, OverflowError):
        return None
    if type(offer_id) not in (str, int) or not offer_id or len(str(offer_id)) > 256:
        return None
    return (stat, scope, str(offer_id), value)


def _raw(value):
    # A source stat or period only. Never copy arbitrary provider text into health.
    return re.sub("[^a-z0-9]+", "_", str(value or "")[:48].lower()).strip("_") or "unknown"


class Capture:
    """Count every source row before eligibility checks and every explicit refusal."""

    def __init__(self):
        self.received = Counter()
        self.excluded = {}
        self.current = EXTRA
        self.prices = Counter()
        self.tracked = self.overflow = False
        self.price = None

    def _group(self, stat, scope):
        k = (stat, scope)
        if k not in self.received and len(self.received) >= MAX_GROUPS * 4:
            return EXTRA
        return k

    def observe(self, stat, scope, label=None, period=None, *, identity=None):
        self.current = self._group(stat or "raw_" + _raw(label), scope or _raw(period))
        self.received[self.current] += 1
        self.price = None
        if identity is not None:
            self.tracked = True
            self.price = _price(stat, scope, *identity)
            if len(self.prices) >= MAX_PRICES:
                self.overflow = True
            else:
                self.prices[self.price] += 1

    def reject(self, why, row=None):
        k = self.current if row is None else self._group(row["stat"], row["scope"])
        self.excluded.setdefault(k, Counter())[why] += 1
        if self.tracked and not self.overflow:
            price = self.price if row is None else _price(row["stat"], row["scope"], row["offer_id"], row["line"])
            self.prices[price] -= 1
            if not self.prices[price]:
                del self.prices[price]

    def _parity(self, rows):
        # Only the counts leave this call. Compare the multiset, including the
        # exact price, so a second copy of A cannot replace B in the same market.
        if not self.tracked:
            return {}
        if self.overflow or len(rows) > MAX_PRICES or self.prices.get(None):
            return {"price_ids_checked": False}
        remaining = self.prices.copy()
        extra = 0
        for row in rows:
            k = _price(row["stat"], row["scope"], row.get("offer_id"), row.get("line"))
            if remaining[k] > 0:
                remaining[k] -= 1
            else:
                extra += 1
        return {"price_ids_checked": True, "price_ids_missing": sum(max(0, n) for n in remaining.values()),
                "price_ids_extra": extra + sum(max(0, -n) for n in remaining.values())}

    def report(self, rows, raw_count):
        accepted = Counter(self._group(r["stat"], r["scope"]) for r in rows)
        groups = self.received.keys() | accepted.keys()
        sorted_groups = sorted(groups - {EXTRA}, key=lambda k: (-self.received[k], k))
        shown = sorted_groups[:MAX_GROUPS]
        hidden = groups - set(shown)
        # Compare independent source totals, admissions and explicit refusals per market.
        # A duplicate in one market must never cancel a missing row in another.
        gaps = [self.received[k] - accepted[k] - sum(self.excluded.get(k, {}).values()) for k in groups]
        gaps.append(raw_count - sum(self.received.values()))
        return {
            "market_counts": [[*k, self.received[k], accepted[k]] for k in shown],
            "market_exclusions": [dict(self.excluded.get(k, {})) for k in shown],
            "market_truncated": sum(self.received[k] for k in hidden),
            "market_offers_truncated": sum(accepted[k] for k in hidden),
            "unaccounted": sum(max(0, x) for x in gaps),
            "overcounted": sum(max(0, -x) for x in gaps),
            **self._parity(rows),
        }


def status(data):
    """Recheck the persisted summary. Missing old-version fields are unknown."""
    if "market_counts" not in data:
        return {"accounted": None}

    def count(v):
        if type(v) is not int or not 0 <= v <= 1000000:
            raise ValueError("invalid source count")
        return v

    def key(v):
        if not isinstance(v, str) or not KEY.fullmatch(v):
            raise ValueError("invalid market")
        return v

    def exclusions(v):
        if not isinstance(v, dict) or len(v) > 32:
            raise ValueError("invalid market exclusions")
        return {key(k): count(n) for k, n in v.items()}

    try:
        counts, excluded = data["market_counts"], data["market_exclusions"]
        if (not isinstance(counts, list) or not isinstance(excluded, list)
                or len(counts) != len(excluded) or len(counts) > MAX_GROUPS):
            raise ValueError("invalid market breakdown")
        at = data["observed_at"]
        t = datetime.fromisoformat(at.replace("Z", "+00:00"))
        if not t.tzinfo or abs(t.timestamp() - data["checked_at"]) > 90:
            raise ValueError("invalid observation")
        omitted = count(data["market_truncated"])
        hidden = count(data["market_offers_truncated"])
        missing, extra = count(data["unaccounted"]), count(data["overcounted"])
        total, offered = count(data["received"]), count(data["offers"])
        reasons = exclusions(data["excluded"])
        good = total == offered + sum(reasons.values()) and not (missing or extra)
        prices = {}
        if "price_ids_checked" in data:
            if data["price_ids_checked"] is not True:
                raise ValueError("incomplete price accounting")
            prices = dict(price_ids_checked=True, price_ids_missing=count(data["price_ids_missing"]),
                          price_ids_extra=count(data["price_ids_extra"]))
            good &= not (prices["price_ids_missing"] or prices["price_ids_extra"])
        seen, declined = set(), Counter()
        checked = []
        for row, why in zip(counts, excluded):
            if not isinstance(row, list) or len(row) != 4:
                raise ValueError("invalid market row")
            stat, period = key(row[0]), key(row[1])
            if (stat, period) in seen:
                raise ValueError("duplicate market")
            seen.add((stat, period))
            received, kept = count(row[2]), count(row[3])
            why = exclusions(why)
            good &= received == kept + sum(why.values())
            declined.update(why)
            checked.append(why)
        good &= total == omitted + sum(r[2] for r in counts) and offered == hidden + sum(r[3] for r in counts)
        good &= hidden <= omitted and all(n <= reasons.get(k, 0) for k, n in declined.items())
        return dict(observed_at=t.isoformat(), market_counts=counts, market_exclusions=checked,
                    market_truncated=omitted, market_offers_truncated=hidden, unaccounted=missing,
                    overcounted=extra, accounted=(None if omitted else True) if good else False, **prices)
    except (AttributeError, TypeError, ValueError, KeyError, OverflowError, OSError):
        return {"accounted": None, "market_counts_invalid": True}
