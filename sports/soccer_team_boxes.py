"""Dated regulation team totals, kept outside the forecast and canonical stores.

The existing reader already fetches the ESPN final. Save only the two clubs,
their played player IDs and the opportunity denominators. No HTTP or backfill.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import time
from collections import Counter
from contextlib import closing
from decimal import Decimal, InvalidOperation

from forecast_feedback import opportunity as op

from . import expansion_board as boards
from . import expansion_footballdata as fd
from .expansion import COMPETITIONS
from .projection_candidates import opportunity_soccer as pitch

REGISTERED = "2026-12-15T05:20:20Z"
PROTOCOL = "a8597b267c821b922d4d30a5a50201181400e8f5dd337a666553d6ac8f20920a"
FILE = "soccer-team-boxes-1215.db"
CAP = 16 * 1024**2
TEAM, PLAYER = "soccer:team:espn:", "soccer:player:espn:"


def enabled(root):
    return (
        os.getenv("SCOUT_SOCCER_TEAM_TRIAL", "1") == "1"
        and op.on("soccer")
        and root.resolve() == boards.root("soccer").resolve()
    )


def valid_id(key, prefix):
    raw = str(key).removeprefix(prefix)
    return key == prefix + raw and raw.isascii() and raw.isdigit() and not raw.startswith("0")


def _id(raw, prefix):
    key = prefix + str(raw)
    if not valid_id(key, prefix):
        raise ValueError("invalid ESPN identity")
    return key


def _value(stats, name, *, share=False):
    found = [s for s in stats if s.get("name") == name]
    if len(found) != 1:
        return None
    try:
        s = found[0]
        value = Decimal(str(s["displayValue"]))
        if not value.is_finite() or ("value" in s and value != Decimal(str(s["value"]))):
            return None
        if share:
            return float(value) / 100 if 0 < value < 100 else None
        return int(value) if value >= 0 and value == value.to_integral_value() else None
    except (ValueError, InvalidOperation, KeyError):
        return None


def _shots(total, target):
    return all(op.number(n) and n >= 0 and float(n).is_integer() for n in (target, total)) and target <= total


def _metrics(s):
    total, shots = _value(s, "totalShots"), _value(s, "shotsOnTarget")
    passes, accurate = _value(s, "totalPasses"), _value(s, "accuratePasses")
    if not passes or (accurate is not None and accurate > passes):
        passes = None
    return {
        "passes": passes,
        "possession": _value(s, "possessionPct", share=True),
        "sot": shots if _shots(total, shots) else None,
        "shots": total if _shots(total, shots) else None,
    }


def final(summary, match):
    """No extra-time totals, opponent relabeling, or converting blank fields to zeros."""
    h = summary["header"]
    (g,) = h["competitions"]
    code, eid = match["competition"], match["event_id"]
    st = g["status"]
    typ = st["type"]
    start = op.ts(match["start"])
    if (
        COMPETITIONS.get(code, ("",))[0] != "soccer"
        or not pitch._espn_event(eid, code)
        or eid != f"soccer:espn:{code}:{h['id']}:{g['id']}"
        or h["league"]["slug"] != code
        or match["status"] != "final"
        or op.ts(g["date"]) != start
        or typ["completed"] is not True
        or typ.get("state") != "post"
        or typ["name"] not in {"STATUS_FULL_TIME", "STATUS_FINAL"}
        or st.get("period", 2 if typ["name"] == "STATUS_FULL_TIME" else None) != 2
        or match.get("period", 2) != 2
    ):
        raise ValueError("unverified regulation final")
    sides = {}
    for c in g["competitors"]:
        tid = _id(c["id"], TEAM)
        if (
            c["homeAway"] in sides
            or str(c.get("team", {}).get("id", c["id"])) != str(c["id"])
            or (c.get("linescores") is not None and len(c["linescores"]) != 2)
            or not str(c["score"]).isascii()
            or not str(c["score"]).isdigit()
            or int(c["score"]) != match["scores"][tid]
        ):
            raise ValueError("scoreboard mismatch")
        sides[c["homeAway"]] = tid
    clubs = set(sides.values())
    if (
        len(clubs) != 2
        or set(sides) != {"home", "away"}
        or len(match["participants"]) != 2
        or {p["id"] for p in match["participants"]} != clubs
    ):
        raise ValueError("club mismatch")
    metrics = {}
    for club in summary["boxscore"]["teams"]:
        key = _id(club["team"]["id"], TEAM)
        if key not in clubs or key in metrics:
            raise ValueError("ambiguous totals")
        metrics[key] = _metrics(club["statistics"])
    if set(metrics) != clubs:
        raise ValueError("missing totals")
    # The source rounds each percentage to one decimal place.
    shares = [m["possession"] for m in metrics.values()]
    if None in shares or abs(sum(shares) - 1) > 0.001000001:
        for m in metrics.values():
            m["possession"] = None
    players, seen = {}, set()
    for club in summary["rosters"]:
        key = _id(club["team"]["id"], TEAM)
        if key not in clubs or key in players:
            raise ValueError("unexpected squad")
        players[key] = []
        for item in club["roster"]:
            pid = _id(item["athlete"]["id"], PLAYER)
            if pid in seen:
                raise ValueError("duplicate athlete")
            seen.add(pid)
            apps = [x["value"] for x in item.get("stats", []) if x.get("name") == "appearances"]
            if len(apps) == 1 and op.number(apps[0]) and apps[0] == 1:
                players[key].append(pid)
        players[key].sort()
    if set(players) != clubs or not all(players.values()):
        raise ValueError("missing played identities")
    return {
        "event": eid,
        "competition": code,
        "start": start,
        "home": sides["home"],
        "away": sides["away"],
        "teams": metrics,
        "players": players,
        "source": "espn",
    }


def capture(root, summary, match, known, *, clock=time.time):
    if not enabled(root) or not root.is_dir():
        return
    now, stamp = clock(), op.ts(known)
    if not op.ts(REGISTERED) <= stamp <= now:
        return
    row = final(summary, match)
    body = op.encode(row)
    path = root / FILE
    if (
        not row["start"] < stamp
        or len(body) > 8192
        or path.is_symlink()
        or shutil.disk_usage(root).free < op.MIN_FREE
        or (path.exists() and path.stat().st_size >= CAP)
    ):
        return
    with closing(sqlite3.connect(path, timeout=0.03)) as con, con:
        con.execute(f"PRAGMA max_page_count={CAP // con.execute('PRAGMA page_size').fetchone()[0]}")
        con.execute("""CREATE TABLE IF NOT EXISTS boxes(
            id INTEGER PRIMARY KEY, event TEXT, home TEXT, away TEXT, start REAL,
            known REAL, saved REAL, body BLOB)""")
        con.execute("CREATE INDEX IF NOT EXISTS by_event ON boxes(event,id DESC)")
        for side in ("home", "away"):
            con.execute(f"CREATE INDEX IF NOT EXISTS by_{side} ON boxes({side},start DESC)")
        con.execute("BEGIN IMMEDIATE")
        old = con.execute(
            "SELECT known,body FROM boxes WHERE event=? ORDER BY id DESC LIMIT 1", (row["event"],)
        ).fetchone()
        if old and (stamp < old[0] or body == old[1]):
            return
        con.execute(
            "INSERT INTO boxes(event,home,away,start,known,saved,body) VALUES (?,?,?,?,?,?,?)",
            (row["event"], row["home"], row["away"], row["start"], stamp, clock(), body),
        )


def _read(path, sql, params):
    if not path.is_file() or path.is_symlink():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.03)) as con:
        con.row_factory = sqlite3.Row
        return con.execute(sql, params).fetchall()


def _football_data(row, catalog, cutoff):
    """Re-run the original exact join. An old retained event ID alone is insufficient."""
    game = catalog[row["event_id"]]
    clubs = {"home": row["home_team_id"], "away": row["away_team_id"]}
    checked, fetched = op.ts(game["summary_checked_at"]), op.ts(row["fetched_at"])
    start = op.ts(game["start"])
    if (
        fd.MAIN.get(row["file"]) != row["slug"]
        or game.get("summary_status", "final") != "final"
        or game.get("period", 2) != 2
        or game.get("source_status") not in ("STATUS_FULL_TIME", "STATUS_FINAL")
        or not start < min(checked, fetched) <= max(checked, fetched) <= cutoff
        or fd.join(row, [game]) != (row["event_id"], clubs)
    ):
        return None
    stats = json.loads(row["stats"])
    teams = {}
    for side, key in clubs.items():
        s = stats[side]
        if not _shots(s.get("shots"), s.get("shots_on_target")):
            return None
        # A tolerated time difference in the historical SOT join is not
        # proof of the exact kickoff for the new attempts comparison.
        teams[key] = {"sot": s["shots_on_target"],
                      "shots": s["shots"] if op.ts(row["start"]) == start else None}
    pids = [p["id"] for p in game.get("players", []) if not p.get("identity_source")]
    players = {
        key: sorted(
            p["id"] for p in game.get("players", []) if p.get("team_id") == key and not p.get("identity_source")
        )
        for key in clubs.values()
    }
    if len(pids) != len(set(pids)) or not all(players.values()):
        return None
    return {
        "event": row["event_id"],
        "competition": row["slug"],
        "start": start,
        "home": clubs["home"],
        "away": clubs["away"],
        "teams": teams,
        "players": players,
        "source": "football-data",
        "known": max(checked, fetched),
        "fetched": fetched,
    }


def histories(root, clubs, code, target, cutoff, catalog, *, saves):
    """Take the latest revision actually available per fixture, once across both sources."""
    floor = cutoff - 365 * 86400
    result = {}
    args = (*clubs, *clubs, floor, cutoff, cutoff)
    rows = _read(
        root / FILE,
        """SELECT b.* FROM boxes b WHERE (home IN (?,?) OR away IN (?,?))
          AND start>=? AND start<? AND id=(SELECT MAX(id) FROM boxes
          WHERE event=b.event AND saved<=?) ORDER BY start DESC LIMIT 256""",
        args,
    )
    for r in rows:
        d = json.loads(r["body"])
        if (
            d["event"] != target
            and pitch._espn_event(d["event"], code)
            and d["competition"] == code
            and (d["event"], d["home"], d["away"], d["start"]) == (r["event"], r["home"], r["away"], r["start"])
            and d["start"] < r["known"] <= r["saved"] <= cutoff
        ):
            result[d["event"]] = dict(d, known=r["saved"], observed=r["known"])
    if saves and code in fd.MAIN.values():
        rows = _read(
            root / "football-data" / "fd.db",
            """SELECT * FROM fixtures
            WHERE (home_team_id IN (?,?) OR away_team_id IN (?,?)) AND slug=? AND event_id IS NOT NULL
            ORDER BY start DESC LIMIT 256""",
            (*clubs, *clubs, code),
        )
        counts = Counter(r["event_id"] for r in rows)
        for r in rows:
            eid = r["event_id"]
            if eid == target or counts[eid] != 1 or not pitch._espn_event(eid, code):
                continue
            if eid in result and all(v["sot"] is not None for v in result[eid]["teams"].values()):
                continue
            try:
                d = _football_data(r, catalog, cutoff)
                if d and d["start"] >= floor:
                    result[eid] = d
            except (KeyError, ValueError, TypeError, AttributeError):
                continue
    return result
