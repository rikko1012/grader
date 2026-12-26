"""Price-free requests for historical stats during alternating listing refreshes.

Only the research worker knows about these keys. The two live quote files remain
the sole authority for whether a market, price, side or player is listed.
"""

import hashlib
import json
import math
import os

from history_point import offer_stats


KEY_BYTES = 2_000_000


def enabled():
    return os.environ.get("SPORTS_RESEARCH_KEYS_1213", "1").strip().lower() in ("1", "on", "true", "yes")


def _number(x):
    return type(x) in (int, float) and math.isfinite(x)


def _valid(fields, now, max_age):
    if not isinstance(fields, list) or len(fields) not in (10, 11):
        return False
    if len(fields) == 11:
        tag = fields[-1]
        if (fields[7] not in offer_stats.EXACT or not isinstance(tag, str)
                or len(tag) != 24 or not all(c in "0123456789abcdef" for c in tag)):
            return False
    seen, start, *strings = fields
    return (
        _number(seen) and _number(start) and 0 <= now - seen < max_age and start > now
        and all(isinstance(s, str) and len(s) <= 160 for s in strings)
        and all(strings[i] for i in (0, 1, 2, 3, 5, 6, 7))
    )


def _read(path, league, now, max_age, limit):
    try:
        if path.stat().st_size > KEY_BYTES:
            return {}
        raw = path.read_bytes()
        digest, body = raw.split(b"\n", 1)
        if digest != hashlib.sha256(body).hexdigest().encode():
            return {}
        doc = json.loads(body)
        if doc["v"] == 1 and doc["league"] == league and isinstance(doc["rows"], dict) and len(doc["rows"]) <= limit:
            return {k: v for k, v in doc["rows"].items() if _valid(v, now, max_age)}
    except (OSError, TypeError, ValueError, KeyError, RecursionError, OverflowError):
        pass
    return {}


def _save(path, league, keys):
    payload = json.dumps({"v": 1, "league": league, "rows": keys}, allow_nan=False, separators=(",", ":")).encode()
    if len(payload) + 65 > KEY_BYTES:
        return
    tmp = path.with_suffix(".part")
    try:
        tmp.write_bytes(hashlib.sha256(payload).hexdigest().encode() + b"\n" + payload)
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def extend(root, league, rows, source_times, now, max_age, limit, binding):
    """Return current keys followed by recent stat requests, never prices or game outcomes.

    The bound on extra requests must never evict a current request. A changed
    name, team, opponent, role, date, period or stat requires a new binding.
    Historical requests retain their *original* source clock across rewrites.
    """
    active = set()
    current = {}
    for r, ts in zip(rows, source_times):
        if r[14]:
            continue
        k = binding(league, r)
        active.add(k)
        compact = [ts, r[1], r[2], *r[4:11]]
        if r[8] in offer_stats.EXACT:
            compact.append(offer_stats.athlete_tag(r[3]))
        if _valid(compact, now, max_age) and (k not in current or current[k][0] < ts):
            current[k] = compact
    if not enabled() or len(active) >= limit:
        return rows, active
    path = root / ("listed-" + league + "-keys.v1")
    known = _read(path, league, now, max_age, limit)
    extra = []
    for k, v in sorted(known.items(), key=lambda item: -item[1][0]):
        if len(active) + len(extra) >= limit:
            break
        if k in active:
            continue
        # No offer ID, provider player ID, line, payout or offered side.
        athlete = offer_stats.ArchivedAthlete(v[10]) if len(v) == 11 else None
        request = [None, v[1], v[2], athlete, *v[3:10], None, None, None, 0]
        if binding(league, request) != k:
            continue
        current[k] = v
        extra.append(request)
    if current != known:
        _save(path, league, current)
    return rows + extra, active
