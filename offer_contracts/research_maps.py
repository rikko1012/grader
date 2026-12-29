"""Compact optional map labels shared between Sports and the member research reader."""
import re
import time
from datetime import datetime


MAX_OFFERS = 96
MAX_BYTES = 192 * 1024
_SOURCE = {"valorant": "valorant:vlr:", "cod": "cod:breakingpoint:"}


def _label(value):
    return (isinstance(value, str) and len(value) <= 36 and value.casefold() not in ("unknown", "tbd", "n/a", "none")
            and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9 ./'_-]*", value))


def _mode(value):
    return isinstance(value, str) and len(value) <= 36 and _label(value.replace("&", " "))


def _segments(values, n, total):
    return (isinstance(values, list) and len(values) == n and type(total) in (int, float)
            and all(type(v) in (int, float) and 0 <= v <= 1e6 for v in values)
            and abs(sum(values) - total) < .0051)


def _rounds(value):
    if type(value) in (float, int) and 0 < value <= 200 and int(value) == value:
        return int(value)
    return None


def _positions(period):
    if re.fullmatch(r"map[1-9]", period):
        return [int(period[-1])]
    if re.fullmatch(r"maps[1-7]_[1-7]", period):
        a, b = int(period[4]), int(period[-1])
        if b > a:
            return list(range(a, b+1))
    return []


def _key(row):
    offer = row["offer"]
    proof = row["identity"] if "forecast" in row else row["research_log"]
    return [offer["revision"], proof["player_id"], proof["event_id"], offer["stat"], offer["scope"]]


def _past(sport, games, positions, current, now):
    out = {}
    for game in games[:20]:
        eid = game["event_id"]
        if eid in out or eid == current:
            return {}
        if not re.fullmatch(_SOURCE[sport] + r"[1-9]\d{0,17}", eid) or game.get("positions") != positions:
            continue
        start = datetime.fromisoformat(game["start"].replace("Z", "+00:00"))
        known = datetime.fromisoformat(game["known_at"].replace("Z", "+00:00"))
        contexts = game["context"]["map_contexts"]
        if (not start < known <= now or len(contexts) != len(positions)
                or any(c.get("completed") is not True or type(c.get("map_position")) is not int
                       or c["map_position"] != n or not _label(c.get("map_name"))
                       or not re.fullmatch(r"[1-9]\d{0,17}", str(c.get("map_id"))) for n, c in zip(positions, contexts))):
            continue
        agents = []
        if sport == "valorant":
            if len({str(c["map_id"]) for c in contexts}) != len(contexts):
                continue
            if all(isinstance(c.get("agents"), list) and len(c["agents"]) == 1
                   and _label(c["agents"][0]) for c in contexts):
                agents = [c["agents"][0] for c in contexts]
        out[eid] = [game["start"], game["value"], [c["map_name"] for c in contexts], agents]
        stats = game.get("map_stats")
        if (isinstance(stats, list) and len(stats) == len(positions)
                and all(isinstance(m, (tuple, list)) and len(m) == 2 for m in stats)
                and _segments([m[0] for m in stats], len(positions), game["value"])):
            more = {"v": [m[0] for m in stats]}
            rounds = [_rounds(m[1]) for m in stats]
            if any(rounds):
                more["r"] = rounds
            if sport == "cod" and all(_mode(c.get("mode")) for c in contexts):
                more["m"] = [c["mode"] for c in contexts]
            out[eid].append(more)
    return out


def collect(sport, source, now, deadline):
    """Reuse only already resolved research.card results, excluding swaps, alternate identities and combos."""
    out = {}
    for rid, (key, games) in source.items():
        if time.monotonic() >= deadline or len(out) >= MAX_OFFERS:
            break
        try:
            revision, pid, eid, _, scope = key
            pos = _positions(scope)
            if not revision or not pos or not all(re.fullmatch(_SOURCE[sport] + r"[1-9]\d{0,17}", v) for v in (pid, eid)):
                continue
            data = _past(sport, games, pos, eid, now)
            if data:
                out[rid] = [key, data]
        except (KeyError, TypeError, AttributeError, ValueError, OverflowError):
            continue
    return out


def attach(doc, data, limit, encode, *, field="research_maps", measure=None):
    """The supplement consumes spare bytes only, after every offer, forecast and regular history."""
    if field not in ("research_maps", "research_boxes"):
        return
    if not isinstance(data, dict) or not data or len(data) > MAX_OFFERS:
        return
    used = measure(doc) if measure is not None else len(encode(doc))  # member._canon always emits ASCII
    left = min(MAX_BYTES, limit - used - 128)
    keep = {}
    for row in doc["rows"]:
        if left < 128:
            break
        try:
            rid = row["row_id"]
            if rid not in data or data[rid][0] != _key(row):
                continue
            size = len(encode({rid: data[rid]}))
            if size <= left:
                keep[rid] = data[rid]
                left -= size
        except (TypeError, KeyError, IndexError, ValueError):
            continue
    if keep:
        doc[field] = keep


def _add_segments(sport, row, pos, more):
    parts = more.get("v")
    if not _segments(parts, len(pos), row["value"]):
        return
    details = row.get("map_details")
    if (details or "values" in row) and row.get("values") != parts:
        return
    if not details:
        details = [dict(n=n, name=name) for n, name in zip(pos, row["maps"])]
        row.update(values=list(parts), map_details=details)
    modes = more.get("m")
    snd = []
    if (sport == "cod" and isinstance(modes, list) and len(modes) == len(pos) and all(map(_mode, modes))
            and all(not d.get("mode") or d["mode"] == mode for d, mode in zip(details, modes))):
        row["modes"] = list(modes)
        if len(set(modes)) == 1:
            row["mode"] = modes[0]
        for d, mode in zip(details, modes):
            d["mode"] = mode
        # Breaking Point records round scores only for Search & Destroy.
        # Hardpoint and other respawn modes use minutes, even in a mixed series.
        snd = [i for i, mode in enumerate(modes) if mode == "Search & Destroy"]
    rounds = more.get("r")
    if isinstance(rounds, list) and len(rounds) == len(pos):
        counts = [_rounds(r) if sport == "valorant" or i in snd else None for i, r in enumerate(rounds)]
        if any(d.get("rounds") is not None and d["rounds"] != n for d, n in zip(details, counts)):
            return
        for d, n in zip(details, counts):
            if n:
                d["rounds"] = n
        # The flags describe individual maps in the selected scope, never a sum.
        # A missing relevant score is unknown, not a negative observation.
        if sport == "valorant" and counts and all(counts):
            row.update(rounds=sum(counts), high_round=max(counts) >= 24,
                       overtime=max(counts) > 24, blowout=min(counts) <= 18)
        elif snd:
            selected = [counts[i] for i in snd]
            if all(selected):
                row.update(high_round=max(selected) >= 10, blowout=min(selected) <= 7)


def merge(sport, data, raw, by):
    """Attach observed map facts only to the exact same historical target."""
    if not isinstance(data, dict) or len(data) > MAX_OFFERS:
        return
    try:
        key, games = data[raw["row_id"]]
        if key != _key(raw) or not isinstance(games, dict) or len(games) > 20:
            return
        pos = _positions(key[-1])
        if not pos:
            return
        if "forecast" in raw:
            past = [(g["event_id"], g["start"], g["value"]) for g in raw["history"]["games"][:20]]
        else:
            past = [(g[0], g[1], g[3]) for g in raw["research_log"]["games"][:20]]
        for eid, start, value in past:
            row = by.get(eid)
            if not row or row.get("series_id") != eid or eid not in games:
                continue
            stored = games[eid]
            if not isinstance(stored, list) or len(stored) not in (4, 5):
                continue
            stamp, total, maps, agents = stored[:4]
            details = row.get("map_details")
            if (stamp != start or type(total) not in (int, float) or total != value or total != row.get("value")
                    or not isinstance(maps, list) or len(maps) != len(pos) or not all(map(_label, maps))
                    or (details and [m["n"] for m in details] != pos)):
                continue
            row.update(maps=list(maps), maps_played=len(pos))
            if len(stored) == 5 and isinstance(stored[4], dict):
                _add_segments(sport, row, pos, stored[4])
                details = row.get("map_details")
            if sport == "valorant" and isinstance(agents, list) and len(agents) == len(pos) and all(map(_label, agents)):
                row["agents"] = list(agents)
                if len(set(agents)) == 1:
                    row["agent"] = agents[0]
            if details:
                for i, d in enumerate(details):
                    d["name"] = maps[i]
                    if row.get("agents"):
                        d["agent"] = row["agents"][i]
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        return
