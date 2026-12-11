"""Verified, additive history handoff. No database replacement or grade writes.

Input must be a checksum-verified snapshot obtained by the trusted artifact
downloader. This module does not grant trust to an arbitrary supplied checksum.
It supports the seven expansion observation stores only, not NBA/NFL or soccer.
"""
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import source_archive, store
from .catalog import NEW_SPORTS
from .. import publication

CORRECTION_FLAG = 'SCOUT_NEW_SPORTS_AVAILABILITY_CORRECTION'


def _clock():
    return publication.clock()


def _commit(con):
    """COMMIT (a hook so tests can time it)."""
    con.commit()


def _step(name):
    """Test hook between phases ('copied', 'validated', 'locked', 'staged', 'activated_rows'); no-op in production."""


def _fmt(t):
    return t.astimezone(timezone.utc).isoformat()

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
    Publication is STAGE -> ACTIVATE -> STAMP (three transactions, ns-import-2):
      STAGE     the batch's new rows go to history_import_pending (durable, read by no reader); COMMIT.
      ACTIVATE  re-checked against production, copied into observations with import_availability.imported_at =
                UNSTAMPED (9999-12-31T23:59:59+00:00, after every as-of cutoff, so no as-of reader admits them); the
                cursor moves, the staged batch goes; COMMIT. From here the rows are physically visible.
      STAMP     only after the ACTIVATE COMMIT returned: lock, sample T = clock() rounded UP to a whole second, set every
                UNSTAMPED row to T; COMMIT. So T >= the instant the rows became visible: an as-of read at any
                forecast_at earlier than the end of the ACTIVATE COMMIT never admits them, however slow the copy,
                validation, lock wait, inserts or commit were.
    A process stopped after ACTIVATE leaves UNSTAMPED rows (invisible to every as-of read); the next merge() stamps them
    with ITS activation time before anything else (later than the real commit: conservative, never backdated). A staged
    batch left by a stopped process is activated on the next call (any snapshot) before anything new is staged. Source
    timestamps and revisions are stored verbatim. now= is a TEST CLOCK only (used verbatim), never production backdating.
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
    fixed = now
    now = now or _clock()
    if now.tzinfo is None:
        raise ValueError('import time must be timezone-aware')
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.is_file():
        _stamp_left_unstamped(destination, fixed)     # an activation a stopped process never stamped: stamp it first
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
        _step('copied')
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
            _step('validated')
            with closing(store.open_store(destination)) as live:
                live.execute('CREATE TABLE IF NOT EXISTS history_imports (sha256 TEXT PRIMARY KEY, cursor INTEGER NOT NULL, complete INTEGER NOT NULL)')
                live.execute('CREATE TABLE IF NOT EXISTS import_availability (revision TEXT PRIMARY KEY, imported_at TEXT NOT NULL, sha256 TEXT NOT NULL)')
                live.execute(PENDING_ROWS)
                live.execute(PENDING_BATCHES)
                live.execute(UNSTAMPED_INDEX)
                live.commit()
                # a batch of this snapshot that was staged but not activated (process stopped in between) is
                # activated first; nothing new is staged before it
                # first any batch left staged by a stopped process, whatever snapshot it came from (the worker
                # rebuilds its temporary snapshot per attempt, so the checksum may differ)
                for (other,) in live.execute('SELECT sha256 FROM history_import_pending_batches WHERE sha256!=? '
                                             'ORDER BY staged_at, sha256', (sha256,)).fetchall():
                    _activate(live, other, fixed, destination)
                if live.execute('SELECT 1 FROM history_import_pending_batches WHERE sha256=?', (sha256,)).fetchone() is None:
                    _stage(live, incoming, sha256, max_rows, max_mb, destination)
                return _activate(live, sha256, fixed, destination)


PENDING_ROWS = ('CREATE TABLE IF NOT EXISTS history_import_pending (sha256 TEXT NOT NULL, revision TEXT NOT NULL, '
                'sport TEXT NOT NULL, player TEXT NOT NULL, event TEXT NOT NULL, scope TEXT NOT NULL, start TEXT NOT NULL, '
                'observed TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY (sha256, revision))')
PENDING_BATCHES = ('CREATE TABLE IF NOT EXISTS history_import_pending_batches (sha256 TEXT PRIMARY KEY, cursor INTEGER '
                   'NOT NULL, complete INTEGER NOT NULL, examined INTEGER NOT NULL, staged_at TEXT NOT NULL)')
# Activated but not yet stamped: later than any as-of cutoff (string and instant order), so every as-of reader
# (store.history, forecast.population_rows, settle.event_rows) excludes the row until STAMP commits.
UNSTAMPED = '9999-12-31T23:59:59+00:00'
UNSTAMPED_INDEX = ("CREATE INDEX IF NOT EXISTS import_availability_unstamped ON import_availability(imported_at) "
                   "WHERE imported_at='9999-12-31T23:59:59+00:00'")


def _stage(live, incoming, sha256, max_rows, max_mb, destination):
    """STAGE transaction (sports/publication.py): the next batch's new rows go to history_import_pending, which no
    reader reads; the cursor moves only at activation."""
    live.execute('BEGIN IMMEDIATE')
    _step('locked')
    try:
        progress = live.execute('SELECT cursor,complete FROM history_imports WHERE sha256=?', (sha256,)).fetchone()
        cursor = progress[0] if progress else 0
        batch = incoming.execute('SELECT rowid,* FROM observations WHERE rowid>? ORDER BY rowid LIMIT ?', (cursor,max_rows)).fetchall()
        additions = []
        existing = source_archive.Revisions(live, destination)      # live + archived segments (ns-src-archive-1)
        for record in batch:
            previous = existing(record[1])
            if previous is not None and tuple(previous) != tuple(record[1:]):
                raise ValueError('existing history revision conflicts with import')
            if previous is None:
                additions.append(record[1:])
        size = source_archive.live_bytes(live, destination)     # live pages + WAL (sealed rows free reusable pages)
        # Conservative allowance covers staged + published row/index/WAL overhead. No pruning.
        required = sum(len(r[7].encode())+2048 for r in additions)*4
        if additions and size+required > max_mb*1024**2:
            source_archive.request(destination)
            raise RuntimeError('history import capacity reached; originals retained')
        live.executemany('INSERT INTO history_import_pending VALUES (?,?,?,?,?,?,?,?,?)',
                         ((sha256,)+tuple(r) for r in additions))
        if batch:
            cursor = batch[-1][0]
        complete = incoming.execute('SELECT 1 FROM observations WHERE rowid>? LIMIT 1', (cursor,)).fetchone() is None
        live.execute('INSERT INTO history_import_pending_batches VALUES (?,?,?,?,?)',
                     (sha256, cursor, int(complete), len(batch), _fmt(_clock())))
        _commit(live)
    except BaseException:
        if live.in_transaction:
            live.rollback()
        raise
    _step('staged')


def _unstage(live, sha256):
    live.execute('DELETE FROM history_import_pending WHERE sha256=?', (sha256,))
    live.execute('DELETE FROM history_import_pending_batches WHERE sha256=?', (sha256,))


def _activate(live, sha256, fixed, destination=None):
    """ACTIVATE transaction: production re-checked, the staged rows published with imported_at = UNSTAMPED (no as-of
    reader admits them), the cursor advanced, the staged batch deleted - one COMMIT. Then the STAMP transaction."""
    live.execute('BEGIN IMMEDIATE')
    try:
        meta = live.execute('SELECT cursor, complete, examined FROM history_import_pending_batches WHERE sha256=?',
                            (sha256,)).fetchone()
        if meta is None:
            raise RuntimeError('staged history batch vanished before activation')
        staged = live.execute('SELECT revision,sport,player,event,scope,start,observed,payload FROM '
                              'history_import_pending WHERE sha256=? ORDER BY rowid', (sha256,)).fetchall()
        additions = []
        existing = source_archive.Revisions(live, destination)      # live + archived segments (ns-src-archive-1)
        for r in staged:
            previous = existing(r[0])
            if previous is not None and tuple(previous) != tuple(r):
                _unstage(live, sha256)           # nothing published; the staged copy goes, the error is raised
                _commit(live)
                raise ValueError('existing history revision conflicts with import')
            if previous is None:
                additions.append(r)
        live.executemany('INSERT INTO observations VALUES (?,?,?,?,?,?,?,?)', additions)
        live.executemany('INSERT INTO import_availability VALUES (?,?,?)',
                         ((r[0], UNSTAMPED, sha256) for r in additions))
        live.execute('INSERT OR REPLACE INTO history_imports VALUES (?,?,?)', (sha256, meta[0], meta[1]))
        _unstage(live, sha256)
        _step('activated_rows')
        _commit(live)
    except BaseException:
        if live.in_transaction:
            live.rollback()
        raise
    _step('activated')                   # visible now; still UNSTAMPED, so no as-of read admits the rows
    stamp, _ = _stamp(live, fixed)
    return {'added': len(additions), 'examined': meta[2], 'complete': bool(meta[1]), 'sha256': sha256,
            'cursor': meta[0], 'available_from': stamp if additions else None}


def _stamp(live, fixed):
    """STAMP transaction. Runs only after the ACTIVATE COMMIT returned; T is sampled after this transaction holds the
    write lock, rounded UP to a whole second, so T is never earlier than the moment the rows became visible. Every
    UNSTAMPED row (this batch, or one a stopped process left) gets T. -> (T, rows stamped)."""
    live.execute('BEGIN IMMEDIATE')
    try:
        stamp = _fmt(fixed if fixed is not None else publication.activation_stamp(_clock()))
        n = live.execute('UPDATE import_availability SET imported_at=? WHERE imported_at=?', (stamp, UNSTAMPED)).rowcount
        _commit(live)
    except BaseException:
        if live.in_transaction:
            live.rollback()
        raise
    return stamp, n


def _stamp_left_unstamped(destination, fixed):
    """Recovery at merge() entry: stamp rows a stopped process activated but never stamped (no-op otherwise)."""
    with closing(sqlite3.connect(destination, timeout=5)) as live:
        live.execute('PRAGMA busy_timeout=5000')
        names = {r[0] for r in live.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if 'import_availability' not in names:
            return 0
        live.execute(UNSTAMPED_INDEX)
        live.commit()
        if live.execute('SELECT 1 FROM import_availability WHERE imported_at=? LIMIT 1', (UNSTAMPED,)).fetchone() is None:
            return 0
        return _stamp(live, fixed)[1]


def correct_availability(destination, shift_seconds, *, apply=False, now=None, reason='publication-boundary-1211'):
    """Manual, flag-gated metadata correction for rows imported BEFORE the publication fix, whose imported_at may
    precede their physical commit. Moves import_availability.imported_at LATER by shift_seconds (never earlier);
    observations and source timestamps are untouched; every change is recorded in
    import_availability_corrections (revision, sha256, old / new imported_at, corrected_at, reason) and a revision
    is corrected at most once. Default is a read-only dry run that only counts. Applying requires
    SCOUT_NEW_SPORTS_AVAILABILITY_CORRECTION=1 and apply=True."""
    destination = Path(destination)
    if not 0 < shift_seconds <= 86400:
        raise ValueError('invalid shift')
    if not destination.is_file():
        return {'rows': 0, 'applied': False, 'store': 'missing'}
    if not apply:
        with closing(sqlite3.connect(destination.resolve().as_uri()+'?mode=ro', uri=True, timeout=3)) as con:
            names = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if 'import_availability' not in names:
                return {'rows': 0, 'applied': False}
            done = ('import_availability_corrections' in names)
            n = con.execute('SELECT COUNT(*) FROM import_availability' + (
                ' WHERE revision NOT IN (SELECT revision FROM import_availability_corrections)' if done else '')).fetchone()[0]
        return {'rows': n, 'applied': False, 'shift_seconds': shift_seconds}
    if os.environ.get(CORRECTION_FLAG) != '1':
        raise RuntimeError('availability correction is off')
    if source_archive.archived_revision_count(destination):
        # sealed segments are immutable: a correction could reach live rows only and split the history
        raise RuntimeError('imported revisions are archived; availability correction refused')
    at = _fmt(now or _clock())
    with closing(sqlite3.connect(destination, timeout=5)) as con:
        con.execute('PRAGMA busy_timeout=5000')
        con.execute('BEGIN IMMEDIATE')
        try:
            con.execute('CREATE TABLE IF NOT EXISTS import_availability_corrections (revision TEXT PRIMARY KEY, '
                        'sha256 TEXT NOT NULL, old_imported_at TEXT NOT NULL, new_imported_at TEXT NOT NULL, '
                        'corrected_at TEXT NOT NULL, reason TEXT NOT NULL)')
            todo = con.execute('SELECT revision, sha256, imported_at FROM import_availability WHERE revision NOT IN '
                               '(SELECT revision FROM import_availability_corrections)').fetchall()
            for rev, sha, old in todo:
                new = _fmt(datetime.fromisoformat(old.replace('Z', '+00:00')) + timedelta(seconds=shift_seconds))
                con.execute('INSERT INTO import_availability_corrections VALUES (?,?,?,?,?,?)',
                            (rev, sha, old, new, at, reason))
                con.execute('UPDATE import_availability SET imported_at=? WHERE revision=? AND imported_at=?',
                            (new, rev, old))
            con.commit()
        except BaseException:
            if con.in_transaction:
                con.rollback()
            raise
    return {'rows': len(todo), 'applied': True, 'shift_seconds': shift_seconds}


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
