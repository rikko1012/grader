"""Verified, additive history handoff. No database replacement or grade writes.

Input must be a checksum-verified snapshot obtained by the trusted artifact
downloader. This module does not grant trust to an arbitrary supplied checksum.
It supports the seven expansion observation stores only, not NBA/NFL or soccer.
"""
import hashlib
import json
import shutil
import sqlite3
import tempfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from . import store
from .catalog import NEW_SPORTS

COLUMNS = ('revision', 'sport', 'player', 'event', 'scope', 'start', 'observed', 'payload')
MAX_SOURCE_BYTES = 512 * 1024**2
RESERVE_BYTES = 2 * 1024**3
SOURCES = {'mlb':'mlb','nhl':'nhl','wnba':'espn','cbb':'espn','cfb':'espn',
           'valorant':'vlr','cod':'breakingpoint'}


def checked_row(record, sport, now):
    row = json.loads(record[7])
    store.validate(row)
    if row['sport'] != sport:
        raise ValueError('mixed sport snapshot')
    prefix=sport+':'+SOURCES[sport]+':'
    if row.get('source')!=SOURCES[sport] or any(not row[k].startswith(prefix) for k in ('player_id','event_id')):
        raise ValueError('unexpected history source identity')
    actual = (row['sport'], row['player_id'], row['event_id'], row['scope'], row['start'], row['observed_at'])
    if tuple(record[1:7]) != actual:
        raise ValueError('history index does not match payload')
    if datetime.fromisoformat(row['observed_at'].replace('Z', '+00:00')) > now:
        raise ValueError('future observation')
    content = {k:v for k,v in row.items() if k not in ('observed_at','known_at')}
    encoded = json.dumps(content, sort_keys=True, separators=(',', ':'), allow_nan=False)
    if len(encoded) > 32768:
        raise ValueError('oversized history observation')
    revision = hashlib.sha256((encoded+'|'+row['observed_at']).encode()).hexdigest()
    if record[0] != revision:
        raise ValueError('history revision checksum mismatch')


def merge(source, destination, *, sport, sha256, max_rows=2000, max_mb=512, now=None):
    """Resume a bounded atomic batch after validating the complete input.

    Original timestamps and revisions survive; import availability is recorded
    separately so importing old data cannot leak it into earlier model replays.
    Existing observations (including later corrections) are never overwritten.
    """
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if sport not in NEW_SPORTS or source == destination:
        raise ValueError('invalid history handoff target')
    if not 1 <= max_rows <= 2000 or not 0 < max_mb <= 4096:
        raise ValueError('invalid import budget')
    if len(sha256) != 64 or any(c not in '0123456789abcdef' for c in sha256):
        raise ValueError('invalid checksum')
    if not source.is_file() or source.stat().st_size > MAX_SOURCE_BYTES:
        raise ValueError('missing or oversized snapshot')
    wal = Path(str(source)+'-wal')
    if wal.exists() and wal.stat().st_size:
        raise ValueError('snapshot must be checkpointed before transfer')
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError('import time must be timezone-aware')
    imported_at = now.astimezone(timezone.utc).isoformat()
    destination.parent.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(destination.parent).free < RESERVE_BYTES + source.stat().st_size:
        raise RuntimeError('disk reserve reached; preserved source and destination')
    # Validate a private copy so a downloader cannot swap the input mid-import.
    with tempfile.TemporaryDirectory(prefix='history-import-', dir=destination.parent) as folder:
        snapshot = Path(folder)/'snapshot.db'
        digest = hashlib.sha256()
        copied = 0
        with source.open('rb') as src, snapshot.open('wb') as dst:
            while chunk := src.read(1024*1024):
                copied += len(chunk)
                if copied > MAX_SOURCE_BYTES:
                    raise ValueError('snapshot grew beyond import limit')
                digest.update(chunk); dst.write(chunk)
        if digest.hexdigest() != sha256:
            raise ValueError('snapshot checksum mismatch')
        with closing(sqlite3.connect(snapshot.as_uri()+'?mode=ro', uri=True, timeout=3)) as incoming:
            incoming.execute('PRAGMA trusted_schema=OFF')
            if incoming.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
                raise ValueError('snapshot integrity failed')
            columns = tuple(r[1] for r in incoming.execute('PRAGMA table_info(observations)'))
            if columns != COLUMNS:
                raise ValueError('unsupported history schema')
            for record in incoming.execute('SELECT * FROM observations'):
                checked_row(record, sport, now)
            with closing(store.open_store(destination)) as live:
                live.execute('CREATE TABLE IF NOT EXISTS history_imports (sha256 TEXT PRIMARY KEY, cursor INTEGER NOT NULL, complete INTEGER NOT NULL)')
                live.execute('CREATE TABLE IF NOT EXISTS import_availability (revision TEXT PRIMARY KEY, imported_at TEXT NOT NULL, sha256 TEXT NOT NULL)')
                live.commit()
                with live:
                    live.execute('BEGIN IMMEDIATE')
                    progress = live.execute('SELECT cursor,complete FROM history_imports WHERE sha256=?', (sha256,)).fetchone()
                    cursor = progress[0] if progress else 0
                    batch = incoming.execute('SELECT rowid,* FROM observations WHERE rowid>? ORDER BY rowid LIMIT ?', (cursor,max_rows)).fetchall()
                    additions = []
                    for record in batch:
                        previous = live.execute('SELECT * FROM observations WHERE revision=?', (record[1],)).fetchone()
                        if previous is not None and tuple(previous) != tuple(record[1:]):
                            raise ValueError('existing history revision conflicts with import')
                        if previous is None:
                            additions.append(record[1:])
                    size = sum(p.stat().st_size for p in (destination,Path(str(destination)+'-wal')) if p.exists())
                    # Conservative allowance covers row/index/WAL overhead. No pruning.
                    required = sum(len(r[7].encode())+2048 for r in additions)*3
                    if additions and size+required > max_mb*1024**2:
                        raise RuntimeError('history import capacity reached; originals retained')
                    live.executemany('INSERT INTO observations VALUES (?,?,?,?,?,?,?,?)', additions)
                    live.executemany('INSERT INTO import_availability VALUES (?,?,?)',
                                     ((r[0],imported_at,sha256) for r in additions))
                    if batch:
                        cursor = batch[-1][0]
                    complete = incoming.execute('SELECT 1 FROM observations WHERE rowid>? LIMIT 1', (cursor,)).fetchone() is None
                    live.execute('INSERT OR REPLACE INTO history_imports VALUES (?,?,?)', (sha256,cursor,int(complete)))
                return {'added':len(additions),'examined':len(batch),'complete':complete,'sha256':sha256,'cursor':cursor}


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--sport', choices=NEW_SPORTS, required=True)
    parser.add_argument('--sha256', required=True)
    parser.add_argument('--max-rows', type=int, default=2000)
    args = parser.parse_args()
    result = merge(args.source, args.root/args.sport/'history.db', sport=args.sport,
                   sha256=args.sha256, max_rows=args.max_rows)
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()
