"""valcod-context-1220: per-map agent / map / mode facts for Valorant and CoD member rows - data for the card filters.

The member snapshot's game logs (member.history_of for joined rows, member_research's research_log for unjoined rows) carry one
value per series and, for joined rows, the per-map values and exposure. The map name, the Valorant agent and the CoD mode of
each of those maps live only in the sport's history store. This module reads them for exactly the series already on the row
(the same player, the same provider event ids) and attaches a compact block the web side turns into filter fields:

    row["valcod"] = {"v": 1, "stat": <offer stat>,
                     "games": {<event_id>: [[position, map, agent_or_mode, rounds, value], ...]},
                     "filters": {"maps": [[name, maps_n], ...], "agents" | "modes": [[name, maps_n], ...]}}

  - position  the map number in the series (int); only the row's scoped positions are listed (all maps for whole-series scopes)
  - map       the source's map name ('Haven', 'Den'); VLR names with an elapsed time glued on ('Ascent 35:19') are cut
  - agent / mode  Valorant: the agent the player played on that map (VLR lists one per map); CoD: the mode ('Hardpoint',
              'Search & Destroy', 'Overload', 'Control') - never guessed, null when the source row has none
  - rounds    Valorant: rounds in the map; CoD: Search & Destroy rounds only (respawn modes have no rounds); null otherwise
  - value     the row's own stat on that map from the same source row (null when the source has none - never 0)

Facts only: past, completed maps of the series the row already shows. Nothing here enters a forecast, chance, letter or stake.
Bounded: one indexed read per player (live + sealed archive union), at most MAX_GAMES series per row, inside the snapshot job's
remaining time and bytes. Switch SCOUT_VALCOD_CONTEXT (default "1"; "0" = no block).
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

TAG = "valcod-context-1220"
SPORTS = ("valorant", "cod")
SWITCH = "SCOUT_VALCOD_CONTEXT"
MAX_GAMES = 20
MAX_PLAYERS = 400
_CLOCK = re.compile(r"\s+\d{1,3}:\d{2}$")


def on(env=None):
    env = os.environ if env is None else env
    return str(env.get(SWITCH, "1")).strip() != "0"


def map_name(raw):
    """Source map name without a trailing elapsed time; None for anything empty."""
    if not isinstance(raw, str):
        return None
    name = _CLOCK.sub("", " ".join(raw.split())).strip()
    return name[:40] or None


def _num(v):
    return not isinstance(v, bool) and isinstance(v, (int, float)) and v == v and abs(v) < 1e9


def map_fact(sport, row, stat):
    """[position, map, agent_or_mode, rounds, value] from one history row (dict as stored)."""
    ctx = row.get("context") or {}
    st = row.get("stats") or {}
    pos = ctx.get("map_position")
    if sport == "valorant":
        agents = [a for a in (ctx.get("agents") or []) if isinstance(a, str) and a]
        who = agents[0].lower()[:24] if len(set(agents)) == 1 else None
    else:
        who = ctx.get("mode") if isinstance(ctx.get("mode"), str) else None
    rounds = st.get("rounds")
    value = st.get(stat)
    return [pos if isinstance(pos, int) else None, map_name(ctx.get("map_name")), who,
            int(rounds) if _num(rounds) else None, value if _num(value) else None]


def _wanted(row):
    """(player_id, [event ids in row order], offer stat, scoped positions or None) for one snapshot row."""
    from .settle import positions
    o = row.get("offer") or {}
    stat, scope = o.get("stat"), o.get("scope")
    try:
        scoped = positions(scope)
    except ValueError:
        scoped = None
    if "forecast" in row:
        pid = (row.get("identity") or {}).get("player_id")
        events = [g.get("event_id") for g in ((row.get("history") or {}).get("games") or [])]
    else:
        log = row.get("research_log") or {}
        pid = log.get("player_id")
        events = [g[0] for g in (log.get("games") or []) if isinstance(g, (list, tuple)) and g]
    events = [e for e in events if isinstance(e, str)][:MAX_GAMES]
    return pid, events, stat, scoped


def read_player(path, sport, player_id, events):
    """{event_id: {position: history row}} - latest revision per (event, scope) of one player, for the listed events only."""
    from . import source_archive
    want = sorted({e for e in events if isinstance(e, str)})[:200]
    out = {}
    if not want or not Path(path).exists():
        return out
    marks = ",".join("?" * len(want))
    with source_archive.view(path, "history", "sport=? AND player=?", (sport, player_id)) as con:
        rows = con.execute(
            "SELECT event,scope,payload FROM (SELECT event,scope,payload,ROW_NUMBER() OVER (PARTITION BY event,scope "
            "ORDER BY observed DESC,revision DESC) AS rn FROM observations WHERE sport=? AND player=? AND event IN (%s)) "
            "WHERE rn=1 LIMIT 2000" % marks, (sport, player_id, *want)).fetchall()
    for event, scope, payload in rows:
        try:
            r = json.loads(payload)
        except ValueError:
            continue
        pos = (r.get("context") or {}).get("map_position")
        if r.get("player_id") != player_id or r.get("event_id") != event or not isinstance(pos, int):
            continue
        out.setdefault(event, {})[pos] = r
    return out


def block(sport, rows_by_event, events, stat, scoped):
    games, counts_map, counts_who = {}, {}, {}
    for e in events:
        maps = rows_by_event.get(e)
        if not maps:
            continue
        keep = [p for p in sorted(maps) if scoped is None or p in scoped]
        facts = [map_fact(sport, maps[p], stat) for p in keep]
        if not facts:
            continue
        games[e] = facts
        for f in facts:
            if f[1]:
                counts_map[f[1]] = counts_map.get(f[1], 0) + 1
            if f[2]:
                counts_who[f[2]] = counts_who.get(f[2], 0) + 1
    if not games:
        return None
    order = lambda d: sorted(([k, v] for k, v in d.items()), key=lambda kv: (-kv[1], kv[0]))
    return {"v": 1, "stat": stat, "games": games,
            "filters": {"maps": order(counts_map), ("agents" if sport == "valorant" else "modes"): order(counts_who)}}


def attach(directory, sport, rows, seconds, *, room=None, env=None, clock=time.monotonic):
    """Attach row['valcod'] to Valorant / CoD rows. -> rows given a block. Never raises into the snapshot build."""
    if sport not in SPORTS or not on(env):
        return 0
    path = Path(directory) / "history.db"
    end = clock() + max(0.0, float(seconds))
    plan, union = [], {}
    for row in rows:                                    # one read per player covers all of that player's rows
        try:
            pid, events, stat, scoped = _wanted(row)
        except Exception:                               # noqa: BLE001
            continue
        if pid and events and stat:
            plan.append((row, pid, events, stat, scoped))
            union.setdefault(pid, set()).update(events)
    cache, n, used = {}, 0, 0
    for row, pid, events, stat, scoped in plan:
        if clock() >= end:
            break
        try:
            if pid not in cache:
                if len(cache) >= MAX_PLAYERS:
                    break
                cache[pid] = read_player(path, sport, pid, union[pid])
            b = block(sport, cache[pid], events, stat, scoped)
            if b is None:
                continue
            size = len(json.dumps(b, separators=(",", ":")))
            if room is not None and used + size > room:
                break
            row["valcod"] = b
            used += size
            n += 1
        except Exception:                               # noqa: BLE001 - optional research never blocks the board
            continue
    return n
