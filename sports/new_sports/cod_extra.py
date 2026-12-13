"""Exact point-only CoD research markets. No winner, payout or grade is inferred."""
import json
from collections import defaultdict
from datetime import datetime,timezone

from . import cod_slots, identity


def completed(records, tournament, checked):
    """The series score, not the number of rows on file, proves how many maps were played."""
    out={}
    for m in records:
        if (m.get("status")!="complete" or m.get("deleted_at") or str(m.get("event_id"))!=str(tournament)
                or not str(m.get("id","")).isdigit() or not m.get("completed_at")):
            continue
        a,b=m.get("team_1_score"),m.get("team_2_score")
        x,y=m.get("team_1_id"),m.get("team_2_id")
        best=m.get("best_of")
        if (best not in (3,5,7,9) or not all(type(n) is int and n>=0 for n in (a,b))
                or not x or not y or x==y or a==b or max(a,b)!=best//2+1
                or m.get("winner_id")!=(x if a>b else y)):
            continue
        if not identity.instant(m["datetime"]) < identity.instant(m["completed_at"]) <= identity.instant(checked):
            continue
        key="cod:breakingpoint:"+str(m["id"])
        if key in out:
            raise ValueError("duplicate tournament result")
        out[key]=dict(n=a+b,best_of=best,teams=[x,y],start=m["datetime"],checked=checked,
                      tournament=tournament)
    return out


def refresh(directory, tournament, client):
    """No more than one small tournament roll-up per entity cycle. Never use it as a quote."""
    from .archive import save
    from .history import cod_page
    if not str(tournament).isdigit():
        return
    file=directory/"series-scores.json"
    current=read_scores(directory)
    if current and any(str(r.get("tournament"))==str(tournament) and
                       0 <= datetime.now(timezone.utc).timestamp()-identity.instant(r["checked"]).timestamp()<3600
                       for r in current.values()):
        return
    page=cod_page(client.get(f"https://breakingpoint.gg/events/{tournament}"))
    if not isinstance(page.get("matches"),list):
        raise ValueError("missing tournament matches")
    checked=datetime.now(timezone.utc).isoformat()
    replacements=completed(page["matches"],tournament,checked)
    keep={k:v for k,v in current.items() if str(v["tournament"])!=str(tournament)}
    keep.update(replacements)
    save(file,dict(sorted(keep.items(),key=lambda kv:kv[1]["checked"],reverse=True)[:2000]))


def read_scores(directory):
    try:
        path=directory/"series-scores.json"
        if path.stat().st_size>1024*1024:return {}
        value=json.loads(path.read_text())
        return value if isinstance(value,dict) else {}
    except (OSError,ValueError):
        return {}


def partners(o,offers,swaps,events,players,at,memo):
    """Both names must be individually listed and bound to one exact team, event and book time."""
    names=[identity.key(x) for x in o["player"].split(" + ")]
    if len(set(names))!=2 or "" in names or len(names)!=2:
        return None
    proofs={}
    for one in offers:
        if (one["stat"]!="kills" or one["scope"]!=o["scope"] or one["variant"]!="standard"
                or one["player_id"]==o["player_id"]
                or any(one.get(k)!=o.get(k) for k in ("sport","platform","event_id","start","team","opponent"))):
            continue
        n=identity.key(one["player"])
        if n not in names:continue
        r=swaps.get(cod_slots.person(one)) or identity.resolve(one,events,players,now=at,memo=memo)
        if not r["resolved"] or n in proofs:return None
        proofs[n]=r
    if len(proofs)!=2:return None
    a,b=map(proofs.get,names)
    if a["player_id"]==b["player_id"] or any(a[k]!=b[k] for k in ("event_id","team_id","opponent_id","source_start")):
        return None
    return dict(a,partner=b["player_id"])


def card(o,proof,prior,title,at,scores):
    """Sum both teammates' first two maps. K/D always uses totals over the exact period."""
    combo=o["stat"]=="combo_kills"
    if not ((combo and o["scope"]=="maps1_2") or
            (o["stat"]=="kd_ratio" and o["scope"] in ("map3","series"))):
        return []
    players=[proof["player_id"]]+([proof["partner"]] if combo else [])
    rows=defaultdict(dict)
    bad=set()
    now=identity.instant(at)
    for pid in players:
        for g in prior(pid):
            c=g.get("context") or {}
            eid=g["event_id"]
            pos=c.get("map_position")
            if (g["sport"]!="cod" or g["source"]!="breakingpoint" or g["player_id"]!=pid
                    or eid==proof["event_id"] or not c.get("completed") or c.get("title_id")!=title
                    or not isinstance(pos,int) or g["scope"]!=f"map{pos}" or not 1<=pos<=9
                    or not identity.instant(g["start"])<now or identity.instant(g["known_at"])>now):
                continue
            if (pos,pid) in rows[eid]:
                bad.add(eid)
            rows[eid][pos,pid]=g
    games=[]
    for eid, obs in rows.items():
        if eid in bad:continue
        positions=[1,2] if combo else [3]
        if o["scope"]=="series":
            t=scores.get(eid)
            if not t or identity.instant(t["checked"])>now:continue
            positions=list(range(1,t["n"]+1))
            if len(obs)!=len(positions):continue
        if any((i,pid) not in obs for i in positions for pid in players):
            continue
        gs=[obs[i,pid] for i in positions for pid in players]
        g=gs[0]
        if not g["team"] or not g["opponent"] or g["team"]==g["opponent"]:continue
        if any(len({x[k] for x in gs})!=1 for k in ("start","opponent","team")):continue
        if any(not x["context"].get("map_id") for x in gs):continue
        if any(len({obs[i,pid]["context"].get("map_id") for pid in players})!=1 for i in positions):
            continue
        if o["scope"]=="series" and (set(t["teams"])!={g["team"],g["opponent"]}
                or identity.instant(t["start"])!=identity.instant(g["start"])
                or any(x["context"].get("best_of")!=t["best_of"] for x in gs)):
            continue
        fields=("kills",) if combo else ("kills","deaths")
        nums=[x["stats"].get(k) for x in gs for k in fields]
        if any(type(n) not in (int,float) or n<0 or not float(n).is_integer() for n in nums):
            continue
        value=sum(x["stats"]["kills"] for x in gs)
        if not combo:
            deaths=sum(x["stats"]["deaths"] for x in gs)
            if not deaths:continue
            value=value/deaths
        games.append(dict(event_id=eid,start=g["start"],opponent=g["opponent"],context=g["context"],value=value))
    return sorted(games,key=lambda g:g["start"],reverse=True)
