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

BOOKS = ("fanduel", "betrivers", "bovada", "hardrockbet")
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


def _repeated_main(book, previous, current, seen):
    """Keep a complete standard O/U when a separate ladder repeats its exact terms.

    These two feeds often repeat the Over as a milestone at the same threshold.
    The main quote must stand on its own. No side comes from a different market.
    """
    if book not in ("betrivers", "fanduel") or not previous:
        return None
    main, other = (previous, current) if previous[2] == "main" else (current, previous)
    if (main[2] != "main" or other[2] != "alternate" or None in main[:2]
            or main[3][:-1] != other[3][:-1] or not main[4] or main[4] != other[4]):
        return None
    a, b = seen[main[3]], seen[other[3]]
    if (a[0][:2] != b[0][:2] or not a[0][2] or not b[0][2] or a[0][2] == b[0][2]
            or (book == "betrivers" and not a[0][1])):
        return None
    for raw, row in ((a, main), (b, other)):
        for value, actual, required in zip(raw[1:], row[:2], main[:2]):
            if value is None and actual is None:
                continue
            if not value or not value[2] or value[0] != "open" or value[1] != actual or actual != required:
                return None
    return main


def _distinct_main(book, league, quotes, by_line):
    """An Over milestone and a standard handicap are separately priced products.

    Require exactly one complete native standard and only explicitly named one-sided
    products beside it. The bridge keeps one alternate per side, so inspect every
    raw selection before discarding that alternate. Never borrow its odds.
    """
    from .fanduel import STAT, _THRESHOLD

    if len(quotes) != 2:
        return None
    (q, main), (other, alt) = quotes if quotes[0][0].variant == "main" else quotes[::-1]
    if (q.variant != "main" or other.variant != "alternate" or q.scope != "full_game"
            or main[3][:-1] != alt[3][:-1] or not main[4] or main[4] != alt[4]
            or None in main[:2] or alt[0] is None or alt[1] is not None
            or q.player_name != other.player_name):
        return None
    rows = by_line.get(main[3][:-1], ())
    if len(rows) not in (3, 4):
        return None
    if book == "betrivers":
        pid = rows[0].get("provider_player_id")
        if (league != "nfl" or len(rows) != 3 or type(pid) is not int or pid <= 0
                or any(o.get("_checked_yards") is not True or o.get("provider_player_id") != pid for o in rows)
                or not q.source_updated_at or not other.source_updated_at):
            return None
    elif book != "fanduel" or STAT[FAMILIES[league]].get(q.source_stat) != q.stat:
        return None
    products, selections, markets_seen = set(), set(), {q.market_id}
    for o in rows:
        mid, sid = o.get("provider_market_id"), o.get("provider_selection_id")
        label = o.get("stat_label") or ""
        if (o.get("jurisdiction") != "oh" or not re.fullmatch(r"[1-9][0-9]*", str(o["provider_event_id"]))
                or o["player"] != q.player_name or o.get("start") != main[4] or o["status"] != "open"
                or not _number(o["line"]) or not _number(o["price_decimal"]) or o["price_decimal"] <= 1
                or type(sid) is not int or sid <= 0 or sid in selections):
            return None
        if book == "fanduel" and (not re.fullmatch(r"[0-9]+\.[0-9]+", str(mid))
                or o.get("provider_player_id") is not None or o.get("provider_updated_at") is not None):
            return None
        if book == "betrivers" and (type(mid) is not int or mid <= 0 or not o.get("provider_updated_at")):
            return None
        selections.add(sid)
        if o["market_type"] == "standard":
            product = o["side"]
            if (mid != q.market_id or label != q.source_stat
                    or o["price_decimal"] != main[0 if product == "over" else 1]):
                return None
        else:
            if o["market_type"] != "alternate" or o["side"] != "over" or mid in markets_seen:
                return None
            markets_seen.add(mid)
            threshold = _THRESHOLD.fullmatch(label)
            if book == "betrivers":
                product = "milestone"  # Original OT_YES, threshold and criterion already checked at parse.
            elif label == "Alt " + q.source_stat:
                product = "alternate"
            elif (threshold and threshold["stat"] == q.source_stat and len(threshold["n"]) <= 6
                  and int(threshold["n"]) - 0.5 == q.line):
                product = "milestone"
            else:
                return None
            if mid == other.market_id and (label, o["price_decimal"]) != (other.source_stat, alt[0]):
                return None
        if product in products:
            return None
        products.add(product)
    if {"over", "under"} <= products and other.market_id in markets_seen - {q.market_id}:
        return main
    return None


def _rows(league, book, event, at, offers, records):
    """Pair only within this pull. A rejected pair cannot promote a sibling variant."""
    seen, bad = {}, set()
    native_lines, native_quotes = {}, {}
    check_products = book == "fanduel" or (book == "betrivers" and league == "nfl")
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
        if check_products and o["period"] == "game":
            native_lines.setdefault(k[:-1], []).append(o)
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
    out, conflicts = {}, set()
    for q in records:
        if q.platform != book or q.league != league or q.event_id != event or q.observed_at != at:
            return None
        if q.availability == "suspended" and not q.promotional and dict(q.extras).get("pair_conflict"):
            conflicts.add((q.player_id, q.stat, q.scope, q.line))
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
        value = (*prices, q.variant, pair, q.listed_start_utc)
        if check_products and q.scope == "full_game":
            native_quotes.setdefault(key, []).append((q, value))
        if (
            pair not in seen
            or pair in bad
            or prices == (None, None)
            or any(n is not None and (not _number(n) or n <= 1) for n in prices)
        ):
            out[key] = None
        elif key in out and out[key] != value:
            out[key] = _repeated_main(book, out[key], value, seen)
        else:
            out[key] = value
    for key, quotes in native_quotes.items():
        if out[key] is None:
            out[key] = _distinct_main(book, league, quotes, native_lines)
    return [[*k, *out[k][:3]] for k in sorted(out) if out[k] is not None and k not in conflicts]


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
