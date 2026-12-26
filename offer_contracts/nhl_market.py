"""PrizePicks NHL scoring chart, Skater Fantasy Score, checked 2026-12-26.

Use the full-game NHL scoring log for power-play points. Box power-play
goals alone omit assists. Skater results never use goalie categories.
"""
import hashlib
import json
import re

import history_point
from .pp_final import pregame


PP_SKATER = (("goals", 6), ("assists", 4), ("power_play_points", .5),
             ("shots_on_goal", 1), ("hits", .5), ("blocked_shots", 1))
LABELS = ("Goals", "Assists", "Power-play points", "Shots on goal", "Hits", "Blocked shots")
STAT = "pp_skater_fantasy"
TITLE = "Skater Fantasy Score"
SOURCE = "NHL final box scores and scoring logs"


def precise(platform, stat, scope):
    """Markets whose settled response must echo the exact source and fixture."""
    return (stat == STAT or scope == "first_period" or
            (stat == "power_play_points" and platform == "prizepicks"))


def result_key(platform, event, player, stat, scope):
    if not all(isinstance(v, str) and re.fullmatch(r"nhl:nhl:[1-9][0-9]{0,19}", v) for v in (event, player)):
        return False
    return ((platform == "prizepicks" and stat in (STAT, "power_play_points") and scope == "full_game")
            or (platform == "underdog" and stat == "shots_on_goal" and scope == "first_period"))


def matches(row, record):
    try:
        log, o = row["research_log"], row["offer"]
        quote, m = record["offer"], record["market"]
        if (o["sport"] != "nhl" or record["sport"] != "nhl" or o["variant"] != "standard"
                or m["line_type"] != o["variant"] or log.get("verified_splits") is not True
                or (o["stat"], o["scope"]) != (log["stat"], log["scope"])
                or (m["stat"], m["period"], m["stat_label"]) != (o["stat"], o["scope"], o["label"])
                or (o["platform"], row["row_id"], o["revision"], o["line"]) !=
                   (quote["platform"], quote["offer_id"], quote["revision"], quote["line"])
                or not result_key(o["platform"], log["event_id"], log["player_id"], o["stat"], o["scope"])
                or record["event"]["id"] != log["event_id"] or record["player"]["id"] != log["player_id"]
                or record["event"]["start_utc"] != o["start"] or record["player"]["role"] != o["role"]
                or (record["player"]["name"],record["player"]["team"],record["player"]["opponent"]) !=
                    (o["player"],o["team"],o["opponent"])
                or not _pregame_log(row)):
            return False
        if o["stat"] == STAT:
            return bool(checked(row))
        if o["scope"] == "first_period":
            return o["role"] in ("C", "D", "LW", "RW") and o["label"] == "1st Period Shots on Goal"
        return o["role"] in ("F", "D") and o["label"] == "Power Play Points"
    except (KeyError, AttributeError, TypeError, ValueError, OverflowError):
        return False


def _pregame_log(row):
    """Reject a stale link or a history containing the target or a later game."""
    log = row["research_log"]
    prior = pregame(row)
    if (not prior or not 0 < len(log["games"]) <= 20
            or any((row.get("link") or {}).get(k) != log[k] for k in ("event_id","player_id"))):
        return False
    seen = {log["event_id"]}
    for eid, date, _, value in log["games"]:
        dt = history_point._instant(date)
        if (not dt or dt >= prior or eid in seen or not re.fullmatch(r"nhl:nhl:[1-9][0-9]{0,19}",eid)
                or type(value) not in (float,int) or not 0 <= value <= 1000 or int(value) != value
                and row["offer"]["stat"] != STAT):
            return False
        prior = dt
        seen.add(eid)
    return True


def eligible(o):
    return (o.get("sport") == "nhl" and o.get("platform") == "prizepicks"
            and o.get("stat") == STAT and o.get("scope") == "full_game" and o.get("label") == TITLE
            and o.get("variant") == "standard" and o.get("role") in ("F", "D"))


def score(parts):
    if (not isinstance(parts, list) or len(parts) != len(PP_SKATER)
            or not all(type(v) is int and 0 <= v <= 1000 for v in parts)
            or parts[0] > parts[3] or parts[2] > parts[0] + parts[1]):
        return None
    return sum(v * weight for v, (_, weight) in zip(parts, PP_SKATER))


def seal(row, log, parts):
    """Bind the raw game vectors to the same player, fixture and actual offer."""
    quote = {k: v for k, v in row["offer"].items() if k != "observed_at"}
    fields = [PP_SKATER, row["row_id"], quote, log["event_id"], log["player_id"], log["games"], parts]
    return hashlib.sha256(json.dumps(fields, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()).hexdigest()[:32]


def checked(row):
    try:
        o, log = row["offer"], row["research_log"]
        stamp, parts = log["skater"]
        games = log["games"]
        if (not eligible(o) or log["stat"] != STAT or log["scope"] != "full_game"
                or ("quote" in row and not _pregame_log(row))
                or log.get("verified_splits") is not True
                or not isinstance(parts, list) or not 0 < len(parts) == len(games) <= 20
                or any((row.get("link") or {}).get(k) != log[k] or
                       not re.fullmatch(r"nhl:nhl:[1-9][0-9]{0,19}", log[k]) for k in ("event_id", "player_id"))
                or stamp != seal(row, log, parts)):
            return
        seen = {log["event_id"]}
        for (eid, _, _, value), raw in zip(games, parts):
            if (eid in seen or not re.fullmatch(r"nhl:nhl:[1-9][0-9]{0,19}", eid)
                    or type(value) not in (int, float) or score(raw) != value):
                return
            seen.add(eid)
        if log.get("point") is not None:
            expected = history_point.estimate(((r[0], r[1], r[3]) for r in games), log["event_id"],
                                              before=o["start"])
            if expected != log["point"]:
                return
        return parts
    except (ValueError, KeyError, AttributeError, IndexError, TypeError, OverflowError):
        return


def explain(row, record, games):
    """Only the requested player card gets a per-game and weighted breakdown."""
    parts = checked(row)
    if not parts or len(games) != len(parts) or not matches(row, record):
        return
    log = row["research_log"]
    if (record["event"]["id"] != log["event_id"] or record["player"]["id"] != log["player_id"]
            or record["sport"] != "nhl" or record["offer"]["platform"] != "prizepicks"
            or record["offer"]["revision"] != row["offer"]["revision"]
            or record["market"]["stat"] != STAT or record["market"]["period"] != "full_game"
            or record["market"]["stat_label"] != TITLE
            or any(g["value"] != raw[3] for g, raw in zip(games, log["games"]))):
        return
    columns = [dict(stat=stat, label=label, weight=weight) for (stat, weight), label in zip(PP_SKATER, LABELS)]
    out = dict(sport="nhl", book="prizepicks", stat=STAT, role="skater", scope="full_game", source=SOURCE,
               event_id=log["event_id"], player_id=log["player_id"], n=len(parts), components=columns)
    point = record.get("point_estimate")
    if point:
        if (point.get("model") != history_point.VERSION or point.get("n") != len(parts) or len(parts) < 3
                or point.get("through") != log["games"][0][1][:10]
                or point.get("projection") != round(history_point.weighted([g["value"] for g in games]), 2)):
            return
        out.update(model=history_point.VERSION, projection=point["projection"])
        for i, column in enumerate(columns):
            mean = history_point.weighted([v[i] for v in parts])
            column.update(mean=round(mean, 6), points=round(mean * column["weight"], 6))
    for g, raw, vector in zip(games, log["games"], parts):
        g.update(event_id=raw[0], parts=vector[:])
    return out
