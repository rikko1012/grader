"""Bounded, read-only current-slate join for the NBA/NFL board builder.

The former pass collected identities, did a second lookup per identity, decoded
every current revision, then read the slate again for the revision ledger.
One traversal and a guarded rowid fetch preserve the same inputs at the cutoff.
The worker and the forecast model do not import this module.
"""

import os
from . import store
from .contracts import from_dict

BATCH = 400


def enabled():
    return os.environ.get("SPORTS_SLATE_READ_1213", "1").strip().lower() in ("1", "true", "on", "yes")


def current(con, league, event_ids, as_of):
    """Return current rows on the slate in the historical source/key order,
    plus the exact record->identity ledger used for old forecast attachments.
    A newer withdrawal or remap *outside the slate* must still suppress the old row.
    """
    event_ids = set(event_ids)
    ids = sorted(event_ids)
    revs = {}
    heads = {}
    for i in range(0, len(ids), BATCH):
        group = ids[i : i + BATCH]
        cond = ",".join("?" for _ in group)
        # The event index is sufficient to locate all eligible rids. Follow records
        # by physical order for each batch, regardless of how old the league is.
        query = f"""SELECT rid,record_id,source,source_key,revision,league,late
                    FROM records WHERE rid IN (
                    SELECT rid FROM records INDEXED BY records_event
                    WHERE kind='offer' AND event_id IN ({cond}) AND known_at<=?)"""
        for row in con.execute(query, (*group, as_of)):
            rid, key, source, identity, rev, actual_league, late = row
            # Keep every as-of revision (including late), exactly as _offer_revisions.
            revs[key] = (source, identity, rev)
            if late != 0 or actual_league != league:
                continue
            k = source, identity
            prior = heads.get(k)
            if prior is None or rev > prior[0]:
                heads[k] = (rev, rid)
    selected = {}
    rids = sorted(r for _, r in heads.values())
    for i in range(0, len(rids), BATCH):
        part = rids[i : i + BATCH]
        sql = f"""SELECT x.record_id,x.source,x.source_key,x.revision,x.known_at,x.last_seen_at,
                       x.last_source_updated_at,x.payload
                FROM records x
                WHERE x.rid IN ({",".join("?" for _ in part)})
                AND NOT EXISTS (
                    SELECT 1 FROM records n INDEXED BY records_current
                    WHERE n.kind='offer' AND n.source=x.source AND n.source_key=x.source_key
                      AND n.late=0 AND n.revision>x.revision AND n.league=? AND n.known_at<=?)"""
        for r in con.execute(sql, (*part, league, as_of)):
            key = r["source"], r["source_key"]
            if heads.get(key, (None,))[0] != r["revision"]:
                raise ValueError("slate revision changed during read")
            row = from_dict(store._unpack(r["payload"]))
            if row.availability != "open" or row.event_id not in event_ids:
                continue
            meta = {
                k: r[k]
                for k in ("known_at", "revision", "last_seen_at", "last_source_updated_at", "source_key")
            }
            selected[key] = (r["record_id"], row, meta)
    return [selected[k] for k in sorted(selected)], revs
