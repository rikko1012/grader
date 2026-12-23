"""all-props-1222: the books' own player-market names -> (stat, period, line), matched whole. No network, no clock.

Every name below was read in the books' real answers on 2026-12-22 (scripts/probe_book_markets.py; samples kept in
cs2_scout_ops/logs/cards_books_1222/props/probe and probe2). MLB / WNBA words are the ones the earlier readers already used:
those leagues are out of season, so their scorer names are not confirmed here and stay unmapped until a sample shows them.

A rule for each of the four shapes a book uses:
  over / under at a line          "Player's shots on goal"             the selection's own line
  N or more                       "2+ Assists", "To score at least 2"  Over N - 0.5
  yes / no, to do it once         "Anytime Goal Scorer"                Over 0.5
  the first / last / nth of       "First Goalscorer"                   first_goal_scorer, Over 0.5 (last / 2nd / 3rd: not read)
A name that fits none of them is not guessed: it is returned as None and counted by its own words (drops)."""
import re

PERIODS = {
    # sport: (the period a full-game market settles on, the shorter periods the board also uses)
    "soccer": ("regulation", ("first_half",)), "tennis": ("full_game", ()), "nhl": ("full_game", ("p1", "p2", "p3")), "mlb": ("full_game", ()),
    "wnba": ("full_game", ()), "cbb": ("full_game", ()), "nba": ("full_game", ("q1",)),
    "nfl": ("full_game", ("first_half", "q1")), "cfb": ("full_game", ("first_half", "q1")),
}
_HOOPS = {"points": "points", "points scored": "points", "rebounds": "rebounds", "assists": "assists", "threes": "threes", "made threes": "threes",
          "3-point field goals made": "threes", "three-point field goals made": "threes", "points, rebounds & assists": "pra",
          "points & rebounds": "pr", "points & assists": "pa", "rebounds & assists": "ra", "pts + reb + ast": "pra", "pts + reb": "pr",
          "pts + ast": "pa", "reb + ast": "ra", "steals": "steals", "blocks": "blocks", "steals & blocks": "stocks",
          "turnovers": "turnovers", "double double": "double_double", "double-double": "double_double",
          "triple double": "triple_double", "triple-double": "triple_double",
          "made 3 points shots": "threes", "points and assists": "pa", "points and rebounds": "pr", "rebounds and assists": "ra",
          "points, rebounds and assists": "pra"}
_BALL = {"receiving yards": "rec_yds", "receiving yds": "rec_yds", "receptions": "rec", "rushing yards": "rush_yds", "rushing yds": "rush_yds",
         "passing yards": "pass_yds", "passing yds": "pass_yds", "passing touchdowns": "pass_td", "passing tds": "pass_td",
         "touchdown passes": "pass_td", "touchdown passes thrown": "pass_td", "interceptions thrown": "pass_int",
         "passing interceptions": "pass_int", "rushing attempts": "rush_att", "rush attempts": "rush_att", "pass attempts": "pass_att",
         "passing attempts": "pass_att", "pass completions": "pass_cmp", "completions": "pass_cmp",
         "rushing & receiving yards": "rush_rec_yds", "rushing + receiving yds": "rush_rec_yds", "passing & rushing yards": "pass_rush_yds",
         "passing + rushing yds": "pass_rush_yds", "yards of longest reception": "longest_reception", "yards of longest rush": "longest_rush",
         "yards of longest completed pass": "longest_completion", "kicking points": "kicking_points", "successful field goals": "field_goals",
         "touchdown": "rush_rec_td", "touchdowns": "rush_rec_td", "touchdown to be scored": "rush_rec_td"}
STATS = {
    "nba": _HOOPS, "wnba": _HOOPS, "cbb": _HOOPS, "nfl": _BALL, "cfb": _BALL,
    "nhl": {"shots on goal": "shots_on_goal", "goals": "goals", "assists": "assists", "points": "points", "saves": "saves",
            "goalie saves": "saves", "blocked shots": "blocked_shots", "hits": "hits", "faceoffs won": "faceoffs_won",
            "power play points": "power_play_points", "first goal": "first_goal_scorer"},
    "soccer": {"shots": "shots", "shots on target": "shots_on_target", "goals": "goals", "assists": "assists",
               "goalkeeper saves": "saves", "tackles": "tackles", "passes attempted": "passes_attempted", "shots assisted": "shots_assisted",
               "goals or assists": "goals_assists"},
    "mlb": {"hits": "hits", "home runs": "home_runs", "total bases": "total_bases", "runs scored": "runs", "runs batted in": "rbi",
            "rbis": "rbi", "stolen bases": "stolen_bases", "pitcher strikeouts": "pitcher_strikeouts", "pitching outs": "pitcher_outs",
            "hits allowed": "hits_allowed", "walks allowed": "walks_allowed", "earned runs allowed": "earned_runs"},
    "tennis": {"aces": "aces", "double faults": "double_faults", "games won": "games_won", "sets won": "sets_won",
               "break points won": "breakpoints_won", "games o/u": "games_won"},
}
# yes / no markets: Over 0.5 (a stat with a number: Over n - 0.5)
_ONCE = {
    "nhl": {"to score": "goals", "anytime goal scorer": "goals", "anytime goalscorer": "goals", "1st goalscorer": "first_goal_scorer",
            "first goal scorer": "first_goal_scorer", "player to score 1st goal": "first_goal_scorer"},
    "soccer": {"to score": "goals", "anytime goalscorer": "goals", "1st goalscorer": "first_goal_scorer", "first goalscorer": "first_goal_scorer", "to score a hat-trick": ("goals", 3), "to give an assist": "assists",
               "to score or give an assist": "goals_assists"},
    "nfl": {"touchdown scorer": "rush_rec_td", "any time touchdown scorer": "rush_rec_td", "anytime touchdown scorer": "rush_rec_td",
            "first touchdown scorer": "first_td_scorer", "1st touchdown scorer": "first_td_scorer", "1st td scorer - inc. ot": "first_td_scorer"},
}
_ONCE["cfb"] = _ONCE["nfl"]
for _s in ("nba", "wnba", "cbb"):
    _ONCE[_s] = {"to record a double-double": "double_double", "to record a triple-double": "triple_double",
                 "player double double": "double_double", "player triple double": "triple_double"}
_ONCE["mlb"] = _ONCE["tennis"] = {}
_AT_LEAST = {
    "nhl": ((r"to score at least (\d+) goals?", "goals"), (r"player to score at least (\d+) points?", "points"),
            (r"player to record at least (\d+) assists?", "assists"), (r"player to score at least (\d+) power play points?", "power_play_points"),
            (r"player to record (\d+) or more powerplay points?", "power_play_points"),
            (r"player to score (\d+)\+ goals", "goals"), (r"who will score (\d+) or more goals", "goals")),
    "soccer": ((r"to score at least (\d+) goals?", "goals"), (r"to score (\d+) or more goals", "goals"),
               (r"player to have (\d+) or more shots on target", "shots_on_target"), (r"player to have (\d+) or more shots", "shots")),
    "nfl": ((r"to score (\d+)\+ touchdowns", "rush_rec_td"), (r"player to score (\d+) or more touchdowns", "rush_rec_td"),
            (r"player to record a (\d+)\+ yard reception", "longest_reception")),
}
_AT_LEAST["cfb"] = _AT_LEAST["nfl"]
_WORDS = {"two": "2", "three": "3", "four": "4"}


def words(text):
    """One spelling of a book's label: case, spacing and apostrophes only."""
    return " ".join(str(text or "").replace("’", "'").casefold().split())


def full_period(sport):
    return PERIODS[sport][0]


def allowed(sport, period):
    return sport in PERIODS and (period == PERIODS[sport][0] or period in PERIODS[sport][1])


def stats(sport):
    """Every stat id a book market can become on this sport (the price contract's allow list)."""
    return (frozenset(STATS.get(sport, {}).values()) | frozenset(x[0] if isinstance(x, tuple) else x for x in _ONCE.get(sport, {}).values())
            | frozenset(s for _, s in _AT_LEAST.get(sport, ())))


def named(sport, label):
    """A plain market name (period words already removed) -> (stat, n or None); n = the market is Over n - 0.5. None = not a name
    this app knows."""
    t = words(label)
    hit = _ONCE.get(sport, {}).get(t)
    if hit:
        return hit if isinstance(hit, tuple) else (hit, 1)
    for pattern, stat in _AT_LEAST.get(sport, ()):
        g = re.fullmatch(pattern, t)
        if g:
            return stat, int(g[1])
    g = re.fullmatch(r"(?:to (?:score|record) )?(\d+)\+ (.+)", t)
    n, rest = (int(g[1]), g[2]) if g else (None, t)
    stat = STATS.get(sport, {}).get(rest.removeprefix("total "))
    if stat in ("double_double", "triple_double", "first_goal_scorer") and n is None:
        return None
    return (stat, n) if stat and (n is None or n > 0) else None


_KAMBI_FULL = ("nhl", "nba", "nfl", "cfb", "cbb", "wnba")


def kambi(sport, label, lifetime):
    """Kambi's criterion label and lifetime -> (stat, period, n or None), or None. The period is the book's own: a lifetime
    (FULL_TIME, FULL_TIME_OVERTIME, FULL_TIME_EXTRA_INNINGS) and the words of the label must agree."""
    t = words(label)
    if sport == "soccer":
        t = t.removesuffix(" (settled using opta data)")
        half = t.endswith(" - 1st half")
        if half == (lifetime is not None) or (not half and lifetime != "FULL_TIME"):
            return None
        t = t.removesuffix(" - 1st half")
        t = {"player to score": "to score"}.get(t, t) if half else t
        period = "first_half" if half else "regulation"
        t = t.removeprefix("player's ").removesuffix(" by the player")
    elif sport == "tennis":
        if lifetime != "FULL_TIME" or not t.endswith(" by the player"):
            return None
        period, t = "full_game", t.removesuffix(" by the player")
    elif sport == "mlb":
        if lifetime != "FULL_TIME_EXTRA_INNINGS" or not t.endswith(" by the player - including extra innings"):
            return None
        period, t = "full_game", t.removesuffix(" by the player - including extra innings")
    elif sport in _KAMBI_FULL:
        period = "full_game"
        for tail, part in ((" - first half", "first_half"), (" - quarter 1", "q1")):
            if t.endswith(tail):
                if lifetime is not None or not allowed(sport, part):
                    return None
                period, t = part, t.removesuffix(tail)
        if period == "full_game":
            overtime = t.endswith("- including overtime")
            if lifetime != "FULL_TIME_OVERTIME" and not (sport == "nhl" and lifetime is None and overtime):
                return None
            t = t.removesuffix("- including overtime").strip()
        t = t.removeprefix("player's ").removesuffix(" by the player")
        t = re.sub(r"^(\d+)\+ touchdown to be scored$", r"\1+ touchdown", t)
    else:
        return None
    got = named(sport, t)
    if not got:
        return None
    stat, n = got
    if stat == "rush_rec_td" and period != "full_game":
        return None                     # a book's half / quarter scorer counts return touchdowns; the board's is Rush + Rec TDs
    return stat, period, n


_FD_PART = (("1st period ", "p1"), ("2nd period ", "p2"), ("3rd period ", "p3"), ("1st qtr ", "q1"), ("1st quarter - ", "q1"), ("1st half ", "first_half"))


_PART = re.compile(r"PERIOD|QUARTER|QTR|HALF|INNING")


def fanduel_type_ok(market_type, period):
    """FanDuel's machine name of a market has to tell the same period as its words ("1ST_PERIOD_PLAYER_ALT_SAVES")."""
    t = str(market_type or "")
    if period == "q1":
        return "1ST_QUARTER" in t or "1ST_QTR" in t
    if period == "first_half":
        return "1ST_HALF" in t and "EACH" not in t
    if period in ("p1", "p2", "p3"):
        return {"p1": "1ST", "p2": "2ND", "p3": "3RD"}[period] + "_PERIOD" in t and "EACH" not in t
    return not _PART.search(t)


def fanduel(sport, label):
    """FanDuel's market name without the player -> (stat, period, n or None), or None."""
    t = words(label).removeprefix("alt ")
    period = full_period(sport)
    if sport == "soccer" and t.endswith(" in 1st half"):
        t, period = t.removesuffix(" in 1st half"), "first_half"
    for head, part in _FD_PART:
        if t.startswith(head):
            t, period = t[len(head):], part
    if period in ("p1", "p2", "p3"):
        t = {"any time goal scorer": "anytime goal scorer"}.get(t, t.removeprefix("player ").removeprefix("alt "))
    got = named(sport, t)
    if got and got[0] == "first_goal_scorer" and period != full_period(sport):
        return None
    if not got or not allowed(sport, period) or (got[0] == "rush_rec_td" and period != "full_game"):
        return None
    return got[0], period, got[1]


_BV_PERIOD = {"nfl": {"First Half": "first_half", "1st Quarter": "q1"}, "cfb": {"First Half": "first_half", "1st Quarter": "q1"},
              "nba": {"1st Quarter": "q1"}, "soccer": {"First Half": "first_half"}}


def bovada_period(sport, description):
    """Bovada's period of a market; None = a period the board does not use."""
    if description == ("Regulation Time" if sport == "soccer" else "Game"):
        return full_period(sport)
    return _BV_PERIOD.get(sport, {}).get(description)


def bovada(sport, label):
    """Bovada's market name without the player -> (stat, n or None, milestones), or None. milestones = its outcomes are "N+" rungs."""
    t = words(label)
    for a, b in _WORDS.items():
        t = t.replace(f"score {a} or more", f"score {b} or more")
    if t.startswith("alternate ") or t.endswith(" milestones"):
        got = named(sport, t.removeprefix("alternate ").removesuffix(" milestones"))
        return (got[0], None, True) if got and got[1] is None else None
    if re.search(r"\b(period|quarter|half|each|parlay)\b", t):
        return None
    t = {"any time goal scorer": "anytime goal scorer"}.get(t, t)
    got = named(sport, t.removeprefix("total "))
    return (got[0], got[1], False) if got else None
