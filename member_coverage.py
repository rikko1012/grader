"""Owner-only coverage of actual board records, independent of scrape/job health.

Read the completed grading cache, never build a board or open a provider connection.
Inputs and outputs belong to one cache entry; different polls, book tabs and optional
price-only comparison rows must never be subtracted from each other.
"""
import codecs
import json
import math
import os
import re
import sys
import time
from collections import ChainMap, Counter, defaultdict
from datetime import datetime

SPORTS = {"nba": "NBA", "nfl": "NFL", "nhl": "NHL", "cbb": "CBB", "cfb": "CFB",
          "soccer": "Soccer", "tennis": "Tennis", "mlb": "MLB", "wnba": "WNBA",
          "cs2": "CS2", "lol": "LoL", "dota": "Dota 2", "valorant": "Valorant", "cod": "CoD"}
_MODULE = {"cs2": "workspace_api", "lol": "workspace_lol", "dota": "workspace_dota",
           "nba": "workspace_sports", "nfl": "workspace_sports",
           "soccer": "workspace_expansion", "tennis": "workspace_expansion"}
PRIMARY = ("prizepicks", "underdog")
SHIFT_S = 20 * 60
CHUNK = 64 * 1024
MAX_ROW = 512 * 1024
MAX_ROWS = 60000
MAX_GROUPS = 512
_MAX_SOURCES = 48
_LIST = re.compile(br'"(records|novig_rows|comparison_rows)"\s*:\s*\[')
_CACHED = {}
_LAST = {}


def _obj(value):
    return value if isinstance(value, dict) else {}


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _tag(value):
    # Only metric dimensions. No player, matchup, offer ID, member or arbitrary error text.
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9._+\-]{1,56}", value) else "other"


def _unique(pairs):
    out = dict(pairs)
    if len(pairs) != len(out):
        raise ValueError("duplicate field")
    return out


def _reject(_):
    raise ValueError("non-finite value")


def _records(data, envelope=None):
    """Read the primary list. Validate and count any separate price lists without copying them."""
    if not isinstance(data, bytes):
        raise ValueError("missing board")
    offset, wrapper, lists = 0, bytearray(), {}
    while True:
        start = _LIST.search(data, offset, offset + MAX_ROW)
        end = len(data) if start is None else start.end()
        if len(wrapper) + end - offset > MAX_ROW:
            raise ValueError("oversized metadata")
        wrapper.extend(data[offset:end])
        if start is None:
            break
        key = start[1].decode("ascii")
        if key in lists:
            raise ValueError("duplicate list")
        if key == "records":
            offset = yield from _items(data, end)
            lists[key] = None
        else:
            counts = Counter()
            items = _items(data, end)
            while True:
                try:
                    row = next(items)
                except StopIteration as stop:
                    offset = stop.value
                    break
                app = _tag(_obj(row.get("offer")).get("platform"))
                counts[app if app in counts or len(counts) < _MAX_SOURCES else "other"] += 1
            lists[key] = dict(counts)
        wrapper.extend(b"]")
    if "records" not in lists:
        raise ValueError("no record list")
    meta = json.loads(wrapper, object_pairs_hook=_unique, parse_constant=_reject)
    if any(_obj(meta).get(k) != [] for k in lists):
        raise ValueError("invalid list location")
    if envelope is not None:
        envelope.update(meta)
        envelope["price_counts"] = {k: c for k, c in lists.items() if c is not None}


def _items(data, offset):
    """Bounded UTF-8 and JSON decoding, including a split inside a player name."""
    utf = codecs.getincrementaldecoder("utf8")()
    decode = json.JSONDecoder(parse_constant=_reject).raw_decode
    text = ""
    pos = size = read = 0
    need_comma = after_comma = False
    while True:
        if size - pos < 16384 and offset < len(data):
            end = min(offset + CHUNK, len(data))
            text = text[pos:] + utf.decode(data[offset:end], final=end == len(data))
            offset, pos, size = end, 0, len(text)
        while pos < size and text[pos] in " \t\r\n":
            pos += 1
        if pos == size:
            if offset >= len(data):
                raise ValueError("truncated board")
            continue
        if text[pos] == "]":
            if after_comma:
                raise ValueError("trailing comma")
            return offset - len(text[pos + 1:].encode("utf8")) - len(utf.getstate()[0])
        if need_comma:
            if text[pos] != ",":
                raise ValueError("missing delimiter")
            pos += 1
            need_comma, after_comma = False, True
            continue
        try:
            row, end = decode(text, pos)
        except json.JSONDecodeError:
            if offset >= len(data) or size - pos >= MAX_ROW:
                raise
            end = min(offset + CHUNK, len(data))
            text = text[pos:] + utf.decode(data[offset:end], final=end == len(data))
            offset, pos, size = end, 0, len(text)
            continue
        read += 1
        if not isinstance(row, dict) or end - pos > MAX_ROW or read > MAX_ROWS:
            raise ValueError("invalid or oversized board")
        yield row
        pos, need_comma, after_comma = end, True, False
        if read % 512 == 0:
            time.sleep(0)  # yield to request handling, not a busy wait


def _key(row):
    o = _obj(row.get("offer"))
    app, rid = o.get("platform"), o.get("offer_id")
    if not isinstance(app, str) or not app or type(rid) not in (str, int) or not str(rid):
        return None
    return app, str(rid)


def _signature(row):
    o, m, p, event = (_obj(row.get(k)) for k in ("offer", "market", "player", "event"))
    return (o.get("revision"), o.get("line"), m.get("stat"), m.get("period"),
            p.get("id") or p.get("key") or p.get("name"), event.get("start_utc"), event.get("id"),
            *((_obj(o.get(side)).get("offered"), _obj(o.get(side)).get("payout"), _obj(o.get(side)).get("price"))
              for side in ("over", "under")))


def _history(row):
    t = _obj(_obj(row.get("history")).get("l10"))
    if not t:
        return "history_absent"
    n = t.get("n")
    parts = t.get("over"), t.get("under"), t.get("push", 0)
    if type(n) is not int or not 0 <= n <= 10:
        return "history_invalid"
    if not n and all(x in (None, 0) for x in parts):
        return "no_games"
    if any(type(x) is not int or x < 0 for x in parts) or sum(parts) != n:
        return "history_invalid"
    return "history_ready"


def _offered(row):
    o = _obj(row.get("offer"))
    return any(_obj(o.get(side)).get("offered") is True for side in ("over", "under"))


def _findings(sport, row):
    s, o = _obj(row.get("scout")), _obj(row.get("offer"))
    _, line, stat, period, pid, start = _signature(row)[:6]
    if not (_key(row) and row.get("sport") == sport and stat and period and pid and _ts(start) and _number(line)):
        yield "malformed"
    reference = bool(_obj(row.get("extra")).get("reference_only"))
    if reference:
        yield "reference"
    elif not _offered(row):
        yield "no_side"
    if row.get("inventory_only"):
        yield "inventory"
    if row.get("research_only"):
        yield "research"
    status = _history(row)
    yield status
    projected = _number(s.get("projection"))
    if not projected:
        yield "no_projection"
    prob = s.get("p_side")
    if prob is None:
        yield "no_estimate"
    elif not _number(prob) or not 0 <= prob <= 1:
        yield "invalid_estimate"
    held = s.get("hold") or s.get("chance_withheld")
    if held:
        yield "held"
    if not s.get("grade") and not held and not reference:
        yield "no_grade"
        # An intentional Lean is not an absent grade calculation.
        if not (s.get("side") in ("over", "under") and _number(prob) and s.get("model_version")):
            yield "no_decision"
    if s.get("ap") == "usual":
        yield "population_only"
    selected = s.get("side")
    side_ok = selected in ("over", "under") and _obj(o.get(selected)).get("offered") is True
    model = s.get("units_model", s.get("units"))
    explicit = not reference and not row.get("research_only") and not row.get("inventory_only")
    if _number(s.get("units")) and s["units"] > 0 and (status != "history_ready" or not projected):
        yield "units_without_evidence"
    if explicit and _number(model) and model > 0 and (not projected or not side_ok or held or not _number(prob)):
        yield "unsafe_units"
    if row.get("slip_ok") is True and (not projected or not _offered(row) or
                                      (selected and not side_ok and explicit)):
        yield "slip_without_evidence"
    if not _ts(o.get("seen_at")):
        yield "no_quote_time"


def measure(sport, original, body, *, empty=None, index=None, warming=(), envelope=None):
    """Count and reconcile exact keys, including a lost and replaced line at equal totals."""
    totals, records, groups, books = Counter(before=0, listed=0), {}, defaultdict(Counter), defaultdict(Counter)
    same = original is body
    if index is not None:
        index = {(str(app), str(rid)) for keys in (index, warming) for app, rid in keys}
    source_meta, result_meta = {}, {}
    if not same:
        for row in _records(original, source_meta):
            totals["before"] += 1
            if empty and empty(row):
                totals["unavailable"] += 1
                continue
            key = _key(row)
            if not key:
                totals["bad_source"] += 1
                continue
            if key in records:
                totals["duplicate_source"] += 1
            records[key] = _signature(row)
    seen = set()
    for row in _records(body, result_meta):
        totals["listed"] += 1
        key = _key(row)
        if key:
            if key in seen:
                totals["duplicate"] += 1
            seen.add(key)
            if not same:
                sig = records.pop(key, None)
                if sig is None:
                    totals["unexpected"] += 1
                elif sig != _signature(row):
                    totals["mismatched"] += 1
            if index is not None and key[0] in PRIMARY and key not in index and not row.get("inventory_only"):
                totals["not_indexed"] += 1
        market = _obj(row.get("market"))
        app = _tag(key[0]) if key else "other"
        if len(books) >= _MAX_SOURCES and app not in books:
            app = "other"
            totals["overflow"] += 1
        name = "|".join((app, _tag(market.get("stat")), _tag(market.get("period"))))
        if name not in groups and len(groups) >= MAX_GROUPS:
            name = "other"
            totals["overflow"] += 1
        group, book = groups[name], books[app]
        group["listed"] += 1
        start = _ts(_obj(row.get("event")).get("start_utc"))
        if start:
            group["last_start"] = max(group["last_start"], start)
        book["listed"] += 1
        for k in _findings(sport, row):
            totals[k] += 1
            group[k] += 1
            book[k] += 1
    if same:
        totals["before"] = totals["listed"]
        source_meta = result_meta
    if envelope is not None:
        envelope.update(result_meta)
    if source_meta.get("feeds") != result_meta.get("feeds") or result_meta.get("sport", sport) != sport:
        totals["wrong_feed"] += 1
    inventory = _obj(source_meta.get("coverage"))
    supplied = inventory.get("current_offers")
    if supplied is not None:
        if type(supplied) is not int or supplied < 0:
            totals["wrong_feed"] += 1
        else:
            totals["declared"] = supplied
            if supplied > totals["before"]:
                totals["before_missing"] = supplied - totals["before"]
    if _number(inventory.get("pending_history")):
        totals["pending_history"] = inventory["pending_history"]
    totals["missing"] = len(records)
    for (app, _), sig in records.items():
        tag = _tag(app)
        if len(books) < _MAX_SOURCES or tag in books:
            books[tag]["missing"] += 1
        name = "|".join((tag, _tag(sig[2]), _tag(sig[3])))
        if name in groups or len(groups) < MAX_GROUPS:
            groups[name]["missing"] += 1
        else:
            totals["overflow"] += 1
    return {"counts": dict(totals), "books": {k: dict(v) for k, v in books.items()}, "prices": result_meta["price_counts"],
            "history_at": _ts(inventory.get("history_at")),
            "markets": {k: dict(v) for k, v in groups.items()}}


def _snap(sport):
    module = sys.modules.get(_MODULE.get(sport, "workspace_newsports"))
    snap = _obj(getattr(module, "_SNAP", None))
    return dict(snap if sport in ("cs2", "lol", "dota") else _obj(snap.get(sport)))


def _ts(t):
    if _number(t):
        return t
    try:
        dt = datetime.fromisoformat(str(t).replace("Z", "+00:00"))
        return dt.timestamp() if dt.tzinfo is not None else None
    except (ValueError, OverflowError, OSError):
        return None


def _fresh(feeds, now):
    book_times = {}
    for k in PRIMARY:
        f = _obj(feeds.get(k))
        at = _ts(f.get("at"))
        if not f or f.get("state") not in ("ok", "empty") or not at or not -90 <= now - at <= SHIFT_S:
            book_times[k] = None
        else:
            book_times[k] = at
    return book_times


def _origin(sport, raw, snap, now):
    """Prove that the card index and listed prices belong to the exact source object."""
    cached = getattr(sys.modules.get("self_audit"), "_CACHE", {}).get(("board", sport))
    if cached and cached[2] is raw:
        raw = cached[0]
    index = snap.get("index")
    if snap.get("body") is raw:
        return True, index, id(index)
    view = getattr(sys.modules.get("workspace_listings"), "LIVE", {}).get(sport)
    if (sport in ("nba", "nfl") and view and view.get("body") is raw and
            view.get("gen") == snap.get("gen") and view.get("at", math.inf) <= now < view.get("stop", 0)):
        return True, ChainMap(view.get("cards") or {}, index or {}), (id(index), id(view))
    return False, None, None


def _observe(sport, now, grader):
    snap = _snap(sport)
    on = bool(grader and grader.enabled())
    built = _obj(grader._OUT.get((sport, None))) if on else {}
    raw = built.get("src") if on else snap.get("body")
    final = built.get("body") if on else raw
    if not raw or not final:
        return {"state": "waiting"}
    aligned, index, marker = _origin(sport, raw, snap, now)
    token = (on, built.get("id"), built.get("at"), snap.get("gen"), snap.get("at") if not on else None,
             id(final), id(raw), marker)
    cached = _CACHED.get(sport)
    if not cached or cached[0] != token:
        meta = {}
        data = measure(sport, raw, final, empty=grader.empty if on else None, index=index,
                       warming=snap.get("warming") or (), envelope=meta)
        feeds = _obj(meta.get("feeds"))
        _CACHED[sport] = (token, data, feeds)
    else:
        _, data, feeds = cached
    # A new scrape is not proof of a regrade. Use only the clocks in the actual
    # member answer, never the latest clocks in an unrelated snapshot.
    at = built.get("at") if on else snap.get("at")
    if aligned and on and _number(built.get("seen")):
        at = max(at or 0, built["seen"])
    return {**data, "source_times": _fresh(feeds, now),
            "states": {k: _tag(_obj(feeds.get(k)).get("state")) for k in PRIMARY},
            "state": "read" if aligned else "waiting", "at": at,
            "index_checked": index is not None, "build": built.get("id", snap.get("gen"))}


def collect(now):
    global _LAST
    grader = sys.modules.get("grade_every")
    report = {}
    for sport in SPORTS:
        try:
            report[sport] = _observe(sport, now, grader)
        except Exception as e:
            report[sport] = {"state": "unread", "cause": type(e).__name__}
    _LAST = {"at": now, "sports": report}
    return report


def status():
    return _LAST


HARD = ("before_missing", "missing", "unexpected", "mismatched", "bad_source", "duplicate_source", "duplicate",
        "wrong_feed", "not_indexed", "malformed", "history_invalid", "invalid_estimate",
        "unsafe_units", "slip_without_evidence")


def _required(sport):
    if sport == "mlb" or (sport == "dota" and os.environ.get("SCOUT_DOTA_UD", "1") == "0"):
        return ("prizepicks",)
    return PRIMARY


def _regressed(evidence, recent):
    return any(t < evidence.get(k, 0) for k, t in recent.items())


def _advanced(evidence, recent):
    return all(t > evidence.get(k, 0) for k, t in recent.items())


def _breaks(item, mem, now):
    """Separate a provider withdrawal from a pipeline loss at equal feed revisions.

    Keep one bounded observation of future primary markets per sport, never IDs.
    An unverified disappearance needs investigation. It is not proof that a
    provider still offers a line, and cannot cause a line to reappear.
    """
    prior = _obj(mem.get("markets"))
    current = {key: (v.get("last_start"), v.get("history_ready", 0), v.get("listed", 0))
               for key, v in _obj(item.get("markets")).items() if isinstance(key, str) and
               key.split("|")[0] in PRIMARY and _number(_obj(v).get("last_start")) and v["last_start"] > now}
    missing, degraded = [], []
    for key, values in prior.items():
        if not isinstance(values, (tuple, list)) or len(values) != 3 or not all(_number(n) for n in values):
            continue
        start, ready, listed = values
        if start <= now + 120:
            continue
        if key not in current:
            missing.append(key)
        elif ready and not current[key][1] and current[key][2] >= listed:
            degraded.append(key)
    mem["markets"] = current
    return missing, degraded


def assess(sport, data, mem, now, up):
    """One issue per sport. Never clear a real loss on an unread or obsolete snapshot."""
    item = _obj(data)
    recent = _obj(item.get("source_times"))
    required = _required(sport)
    at = _ts(item.get("at"))
    current = (at and -90 <= now - at <= SHIFT_S and
               all(_number(recent.get(k)) and -90 <= now - recent[k] <= SHIFT_S for k in required))
    clocks = {k: recent.get(k) for k in required}
    n = Counter(_obj(item.get("counts")))
    since = mem.setdefault("blind", now)
    if (item.get("state") != "read" or not current or item.get("index_checked") is False or
            _regressed(_obj(mem.get("observed")), clocks)):
        if up > SHIFT_S and now - since >= SHIFT_S:
            return "wrong", "Board or source verification overdue", True
        return "unknown", "Awaiting current board and feed evidence", True
    mem.pop("blind", None)
    mem["observed"] = clocks
    removed, degraded = _breaks(item, mem, now)
    text = f"{n['listed']:,} listed, {n['history_ready']:,} with history, {n['no_projection']:,} without a projection"
    losses = sum(n[k] for k in HARD)
    if losses:
        text += ". " + ", ".join(f"{k.replace('_',' ')} {n[k]}" for k in HARD if n[k])
    if n["history_absent"] or n["no_games"]:
        text += f". No history {n['history_absent']}, no games {n['no_games']}"
    if n["units_without_evidence"]:
        text += f". {n['units_without_evidence']} with units but incomplete history or projection"
    if n["no_side"] or n["no_decision"] or n["no_estimate"] or n["no_quote_time"]:
        text += (f". No side {n['no_side']}, no decision {n['no_decision']}, "
                 f"no estimate {n['no_estimate']}, missing time {n['no_quote_time']}")
    if n["population_only"]:
        text += f". Population only {n['population_only']}"
    if removed:
        text += f". Markets withdrawn {len(removed)} ({', '.join(removed[:3])})"
    if degraded:
        text += f". History disappeared for {len(degraded)} markets ({', '.join(degraded[:3])})"
    if n["pending_history"]:
        text += f". Awaiting history {n['pending_history']}"
    empty = not n["listed"]
    if not empty:
        mem["nonempty"] = True
        mem.pop("empty", None)
    if losses or degraded:
        mem["loss"] = clocks
        if degraded:
            mem["lost_history"] = degraded
        mem.pop("empty", None)
        return "wrong", text, True
    still_missing = [k for k in mem.get("lost_history") or [] if k in mem["markets"] and not mem["markets"][k][1]]
    if still_missing:
        return "wrong", text + f". Missing recent form for {len(still_missing)} previous markets", True
    mem.pop("lost_history", None)
    if not _advanced(_obj(mem.get("loss")), clocks):
        return "unknown", "Waiting for fresh evidence of recovery", True
    # Empty after an outage is evidence only when both source clocks advance twice.
    if empty and (mem.get("nonempty") or mem.get("loss")):
        first = mem.setdefault("empty", clocks)
        if not _advanced(first, clocks):
            return "unknown", "Previously listed lines now empty, waiting for confirmation", True
        mem.pop("nonempty", None)
        mem.pop("empty", None)
    mem.pop("loss", None)
    if empty:
        return "off", "No listed lines on current source reads", False
    if removed or any(n[k] for k in ("overflow", "pending_history", "history_absent", "no_games", "no_projection", "no_estimate",
                          "no_quote_time", "no_decision", "no_side", "population_only")):
        return "look", text, False
    return "good", text, False
