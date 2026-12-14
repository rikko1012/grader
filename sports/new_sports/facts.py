"""Immutable pregame context versions. Newly fetched facts are never backdated."""
import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from datetime import timedelta
from .identity import instant
from .catalog import NEW_SPORTS
from . import source_archive
MAX_BYTES=128*1024*1024


def content(value):
    if isinstance(value,dict):return {k:content(v) for k,v in value.items() if k!='observed_at'}
    if isinstance(value,list):return [content(v) for v in value]
    return value


def append(directory,sport,kind,object_id,value,observed_at):
    return _save(directory,sport,object_id,[(kind,value)],observed_at)


def cod_fixture(directory, event, roster, observed_at):
    """Preserve an actual near-lock read, once, even if the names did not change.

    The prior timestamps remain in place. Only an observation made in the final
    30 minutes may supply this proof. The two writes succeed or roll back together.
    """
    if (event.get("sport") != "cod" or event.get("source") != "breakingpoint"
            or not event["id"].startswith("cod:breakingpoint:")
            or instant(event["observed_at"]) != instant(observed_at)
            or any(p["event_id"] != event["id"] or p["sport"] != "cod"
                   or instant(p["observed_at"]) != instant(observed_at) for p in roster)):
        raise ValueError("fixture observation mismatch")
    proof_after = None
    if event.get("status") == "scheduled":
        start = instant(event["start"])
        if 0 < (start - instant(observed_at)).total_seconds() <= 1800:
            proof_after = start - timedelta(minutes=30)
    return _save(directory, "cod", event["id"], [("event", event), ("roster", roster)],
                 observed_at, proof_after=proof_after)


def _save(directory, sport, object_id, parts, observed_at, *, proof_after=None):
    if sport not in NEW_SPORTS or any(k not in ("event", "roster") for k, _ in parts):
        raise ValueError("unsupported fact")
    at = instant(observed_at).isoformat()
    path = Path(directory) / "pregame.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    values = []
    for kind,value in parts:
        payload = json.dumps(content(value), sort_keys=True, separators=(",",":"), allow_nan=False)
        if len(payload.encode()) > 1_000_000:
            raise ValueError("pregame fact exceeds size bound")
        values.append((kind, hashlib.sha256(payload.encode()).hexdigest(), payload))
    with closing(sqlite3.connect(path,timeout=3)) as con,con:
        con.execute('PRAGMA journal_mode=WAL')
        con.execute('CREATE TABLE IF NOT EXISTS facts(id INTEGER PRIMARY KEY,sport TEXT,kind TEXT,object_id TEXT,known_at TEXT,digest TEXT,payload TEXT)')
        con.execute('CREATE INDEX IF NOT EXISTS fact_latest ON facts(sport,kind,object_id,known_at DESC,id DESC)')
        con.execute('BEGIN IMMEDIATE')
        previous = source_archive.FactPrevious(con,path.parent)
        changes = []
        for kind, digest, payload in values:
            last = previous((sport,kind,str(object_id)))
            if last and last[1] > at:
                raise ValueError("cannot append a backdated pregame fact")
            if last and last[0] == digest and (proof_after is None or instant(last[1]) >= proof_after):
                continue
            changes.append((sport,kind,str(object_id),at,digest,payload))
        if not changes:
            return False
        # Reserve the entire observation under the same write lock.
        reserved = sum(3 * (len(row[-1].encode()) + 2048) for row in changes)
        if source_archive.live_bytes(con,path) + reserved > MAX_BYTES:
            source_archive.request(path)
            raise RuntimeError("pregame capacity reached; archive required")
        con.executemany("INSERT INTO facts(sport,kind,object_id,known_at,digest,payload) VALUES(?,?,?,?,?,?)", changes)
        return True


def as_of(directory,sport,kind,object_id,at):
    path=Path(directory)/'pregame.db'
    if not path.exists():return None
    with source_archive.view(path,'pregame','sport=? AND kind=? AND object_id=?',(sport,kind,str(object_id))) as con:
        row=con.execute('SELECT known_at,payload FROM facts WHERE sport=? AND kind=? AND object_id=? AND known_at<=? ORDER BY known_at DESC,id DESC LIMIT 1',
                         (sport,kind,str(object_id),instant(at).isoformat())).fetchone()
    return {'known_at':row[0],'facts':json.loads(row[1])} if row else None
