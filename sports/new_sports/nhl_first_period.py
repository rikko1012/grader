"""Underdog first-period shots, verified against NHL period and shift reports.

NHL GameCenter charges shots on goal for goals and saved attempts. Blocked
and missed attempts and shootout attempts are not shots on goal. The NHL
time-on-ice report establishes participation even for a player with no
play-by-play events. A missing report can never turn into a zero.
"""
from collections import Counter
from datetime import date
from html.parser import HTMLParser
import json
import re

from requests import HTTPError

FIELD = "first_period:shots_on_goal"
SCORING = ("goals", "assists", "points")
SCORE_FIELDS = tuple("first_period:" + k for k in SCORING)
HEAD = ["Per", "SHF", "AVG", "TOI", "EV TOT", "PP TOT", "SH TOT"]


def require(condition):
    if not condition:
        raise ValueError("unverified NHL period")


def _count(x):
    return type(x) is int and x >= 0


def _seconds(text):
    require(re.fullmatch(r"[0-9]{1,3}:[0-5][0-9]", text))
    return int(text[:-3]) * 60 + int(text[-2:])


class _Rows(HTMLParser):
    """Only leaf table rows, never a parent table containing several players."""
    def __init__(self):
        super().__init__()
        self.rows, self.row, self.cell = [], None, None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row, self.cell = [], None
        elif tag == "td" and self.row is not None:
            self.cell = []

    def handle_endtag(self, tag):
        if tag == "td" and self.cell is not None:
            self.row.append(" ".join(" ".join(self.cell).split()))
            self.cell = None
        if tag == "tr":
            if self.row:
                self.rows.append(self.row)
            self.row, self.cell = None, None

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)


def _ice(rows, game, side):
    """Exact side, game, date, unique sweater, plus the skater's final TOI and shift count."""
    d = date.fromisoformat(game["gameDate"])
    header = [r[0] for r in rows[:20] if len(r) == 1 and r[0]]
    require("TOI Shift Report" in header and "Final" in header
            and "Game " + str(game["id"])[-4:] in header
            and any(s.endswith(d.strftime("%B ") + f"{d.day}, {d.year}") or
                    s.endswith(d.strftime("%B %d, %Y")) for s in header))
    kind = "Home" if side == "home" else "Away"
    team, = [s.split(" Game ")[0] for s in header if " " + kind + " Game " in s]
    require(team and team in header)
    out = {}
    sweater = None
    for i, row in enumerate(rows):
        if len(row) == 1 and (p := re.match(r"^([0-9]{1,2})\s+\S+", row[0])):
            sweater = int(p[1])
        if row != HEAD:
            continue
        require(sweater and sweater not in out)
        periods = {}
        for line in rows[i + 1:i + 10]:
            require(len(line) == len(HEAD) and line[1].isdigit())
            key, shifts, seconds = line[0], int(line[1]), _seconds(line[3])
            if key == "TOT":
                require(periods and seconds == sum(t[0] for t in periods.values())
                        and shifts == sum(t[1] for t in periods.values()))
                out[sweater] = (periods.get("1", (0, 0))[0], seconds, shifts)
                sweater = None
                break
            require(key in ("1", "2", "3", "OT", "4") and key not in periods
                    and seconds <= 1200 and (not seconds or shifts > 0))
            periods[key] = seconds, shifts
        else:
            raise ValueError("incomplete shifts")
    require(out)
    return out


def _shots(game, feed, rail):
    require(game["gameState"] in ("FINAL", "OFF") and feed["gameState"] in ("FINAL", "OFF")
            and all(game[k] == feed[k] for k in ("id", "season", "gameType", "gameDate", "startTimeUTC"))
            and game["gameOutcome"]["lastPeriodType"] in ("REG", "OT", "SO"))
    teams = {}
    for side in ("home", "away"):
        info, other = game[side+"Team"], feed[side+"Team"]
        require(all(info[k] == other[k] for k in ("id", "abbrev", "score", "sog"))
                and _count(info["id"]) and info["id"] not in teams and _count(info["sog"]))
        teams[info["id"]] = side
    players, sweaters = {}, set()
    for p in feed["rosterSpots"]:
        pid, team, num = p["playerId"], p["teamId"], p["sweaterNumber"]
        require(_count(pid) and pid and pid not in players and team in teams
                and _count(num) and num and (team, num) not in sweaters)
        players[pid] = (team, num, p["positionCode"])
        sweaters.add((team, num))
    totals, first, by_period = Counter(), Counter(), Counter()
    first_goals = []
    seen = set()
    start = end = False
    for event in feed["plays"]:
        segment, kind = event["periodDescriptor"], event["typeDescKey"]
        n = segment["number"]
        if segment["periodType"] == "SO" and game["gameOutcome"]["lastPeriodType"] == "SO":
            continue
        require(_count(n) and 1 <= n <= 4 and segment["periodType"] == ("REG" if n <= 3 else "OT"))
        if n == 1:
            require(not end)
            if kind == "period-start":
                require(not start and event["timeInPeriod"] == "00:00")
                start = True
            if kind == "period-end":
                require(start and event["timeInPeriod"] == "20:00")
                end = True
        else:
            require(end)
        if kind not in ("shot-on-goal", "goal"):
            require(event["typeCode"] not in (505, 506))
            continue
        require(start and event["typeCode"] == (505 if kind == "goal" else 506)
                and event["eventId"] not in seen and _seconds(event["timeInPeriod"]) <= 1200)
        seen.add(event["eventId"])
        details = event["details"]
        pid = details["scoringPlayerId" if kind == "goal" else "shootingPlayerId"]
        team = details["eventOwnerTeamId"]
        require(_count(pid) and players[pid][0] == team)
        totals[pid] += 1
        by_period[teams[team], n] += 1
        if n == 1:
            first[pid] += 1
            if kind == "goal":
                first_goals.append((event["timeInPeriod"], team, pid, details.get("assist1PlayerId"),
                                    details.get("assist2PlayerId")))
    require(end)
    checked = set()
    for row in rail["shotsByPeriod"]:
        desc = row["periodDescriptor"]
        n = desc["number"]
        require(_count(n) and 1 <= n <= 4 and n not in checked
                and desc["periodType"] == ("REG" if n <= 3 else "OT"))
        checked.add(n)
        for side in teams.values():
            require(_count(row[side]) and row[side] == by_period[side, n])
    require({1, 2, 3} <= checked)
    for side in teams.values():
        require(sum(by_period[side, n] for n in checked) == game[side+"Team"]["sog"])
    return teams, players, totals, first, (game["id"], game["startTimeUTC"], first_goals)


class _Period(dict):
    """Transient game proof. Preserve the existing player -> seven-field shot packets."""
    scoring = None


def reconcile(game, feed, rail, reports, *, unreported=None):
    checked = _shots(game, feed, rail)
    ice = {side: _ice(reports[side], game, side) for side in checked[0].values()}
    return _join(checked, ice, unreported)


def _join(checked, ice, unreported):
    teams, roster, totals, first = checked[:4]
    evidence = _Period()
    if len(checked) == 5:
        evidence.scoring = (*checked[4], roster)
    for pid, (team, num, position) in roster.items():
        if position not in ("C", "D", "L", "R"):
            continue
        if num not in ice.get(teams[team], {}):
            # Only an absent shift row can be weaker than an earlier reading.
            # This is not participation evidence and never enters a packet.
            if unreported is not None:
                unreported[f"nhl:nhl:{pid}"] = (team, position, totals[pid], first[pid])
            continue
        seconds, whole, shifts = ice[teams[team]][num]
        if seconds == 0 and first[pid]:
            continue
        evidence[f"nhl:nhl:{pid}"] = (team, position, totals[pid], whole, shifts, seconds, first[pid])
    return evidence


def active(eid):
    # Verified layouts cover regular-season NHL reports.
    return bool(re.fullmatch(r"nhl:nhl:20[0-9]{2}02[0-9]{4}", eid))


def collect(game, client, pair=None, unreported=None):
    """Use only the official game links, validated against the original game identifier."""
    checked, links, ice = None, {}, {}
    try:
        gid, season = str(game["id"]), str(game["season"])
        require(active("nhl:nhl:" + gid) and game["gameType"] == 2
                and season == gid[:4] + str(int(gid[:4]) + 1))
        if pair is None:
            base = f"https://api-web.nhle.com/v1/gamecenter/{gid}/"
            pair = json.loads(client.get(base + "play-by-play")), json.loads(client.get(base + "right-rail"))
        feed, rail = pair
        # These two sources can already contradict an old shot count even
        # when a subsequent time-on-ice report fails to load.
        checked = _shots(game, feed, rail)
        for side, letter in (("home", "H"), ("away", "V")):
            url = f"https://www.nhl.com/scores/htmlreports/{season}/T{letter}{gid[4:]}.HTM"
            require(rail["gameReports"]["toi" + side.title()] == url)
            links[side] = url
    except HTTPError as exc:
        if getattr(exc.response, "status_code", None) not in (400, 404, 410):
            raise
    except (ValueError, TypeError, KeyError, AttributeError, IndexError, OverflowError):
        pass
    if checked is None:
        return {}
    # Check each validated link at most once. A missing home report cannot
    # hide an away correction. Always propagate source holds immediately.
    for side, url in links.items():
        try:
            parser = _Rows()
            parser.feed(client.get(url))
            parser.close()
            ice[side] = _ice(parser.rows, game, side)
        except HTTPError as exc:
            if getattr(exc.response, "status_code", None) not in (400, 404, 410):
                raise
        except (ValueError, TypeError, KeyError, AttributeError, IndexError, OverflowError):
            pass
    proof = _join(checked, ice, unreported)
    if len(ice) != 2:
        # A single side may disqualify a prior reading. It cannot supply a
        # fresh observation. Keep the extra details only for comparison.
        if unreported is not None:
            unreported.update(proof)
        # Retain only the game-level play sequence for detecting corrections.
        # The empty mapping authorizes no new period facts.
        proof.clear()
    if not proof and unreported is not None and not unreported:
        # All reported identities conflict. Explicit rejections distinguish
        # this case from a complete outage with no checked information.
        unreported.update({f"nhl:nhl:{pid}": None for pid in checked[1]})
    return proof


def unchanged(box, prior, check):
    """Compare every available fact. A prior packet still needs its original box."""
    if not check or not box or status(box, prior) is None:
        return False
    played, total, shifts, pos = prior["context"]["first_period"]
    shots = prior["stats"].get(FIELD, 0)
    if len(check) == 4:
        return check == (box["team"], pos, total, shots)
    return (len(check) == 7 and abs(box["stats"]["minutes"] * 60 - check[3]) < .00001
            and check == (box["team"], pos, total, check[3], shifts, played, shots))


def add(fact, box, proof):
    if not proof:
        return
    team, position, total, seconds, shifts, played, shots = proof
    s, ctx = box["stats"], box["context"]
    if (box["team"] == team and ctx.get("role") == "skater" and ctx.get("position") == position
            and type(s.get("minutes")) in (int, float) and abs(s["minutes"] * 60 - seconds) < .00001
            and seconds >= 1 and shifts > 0 and type(s.get("shots_on_goal")) in (int, float)
            and type(s.get("shifts")) in (int, float)
            and total == s["shots_on_goal"] and shifts == s["shifts"]):
        fact["context"]["first_period"] = [played, total, shifts, position]
        if played:
            fact["stats"][FIELD] = shots


def packet(fact):
    """Validate the optional extension without expanding any full-game model's stat list."""
    proof = fact.get("context", {}).get("first_period")
    if (not isinstance(proof, list) or len(proof) != 4 or fact.get("sport") != "nhl"
            or fact.get("source") != "nhl" or not active(fact.get("event_id", ""))
            or not re.fullmatch(r"nhl:nhl:[1-9][0-9]{0,19}", fact.get("player_id", ""))):
        return False
    played, total, shifts, pos = proof
    if (not all(_count(v) for v in proof[:3]) or not 0 < shifts <= 180
            or played > 1200 or total > 200 or pos not in ("C", "D", "L", "R")):
        return False
    value = fact["stats"].get(FIELD)
    return (_count(value) and value <= total) if played else FIELD not in fact["stats"]


def status(box, fact):
    """The generic split reader already checks base binding, known time and both team IDs."""
    if not packet(fact):
        return
    played, total, shifts, pos = fact["context"]["first_period"]
    stats, ctx = box["stats"], box["context"]
    if (type(stats.get("shots_on_goal")) not in (int, float)
            or type(stats.get("shifts")) not in (int, float) or not 0 < shifts == stats.get("shifts")
            or total != stats.get("shots_on_goal")
            or box["source"] != "nhl" or ctx.get("role") != "skater"
            or pos != ctx.get("position")
            or type(stats.get("minutes")) not in (int, float) or not max(played, 1) <= stats["minutes"] * 60 + .00001 <= 86400):
        return
    return fact["stats"][FIELD] if played else "void"



def scoring(game, evidence):
    """Compare the official scoring summary to first-period play-by-play.
    An unavailable or conflicting scoring log cannot invalidate verified shots.
    """
    if not getattr(evidence, "scoring", None):
        return None
    try:
        gid, start, plays, roster = evidence.scoring
        require((game["id"], game["startTimeUTC"]) == (gid, start))
        teams = {game[side]["abbrev"]: game[side]["id"] for side in ("homeTeam", "awayTeam")}
        first = (g for g in game["goals"] if g["period"] == 1)
        counts = {}
        for goal, (time, team, scorer, a1, a2) in zip(first, plays, strict=True):
            require(goal["timeInPeriod"] == time and teams[goal["teamAbbrev"]] == team
                    and goal["playerId"] == scorer and isinstance(goal["assists"], list))
            ids = [scorer] + [a["playerId"] for a in goal["assists"]]
            # Some GameCenter plays omit assist IDs. In that case the official
            # scoring summary still supplies IDs and must reconcile to each box.
            if a1 is not None or a2 is not None:
                require(_count(a1) and (a2 is None or _count(a2))
                        and ids[1:] == ([a1, a2] if a2 is not None else [a1]))
            for i, pid in enumerate(ids):
                require(_count(pid) and pid and roster[pid][0] == team)
                shifts = evidence.get(f"nhl:nhl:{pid}")
                require(shifts is None or shifts[5] > 0)
                counts.setdefault((team, str(pid)), [0, 0])[int(i > 0)] += 1
        return counts
    except (KeyError, ValueError, TypeError, AttributeError, IndexError):
        return None


def add_score(fact, box, values):
    """Require positive verified first-period ice and the final player's own scoring totals."""
    if not packet(fact) or not fact["context"]["first_period"][0]:
        return
    s = box["stats"]
    g, a = s.get("goals"), s.get("assists")
    if not all(type(v) in (int, float) and 0 <= v <= 200 and int(v) == v for v in (g, a)):
        return
    goals, assists = values
    shots = fact["stats"][FIELD]
    if (goals > shots or not 0 <= g - goals <= fact["context"]["first_period"][1] - shots
            or assists > a or type(s.get("points")) not in (int, float) or s["points"] != g + a):
        return
    fact["context"]["first_period_score"] = [int(g), int(a)]
    fact["stats"].update(zip(SCORE_FIELDS, (goals, assists, goals + assists)))


def score_packet(fact):
    """Optional atomic addition, independent of old shots-only packets."""
    pair = fact.get("context", {}).get("first_period_score")
    if not (isinstance(pair, list) and len(pair) == 2 and packet(fact)):
        return False
    stats = fact["stats"]
    goals, assists, points = (stats.get(field) for field in SCORE_FIELDS)
    shots = stats.get(FIELD)
    return (all(_count(v) for v in (*pair, shots, goals, assists, points))
            and goals <= shots and 0 <= pair[0] - goals <= fact["context"]["first_period"][1] - shots
            and assists <= pair[1] <= 200 and points == goals + assists)


def period_value(box, fact, stat):
    """The caller checks as-of time and box revision. Missing period evidence stays unknown."""
    if not all(isinstance(row, dict) and isinstance(row.get("stats"), dict)
               and isinstance(row.get("context"), dict) for row in (box, fact)):
        return None
    if stat not in ("shots_on_goal", *SCORING) or any(
            box.get(k) != fact.get(k) for k in ("event_id", "player_id", "team", "opponent", "source")):
        return None
    shots = status(box, fact)
    if stat == "shots_on_goal" or shots is None or shots == "void":
        return shots
    if not score_packet(fact):
        return None
    g, a = fact["context"]["first_period_score"]
    if all(type(box["stats"].get(k)) in (int, float) and box["stats"][k] == v
           for k, v in (("goals", g), ("assists", a), ("points", g + a))):
        return fact["stats"]["first_period:" + stat]
