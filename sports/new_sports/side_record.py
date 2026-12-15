"""Read-only evaluation of an offered choice, never an authority for grades.

The settlement inventory counts both sides of each two-way offer. Choose a
side from the forecast first. No payout or stake inference. Only a complete
aggregate is published to the private operations endpoint. No row-level data
leaves this worker. The small local index is disposable and version scoped.
"""

from __future__ import annotations

import json
import math
import os
import time
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

from gradecore import new_sports_protocol as protocol
from .catalog import NEW_SPORTS

FILE = "forecast-side-counts-v1.json"
INDEX = "forecast-side-index-v1.db"
LIMIT = 32768
CYCLE = 900
WINDOW = 30 * 86400
COUNT = (
    "selected",
    "win",
    "loss",
    "push",
    "pending",
    "conflict",
    "void",
    "unverified",
    "refused",
    "no_choice",
    "unoffered",
    "incomplete",
    "events",
    "latest_result",
)
SECTIONS = ("standard", "single", "other")


def _at(s):
    return protocol._t(s).timestamp()


def _num(n):
    return type(n) in (int, float) and math.isfinite(n)


def _id(s):
    return s is not None and type(s) in (str, int) and 0 < len(str(s).strip()) <= 256 and "|" not in str(s)


def _choice(f, sides):
    if f.get("status") != "ok":
        return "refused"
    try:
        known = _at(f["inputs_known_through"])
        fit = _at(f["fitted_through"])
        probs = [f["outcome_probs"][s] for s in ("over", "under", "push")]
        if (
            not f.get("inputs_hash")
            or max(fit, known) > _at(f["forecast_at"])
            or not all(_num(p) and 0 <= p <= 1 for p in probs)
            or abs(sum(probs) - 1) > 1e-8
        ):
            return "incomplete"
    except (KeyError, TypeError, ValueError, OverflowError):
        return "incomplete"
    a, b, _ = probs
    if abs(a - b) < 1e-12:
        return "no_choice"
    side = "over" if a > b else "under"
    return side if side in sides else "unoffered"


def _lite(f):
    """Apply the registered clock/version/lead rules while only forecasts are in hand."""
    if f.get("sport") not in NEW_SPORTS:
        return
    chosen, _ = protocol.select_captures((f,))
    if not chosen:
        return
    key = next(iter(chosen))
    s, platform, event, player, stat, scope, line, sides = key
    q = f["quote"]
    if (
        not sides
        or not _num(line)
        or not all(
            _id(k)
            for k in (
                platform,
                event,
                player,
                stat,
                scope,
                q.get("event_id"),
                q.get("player_id"),
                f.get("offer_id"),
                f.get("id"),
            )
        )
        or not isinstance(q["sides"], dict)
        or len(q["sides"]) != len(sides)
    ):
        return
    if any(
        q.get(k) != v
        for k, v in (
            ("platform", platform),
            ("offer_id", f["offer_id"]),
            ("stat", stat),
            ("scope", scope),
            ("line", line),
        )
    ) or _at(q["start"]) != _at(f["start_at"]):
        return
    group = "single" if len(sides) == 1 else "standard" if q.get("variant") == "standard" else "other"
    data = [
        s,
        platform,
        event,
        player,
        stat,
        scope,
        float(line),
        sides,
        f["offer_id"],
        q["event_id"],
        q["player_id"],
        group,
        _choice(f, sides),
    ]
    return (_at(f["captured_at"]), str(f["id"]), _at(f["start_at"]), json.dumps(data, separators=(",", ":")))


def _row(data):
    s, p, e, player, stat, scope, line, sides, oid, pe, pp, group, choice = data
    return (s, p, e, player, stat, scope, line, tuple(sides))


def _keys(d):
    for side in d[7]:
        yield "|".join((d[0], d[1], str(d[8]), side, str(d[6])))


def _score(data, results, start, asof):
    from . import settle

    s, p, e, player, stat, scope, line, sides, oid, pe, pp, _, choice = data
    if choice not in ("over", "under"):
        return choice, 0
    facts = []
    stamps = []
    for key, side in zip(_keys(data), sides):
        if key not in results:
            return "pending", 0
        seq, r = results[key]
        if r.get("settle_version") != settle.VERSION or (r.get("shadow") or {}).get("clock") != "wall":
            return "unverified", 0
        try:
            when = _at(r["settled_at"])
            if (
                seq != r["seq"]
                or key != r["offer_key"]
                or settle.offer_key(r) != key
                or r["side"] != side
                or (
                    r["sport"],
                    r["platform"],
                    r["event_id"],
                    r["player_id"],
                    r["stat"],
                    r["scope"],
                    r["line"],
                    r["offer_id"],
                    r["provider_event_id"],
                    r["provider_player_id"],
                )
                != (s, p, e, player, stat, scope, line, oid, pe, pp)
            ):
                return "conflict", 0
            if when > asof:
                return "unverified", 0
            if r["status"] == "pending":
                return ("unverified" if r.get("reason") == "rule_unverified" else "pending"), 0
            if when < start:
                return "unverified", 0
            stamps.append(when)
            if r["status"] == "void":
                facts.append(("void", None))
                continue
            value = r["value"]
            if not _num(value):
                return "conflict", 0
            actual = "over" if value > line else "under" if value < line else "push"
            want = "push" if actual == "push" else "win" if side == actual else "loss"
            if r["outcome"] != actual or r["status"] != want:
                return "conflict", 0
            facts.append((actual, value))
        except (KeyError, TypeError, ValueError, OverflowError):
            return "conflict", 0
    if len(set(facts)) != 1:
        return "conflict", 0
    actual = facts[0][0]
    if actual in ("push", "void"):
        return actual, 0
    return ("win" if actual == choice else "loss"), int(max(stamps))


def aggregate(records, receipts, asof, check):
    """Retain the latest eligible capture, including a refusal, with receipt ID breaking clock ties."""
    chosen = {}
    for n, (written, rid, start, payload) in enumerate(records):
        if n % 128 == 0:
            check()
        if not asof - WINDOW <= start <= asof or written > asof:
            continue
        d = json.loads(payload)
        k = _row(d)
        if k not in chosen or (written, rid) > chosen[k][:2]:
            chosen[k] = (written, rid, start, d)
        if len(chosen) > 30000:
            raise TimeoutError
    needed = {key for _, _, _, d in chosen.values() if d[-1] in ("over", "under") for key in _keys(d)}
    latest = {}
    for n, (_, key, seq, payload) in enumerate(receipts):
        if n % 128 == 0:
            check()
        if key not in needed:
            continue
        if key in latest:
            if seq < latest[key][0]:
                continue
            if seq == latest[key][0]:
                raise ValueError("duplicate sequence")
        r = json.loads(payload)
        latest[key] = (
            seq,
            {
                k: r.get(k)
                for k in (
                    "settle_version",
                    "seq",
                    "settled_at",
                    "shadow",
                    "offer_key",
                    "offer_id",
                    "sport",
                    "platform",
                    "event_id",
                    "player_id",
                    "provider_player_id",
                    "provider_event_id",
                    "stat",
                    "scope",
                    "line",
                    "side",
                    "status",
                    "value",
                    "outcome",
                    "reason",
                )
            },
        )
    stats = {sport: {g: Counter() for g in SECTIONS} for sport in NEW_SPORTS}
    events = defaultdict(set)
    for n, (_, _, start, d) in enumerate(chosen.values()):
        if n % 128 == 0:
            check()
        what, stamp = _score(d, latest, start, asof)
        tally = stats[d[0]][d[-2]]
        tally["selected"] += 1
        tally[what] += 1
        if stamp:
            seen = events[d[0], d[-2]]
            seen.add(d[2])
            tally["events"] = len(seen)
            tally["latest_result"] = max(tally["latest_result"], stamp)
    check()
    return stats


def _update_index(db, path, check, now):
    """Immutable ordered source rows keep their rowids in sealed segments.

    Save a cursor only with a committed batch. Replay the last receipt ID to
    detect a restored database. A timeout never publishes partial counts.
    """
    import heapq
    from contextlib import ExitStack
    from . import receipt_archive as arc

    db.execute("PRAGMA cache_size=-1024")
    db.execute("PRAGMA max_page_count=8192")
    db.execute("CREATE TABLE IF NOT EXISTS cursor_v1(n INTEGER, rid TEXT, protocol TEXT)")
    db.execute(
        "CREATE TABLE IF NOT EXISTS selected_v1(written REAL, rid TEXT PRIMARY KEY, start REAL, data TEXT)"
    )
    saved = db.execute("SELECT * FROM cursor_v1").fetchone()
    with ExitStack() as stack:
        live = stack.enter_context(closing(arc._ro(path)))
        live.execute("PRAGMA busy_timeout=80")
        live.execute("PRAGMA cache_size=-1024")
        live.execute("BEGIN")
        entries = arc.manifest(live, "forecasts")
        if len(entries) > 32:
            raise TimeoutError
        src = [(live, "forecasts", "rowid")]
        for ent in entries:
            check()
            seg = stack.enter_context(closing(arc._open_segment(path.parent, ent)))
            seg.execute("PRAGMA cache_size=-256")
            src.append((seg, "seg_rows", "_rowid"))
        if saved and (
            saved[2] != protocol.PROTOCOL_SHA256
            or not any(
                c.execute(f"SELECT id FROM {t} WHERE {rid}=?", (saved[0],)).fetchone() == (saved[1],)
                for c, t, rid in src
            )
        ):
            with db:
                db.execute("DELETE FROM selected_v1")
                db.execute("DELETE FROM cursor_v1")
            saved = None
        pos = saved[0] if saved else 0
        streams = [
            c.execute(f"SELECT {rid},id,payload FROM {t} WHERE {rid}>? ORDER BY {rid}", (pos,))
            for c, t, rid in src
        ]

        def commit(rows, n, ident):
            with db:
                db.executemany("INSERT INTO selected_v1 VALUES (?,?,?,?)", rows)
                db.execute("DELETE FROM cursor_v1")
                db.execute("INSERT INTO cursor_v1 VALUES (?,?,?)", (n, ident, protocol.PROTOCOL_SHA256))

        count = 0
        batch = []
        for n, rid, payload in heapq.merge(*streams, key=lambda r: r[0]):
            if count % 16 == 0:
                check()
            if n <= pos:
                raise ValueError("receipt order")
            pos = n
            f = json.loads(payload)
            f["id"] = rid
            r = _lite(f)
            if r and r[2] >= now - WINDOW:
                batch.append(r)
            count += 1
            if not count % 128:
                commit(batch, n, rid)
                batch = []
        if count % 128:
            commit(batch, n, rid)
    with db:
        db.execute("DELETE FROM selected_v1 WHERE start<?", (now - WINDOW,))
    check()


def _clean(doc):
    from . import settle

    if (
        doc["model"] != protocol.MODEL_VERSION
        or doc["protocol"] != protocol.PROTOCOL_SHA256
        or doc["settle"] != settle.VERSION
        or type(doc["as_of"]) is not int
    ):
        return {}
    return {
        "model": protocol.MODEL_VERSION,
        "protocol": protocol.PROTOCOL_SHA256,
        "settle": settle.VERSION,
        "as_of": doc["as_of"],
        "days": 30,
        "sports": {
            s: {
                g: {
                    k: n
                    for k, n in doc["sports"][s][g].items()
                    if k in COUNT and type(n) is int and 0 <= n < 10000000000
                }
                for g in SECTIONS
            }
            for s in NEW_SPORTS
        },
    }


def read(root):
    """Constant-size private ops read. No source queries or raw receipt exports."""
    try:
        with (Path(root) / FILE).open("rb") as fd:
            data = fd.read(LIMIT + 1)
        if len(data) <= LIMIT:
            return _clean(json.loads(data))
    except (KeyError, ValueError, OSError, TypeError, AttributeError, RecursionError):
        pass
    return {}


def refresh(root, *, seconds, rss_ok, clock=time.monotonic):
    from . import forecast, settle, receipt_archive as arc
    import shutil
    import sqlite3

    root = Path(root)
    last = read(root)
    now = time.time()
    if last and 0 <= now - last["as_of"] < CYCLE:
        return "recent"
    if not all((root / f).is_file() for f in (forecast.DB_NAME, settle.DB_NAME)):
        return "missing"
    if shutil.disk_usage(root).free < 512 * 1024**2:
        return "reserve"
    deadline = clock() + seconds

    def check():
        if clock() >= deadline or not rss_ok():
            raise TimeoutError

    check()
    with closing(sqlite3.connect(root / INDEX, timeout=0.05)) as db:
        _update_index(db, root / forecast.DB_NAME, check, now)
        records = db.execute("SELECT written,rid,start,data FROM selected_v1")
        with closing(
            arc._iter_table(root / settle.DB_NAME, "receipts", ["offer_key", "seq", "payload"])
        ) as receipts:
            stats = aggregate(records, receipts, now, check)
    doc = dict(
        model=protocol.MODEL_VERSION,
        protocol=protocol.PROTOCOL_SHA256,
        settle=settle.VERSION,
        as_of=int(now),
        sports=stats,
    )
    blob = json.dumps(_clean(doc), separators=(",", ":"), allow_nan=False).encode()
    if len(blob) > LIMIT:
        raise ValueError("oversized side summary")
    check()
    tmp = root / (FILE + ".part")
    tmp.write_bytes(blob)
    os.replace(tmp, root / FILE)
    return "published"
