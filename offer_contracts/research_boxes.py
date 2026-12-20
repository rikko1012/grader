"""Optional complete-game scoreboard details for the existing member history.

Each detail is bound to the original offer, selected player's provider game,
time and observed target. A data shortage leaves the original log intact.
No new history reads, calculations of grades or account data.
"""
from datetime import datetime
import re
import time

from .research_maps import _key, MAX_OFFERS

SPORTS = ("wnba", "cbb", "nhl", "mlb", "cfb")
_SOURCES = {"wnba":"espn", "cbb":"espn", "nhl":"nhl", "mlb":"mlb", "cfb":"espn"}
_BASKETBALL = "min pts reb ast fg3m stl blk tov fga fg3a fta fouls"
# On-wire order. Append fields rather than changing a prior index.
_FIELDS = {
    "wnba": _BASKETBALL, "cbb": _BASKETBALL,
    "nhl": "minutes shots_on_goal goals assists points hits blocked_shots shifts saves goals_allowed shots_against penalty_minutes plus_minus",
    "mlb": "plate_appearances at_bats hits total_bases rbi runs home_runs stolen_bases batter_strikeouts batter_walks "
           "pitcher_strikeouts pitcher_outs earned_runs hits_allowed walks_allowed pitch_count batters_faced batting_slot",
    "cfb": "pass_att pass_cmp pass_yds pass_td pass_int rush_att rush_yds rush_td targets rec rec_yds rec_td "
           "tackles solo_tackles sacks field_goals extra_points kicking_points",
}
_FIELDS = {k: tuple(v.split()) for k,v in _FIELDS.items()}
_ALIASES = {"min":"minutes", "pts":"points", "reb":"rebounds", "ast":"assists", "fg3m":"threes", "stl":"steals",
            "blk":"blocks", "tov":"turnovers", "fga":"shot_attempts", "fg3a":"three_attempts", "fta":"free_throw_attempts"}
_SIGNED = {"plus_minus", "pass_yds", "rush_yds", "rec_yds"}


def _id(sport, value):
    return isinstance(value, str) and re.fullmatch(sport + ":" + _SOURCES[sport] + r":[1-9]\d{0,17}", value)


def _number(value):
    return type(value) in (int, float) and -1e6 < value < 1e6


def _role(label):
    return label if isinstance(label, str) and re.fullmatch(r"(?:[A-Z][A-Z0-9/-]{0,5}|skater|goalie)", label) else None


def _bool(value):
    return value if type(value) is bool else None


def _observed(sport, game, now):
    c = game["context"]
    score = game["box_stats"]
    start = datetime.fromisoformat(game["start"].replace("Z", "+00:00"))
    known = datetime.fromisoformat(game["known_at"].replace("Z", "+00:00"))
    if (not start < known <= now or not _number(game["value"]) or c.get("completed") is not True
            or c.get("did_not_play") or c.get("participation") == "did_not_play"):
        return
    starter = None
    if sport in ("wnba", "cbb"):
        if not _number(score.get("min")) or score["min"] <= 0:
            return
        starter = _bool(c.get("starter"))
    if sport == "nhl":
        if not _number(score.get("minutes")) or score["minutes"] <= 0:
            return
        if c.get("role") == "goalie" and c.get("goalie_started_source") == "NHL goalie/summary.gamesStarted":
            starter = _bool(c.get("goalie_started"))
    if sport == "mlb":
        if not any(_number(score.get(k)) and score[k] > 0 for k in
                   ("at_bats","plate_appearances","pitcher_outs","batters_faced")):
            return
        if c.get("pitcher_started_source") == "stats.pitching.gamesStarted" and score.get("batters_faced"):
            starter = _bool(c.get("pitcher_started"))
        slot = str(c.get("batting_order"))
        score = dict(score, batting_slot=int(slot[0]) if re.fullmatch(r"[1-9][0-9]{2}", slot) else None)
    values = [score[k] if _number(score.get(k)) and (score[k] >= 0 or k in _SIGNED) else None
              for k in _FIELDS[sport]]
    while values and values[-1] is None:
        values.pop()
    if values:
        return [game["start"], game["value"], _bool(c.get("home")), starter,
                _role(c.get("position")) or _role(c.get("role")), values]


def collect(sport, source, now, deadline):
    out = {}
    if sport not in SPORTS:
        return out
    for rid, (key, games) in source.items():
        if time.monotonic() >= deadline or len(out) >= MAX_OFFERS:
            break
        try:
            rev, pid, current, stat, scope = key
            if not rev or not stat or scope != "full_game" or not _id(sport,pid) or not _id(sport,current):
                continue
            past, seen = {}, set()
            for game in games[:20]:
                eid = game["event_id"]
                if eid == current or eid in seen:
                    past.clear()
                    break
                seen.add(eid)
                if _id(sport,eid) and (observed := _observed(sport,game,now)):
                    past[eid] = observed
            if past:
                out[rid] = [key,past]
        except (KeyError, AttributeError, TypeError, ValueError, OverflowError):
            continue
    return out


def merge(sport, data, raw, by):
    """No second chance to match a player or time by name when any check fails."""
    if sport not in SPORTS or not isinstance(data,dict) or len(data) > MAX_OFFERS:
        return
    try:
        key, past = data[raw["row_id"]]
        if (key != _key(raw) or key[-1] != "full_game" or not _id(sport,key[1]) or not _id(sport,key[2])
                or not isinstance(past,dict) or len(past)>20):
            return
        if "forecast" in raw:
            games = [(g["event_id"], g["start"], g["value"]) for g in raw["history"]["games"][:20]]
        else:
            games = [(g[0],g[1],g[3]) for g in raw["research_log"]["games"][:20]]
        if len({e for e,_,_ in games}) != len(games):
            return
        for eid, start, value in games:
            row = by.get(eid)
            if not row or eid not in past or not _id(sport,eid) or eid == key[2] or row.get("series_id") != eid:
                continue
            stamp, target, home, starter, role, fields = past[eid]
            if (stamp != start or not _number(target) or target != value or target != row.get("value")
                    or not isinstance(fields,list) or not 0 < len(fields) <= len(_FIELDS[sport])):
                continue
            stats = {_ALIASES.get(k,k): v for k,v in zip(_FIELDS[sport],fields)
                     if _number(v) and (v >= 0 or k in _SIGNED)}
            existing = row.get("stats") or {}
            if (not stats or (key[3] in stats and stats[key[3]] != target)
                    or any(k in existing and existing[k] != v for k,v in stats.items())):
                continue
            row["stats"] = {**stats, **existing}
            for k,v in (("home",_bool(home)), ("starter",_bool(starter)), ("role",_role(role))):
                if v is not None:
                    row.setdefault(k,v)
    except (KeyError, IndexError, TypeError, AttributeError, ValueError):
        return
