"""Immutable pregame context versions. Newly fetched facts are never backdated."""
import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from .identity import instant
from .catalog import NEW_SPORTS
from . import source_archive
MAX_BYTES=128*1024*1024


def content(value):
    if isinstance(value,dict):return {k:content(v) for k,v in value.items() if k!='observed_at'}
    if isinstance(value,list):return [content(v) for v in value]
    return value


def append(directory,sport,kind,object_id,value,observed_at):
    if sport not in NEW_SPORTS or kind not in ('event','roster'):raise ValueError('unsupported fact')
    at=instant(observed_at).isoformat();path=Path(directory)/'pregame.db';path.parent.mkdir(parents=True,exist_ok=True)
    payload=json.dumps(content(value),sort_keys=True,separators=(',',':'),allow_nan=False)
    if len(payload.encode())>1_000_000:raise ValueError('pregame fact exceeds size bound')
    digest=hashlib.sha256(payload.encode()).hexdigest()
    with closing(sqlite3.connect(path,timeout=3)) as con,con:
        con.execute('PRAGMA journal_mode=WAL')
        con.execute('CREATE TABLE IF NOT EXISTS facts(id INTEGER PRIMARY KEY,sport TEXT,kind TEXT,object_id TEXT,known_at TEXT,digest TEXT,payload TEXT)')
        con.execute('CREATE INDEX IF NOT EXISTS fact_latest ON facts(sport,kind,object_id,known_at DESC,id DESC)')
        con.execute('BEGIN IMMEDIATE')
        # latest version over live + archived segments (ns-src-archive-1)
        previous=source_archive.FactPrevious(con,path.parent)((sport,kind,str(object_id)))
        if previous and previous[1]>at:raise ValueError('cannot append a backdated pregame fact')
        if previous and previous[0]==digest:return False
        # Reserve the incoming payload plus index/WAL overhead while holding the
        # writer lock. Checking only the old size let a large fact cross the cap.
        reserved = 3 * (len(payload.encode('utf-8')) + 2048)
        if source_archive.live_bytes(con,path) + reserved > MAX_BYTES:
            source_archive.request(path)
            raise RuntimeError('pregame capacity reached; archive required')
        con.execute('INSERT INTO facts(sport,kind,object_id,known_at,digest,payload) VALUES(?,?,?,?,?,?)',
                    (sport,kind,str(object_id),at,digest,payload))
        return True


def as_of(directory,sport,kind,object_id,at):
    path=Path(directory)/'pregame.db'
    if not path.exists():return None
    with source_archive.view(path,'pregame','sport=? AND kind=? AND object_id=?',(sport,kind,str(object_id))) as con:
        row=con.execute('SELECT known_at,payload FROM facts WHERE sport=? AND kind=? AND object_id=? AND known_at<=? ORDER BY known_at DESC,id DESC LIMIT 1',
                         (sport,kind,str(object_id),instant(at).isoformat())).fetchone()
    return {'known_at':row[0],'facts':json.loads(row[1])} if row else None
