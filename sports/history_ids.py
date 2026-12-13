"""Resolve player ids for the rotating NBA/NFL game log worker.

A single confirmed current open offer is sufficient. Use the indexed slate
to locate candidates and rule out every later revision, including remaps
outside the slate. No duplicate payload decode for a confirmed player.
"""
from collections import defaultdict
import os

from . import store
from .contracts import from_dict

PAGE = 400


def enabled():
    return os.environ.get("SPORTS_HISTORY_IDS_1213", "1").strip().lower() in ("1", "on", "true", "yes")


def supported(con):
    indexes = {r[1] for r in con.execute("PRAGMA main.index_list(records)")}
    return {"records_event", "records_offer_seen"} <= indexes


def _ids(con, league, slate, at):
    candidates = defaultdict(list)
    events = sorted(slate)
    for i in range(0, len(events), PAGE):
        group = events[i:i + PAGE]
        marks = ",".join("?" for _ in group)
        sql = f"""SELECT rid,player_id FROM records
                  WHERE rid IN (SELECT rid FROM records INDEXED BY records_event
                      WHERE kind='offer' AND event_id IN ({marks}) AND known_at<=?)
                    AND league=? AND late=0 AND player_id IS NOT NULL
                  ORDER BY rid"""
        for rid, pid in con.execute(sql, (*group, at, league)):
            if ":espn:" in pid:
                candidates[pid].append(rid)

    found = set()
    while candidates:
        # Start with the newest row per player. A thin or withdrawn slate
        # can have few ids left. Fill each bounded read with further offers.
        batch = {}
        per_player = max(1, PAGE // len(candidates))
        for pid, ids in candidates.items():
            for _ in range(min(per_player, len(ids))):
                batch[ids.pop()] = pid
            if len(batch) >= PAGE:
                break
        marks = ",".join("?" for _ in batch)
        sql = f"""SELECT x.rid,x.payload FROM records x
                  WHERE x.rid IN ({marks})
                    AND NOT EXISTS (
                        SELECT 1 FROM records n INDEXED BY records_offer_seen
                        WHERE n.kind='offer' AND n.source=x.source AND n.league=?
                        AND n.source_key=x.source_key AND n.late=0
                        AND n.revision>x.revision AND n.known_at<=?)"""
        for rid, data in con.execute(sql, (*sorted(batch), league, at)):
            pid = batch[rid]
            if pid in found:
                continue
            row = from_dict(store._unpack(data))
            if row.player_id != pid:
                raise ValueError("offer player projection is inconsistent")
            if row.availability == "open" and row.event_id in slate:
                found.add(pid)
        for pid in set(batch.values()):
            if pid in found or not candidates[pid]:
                del candidates[pid]
    return sorted(found)


def players(con, league, events, at):
    """A short read transaction keeps the row ids and their availability together."""
    in_tx = con.in_transaction
    if not in_tx:
        con.execute("BEGIN")
    try:
        return _ids(con, league, set(events), at)
    finally:
        if not in_tx:
            con.rollback()
