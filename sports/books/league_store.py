"""One small file per book and league: the open matches and, for each, the newest read of its player prices.

all-props-1222. Before, one file held only the last pass's rows (one match), so a slate never filled. Now a pass reads the matches
whose prices are the oldest, soonest start first, and every other match keeps its own last read until that read's own expiry
(player_prices.BOOK_AGE) - never a fresh time on an old price. No raw answers, no history. Pure file work: no network, no database."""
import json
import os
import time

from price_contracts import player_prices as quotes

FILE_CAP = 900 * 1024               # one book, one league, on disk and in memory
RUNGS = 5                           # thresholds kept per player, stat and period: the two-sided ones, then the nearest to even
GROUPS = 30                         # reads kept alive per book and league (soonest matches first)
LIST_S, DETAIL_S, QUIET_S = 900, 480, 1800
_EVEN = 1.9


def _distance(row):
    two = row.get("over") is not None and row.get("under") is not None
    price = row["over"] if row.get("over") is not None else row["under"]
    implied = 1 / price
    if two:
        implied = implied / (implied + 1 / row["under"])
    return (not two, abs(implied - 1 / 2), row["line"])


def rungs(rows, keep=RUNGS):
    """At most `keep` thresholds of one player's stat; a book's own ladder is long and mostly far from even."""
    held = {}
    for r in rows:
        held.setdefault((r["player"], r["stat"], r["period"]), []).append(r)
    return [r for group in held.values() for r in (sorted(group, key=_distance)[:keep] if len(group) > keep else group)]


def fit(rows, limit):
    """At most `limit` rows, shared by every match: each prop's own best line first (whole game before a period of it), then the other
    thresholds. A full slate loses far rungs, never the later matches."""
    rows = list(rows)
    if len(rows) <= limit:
        return rows
    held = {}
    for r in rows:
        held.setdefault((r["start"], r["player"], r["stat"], r["period"]), []).append(r)
    ranked = [(i, r["period"] not in ("full_game", "regulation"), _distance(r), r["source_id"], r)
              for group in held.values() for i, r in enumerate(sorted(group, key=_distance))]
    return [x[-1] for x in sorted(ranked, key=lambda x: x[:-1])[:limit]]


def load(path):
    try:
        if path.stat().st_size > FILE_CAP + 4096:
            return {"lists": {}, "groups": {}}
        doc = json.loads(path.read_bytes())
    except (OSError, ValueError):
        doc = None
    if not isinstance(doc, dict) or not isinstance(doc.get("lists"), dict) or not isinstance(doc.get("groups"), dict):
        return {"lists": {}, "groups": {}}
    return doc


def events(doc, now):
    """{event id: [id, start, [away, home], competition, link, tabs or None]} of every open match, the newest listing's word on each."""
    out, at = {}, {}
    for listing in doc["lists"].values():
        for e in listing.get("events") or ():
            if e[1] > now and listing["at"] >= at.get(e[0], 0):
                out[e[0]], at[e[0]] = e, listing["at"]
    return out


def due(doc, sport_tabs, now):
    """The next match read -> (group key, event, tab or None), oldest read first and then the soonest match; None = all current."""
    ranked = []
    for e in events(doc, now).values():
        known = (doc.get("tabs") or {}).get(e[0])
        for t in (known if known is not None else sport_tabs[:1]) or ((None,) if not sport_tabs else ()):
            ranked.append((e[1], f"{e[0]}|{t or ''}", e, t))
    best = None
    for start, key, e, t in sorted(ranked, key=lambda x: (x[0], x[1]))[:GROUPS]:
        held = doc["groups"].get(key) or {}
        at = held.get("at", 0)
        if now - at < (DETAIL_S if held.get("rows") else QUIET_S):
            continue
        if best is None or at < best[0]:
            best = (at, key, e, t)
    return best[1:] if best else None


def put(doc, key, start, rows, now, keep=RUNGS):
    doc["groups"][key] = {"at": int(now), "start": start, "rows": rungs(rows, keep)}


def rows(doc):
    return [r for g in doc["groups"].values() for r in g.get("rows") or ()]


def save(path, doc, now):
    """Atomic. Expired prices and started matches leave; over the cap the far rungs of every match leave (fit), counted."""
    path.parent.mkdir(exist_ok=True, parents=True)
    current = set(events(doc, now))
    kept, left = {}, 0
    for key, g in sorted(doc["groups"].items(), key=lambda x: (x[1].get("start") or 0, x[0])):
        if not (g.get("start") or 0) > now or (not key.startswith("list|") and key.partition("|")[0] not in current):
            continue
        kept[key] = dict(g, rows=[r for r in g.get("rows") or () if r["expires"] > now])
    sizes = [len(json.dumps(r, separators=(",", ":"), allow_nan=False)) + 1 for g in kept.values() for r in g["rows"]]
    room = FILE_CAP - 64 * 1024 - 80 * len(kept)
    if sum(sizes) > room:
        stay = {id(r) for r in fit((r for g in kept.values() for r in g["rows"]), int(room / max(sizes)))}
        for key, g in kept.items():
            own = [r for r in g["rows"] if id(r) in stay]
            left += len(g["rows"]) - len(own)
            kept[key] = dict(g, rows=own)
    doc["groups"] = kept
    doc["tabs"] = {k: v for k, v in (doc.get("tabs") or {}).items() if k in current}
    temp = path.with_suffix(".tmp")
    temp.write_bytes(json.dumps(dict(doc, v=2, at=int(now)), separators=(",", ":"), allow_nan=False).encode())
    os.replace(temp, path)
    # one market read on the listing and again on the match page is one line
    return len({r["source_id"] for g in kept.values() for r in g["rows"]}), left


def clear(path):
    """A refusal withdraws every price of this book and league at once."""
    save(path, {"lists": {}, "groups": {}}, time.time())


def valid(doc, book, sport, now):
    """Rows of this book and league that pass the public price contract now (nothing else ever leaves this service). A market both
    the listing and a match page carried is one row: the newer read of it."""
    newest = {}
    for r in rows(doc):
        if isinstance(r, dict) and r.get("book") == book and r.get("sport") == sport:
            v = quotes._public(r, sport, now)
            if v and (v["source_id"] not in newest or v["seen"] > newest[v["source_id"]]["seen"]):
                newest[v["source_id"]] = v
    return iter(newest.values())
