"""Explain only the exact historical scoring format saved by Grader.

Never derive a player's score here. The caller uses the line document for every
observed total and forecast. These are method descriptions, not settlement rules.
"""
import re

from history_point import offer_stats, ud_esports
from offer_contracts import expansion_results as expansion
from offer_contracts import nhl_market


# The source contract supplies each weight. Labels are singular here because the
# same wording also answers a question about one named scoring component.
_TERMS = {
    "goals": "goal", "assists": "assist", "shots": "shot", "shots_on_target": "shot on target",
    "passes_attempted": "pass attempted", "chances_created": "chance created", "clearances": "clearance",
    "tackles": "tackle attempted", "attempted_dribbles": "dribble attempted", "crosses": "cross",
    "yellow_cards": "yellow card", "red_cards": "red card", "fouls": "foul", "start": "start",
    "saves": "save", "goals_conceded": "goal conceded", "clean_sheet": "clean sheet",
    "played": "match played", "games_won": "game won", "games_lost": "game lost", "sets_won": "set won",
    "sets_lost": "set lost", "aces": "ace", "double_faults": "double fault",
    "power_play_points": "power-play point", "shots_on_goal": "shot on goal",
    "hits": "hit", "blocked_shots": "blocked shot",
}
_PARTS = set(_TERMS.values()) | {"rebound", "turnover", "steal", "block", "catch", "lost fumble",
                                 "kill", "death", "last hit", "creep score unit", "passing yard",
                                 "passing touchdown", "point scored", "interception thrown"}
_ALIAS = {"receptions": "catch", "reception": "catch", "catches": "catch", "blocks": "block", "cs": "creep score unit",
          "power play point": "power-play point", "ppp": "power-play point", "shots on goal": "shot on goal",
          "sog": "shot on goal",
          "crosses": "cross", "shots on target": "shot on target", "points": "point scored", "point": "point scored",
          "tackle": "tackle attempted", "interception": "interception thrown", "fumble lost": "lost fumble"}


def component(q, follow, sport=None):
    """A specific weight on this card, e.g. 'And turnovers?' after the table."""
    if sport == "nhl" and re.fullmatch(r"(?:does |do |and |what about |how about )?(?:ot|overtime|shootouts?)"
                                      r"(?: count| count toward fantasy points)?", q):
        return "overtime"
    match = re.fullmatch(r"(?:how many (?:fantasy )?points (?:do (?:i|they|you) get )?(?:per|for)|"
                         r"(?:fantasy )?points (?:per|for)|how much (?:is|are|for)|what(?:'s| is| are)) "
                         r"(?:each |a |an )?(.+?)(?: worth)?", q)
    if not match and follow:
        match = re.fullmatch(r"(?:(?:and|what about|how about) )?(?:a |an )?(.+?)", q)
    if match:
        term = match.group(1)
        if sport == "nhl" and term.removesuffix("s") in ("primary assist", "secondary assist"):
            return "assist"
        name = _ALIAS.get(term, _ALIAS.get(term.removesuffix("s"), term.removesuffix("s")))
        if name in _PARTS:
            return name


def weights(rec):
    """Keep the book, stat ID, role and period bound even for similar labels."""
    sport = rec.get("sport")
    market, offer = rec.get("market") or {}, rec.get("offer") or {}
    stat, label, period = (market.get(k) for k in ("stat", "stat_label", "period"))
    book, role = offer.get("platform"), (rec.get("player") or {}).get("role")
    if stat in offer_stats.FANTASY and offer_stats.contract(sport, book, stat, period, label, role):
        if sport == "nba":
            # sports/nba_observed.fantasy, including the full rebound check.
            return (("point scored", 1), ("rebound", 1.2), ("assist", 1.5),
                    ("steal", 3), ("block", 3), ("turnover", -1))
        # sports/listed_stats.football requires a verified game log for each role.
        if role == "K":
            return (("field goal under 40 yards", 3), ("field goal from 40 to 49 yards", 4),
                    ("field goal from 50 yards or more", 5), ("made extra point", 1),
                    ("missed field goal or extra point", -1))
        pp = book == "prizepicks"
        return (("catch", 1 if pp else .5), ("lost fumble", -1 if pp else -2),
                ("passing yard", .04), ("rushing or receiving yard", .1),
                ("passing touchdown", 4), ("rushing or receiving touchdown", 6),
                ("interception thrown", -1), ("successful two-point conversion", 2),
                ("own fumble recovered for a touchdown", 6)) + (
                    (("kick, punt or missed field goal returned for a touchdown", 6),) if pp else ())
    if (book == "underdog" and label in ("Fantasy Points", "Fantasy points")
            and ((sport == "dota" and (stat, period) == ud_esports.TERMS["dota"][:2])
                 or (sport == "lol" and stat == ud_esports.LOL
                     and any(period == scope.period for scope in ud_esports.LOL_SCOPES.values())))):
        return (("kill", 3), ("assist", 2), ("death", -1),
                ("last hit" if sport == "dota" else "creep score unit", .02))
    if (sport == "nhl" and (rec.get("history") or {}).get("scope") == period
            and nhl_market.eligible(dict(sport=sport, platform=book, stat=stat, label=label, scope=period,
                                         variant=market.get("line_type"), role=role))):
        return tuple((_TERMS[key], v) for key, v in nhl_market.PP_SKATER)
    identity = (book, sport, stat, period, (rec.get("history") or {}).get("scope"))
    table = None
    if (identity == ("prizepicks", "soccer", "fantasy_outfield", "full_game", "regulation")
            and label == "Outfield Fantasy Score" and role in ("Defender", "Midfielder", "Attacker", "Forward")):
        table = expansion.PP_OUTFIELD
    elif identity == expansion.RULES["fantasy_goalie"] and role in ("Goalkeeper", "GK") and label == "Goalie Fantasy Score":
        table = expansion.PP_GOALIE
    elif identity == expansion.RULES["fantasy_tennis"] and role == "Player" and label == "Fantasy Score":
        table = expansion.PP_TENNIS
    return tuple((_TERMS[key], v) for key, v in (table or {}).items())


def explain(rec, part=None):
    table = weights(rec)
    if not table:
        return [], ()
    offer, market = rec["offer"], rec["market"]
    book = {"prizepicks": "PrizePicks", "underdog": "Underdog"}[offer["platform"]]
    period = (rec.get("history") or {}).get("scope_label") or market.get("period_label") or market["period"]
    title = f"{book} {market['stat_label']} ({period})"
    nhl_time = "Regular-season overtime counts. Shootouts don’t. A skater needs at least one official second on the ice."
    if part:
        if rec.get("sport") == "nhl" and part == "overtime":
            return [nhl_time], table
        if rec.get("sport") == "nhl" and part == "block":
            part = "blocked shot"
        value = dict(table).get(part)
        if value is None:
            return [], table
        action = "adds" if value > 0 else "subtracts"
        unit = "point" if abs(value) == 1 else "points"
        return [f"For {title}, Grader {action} {abs(value):g} {unit} per {part}."], table
    lines = [f"Here’s how Grader calculates {title}."]
    width = 6 if len(table) <= 6 else 5
    for start in range(0, len(table), width):
        values = [f"{n:g} per {label}" if n > 0 else f"minus {-n:g} per {label}" for label, n in table[start:start+width]]
        lines.append(", ".join(values) + ".")
    if rec.get("sport") == "nhl":
        lines.append("Both primary and secondary assists count. Power-play points are an extra bonus.")
        lines.append(nhl_time)
    return lines, table
