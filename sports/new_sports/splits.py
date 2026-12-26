"""Independent player research facts. No changes to fitted populations or settlements.

The official scoring log and the final box must refer to the same athlete,
event, teams and time. Only append a new, separately versioned observation.
A revised underlying box invalidates the old split until rechecked.
"""
import hashlib
import json
from collections import Counter, defaultdict
from math import isfinite
import re

from offer_contracts import nhl_market, pp_final
from .identity import instant


SCOPE = "verified_splits_v1"
ANYTIME = "full_game:pp_anytime_td"
KEYS = {
    "cfb": {("full_game", "first_td_scorer"), ("full_game", "rush_rec_td"), ("full_game", "longest_completion")} |
           {(scope, stat) for scope in ("q1", "first_half") for stat in (
               "pass_yds", "pass_td", "rush_yds", "rush_td", "rec", "rec_yds", "rec_td")},
    "nhl": {("full_game", "faceoffs_won"), ("full_game", "first_goal_scorer"), ("full_game", "power_play_points")},
}
FIXED = {"nhl": ("goals","assists","pp_goals","minutes","points"),
         "cfb": ("pass_att","pass_cmp","pass_yds","pass_td","rush_att","rush_yds","rush_td","rec","rec_yds","rec_td")}
RETURNS = {"Punt Return Touchdown":"punt_return_td", "Kickoff Return Touchdown":"kick_return_td"}


def supported(sport, offer):
    if offer.get("stat") == pp_final.ANY:
        return (sport == "cfb" and offer.get("sport", sport) == sport
                and offer.get("platform") == pp_final.PP and offer.get("scope") == "full_game")
    if sport == "nhl" and offer.get("stat") == nhl_market.STAT:
        return (offer.get("platform") == "prizepicks" and offer.get("scope") == "full_game"
                and offer.get("sport", sport) == sport)
    if sport == "nhl" and offer.get("scope") == "first_period":
        return (offer.get("platform") == "underdog" and offer.get("stat") == "shots_on_goal"
                and offer.get("sport", sport) == sport)
    return (offer["scope"], offer["stat"]) in KEYS.get(sport, ())


def whole(x):
    return type(x) in (int, float) and isfinite(x) and int(x) == x


def binding(row):
    """Normalise identical box scores from two captures of the same source."""
    stats = [row["stats"].get(k) for k in FIXED[row["sport"]]]
    if row["sport"] == "cfb" and any(k in row["stats"] for k in RETURNS.values()):
        # Preserve the existing binding for boxes without return entries.
        stats.extend(row["stats"].get(k) for k in ("punt_returns","punt_return_td","kick_returns","kick_return_td"))
    evidence = [row[k] for k in ("sport","source","event_id","player_id","scope","team","opponent")]
    evidence.extend([instant(row["start"]).isoformat(), [float(v) if v is not None else None for v in stats]])
    return hashlib.sha256(json.dumps(evidence, allow_nan=False, separators=(",",":")).encode()).hexdigest()


def _detail(base, stats, at):
    assert stats and all((tuple(k.split(":")) in KEYS[base["sport"]] or
                          base["sport"] == "cfb" and k == ANYTIME) and whole(v) for k,v in stats.items())
    row = {k:base[k] for k in ("sport","source","event_id","player_id","team","opponent","start")}
    row.update(scope=SCOPE, stats=stats, observed_at=at, known_at=at,
               context={"completed":True,"base":binding(base)})
    return row


def anytime_packet(row):
    """A full official scoring ledger is required even when its result is zero."""
    result = row["stats"].get(ANYTIME)
    conventional = row["stats"].get("full_game:rush_rec_td", 0)
    return (row.get("sport") == "cfb" and row.get("source") == "espn" and row.get("scope") == SCOPE
            and all(isinstance(row.get(k), str) and re.fullmatch(r"cfb:espn:[1-9][0-9]{0,19}", row[k])
                    for k in ("event_id", "player_id"))
            and row["context"].get("pp_td_proof") == "espn.scorer.1"
            and whole(result) and whole(conventional) and 0 <= conventional <= result <= 30)


def _boxes(rows, sport, eid, start, at):
    if not start or instant(start) >= instant(at):
        return
    source = "nhl" if sport=="nhl" else "espn"
    seen = set()
    for r in rows:
        pid = r["player_id"]
        if (r["sport"] != sport or r["source"] != source or r["scope"] != "full_game"
                or r["event_id"] != f"{sport}:{source}:{eid}" or not pid.startswith(f"{sport}:{source}:")
                or not pid.rsplit(":",1)[1].isdigit() or instant(r["start"]) != instant(start)
                or instant(r["known_at"]) > instant(at) or r["context"].get("completed") is not True
                or r["context"].get("did_not_play") or not r.get("team") or not r.get("opponent")):
            continue
        if pid in seen:
            raise ValueError("multiple player boxes for same final")
        seen.add(pid)
        yield pid.rsplit(":",1)[1], r


def _skater_parts(row, split):
    """Every skater count is explicit. Power-play assists require the separate official scoring log."""
    stats, ctx = row["stats"], row["context"]
    if (row["source"] != "nhl" or ctx.get("role") != "skater" or ctx.get("position") not in ("C", "L", "R", "D")
            or not re.fullmatch(r"nhl:nhl:[1-9][0-9]{0,19}", row["event_id"])
            or not re.fullmatch(r"nhl:nhl:[1-9][0-9]{0,19}", row["player_id"])
            or not row["team"] or not row["opponent"] or row["team"] == row["opponent"]
            or type(stats.get("minutes")) not in (int, float) or not 1 <= stats["minutes"] * 60 <= 24 * 3600):
        return
    pp = split["stats"].get("full_game:power_play_points")
    raw = [pp if k == "power_play_points" else stats.get(k) for k, _ in nhl_market.PP_SKATER]
    if (not all(whole(v) for v in raw + [stats.get("pp_goals"), stats.get("points")])
            or stats["points"] != stats["goals"] + stats["assists"]
            or not 0 <= stats["pp_goals"] <= stats["goals"]
            or not stats["pp_goals"] <= pp <= stats["pp_goals"] + stats["assists"]):
        return
    parts = list(map(int, raw))
    if nhl_market.score(parts) is not None:
        return parts


def games(sport, offer, proof, boxes, detail, at, *, include_void=False, _pairs=None, pp_research=False):
    """Read a bounded set of already-imported facts. Never request data from a member call."""
    if pp_research:
        from offer_contracts import nhl_period
        if sport != "nhl" or include_void or not nhl_period.target(offer, proof, at):
            return []
    elif not supported(sport,offer):
        return []
    field = offer["scope"] + ":" + offer["stat"]
    who = proof["player_id"]
    cutoff = instant(at)
    before = min(cutoff, instant(offer["start"]), instant(proof["source_start"]))
    def valid(row, scope):
        return (row["sport"]==sport and row["player_id"]==who and row["scope"]==scope
                and row["event_id"]!=proof["event_id"] and row["context"].get("completed") is True
                and not row["context"].get("did_not_play") and instant(row["start"])<before
                and instant(row["known_at"])<=cutoff)
    # Only the worker passes a one-player slot. Reuse the verified source
    # pairs for adjacent markets on the very same immutable reader pages.
    # Every period, stat, void rule and score is still evaluated below.
    key = (sport, who, proof["event_id"], at, offer["start"], proof["source_start"])
    if _pairs and _pairs[0] == key and _pairs[1] is boxes and _pairs[2] is detail:
        indexed, matched = _pairs[3:]
    else:
        indexed = {x["event_id"]: x for x in boxes if valid(x, "full_game")}
        matched = []
        for x in detail:
            r = indexed.get(x["event_id"])
            if (not r or not valid(x,SCOPE) or x["context"].get("base") != binding(r)
                    or instant(r["start"]) != instant(x["start"]) or
                    any(r[k]!=x[k] for k in ("source","team","opponent"))):
                continue
            matched.append((r, x))
        if _pairs is not None:
            _pairs[:] = [key, boxes, detail, indexed, matched]
    found = {}
    for r, x in matched:
        parts = None
        if offer["stat"] == pp_final.ANY:
            if not anytime_packet(x):
                continue
            v = x["stats"][field]
        elif sport == "nhl" and offer["stat"] == nhl_market.STAT:
            parts = _skater_parts(r, x)
            if not parts:
                continue
            v = nhl_market.score(parts)
        elif sport == "nhl" and offer["scope"] == "first_period":
            from . import nhl_first_period
            v = (nhl_first_period.period_value(r, x, offer["stat"]) if pp_research
                 else nhl_first_period.status(r, x))
            if v == "void" and include_void:
                if x["event_id"] in found:
                    return []
                found[x["event_id"]] = dict(event_id=r["event_id"], start=r["start"], void=True,
                                            known_at=max(r["known_at"], x["known_at"], key=instant))
                continue
            if v is None:
                continue
        else:
            v=x["stats"].get(field)
        if not parts and (not whole(v) or (offer["stat"].endswith("_scorer") and v not in (0,1))):
            continue
        if not offer["stat"].endswith("_yds") and offer["stat"]!="longest_completion" and v<0:
            continue
        if x["event_id"] in found:
            return []
        found[x["event_id"]]=dict(event_id=r["event_id"],start=r["start"],opponent=r["opponent"],
                                    context=r["context"],value=v)
        if parts:
            found[x["event_id"]]["parts"] = parts
        found[x["event_id"]]["known_at"] = max(r["known_at"], x["known_at"], key=instant)
    if sport=="cfb" and offer["stat"]=="longest_completion":
        # Keep direct source values whenever a box includes this field. On
        # correction it always has precedence over a previously derived split.
        for eid,r in indexed.items():
            if r.get("source")!="espn" or "longest_completion" not in r["stats"]:continue
            found.pop(eid,None)
            v=r["stats"]["longest_completion"]
            if whole(v) and r["stats"].get("pass_cmp",1)>0:
                found[eid]=dict(event_id=eid,start=r["start"],opponent=r["opponent"],
                                context=r["context"],value=v,known_at=r["known_at"])
    return sorted(found.values(), key=lambda g:instant(g["start"]), reverse=True)


def faceoffs(game, rows):
    """Per-game NHL skater table. Require balanced wins and losses, per team."""
    home,away=game["homeTeam"],game["awayTeam"]
    teams={home["abbrev"]:home["id"],away["abbrev"]:away["id"]}
    if len(teams)!=2 or len(set(teams.values()))!=2:
        return {}
    wins,losses,counts=Counter(),Counter(),{}
    for r in rows:
        if (r.get("gameId")!=game["id"] or r.get("gameDate")!=game["gameDate"]
                or r.get("gamesPlayed")!=1 or not whole(r.get("playerId")) or r["playerId"]<=0
                or (r.get("teamAbbrev"),r.get("opponentTeamAbbrev")) not in
                ((home["abbrev"],away["abbrev"]),(away["abbrev"],home["abbrev"]))):
            return {}
        w,l,n=r.get("totalFaceoffWins"),r.get("totalFaceoffLosses"),r.get("totalFaceoffs")
        if not all(whole(v) and v>=0 for v in (w,l,n)) or w+l!=n:
            return {}
        pid=str(r["playerId"])
        if pid in counts:
            return {}
        tid=teams[r["teamAbbrev"]]
        counts[pid]=(tid,w)
        wins[tid]+=w
        losses[teams[r["opponentTeamAbbrev"]]]+=l
    if wins!=losses or not sum(wins.values()):
        return {}
    return {(tid,pid):n for pid,(tid,n) in counts.items()}


def hockey(game, rows, at, report=(), *, first_period=None):
    """Power-play points require the scorer AND assists, excluding shootout attempts."""
    if game.get("gameState") not in ("FINAL","OFF"):
        return []
    goals=game.get("goals")
    outcome=(game.get("gameOutcome") or {}).get("lastPeriodType")
    if not isinstance(goals,list) or not goals or outcome not in ("REG","OT","SO"):
        return []
    home,away=game["homeTeam"],game["awayTeam"]
    teams={home["abbrev"]:home["id"],away["abbrev"]:away["id"]}
    if len(teams)!=2 or len(set(teams.values()))!=2:
        return []
    total=[0,0]
    points=defaultdict(Counter)
    first=None
    last=None
    for g in goals:
        segment=g["periodDescriptor"]
        if segment.get("periodType")=="SO" and outcome=="SO":
            continue
        period=g["period"]
        if (not whole(period) or period<1 or period!=segment.get("number")
                or segment.get("periodType")!=("REG" if period<=3 else "OT")
                or (period>3 and outcome=="REG") or str(g.get("timeInPeriod",""))>"20:00"
                or not re.fullmatch(r"[0-2]\d:[0-5]\d",str(g.get("timeInPeriod","")))):
            return []
        tm=(period,g["timeInPeriod"])
        if last and tm<last:return []
        last=tm
        team=teams.get(g["teamAbbrev"])
        if not team or not g.get("playerId") or g.get("strength") not in ("ev","pp","sh"):
            return []
        total[int(team==away["id"])]+=1
        if total!=[g["homeScore"],g["awayScore"]]:
            return []
        ids=[g["playerId"]]+[a.get("playerId") for a in g["assists"]]
        if not all(ids) or len(set(ids))!=len(ids) or len(ids)>3:
            return []
        if first is None:first=(team,str(ids[0]))
        for n,pid in enumerate(ids):
            p=points[(team,str(pid))]
            p["goals" if n==0 else "assists"]+=1
            if g["strength"]=="pp":
                p["power_play_points"]+=1
                if n==0:p["pp_goals"]+=1
    final=[home["score"],away["score"]]
    if outcome=="SO":
        if total[0]!=total[1] or sorted(final)!=[total[0],total[1]+1]:
            return []
    elif total!=final:
        return []
    out=[]
    wins=faceoffs(game,report)
    if first_period:
        from . import nhl_first_period
        proof = getattr(first_period, "scoring", None)
        if proof and proof[:2] != (game["id"], game["startTimeUTC"]):
            first_period = None
        scoring = nhl_first_period.scoring(game, first_period)
    for pid,b in _boxes(rows,"nhl",game["id"],game["startTimeUTC"],at):
        if b["context"].get("role")!="skater" or set(teams.values())!={b["team"],b["opponent"]}:
            continue
        stats=b["stats"]
        if not (stats.get("minutes") or 0)>0:continue
        key=(b["team"],pid)
        tally=points[key]
        if (any(stats.get(k)!=tally[k] for k in ("goals","assists","pp_goals")) or
                stats.get("points")!=tally["goals"]+tally["assists"]):
            continue
        vals={"full_game:power_play_points":tally["power_play_points"]}
        if key in wins:
            vals["full_game:faceoffs_won"]=wins[key]
        if first is not None:
            vals["full_game:first_goal_scorer"]=int(key==first)
        row = _detail(b, vals, at)
        if first_period:
            nhl_first_period.add(row, b, first_period.get(b["player_id"]))
            if scoring is not None:
                nhl_first_period.add_score(row, b, scoring.get(key, (0, 0)))
        out.append(row)
    return out


_FOOTBALL = {
    "pass": ("pass_att","pass_cmp","pass_yds","pass_td"),
    "rec": ("rec","rec_yds","rec_td"),
    "rush": ("rush_att","rush_yds","rush_td"),
}
_PREFIX = r"https?://sports\.core\.api\.espn\.com/v2/sports/football/leagues/college-football/"


def _path(obj):
    return str((obj or {}).get("$ref","")).split("?")[0]


def _roles(play, event, sides, *, roster_ids=None):
    roles=defaultdict(set)
    for row in play.get("participants",[]):
        key=row.get("type")
        if key not in ("passer","receiver","rusher","scorer"):
            continue
        ref=re.fullmatch(_PREFIX+r"seasons/\d{4}/athletes/(\d+)", _path(row.get("athlete")))
        if not ref:
            raise ValueError("missing athlete identity")
        pid=ref[1]
        if not row.get("statistics") and key=="receiver" and (play.get("type") or {}).get("text")=="Pass Incompletion":
            continue
        # A non-scoring play can mention a reserve absent from the official
        # player boxes. Exclude that role only. Never manufacture an identity,
        # skip a bad reference, or infer a missing scorer on a touchdown.
        if ("statistics" not in row and roster_ids is not None and pid not in roster_ids
                and play.get("scoringPlay") is False and key != "scorer"):
            continue
        stat=re.fullmatch(_PREFIX+event+r"/competitors/(\d+)/roster/"+pid+r"/statistics/\d+",
                          _path(row.get("statistics")))
        if not stat or stat[1] not in sides:
            raise ValueError("wrong roster or game")
        roles[key].add((stat[1],pid))
    if any(len(a)!=1 for a in roles.values()):
        raise ValueError("ambiguous play participant")
    return {k:next(iter(v)) for k,v in roles.items()}


def football(summary, page, rows, at):
    """Verify an ordered, complete official feed. No play descriptions or inferred roles.

    Count only categories that reconcile to the named player's full-game box.
    A quarter without a catch is counted only after every reception in the game
    was matched to a later period. Do not select the sample on a quarter hit.
    """
    head=summary["header"]
    if len(head["competitions"])!=1:
        return []
    comp=head["competitions"][0]
    eid=str(head["id"])
    event=f"events/{eid}/competitions/{eid}"
    teams={str(t["id"]): t for t in comp["competitors"]}
    plays=page["items"]
    if (not eid.isdigit() or str(comp["id"])!=eid or comp["status"]["type"].get("completed") is not True
            or len(teams)!=2 or len({t["team"]["abbreviation"] for t in teams.values()})!=2
            or not re.fullmatch(_PREFIX+event+"/plays",_path(page))
            or page.get("pageCount")!=1 or page.get("pageIndex")!=1 or not plays
            or not 0<len(plays)==page.get("count")<=500
            or (plays[-1].get("type") or {}).get("text")!="End of Game"):
        return []
    if any(int(t["score"])!=plays[-1][t["homeAway"]+"Score"] for t in teams.values()):
        return []
    order=[q["period"]["number"] for q in plays]
    if any(not whole(i) or i<1 for i in order) or order!=sorted(order) or not {1,2,3,4}.issubset(order):
        return []
    # ESPN uses both "End Period" and "End of Half" after Q2. Require
    # exactly the closing play of the quarter, followed by the next period.
    boundaries={a["period"]["number"]:(a.get("type") or {}).get("text")
                for a,b in zip(plays,plays[1:]) if b["period"]["number"]==a["period"]["number"]+1}
    if boundaries.get(1)!="End Period" or boundaries.get(2) not in ("End Period","End of Half"):
        return []
    rows=list(rows)
    roster_ids={str(r.get("player_id","")).rsplit(":",1)[-1] for r in rows}
    scoring=summary.get("scoringPlays")
    if not isinstance(scoring,list) or [str(x["id"]) for x in scoring]!=[str(p["id"]) for p in plays if p.get("scoringPlay")]:
        return []
    score_index={str(x["id"]):x for x in scoring}
    first=None
    first_kind=None
    returns=defaultdict(Counter)
    totals=defaultdict(lambda:defaultdict(Counter))
    scoring_tds=Counter()
    all_tds=Counter()
    scoring_ok=True
    longest={}
    seen=set()
    for p in plays:
        play_id=str(p["id"])
        if (not play_id.isdigit() or play_id in seen
                or not re.fullmatch(_PREFIX+event+"/plays/"+play_id,_path(p))
                or type(p.get("scoringPlay")) is not bool
                or p["scoringPlay"]!=(p.get("scoreValue") in (2,3,6))):
            return []
        seen.add(play_id)
        q=p["period"]["number"]
        kind=(p.get("type") or {}).get("text","")
        if kind=="Penalty" and not p["scoringPlay"]:continue
        roles=_roles(p,event,teams,roster_ids=roster_ids)
        passer,receiver,rusher=(roles.get(k) for k in ("passer","receiver","rusher"))
        if p["scoringPlay"]:
            result=score_index[play_id]
            if (result["period"]["number"]!=q or result["homeScore"]!=p["homeScore"] or
                    result["awayScore"]!=p["awayScore"] or
                    (result["scoringType"]["abbreviation"]=="TD")!=(p["scoreValue"]==6)):
                return []
        who=None
        td=p["scoreValue"]==6
        if td:
            who=roles.get("scorer")
            if not who or who[0]!=str(result["team"]["id"]):return []
            # PP pays the official scorer on every type of TD, including
            # returns and recoveries. A contradictory passing credit is held.
            if ((who == passer and who not in (receiver, rusher))
                    or (kind == "Passing Touchdown" and who != receiver)
                    or (kind == "Rushing Touchdown" and who != rusher)):
                scoring_ok=False
            all_tds[who]+=1
            if first is None:
                first, first_kind = who, kind
            if kind in RETURNS:
                returns[who][RETURNS[kind]] += 1
            if who in (receiver,rusher):
                scoring_tds[who]+=1
        yards=p.get("statYardage")
        if not whole(yards):continue
        if kind=="Sack" and passer:
            rusher=passer
        elif kind.startswith("Fumble") and "sackedBy" in {v.get("type") for v in p.get("participants",[])}:
            rusher=passer
        if rusher and (kind in ("Rush","Rushing Touchdown","Sack") or kind.startswith("Fumble")):
            totals[rusher][q].update(rush_att=1,rush_yds=yards,rush_td=int(td and who==rusher))
        elif passer and receiver and (kind in ("Pass Reception","Passing Touchdown") or kind.startswith("Fumble")):
            if passer[0]!=receiver[0]:return []
            passed=int(td and who==receiver)
            longest[passer]=max(longest.get(passer,yards),yards)
            totals[passer][q].update(pass_att=1,pass_cmp=1,pass_yds=yards,pass_td=passed)
            totals[receiver][q].update(rec=1,rec_yds=yards,rec_td=passed)
        elif passer and kind in ("Pass Incompletion","Interception","Pass Interception Return","Interception Return Touchdown"):
            totals[passer][q]["pass_att"]+=1

    out=[]
    abbreviations={t["team"]["abbreviation"]:k for k,t in teams.items()}
    for pid,b in _boxes(rows,"cfb",eid,comp["date"],at):
        team=abbreviations.get(b["team"])
        opponent=abbreviations.get(b["opponent"])
        if not team or not opponent or team==opponent or str(b["context"].get("opponent_id") or opponent)!=opponent:
            continue
        key=(team,pid)
        quarters=totals.get(key) or {}
        box=b["stats"]
        game=Counter()
        for parts in quarters.values():game.update(parts)
        vals={}
        for fields in _FOOTBALL.values():
            if not game[fields[0]] or any(box.get(k)!=game[k] for k in fields):
                continue
            # A completion needs a receiver and the SAME passer whose four
            # official game totals reconcile. No catches is not a zero-yard pass.
            if (fields==_FOOTBALL["pass"] and key in longest and
                    box.get("longest_completion",longest[key])==longest[key]):
                vals["full_game:longest_completion"]=longest[key]
            for period,limit in (("q1",1),("first_half",2)):
                for field in fields:
                    if (period,field) in KEYS["cfb"]:
                        vals[period+":"+field]=sum(c[field] for i,c in quarters.items() if i<=limit)
        # A recorded rush, pass attempt or reception proves action. A return
        # or recovery TD is itself a relevant stat under the special-teams
        # exception. Missing offensive boxes alone never establish a zero.
        attempts = ("rush_att", "pass_att", "rec")
        action = ((any(game[k] > 0 and whole(box.get(k)) and box[k] > 0 for k in attempts)
                   and all(not game[k] or whole(box.get(k)) for k in attempts))
                  or all_tds[key] > scoring_tds[key])
        if not vals and not action:continue
        # Only a game's actual TD scorer can receive a TD. A passing QB is not credited.
        # A missing box category is never assumed zero: require the complete scoring
        # feed to agree with every category the box does provide.
        if all((s in box and box[s]==game[s]) or (s not in box and game[s]==0)
               for s in ("rush_td","rec_td")) and game["rush_td"]+game["rec_td"]==scoring_tds[key]:
            # The score ledger independently confirms touchdowns, even
            # when a sack or a return keeps yardage from reconciling.
            # Only add period TDs when that category is explicit in the
            # athlete's official box and has at least one recorded attempt.
            for field,attempt in ((("rush_td","rush_att"), ("rec_td","rec")) if vals else ()):
                if not (whole(box.get(attempt)) and box[attempt]>0 and whole(box.get(field))
                        and game[attempt]>0 and box[field]==game[field]):
                    continue
                for period,limit in (("q1",1),("first_half",2)):
                    if (period,field) in KEYS["cfb"]:
                        vals[period+":"+field]=sum(c[field] for i,c in quarters.items() if i<=limit)
            if vals:
                vals["full_game:rush_rec_td"]=scoring_tds[key]
            return_ok = all(field not in box or box[field] == returns[key][field] for field in RETURNS.values())
            if scoring_ok and return_ok:
                # Underdog CFB First TD includes the actual returner on a
                # first special-teams score. Rushing + receiving stays separate.
                if first is not None and (vals or key == first and first_kind in RETURNS):
                    vals["full_game:first_td_scorer"]=int(key==first)
                vals[ANYTIME]=all_tds[key]
        if vals:
            fact = _detail(b,vals,at)
            if ANYTIME in vals:
                fact["context"]["pp_td_proof"] = "espn.scorer.1"
            out.append(fact)
    return out
