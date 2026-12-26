"""Resumable GitHub-only acquisition of missing CFB/NHL research stats.

Read final game ids from preserved history. Never create new games, copy play
descriptions to disk, or change the tables used to fit and settle forecasts.
"""
import json
from collections import defaultdict, Counter
from datetime import datetime, timezone, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from requests import HTTPError

from . import history_capacity, nhl_first_period, settle, splits, store, source_archive
from .archive import save
from .collect import Client
from .identity import instant


def _inventory(path, sport, at):
    # The store is local to this sport's isolated runner. Only final full-game
    # boxes can authorize the next fetch. Corrections re-open a previous game.
    lower=(at-timedelta(days=370)).isoformat()
    sport_id = "cfb:espn:" if sport=="cfb" else "nhl:nhl:"
    condition = "sport=? AND scope='full_game' AND start>=? AND start<? AND observed<=?"
    args = (sport,lower,at.isoformat(),at.isoformat())
    with source_archive.view(path,"history",condition,args,start_from=lower) as db:
        result=db.execute("SELECT event,MAX(start),MAX(observed) FROM observations WHERE "+condition+
                          " GROUP BY event ORDER BY MAX(start) DESC,event LIMIT 5000",args).fetchall()
    return [(e,start,seen) for e,start,seen in result if e.startswith(sport_id) and e[len(sport_id):].isdigit()]


def _football(eid, client):
    mid=eid.split(":")[-1]
    a=json.loads(client.get("https://site.api.espn.com/apis/site/v2/sports/football/college-football/summary?event="+mid))
    b=json.loads(client.get("https://sports.core.api.espn.com/v2/sports/football/leagues/college-football/"
                            f"events/{mid}/competitions/{mid}/plays?limit=500"))
    if str(a["header"]["id"])!=mid:raise ValueError("unexpected football game")
    return a,b


def _faceoffs(day,client):
    """NHL's per-game report caps pages at 100 even with a larger limit.
    Require the complete day in a stable order before using any faceoff values.
    """
    from urllib.parse import urlencode
    sort=[dict(property=k,direction="ASC") for k in ("gameId","playerId")]
    result=defaultdict(list)
    last=(0,0)
    total=None
    for offset in range(0,600,100):
        params=urlencode(dict(isAggregate="false",isGame="true",start=offset,limit=100,
                              sort=json.dumps(sort),cayenneExp=f'gameDate="{day}"'))
        doc=json.loads(client.get("https://api.nhle.com/stats/rest/en/skater/faceoffwins?"+params))
        if total is None:
            total=doc.get("total")
        data=doc.get("data")
        if (type(total) is not int or not 0<=total<=600 or doc.get("total")!=total
                or not isinstance(data,list) or len(data)!=min(100,total-offset)):
            raise ValueError("incomplete faceoff report")
        for r in data:
            key=(r["gameId"],r["playerId"])
            if not all(type(k) is int for k in key) or key<=last or r["gameDate"]!=day:
                raise ValueError("invalid faceoff report")
            last=key
            result["nhl:nhl:"+str(r["gameId"])].append(r)
        if offset+len(data)==total:
            return result
    raise ValueError("faceoff report overflow")


def _keep_period(path, eid, facts, at):
    """Skip only exact, weaker rereads during a period-report outage.

    Never copy earlier values into a new observation. A corrected game,
    changed box binding, or changed full-game fact must still supersede it.
    """
    prior = {r["player_id"]: r for r in settle.event_rows(path, "nhl", eid, at)
             if r["scope"] == splits.SCOPE and nhl_first_period.packet(r)}
    updates = []
    for fact in facts:
        row = prior.get(fact["player_id"])
        if (row and row["context"]["base"] == fact["context"]["base"]
                and {k:v for k,v in row["stats"].items() if k != nhl_first_period.FIELD} == fact["stats"]):
            continue
        updates.append(fact)
    return updates


def batch(sport, day, root, *, max_details=4, client=None, clock=None):
    if sport not in splits.KEYS or not 1<=max_details<=6:
        raise ValueError("invalid split collector")
    clock = clock or (lambda:datetime.now(timezone.utc))
    at=clock()
    path=Path(root)/sport/"history.db"
    folder=path.parent/"splits"
    cursor=folder/"progress.json"
    if not path.exists():
        return dict(sport=sport,cycle_complete=True,stored=0,new_rows=0,status_detail="no_official_history")
    events=_inventory(path,sport,at)
    state=json.loads(cursor.read_text()) if cursor.exists() else {}
    if not isinstance(state,dict):raise ValueError("invalid split cursor")
    valid={e for e,_,_ in events}
    state={e:t for e,t in state.items() if e in valid}
    pending=defaultdict(list)
    eastern=ZoneInfo("America/New_York") if sport=="nhl" else None
    # New finals and corrected boxes retain priority over parser catch-up.
    # Reopen old failures first, then previously partial game logs, once.
    if sport=="cfb":
        def priority(e):
            old=state.get(e[0],{})
            if old.get("revision")!=e[2]:
                return 0
            if old.get("quarter_proof")==2 and old.get("scorer_proof")==1:
                return 3
            return 1 if not old.get("verified") else 2
        events.sort(key=priority)
    # A first-period backfill cannot outrank a new or corrected full-game result.
    def current(e):
        old = state.get(e[0]) or {}
        return (old.get("revision") == e[2] and old.get("checked_faces")
                and old.get("next", 0) > at.timestamp())
    if sport == "nhl":
        events.sort(key=lambda e: bool(current(e)))
    for eid,start,rev in events:
        old=state.get(eid) or {}
        checked_stat=old.get("checked_faces") if sport=="nhl" else (old.get("quarter_proof")==2 and old.get("scorer_proof")==1)
        if sport == "nhl" and nhl_first_period.active(eid) and not old.get("period_checked"):
            checked_stat = False
        if old.get("revision")==rev and old.get("next",0)>at.timestamp() and checked_stat:
            continue
        key=instant(start).astimezone(eastern).date().isoformat() if eastern else eid
        pending[key].append((eid,start,rev))
    client=client or Client(max_details*(2 if sport=="cfb" else 7))
    total=0
    attempted=0
    reasons=Counter()
    for key,batch in list(pending.items())[:max_details]:
        if (clock()-at).total_seconds()>75:break
        if sport == "nhl" and getattr(client, "remaining", 7) < 7:
            break  # reserve a complete index and its original faceoff budget
        absent=False
        scores={}
        gamecenter, periods = {}, {}
        try:
            if sport=="cfb":
                a,b=_football(key,client)
            else:
                data=json.loads(client.get("https://api-web.nhle.com/v1/score/"+key))
                if data["currentDate"]!=key or not isinstance(data["games"],list):
                    raise ValueError("bad hockey score index")
                for game in data["games"]:
                    k="nhl:nhl:"+str(game["id"])
                    if k in scores or game["gameDate"]!=key:raise ValueError("ambiguous hockey index")
                    scores[k]=game
                try:
                    faces=_faceoffs(key,client)
                except HTTPError as exc:
                    if getattr(exc.response,"status_code",None)!=400:
                        raise
                    # Two index calls and at most four game calls per page.
                    # Leave other games unvisited so the next pass resumes them.
                    from .nhl_draws import fallback
                    if len(batch)>2:
                        pending[key+"-deferred"]=batch[2:]
                        batch=batch[:2]
                    faces=fallback(batch,scores,client,gamecenter=gamecenter)
                # No new calls on a member request. The background collector
                # stays within its existing absolute request and wall budgets.
                for event in batch:
                    eid = event[0]
                    if eid not in scores or not nhl_first_period.active(eid):
                        continue
                    cost = 2 if eid in gamecenter else 4
                    if (getattr(client, "remaining", 0) < cost or (clock() - at).total_seconds() > 65):
                        break
                    periods[eid] = nhl_first_period.collect(scores[eid], client, gamecenter.get(eid))
        except HTTPError as exc:
            if getattr(exc.response,"status_code",None) not in (404,410):
                raise  # shared source holds include 403, 429 and Retry-After
            absent=True
        checked=clock()
        at_iso=checked.isoformat()
        for eid,start,rev in batch:
            reason=None
            if sport == "nhl" and not absent and eid in scores and nhl_first_period.active(eid) and eid not in periods:
                # Keep any existing verified period until its own box changes.
                # Resume this game on the next pass without resetting its cursor.
                pending[key+"-period"] = True
                if current((eid, start, rev)) or ((state.get(eid) or {}).get("period_checked")
                                                  and (state.get(eid) or {}).get("revision") == rev):
                    continue
            try:
                boxes=settle.event_rows(path,sport,eid,at_iso)
                if absent or (sport=="nhl" and eid not in scores):
                    reason="unlisted"
                    facts=[]
                elif sport=="cfb":
                    facts=splits.football(a,b,boxes,at_iso)
                else:
                    facts=splits.hockey(scores[eid],boxes,at_iso,faces.get(eid,()),first_period=periods.get(eid))
                    if facts and not any("full_game:faceoffs_won" in x["stats"] for x in facts):
                        reason="faceoffs_pending"
                        reasons[reason]+=1
            except (KeyError,ValueError,TypeError,IndexError,AttributeError):
                reason="unverified_feed"
                facts=[]
            if facts:
                destination = folder / "history.db"
                updates = facts
                if (sport == "nhl" and eid in periods and not periods[eid]
                        and (state.get(eid) or {}).get("revision") == rev and destination.exists()):
                    updates = _keep_period(destination, eid, facts, at_iso)
                if updates:
                    total += store.append(destination, updates, max_mb=history_capacity.split_limit(destination, sport))
            else:
                reason=reason or "unreconciled"
                reasons[reason]+=1
            # Prioritize new finals. Recheck fresh results for late changes and
            # retry incomplete old results without monopolizing the queue.
            age=(checked-instant(start)).total_seconds()
            delay=(3*3600 if age<172800 else 86400) if reason else (
                12*3600 if age<259200 else 30*86400)
            state[eid]={"revision":rev,"next":checked.timestamp()+delay,"verified":len(facts),
                        "reason":reason,"checked":at_iso,"checked_faces":sport=="nhl","checked_longest":sport=="cfb"}
            if sport=="cfb":
                state[eid]["quarter_proof"]=2
                state[eid]["scorer_proof"]=1
            elif absent or eid not in scores:
                # The index cannot supply a report for an unlisted game.
                # Observe the retry delay above, even on a migrated cursor.
                state[eid]["period_checked"] = True
            elif eid in periods:
                state[eid]["period_checked"] = True
                if not any("first_period" in f["context"] for f in facts):
                    reasons["period_pending"] += 1
                    state[eid]["next"] = checked.timestamp() + (6 * 3600 if age < 172800 else 86400)
        save(cursor,state)
        attempted+=1
    return dict(sport=sport,cycle_complete=attempted>=len(pending),new_rows=total,pages=attempted,
                queued_pages=len(pending)-attempted,source_games=len(events),verified_games=sum(
                    1 for r in state.values() if r["verified"]),deferred=dict(reasons),
                deferred_total=sum(1 for r in state.values() if not r["verified"]))
