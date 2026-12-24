"""all-props-1222: every book's player line of the leagues beside NBA / NFL, on the board's own player - also a stat no app lists.

supplemental_quotes asks resolve() which board player(s) a book's quote is for. A quote is attached only to a player the board
already identified in that match: both teams, the start (5 minutes) and the exact full name, unique in the match. Nothing is guessed:
any other answer is a counted reason (People.why). Where no app lists that stat for the player, the row says so by having no
projection, chance, side or letter at all - the line, the price and the player's own past games only.

College boards name one match by each app's own ids until ESPN's are known, so a quote is attached to every board entry of that
player (each app's card), with the match proved by both teams' names and the start. Off: SCOUT_ALL_PROPS=0."""
from __future__ import annotations

import re
from collections import Counter, defaultdict

from game_day import game_day
from scout_flags import all_props
from quote_identity import SKEW, _timestamp, _token, club, numeric, person

REGULATION = ("eng.1", "esp.1", "ita.1", "ger.1", "fra.1")      # round-robin leagues: the whole match is regulation time
_BALL = {"pass_yds": "Pass Yards", "pass_att": "Pass Attempts", "pass_cmp": "Completions", "pass_td": "Pass TDs", "pass_int": "INT",
         "rush_yds": "Rush Yards", "rush_att": "Rush Attempts", "rec": "Receptions", "rec_yds": "Receiving Yards",
         "rush_rec_yds": "Rush+Rec Yards", "pass_rush_yds": "Pass+Rush Yards", "rush_rec_td": "Anytime TD", "anytime_td": "Anytime TD", "first_td_scorer": "First TD Scorer",
         "longest_reception": "Longest Reception", "longest_rush": "Longest Rush", "longest_completion": "Longest Completion",
         "kicking_points": "Kicking Points", "field_goals": "FG Made"}
_HOOPS = {"points": "Points", "rebounds": "Rebounds", "assists": "Assists", "threes": "3-PT Made", "pra": "Pts+Rebs+Asts", "pr": "Pts+Rebs",
          "pa": "Pts+Asts", "ra": "Rebs+Asts", "steals": "Steals", "blocks": "Blocked Shots", "stocks": "Blks+Stls", "turnovers": "Turnovers",
          "double_double": "Double Double", "triple_double": "Triple Double"}
LABELS = {
    "nhl": {"goals": "Goals", "assists": "Assists", "points": "Points", "shots_on_goal": "Shots On Goal", "saves": "Goalie Saves",
            "blocked_shots": "Blocked Shots", "hits": "Hits", "faceoffs_won": "Faceoffs Won", "power_play_points": "Power Play Points",
            "first_goal_scorer": "First Goalscorer"},
    "soccer": {"goals": "Goals", "assists": "Assists", "goals_assists": "Goals + Assists", "shots": "Shots", "shots_on_target": "Shots On Target",
               "saves": "Goalie Saves", "tackles": "Tackles", "first_goal_scorer": "First Goalscorer", "passes_attempted": "Passes Attempted", "shots_assisted": "Shots Assisted"},
    "cfb": _BALL, "cbb": _HOOPS, "wnba": _HOOPS, "nba": _HOOPS, "nfl": _BALL,
    "mlb": {"hits": "Hits", "home_runs": "Home Runs", "total_bases": "Total Bases", "runs": "Runs", "rbi": "RBIs", "stolen_bases": "Stolen Bases",
            "pitcher_strikeouts": "Pitcher Strikeouts", "pitcher_outs": "Pitching Outs", "hits_allowed": "Hits Allowed",
            "walks_allowed": "Walks Allowed", "earned_runs": "Earned Runs Allowed"},
}
PERIOD = {"p1": "1st period", "p2": "2nd period", "p3": "3rd period", "full_game": "Full game", "first_half": "1st half", "q1": "1st quarter"}
SPORTS = tuple(LABELS)
COLLEGE = ("cfb", "cbb")
# A book's short college name -> the name the apps print (each pair read in the books' own lists, 2026-12-22). Exact, never a rule.
_COLLEGE = {"ullafayette": "louisiana", "centralflorida": "ucf", "miamiflorida": "miami", "miamifl": "miami", "ipfw": "purduefortwayne",
            "miamifloridahurricanes": "miamihurricanes", "brighamyoung": "byu", "brighamyoungcougars": "byucougars",
            "connecticut": "uconn", "connecticuthuskies": "uconnhuskies"}
# A book lists the puck drop / kickoff, the league the broadcast start: up to 10 minutes apart in the 22 December reads. The same two
# teams never meet twice within half an hour.
START_SKEW = 1800
# what is left of "Georgia State Panthers" after "Georgia" is not only a nickname: a different school
_NOT_NICKNAMES = {"state", "tech", "southern", "northern", "eastern", "western", "central", "a&m", "am", "international", "christian",
                  "atlantic", "gulf", "baptist", "methodist", "st", "st."}


def on():
    return all_props.on()


def market(sport, stat, period, labels):
    """The board's market block for a stat, in the board's own words when it lists that stat; None = no name for it here."""
    got = labels.get((stat, period))
    name = got[0] if got else LABELS.get(sport, {}).get(stat)
    if not name or (not got and period not in PERIOD):
        return None
    return {"stat": stat, "stat_label": name, "period": period, "line_type": "alternate",
            "period_label": got[1] if got else "Full match" if sport == "soccer" and period == "full_game" else PERIOD[period]}


def _words(records):
    """(stat, period) -> the board's most used (stat label, period label)."""
    seen = defaultdict(Counter)
    for r in records:
        m = r["market"]
        if m.get("stat_label") and m.get("period_label"):
            seen[m["stat"], m["period"]][m["stat_label"], m["period_label"]] += 1
    return {k: sorted(c.items(), key=lambda x: (-x[1], x[0]))[0][0] for k, c in seen.items()}


def _college_same(name, label):
    """One school: the same words, or the label is the name plus its nickname only."""
    a, b = _token(name), _token(label)
    if not a or not b:
        return False
    a = _COLLEGE.get(a, a)
    if a == b:
        return True
    long, short = str(label).casefold().split(), str(name).casefold().split()
    rest = long[len(short):]
    if _COLLEGE.get(_token(name)):
        rest = long[1:] if long and _token(long[0]) == a else ()
    elif [_token(x) if x.isalnum() else x for x in long[:len(short)]] != [_token(x) if x.isalnum() else x for x in short]:
        return False
    if any("(" in x for x in rest):                  # "Miami (OH) RedHawks" is not "Miami"
        return False
    return 0 < len(rest) <= 3 and not set(rest) & _NOT_NICKNAMES


class College:
    """The college board's matches and players, each app's own entry kept, matches joined on both teams' names and the start."""

    def __init__(self, sport, records, now):
        self.sport, self.games = sport, []           # [start, {side code: names}, {(name): [(row, lock)]}]
        self.sides = {}                              # (match, a book's team name) -> its side: a book sends one name with every line
        events = {}
        for row, raw in records:
            try:
                e, p = row["event"], row["player"]
                if (row.get("sport") != sport or row.get("exchange_only") or e.get("status") != "scheduled" or len(e["teams"]) != 2
                        or (row.get("state") or {}).get("kind") != "ok" or p["team"] not in e["teams"] or p["opponent"] not in e["teams"]
                        or p["team"] == p["opponent"]):
                    continue
                start, lock = _timestamp(e["start_utc"]), _timestamp(e["lock_utc"])
                if not now < lock <= start:
                    continue
                game = events.setdefault((e["id"], start), {"start": start, "names": {t: {t} for t in e["teams"]}, "rows": []})
                for code, key in ((p["team"], "team_name"), (p["opponent"], "opponent_name")):
                    if (raw or {}).get(key):
                        game["names"][code].add(str(raw[key]))
                game["rows"].append((person(sport, p["name"]), p["team"], row, lock))
            except (KeyError, ValueError, TypeError, AttributeError, OverflowError, OSError):
                continue
        self.events = list(events.values())
        for a in self.events:                        # an app with a nickname only learns the school's name from the other app's entry
            hits = [b for b in self.events if b is not a and abs(a["start"] - b["start"]) <= SKEW and self._pair(a, b)]
            if len(hits) == 1:
                for x, y in self._pair(a, hits[0]).items():
                    a["names"][x] |= hits[0]["names"][y]

    @staticmethod
    def _pair(a, b):
        """{a's code: b's code} when both teams are the same schools: an equal name, or one app's "Gamecocks" ending the other's name."""
        def same(x, y):
            return any(_token(m) == _token(n) or (len(_token(m)) > 3 and str(n).casefold().endswith(" " + str(m).casefold()))
                       or (len(_token(n)) > 3 and str(m).casefold().endswith(" " + str(n).casefold())) for m in x for n in y)
        left, right = list(a["names"]), list(b["names"])
        maps = [m for m in (dict(zip(left, right)), dict(zip(left, right[::-1])))
                if all(same(a["names"][x], b["names"][y]) for x, y in m.items())]
        return maps[0] if len(maps) == 1 else None

    def _side(self, game, name):
        def same(names):
            if any(_college_same(name, n) for n in names):
                return True
            # only a nickname known ("Gamecocks"): it must end the book's name. A full name on either app settles it instead.
            return (all(" " not in n for n in names)
                    and any(len(_token(n)) > 3 and str(name).casefold().endswith(" " + n.casefold()) for n in names))
        got = [code for code, names in game["names"].items() if same(names)]
        return got[0] if len(got) == 1 else None

    def find(self, q):
        """-> [(a row of that player, lock, team)], one per board entry of the player; [] = not identified."""
        out, name, self.near = [], person(self.sport, q["player"]), False
        for i, game in enumerate(self.events):
            if abs(game["start"] - q["start"]) > START_SKEW:
                continue
            self.near = True
            for t in q["teams"]:
                if (i, t) not in self.sides:
                    self.sides[i, t] = self._side(game, t)
            sides = [self.sides[i, t] for t in q["teams"]]
            if None in sides or sides[0] == sides[1]:
                continue
            own = [(team, row, lock) for n, team, row, lock in game["rows"] if n == name]
            if not own or len({t for t, _, _ in own}) != 1:
                continue
            ids = {}
            for team, row, lock in own:
                key = row["player"]["key"]
                ids[key] = (row, min(lock, ids[key][1]) if key in ids else lock, team)
            if len([k for k in ids if ":espn:" in str(k)]) > 1:      # two proved people of one name: nobody's line
                continue
            out.extend(ids.values())
        return out


class People:
    """One board's players for the books' quotes, built once per attach beside its fixtures."""

    def __init__(self, sport, games, records, now):
        self.sport, self.games = sport, games
        self.college = College(sport, records, now) if sport in COLLEGE else None
        rows = [r for r, _ in records]
        self.labels = _words(rows)
        self.markets = {(r["event"]["id"], r["player"]["key"], r["market"]["stat"], r["market"]["period"]): r for r in rows
                        if not r.get("exchange_only")}
        # A book's touchdown scorer counts a return touchdown. Underdog lists that market ("Anytime TD") beside "Rush + Rec TDs", which
        # does not, and the board keeps both under one stat: the book's line goes to a prop that has the Anytime one, never to the other.
        for r in rows:
            m = r["market"]
            if m["stat"] == "rush_rec_td" and str(m.get("stat_label") or "").casefold().startswith("anytime td") and not r.get("exchange_only"):
                self.markets[r["event"]["id"], r["player"]["key"], "anytime_td", m["period"]] = r
        self.why = Counter()

    def resolve(self, q):
        """-> [(row whose event, player and market the quote is for, lock, listed by an app)]."""
        hits = self._hits(q)
        if not hits:
            self.why[q["book"], "player not on this board" if self._match(q) else "match not on this board"] += 1
        return hits

    def _match(self, q):
        if self.college is not None:
            return self.college.near
        a, b = [club(self.sport, x) for x in q["teams"]]
        return bool(self.games.resolved.get((a, b, q["start"], q.get("competition"), START_SKEW)))

    def _hits(self, q):
        period = q["period"]
        if self.college is not None:
            people = self.college.find(q)
        else:
            hit = self.games.who(q, START_SKEW)
            if hit is None:
                return []
            row, lock = self.games.people[hit[0], hit[1]]
            people = [(row, lock, hit[2])]
        out = []
        for row, lock, _ in people:
            if period == "regulation":
                if row["event"].get("competition") not in REGULATION:
                    continue
                period = "full_game"
            listed = self.markets.get((row["event"]["id"], row["player"]["key"], q["stat"], period))
            if listed is not None and q["stat"] == "rush_rec_td":
                listed = self.markets.get((row["event"]["id"], row["player"]["key"], "anytime_td", period))
            if listed is not None:
                out.append((listed, min(lock, q["start"]), True))
                continue
            # no app lists his "Anytime TD" (at most "Rush + Rec TDs"): the book's scorer market is a prop of its own
            m = market(self.sport, "anytime_td" if q["stat"] == "rush_rec_td" else q["stat"], period, self.labels)
            if m:
                out.append((dict(row, market=m), min(lock, q["start"]), False))
        return out


# ------------------------------------------------------------------------------------------------- the player's own past games

_SUMS = {"rush_rec_td": ("rush_td", "rec_td"), "anytime_td": ("rush_td", "rec_td"), "rush_rec_yds": ("rush_yds", "rec_yds"), "pass_rush_yds": ("pass_yds", "rush_yds"),
         "pra": ("points", "rebounds", "assists"), "pr": ("points", "rebounds"), "pa": ("points", "assists"), "ra": ("rebounds", "assists"),
         "stocks": ("blocks", "steals")}


def box_games(sport, snap, people_rows, stat):
    """Newest-first [{date, opponent, value}] of a stat from the player's saved box scores (the ones the card already shows), or [].
    people_rows: this player's own board rows. A game without that number is left out, never 0."""
    from offer_contracts import research_boxes as rb
    import workspace_newsports as wn
    data = (snap or {}).get("research_boxes") or {}
    if sport not in rb.SPORTS or not data:
        return []
    names, best = [rb._ALIASES.get(f, f) for f in rb._FIELDS[sport]], []
    for r in people_rows:
        x = ((snap or {}).get("index") or {}).get((r["offer"]["platform"], r["offer"]["offer_id"])) or {}
        row = x.get("row") or {}
        held = data.get(row.get("row_id"))
        if not held:
            continue
        opp = {g["date"]: g["opponent"] for g in wn._past_games(row, sport)}
        out = []
        for start, _, _, _, _, values in sorted(held[1].values(), key=lambda g: g[0], reverse=True):
            box = dict(zip(names, values))
            parts = [box.get(k) for k in _SUMS.get(stat, (stat,))]
            if all(numeric(v) for v in parts):
                out.append({"date": game_day(start, sport), "opponent": opp.get(game_day(start, sport), ""), "value": sum(parts)})
        if len(out) > len(best):
            best = out
    return best


def tally(games, line, sport, scope):
    """L5 / L10 / L20 / average at this line from a game list, in the board's own shape."""
    if not games:
        return {"l5": None, "l10": None, "l20": None, "avg": None, "recent": None}
    values = [g["value"] for g in games]

    def count(n):
        xs = values[:n]
        return {"n": len(xs), "over": sum(v > line for v in xs), "under": sum(v < line for v in xs), "push": sum(v == line for v in xs)}
    return {"l5": count(5), "l10": count(10), "l20": count(20), "avg": sum(values[:10]) / len(values[:10]), "recent": None, "scope": scope}


def nearest(rows, room, size):
    """The rows that fit in `room` bytes, one line of every prop first (both sides, then nearest to even), so a cut never empties a
    prop another book also has. size(row) -> bytes."""
    def even(o):
        a, b = [(o.get(s) or {}).get("ask") or (1 / o[s]["price"] if (o.get(s) or {}).get("price") else None) for s in ("over", "under")]
        p = a / (a + b) if a and b else a or (1 - b if b else 0)
        return (not (a and b), abs(p - .5))
    groups = defaultdict(list)
    for r in rows:
        groups[r["offer"]["platform"], r["key"].rpartition("|" if "|" in r["key"] else ".")[0]].append(r)
    ranked = sorted(((i, r) for g in groups.values() for i, r in enumerate(sorted(g, key=lambda r: even(r["offer"])))),
                    key=lambda x: (x[0], (x[1].get("market") or {}).get("period") != "full_game"))
    out, used = [], 0
    for _, r in ranked:
        n = size(r)
        if used + n > room:
            break
        out.append(r)
        used += n
    return out
