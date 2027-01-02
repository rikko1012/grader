"""GitHub -> Scout source-record inbox. Only Scout writes the serving history.

The isolated history job publishes source records, never local canonical ids or a
replacement of lol_games. Scout imports bounded batches before its normal build.
Older observations cannot overwrite newer local corrections. Nothing promotes a fit.
"""
import json
import os
from datetime import datetime, timezone

from . import store

SCHEMA = """CREATE TABLE IF NOT EXISTS lol_source_inbox (
    id BIGSERIAL PRIMARY KEY, tbl TEXT NOT NULL, skey TEXT NOT NULL,
    sha TEXT NOT NULL, data TEXT NOT NULL, event_time TEXT, seen_at TEXT NOT NULL,
    gone_at TEXT, producer TEXT NOT NULL, observation_key TEXT NOT NULL UNIQUE)"""
FIELDS = ("id", "tbl", "skey", "sha", "data", "event_time", "seen_at", "gone_at")
BATCH_SIZE = 500


def _observed_time(value):
    if not isinstance(value, str):
        raise ValueError("missing source timestamp")
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("source timestamp needs timezone")
    return stamp.astimezone(timezone.utc)


def _publish_batch(cur, batch):
    """Replace transport observations atomically, never the canonical history.

    The caller commits each bounded batch. A failed later batch can be retried
    without retaining a transaction containing the entire history and its WAL.
    """
    from psycopg2.extras import execute_values
    cur.execute("SET LOCAL statement_timeout = 30000")
    cur.execute("SET LOCAL TimeZone = 'UTC'")
    cur.execute("SELECT pg_advisory_xact_lock(hashtext('1time-lol-source-handoff'))")
    values = [tuple(r) + ("github-history", store.sha([r[0], r[1], r[2], r[5], r[6]])) for r in batch]
    # Reject delayed/equal observations BEFORE allocating another copy. A new
    # source sighting still gets a new id so existing consumers see the update.
    execute_values(cur, "WITH incoming(tbl,skey,sha,data,event_time,seen_at,gone_at,producer,observation_key) "
                   "AS (VALUES %s) INSERT INTO lol_source_inbox "
                   "(tbl,skey,sha,data,event_time,seen_at,gone_at,producer,observation_key) "
                   "SELECT * FROM incoming i WHERE NOT EXISTS (SELECT 1 FROM lol_source_inbox n "
                   "WHERE n.tbl=i.tbl AND n.skey=i.skey AND "
                   "GREATEST(n.seen_at::timestamptz,n.gone_at::timestamptz) >= GREATEST(i.seen_at::timestamptz,i.gone_at::timestamptz)) "
                   "ON CONFLICT (observation_key) DO NOTHING", values, page_size=BATCH_SIZE)
    inserted = cur.rowcount
    # Only inspect keys in this batch. No full-table self join or history-sized
    # transaction; original source revisions remain in collector/Scout stores.
    execute_values(cur, "WITH keys(tbl,skey) AS (VALUES %s) "
                   "DELETE FROM lol_source_inbox o USING lol_source_inbox n, keys k "
                   "WHERE o.tbl=k.tbl AND o.skey=k.skey AND n.tbl=o.tbl AND n.skey=o.skey AND "
                   "(GREATEST(n.seen_at::timestamptz,n.gone_at::timestamptz) > GREATEST(o.seen_at::timestamptz,o.gone_at::timestamptz) OR "
                   "(GREATEST(n.seen_at::timestamptz,n.gone_at::timestamptz) = GREATEST(o.seen_at::timestamptz,o.gone_at::timestamptz) AND n.id < o.id))",
                   [(r[0], r[1]) for r in batch], page_size=BATCH_SIZE)
    return inserted, cur.rowcount


def _connect(dsn):
    # no startup options: a pooled endpoint (Neon's PgBouncer) refuses them (hltv.py, 2026-10-11) - each transaction
    # sets its own statement timeout instead. Keepalives stop a dead connection from holding the worker's build loop.
    import psycopg2
    return psycopg2.connect(dsn, connect_timeout=10, keepalives=1, keepalives_idle=30, keepalives_interval=10,
                            keepalives_count=3)


def publish(con, dsn=None):
    """Publish this collector's latest source observations; retries are idempotent."""
    dsn = dsn or os.environ.get("LOL_HANDOFF_DSN")
    if not dsn:
        raise RuntimeError("LOL_HANDOFF_DSN is required: refusing an artifact-only history run")
    rows = con.execute("SELECT c.tbl, c.skey, c.sha, r.data, c.event_time, c.last_seen, c.gone_at "
                       "FROM lp_current c JOIN lp_rows r ON r.tbl=c.tbl AND r.skey=c.skey AND r.rev=c.rev")
    pg = _connect(dsn)
    count = inserted = superseded = batches = invalid = 0
    try:
        with pg:
            with pg.cursor() as cur:
                cur.execute("SET LOCAL statement_timeout = 30000")
                cur.execute("SELECT pg_advisory_xact_lock(hashtext('1time-lol-source-handoff'))")
                cur.execute(SCHEMA)
                cur.execute("CREATE INDEX IF NOT EXISTS lol_source_inbox_key ON lol_source_inbox (tbl, skey, id)")
        while batch := rows.fetchmany(BATCH_SIZE):
            valid = []
            for row in batch:
                try:
                    _observed_time(row[5])
                    if row[6] is not None:
                        _observed_time(row[6])
                except (TypeError, ValueError):
                    # Preserve the original row, diagnose it separately, and let
                    # unrelated valid keys continue instead of blocking all history.
                    store.quarantine(con, "handoff_publish", f"{row[0]}:{row[1]}",
                                     "invalid_source_timestamp", {"tbl": row[0], "skey": row[1]})
                    invalid += 1
                else:
                    valid.append(row)
            con.commit()
            if not valid:
                continue
            with pg, pg.cursor() as cur:
                added, removed = _publish_batch(cur, valid)
            count += len(valid)
            inserted += added
            superseded += removed
            batches += 1
        return {"published_records": count, "inserted_records": inserted, "committed_batches": batches,
                "superseded_removed": superseded, "invalid_source_timestamps": invalid,
                "destination": "Scout source inbox"}
    finally:
        pg.close()


def apply_records(con, records):
    """Import observations and advance the cursor in the same local transaction."""
    from . import ingest
    allowed = set(ingest.WINDOWED) | set(ingest.REFERENCE) | {"LE:Match", "LE:Game", "LE:PlayerGame"}
    result = {"imported": 0, "older": 0, "unchanged": 0, "rejected": 0}
    cursor = int(store.get_meta(con, "handoff_cursor", 0))
    with con:
        for r in records:
            if r["id"] <= cursor:
                continue
            cursor = r["id"]
            try:
                data = json.loads(r["data"])
            except (TypeError, ValueError):
                data = None
            if r["tbl"] not in allowed or not r["skey"] or not isinstance(data, dict) or store.sha(data) != r["sha"]:
                store.quarantine(con, "handoff", str(r["id"]), "invalid_source_record", {"tbl": r["tbl"]})
                result["rejected"] += 1
                continue
            current = con.execute("SELECT sha,last_seen,gone_at FROM lp_current WHERE tbl=? AND skey=?",
                                  (r["tbl"], r["skey"])).fetchone()
            try:
                incoming_seen = _observed_time(r["seen_at"])
                incoming_time = max(incoming_seen, _observed_time(r["gone_at"]) if r["gone_at"] else incoming_seen)
            except (TypeError, ValueError):
                store.quarantine(con, "handoff", str(r["id"]), "invalid_source_timestamp", {"tbl": r["tbl"]})
                result["rejected"] += 1
                continue
            try:
                local_seen = _observed_time(current["last_seen"]) if current else None
                local_time = max(local_seen, _observed_time(current["gone_at"]) if current["gone_at"] else local_seen) if current else None
            except (TypeError, ValueError):
                store.quarantine(con, "handoff", str(r["id"]), "invalid_local_timestamp",
                                 {"tbl": r["tbl"], "skey": r["skey"]})
                result["rejected"] += 1
                continue
            if current and incoming_time <= local_time:
                result["older"] += 1
                continue
            if current and incoming_seen <= local_seen:
                # only the removal is newer (a tombstone): mark it gone, never put the collector's older data over
                # a newer local revision
                if current["gone_at"]:
                    result["unchanged"] += 1
                else:
                    con.execute("UPDATE lp_current SET gone_at=? WHERE tbl=? AND skey=?", (r["gone_at"], r["tbl"], r["skey"]))
                    result["imported"] += 1
                continue
            same = current and current["sha"] == r["sha"] and current["gone_at"] == r["gone_at"]
            store.put_rows(con, r["tbl"], [data], lambda _: r["skey"], lambda _: r["event_time"], None, r["seen_at"])
            if r["gone_at"]:
                con.execute("UPDATE lp_current SET gone_at=? WHERE tbl=? AND skey=?", (r["gone_at"], r["tbl"], r["skey"]))
            result["unchanged" if same else "imported"] += 1
        store.set_meta(con, "handoff_cursor", cursor)
        if result["imported"]:
            store.set_meta(con, "dirty", store.now_iso())
        if records:                     # an empty poll keeps the last import's counts on the status page
            store.set_meta(con, "last_handoff", dict(result, cursor=cursor, at=store.now_iso()))
    return result


def consume(con, dsn=None, limit=500):
    from . import pg_home
    dsn = dsn or pg_home.dsn(con)
    if not dsn:
        return {"configured": False}
    pg = _connect(dsn)
    try:
        with pg, pg.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout = 30000")
            # The producer creates the table. A not-yet-published inbox is normal.
            cur.execute("SELECT to_regclass('public.lol_source_inbox')")
            if cur.fetchone()[0] is None:
                return {"configured": True, "waiting_for_first_publish": True}
            cur.execute("SELECT id,tbl,skey,sha,data,event_time,seen_at,gone_at FROM lol_source_inbox "
                        "WHERE id > %s ORDER BY id LIMIT %s", (int(store.get_meta(con, "handoff_cursor", 0)), limit))
            records = [dict(zip(FIELDS, row)) for row in cur.fetchall()]
        return dict(apply_records(con, records), configured=True)
    finally:
        pg.close()


if __name__ == "__main__":
    con = store.connect()
    try:
        report = publish(con)
        print(json.dumps(report))
        if report.get("invalid_source_timestamps"):
            raise SystemExit("history handoff incomplete: source timestamps quarantined; originals preserved")
    except Exception as exc:
        # Database errors can contain credentials: report only the type.
        raise SystemExit("history handoff failed: " + type(exc).__name__) from None
    finally:
        con.close()
