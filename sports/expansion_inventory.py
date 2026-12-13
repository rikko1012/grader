"""Bounded storage for soccer and tennis offers when a large slate overflows.

Both the immediately readable quotes and the compressed continuation are
published by the same board.json replacement. A partial update cannot pair
the previous day's tail with a new price. Each row keeps its original clock,
provider, ID and revision. Only the cold section needs an extra decode.
"""

import base64
import hashlib
import json
import os
import zlib

FIELD = "offer_continuation_v1"
MAX_RAW = 12_000_000
MAX_ROWS = 16000


def _row(item):
    return json.dumps(item, separators=(",", ":"), allow_nan=False).encode()


def include(snapshot, all_rows, limit):
    """Return the bounded disk envelope and readable in-memory board. Leave ordinary snapshots alone."""
    if not snapshot.get("omitted_offers") or os.getenv("SCOUT_EXPANSION_PACK") == "0":
        return snapshot, snapshot

    # Only variants eligible on the member board have priority.
    def member(r):
        return r.get("platform") != "prizepicks" or r.get("variant") == "standard"

    eligible = [r for r in all_rows if member(r)]
    if len(eligible) <= len(snapshot["offers"]) or len(eligible) > MAX_ROWS:
        return snapshot, snapshot

    # Put the earliest fixtures in the plain prefix, for compatibility with
    # older readers. Estimate an upper bound for the compressed tail in one
    # pass. If the data compresses poorly, never truncate the new prefix below
    # what the normal size-limited board could deliver without a net gain.
    eligible.sort(key=lambda row: row.get("start") or "")
    encoded = [_row(r) for r in eligible]
    if sum(len(b) + 1 for b in encoded) + 2 > MAX_RAW:
        return snapshot, snapshot
    base = {**snapshot, "offers": [], "omitted_offers": len(all_rows) - len(eligible)}
    available = limit - len(_row(base)) - 256
    if available <= 0:
        return snapshot, snapshot
    all_bound = 4 * (len(zlib.compress(b"[" + b",".join(encoded) + b"]", level=2)) // 3 + 2)
    left = available - all_bound
    prefix = 0
    for raw in encoded:
        left -= len(raw) + 1
        if left < 0:
            break
        prefix += 1

    for count in dict.fromkeys((prefix, 0)):
        raw = b"[" + b",".join(encoded[count:]) + b"]"
        packed = base64.b64encode(zlib.compress(raw, level=2)).decode("ascii")
        more = {"count": len(eligible) - count, "sha": hashlib.sha256(raw).hexdigest(), "data": packed}
        doc = {**base, "offers": eligible[:count], FIELD: more}
        if len(_row(doc)) <= limit:
            return doc, {**base, "offers": eligible}
    return snapshot, snapshot


def expand(doc):
    """Unpack a trusted local snapshot, rejecting a bad or mixed tail."""
    if not isinstance(doc, dict) or FIELD not in doc:
        return doc
    prefix = doc.get("offers")
    blob = doc[FIELD]
    try:
        n = blob["count"]
        if not isinstance(prefix, list) or type(n) is not int or n <= 0 or n + len(prefix) > MAX_ROWS:
            raise ValueError("invalid continuation count")
        src = base64.b64decode(blob["data"], validate=True)
        dec = zlib.decompressobj()
        raw = dec.decompress(src, MAX_RAW + 1)
        if (
            len(raw) > MAX_RAW
            or not dec.eof
            or dec.unused_data
            or hashlib.sha256(raw).hexdigest() != blob["sha"]
        ):
            raise ValueError("invalid continuation length or hash")
        rows = json.loads(raw)
        if (
            not isinstance(rows, list)
            or len(rows) != n
            or any(not isinstance(r, dict) or r.get("sport") != doc["sport"] for r in rows)
        ):
            raise ValueError("invalid or mixed continuation")
    except (KeyError, TypeError, ValueError, zlib.error) as exc:
        raise ValueError("invalid active offer continuation") from exc
    full = {**doc, "offers": prefix + rows}
    del full[FIELD]
    return full
