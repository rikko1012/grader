"""Provider scoring over individual final boxes with explicit participation."""
import math
import re

from offer_contracts import pp_final as rules
from .identity import instant


def _int(n):
    return type(n) in (int, float) and math.isfinite(n) and int(n) == n and 0 <= n <= 500


def valid(r, sport, cutoff):
    return (r["sport"] == sport and r["source"] == rules.SOURCES[sport] and r["scope"] == "full_game"
            and rules.source_id(sport, r["event_id"]) and rules.source_id(sport, r["player_id"])
            and r["team"] and r["opponent"] and str(r["team"]) != str(r["opponent"])
            and r["context"].get("completed") is True
            and instant(r["start"]) < instant(r["known_at"]) <= instant(cutoff))


def _parts(stat, row):
    s, c = row["stats"], row["context"]
    if c.get("did_not_play") or c.get("participation") == "did_not_play":
        return
    if stat == rules.HOOPS:
        minutes = s.get("min")
        if (type(minutes) not in (int, float) or not 1 <= minutes * 60 <= 120 * 60
                or not rules.role_ok(stat, c.get("position"))):
            return
        names = ("pts","reb","ast","stl","blk","tov")
        if any(not _int(s.get(k)) for k in names):
            return
        if (all(k in s for k in ("oreb","dreb")) and s["reb"] != s["oreb"] + s["dreb"]
                or all(k in s for k in ("fgm","fg3m","ftm")) and s["pts"] != 2*s["fgm"] + s["fg3m"] + s["ftm"]):
            return
        return [int(s[k]) for k in names]
    if stat == rules.BAT:
        slot = str(c.get("batting_order") or "")
        pa = s.get("plate_appearances")
        if not re.fullmatch(r"[1-9][0-9]{2}", slot) or not _int(pa):
            return
        if slot[1:] != "00":
            return "void"
        if not pa:
            return "void" if not any(s.get(k) for k in ("at_bats","hits","batter_walks","hit_by_pitch")) else None
        names = ("hits", "total_bases", "at_bats", *(k for k,_,_ in rules.WEIGHTS[stat][1:]))
        if any(not _int(s.get(k)) for k in names):
            return
        singles = s["hits"] - s["doubles"] - s["triples"] - s["home_runs"]
        if (singles < 0 or singles + 2*s["doubles"] + 3*s["triples"] + 4*s["home_runs"] != s["total_bases"]
                or not s["hits"] <= s["at_bats"] <= pa - s["batter_walks"] - s["hit_by_pitch"]):
            return
        return [int(singles), *(int(s[k]) for k in names[3:])]
    if stat == rules.ARM:
        if not _int(s.get("pitch_count")) or s["pitch_count"] < 1:
            return
        if c.get("pitcher_started_source") != "stats.pitching.gamesStarted" or type(c.get("pitcher_started")) is not bool:
            return
        if any(not _int(s.get(k)) for k in ("wins","earned_runs","pitcher_strikeouts","pitcher_outs")):
            return
        qs = c["pitcher_started"] and s["pitcher_outs"] >= 18 and s["earned_runs"] <= 3
        return [int(s["wins"]), int(qs), int(s["earned_runs"]), int(s["pitcher_strikeouts"]), int(s["pitcher_outs"])]


def value(r, stat):
    if (r["sport"], stat) not in rules.TITLES:
        return
    parts = _parts(stat, r)
    if parts == "void":
        return {"status":"void", "at":r["known_at"]}
    total = rules.score(stat, parts)
    if total is not None:
        return {"status":"final", "at":r["known_at"], "value":total, "parts":parts}


def games(o, proof, rows, at):
    """Return at most twenty verified games, preserving game ID and source time."""
    if not rules.target(o, proof):
        return []
    before = min(instant(at), instant(o["start"]), instant(proof["source_start"]))
    seen, result = {proof["event_id"]}, []
    for r in rows:
        if (r["player_id"] != proof["player_id"] or r["event_id"] == proof["event_id"]
                or not valid(r, o["sport"], at) or instant(r["start"]) >= before):
            continue
        if r["event_id"] in seen:
            return []
        seen.add(r["event_id"])
        item = value(r, o["stat"])
        if item and item["status"] == "final":
            result.append(dict(event_id=r["event_id"], start=r["start"], opponent=r["opponent"],
                               context=r["context"], value=item["value"], parts=item["parts"]))
    return sorted(result,key=lambda x: instant(x["start"]),reverse=True)[:20]
