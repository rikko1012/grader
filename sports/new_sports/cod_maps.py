"""Pregame conditional map frequencies. Never use the current series or quote as history."""
from collections import Counter, defaultdict
from .identity import instant


def predict(event, players, history, as_of):
    context = event.get("context") or {}
    title, length = context.get("title_id"), context.get("best_of")
    if not title or length not in (3, 5, 7, 9):
        return []
    cutoff = min(instant(event["start"]), instant(as_of))
    sides = {str(t["id"]) for t in event["teams"]}
    seen = defaultdict(set)
    for player in players:
        team = str(player["team_id"])
        if team not in sides or player.get("event_id") != event["id"]:
            continue
        for g in history(player["id"]):
            c = g.get("context") or {}
            pos = c.get("map_position")
            if (g.get("sport") != "cod" or g.get("player_id") != player["id"]
                    or g["event_id"] == event["id"] or str(g.get("team")) != team
                    or c.get("title_id") != title or c.get("best_of") != length
                    or not c.get("completed") or not c.get("mode") or not c.get("map_name")
                    or not isinstance(pos, int) or not 1 <= pos <= length
                    or instant(g["start"]) >= cutoff or instant(g["known_at"]) > cutoff):
                continue
            seen[g["event_id"], pos].add((c["mode"], c["map_name"], team))
    votes = defaultdict(Counter)
    for (_, pos), facts in seen.items():
        unique = {(mode, name) for mode, name, _ in facts}
        if len(unique) == 1:
            for mode, name, team in facts:
                votes[pos, team][mode, name] += 1
    locked = {m["position"]:m for m in context.get("draft",[]) if instant(event["observed_at"])<=cutoff}
    out = []
    for pos in range(1, length + 1):
        if pos in locked:
            item = locked[pos]
            out.append(dict(position=pos,confirmed=True,teams=0,samples=[],
                            choices=[dict(name=item["name"],mode=item["mode"],weight=1.0)]))
            continue
        groups = [votes[pos, t] for t in sorted(sides) if votes[pos, t]]
        if not groups:
            continue
        mix = Counter()
        for group in groups:
            for choice, count in group.items():
                mix[choice] += count / sum(group.values()) / len(groups)
        choices = [{"mode": mode, "name": name, "weight": round(w, 5)}
                   for (mode, name), w in sorted(mix.items(), key=lambda x: (-x[1], x[0]))]
        out.append({"position": pos, "teams": len(groups), "samples": [sum(g.values()) for g in groups],
                    "choices": choices})
    return out


def player_mix(mix, rows, stat, title, event, as_of):
    """Shrink sparse map averages toward the player's own mode average."""
    from .history import number
    cutoff = instant(as_of)
    values = defaultdict(list)
    for r in rows:
        c = r.get("context") or {}
        value = number((r.get("stats") or {}).get(stat))
        if (not c.get("completed") or c.get("title_id") != title or value is None
                or r.get("event_id") == event or instant(r["known_at"]) > cutoff or instant(r["start"]) >= cutoff):
            continue
        values[c["mode"], None].append(value)
        if c.get("map_name"):
            values[c["mode"], c["map_name"]].append(value)
    result = []
    for slot in mix:
        choices = []
        for item in slot["choices"]:
            group = values[item["mode"], None]
            sample = values[item["mode"], item["name"]]
            choice = dict(item, n=len(sample))
            if len(group) >= 5:
                choice["mean"] = round((sum(sample) + 5 * sum(group)/len(group))/(5 + len(sample)), 3)
            choices.append(choice)
        result.append(dict(slot, choices=choices))
    return result


def draft(page, match, title, observed):
    """Only the pregame veto from the exact series, event, title and mode."""
    maps, modes, picks = {}, {}, []
    for query in page["trpcState"]["json"]["queries"]:
        key = query.get("queryKey") or []
        if len(key) < 2:
            continue
        data = query["state"]["data"]
        args = key[1].get("input", {})
        if key[0] == ["cached","maps","fetchMapsForEvent"] and args.get("eventId")==match["event_id"]:
            maps = {m["id"]:m["name"] for m in data if m["title_id"]==title}
        if key[0] == ["cached","modes","fetchModes"] and args.get("slug")=="cod":
            modes = {m["id"]:m["name"] for m in data["data"]}
        if key[0] == ["mapPicks","fetchMapPicksAndVetoes"] and args.get("matchId")==match["id"]:
            picks = data
    if not title or match.get("status")!="upcoming" or instant(observed)>=instant(match["datetime"]):
        return []
    out = {}
    for p in picks:
        if p["match_id"]!=match["id"] or p["action"] not in ("Pick","Default"):
            continue
        if instant(p["created_at"])>instant(observed):
            continue
        if p["action"]=="Pick" and p["team_id"] not in (match["team_1_id"],match["team_2_id"]):
            return []
        pos = p["map_number"]
        if pos in out or not 1<=pos<=match["best_of"]:
            return []
        out[pos] = dict(position=pos,mode=modes[p["mode_id"]],name=maps[p["map_id"]],action=p["action"])
    return list(out.values())


def recent_lineups(directory, as_of):
    """A maximum of three days of completed map 1s. No historic data is changed."""
    import json
    from datetime import timedelta
    from . import source_archive
    path = directory / "history.db"
    if not path.exists():
        return []
    cutoff = instant(as_of)
    low = (cutoff-timedelta(hours=72)).isoformat()
    where = "sport='cod' AND scope='map1' AND start>=?"
    with source_archive.view(path,"history",where,(low,),start_from=low) as db:
        imported = db.execute("SELECT 1 FROM sqlite_master WHERE name='import_availability'").fetchone()
        filt = ""
        args = [low,cutoff.isoformat(),cutoff.isoformat()]
        if imported:
            filt = " AND NOT EXISTS (SELECT 1 FROM import_availability i WHERE i.revision=observations.revision AND i.imported_at>?)"
            args.append(cutoff.isoformat())
        rows = db.execute("SELECT payload FROM observations WHERE "+where+
                          " AND start<? AND observed<=?"+filt+" ORDER BY observed DESC,rowid DESC LIMIT 1001",args).fetchall()
    if len(rows)>1000:
        return []
    seen = set()
    result = []
    for body, in rows:
        g = json.loads(body)
        token = (g["event_id"],g["player_id"])
        if token in seen:
            continue
        seen.add(token)
        if instant(g["known_at"])<=cutoff and g["context"].get("completed") and g["source"]=="breakingpoint":
            result.append(g)
    return result


def supplement(directory, events, players, offers, as_of):
    """If one roster is empty, require posted veto, 4 opponent players and 4 exact current book names
    matching the same team's latest completed Map 1. This is never an official roster or a graded pick."""
    from .identity import key,team_keys
    now = instant(as_of)
    prior = None
    extra = []
    for e in events:
        ctx = e.get("context") or {}
        if (not ctx.get("draft") or e.get("status")!="scheduled" or e.get("source")!="breakingpoint"
                or not 0<(instant(e["start"])-now).total_seconds()<=7200 or len(e["teams"])!=2):
            continue
        for i,t in enumerate(e["teams"]):
            opponent = e["teams"][1-i]
            squad = [p for p in players if p["event_id"]==e["id"]]
            if len(squad)!=4 or any(p["team_id"]!=opponent["id"] for p in squad):
                continue
            current = defaultdict(set)
            for o in offers:
                if (o.get("platform")=="prizepicks" and o.get("sport")=="cod"
                        and key(o.get("team")) in team_keys(e,t) and key(o.get("opponent")) in team_keys(e,opponent)
                        and 0<=(now-instant(o["observed_at"])).total_seconds()<=900
                        and instant(o["start"])>now and abs((instant(o["start"])-instant(e["start"])).total_seconds())<=3600):
                    current[o["event_id"],o["start"]].add(key(o["player"]))
            if len(current)!=1:
                continue
            if prior is None:
                prior = recent_lineups(directory,as_of)
            games = [g for g in prior if g["team"]==t["id"] and g["context"].get("title_id")==ctx["title_id"]]
            if not games:
                continue
            last = max(instant(g["start"]) for g in games)
            four = [g for g in games if instant(g["start"])==last]
            names = {key(g["name"]) for g in four}
            if (len(four)!=4 or len(names)!=4 or "" in names or len({g["event_id"] for g in four})!=1
                    or names!=next(iter(current.values())) or {g["player_id"] for g in four}&{p["id"] for p in squad}):
                continue
            for g in four:
                extra.append(dict(sport="cod",id=g["player_id"],name=g["name"],team_id=t["id"],event_id=e["id"],
                                  observed_at=as_of,roster_basis=[g["event_id"],*next(iter(current))]))
    return players+extra
