"""Compare one service document with its own expansion board and cards.

Run once on a new build, never on a member read. The ephemeral join holds
references only. No row, member key, provider ID or digest survives in health.
"""
from collections import Counter
from datetime import datetime
from hashlib import sha256

LIMIT = 16000
BOOKS = ("prizepicks", "underdog")
LOSSES = ("source_missing", "source_changed", "source_extra", "source_duplicate",
          "worker_missing", "worker_changed", "worker_extra")
REASONS = {"cross_sport", "row_id", "variant", "sides", "join", "expired", "forecast_stale",
           "source_stale", "line", "chances", "policy", "malformed", "quote", "identity"}


def _worker(stats, books):
    """Reconcile the pre-cap inventory with rows delivered to this build."""
    for name, b in books.items():
        prefix = "prices_" + name + "_"
        if prefix + "expected" not in stats:
            continue  # A previous sports service has only board-level evidence.
        expected, missing, extra, changed, skipped = (
            stats.get(prefix + k, 0) for k in ("expected", "missing", "extra", "changed", "unexamined"))
        if (not all(type(n) is int and 0 <= n <= LIMIT for n in (expected, missing, extra, changed, skipped))
                or missing + changed > expected):
            raise ValueError("invalid worker receipt")
        b["worker_expected"] = expected
        difference = expected - missing + extra - b["received"]
        for key, count in (("worker_missing", missing + max(0, difference)),
                           ("worker_extra", extra + max(0, -difference)), ("worker_changed", changed),
                           ("worker_unexamined", skipped)):
            if count:
                b[key] = count


def _stale(o, now):
    try:
        return (datetime.fromisoformat(o["start"].replace("Z", "+00:00")).timestamp() > now and
                round(now - datetime.fromisoformat(o["observed_at"].replace("Z", "+00:00")).timestamp(), 6) >= 300)
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError, OSError):
        return False


def _equal(o, row, rec, entry, clocks):
    # Use the canonical identifiers where the builder has actually bound them.
    # The provider's native IDs stay in the card entry in both representations.
    raw = entry["offer"]
    if (raw["offer_id"] != o["offer_id"] or raw["revision"] != o["revision"] or
            raw["event_id"] != o["event_id"] or raw["player_id"] != o["player_id"] or
            raw["platform"] != o["platform"] or raw["line"] != o["line"]):
        return False
    if row is None:
        identity = entry["research"]["identity"]
        start, lock = clocks.get((o["platform"], o["offer_id"]), (o["start"], o["start"]))
    else:
        identity = row["identity"] if "forecast" in row else row.get("link") or {}
        start, lock = o["start"], row.get("source_lock") or o["start"]
    q, market, event = rec["offer"], rec["market"], rec["event"]
    if (rec["sport"] != o["sport"] or market["stat"] != o["stat"] or market["period"] != o["scope"] or
            event["id"] != (identity.get("event_id") or o["event_id"]) or
            rec["player"]["key"] != (identity.get("player_id") or o["player_id"]) or
            rec["player"]["id"] != rec["player"]["key"] or
            (event["start_utc"], event["lock_utc"]) != (start, lock) or q["revision"] != o["revision"] or
            q["line"] != o["line"] or q["seen_at"] != o["observed_at"]):
        return False
    for side in ("over", "under"):
        original = o["sides"].get(side)
        if (q[side]["offered"] is not (original is not None) or
                q[side]["payout"] != (original or {}).get("multiplier")):
            return False
    return True


def check(doc, records, index, now, *, checked=None, admitted=None, pending=(), cards=None,
          clocks=None, show_pending=True, invalid=0, closed=0):
    """Compare only eligible regular quotes. Count optional prices separately."""
    expansion = checked is None
    try:
        inputs = doc["offers" if expansion else "rows"]
        if max(len(inputs), len(records)) > LIMIT or (not expansion and len(inputs) != len(checked)):
            return {"state": "partial", "received": len(inputs)}
        books = {book: Counter() for book in BOOKS}
        reasons, expected = Counter(), {}
        if expansion:
            if invalid:
                reasons["invalid_price"] = invalid
            if closed:
                reasons["fixture_closed"] = closed
            for o in inputs:
                if not isinstance(o, dict) or o.get("platform") not in books:
                    reasons["malformed"] += 1
                    continue
                b = books[o["platform"]]
                b["received"] += 1
                if o.get("variant") != ("balanced" if o["platform"] == "underdog" else "standard"):
                    b["alternate"] += 1
                elif _stale(o, now):
                    b["stale"] += 1
            candidates = ((o, None, None) for o in admitted)
        else:
            candidates = ((row.get("offer") if isinstance(row, dict) else None, row, why)
                          for row, why in checked)
        for o, row, why in candidates:
            if not isinstance(o, dict) or o.get("platform") not in books:
                reasons["malformed"] += 1
                continue
            b = books[o["platform"]]
            if not expansion:
                b["received"] += 1
            if why:
                reasons[why if why in REASONS else "other"] += 1
                if why == "expired" and _stale(o, now):
                    b["stale"] += 1
                continue
            rid = ("e-" + sha256(str(o["offer_id"]).encode()).hexdigest()[:24]) if expansion else row["row_id"]
            key = o["platform"], rid
            if not show_pending and key in pending:
                b["held"] += 1
                continue
            b["eligible"] += 1
            if key in expected:
                b["source_duplicate"] += 1
            else:
                expected[key] = (o, row)
        for rec in records:
            q = rec["offer"]
            if q.get("platform") not in books:
                continue
            b = books[q["platform"]]
            if rec.get("price_ladder_only"):
                b["ladder_groups"] += 1
                b["ladder_prices"] += rec["ladder_size"]
                continue
            key = q["platform"], q["offer_id"]
            original = expected.pop(key, None)
            if original is None:
                b["source_extra"] += 1
                continue
            entry = index.get(key) or (cards or {}).get(key)
            try:
                if (not entry or not _equal(*original, rec, entry, clocks or {}) or
                        (entry["rec"] is not rec and (entry["rec"]["offer"]["offer_id"] != key[1] or
                         not _equal(*original, entry["rec"], entry, clocks or {})))):
                    b["source_changed"] += 1
                    continue
            except (KeyError, TypeError, AttributeError):
                b["source_changed"] += 1
                continue
            b["kept"] += 1
        for book, _ in expected:
            books[book]["source_missing"] += 1
        if not expansion:
            _worker(doc.get("counts") or {}, books)
        counts = Counter()
        for b in books.values():
            b["excluded"] = b["received"] - b["eligible"] - b["held"]
            counts.update(b)
        # Legitimate withdrawals and past fixtures do not imply bad inputs.
        invalid_rows = sum(n for why, n in reasons.items() if why not in ("expired", "fixture_closed", "variant"))
        if invalid_rows:
            counts["source_invalid"] = invalid_rows
        stale_only = any(b["stale"] and not b["eligible"] for b in books.values())
        if not expansion and not books["prizepicks"]["received"] and not books["prizepicks"]["ladder_groups"]:
            verified = (doc.get("counts") or {}).get("confirmed_empty_pp_at")
            if type(verified) is int and verified > 0:
                books["prizepicks"]["verified_empty_at"] = verified
        unverified = counts["worker_unexamined"] or (invalid_rows and not counts["eligible"])
        state = "stale" if stale_only else "partial" if unverified else "read"
        return {"state": state, "counts": dict(counts),
                "books": {k: dict(v) for k, v in books.items()}, "reasons": dict(reasons)}
    except Exception:
        # Keep serving the independent board. Verification remains overdue.
        return {"state": "unread"}
