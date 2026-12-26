"""Explain a verified history-p1 fantasy series on that player's card only.

Component counts come from the same final or reconciled plays as each
published score. They cannot create a result, projection, grade or eligibility.
Official scoring tables and supported scopes are in docs/period-inventory.md.
"""

from datetime import datetime, timezone
import hashlib
import json
import math
import time

from . import VERSION, _instant, offer_stats, weighted

FORMAT = "fantasy-parts-1"
MAX_BYTES = 640_000
MAX_ROWS = 800
AGE = 2400

# Integer hundredths per raw unit. The component order is also the vector
# order in the optional, price-free extension. No bonuses on these contracts.
NBA = (
    ("points", "Points", 100), ("rebounds", "Rebounds", 120), ("assists", "Assists", 150),
    ("steals", "Steals", 300), ("blocks", "Blocks", 300), ("turnovers", "Turnovers", -100),
)
POSITIONS = frozenset(("G", "F", "C", "G-F", "F-G", "F-C", "C-F", "PG", "SG", "SF", "PF"))
KICKING = (
    ("fg_0_39", "Field goals 0–39 yd", 300), ("fg_40_49", "Field goals 40–49 yd", 400),
    ("fg_50_plus", "Field goals 50+ yd", 500), ("extra_points", "Extra points made", 100),
    ("missed_fg", "Missed field goals", -100), ("missed_pat", "Missed extra points", -100),
)


def _offense(pp):
    return (
        ("pass_yds", "Passing yards", 4), ("pass_td", "Passing TDs", 400),
        ("pass_int", "Interceptions thrown", -100), ("rush_yds", "Rushing yards", 10),
        ("rush_td", "Rushing TDs", 600), ("rec", "Receptions", 100 if pp else 50),
        ("rec_yds", "Receiving yards", 10), ("rec_td", "Receiving TDs", 600),
        ("fumbles_lost", "Lost fumbles", -100 if pp else -200),
        ("two_pt", "Two-point conversions", 200), ("recovery_td", "Offensive fumble TDs", 600),
    ) + ((("return_td", "Kick, punt or field goal return TDs", 600),) if pp else ())


PP_OFFENSE, UD_OFFENSE = _offense(True), _offense(False)


def terms(lg, app, stat, scope, label, role):
    if stat not in offer_stats.FANTASY or not offer_stats.contract(lg, app, stat, scope, label, role):
        return
    if lg == "nba":
        return NBA if role in POSITIONS else None
    if role == "K":
        return KICKING
    return PP_OFFENSE if app == "prizepicks" else UD_OFFENSE


def _dump(data):
    return json.dumps(data, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def _seal(key, row, app, at, entry, parts, rule):
    lock = row[15] if len(row) == 16 else row[1]
    raw = _dump([FORMAT, key, lock, app, at, entry, parts, rule])
    return hashlib.sha256(raw).hexdigest()[:24]


def _valid(values, parts, rule, at, target=None):
    """Latest first and known pregame. Exact cents, including negative plays."""
    if not rule or not isinstance(parts, list) or not 0 < len(parts) == len(values) <= 20:
        return False
    seen = {target}
    previous = at
    for (day, _, score), game in zip(values, parts):
        if not isinstance(game, list) or len(game) != 3 + len(rule):
            return False
        eid, start, known, *raw = game
        if (not isinstance(eid, str) or not eid.isascii() or not eid.isdigit() or len(eid) > 15 or eid in seen
                or type(start) is not int or type(known) is not int or not 0 < start < previous
                or not start < known <= at or datetime.fromtimestamp(start, timezone.utc).date().isoformat() != day
                or type(score) not in (float, int) or not math.isfinite(score)):
            return False
        seen.add(eid)
        previous = start
        cents = 0
        for count, (stat, _, rate) in zip(raw, rule):
            if type(count) is not int or not (-1000 if stat.endswith("_yds") else 0) <= count <= 1000:
                return False
            cents += count * rate
        if cents / 100 != score:
            return False
    return True


def extension(lg, sources, series, raw, at, deadline, room):
    """Only current app rows. Existing caches and game series stay byte-compatible."""
    pieces, left = [], min(MAX_BYTES, room) - 25
    seen = set()
    for app, rows in sources.items():
        for row in rows:
            if row[8] not in offer_stats.FANTASY or not offer_stats.accepts(lg, row, app):
                continue
            if time.monotonic() >= deadline or len(pieces) >= MAX_ROWS or left < 100:
                break
            key = offer_stats.binding(lg, row)
            entry = series.get(key)
            if not entry or key in seen:
                continue
            try:
                rule = terms(lg, app, row[8], row[10], row[9], row[7])
                parts = raw.get((entry[0], row[10], row[8]))
                if not _valid(entry[1], parts, rule, at):
                    continue
                stamp = _seal(key, row, app, at, entry, parts, rule)
                block = _dump(key) + b":" + _dump([stamp, parts])
            except (KeyError, IndexError, TypeError, ValueError, OSError, OverflowError):
                continue
            if len(block) + 1 <= left:
                pieces.append(block)
                seen.add(key)
                left -= len(block) + 1
    return b',"fantasy_parts":{' + b",".join(pieces) + b"}}" if pieces else b""


def _target(lg, row, record, now, team):
    event = record["event"]
    eid = event["id"]
    if event.get("id_kind") == "canonical":
        prefix = lg + ":espn:"
        if not eid.startswith(prefix) or not eid[len(prefix):].isascii() or not eid[len(prefix):].isdigit():
            return False
    elif event.get("id_kind") != "provider" or not eid.startswith(lg + ":fixture:"):
        return False
    start = _instant(event["start_utc"])
    lock = _instant(event.get("lock_utc") or event["start_utc"])
    bound = row[15] if len(row) == 16 else row[1]
    clubs = {team(lg, name) for name in event["teams"]}
    return (record["sport"] == lg and event["status"] == "scheduled" and start and lock
            and start.timestamp() == row[1] and now < lock.timestamp() <= bound
            and len(event["teams"]) == 2 and len(clubs) == 2
            and clubs == {record["player"]["team"], record["player"]["opponent"]})


def capture(lg, app, row, proof, record, blobs, now, team):
    """Retain a compact, card-specific proof. A damaged optional block costs no history."""
    try:
        bag = proof.get("fantasy_parts")
        if not isinstance(bag, dict) or len(bag) > MAX_ROWS or not offer_stats.accepts(lg, row, app):
            return
        key = offer_stats.binding(lg, row)
        if key not in bag:
            return
        at, entry = proof["at"], proof["series"][key]
        rule = terms(lg, app, row[8], row[10], row[9], row[7])
        stamp, parts = bag[key]
        if (not rule or not 0 <= now - at < AGE or not str(entry[0]).isascii() or not str(entry[0]).isdigit() or
                record["player"]["id"] != f"{lg}:player:espn:{entry[0]}" or
                not _target(lg, row, record, now, team) or record["player"]["role"] != row[7] or
                record["market"]["period"] != row[10] or record["market"]["stat"] != row[8] or
                record["market"]["stat_label"] != row[9] or
                record["offer"]["platform"] != app or not isinstance(parts, list) or
                not 0 < len(parts) == len(entry[1]) <= 20 or
                stamp != _seal(key, row, app, at, entry, parts, rule)):
            return
        data = _dump(parts)
        if len(data) <= 4096:
            return at, hashlib.sha256(blobs[0] + blobs[1] + data).digest()[:12], data
    except (AttributeError, KeyError, TypeError, ValueError, IndexError, OverflowError, OSError):
        return


def explain(doc, blobs, packed, now):
    """Check the exact games and reuse P1 weights. Never fit a substitute estimate."""
    try:
        at, seal, data = packed
        if not 0 <= now - at < AGE or seal != hashlib.sha256(blobs[0] + blobs[1] + data).digest()[:12]:
            return
        record, history = doc["record"], doc["history"]
        lg, app = record["sport"], record["offer"]["platform"]
        m, player, event = record["market"], record["player"], record["event"]
        scope, role = m["period"], player["role"]
        rule = terms(lg, app, m["stat"], scope, m["stat_label"], role)
        parts = json.loads(data)
        games = history["series"]
        scores = [[g["date"], g["opponent"], g["value"]] for g in games]
        target = event["id"].removeprefix(lg + ":espn:")
        if history["scope"] != scope or not _valid(scores, parts, rule, at, target):
            return
        source = ("ESPN final box scores" if lg == "nba" and scope == "full_game"
                  else "ESPN plays matched to final box scores")
        columns = [dict(stat=k, label=name, weight=rate/100) for k, name, rate in rule]
        detail = dict(book=app, sport=lg, stat=m["stat"], scope=scope, role=role, source=source,
                      player_id=player["id"], event_id=event["id"], n=len(parts), components=columns)
        if len(parts) >= 3:
            point = record.get("point_estimate") or {}
            if (point.get("model") != VERSION or point.get("n") != len(parts)
                    or point.get("through") != games[0]["date"]
                    or point.get("projection") != round(weighted([g["value"] for g in games]), 2)):
                return
            detail.update(model=VERSION, projection=point["projection"])
            for i, column in enumerate(columns, 3):
                mean = weighted([p[i] for p in parts])
                column.update(mean=round(mean, 6), points=round(mean * column["weight"], 6))
        history["fantasy"] = detail
        for g, values in zip(games, parts):
            g.update(event_id=lg + ":espn:" + values[0], parts=values[3:])
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, OSError, OverflowError):
        return
