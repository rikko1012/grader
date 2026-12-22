"""Small display-only handoff from the leased books worker. No database or network reads.

One compact JSON object per group line lets the worker copy existing groups without
holding the entire league in memory. The public file is a normal JSON document.
The consumer must also age each group by its own observation time between writes.
"""

import json
import math
import os
import re
import tempfile
from datetime import timedelta

from .. import config, markets
from ..contracts import now_utc, parse_utc

BOOKS = ("fanduel", "betrivers", "bovada", "hardrockbet", "unibet_au")
FAMILIES = {"nba": "basketball", "nfl": "football"}
FILE = "prices.json"
TTL = 35 * 60
MAX_GROUPS = 128
MAX_ROWS = 2048
MAX_GROUP_BYTES = 256 * 1024
MAX_BYTES = 4 * 1024 * 1024


def enabled():
    return os.environ.get("SPORTS_LIVE_BOOK_PRICES", "1").strip().lower() in ("1", "true", "on", "yes")


def _identity(league, book, event):
    return league in FAMILIES and book in BOOKS and re.fullmatch(league + r":espn:[0-9]{1,20}", event or "")


def _number(n):
    return type(n) in (int, float) and math.isfinite(n) and abs(n) < 1e6


def _rows(league, book, event, at, offers, records):
    """Pair only within this pull. Detect conflicts before bridge's per-side last-write wins."""
    seen, bad = {}, set()
    game = None
    for o in offers:
        if (
            o["provider"] != book
            or o["book"] != book
            or o["league"] != league
            or not o["provider_event_id"]
            or o["side"] not in ("over", "under")
        ):
            return None
        source = (o["provider_event_id"], o.get("jurisdiction"))
        if game is not None and game != source:
            return None
        game = source
        if o["market_type"] == "promo":
            continue
        k = (o["player_key"], o["market"], o["period"], o["line"], o["market_type"])
        identity = (o["player"], o.get("provider_player_id"), o.get("provider_market_id"))
        sides = seen.setdefault(k, [identity, None, None])
        i = 1 if o["side"] == "over" else 2
        value = (o["status"], o["price_decimal"], o.get("provider_selection_id"))
        if (
            sides[0] != identity
            or (sides[i] is not None and sides[i] != value)
            or not _number(o["line"])
            or not _number(o["price_decimal"])
            or o["price_decimal"] <= 1
        ):
            bad.add(k)
        sides[i] = value
    out = {}
    for q in records:
        if q.platform != book or q.league != league or q.event_id != event or q.observed_at != at:
            return None
        if q.availability != "open" or q.promotional or not q.player_id:
            continue
        if (
            not re.fullmatch(league + r":player:espn:[0-9]{1,20}", q.player_id)
            or not markets.market(FAMILIES[league], q.stat)
            or q.scope not in ("full_game", "regulation")
            or q.variant not in ("main", "alternate", "ladder_rung")
            or not _number(q.line)
            or (q.source_updated_at and q.source_updated_at > at)
            or (q.listed_start_utc and q.listed_start_utc <= at)
        ):
            continue
        pair = (
            q.player_key,
            q.stat,
            "game" if q.scope == "full_game" else q.scope,
            q.line,
            "standard" if q.variant == "main" else "alternate",
        )
        prices = tuple(s.price if s.offered else None for s in (q.side("over"), q.side("under")))
        key = (q.player_id, q.stat, q.scope, q.line)
        value = (*prices, q.variant)
        if (
            pair not in seen
            or pair in bad
            or prices == (None, None)
            or any(n is not None and (not _number(n) or n <= 1) for n in prices)
            or (key in out and out[key] != value)
        ):
            out[key] = None
        else:
            out[key] = value
    return [[*k, *out[k]] for k in sorted(out) if out[k] is not None]


def _encode(obj):
    return json.dumps(obj, allow_nan=False, separators=(",", ":")).encode("ascii")


def _previous(src, header, league, cutoff, now, new):
    """Index at most one league's bounded file by byte offset. Newest observations first."""
    keep = []
    if src.readline(len(header) + 1) != header:
        return keep
    for _ in range(MAX_GROUPS + 1):
        pos = src.tell()
        line = src.readline(MAX_GROUP_BYTES + 3)
        if line == b"]}":
            return keep
        if not line.endswith(b"\n") or pos + len(line) > MAX_BYTES:
            return []
        comma = int(line.startswith(b","))
        raw = line[comma:-1]
        meta, sep, _rows_bytes = raw.partition(b',"rows":[')
        if not sep or not raw.endswith(b"]}"):
            return []
        try:
            old = json.loads(meta + b"}")
            if set(old) != {"book", "event", "at", "complete"} or type(old["complete"]) is not bool:
                return []
            book, event, at = old["book"], old["event"], old["at"]
        except (ValueError, TypeError, KeyError):
            return []
        if not _identity(league, book, event) or not cutoff <= at <= now:
            continue
        if (book, event) == (new["book"], new["event"]):
            if at > new["at"] or (at == new["at"] and raw == _encode(new)):
                return None
            if at == new["at"]:
                # The two pulls cannot be ordered at source clock resolution.
                new.update(complete=False, rows=[])
        else:
            keep.append((at, pos + comma, len(raw)))
    return []


def _replace(path, league, new, now):
    # run_once holds the sole books lease. Readers see either complete file.
    cutoff = (parse_utc(now) - timedelta(seconds=TTL)).strftime("%Y-%m-%dT%H:%M:%SZ")
    header = b'{"version":"live-1","league":"' + league.encode("ascii") + b'","groups":[\n'
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with path.open("rb") if path.exists() else open(os.devnull, "rb") as src:
            keep = _previous(src, header, league, cutoff, now, new)
            if keep is None:
                return
            raw = _encode(new)
            if len(raw) > MAX_GROUP_BYTES:
                new.update(complete=False, rows=[])
                raw = _encode(new)
            with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".prices-", delete=False) as dst:
                tmp = dst.name
                dst.write(header + raw + b"\n")
                for _, pos, size in sorted(keep, reverse=True)[: MAX_GROUPS - 1]:
                    if dst.tell() + size + 4 > MAX_BYTES:
                        break
                    src.seek(pos)
                    dst.write(b",")
                    dst.write(src.read(size))
                    dst.write(b"\n")
                dst.write(b"]}")
        os.replace(tmp, path)
        tmp = None
    finally:
        if tmp:
            os.unlink(tmp)


def publish(league, book, event, at, complete=False, offers=(), records=()):
    """Best effort after a canonical write. A newer incomplete read invalidates the entire earlier group."""
    try:
        if not enabled() or not _identity(league, book, event):
            return
        now = now_utc()
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", at):
            return
        if not 0 <= (parse_utc(now) - parse_utc(at)).total_seconds() <= TTL:
            return
        rows = None
        if complete is True and len(records) <= MAX_ROWS and len(offers) <= MAX_ROWS * 2:
            rows = _rows(league, book, event, at, offers, records)
        group = {"book": book, "event": event, "at": at, "complete": rows is not None, "rows": rows or []}
        _replace(config.DATA_DIR / "snapshots" / league / FILE, league, group, now)
    except (OSError, ValueError, TypeError, KeyError, OverflowError, AttributeError):
        return
