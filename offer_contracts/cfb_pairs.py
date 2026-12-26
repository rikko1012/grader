"""One PP two-player yardage quote, two exact ESPN participants."""
import re
from datetime import datetime

from .new_sports_prices import digest, rid
from .pp_final import PP, pregame, source_id


LABELS = {"combo_rush_yds":"Rush Yards (Combo)", "combo_rec_yds":"Receiving Yards (Combo)",
          "combo_pass_yds":"Pass Yards (Combo)"}
BY_LABEL = {v:k for k,v in LABELS.items()}
SINGLE = {k:k[6:] for k in LABELS}
ATTEMPT = {"combo_rush_yds":"rush_att", "combo_rec_yds":"rec", "combo_pass_yds":"pass_att"}
KEYS = ("player_id","player","role","team","team_name","opponent","opponent_name")
PAIR = re.compile(r"cfb:espn-pair:([1-9][0-9]{0,14})-([1-9][0-9]{0,11})\+([1-9][0-9]{0,14})-([1-9][0-9]{0,11})")


def slots(o):
    """Use the posted name/team order and the source's reverse opponent order."""
    if (o.get("sport") != "cfb" or o.get("platform") != PP or o.get("stat") not in LABELS
            or o.get("label") != LABELS[o["stat"]] or o.get("scope") != "full_game" or o.get("variant") != "standard"
            or not all(isinstance(o.get(k),str) and o[k] for k in ("team","opponent","player"))
            or not all(re.fullmatch(r"cfb:prizepicks:[1-9][0-9]{0,19}", str(o.get(k))) for k in ("event_id","player_id"))
            or not isinstance(o.get("teams"),list) or len(o["teams"]) != 2 or len(set(o["teams"])) != 2):
        return
    names = o["player"].split(" + ")
    clubs = o["team"].split("/")
    if len(clubs) == 1:
        clubs *= 2
    if (len(names)!=2 or len(clubs)!=2 or names[0]==names[1] or any(not n or n != n.strip() or "+" in n for n in names)
            or any(t not in o["teams"] for t in clubs)):
        return
    opponents = [next(t for t in o["teams"] if t != club) for club in clubs]
    if o["opponent"] != "/".join(opponents) and not (clubs[0] == clubs[1] and o["opponent"] == opponents[0]):
        return
    return list(zip(names,clubs,opponents))


def individuals(o):
    specs = slots(o)
    duo = o.get("pair")
    if not specs or not isinstance(duo, list) or len(duo) != 2:
        return
    out, ids = [], {o["player_id"]}
    for values, slot in zip(duo,specs):
        if not isinstance(values,list) or len(values) != len(KEYS):
            return
        fields = dict(zip(KEYS,values))
        if (not re.fullmatch(r"cfb:prizepicks:[1-9][0-9]{0,19}", str(fields["player_id"])) or fields["player_id"] in ids
                or not fields["role"] or (fields["player"],fields["team"],fields["opponent"]) != slot):
            return
        ids.add(fields["player_id"])
        out.append(dict(fields, sport="cfb",platform=PP,stat=SINGLE[o["stat"]],scope="full_game",teams=o["teams"],
                        start=o["start"],match=o["match"],event_id=o["event_id"]))
    return out


def members(key):
    m = PAIR.fullmatch(str(key))
    if m and m[1] != m[3]:
        return [("cfb:espn:"+m[1],m[2]), ("cfb:espn:"+m[3],m[4])]


def result_key(platform,event,key,stat,scope):
    return bool(platform == PP and source_id("cfb", event) and stat in LABELS and scope=="full_game" and members(key))


def seal(row, event, key, records):
    o = {k:v for k,v in row["offer"].items() if k != "observed_at"}
    return digest([row["row_id"],o,event,key,records])


def verified(row):
    try:
        o = row["offer"]
        stamp, event, key, records = row["pair_log"]
        pair = individuals(o)
        if (not pair or row["row_id"] != rid(o) or not pregame(row)
                or not result_key(o["platform"],event,key,o["stat"],o["scope"])
                or stamp != seal(row,event,key,records) or (row.get("link") or {}).get("event_id") != event
                or not isinstance(records,list) or len(records) != 2):
            return
        names = members(key)
        if (names[0][1] == names[1][1]) != (pair[0]["team"] == pair[1]["team"]):
            return
        return event, key, names, pair, records
    except (KeyError, TypeError, ValueError, IndexError, AttributeError, OverflowError):
        return


def bound(row,rec):
    proof = verified(row)
    if not proof:
        return
    event, key, ids, _, _ = proof
    try:
        o,p = row["offer"],rec["player"]
        m,q = rec["market"],rec["offer"]
        if (rec["sport"]=="cfb" and q["platform"]==PP and q["offer_id"]==row["row_id"]
                and (o["revision"],o["line"])==(q["revision"],q["line"])
                and (o["stat"],o["scope"],o["label"])==(m["stat"],m["period"],m["stat_label"])
                and m["line_type"]==o["variant"] and rec["event"]["teams"]==o["teams"]
                and (p["id"],p["name"],p["team"],p["opponent"])==(o["player_id"],o["player"],o["team"],o["opponent"])
                and (rec["event"]["id"],rec["event"]["start_utc"])==(event,o["start"])
                and rec.get("pair_verified")==[pid for pid,_ in ids]):
            return event,key
    except (TypeError,KeyError,AttributeError):
        return


def card(row, day):
    proof = verified(row)
    if not proof:
        return
    event, _, names, pair, records = proof
    try:
        o = row["offer"]
        through = datetime.fromisoformat(row["quote"]["evaluated_at"].replace("Z","+00:00"))
        before = datetime.fromisoformat(o["start"].replace("Z","+00:00"))
        if through >= before:
            return
        players, logs = [], []
        for (pid, _), person, rows in zip(names, pair, records):
            if not isinstance(rows, list) or not 0 < len(rows) <= 15:
                return
            recent, log, prior = [], {}, through
            for eid, start, observed, club, opponent, value in rows:
                dt = datetime.fromisoformat(start.replace("Z","+00:00"))
                known = datetime.fromisoformat(observed.replace("Z","+00:00"))
                if (not source_id("cfb",eid) or eid in log or eid == event or not dt < prior or not dt < known <= through
                        or not all(isinstance(t,str) and t for t in (club,opponent)) or club == opponent
                        or type(value) is not int or not -1500 <= value <= 1500):
                    return
                date = day(start,"cfb")
                if not date or date >= o["start"][:10] or recent and date >= recent[-1]["date"]:
                    return
                recent.append(dict(date=date,opponent=opponent,value=value))
                log[eid] = (dt,club,opponent,value,date)
                prior = dt
            players.append(dict(id=pid,name=person["player"],team=person["team"],games=recent[:5]))
            logs.append(log)
        games = []
        for eid, (at,team,opp,a,date) in logs[0].items():
            if eid not in logs[1]:
                continue
            when,club,rival,b,_ = logs[1][eid]
            if at != when or (team,opp) not in ((club,rival),(rival,club)):
                return
            if (team == club) != (players[0]["team"] == players[1]["team"]):
                continue
            games.append(dict(date=date,parts=[a,b],value=a+b))
            if len(games) == 10:
                break
        line = o["line"]
        return dict(platform=PP,stat=SINGLE[o["stat"]],period="full_game",line=line,source="ESPN final box scores",
                    players=players,common=games,over=sum(r["value"]>line for r in games),
                    under=sum(r["value"]<line for r in games),equal=sum(r["value"]==line for r in games))
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return
