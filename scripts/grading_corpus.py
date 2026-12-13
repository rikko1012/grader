"""Read-only PG-05C audit of preserved soccer and tennis worker data.

This reader is for a stopped, integrity-checked GitHub copy ONLY. Never read
a running server database using immutable=1. Archived result revisions must
not disappear when a competition rolls over. No import or publication.
"""

from collections import Counter
from pathlib import Path
import gzip
import hashlib
import json
import lzma
import re
import sqlite3
from zipfile import ZipFile

from sports import store
from sports.contracts import from_dict


def paired_pages(path, sport):
    """Validate every page, inclusive position, cutoff and terminal cursor."""
    files = sorted(Path(path).glob("*.json.gz"))
    if sport not in ("soccer", "tennis") or not files or len(files) > 5000:
        raise ValueError("unknown sport or missing/excess pages")
    top = None
    n = 0
    for i, path in enumerate(files):
        if path.name != f"{i:05d}.json.gz":
            raise ValueError("noncontiguous page file")
        with gzip.open(path, "rb") as z:
            body = z.read(1800001)
        if len(body) > 1800000:
            raise ValueError("oversize evidence")
        d = json.loads(body)
        if (
            d.get("sport") != sport
            or d.get("version") != "expansion-pairs-1"
            or not re.fullmatch(r"[0-9]+-[0-9]+", d.get("through") or "")
        ):
            raise ValueError("invalid evidence header")
        if i == 0:
            top = d["through"]
            limit = int(top.split("-")[0])
        if (
            d["through"] != top
            or not isinstance(d.get("rows"), list)
            or len(d["rows"]) > 400
            or (not d["rows"] and limit)
        ):
            raise ValueError("inconsistent evidence")
        for row in d["rows"]:
            n += 1
            if type(row.get("pos")) is not int or row.get("pos") != n or row.get("sport") != sport:
                raise ValueError("wrong row identity")
        if d["next"] is not None and type(d["next"]) is not int:
            raise ValueError("wrong cursor type")
        if n > limit or d["next"] != (None if n == limit else n) or (n == limit) != (i == len(files) - 1):
            raise ValueError("missing or duplicate evidence")
        yield d


def _verify(row):
    payload = store._unpack(row["payload"])
    if not isinstance(payload, dict) or payload.get("kind") != row["kind"]:
        raise ValueError("wrong data kind")
    if payload.get("event_id") != row["event_id"] or payload.get("known_at") != row["known_at"]:
        raise ValueError("identity or timing mismatch")
    expected = from_dict(payload)
    if expected.content_hash() != row["content_hash"].split("~", 1)[0]:
        raise ValueError("payload mismatch")
    if expected.identity() != (row["source"], row["source_key"]):
        raise ValueError("source mismatch")
    return payload


def cold(db, z, sport, comp):
    """Validate the archive digest and the exact sparse index for EVERY part."""
    seen = set()
    names = Counter(z.namelist())
    if db.execute("SELECT 1 FROM archive_rows LIMIT 1").fetchone():
        raise ValueError("unrecognized earlier archive generation")
    for m in db.execute("SELECT * FROM archive_files ORDER BY id"):
        leaf = m["file"]
        if (
            m["kind"] != "result"
            or m["league"] != comp
            or not re.fullmatch(r"[-a-zA-Z0-9_.]+[.]jsonl[.]xz", leaf)
        ):
            raise ValueError("foreign archive part")
        name = f"expansion/{sport}/{comp}/archive/records/{leaf}"
        if names[name] != 1 or not 0 < m["bytes"] == z.getinfo(name).file_size <= 16_000_000:
            raise ValueError("part missing, duplicate or wrong size")
        idx = [
            tuple(r)
            for r in db.execute(
                "SELECT r.ln,r.rid,r.revision,r.late FROM arch_segs s "
                "JOIN arch_revs r ON r.seg=s.id WHERE s.file=? ORDER BY r.ln",
                (m["id"],),
            )
        ]
        if len(idx) != m["rows"] or not 0 < len(idx) <= 10000:
            raise ValueError("incomplete archive index")
        obj = lzma.LZMADecompressor(memlimit=64 << 20)
        raw = obj.decompress(z.read(name), max_length=64 << 20)
        if not obj.eof or obj.unused_data or hashlib.sha256(raw).hexdigest() != m["sha256"]:
            raise ValueError("bad or incomplete archive")
        lines = raw.splitlines()
        if len(lines) != len(idx):
            raise ValueError("archive count")
        for i, line in enumerate(lines):
            row = json.loads(line)
            if (
                row["rid"] in seen
                or (i, row["rid"], row["revision"], row["late"]) != idx[i]
                or row["kind"] not in ("context", "stat")
            ):
                raise ValueError("archive revision mismatch")
            seen.add(row["rid"])
            yield row
    if len(seen) != db.execute("SELECT COUNT(*) FROM arch_revs").fetchone()[0]:
        raise ValueError("dangling archive row")


def records(path, history_zip, sport, comp, audit):
    """Stream exact provenance. Callers exhaust and check before writing output."""
    if sport not in {"tennis", "soccer"} or not re.fullmatch(r"[a-z0-9][.a-z0-9_-]*", comp) or audit:
        raise ValueError("sport or store name")
    uri = Path(path).resolve().as_uri() + "?mode=ro&immutable=1"
    db = sqlite3.connect(uri, uri=True)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA trusted_schema=OFF")
        if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("history copy integrity")
        if db.execute("SELECT 1 FROM arch_revs r JOIN records v ON r.rid=v.rid LIMIT 1").fetchone():
            raise ValueError("overlapping archive")
        with ZipFile(history_zip) as z:
            for kind, rows in (
                ("cold", cold(db, z, sport, comp)),
                (
                    "online",
                    db.execute("SELECT * FROM records WHERE kind IN ('event','context','stat') ORDER BY rid"),
                ),
            ):
                for row in rows:
                    payload = _verify(row)
                    audit[kind] += 1
                    if row["late"] != 0:
                        audit["late"] += 1
                        continue
                    if not row["known_at"] or not row["event_id"]:
                        audit["missing_identity_or_time"] += 1
                        continue
                    fields = row["event_id"].split(":")
                    if (
                        len(fields) < 4
                        or fields[2] != comp
                        or fields[0] not in (("atp", "wta") if sport == "tennis" else ("soccer",))
                        or fields[0] != payload["league"]
                    ):
                        raise ValueError("wrong event family")
                    yield payload, int(row["revision"]), int(row["rid"])
        audit["complete"] = 1
    finally:
        db.close()
