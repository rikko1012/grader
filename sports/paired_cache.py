"""Recover exact NBA/NFL offer revisions for retrospective comparisons only.

All inputs are query-only and no members or entries are read. Resolve the saved
forecast and market reference ids, group the cold rows by archive part and
stream each part off the HTTP path. The only write target is an independently
bounded, disposable index of the requested quote fields. Never substitute a
recent or neighbouring offer for one that's missing.
"""

from __future__ import annotations

from contextlib import ExitStack, closing
import hashlib
import json
import lzma
import os
import shutil
import sqlite3
import time
import zlib

from . import archive, direct_proof, paired_evidence as evidence

MIN_FREE = 3_000_000_000
CACHE_BYTES = 128 * 1024**2
STEP = 448
MAX_SCORE_ROWS = 230_000
# Fixed dictionary for this cache format only. No substitution of offer fields.
DICT = b'{"platform":,"prizepicks","underdog","league":"nba","event_id":"nba:espn:","player_id":"nba:player:espn:","stat":"points","scope":"full_game","line":.5,"variant":"standard","availability":"open","rule_version":"pp-help-2026-10-19; payouts unverified (in-app)","observed_at":"2026-12-","source_updated_at":null,"known_at":"","promotional":false,"sides":[{"side":"over","offered":true,"price":null,"price_format":"payout_multiplier","multiplier":1.0},{"side":"under","offered":true,"price":null,"price_format":"none","multiplier":null}],"offer_id":,"team":,"player_name":,"listed_start_utc":,"listed_time_kind":"start"}'


def enabled():
    return os.environ.get("SPORTS_PAIR_RECOVERY_1213", "1").lower().strip() in {"1", "yes", "on", "true"}


def path(root):
    return root / "model" / "pg-offer-proof-v1.db"


def _key(rid):
    return hashlib.sha256(rid.encode()).digest()


def _pack(rid, doc):
    z = zlib.compressobj(level=3, zdict=DICT)
    reduced = evidence._offer(doc)
    raw = json.dumps([rid, reduced], separators=(",", ":"), allow_nan=False).encode()
    if len(raw) > 32768:
        raise ValueError("oversized quote")
    return z.compress(raw) + z.flush()


def lookup(db, rid):
    if db is None or not isinstance(rid, str) or not rid:
        return {}
    try:
        row = db.execute("SELECT body FROM quotes WHERE k=? AND length(body)<=65536", (_key(rid),)).fetchone()
        if not row:
            return {}
        z = zlib.decompressobj(zdict=DICT)
        raw = z.decompress(row[0], 32769)
        if not z.eof or z.unused_data or len(raw) > 32768:
            return {}
        key, doc = json.loads(raw)
        if key == rid and isinstance(doc, dict):
            return doc
    except (zlib.error, sqlite3.Error, ValueError, TypeError, RecursionError):
        pass
    return {}


def view(stack, root, end, *, direct=False):
    if not enabled():
        return None, dict(state="disabled")
    try:
        db = evidence._ro(stack, path(root), end)
        if db is None:
            return None, dict(state="waiting")
        row = db.execute("SELECT v FROM state WHERE k='report' AND length(v)<4096").fetchone()
        if not row:
            return None, dict(state="building")
        report = json.loads(row[0])
        if isinstance(report, dict):
            keys = "state through before pending quotes bad_parts missing checked_at bytes".split()
            if direct:
                keys.extend("direct_through direct_before direct_missing direct_state".split())
            return db, evidence._only(report, keys)
    except (OSError, sqlite3.Error, ValueError, TypeError):
        pass
    return None, dict(state="unavailable")


def _source(stack, name):
    db = stack.enter_context(
        closing(sqlite3.connect(name.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.075))
    )
    db.execute("PRAGMA query_only=ON")
    db.execute("PRAGMA cache_size=-640")
    db.row_factory = sqlite3.Row
    return db


def _init(db):
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=NORMAL")
    db.execute("PRAGMA wal_autocheckpoint=128")
    db.execute("PRAGMA cache_size=-2048")
    db.execute("PRAGMA journal_size_limit=1048576")
    n = db.execute("PRAGMA page_size").fetchone()[0]
    db.execute("PRAGMA max_page_count=" + str(max(1, CACHE_BYTES // n)))
    db.executescript("""
    CREATE TABLE IF NOT EXISTS quotes(k BLOB PRIMARY KEY, body BLOB NOT NULL) WITHOUT ROWID;
    CREATE TABLE IF NOT EXISTS pending(k BLOB PRIMARY KEY,file INTEGER NOT NULL,ln INTEGER NOT NULL,
       rid INTEGER NOT NULL, priority INTEGER NOT NULL) WITHOUT ROWID;
    CREATE INDEX IF NOT EXISTS by_file ON pending(file,ln);
    CREATE INDEX IF NOT EXISTS by_priority ON pending(priority,file DESC);
    CREATE TABLE IF NOT EXISTS state(k TEXT PRIMARY KEY,v TEXT NOT NULL) WITHOUT ROWID;
    CREATE TABLE IF NOT EXISTS errors(file INTEGER PRIMARY KEY, occurred_at INTEGER);
    """)


def _state(db, key):
    r = db.execute("SELECT v FROM state WHERE k=?", (key,)).fetchone()
    return int(r[0]) if r else 0


def _mark(db, k, v):
    db.execute("INSERT OR REPLACE INTO state VALUES(?,?)", (k, str(v)))


def _find(inputs, scores):
    targets = {}
    for fid, lg, at in scores:
        row = inputs.execute(
            "SELECT offer_record_id FROM inputs WHERE forecast_id=? AND league=? AND forecast_at=? AND model_version='sm-1'",
            (fid, lg, at),
        ).fetchone()
        if not row or not isinstance(row[0], str) or not 1 <= len(row[0]) <= 512:
            continue
        key = row[0]
        targets[key] = 0
        sources = evidence._bundle(inputs, key, at, lg)
        if not isinstance(sources, dict):
            continue
        for ref in sources.values():
            if (
                isinstance(ref, list)
                and len(ref) == 3
                and isinstance(ref[0], str)
                and 1 <= len(ref[0]) <= 512
            ):
                targets.setdefault(ref[0], 1)
    return targets


def _schedule(db, main, targets):
    # Observe each offer in hot OR cold storage within a single short, read-only cut.
    cold = {}
    ready = []
    matched = 0
    for name, priority in targets.items():
        key = _key(name)
        if db.execute(
            "SELECT 1 FROM quotes WHERE k=? UNION ALL SELECT 1 FROM pending WHERE k=? LIMIT 1", (key, key)
        ).fetchone():
            matched += 1
            continue
        doc = evidence._record(main, "offer", name)
        if doc:
            ready.append((key, _pack(name, doc)))
            continue
        try:
            rid = archive._archived_rid(main, name)
        except (OverflowError, ValueError):
            continue
        if rid is not None:
            cold[rid] = (key, priority)
    positions = archive._locate(main, list(cold)) if cold else {}
    db.executemany("INSERT OR IGNORE INTO quotes VALUES(?,?)", ready)
    db.executemany(
        "INSERT OR IGNORE INTO pending VALUES(?,?,?,?,?)",
        ((cold[rid][0], file, ln, rid, cold[rid][1]) for rid, (file, ln) in positions.items()),
    )
    return len(targets) - matched - len(positions) - len(ready)


def _read_part(root, manifest, wanted, deadline):
    name, expected, digest = manifest
    folder = (root / "archive" / "records").resolve()
    f = (folder / name).resolve()
    if f.parent != folder or not name.endswith(".jsonl.xz") or expected > 50000:
        raise ValueError("bad part")
    sha = hashlib.sha256()
    rows = 0
    saved = []
    skipped = []
    total = 0
    kept_bytes = 0
    with lzma.open(f, "rb") as stream:
        while True:
            if rows % 64 == 0 and time.monotonic() >= deadline:
                raise TimeoutError("yield")
            raw = stream.readline(262145)
            if not raw:
                break
            total += len(raw)
            if len(raw) > 262144 or not raw.endswith(b"\n") or total > 160_000_000:
                raise ValueError("part bound")
            sha.update(raw)
            where = wanted.get(rows)
            rows += 1
            if not where:
                continue
            key, rid = where
            item = json.loads(raw)
            name = item["record_id"]
            if item["kind"] != "offer" or item["rid"] != rid or _key(name) != key:
                raise ValueError("archive identity")
            if item.get("late", 0) != 0:
                skipped.append(key)
                continue
            doc = evidence._safe_json(item["payload"])
            if not doc or doc.get("league") not in ("nba", "nfl"):
                skipped.append(key)
                continue
            saved.append((key, _pack(name, doc)))
            kept_bytes += len(saved[-1][1])
            if len(saved) > 10000 or kept_bytes > 5_000_000:
                raise ValueError("part bound")
    if sha.hexdigest() != digest or rows != expected or len(saved) + len(skipped) != len(wanted):
        raise ValueError("part verification")
    return saved, len(skipped)


def _size(db):
    return db.execute("PRAGMA page_size").fetchone()[0] * db.execute("PRAGMA page_count").fetchone()[0]


def _collect(db, main, scores, inputs, until, start, tip):
    _collect_window(db, main, scores, inputs, until, start, tip, "", _find, MAX_SCORE_ROWS)


def _collect_window(db, main, scores, inputs, until, start, tip, prefix, finder, maximum):
    high = _state(db, prefix + "high")
    floor = _state(db, prefix + "floor")
    before = _state(db, prefix + "before")
    if _size(db) > CACHE_BYTES - 6_000_000:
        return
    if not before:
        before = tip
        floor = high
        high = tip
    if high > tip:
        raise ValueError("ledger moved backward")
    while before > floor and start - before < maximum and time.monotonic() < until:
        low = max(floor, start - maximum, before - (64 if prefix else STEP))
        rows = scores.execute(
            "SELECT forecast_id,league,forecast_at FROM scorecard WHERE rowid<=? AND rowid>? "
            "AND league IN ('nba','nfl') AND model_version='sm-1' AND superseded=0",
            (before, low),
        ).fetchall()
        targets = list(finder(inputs, rows).items())
        # Keep source transactions short. A retry can safely re-read an uncommitted page.
        page_missing = 0
        for offset in range(0, len(targets), 40):
            if time.monotonic() >= until:
                return
            with db:
                main.execute("BEGIN")
                try:
                    missing = _schedule(db, main, dict(targets[offset : offset + 40]))
                finally:
                    main.rollback()
                page_missing += missing
        before = low
        with db:
            # An interrupted page is retried from its old cursor. Count missing
            # sources only when that page actually commits.
            if page_missing:
                _mark(db, prefix + "missing", _state(db, prefix + "missing") + page_missing)
            _mark(db, prefix + "high", high)
            _mark(db, prefix + "floor", floor)
            _mark(db, prefix + "before", 0 if before == floor else before)
        if _size(db) > CACHE_BYTES - 6_000_000:
            return


def _fair():
    return os.environ.get("SPORTS_PAIRED_FAIR_1214", "1") == "1" and direct_proof.enabled()


def _retry_direct(db, main, scores, inputs, until, tip):
    """Use at most one bounded direct scan. Never move the registered score cursor."""
    anchor = _state(db, "direct_before") or tip
    try:
        _collect_window(
            db, main, scores, inputs, until, anchor, tip, "direct_",
            direct_proof.targets, min(60_000, MAX_SCORE_ROWS),
        )
    except (sqlite3.Error, OSError, ValueError, TimeoutError):
        return False
    return True


def _parts(root, db, main, end, limit):
    attempt = time.time_ns()
    fair = _fair()
    turn = _state(db, "part_turn") % 4 if fair else 0
    for _ in range(limit):
        if time.monotonic() >= end or _size(db) > CACHE_BYTES - 6_000_000:
            break
        # Old, healthy requests can otherwise sit behind a permanent stream
        # of new priority-zero files. Once per four successful reads choose
        # the oldest file, regardless of source. Never add a decoder pass.
        order = "file ASC" if fair and turn == 3 else "priority,file DESC"
        part = db.execute(
            "SELECT file FROM pending AS p WHERE NOT EXISTS(SELECT 1 FROM errors e "
            "WHERE e.file=p.file AND e.occurred_at=?) ORDER BY " + order + " LIMIT 1",
            (attempt,),
        ).fetchone()
        if not part:
            return
        fid = part[0]
        try:
            manifest = main.execute(
                "SELECT file,rows,sha256 FROM archive_files WHERE id=? AND kind='offer'", (fid,)
            ).fetchone()
            if not manifest:
                raise ValueError("missing part")
            wanted = {
                ln: (key, rid)
                for ln, key, rid in db.execute(
                    "SELECT ln,k,rid FROM pending WHERE file=? LIMIT 10001", (fid,)
                )
            }
            if len(wanted) > 10000:
                raise ValueError("too many rows")
            saved, skipped = _read_part(root, manifest, wanted, end)
        except TimeoutError:
            return
        except (OSError, ValueError, AttributeError, KeyError, TypeError, lzma.LZMAError, EOFError):
            with db:
                db.execute("INSERT OR REPLACE INTO errors VALUES(?,?)", (fid, attempt))
            continue
        with db:
            db.executemany("INSERT OR IGNORE INTO quotes VALUES(?,?)", saved)
            db.execute("DELETE FROM pending WHERE file=?", (fid,))
            db.execute("DELETE FROM errors WHERE file=?", (fid,))
            if fair:
                turn = (turn + 1) % 4
                _mark(db, "part_turn", turn)
            if skipped:
                _mark(db, "missing", _state(db, "missing") + skipped)


def _count(db, table):
    return db.execute("SELECT count(*) FROM " + table).fetchone()[0]


def run(root, budget=34, max_parts=144):
    if not enabled():
        return dict(state="disabled")
    if budget <= 0:
        return dict(state="paused")
    if shutil.disk_usage(root).free < MIN_FREE + CACHE_BYTES:
        return dict(state="reserve")
    if not all((root / x).is_file() for x in ("canonical.db", "model/learning.db", "model/forecasts.db")):
        return dict(state="waiting")
    started = time.monotonic()
    end = started + budget
    with ExitStack() as stack:
        main = _source(stack, root / "canonical.db")
        scores = _source(stack, root / "model" / "learning.db")
        inputs = _source(stack, root / "model" / "forecasts.db")
        db = stack.enter_context(closing(sqlite3.connect(path(root), timeout=0.15)))
        for ro in (main, scores, inputs):
            ro.set_progress_handler(lambda: int(time.monotonic() >= end), 2000)
        _init(db)
        tip = scores.execute("SELECT COALESCE(MAX(rowid),0) FROM scorecard").fetchone()[0]
        prior = _state(db, "before") or tip
        # In a cold replay every pass can end with control files still queued.
        # Give direct receipts part of the *existing scan* slice on those passes.
        # The decoder keeps its full window, and a large queue drains first.
        direct_error = direct_tried = False
        if _fair() and 0 < _count(db, "pending") <= 4096 and budget >= 2:
            direct_tried = True
            direct_error = not _retry_direct(db, main, scores, inputs, started + budget * 0.14, tip)
        _collect(db, main, scores, inputs, started + budget * 0.44, prior, tip)
        # The decoder often has no cold parts while recent pages are hot.
        # Reuse only its spare slice, with the same pass cap and end time.
        # An outstanding archive request always keeps its reserved window.
        resume = _state(db, "before")
        if (
            resume
            and prior - resume < MAX_SCORE_ROWS
            and not _count(db, "pending")
            and time.monotonic() < started + budget * 0.84
        ):
            _collect(db, main, scores, inputs, started + budget * 0.84, prior, tip)
        # Only the unused slice of this pass can scan additional inputs.
        # No second archive decode and no new quota. A cold discovery
        # queues an exact ID for the next run. Direct receipts cannot
        # advance or reset the original score cursor.
        _parts(root, db, main, end, max_parts)
        direct = {}
        if direct_proof.enabled():
            if not direct_tried and time.monotonic() < end - 0.2 and not _count(db, "pending"):
                direct_error = not _retry_direct(db, main, scores, inputs, end - 0.15, tip)
            direct = dict(
                direct_through=_state(db, "direct_high"),
                direct_before=_state(db, "direct_before"),
                direct_missing=_state(db, "direct_missing"),
            )
        size = _size(db)
        through = _state(db, "high")
        before = _state(db, "before")
        pending = _count(db, "pending")
        bad = _count(db, "errors")
        state = (
            "degraded"
            if bad
            else "full"
            if size > CACHE_BYTES - 6_000_000
            else "partial"
            if (pending or before or through < tip)
            else "complete"
        )
        if direct:
            busy = direct["direct_before"] or direct["direct_through"] < tip
            direct["direct_state"] = (
                "degraded" if direct_error else "partial" if busy and state == "complete" else state
            )
        info = dict(
            **direct,
            state=state,
            through=through,
            before=before,
            pending=pending,
            bad_parts=bad,
            quotes=_count(db, "quotes"),
            missing=_state(db, "missing"),
            bytes=size,
            checked_at=int(time.time()),
        )
        with db:
            _mark(db, "report", json.dumps(info))
        return info


def main():
    from . import config

    status = run(config.DATA_DIR)
    print(json.dumps(status, sort_keys=True), flush=True)
    return 0 if status["state"] in ("disabled", "waiting", "complete", "partial") else 2


if __name__ == "__main__":
    raise SystemExit(main())
