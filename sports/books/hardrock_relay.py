"""Hard Rock owner collector transport, not a new odds model or parser.

The public feed is fetched by GitHub Actions without login/proxy/geo override.
ADMIN-only requests enqueue a bounded compressed capture. One spool writer appends it;
the existing books worker reads it incrementally, using hardrock.parse_props unchanged.
Original fetch times survive every retry. No stale capture renews a quote. Temporary
transport files keep two UTC days; only this module's spool/cache is pruned, never quotes.
"""
import base64
import hashlib
import json
import math
import queue
import threading
import time
import zlib
from datetime import datetime, timezone, timedelta

from .. import config
from . import hardrock, store
from .base import FetchResult

MAX_PACKED = 60000
MAX_RAW = 2 * 1024 * 1024
DAY_BYTES = 192 * 1024 * 1024
MAX_AGE = 600
_Q = queue.Queue(maxsize=32)
_LOCK = threading.Lock()
_WRITER = None
_STATS = {"queued": 0, "written": 0, "errors": 0, "last_id": None, "last_observed_at": None}


def now_utc():
    return datetime.now(timezone.utc)


def stamp(s):
    d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if d.tzinfo is None:
        raise ValueError("timezone required")
    return d.astimezone(timezone.utc)


def root():
    return config.DATA_DIR / "hardrock_spool"


def pack(data):
    raw = json.dumps(data, separators=(",", ":"), allow_nan=False).encode()
    if len(raw) > MAX_RAW:
        raise ValueError("capture too large")
    packed = base64.b64encode(zlib.compress(raw)).decode()
    if len(packed) > MAX_PACKED:
        raise ValueError("compressed capture too large")
    return {"capture": packed}


def _decode_full(body, now=None, max_age=120):
    now = now or now_utc()
    s = body["capture"]
    if not isinstance(s, str) or len(s) > MAX_PACKED:
        raise ValueError("capture size")
    try:
        dec = zlib.decompressobj()
        raw = dec.decompress(base64.b64decode(s, validate=True), MAX_RAW + 1)
        if len(raw) > MAX_RAW or not dec.eof or dec.unused_data:
            raise ValueError("compressed bounds")
        d = json.loads(raw)
        captured = stamp(d["observed_at"])
        age = (now - captured).total_seconds()
        if not -30 <= age <= max_age or d["league"] not in hardrock.relay_leagues() or d["state"] != hardrock.state():
            raise ValueError("capture scope/time")
        lad = hardrock.ladder(d["ladder"])
        if not all(math.isfinite(v) for v in lad.values()):
            raise ValueError("invalid odds")
        ev = hardrock.event_of(d["event"], d["league"], now)
        if ev is None or not str(ev.provider_event_id).isdigit():
            raise ValueError("invalid event")
        # Run the SAME strict parser before acceptance; quotes themselves are never trusted from the sender.
        offers = hardrock.parse_props(d["event"], ev, d["league"], lad)
    except (zlib.error, UnicodeError, AttributeError, IndexError) as e:
        raise ValueError("invalid capture") from e
    entry = {"id": hashlib.sha256(raw).hexdigest(), "observed_at": d["observed_at"],
             "league": d["league"], "event_id": ev.provider_event_id, "capture": s}
    return entry, ev, offers


def decode(body, now=None, max_age=120):
    return _decode_full(body, now=now, max_age=max_age)[0]


def status():
    with _LOCK:
        return dict(_STATS, queue=_Q.qsize(), queue_full=_Q.full(), supported_leagues=list(hardrock.relay_leagues()))


def spool(entry):
    global _WRITER
    try:
        _Q.put_nowait(entry)
    except queue.Full:
        return False
    with _LOCK:
        _STATS["queued"] += 1
        if _WRITER is None or not _WRITER.is_alive():
            _WRITER = threading.Thread(target=_write, name="hardrock-spool", daemon=True)
            _WRITER.start()
    return True


def flush(entry):
    root().mkdir(parents=True, exist_ok=True)
    f = root() / (now_utc().strftime("%Y-%m-%d") + ".jsonl")
    row = (json.dumps(entry, separators=(",", ":")) + "\n").encode()
    if (f.stat().st_size if f.exists() else 0) + len(row) > DAY_BYTES:
        raise ValueError("spool daily cap")
    with f.open("ab") as out:
        out.write(row)


def _write():
    while True:
        entry = _Q.get()
        try:
            flush(entry)
            with _LOCK:
                _STATS.update(written=_STATS["written"] + 1, last_id=entry["id"],
                              last_observed_at=entry["observed_at"])
        except Exception:
            with _LOCK:
                _STATS["errors"] += 1
        finally:
            _Q.task_done()


def _event_prefix(league):
    # Existing NFL rows keep their keys. A coincident NBA id is independent.
    return "hardrock_relay:event:" if league == "nfl" else "hardrock_relay:nba:event:"


def ingest(db, now):
    """Worker only. Resumable offsets; one latest transport capture per game; immutable odds live elsewhere."""
    prefix = "hardrock_relay:"
    for f in sorted(root().glob("????-??-??.jsonl")):
        try:
            day = datetime.strptime(f.stem, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        if day.date() < (now - timedelta(days=1)).date():
            f.unlink()                     # this module's temporary transport only, never a source/quote database
            db.execute("DELETE FROM sports_book_settings WHERE key=?", (prefix + "offset:" + f.name,))
            db.commit()
            continue
        key = prefix + "offset:" + f.name
        offset = int(store.setting(db, key, "0"))
        with f.open("rb") as src:
            src.seek(offset)
            for _ in range(1000):
                line = src.readline(MAX_PACKED + 1024)
                if not line or not line.endswith(b"\n"):
                    break                  # writer may still be appending; never advance past a partial row
                offset = src.tell()
                try:
                    outer = json.loads(line)
                    validated = decode(outer, now=now, max_age=MAX_AGE)
                    event_key = _event_prefix(validated["league"]) + validated["event_id"]
                    old = json.loads(store.setting(db, event_key, "null"))
                    if old is None or stamp(old["observed_at"]) < stamp(validated["observed_at"]):
                        store.set_setting(db, event_key, json.dumps(validated), now=now)
                except (ValueError, TypeError, KeyError, OverflowError):
                    pass                   # stale/bad frames cannot refresh stored odds
            store.set_setting(db, key, str(offset), now=now)
    available = {}
    rows = db.all("SELECT key,value FROM sports_book_settings WHERE key LIKE ? OR key LIKE ?",
                  (_event_prefix("nfl") + "%", _event_prefix("nba") + "%"))
    for row in rows:
        try:
            entry = json.loads(row["value"])
            at = stamp(entry["observed_at"])
        except (ValueError, TypeError, AttributeError, KeyError, OverflowError):
            continue
        if (now - at).total_seconds() > MAX_AGE:
            db.execute("DELETE FROM sports_book_settings WHERE key=?", (row["key"],))
            db.commit()
        elif at <= now + timedelta(seconds=30):
            available[row["key"]] = store.iso(at)
    return available


def _ordered(db, league, now, available):
    """Give each pending game a turn before replaying an unchanged capture.

    A time-limited worker can take only the first game of a pass. Use the
    observation it actually recorded for this league, even when the same
    low-numbered event gets a new capture every pass. Keep retries possible.
    """
    prefix = _event_prefix(league)
    keys = [key for key in available if key.startswith(prefix)]
    if not keys:
        return
    served = {prefix + r["provider_event_id"]: r["last_seen_at"] for r in db.all(
        "SELECT provider_event_id,last_seen_at FROM sports_book_events "
        "WHERE provider=? AND league=? AND last_seen_at>=?",
        ("hardrockbet", league, store.iso(now - timedelta(seconds=MAX_AGE))))}

    def rank(key):
        last = served.get(key, "")
        return last >= available[key], last, key

    keys = sorted(keys, key=rank)[:40]
    query = "SELECT key,value FROM sports_book_settings WHERE key IN (" + ",".join("?" for _ in keys) + ")"
    rows = {r["key"]: r["value"] for r in db.all(query, tuple(keys))}
    for key in keys:
        if key in rows:
            yield key, rows[key]


def read_batches(db, league, now):
    if league not in hardrock.relay_leagues():
        return
    for key, raw in _ordered(db, league, now, ingest(db, now)):
        try:
            entry = json.loads(raw)
            validated, ev, offers = _decode_full(entry, now=now, max_age=MAX_AGE)
            if validated["league"] != league or key != _event_prefix(league) + validated["event_id"]:
                continue
            yield FetchResult(events=[ev], offers=offers, http_status=200, observed_at=validated["observed_at"])
        except (ValueError, TypeError, KeyError, OverflowError):
            continue
