"""Bounded paired map export on a single read-only snapshot for a local impact comparison."""

from __future__ import annotations

import hashlib
import json
import time
from collections import defaultdict
from datetime import UTC, datetime, timedelta

import perf_live as live
from scripts.cs2_n0_preview import _read_only, _require


# Return grouping keys along with each existing row. The exact live completeness
# clauses still apply per player or opponent in both arms.
def _batch_sql():
    player = live._PLAYER_SQL_N0
    opponent = live._OPP_SQL
    for source, old in (
        (player, "SELECT mo.date, ps.k"),
        (opponent, "SELECT mo.date, SUM(ps.k)"),
        (opponent, "WHERE t.teamid = %(tid)s"),
        (opponent, "GROUP BY mo.date, t.matchid"),
    ):
        _require(source.count(old) == 1, "production inputs changed")
    player = player.replace("SELECT mo.date, ps.k", "SELECT ps.playerid, ps.mapid, mo.date, ps.k")
    opponent = (
        opponent.replace("SELECT mo.date, SUM(ps.k)", "SELECT t.teamid, t.mapid, mo.date, SUM(ps.k)")
        .replace("WHERE t.teamid = %(tid)s", "WHERE t.teamid = ANY(%(ids)s)")
        .replace("GROUP BY mo.date, t.matchid", "GROUP BY t.teamid, mo.date, t.matchid")
    )
    return player + "\nLIMIT 80001", opponent + "\nLIMIT 40001"


def _time(value):
    d = datetime.fromisoformat(value)
    _require(d.tzinfo is not None, "missing UTC offset")
    return d.timestamp()


def _batch(board, at):
    data = board.get("board", board)
    records = data["records"]
    _require(0 < len(records) <= 1200, "unbounded or missing board")
    selected = []
    for r in records:
        e, p, o, m = r["event"], r["player"], r["offer"], r["market"]
        if (
            r.get("sport") != "cs2"
            or m.get("stat") not in ("hs", "kills")
            or m.get("period") not in ("map1", "maps12", "maps123")
            or e.get("status") != "scheduled"
            or not e["id"].startswith("hltv:")
            or not e["id"][5:].isascii()
            or not e["id"][5:].isdigit()
            or type(p.get("id")) is not int
            or p["id"] <= 0
            or len(e["teams"]) != 2
            or p["team"] == p["opponent"]
            or set(e["teams"]) != {p["team"], p["opponent"]}
            or not _time(o["seen_at"]) <= at < min(_time(e["start_utc"]), _time(e["lock_utc"]))
        ):
            continue
        selected.append(r)
    _require(selected, "no prospective board rows")
    return selected


def _fingerprint(rows):
    return hashlib.sha256(
        json.dumps(rows, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def _inputs(query, report, old, merged, records, at):
    ids = sorted({r["player"]["id"] for r in records})
    names = sorted({x for r in records for x in r["event"]["teams"]})
    _require(len(ids) <= 160 and len(names) <= 64, "board exceeds batch limits")
    days = [datetime.fromtimestamp(_time(r["event"]["start_utc"]), UTC).date() for r in records]
    _require((max(days) - min(days)).days <= 7, "split widely spaced fixtures")
    since = (min(days) - timedelta(days=420)).isoformat()
    players = {
        k: name
        for k, name in query("SELECT playerid,name FROM players WHERE playerid=ANY(%s) LIMIT 161", (ids,), 160)
    }
    teams = defaultdict(list)
    for tid, name in query("SELECT teamid,name FROM teams WHERE name=ANY(%s) LIMIT 129", (names,), 128):
        teams[name].append(tid)
    clubs = {name: hits[0] for name, hits in teams.items() if len(hits) == 1}
    player_sql, opponent_sql = _batch_sql()
    pm = query(player_sql, {"ids": ids, "since": since}, 80000)
    om = query(opponent_sql, {"ids": list(clubs.values()), "since": since}, 40000)
    before = old["pre"] | old["late_in"]
    after = merged["pre"] | merged["late_in"]
    _require(before < after, "no strict superset")

    def rows(raw):
        seen = set()
        out = []
        for who, mapid, d, *values, mid in raw:
            if mid not in after or d >= max(days):
                continue
            k = (who, mid, mapid)
            _require(k not in seen, "ambiguous map row")
            seen.add(k)
            out.append([who, mid, mapid, d.isoformat(), *values, mid in before])
        return sorted(out)

    result = {
        "receipt": report,
        "at": at,
        "board_hash": _fingerprint(records),
        "player_names": players,
        "clubs": clubs,
        "before_ids_sha256": _fingerprint([sorted(old["pre"]), sorted(old["late_in"])]),
        "after_ids_sha256": _fingerprint([sorted(merged["pre"]), sorted(merged["late_in"])]),
        "additions": sorted(after - before),
        "player_rows": rows(pm),
        "opponent_rows": rows(om),
    }
    result["sha256"] = _fingerprint(result)
    return result


def capture(connection, status, board, *, clock=time.monotonic, utc=time.time):
    """Caller supplies a dedicated idle autocommit connection and saved owner receipt."""
    at = utc()
    records = _batch(board, at)

    def visitor(query, report, old, merged):
        result = _inputs(query, report, old, merged, records, at)
        _require(utc() < min(_time(r["event"]["lock_utc"]) for r in records), "fixture locked during snapshot")
        return result

    return _read_only(connection, status, clock=clock, visitor=visitor)
