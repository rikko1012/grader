"""Display a returning skater's previous games on exact full-game PP alternatives.

No roster assignment, current-game identity, projection or change to a price.
Require the same official shots log from both verified sources on this board
and the same twenty (or fewer) games for the actual stat. No IO on reads.
"""
from collections import defaultdict
import os
import re

from offer_contracts import new_sports_prices as wire

_BAD = (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError, OSError)
_STATS = {"points": ("Points", "Points"), "goals": ("Goals", "Anytime Goalscorer"),
          "plus_minus": ("Plus/Minus", "Plus Minus")}
_SOG = "shots_on_goal"


def _actor(o):
    return (o["platform"], o["event_id"], o["player_id"], o["role"], o["team_name"],
            o["opponent_name"], o["observed_at"], o["player"], o["team"], o["opponent"],
            tuple(o["teams"]), o["match"], o["start"])


def _end(row, feeds, now):
    o, q = row["offer"], row["quote"]
    seen, checked, feed = wire.ts(o["observed_at"]), wire.ts(q["evaluated_at"]), feeds[o["platform"]]
    end = min(wire.ts(o["start"]), wire.ts(q["expires_at"]), seen + wire.LIFE)
    if (feed["state"] == "ok" and seen == wire.ts(feed["at"]) == wire.ts(q["observed_at"])
            and q["fresh"] is True and seen <= checked <= now < end):
        return end
    raise ValueError("inactive source")


def _source(row, feeds, now, cutoff):
    o, log = row["offer"], row["research_log"]
    app, stat = o["platform"], o["stat"]
    pp = app == wire.PP
    if (set(row) != {"offer", "row_id", "research_log", "link", "quote", "no_forecast"}
            or o["variant"] != "standard" or o["sport"] != "nhl" or o["scope"] != "full_game"
            or not o["player"].strip() or not o["team_name"] or not o["opponent_name"]
            or len(o["teams"]) != 2 or o["team"] == o["opponent"]
            or set(o["teams"]) != {o["team"], o["opponent"]} or " @ ".join(o["teams"]) != o["match"]
            or not re.fullmatch(r"nhl:" + app + r":[1-9][0-9]{0,11}", o["event_id"])
            or (pp and (o["role"] != "F" or stat != _SOG or o["label"] != "Shots On Goal"
                        or not re.fullmatch(r"nhl:prizepicks:[1-9][0-9]{0,11}", o["player_id"])))
            or (not pp and (app != wire.UD or o["role"] not in ("C", "LW", "RW")
                            or not re.fullmatch(r"nhl:underdog:[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}", o["player_id"])
                            or o["label"] != ("Shots on Goal" if stat == _SOG else _STATS[stat][1])))
            or set(log) != {"event_id", "player_id", "stat", "scope", "games", "prior_only"}
            or row["link"] != {"event_id": log["event_id"]} or log["prior_only"] is not True
            or not re.fullmatch(r"nhl:nhl:[1-9][0-9]{9}", log["event_id"])
            or not re.fullmatch(r"nhl:nhl:[1-9][0-9]{6}", log["player_id"])
            or log["stat"] != stat or log["scope"] != o["scope"] or not 1 <= len(log["games"]) <= 20):
        raise ValueError("ambiguous player or market")
    before = min(cutoff, wire.ts(o["observed_at"]))
    seen = {log["event_id"]}
    for game, date, opponent, value in log["games"]:
        when = wire.ts(date)
        if (not re.fullmatch(r"nhl:nhl:[1-9][0-9]{9}", game) or game in seen or not 0 < when < before
                or type(opponent) is not int or opponent <= 0 or type(value) not in (int, float)
                or value != int(value) or (value < 0 and stat != "plus_minus")):
            raise ValueError("invalid previous game")
        seen.add(game)
        before = when
    return _actor(o), log, row["quote"]["evaluated_at"], _end(row, feeds, now)


def prepare(doc, index, now):
    """One bounded pass only when the upstream service supplied roster-gap evidence."""
    if os.getenv("SCOUT_NHL_RETURN_FORM_1229", "1") != "1":
        return {}
    try:
        count = doc["counts"]["nhl_recent_form"]
        if type(count) is not int or not 3 <= count <= 144:
            return {}
        cutoff = wire.ts(doc["analysis_at"])
        until = cutoff + wire.ANALYSIS_LIFE
        if not cutoff <= now < until:
            return {}
        groups = defaultdict(dict)
        invalid, out = set(), {}
        n = 0
        for item in index.values():
            r = item["row"]
            if (r.get("research_log") or {}).get("prior_only") is not True:
                continue
            n += 1
            if n > count:
                return {}
            o = r["offer"]
            if o["stat"] != _SOG and o["stat"] not in _STATS:
                continue
            who = (o["player"], o["team"])
            k = (o["platform"], o["stat"])
            if k in groups[who]:
                invalid.add(who)
                continue
            try:
                groups[who][k] = _source(r, doc["feeds"], now, cutoff)
            except _BAD:
                invalid.add(who)
        for who, by in groups.items():
            if who in invalid or (wire.PP, _SOG) not in by or (wire.UD, _SOG) not in by:
                continue
            pp, proof, tick, a = by[wire.PP, _SOG]
            ud, other, checked, b = by[wire.UD, _SOG]
            if pp[7:] != ud[7:] or tick != checked or proof != other:
                continue
            for stat in _STATS:
                if (wire.UD, stat) not in by:
                    continue
                donor, log, at, c = by[wire.UD, stat]
                if (donor != ud or at != tick or log["player_id"] != proof["player_id"]
                        or log["event_id"] != proof["event_id"]
                        or [g[:3] for g in log["games"]] != [g[:3] for g in proof["games"]]):
                    continue
                out[pp, stat] = log, min(until, a, b, c)
        return out
    except _BAD:
        return {}


def attach(row, sources, feeds, now):
    try:
        o = row["offer"]
        if (set(row) != {"offer", "no_forecast", "quote", "price_ladder_only", "row_id"}
                or row["price_ladder_only"] is not True or o["sport"] != "nhl" or o["scope"] != "full_game"
                or o["platform"] != wire.PP or o["variant"] not in ("goblin", "demon")
                or o["stat"] not in _STATS or o["label"] != _STATS[o["stat"]][0]):
            return row
        source = sources.get((_actor(o), o["stat"]))
        if source:
            log, end = source
            stop = min(_end(row, feeds, now), end)
            if now < stop:
                return dict(row, research_log=log, period_until=stop)
    except _BAD:
        pass
    return row
