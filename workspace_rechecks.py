"""Bounded receipt rechecks after the regular watch window.

CS2 keeps the exact pick id on each immutable receipt. Other sports need the
original sport reader's complete reference, which is lost if a watch is just
deleted. Keep only that per-key context and the last applied mark. A missing
reference is never reconstructed from a display name or a similar line.
"""

from __future__ import annotations

import hashlib
import json
import math

SCHEMA = """
CREATE TABLE IF NOT EXISTS past_leg_refs(
    sport TEXT NOT NULL, settle_key TEXT NOT NULL, ref TEXT NOT NULL, start_utc TEXT,
    last_tracked TEXT NOT NULL, proof TEXT NOT NULL, mark TEXT,
    PRIMARY KEY(sport, settle_key)
) WITHOUT ROWID;
"""


def cursors(con):
    """Resume each bounded sweep after a restart. Damaged progress can safely restart."""
    row = con.execute("SELECT v FROM meta WHERE k='past_receipt_scan'").fetchone()
    try:
        data = json.loads(row[0]) if row else {}
    except (ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def page(con, sport, progress, limit):
    # A fixed upper bound lets us wrap even when new receipts arrive every pass.
    prior = progress.get(sport)
    kind = int if sport == "cs2" else str
    if isinstance(prior, list) and len(prior) == 2 and all(type(x) is kind for x in prior):
        after, ceiling = prior
    elif sport == "cs2":
        after, ceiling = 0, con.execute("SELECT MAX(pick_id) FROM receipts").fetchone()[0]
    else:
        after, ceiling = (
            "",
            con.execute("SELECT MAX(settle_key) FROM past_leg_refs WHERE sport=?", (sport,)).fetchone()[0],
        )
    if ceiling is None or limit <= 0:
        return []
    if sport == "cs2":
        ready, last = pick_page(con, after, ceiling, limit)
    else:
        ready, last = leg_page(con, sport, after, ceiling, limit)
    if last and last < ceiling:
        progress[sport] = [last, ceiling]
    else:
        progress.pop(sport, None)
    return ready


def pick_page(con, after, ceiling, limit):
    # Bound the index walk itself, even if every pick still has a regular watch.
    # One exact pick updates all its receipts. Resume past the entire last key.
    rows = con.execute(
        "SELECT r.pick_id, w.pick_id AS watched FROM receipts r "
        "LEFT JOIN pick_watch w ON w.pick_id = r.pick_id "
        "WHERE r.pick_id > ? AND r.pick_id <= ? ORDER BY r.pick_id LIMIT ?",
        (after, ceiling, limit),
    ).fetchall()
    old = {}
    for pid, watched in rows:
        if watched is None and pid not in old:
            # Re-tracking the same pick invalidates the in-memory mark even if
            # the new watch expires during an outage.
            last = con.execute("SELECT MAX(rowid) FROM receipts WHERE pick_id = ?", (pid,)).fetchone()[0]
            old[pid] = {"pick_id": pid, "receipt_rowid": last}
    return list(old.values()), rows[-1][0] if len(rows) == limit else 0


def same_pick(receipt, pick):
    return (
        receipt["sport"] == "cs2"
        and receipt["pick_id"] == pick["id"]
        and receipt["platform"] == (pick["book"] or "underdog")
        and receipt["line"] == pick["line"]
        and receipt["side"] in ("over", "under")
        and receipt["match_slug"] == pick["match_slug"]
        and receipt["prop"] == pick["prop"]
        and receipt["scope"] == (pick["scope"] or "12")
        and receipt["nick"].casefold() == str(pick["player"] or "").casefold()
    )


def _proof(w):
    saved = [w[name] for name in ("sport", "settle_key", "ref", "start_utc", "last_tracked")]
    return hashlib.sha256(json.dumps(saved, separators=(",", ":")).encode()).hexdigest()


def retain(con, open_cut, done_cut, limit):
    """Copy then retire in the writer's existing transaction. No reader success required."""
    rows = con.execute(
        "SELECT sport, settle_key, ref, start_utc, last_tracked, mark FROM leg_watch "
        "WHERE last_tracked < ? OR (active = 0 AND last_tracked < ?) LIMIT ?",
        (open_cut, done_cut, limit),
    ).fetchall()
    if not rows:
        return
    con.executemany(
        "INSERT OR REPLACE INTO past_leg_refs(sport,settle_key,ref,start_utc,last_tracked,mark,proof) "
        "VALUES(?,?,?,?,?,?,?)",
        [(*tuple(w), _proof(w)) for w in rows],
    )
    con.executemany("DELETE FROM leg_watch WHERE settle_key = ?", [(w["settle_key"],) for w in rows])


def same_leg(receipt, watch):
    """Bind an archived source reference to the immutable receipt before asking and before applying."""
    ref, key, sport = watch["ref"], watch["settle_key"], watch["sport"]
    if not isinstance(ref, dict) or receipt["sport"] != sport or receipt["settle_key"] != key:
        return False
    side = ref.get("side")
    if side not in ("over", "under") or side != receipt["side"]:
        return False
    if ref.get("kind") == "box":                            # et-1 (every_track): a box score value, bound by the source's own ids
        import every_track
        return every_track.same_box(receipt, watch)
    if sport == "lol":
        unit = ref.get("unit")
        if not isinstance(unit, str) or key != f"lol|{unit}|{side}":
            return False
        platform, _, market = unit.partition("|")
        name, _, line = market.rpartition("|")
        try:
            return bool(name) and platform == receipt["platform"] and float(line) == receipt["line"]
        except ValueError:
            return False
    platform, line = ref.get("platform"), ref.get("line")
    if ref.get("book") and sport in ("nba", "nfl"):         # bl-1222 (book_track): a book's pick, settled from a pick'em offer of the same prop
        return (
            ref["book"] == receipt["platform"]
            and platform in ("prizepicks", "underdog")
            and bool(ref.get("offer_id"))
            and ref.get("league") == sport
            and line == receipt["line"]
            and key == f"{sport}|{ref['book']}|{platform}:{ref['offer_id']}|{side}|{line}"
        )
    if (
        platform != receipt["platform"]
        or type(line) not in (int, float)
        or line != receipt["line"]
        or not math.isfinite(line)
    ):
        return False
    if sport in ("nba", "nfl"):
        offer = ref.get("offer_id")
        rid = "s-" + hashlib.sha256(f"{platform}|{offer}".encode()).hexdigest()[:24]
        return (
            bool(offer)
            and ref.get("league") == sport
            and receipt["row_id"] == rid
            and key == f"{sport}|{platform}|{offer}|{side}|{line}"
        )
    fid = ref.get("forecast_id")
    if not fid or ref.get("sport") != sport or str(fid) != str(receipt["forecast_id"]):
        return False
    if sport == "dota":
        return (
            all(ref.get(k) for k in ("series_id", "dltv_player_id", "stat", "scope"))
            and key == f"dota|{fid}|{platform}|{side}|{line}"
        )
    # Use the same opaque ids as receipt_fields. A provider id is not a row id.
    offer = ref.get("offer_id")
    if sport in ("soccer", "tennis"):
        rid = "e-" + hashlib.sha256(str(offer).encode()).hexdigest()[:24]
    else:
        rid = "n-" + hashlib.sha256(f"{sport}|{platform}|{offer}".encode()).hexdigest()[:24]
    return bool(offer) and rid == receipt["row_id"] and key == f"{sport}|{fid}|{side}|{line}"


def _verified(row):
    w = dict(row)
    if _proof(w) != w["proof"]:
        return None
    try:
        w["ref"] = json.loads(w["ref"])
    except (TypeError, ValueError):
        return None
    return w


def revive(con, r):
    """A second tracking of a retired key keeps the first reference, as for a live key."""
    key = (r["sport"], r["settle_key"])
    row = con.execute("SELECT * FROM past_leg_refs WHERE sport=? AND settle_key=?", key).fetchone()
    if row is None:
        return
    w = _verified(row)
    if w and same_leg(r, w):
        con.execute(
            "INSERT OR IGNORE INTO leg_watch(settle_key,sport,ref,start_utc,last_tracked) "
            "VALUES(?,?,?,?,?)",
            (row["settle_key"], row["sport"], row["ref"], row["start_utc"], r["tracked_at"]),
        )
    con.execute("DELETE FROM past_leg_refs WHERE sport=? AND settle_key=?", key)


def leg_page(con, sport, after, ceiling, limit):
    rows = con.execute(
        "SELECT * FROM past_leg_refs WHERE sport=? AND settle_key>? AND settle_key<=? ORDER BY settle_key LIMIT ?",
        (sport, after, ceiling, limit),
    ).fetchall()
    ready = []
    for row in rows:
        w = _verified(row)
        if not w:
            continue
        receipt = con.execute(
            "SELECT sport,settle_key,platform,side,line,forecast_id,row_id FROM receipts "
            "WHERE settle_key = ? LIMIT 1",
            (w["settle_key"],),
        ).fetchone()
        if receipt and same_leg(receipt, w):
            ready.append(w)
    return ready, rows[-1]["settle_key"] if len(rows) == limit else ""
