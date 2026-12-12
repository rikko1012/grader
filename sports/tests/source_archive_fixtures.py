"""Deterministic synthetic new-seven SOURCE stores (history.db, pregame.db) for ns-src-archive-1 tests and the bench.

Rows are written by direct SQL but exactly as store.append / import_history.merge / facts.append write them (same
normalisation, revision hash, payload text, digest), so the readers cannot tell the difference. Shape:
  - one 'big' player with more than 500 (event, scope) groups, two scopes per event at the SAME start (ties);
  - corrections: later revisions, revisions with an IDENTICAL observed time (rowid tie-break), recent late corrections;
  - imported revisions (import_availability), some corrected (import_availability_corrections), one UNSTAMPED, one
    staged in history_import_pending;
  - insertion order shuffled with a fixed seed, so rowid order is not start order.
"""
import hashlib
import json
import random
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sports.new_sports import import_history, store

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
SPORT = "wnba"


def iso(d):
    return d.astimezone(timezone.utc).isoformat()


def obs(pid, ev, scope, start, observed, pts, mins=25, position="G", pad=0, sport=SPORT):
    """The 8-column observations tuple store.append would write for this row."""
    stats = {"min": mins, "pts": pts, "reb": 4 + pts % 3, "ast": 3, "stl": 1, "blk": 0, "tov": 1, "fg3m": 1}
    row = {"sport": sport, "source": "espn", "event_id": f"{sport}:espn:{ev}", "player_id": f"{sport}:espn:{pid}",
           "name": pid, "team": "AAA", "opponent": "BBB", "start": iso(start), "observed_at": iso(observed),
           "known_at": iso(observed), "scope": scope, "stats": stats,
           "context": {"position": position, "completed": True, **({"note": "x" * pad} if pad else {})}}
    store.validate(row)
    content = {k: v for k, v in row.items() if k not in ("observed_at", "known_at")}
    encoded = json.dumps(content, sort_keys=True, separators=(",", ":"), allow_nan=False)
    revision = hashlib.sha256((encoded + "|" + row["observed_at"]).encode()).hexdigest()
    return (revision, sport, row["player_id"], row["event_id"], scope, row["start"], row["observed_at"],
            json.dumps(row, allow_nan=False))


def history_rows(seed=7, players=25, events=120, big_events=320, pad=0, span_days=3 * 365):
    rnd = random.Random(seed)
    rows, imported = [], []
    first = NOW - timedelta(days=span_days)

    def add(pid, ev, scope, start, k, imp=False):
        lag = timedelta(hours=3 + (k % 5))
        base = obs(pid, ev, scope, start, start + lag, 8 + k % 17, pad=pad)
        rows.append(base)
        if imp:
            imported.append((base[0], start + lag + timedelta(days=2)))
        if k % 7 == 0:                                   # a later correction
            rows.append(obs(pid, ev, scope, start, start + lag + timedelta(days=1), 30 + k % 5, pad=pad))
        if k % 11 == 0:                                  # same observed instant, different content: rowid decides
            rows.append(obs(pid, ev, scope, start, start + lag, 40 + k % 3, pad=pad))
        if k % 53 == 0:                                  # a late correction observed recently (group stays hot)
            rows.append(obs(pid, ev, scope, start, NOW - timedelta(days=5, hours=k % 9), 50, pad=pad))
    step = span_days / big_events
    for i in range(big_events):
        start = first + timedelta(days=i * step, hours=1)
        for j, scope in enumerate(("full_game", "half_1")):
            add("big", f"b{i}", scope, start, i * 2 + j)
    step = span_days / events
    for p in range(players):
        for i in range(events):
            start = first + timedelta(days=i * step + (p % 5) * 0.25, hours=2)
            add(f"q{p}", f"e{i}-{p % 6}", "full_game", start, p * 1000 + i, imp=(p >= players - 6))
    rnd.shuffle(rows)
    return rows, imported


def build_history(path, seed=7, **kw):
    """-> list of revisions that are imported. Writes history.db with observations + importer tables."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    rows, imported = history_rows(seed, **kw)
    with closing(store.open_store(path)) as con:
        con.execute("CREATE TABLE IF NOT EXISTS history_imports (sha256 TEXT PRIMARY KEY, cursor INTEGER NOT NULL,"
                    " complete INTEGER NOT NULL)")
        con.execute("CREATE TABLE IF NOT EXISTS import_availability (revision TEXT PRIMARY KEY, imported_at TEXT NOT NULL,"
                    " sha256 TEXT NOT NULL)")
        con.execute(import_history.PENDING_ROWS)
        con.execute(import_history.PENDING_BATCHES)
        con.execute(import_history.UNSTAMPED_INDEX)
        con.execute("CREATE TABLE IF NOT EXISTS import_availability_corrections (revision TEXT PRIMARY KEY, sha256 TEXT"
                    " NOT NULL, old_imported_at TEXT NOT NULL, new_imported_at TEXT NOT NULL, corrected_at TEXT NOT NULL,"
                    " reason TEXT NOT NULL)")
        con.executemany("INSERT OR IGNORE INTO observations VALUES (?,?,?,?,?,?,?,?)", rows)
        sha = "a" * 64
        av = []
        for n, (rev, at) in enumerate(imported):
            av.append((rev, import_history.UNSTAMPED if n == 3 else iso(at.replace(microsecond=0)), sha))
        con.executemany("INSERT OR IGNORE INTO import_availability VALUES (?,?,?)", av)
        corr = [(rev, sha, at, at, iso(NOW - timedelta(days=200)), "test") for n, (rev, at, _) in enumerate(av)
                if n % 2 == 0 and at != import_history.UNSTAMPED]
        con.executemany("INSERT OR IGNORE INTO import_availability_corrections VALUES (?,?,?,?,?,?)", corr)
        staged = con.execute("SELECT * FROM observations WHERE revision=?", (imported[5][0],)).fetchone()
        con.execute("INSERT INTO history_import_pending VALUES (?,?,?,?,?,?,?,?,?)", ("b" * 64, *staged))
        con.commit()
    return [r for r, _ in imported]


def build_pregame(directory, seed=11, objects=60, versions=8, pad=0, span_days=3 * 365):
    """facts rows exactly as facts.append writes them; per object known_at is nondecreasing (ties allowed), objects are
    interleaved so ids are not grouped."""
    rnd = random.Random(seed)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    queues = []
    for o in range(objects):
        kind = "event" if o % 2 else "roster"
        t = NOW - timedelta(days=span_days - (o * 3) % (span_days // 2))
        seq = []
        for v in range(versions):
            t = t if (v == 3 and o % 4 == 0) else t + timedelta(days=rnd.randint(1, 160), seconds=rnd.randint(0, 9))
            if t > NOW - timedelta(minutes=5):
                break
            payload = json.dumps({"o": o, "v": v, "lineup": [f"p{(o + v + k) % 9}" for k in range(3)],
                                  **({"pad": "y" * pad} if pad else {})}, sort_keys=True, separators=(",", ":"))
            seq.append((SPORT, kind, f"{SPORT}:espn:{o}", iso(t), hashlib.sha256(payload.encode()).hexdigest(), payload))
        queues.append(seq)
    out = []
    while any(queues):
        q = rnd.choice([q for q in queues if q])
        out.append(q.pop(0))
    with closing(sqlite3.connect(directory / "pregame.db")) as con:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("CREATE TABLE IF NOT EXISTS facts(id INTEGER PRIMARY KEY,sport TEXT,kind TEXT,object_id TEXT,known_at TEXT,"
                    "digest TEXT,payload TEXT)")
        con.execute("CREATE INDEX IF NOT EXISTS fact_latest ON facts(sport,kind,object_id,known_at DESC,id DESC)")
        con.executemany("INSERT INTO facts(sport,kind,object_id,known_at,digest,payload) VALUES(?,?,?,?,?,?)", out)
        con.commit()
    return out
