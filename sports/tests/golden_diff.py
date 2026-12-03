"""Mechanical key-class diff between two golden outputs (pb-2 review 2026-12-03, repairs_1203b/n4push GOLDEN_DIFF.md).
classes(main, branch) -> sorted [[path, kind, value, count], ...]: list indices collapse to "[]", kind is added / removed /
changed, value is the scalar (or its type for numbers and containers; "a -> b" for a changed non-number). Used by the
golden generator and by sports/tests/test_cf1_golden_1203.py, so the reviewed main -> branch diff is pinned exactly."""
import json
from collections import Counter


def _rep(v):
    if isinstance(v, bool) or v is None or isinstance(v, str):
        return json.dumps(v)[:80]
    return type(v).__name__


def _walk(a, b, path, out):
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            p = path + "." + k
            if k not in a:
                out.append((p, "added", _rep(b[k])))
            elif k not in b:
                out.append((p, "removed", _rep(a[k])))
            else:
                _walk(a[k], b[k], p, out)
    elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        for x, y in zip(a, b):
            _walk(x, y, path + "[]", out)
    elif a != b:
        num = all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (a, b))
        out.append((path, "changed", "number" if num else _rep(a) + " -> " + _rep(b)))


def classes(main, branch):
    out = []
    _walk(main, branch, "", out)
    return sorted([p, k, v, n] for (p, k, v), n in Counter(out).items())
