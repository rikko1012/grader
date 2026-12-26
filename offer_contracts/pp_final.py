"""PrizePicks full-game scoring, audited against the official charts on 2026-12-26.

These are research/box contracts only. A missing component cannot create a
zero, a model input, a chance, a grade or a forecast receipt.
"""
import hashlib
import json
import math
import re

import history_point
from history_point.fantasy import NBA, POSITIONS


PP = "prizepicks"
HOOPS, BAT, ARM, ANY = "pp_fantasy", "pp_hitter_fantasy", "pp_pitcher_fantasy", "pp_anytime_td"
TITLES = {
    ("cbb", HOOPS): "Fantasy Score", ("wnba", HOOPS): "Fantasy Score",
    ("mlb", BAT): "Batter Fantasy Score", ("mlb", ARM): "Pitcher Fantasy Score",
    ("cfb", ANY): "Anytime TDs",
}
ROLES = {HOOPS: "player", BAT: "hitter", ARM: "pitcher"}
SOURCES = {"cbb": "espn", "wnba": "espn", "cfb": "espn", "mlb": "mlb"}
LABELS = {"espn": "ESPN final box scores", "mlb": "MLB final box scores"}
PITCHERS = frozenset(("P", "SP", "RP"))
BATTERS = frozenset(("C", "1B", "2B", "3B", "SS", "INF", "OF", "LF", "CF", "RF", "DH", "IF"))
# Hundredths per raw unit, matching the NBA component encoding.
WEIGHTS = {
    HOOPS: NBA,
    BAT: (("singles","Singles",300), ("doubles","Doubles",500), ("triples","Triples",800),
          ("home_runs","Home runs",1000), ("runs","Runs",200), ("rbi","Runs batted in",200),
          ("batter_walks","Walks",200), ("hit_by_pitch","Hit by pitch",200), ("stolen_bases","Stolen bases",500)),
    ARM: (("wins","Wins",600), ("quality_start","Quality starts",400), ("earned_runs","Earned runs",-300),
          ("pitcher_strikeouts","Strikeouts",300), ("pitcher_outs","Outs",100)),
}
ALL = frozenset((*WEIGHTS, ANY))


def source_id(sport, value):
    return (sport in SOURCES and isinstance(value, str)
            and re.fullmatch(sport + ":" + SOURCES[sport] + r":[1-9][0-9]{0,19}", value) is not None)


def result_key(sport, platform, event, player, stat, scope):
    return (platform == PP and scope == "full_game" and (sport, stat) in TITLES
            and source_id(sport, event) and source_id(sport, player))


def role_ok(stat, role):
    if stat == HOOPS:
        return role in POSITIONS
    if stat == BAT:
        return role in BATTERS
    if stat == ARM:
        return role in PITCHERS
    return stat == ANY and isinstance(role, str) and bool(role.strip())


def eligible(o):
    sport, stat = o.get("sport"), o.get("stat")
    return ((sport, stat) in TITLES and o.get("label") == TITLES[sport, stat]
            and o.get("platform") == PP and o.get("scope") == "full_game"
            and o.get("variant") in ("standard", "goblin", "demon")
            and role_ok(stat, o.get("role"))
            and all(isinstance(o.get(k),str) and re.fullmatch(sport+r":prizepicks:[1-9][0-9]{0,19}",o[k])
                    for k in ("event_id", "player_id")))


def pregame(row):
    """Use the evidence time, including earlier checks on an unchanged alternate."""
    o, q = row["offer"], row["quote"]
    seen = history_point._instant(o["observed_at"])
    at = history_point._instant(q["evaluated_at"])
    start = history_point._instant(o["start"])
    lock = history_point._instant(row.get("source_lock") or o["start"])
    if (seen and at and start and lock and max(seen,at) < min(start,lock)
            and q.get("fresh") is True and "forecast" not in row):
        if seen <= at:
            return at
        from .new_sports_prices import ANALYSIS_LIFE
        if (row.get("price_ladder_only") is True and o.get("variant") in ("goblin","demon")
                and (seen-at).total_seconds() <= ANALYSIS_LIFE):
            return at


def target(o, proof):
    """Require the provider and independently resolved target to agree."""
    sport, stat = o["sport"], o["stat"]
    refs = proof.get("proof") or {}
    return (eligible(o) and proof.get("resolved") is True and proof.get("sport") == sport
            and proof.get("source") == SOURCES[sport] and proof.get("team_id") and proof.get("opponent_id")
            and str(proof["team_id"]) != str(proof["opponent_id"])
            and all(refs.get("provider_"+k) == o[k] and source_id(sport, proof.get(k)) for k in ("event_id", "player_id"))
            and role_ok(stat, proof.get("role")) and (stat != ANY or o.get("role") == proof["role"]))


def score(stat, raw):
    if (stat not in WEIGHTS or not isinstance(raw, list) or len(raw) != len(WEIGHTS[stat])
            or not all(type(n) is int and 0 <= n <= 500 for n in raw)):
        return
    if stat == ARM and (raw[0] > 1 or raw[1] > 1 or (raw[1] and (raw[2] > 3 or raw[4] < 18))):
        return
    return sum(n * weight for n, (_, _, weight) in zip(raw, WEIGHTS[stat])) / 100


def seal(row, log, parts):
    o = row["offer"]
    fields = [TITLES[o["sport"],o["stat"]], WEIGHTS.get(o["stat"]), row["row_id"],
              {k:v for k,v in o.items() if k != "observed_at"}, log["event_id"], log["player_id"], log["games"], parts]
    return hashlib.sha256(json.dumps(fields, sort_keys=True, allow_nan=False, separators=(",",":")).encode()).hexdigest()[:32]


def checked(row):
    try:
        o, log = row["offer"], row["research_log"]
        sport, stat = o["sport"], o["stat"]
        stamp, parts = log["pp_final"]
        games = log["games"]
        prior = pregame(row)
        if (not prior or not eligible(o) or (log["stat"], log["scope"]) != (stat, "full_game")
                or not isinstance(parts, list) or not 0 < len(games) <= 20
                or len(parts) != (0 if stat == ANY else len(games))
                or (stat == ANY and log.get("verified_splits") is not True)
                or any((row.get("link") or {}).get(k) != log[k] or not source_id(sport, log[k])
                       for k in ("event_id", "player_id")) or stamp != seal(row, log, parts)):
            return
        seen = {log["event_id"]}
        for i, (eid, at, _, value) in enumerate(games):
            dt = history_point._instant(at)
            if (not source_id(sport, eid) or eid in seen or type(value) not in (int, float)
                    or not math.isfinite(value) or not dt or not prior or dt >= prior
                    or (stat == ANY and (int(value) != value or not 0 <= value <= 30))
                    or (stat != ANY and score(stat, parts[i]) != value)):
                return
            seen.add(eid)
            prior = dt
        if log.get("point") is not None and log["point"] != history_point.estimate(
                ((g[0],g[1],g[3]) for g in games), log["event_id"], before=o["start"]):
            return
        return parts
    except (ValueError, TypeError, KeyError, AttributeError, IndexError, OverflowError):
        return


def matches(row, rec):
    try:
        log, o = row["research_log"], row["offer"]
        quote, m = rec["offer"], rec["market"]
        return (o["sport"] == rec["sport"] and o["variant"] == m["line_type"]
                and (m["stat"], m["period"], m["stat_label"]) == (o["stat"], o["scope"], o["label"])
                and (o["platform"], row["row_id"], o["revision"], o["line"]) ==
                    (quote["platform"], quote["offer_id"], quote["revision"], quote["line"])
                and rec["event"]["id"] == log["event_id"] and rec["player"]["id"] == log["player_id"]
                and rec["event"]["start_utc"] == o["start"] and rec["player"]["role"] == o["role"]
                and (rec["player"]["name"],rec["player"]["team"],rec["player"]["opponent"]) ==
                    (o["player"],o["team"],o["opponent"])
                and checked(row) is not None)
    except (ValueError, KeyError, TypeError, AttributeError):
        return False


def explain(row, rec, games):
    stat = row["offer"]["stat"]
    if stat not in WEIGHTS or not matches(row, rec):
        return
    log = row["research_log"]
    parts = log["pp_final"][1]
    if len(games) != len(parts) or any(g["value"] != raw[3] for g, raw in zip(games, log["games"])):
        return
    columns = [dict(stat=k,label=label,weight=w/100) for k,label,w in WEIGHTS[stat]]
    sport = rec["sport"]
    out = dict(sport=sport,book=PP,stat=stat,role=ROLES[stat],scope="full_game",source=LABELS[SOURCES[sport]],
               event_id=log["event_id"],player_id=log["player_id"],n=len(games),components=columns)
    point = rec.get("point_estimate")
    if point:
        if (point.get("model") != history_point.VERSION or point.get("n") != len(parts) or len(parts) < 3
                or point.get("through") != log["games"][0][1][:10]
                or point.get("projection") != round(history_point.weighted([g["value"] for g in games]), 2)):
            return
        out.update(model=history_point.VERSION,projection=point["projection"])
        for i, column in enumerate(columns):
            mean = history_point.weighted([v[i] for v in parts])
            column.update(mean=round(mean,6),points=round(mean * column["weight"],6))
    for g, raw, vector in zip(games, log["games"], parts):
        g.update(event_id=raw[0],parts=vector[:])
    return out
