"""Read the independent direct-book receipts held outside mc-1. PG08 only."""

import json
import math
import os


def enabled():
    return os.environ.get("SPORTS_DIRECT_PROOF_1213", "1").lower().strip() in {"1", "yes", "true", "on"}


def _number(n):
    return type(n) in (float, int) and -1e10 < n < 1e10 and math.isfinite(n)


def _strict(items):
    # json.loads otherwise silently accepts two versions of the same book.
    d = dict(items)
    if len(d) != len(items):
        raise ValueError("duplicate book")
    return d


def receipts(db, key, at, league, stat, artifact):
    if not all(isinstance(x, str) and 1 <= len(x) <= 512 for x in (key, at, league, stat, artifact)):
        return "invalid_target", {}
    # Query by the stable offer ID. A second receipt for the same version
    # invalidates the comparison, even if one receipt is null or malformed.
    rows = db.execute(
        "SELECT model_version,CASE WHEN length(market_json)<=65536 THEN market_json ELSE NULL END "
        "FROM inputs INDEXED BY inputs_offer WHERE offer_record_id=? AND forecast_at=? AND league=? "
        "AND market=? AND artifact_sha=? AND model_version IN ('mkt-fanduel','mkt-betrivers') LIMIT 3",
        (key, at, league, stat, artifact),
    ).fetchall()
    if not rows:
        return "absent", {}
    if len({s for s, _ in rows}) != len(rows):
        return "ambiguous", {}
    matched = {}
    for version, text in rows:
        try:
            packet = json.loads(text, object_pairs_hook=_strict)
        except (ValueError, RecursionError, TypeError):
            return "malformed", {}
        source = version[4:]
        if not isinstance(packet, dict) or list(packet) != [source]:
            return "source_mismatch", {}
        ref = packet[source]
        if not isinstance(ref, list) or len(ref) != 3:
            return "invalid_pointer", {}
        rid, line, model_number = ref
        if (
            not isinstance(rid, str)
            or not 1 <= len(rid) <= 512
            or rid == key
            or not _number(line)
            or not _number(model_number)
            or not 0 <= model_number <= 1
        ):
            return "invalid_pointer", {}
        matched[source] = (rid, line)
    if len({v[0] for v in matched.values()}) != len(matched):
        return "conflicting_id", {}
    return "stored", matched


def targets(inputs, scores):
    result = {}
    for fid, league, at in scores:
        target = inputs.execute(
            "SELECT offer_record_id,market,artifact_sha FROM inputs WHERE forecast_id=? AND league=? "
            "AND forecast_at=? AND model_version='sm-1'",
            (fid, league, at),
        ).fetchone()
        if not target:
            continue
        _, group = receipts(inputs, target[0], at, league, target[1], target[2])
        for rid, _ in group.values():
            result[rid] = 2
    return result


def document(inputs, inp, fc, fetch, extract):
    state, matched = receipts(
        inputs, inp["offer_record_id"], fc["forecast_at"], fc["league"], fc["stat"], inp["artifact_sha"]
    )
    rows = []
    for name, (rid, line) in sorted(matched.items()):
        q = fetch(rid)
        if q and (
            q.get("platform") != name
            or not _number(q.get("line"))
            or q["line"] != line
            or any(q.get(k) != fc.get(k) for k in ("league", "event_id", "stat", "scope", "player_id"))
        ):
            return {"state": "mismatch", "sources": []}
        # A raw two-sided price is never reconstructed from the sibling's
        # transformed number. Keep the original line for exact-line filtering.
        if not q:
            state = "missing_constituent"
        rows.append({"source": name, "id": rid, "quote": extract(q) if q else None})
    return {"state": state, "sources": rows}
