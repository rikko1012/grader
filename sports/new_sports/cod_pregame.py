"""Previous-map evidence for a late PrizePicks map listing within one proven CoD fixture.

The platform keeps its event and athlete IDs but moves the *map* start time.
A completed or active series cannot be used to train or score one of its own maps.
This compact index only preserves pre-start team, fixture and roster proof.
"""
from collections import Counter
from functools import lru_cache
from pathlib import Path
import hashlib
import json
import os
import time

from .identity import instant, resolve
from . import cod_maps, cod_extra, discover, research, settle, store

NAME = "later-proof.json"
LIMIT = 512 * 1024


def enabled():
    return os.environ.get("SPORTS_COD_LATER_MAPS", "1") in ("1","true","on")


def encode(o):
    return json.dumps(o, ensure_ascii=True, sort_keys=True, allow_nan=False, separators=(",",":")).encode()


def signature(o):
    return [o[k] for k in ("player_id","player","team","opponent")]


def load(directory):
    path = Path(directory)/NAME
    try:
        with path.open("rb") as f:
            data=f.read(LIMIT+1)
        if len(data)>LIMIT:
            return {}
        packet = json.loads(data)
        saved = packet["anchors"]
        if (packet.get("v") == 1 and isinstance(saved,dict) and len(saved)<=32
                and hashlib.sha256(encode(saved)).hexdigest()==packet["checksum"]):
            return saved
    except (AttributeError, KeyError, OSError, TypeError, ValueError, RecursionError):
        pass
    return {}


def candidates(directory, doc, *, known=None):
    at = doc["built_at"]
    rows = [r for r in doc["rows"] if r["offer"]["platform"]=="prizepicks"
            and r["offer"]["sport"]=="cod" and r["offer"]["variant"]=="standard"
            and r["offer"]["stat"]=="kills" and r["offer"]["scope"] in ("map1","maps1_2")]
    if not rows:
        return {},set()
    events,players=known if known is not None else discover.load(directory,at)
    lookup={e["id"]:e for e in events}
    pending, bad, memo = {}, set(), {}
    deadline = time.monotonic()+1.0
    for row in rows:
        if time.monotonic()>deadline:
            return {},bad
        o=row["offer"]
        app=o["event_id"]
        binding=row.get("identity") or {}
        if "forecast" not in row:
            continue
        if row.get("source_lock") or row.get("inferred_roster"):
            bad.add(app)
            continue
        proof=resolve(o,events,players,now=at,memo=memo)
        if (settle.identity_problem(o,proof,at=at,max_age_s=21600) or proof["source"]!="breakingpoint"
                or proof.get("proof",{}).get("roster_basis") or proof["player_id"]!=binding.get("player_id")
                or proof["event_id"]!=binding.get("event_id")
                or instant(o["start"])!=instant(proof["source_start"]) or not instant(o["observed_at"])<=instant(at)<instant(o["start"])
                or instant(row["join"]["expires_at"])<=instant(at) or not o.get("player_id")
                or (instant(at)-instant(o["observed_at"])).total_seconds()>300
                or not o["event_id"].startswith("cod:prizepicks:") or not o["player_id"].startswith("cod:prizepicks:")):
            bad.add(app)
            continue
        event=lookup[proof["event_id"]]
        ctx=event["context"]
        if not ctx.get("title_id") or ctx.get("best_of") not in (3,5,7,9):
            bad.add(app)
            continue
        slim={k:event[k] for k in ("id","start","observed_at")}
        slim["teams"]=[{"id":t["id"]} for t in event["teams"]]
        slim["context"]={k:ctx[k] for k in ("best_of","title_id","draft") if ctx.get(k)}
        anchor=pending.setdefault(app, {"event":slim,"at":at,"people":{}})
        player=dict(id=proof["player_id"],team_id=proof["team_id"],event_id=proof["event_id"],
                    opponent=proof["opponent_id"],binding=signature(o))
        if anchor["event"]!=slim or anchor["people"].setdefault(o["player_id"],player)!=player:
            bad.add(app)
    ready={}
    for app,anchor in pending.items():
        people=anchor["people"]
        players=list(people.values())
        if (app not in bad and len(people)==8 and len({p["id"] for p in players})==8
                and sorted(Counter(p["team_id"] for p in players).values())==[4,4]):
            ready[app]=anchor
    return ready,bad


def remember(directory,doc,*,known=None):
    if not enabled() or doc.get("sport")!="cod":
        return
    if len(doc["rows"])>1500:
        return
    now=instant(doc["built_at"])
    anchors={k:a for k,a in load(directory).items() if (now-instant(a["event"]["start"])).total_seconds()<14400}
    new,bad=candidates(directory,doc,known=known)
    for app in bad:
        anchors.pop(app,None)
    for app,a in new.items():
        prev=anchors.get(app)
        if prev and (prev["event"]["id"]!=a["event"]["id"] or prev["people"]!=a["people"]):
            # Conflicting team or roster evidence invalidates the old proof.
            anchors.pop(app,None)
            continue
        anchors[app]=a
    if len(anchors)>32:
        anchors=dict(sorted(anchors.items(),key=lambda item:instant(item[1]["event"]["start"]))[:32])
    payload=encode(dict(v=1,anchors=anchors,checksum=hashlib.sha256(encode(anchors)).hexdigest()))
    if len(payload)>LIMIT:
        payload=encode(dict(v=1,anchors={},checksum=hashlib.sha256(encode({})).hexdigest()))
    if len(payload)<=LIMIT:
        tmp=Path(directory)/(NAME+".tmp")
        tmp.write_bytes(payload)
        os.replace(tmp, Path(directory)/NAME)


def attach(directory, rows, at, room, seconds, *, history=store.history):
    """Read a verified pregame anchor, never update it from a later map."""
    import history_point
    from .member_research import _against
    if not enabled() or seconds<=0 or room<256:
        return 0
    now=instant(at)
    end=time.monotonic()+min(seconds,1.5)
    saved=load(directory)
    if os.environ.get("SPORTS_COD_BOOK_CLOCK","1") in ("1","true","on"):
        from . import cod_book_clock
        import sqlite3
        try:
            recent=cod_book_clock.recover(directory, rows, now, end, saved)
        except (sqlite3.Error, OSError, KeyError, ValueError, TypeError):
            recent={}
        for app,a in recent.items():
            prev=saved.get(app)
            if a is None:
                saved.pop(app,None)
            elif not prev:
                saved[app]=a
            elif (a.get("late_roster_at") or prev["people"]!=a["people"] or prev["event"]["id"]!=a["event"]["id"]
                  or instant(prev["event"]["start"])!=instant(a["event"]["start"])):
                saved.pop(app)
    if not saved:
        return 0

    @lru_cache(maxsize=24)
    def prior(pid,cut,eid):
        # Both ordering clocks and the entire active event are excluded independently.
        return [g for g in history(Path(directory)/"history.db", "cod", pid,120,as_of=cut)
                if g["event_id"]!=eid and g["source"]=="breakingpoint" and g["player_id"]==pid
                and instant(g["known_at"])<=instant(cut) and instant(g["start"])<instant(cut)]

    @lru_cache(maxsize=4)
    def map_pool(app):
        a=saved[app]
        return cod_maps.predict(a["event"],list(a["people"].values()),
                                lambda pid:prior(pid,a["at"],a["event"]["id"]),a["at"])

    invalid=set()
    targets=[]
    for row in rows:
        if time.monotonic()>=end:
            return 0
        o=row["offer"]
        app=o["event_id"]
        if (app not in saved or o["sport"]!="cod" or o["variant"]!="standard"
                or o["platform"] not in ("prizepicks","underdog") or not app.startswith("cod:"+o["platform"]+":")):
            continue
        a=saved[app]
        if o["stat"] not in ("kills","kd_ratio"):
            continue
        p=a["people"].get(o["player_id"])
        if not p or p["binding"]!=signature(o) or any(
                (row.get("link") or row.get("identity") or {}).get(k,expected)!=expected
                for k,expected in (("player_id",p["id"]),("event_id",a["event"]["id"]))):
            invalid.add(app)
            continue
        if ("forecast" in row or "research_log" in row or row.get("source_lock")
                or "quote" not in row or not row["quote"].get("fresh")
                or instant(row["quote"]["observed_at"])!=instant(o["observed_at"])
                or instant(row["quote"]["evaluated_at"])!=now):
            continue
        event=a["event"]
        start=instant(event["start"])
        historical = a.get("from_facts") and a.get("late_roster_at")
        if not ((historical or instant(a["at"]) < start) and start <= instant(o["observed_at"]) <= now < instant(o["start"])
                and now < instant(row["quote"]["expires_at"])
                and (instant(o["start"])-start).total_seconds() <= 14400
                and (now-instant(o["observed_at"])).total_seconds() <= 300
                and (start-instant(a["at"])).total_seconds()<=1800):
            continue
        if (o["scope"] not in ("map2","map3","map4","map5","map6","map7","map8","map9")
                and not (a.get("from_facts") and (o["scope"] in ("map1","maps1_2")
                       or (o["scope"],o["stat"])==("series","kd_ratio")))):
            continue
        positions=() if o["scope"]=="series" else settle.positions(o["scope"])
        if (max(positions, default=0)>event["context"]["best_of"]
                or (o["stat"]=="kd_ratio" and positions not in ((3,),()))):
            continue
        targets.append((app,row,p,positions))
    scores = (cod_extra.read_scores(Path(directory)) if any(not t[-1] for t in targets) else {})
    added=0
    for app,row,p,positions in targets:
        if time.monotonic()>=end or room<256:
            break
        if app in invalid:
            continue
        a=saved[app]
        event=a["event"]
        title=event["context"]["title_id"]
        historical = a.get("from_facts") and a.get("late_roster_at")
        # A delayed roster identifies a player, never a pre-start prediction.
        pid,eid,cut=p["id"],event["id"],event["start"] if historical else a["at"]
        o=row["offer"]
        proof={"event_id":eid,"player_id":pid,"team_id":p["team_id"],"opponent_id":p["opponent"],
               "source":"breakingpoint"}
        if o["stat"]=="kd_ratio":
            results=cod_extra.card(o,proof,lambda who:prior(who,cut,eid),title,cut,scores)
        else:
            matched=[g for g in prior(pid,cut,eid)
                     if g["context"].get("map_position") in positions
                     and g["scope"]=="map"+str(g["context"]["map_position"])]
            results=research.card(matched,"cod",pid,o["stat"],o["line"],o["scope"],
                                  positions=positions,before=cut,known_by=cut,game_limit=120,
                                  context_filter={"title_id":title,"completed":True})["games"]
        games=[[g["event_id"],g["start"],g.get("opponent"),g["value"]] for g in results[:20]]
        if not games and o["stat"]=="kills" and positions and positions[0]>=6:
            # Map 7 in a final can be a player's first of this title. Do not
            # compare the line against different positions or previous titles.
            from .cod_active import modes
            split=modes(prior(pid,cut,eid),event,pid,cut)
            info={"by_mode":split, "period":o["scope"], "event":eid,
                  "athlete":pid,"player_id":o["player_id"],"before":cut,
                  "book_event":app, "offer_id":o["offer_id"]}
            size=len(encode(info))+24
            if split and size<=room and time.monotonic()<end:
                row["prior_modes"]=info
                room-=size
        if not games or len({g[0]for g in games})!=len(games):
            continue
        log={"player_id":pid,"event_id":eid,"stat":o["stat"],"scope":o["scope"],
             "games":games,"series_start":event["start"]}
        if historical:
            log.update(late_roster_at=historical,history_before=cut)
            if a.get("active_series"):
                log["active_series"] = True
        else:
            log["pregame_at"]=cut
            point=history_point.estimate(((g[0],g[1],g[3]) for g in games),eid,before=cut)
            if point and (not positions or max(positions)<=5):
                log["point"]=point
        patch={"research_log":log}
        meetings=[[g["event_id"],g["start"],g.get("opponent"),g["value"]] for g in results if _against(g,proof,{})][:10]
        if meetings:
            patch["meetings"]=meetings
        mix=[] if historical or not positions else [m for m in map_pool(app) if m["position"] in positions]
        if mix:
            if o["stat"]=="kills":
                mix=cod_maps.player_mix(mix,prior(pid,cut,eid),"kills",title,eid,cut)
            patch["map_mix"]=mix
        size=len(encode(patch))+8
        if size<=room and time.monotonic()<end:
            row.update(patch)
            added+=1
            room-=size
    return added
