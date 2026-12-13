"""Bounded precomputed game logs for current offers awaiting a model receipt."""

import json
import time
from functools import lru_cache

from . import discover, identity, research, settle, store


def _history_tags(events):
    """Only the provider's own tag, never a book alias, city, mascot or fuzzy name."""
    owners, by_event = {}, {}
    for e in events:
        for team in e.get("teams", []):
            tag = team.get("history_tag")
            if not tag or team.get("id") is None:
                continue
            tid = str(team["id"])
            owners.setdefault(tag, set()).add(tid)
            by_event[(e["id"], tid)] = tag
    return {k: v for k, v in by_event.items() if len(owners[v]) == 1}


def _against(game, proof, tags):
    """Provider ids win. Old ESPN and VLR observations contained only team tags."""
    opp = proof.get("opponent_id")
    if opp is None or str(opp) == str(proof.get("team_id")):
        return False
    context = game.get("context") or {}
    contexts = context.get("map_contexts") or [context]
    if any(c.get("opponent_id") is not None for c in contexts):
        return all(str(c.get("opponent_id")) == str(opp) for c in contexts)
    if proof.get("source") in ("espn", "vlr"):
        tag = tags.get((proof["event_id"], str(opp)))
        return bool(tag and tag == game.get("opponent"))
    return str(game.get("opponent")) == str(opp)


def attach(directory, sport, rows, as_of, room, seconds):
    """Attach matchups for all rows and game logs for rows without forecasts. Never displace an offer or make a pick."""
    path = directory / "history.db"
    if room <= 0 or seconds <= 0 or not path.exists():
        return 0
    end = time.monotonic() + min(seconds, 2.5)
    events, players = discover.load(directory, as_of)
    if not events or not players:
        return 0
    if sport == "cod":
        from .cod_maps import supplement
        players = supplement(directory, events, players, [r["offer"] for r in rows], as_of)
    titles = {e["id"]: (e.get("context") or {}).get("title_id") for e in events}
    tags = _history_tags(events)
    memo = {}
    attached = 0

    @lru_cache(maxsize=24)
    def prior_games(pid):
        return store.history(path, sport, pid, 120 if sport in ("cod", "valorant") else 40, as_of=as_of)

    @lru_cache(maxsize=8)
    def map_mix(eid):
        from .cod_maps import predict
        return predict(next(e for e in events if e["id"] == eid), players, prior_games, as_of)

    for row in sorted(rows, key=lambda x: "forecast" in x):
        if time.monotonic() >= end or room < 200:
            break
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
            if "forecast" in row and any((row.get("identity") or {}).get(k) != proof[k] for k in ("player_id","event_id")):
                continue
            if sport == "cod" and not titles.get(eid):
                continue
            card = research.card(prior_games(pid), sport, pid, o["stat"], o["line"], o["scope"],
                                 positions=maps, before=o["start"], known_by=as_of, game_limit=120,
                                 context_filter={"title_id": titles[eid]} if sport == "cod" else None)
            if sport == "cod":
                mix = [m for m in map_mix(eid) if m["position"] in maps]
                if mix:
                    from .cod_maps import player_mix
                    mix = player_mix(mix, prior_games(pid), o["stat"], titles[eid], eid, as_of)
                    size = len(json.dumps(mix).encode()) + 30
                    if size <= room:
                        row["map_mix"] = mix
                        room -= size
            games = [[g["event_id"], g["start"], g.get("opponent"), g["value"]] for g in card["games"]]
            if not games or any(g[0] == eid for g in games):
                continue
            if proof.get("opponent_id") is not None:
                meetings = [g for g, raw in zip(games, card["games"]) if _against(raw, proof, tags)][:10]
                if meetings:
                    size = len(json.dumps(meetings).encode()) + 30
                    if size <= room:
                        row["meetings"] = meetings
                        room -= size
            if "forecast" in row:
                continue
            games = games[:20]
            record = {"player_id": pid, "event_id": eid, "stat": o["stat"], "scope": o["scope"], "games": games}
            from gradecore import history_point
            point = history_point.estimate(((g[0],g[1],g[3]) for g in games), eid, before=as_of)
            if point:
                record["point"] = point
            needed = len(json.dumps(record, ensure_ascii=True, allow_nan=False).encode()) + 40
            if needed <= room:
                row["research_log"] = record
                room -= needed
                attached += 1
        except (KeyError, ValueError, TypeError):
            continue
    return attached
