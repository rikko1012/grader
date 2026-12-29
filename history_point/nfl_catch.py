"""Verified NFL catch logs for a member opening the exact current period.

This optional packet never populates the series used to grade the board.
"""
from collections import Counter
from datetime import datetime, timezone
import os

from . import nfl_ladder_periods as wire, offer_stats

FIELD = "nfl_catch_games"
LIMIT = 24
INVALID = (TypeError, AttributeError, ArithmeticError, KeyError, OSError, IndexError, ValueError)


def enabled():
    return os.getenv("SPORTS_NFL_CATCH_LOGS_1229", "1") == "1"


def accepts(book, r):
    return (book in ("prizepicks", "underdog") and isinstance(r, list) and len(r) in (15, 16)
            and type(r[14]) is int and not r[14] and type(r[1]) is int
            and all(isinstance(v, str) and 0 < len(v) <= 160 for v in [r[0], *r[2:8]])
            and r[5] != r[6] and r[10] in ("q1", "first_half")
            and (r[7:10] in (["QB", "pass_yds", "Pass Yards"], ["QB", "pass_td", "Pass TDs"])
                 or book == "underdog" and r[7:11] == ["TE", "rush_rec_td", "Rush + Rec TDs", "first_half"]))


def key(book, row):
    # No line, price or side is carried. The current line recomputes its tally.
    return wire._stamp([FIELD, book, *row[:11]])


def candidates(book, rows):
    bad = wire.conflicts(rows)
    if bad is None:
        return
    counts = Counter(r[0] for r in rows)
    for r in rows:
        if accepts(book, r) and counts[r[0]] == 1 and wire.unique(r, bad):
            yield r


def _checked(row, book, packet, proof, event, now, team, timestamp):
    at, k = proof["at"], key(book, row)
    receipt, pid, games = packet[k]
    club, opponent = (team("nfl", t) for t in row[5:7])
    eid = event["id"].removeprefix("nfl:espn:")
    if (offer_stats.binding("nfl", row) in proof["series"]
            or not wire._id(pid) or pid.startswith("0") or not wire._id(eid) or eid.startswith("0")
            or event["id"] != "nfl:espn:" + eid or event["id_kind"] != "canonical"
            or event["status"] != "scheduled" or timestamp(event["start_utc"]) != row[1]
            or not now < timestamp(event["lock_utc"]) <= row[1]
            or len(event["teams"]) != 2 or club == opponent
            or {team("nfl", t) for t in event["teams"]} != {club, opponent}
            or not isinstance(games, list) or not 1 <= len(games) <= wire.GAMES
            or receipt != wire._stamp([k, at, pid, games])):
        return
    log, seen, previous = [], {eid}, at
    for game, start, known, own, opp, value in games:
        if (not wire._id(game) or game.startswith("0") or game in seen or type(start) is not int or type(known) is not int
                or not at - 550 * 86400 <= start < previous or not start < known <= at
                or club != own or club == opp or not isinstance(opp, str) or not 2 <= len(opp) <= 4
                or not opp.isascii() or not opp.isupper() or not opp.isalpha()
                or type(value) is not int or not (-200 <= value <= 1000 if row[8] == "pass_yds" else 0 <= value <= 12)):
            return
        day = datetime.fromtimestamp(start, timezone.utc).date().isoformat()
        if log and day >= log[-1][0]:
            return
        log.append([day, opp, value])
        seen.add(game)
        previous = start
    match = (event["id"], event["start_utc"], "nfl:" + book + ":" + row[3], row[4], club, opponent, *row[7:11])
    return match, log


def bind(sources, proof, events, now, team, timestamp, freshness):
    """Private index only for the matched provider offer. Reject reused identities."""
    from . import ladders
    try:
        packet = proof.get(FIELD)
        if (not enabled() or not isinstance(packet, dict) or not 0 < len(packet) <= LIMIT
                or proof["league"] != "nfl" or proof["v"] != 1 or type(proof["at"]) is not int
                or not 0 <= now - proof["at"] < wire.AGE):
            return {}
        found = {}
        books = Counter(s["book"] for s in sources)
        for source in sources:
            book = source["book"]
            if (books[book] != 1 or source["league"] != "nfl" or source["v"] != 1
                    or type(source["at"]) not in (int, float) or not isinstance(source["rows"], list)
                    or not 0 <= now - source["at"] < freshness or len(source["rows"]) > 6000):
                continue
            rows = source["rows"]
            if book == "prizepicks":
                rows = rows + list(ladders.additional(source, now))
            for r in candidates(book, rows):
                if key(book, r) not in packet:
                    continue
                target = events.get((r[1], tuple(sorted(team("nfl", t) for t in r[5:7]))))
                if target and (item := _checked(r, book, packet, proof, target, now, team, timestamp)):
                    # A cached board can retain the underlying quote for longer.
                    starts = max(source["at"], proof["at"])
                    ends = min(source["at"] + freshness, proof["at"] + wire.AGE, timestamp(target["lock_utc"]),
                               r[15] if len(r) == 16 else r[1])
                    if starts <= now < ends:
                        found[book, r[0]] = (starts, ends, *item)
        return found
    except INVALID:
        return {}


def detail(index, book, source, r, now):
    try:
        if not index or not enabled() or (book, source) not in index:
            return
        starts, ends, match, games = index[book, source]
        e, p, m = r["event"], r["player"], r["market"]
        if (starts <= now < min(ends, r["inventory_until"]) and e["status"] == "scheduled"
                and r["sport"] == "nfl" and r["inventory_only"] and r["research_only"] and not r["slip_ok"]
                and r["offer"]["platform"] == book and not r["history"]["l10"] and not r.get("point_estimate")
                and match == (e["id"], e["start_utc"], p["id"], p["name"], p["team"], p["opponent"],
                              p["role"], m["stat"], m["stat_label"], m["period"])):
            return games
    except INVALID:
        pass
