"""Use spare comparison capacity only after an actual final arrives.

No new network calls or schedule. The ordinary pending queue, the three-hour
fallback, historical rechecks, platform adjudication and correction path are
unchanged. Aggregate counts are latest offered sides, not predictions or bets.
"""

from __future__ import annotations

from collections import Counter
from contextlib import ExitStack, closing
from datetime import timedelta
import heapq
import json
import sqlite3
import time

from . import receipt_archive, settle
from .catalog import NEW_SPORTS

SOURCES = {
    "wnba": "espn",
    "cbb": "espn",
    "cfb": "espn",
    "mlb": "mlb",
    "nhl": "nhl",
    "cod": "breakingpoint",
    "valorant": "vlr",
}
HOLD_KEYS = (
    "rule_unverified",
    "no_final_for_event",
    "no_final_row",
    "stat_not_recorded",
    "starter_unknown",
    "scoped_map_absent_unproven",
    "identity_unresolved",
)
FIELDS = (
    "win",
    "loss",
    "push",
    "void",
    "pending",
    "events",
    "graded_events",
    "last_numeric_at",
    "last_decision_at",
    "corrections",
    "unresolved_identity",
    "other_pending",
    *HOLD_KEYS,
)


def ready(root, r, source_clock, at_iso, reader):
    """No inference from the scheduled end. Require a final source box
    for the exact player and a conclusive ordinary ruling on every side.
    """
    meta = r.get("shadow") or {}
    proof = r.get("identity") or {}
    offer = meta.get("offer") or {}
    sport = r.get("sport")
    if (
        meta.get("clock") != source_clock
        or sport not in SOURCES
        or offer.get("sport") != sport
        or not offer.get("sides")
        or not proof.get("resolved")
        or settle.identity_problem(offer, proof)
    ):
        return False
    event, player = proof["event_id"], proof["player_id"]
    source = SOURCES[sport]
    if not event.startswith(sport + ":" + source + ":") or not player.startswith(sport + ":" + source + ":"):
        return False
    start = settle.instant(proof.get("source_start") or offer["start"])
    at = settle.instant(at_iso)
    if start >= at or settle.instant(r["forecast_at"]) >= min(start, settle.instant(offer["start"])):
        return False
    rows = reader(root / sport / "history.db", sport, event, at_iso)
    if not rows or len(rows) >= 2000 or not any(x.get("player_id") == player for x in rows):
        return False
    for x in rows:
        if (
            x.get("event_id") != event
            or x.get("sport") != sport
            or x.get("source") != source
            or not x.get("_revision")
            or (x.get("context") or {}).get("completed") is not True
            or not max(start, settle.instant(x["start"]))
            < settle.instant(x["observed_at"])
            <= settle.instant(x["known_at"])
            <= at
        ):
            return False
    return all(
        settle.settle(offer, proof, side, rows, settled_at=at_iso)["status"] in settle.DECIDED
        for side in offer["sides"]
    )


def additional(root, ledger, forecast_db, source_clock, at, wait, reader, limit, *, seconds=0.45):
    """Read only the first bounded window of not-yet-due receipts. Upcoming
    match, incomplete, orphan and ambiguous rows stay on their original timer.
    """
    if limit <= 0 or seconds <= 0:
        return [], {}
    start = time.monotonic()
    end = start + seconds
    now = at.isoformat()
    latest = (at + timedelta(seconds=wait)).isoformat()
    counts = Counter()
    eligible = []

    def limited():
        return int(time.monotonic() > end)

    ledger.set_progress_handler(limited, 10000)
    try:
        cursor = ledger.execute(
            """SELECT qkey,forecast_rowid,start,attempts
            FROM settle_queue INDEXED BY settle_due
            WHERE next_due>? AND next_due<? AND attempts=0 AND decided=0
                AND start<? ORDER BY next_due,qkey LIMIT 720""",
            (now, latest, now),
        )
        for qkey, rid, kick, attempts in cursor:
            if time.monotonic() > end or len(eligible) >= limit:
                break
            counts["inspected"] += 1
            try:
                # A new fixture cannot normally be in the archive. A missing
                # hot row still gets the ordinary read-through at three hours.
                found = forecast_db.execute("SELECT payload FROM forecasts WHERE rowid=?", (rid,)).fetchone()
                if not found:
                    continue
                r = json.loads(found[0])
                if settle.instant(r["start_at"]) != settle.instant(kick):
                    continue
                if not ready(root, r, source_clock, now, reader):
                    continue
                eligible.append((qkey, rid, kick, attempts))
            except (ValueError, KeyError, TypeError, OverflowError, AttributeError):
                counts["invalid"] += 1
        cursor.close()
    finally:
        ledger.set_progress_handler(None, 0)
    counts["eligible"] = len(eligible)
    counts["ms"] = round(1000 * (time.monotonic() - start), 1)
    return eligible, dict(counts)


def inventory(path, *, seconds=1.6):
    """One consistent, latest-revision count across hot and sealed segments.
    Never add two versions of a receipt or count a simulated clock. Return no
    partial figures on corruption, contention or timeout. No payloads exported.
    """
    if not path.is_file():
        return {"state": "missing"}
    end = time.monotonic() + seconds

    def limited():
        return int(time.monotonic() > end)

    stats = {s: Counter() for s in NEW_SPORTS}
    events = {s: set() for s in NEW_SPORTS}
    graded = {s: set() for s in NEW_SPORTS}
    with ExitStack() as handles:
        con = handles.enter_context(
            closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.06))
        )
        con.execute("BEGIN")
        entries = receipt_archive.manifest(con, "receipts")
        if len(entries) > 24:
            return {"state": "segment_budget"}

        def rows(conn, table):
            conn.execute("PRAGMA cache_size=-512")
            conn.set_progress_handler(limited, 8000)
            # Repository-defined tables only. Latest sequence wins, even
            # when the previous observation is archived.
            sql = "SELECT offer_key, -seq, status, id, payload FROM " + table + " ORDER BY offer_key,seq DESC"
            return conn.execute(sql)

        streams = [rows(con, "receipts")]
        for entry in entries:
            c = handles.enter_context(closing(receipt_archive._open_segment(path.parent, entry)))
            streams.append(rows(c, "seg_rows"))
        last = None
        for i, (key, seq, status, rid, payload) in enumerate(heapq.merge(*streams)):
            if not i % 128 and limited():
                raise TimeoutError("receipt inventory")
            if last and last[:2] == (key, seq) and last[2] != rid:
                raise ValueError("conflicting revisions")
            if last and last[0] == key:
                continue
            last = key, seq, rid
            row = json.loads(payload)
            if (row.get("shadow") or {}).get("clock") != "wall":
                continue
            sp = row["sport"]
            if (
                status not in (*settle.DECIDED, "pending")
                or row["status"] != status
                or row["seq"] != -seq
                or settle.offer_key(row) != key
            ):
                raise ValueError("invalid receipt")
            n = stats[sp]
            n[status] += 1
            n["corrections"] += int(-seq > 1)
            event = row.get("event_id")
            if not event or not str(event).startswith(sp + ":"):
                n["unresolved_identity"] += 1
            else:
                events[sp].add(event)
                if status in ("win", "loss", "push"):
                    graded[sp].add(event)
                if len(events[sp]) > 10000:
                    return {"state": "event_budget"}
            if status == "pending":
                reason = row.get("reason")
                n[reason if reason in HOLD_KEYS else "other_pending"] += 1
            else:
                stamp = int(settle.instant(row["settled_at"]).timestamp())
                n["last_decision_at"] = max(n["last_decision_at"], stamp)
                if status != "void":
                    n["last_numeric_at"] = max(n["last_numeric_at"], stamp)
    for sp, n in stats.items():
        n["events"] = len(events[sp])
        n["graded_events"] = len(graded[sp])
    if limited():
        raise TimeoutError("receipt inventory")
    return {"state": "complete", "segments": len(entries), "sports": {s: dict(c) for s, c in stats.items()}}
