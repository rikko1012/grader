"""Bounded precomputed game logs for current offers awaiting a model receipt."""

import json
import time
from functools import lru_cache

from . import discover, identity, research, settle, store


def attach(directory, sport, rows, as_of, room, seconds):
    """Supplement only rows without forecasts. Never displace an offer or make a pick."""
    path = directory / "history.db"
    if room <= 0 or seconds <= 0 or not path.exists():
        return 0
    end = time.monotonic() + min(seconds, 2.5)
    events, players = discover.load(directory, as_of)
    if not events or not players:
        return 0
    titles = {e["id"]: (e.get("context") or {}).get("title_id") for e in events}
    memo = {}
    attached = 0

    @lru_cache(maxsize=24)
    def prior_games(pid):
        return store.history(path, sport, pid, 120 if sport in ("cod", "valorant") else 40, as_of=as_of)

    for row in rows:
        if time.monotonic() >= end or room < 200:
            break
        if "forecast" in row:
            continue
        o = row["offer"]
        if o.get("stat") not in research.MARKETS.get(sport, {}):
            continue
        try:
            maps = settle.positions(o["scope"])
            if (maps is not None) != (sport in ("cod", "valorant")):
                continue
            proof = identity.resolve(o, events, players, now=as_of, memo=memo)
            if not proof["resolved"] or any(proof.get(k) != v for k, v in row.get("link", {}).items()):
                continue
            pid, eid = proof["player_id"], proof["event_id"]
            if sport == "cod" and not titles.get(eid):
                continue
            card = research.card(prior_games(pid), sport, pid, o["stat"], o["line"], o["scope"],
                                 positions=maps, before=o["start"], known_by=as_of, game_limit=20,
                                 context_filter={"title_id": titles[eid]} if sport == "cod" else None)
            games = [[g["event_id"], g["start"], g.get("opponent"), g["value"]] for g in card["games"]]
            if not games or any(g[0] == eid for g in games):
                continue
            record = {"player_id": pid, "event_id": eid, "stat": o["stat"], "scope": o["scope"], "games": games}
            needed = len(json.dumps(record, ensure_ascii=True, allow_nan=False).encode()) + 40
            if needed <= room:
                row["research_log"] = record
                room -= needed
                attached += 1
        except (KeyError, ValueError, TypeError):
            continue
    return attached
