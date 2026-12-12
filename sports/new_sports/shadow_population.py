"""Bounded population prefetch for the single-sport shadow worker."""
import json
from datetime import timedelta
from pathlib import Path

from . import forecast, source_archive
from .forecast import MODES, NEW_SPORTS, POPULATION_DAYS, POPULATION_LIMIT, REPLAY_LAG_H, instant


def stream_rows(path, sport, at, *, mode="observed"):
    """Same ordering, source revision and as-of rules as ns-base-3 population_rows.
    Stream instead of fetchall and reuse repeated strings within this batch only.
    Keep every field. The reference implementation stays frozen for scoring.
    """
    if sport not in NEW_SPORTS:
        raise ValueError("unknown expansion sport")
    if mode not in MODES:
        raise ValueError("unknown availability mode")
    path = Path(path)
    if not path.exists():
        return []
    cut = instant(at)
    low = (cut - timedelta(days=POPULATION_DAYS)).isoformat()
    # live + archived segments (ns-base-3): segments are pruned by the same string comparison as `start>=?` below
    with source_archive.view(path, "history", "sport=? AND start>=?", (sport, low), start_from=low) as con:
        imported = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='import_availability'").fetchone()
        if mode == "observed":
            where, params = " AND observed<=? AND start<? AND start>=?", [cut.isoformat(), cut.isoformat(), low]
            if imported:
                where += (" AND NOT EXISTS (SELECT 1 FROM import_availability i WHERE i.revision=observations.revision"
                          " AND i.imported_at>?)")
                params.append(cut.isoformat())
        elif mode == "replay_event_start":
            where, params = " AND start<=? AND start>=?", [(cut - timedelta(hours=REPLAY_LAG_H)).isoformat(), low]
        else:
            raise ValueError("unknown availability mode")
        avail = ("(SELECT i.imported_at FROM import_availability i WHERE i.revision=observations.revision)"
                 if imported else "NULL")
        # Rank narrow row references first. Carrying every JSON payload through
        # both SQLite sorts spills hundreds of MB for a full season. The outer
        # lookup is in the same snapshot (archive unions retain original rowids).
        rows = con.execute("SELECT (SELECT p.payload FROM observations p WHERE p.rowid=chosen.rid),"
                           " chosen.imported_at, chosen.revision FROM ("
                           "SELECT rid,imported_at,revision FROM (SELECT rowid AS rid,start,revision," + avail + " AS imported_at,"
                           " ROW_NUMBER() OVER (PARTITION BY player,event,scope"
                           " ORDER BY observed DESC,rowid DESC) AS rn FROM observations WHERE sport=?" + where +
                           ") WHERE rn=1 ORDER BY start DESC LIMIT ?) chosen", [sport, *params, POPULATION_LIMIT])
        # Stream the cursor instead of keeping 60k serialized and decoded rows at once.
        out, pool = [], {}
        def share(pairs):
            return {pool.setdefault(k, k): pool.setdefault(v, v) if isinstance(v, str) and len(v) < 80 else v
                    for k, v in pairs}

        for payload, imported_at, revision in rows:
            r = json.loads(payload, object_pairs_hook=share)
            r["_revision"] = revision
            if imported_at:
                r["source_known_at"], r["imported_at"] = r["known_at"], imported_at
                r["known_at"] = max(r["known_at"], imported_at, key=instant)
            out.append(r)
    return out


def warm(root, sport, at):
    """Match the forecaster's cache key. Never carry a different history generation into this run."""
    path = Path(root) / sport / "history.db"
    try:
        stamp = (str(path), path.stat().st_mtime_ns, instant(at).isoformat(), "observed")
    except FileNotFoundError:
        return
    if stamp not in forecast._POP_CACHE:
        forecast._POP_CACHE.clear()
        forecast._POP_CACHE[stamp] = (stream_rows(path, sport, at), {})
