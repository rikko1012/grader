"""Private, fit-local reuse of exact repeated training inputs.

No serialized string keys, per-fit index or duplicate lists. The training
examples own their nested feature values. Evaluation only reads them.
"""
import math


_FIELDS = ("values", "lane_matchup", "lane_forecast", "input_map_ids")


def _same(a, b, remaining, depth=0):
    """Reject unknown types, huge trees, signed-zero changes and reordered dictionaries."""
    remaining[0] -= 1
    if remaining[0] < 0 or depth > 5 or type(a) is not type(b):
        return False
    kind = type(a)
    if kind is dict:
        if len(a) > 96 or len(a) != len(b):
            return False
        for key, other in zip(a, b):
            if (type(key) is not str or type(other) is not str or len(key) > 128 or key != other
                    or not _same(a[key], b[other], remaining, depth+1)):
                return False
        return True
    if kind is list:
        if len(a) > 96 or len(a) != len(b):
            return False
        for x, y in zip(a, b):
            if not _same(x, y, remaining, depth+1):
                return False
        return True
    if kind is float:
        return math.isfinite(a) and a == b and math.copysign(1, a) == math.copysign(1, b)
    if kind is str:
        return len(a) <= 128 and a == b
    if kind is int:
        return a.bit_length() <= 64 and a == b
    return a is None or (kind is bool and a == b)


def share(examples, *, start=0):
    """Scan at most three ten-player maps back. Never mutate the source maps or target fields."""
    hits = 0
    for i in range(start, len(examples)):
        row = examples[i]
        if not row.get("series_id") or not row.get("player_id"):
            continue
        for j in range(i-1, max(i-31, -1), -1):
            previous = examples[j]
            if previous["player_id"] != row["player_id"] or previous["series_id"] != row["series_id"]:
                continue
            facts = row["facts"]
            for name in _FIELDS:
                left = facts.get(name)
                right = previous["facts"].get(name)
                if type(left) in (list, dict) and left is not right and _same(left, right, [256]):
                    facts[name] = right
                    hits += 1
            break
    return hits
