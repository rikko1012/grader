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
    out = []
    for pos in range(1, length + 1):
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
