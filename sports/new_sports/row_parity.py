"""Prove the worker kept the current eligible price identities.

Compare the pre-cap rows once, while both sides of the join are in memory.
The web reader compares the exact count with the delivered post-cap rows.
No second inventory read. Retain only per-book scalar counts.
"""
from collections import Counter

BOOKS = ("prizepicks", "underdog")
SIGNALS = ("expected", "missing", "extra", "changed", "unexamined")


def price(o):
    # Capture scalar values before any builder can mutate the shared offer
    # or its sides. The matched provider is first for per-book accounting.
    sides = o.get("sides") or {}
    over, under = sides.get("over"), sides.get("under")
    return (o.get("platform"), o.get("sport"), o.get("offer_id"), o.get("revision"), o.get("line"),
            o.get("scope"), o.get("stat"), o.get("event_id"), o.get("player_id"), o.get("start"),
            o.get("observed_at"), over is not None, over.get("multiplier") if isinstance(over, dict) else None,
            under is not None, under.get("multiplier") if isinstance(under, dict) else None)


def record(counts, rows, expected, active, skipped=None):
    """Consume the temporary ID map. None means an explicit policy hold."""
    books = {key: Counter() for key in BOOKS if key in active}
    for quote in expected.values():
        if quote is not None and quote[0] in books:
            books[quote[0]]["expected"] += 1
    for row in rows:
        o = row["offer"]
        book = o["platform"]
        if book not in books:
            continue
        before = expected.pop(row["row_id"], None)
        if before is None:
            books[book]["extra"] += 1
        elif price(o) != before:
            books[book]["changed"] += 1
    for quote in expected.values():
        if quote is not None and quote[0] in books:
            books[quote[0]]["missing"] += 1
    # A combined board can retain another book from an earlier analysis.
    # Replace diagnostics only for the books this transaction refreshed.
    for book, values in books.items():
        values["unexamined"] = (skipped or {}).get(book, 0)
        for key in SIGNALS:
            name = "prices_" + book + "_" + key
            if values[key] or (key == "expected" and any(values.values())):
                counts[name] = values[key]
            else:
                counts.pop(name, None)
