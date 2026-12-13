"""Small, read-only CS2 report reader, kept outside the model's source hash."""

from contextlib import closing
from pathlib import Path
import sqlite3
import time

from sports import jsonstream
from . import quality, quality_sources


def _rows(con, blob, now, end):
    """Read exactly one complete export. Nothing is published until its end validates."""
    seen = set()
    challengers = []
    batch = []
    generated = None
    for key, array, value in jsonstream.members(iter(lambda: blob.read(65536), b"")):
        if time.monotonic() > end:
            raise quality.Bound
        if not array or value is jsonstream.START:
            if key in seen:
                raise ValueError("duplicate key")
            seen.add(key)
            if key in {"rows", "challengers", "pushes"} and not array:
                raise ValueError("array required")
            if key == "at":
                generated = quality.stamp(value)
                if not 0 <= now - generated <= 3600:
                    raise ValueError("stale export")
            if key == "rows" and ("challengers" not in seen or generated is None):
                raise ValueError("missing export header")
            continue
        if key == "challengers":
            if len(challengers) >= 512:
                raise quality.Bound
            challengers.append(value)
        elif key == "rows":
            batch.append(value)
            if len(batch) == 128:
                yield from quality_sources.cs2(con, {"challengers": challengers, "rows": batch}, generated)
                batch.clear()
        elif key == "pushes":
            yield dict(sport="cs2", result="push", at=value["start"])
    if not {"at", "challengers", "rows", "pushes"} <= seen:
        raise ValueError("incomplete P1 export")
    yield from quality_sources.cs2(con, {"challengers": challengers, "rows": batch}, generated)


def observations(db, now, limit):
    # Model child has exited. Keep one consistent, short reader snapshot.
    with closing(sqlite3.connect(Path(db).resolve().as_uri() + "?mode=ro", uri=True, timeout=0.2)) as con:
        con.execute("PRAGMA query_only=ON")
        con.execute("PRAGMA cache_size=-2048")
        con.execute("BEGIN")
        row = con.execute("SELECT rowid FROM meta WHERE k='p1_units'").fetchone()
        if row is None:
            raise ValueError("missing export")
        with con.blobopen("meta", "v", row[0], readonly=True) as payload:
            yield from _rows(con, payload, now, time.monotonic() + limit)


def capture(db, *, now=None, budget=5.0):
    now = time.time() if now is None else now
    return quality.write(
        Path(db).parent, "cs2", lambda: observations(db, now, budget), now=now, budget=budget
    )
