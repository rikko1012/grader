"""Match a current CoD map to earlier player history only.

Never put active games in the upcoming catalog or in pregame facts. The live
index has no lineup. Require both the earlier complete official lineup and
exact agreement with all eight players on the current book. No current game
stats, scores, grade or point estimate are used.
"""
from datetime import timedelta
import os
from pathlib import Path

from . import facts
from .cod_delayed import _read
from .identity import instant, key, team_keys


def _number(value):
    if not isinstance(value,(int,str)) or isinstance(value,bool):
        raise ValueError("id")
    v = str(value)
    if not v.isascii() or not v.isdigit() or v[0]=="0" or len(v)>12:
        raise ValueError("id")
    return v


def _summary(m):
    mid = _number(m["id"])
    tournament = _number(m["event_id"])
    start = m["datetime"]
    instant(start)
    if m["status"]!="live":
        raise ValueError("inactive")
    teams=[]
    for n in ("1","2"):
        team=m["team"+n]
        tid=_number(m["team_"+n+"_id"])
        name=team["name"]
        if (_number(team["id"])!=tid or _number(team["event_id"])!=tournament
                or not isinstance(name,str) or not key(name) or len(name)>100):
            raise ValueError("team")
        teams.append([tid, name])
    if teams[0][0]==teams[1][0]:
        raise ValueError("one team")
    return mid,dict(start=start,tournament=tournament,teams=teams)


def current(page):
    """Extract only event clock and participants from the existing request."""
    if os.environ.get("SPORTS_COD_ACTIVE_HISTORY","1")!="1":
        return {}
    result = None
    try:
        for q in page.get('trpcState',{}).get('json',{}).get('queries',[]):
            if (q.get('queryKey') or [[]])[0][-1:]!=['fetchLiveMatches']:
                continue
            rows=q["state"]["data"]
            if not isinstance(rows,list) or len(rows)>32:
                return {}
            found={}
            for m in rows:
                mid, info = _summary(m)
                if mid in found:
                    return {}
                found[mid]=info
            if result is not None and result!=found:
                return {}
            result=found
    except (IndexError,TypeError,ValueError,KeyError,OverflowError,AttributeError):
        return {}
    return result or {}


def modes(rows, event, pid, cutoff):
    """Optional same-title context when the exact position has no observations."""
    import math
    grouped = {}
    seen = set()
    for g in rows:
        ctx=g.get("context") or {}
        n=ctx.get("map_position")
        k=(g["event_id"],n)
        value=(g.get("stats") or {}).get("kills")
        mode=ctx.get("mode")
        if (g["event_id"]==event["id"] or g.get("source")!="breakingpoint"
                or g.get("player_id")!=pid or not g["event_id"].startswith("cod:breakingpoint:")
                or type(n)is not int or not 1<=n<=9 or g["scope"]!="map"+str(n)
                or ctx.get("title_id")!=event["context"]["title_id"] or not ctx.get("completed")
                or instant(g["known_at"])>instant(cutoff) or instant(g["start"])>=instant(cutoff)
                or type(value) not in (float,int) or not math.isfinite(value) or value<0
                or not isinstance(mode,str) or not 1<=len(mode)<=44):
            continue
        if k in seen:
            return []
        seen.add(k)
        grouped.setdefault(mode,[]).append((instant(g["start"]),g["event_id"],value))
    out=[]
    for name, games in sorted(grouped.items()):
        recent=sorted(games,reverse=True)[:10]
        out.append([name,len(recent),round(sum(r[2]for r in recent)/len(recent),1)])
    return out[:6]


def binding(directory, event, roster, now, fact_at):
    """Confirm an active series and its pre-existing roster after a delayed start."""
    if os.environ.get("SPORTS_COD_ACTIVE_HISTORY","1")!="1":
        return
    try:
        root=Path(directory)/"upcoming"
        index=_read(root/"index.json")
        mid=_number(event["id"].removeprefix("cod:breakingpoint:"))
        check=instant(index["observed_at"])
        active=index["current"]
        item=active[mid]
        source=_read(root/(mid+".json"))
        seen=instant(source["event"]["observed_at"])
        scheduled,official=instant(event["start"]),instant(item["start"])
        teams={_number(t["id"]):team_keys(event,t) for t in event["teams"]}
        if (not now-timedelta(minutes=10)<=check<=now or not isinstance(index["ids"],list)
                or mid in index["ids"] or mid in index["pending_teams"]
                or not scheduled<=seen<=check or not instant(fact_at)<=seen
                or not scheduled<=official<=now or now-scheduled>timedelta(hours=4)
                or event["id"]!="cod:breakingpoint:"+mid or source.get("error") or source.get("pending_teams")
                or facts.content(source["event"])!=event or facts.content(source["players"])!=roster
                or any(instant(p["observed_at"])!=seen for p in source["players"])
                or item["tournament"]!=_number(event["context"]["tournament_id"])
                or len(teams)!=2 or len(item["teams"])!=2 or {t for t,n in item["teams"]}!=set(teams)
                or any(key(name) not in teams[t] for t,name in item["teams"])
                or sum({t for t,n in x["teams"]}==set(teams) for x in active.values())!=1):
            return
        return source["event"]["observed_at"]
    except (OSError,TypeError,ValueError,KeyError,AttributeError,IndexError,RecursionError,OverflowError):
        return
