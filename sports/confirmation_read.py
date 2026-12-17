"""Use the unchanged confirmed_at definition, without a random DB lookup per attachment."""

from __future__ import annotations
from itertools import islice
import os
import sqlite3

from . import store

SIZE = 384


def enabled():
    return os.environ.get("SPORTS_CONFIRM_BATCH_1213", "1").strip().lower() not in {"off", "false", "no", "0"}


def _read(con, batch, as_of, key=None):
    """Preserve order, ignore index collisions, future confirmations and A -> B -> A flaps.

    Read the key index in lexical order and payloads in rowid order. This store has
    one confirmation per hash, *not* one per forecast_id. Check both.
    """
    key = key or store.forecast_key
    keys = [key(fc) for fc, _ in batch]
    try:
        matched = {
            k: (fid, seen)
            for k, fid, seen in con.execute(
                "SELECT input_key, forecast_id, confirmed_at FROM forecast_keys WHERE rowid IN ("
                "SELECT rowid FROM forecast_keys WHERE input_key IN (" + ",".join("?" for _ in keys) + "))",
                keys,
            )
        }
    except sqlite3.Error:
        # Pre-migration files, non-rowid fixtures, older SQLite, variable limits, interrupted read.
        return [store.confirmed_at(con, fc, as_of) for fc, _ in batch]
    out = []
    for key, (fc, _) in zip(keys, batch):
        fid, stamp = matched.get(key, (None, None))
        c = str(stamp) if stamp else None
        if fid != fc.forecast_id or not c or (as_of and c > as_of) or c <= (fc.forecast_at or ""):
            c = None
        out.append(c)
    return out


def attach(con, items, as_of, by_conf, key=None):
    """Input elements are (forecast, tuple of hits). First-in tie break and hit order unchanged.
    key: forecast -> its input key (default store.forecast_key), for a caller that still holds the stored dicts."""
    if not by_conf or not enabled():
        for fc, hits in items:
            yield fc, hits, store.confirmed_at(con, fc, as_of) if by_conf else None
        return
    pending = iter(items)
    while page := list(islice(pending, SIZE)):
        times = _read(con, page, as_of, key)
        for (fc, hits), confirmed_at in zip(page, times):
            yield fc, hits, confirmed_at
