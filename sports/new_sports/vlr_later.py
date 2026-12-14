"""Recover *previous* Valorant results for later PrizePicks maps.

The platform posts individual maps as separate events with later locks.
The VLR upcoming list drops a series at live. Bind to a single archived
pregame roster only for the card. No projection, settlement, or slip identity.
"""
import hashlib
import json
import math
import os
import sqlite3
import time
from collections import defaultdict
from contextlib import closing
from datetime import timedelta
from functools import lru_cache
from pathlib import Path

from . import research, store
from .identity import instant, key

_PREFIX = "valorant:vlr:"
_BOOK = "valorant:prizepicks:"


def _catalog(directory, now, deadline):
    # Use the bounded local source tail, ignoring historical archives. The
    # event and roster do not change on every poll. Do not require both to
    # be written within a few hours or infer a roster from today's results.
    path = Path(directory) / "pregame.db"
    latest = defaultdict(dict)
    if not path.is_file():
        return latest
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True, timeout=.04)) as c:
        c.set_progress_handler(lambda: int(time.monotonic() >= deadline), 512)
        tail = c.execute(
            "SELECT object_id, kind, known_at, digest, substr(payload,1,32769) FROM facts "
            "WHERE sport='valorant' AND known_at>=? AND known_at<=? ORDER BY id DESC LIMIT 1025",
            ((now-timedelta(days=14)).isoformat(), now.isoformat()))
        for i, (eid, kind, stamp, digest, raw) in enumerate(tail):
            if i >= 1024 or time.monotonic() >= deadline:
                return {}  # Cannot exclude a competing event.
            if kind in latest[eid]:
                continue
            if len(raw)>32768 or hashlib.sha256(raw.encode()).hexdigest()!=digest:
                return {}
            latest[eid][kind] = instant(stamp), json.loads(raw)
    return latest


def _pair(o):
    return frozenset((key(o.get("team")), key(o.get("opponent"))))


def _match(group, catalog, now):
    """Require 10 unique book players, both full team names, no rematch."""
    sample = group[0]["offer"]
    pair = _pair(sample)
    slot = instant(sample["start"])
    scope = sample["scope"]
    if "" in pair or len(pair)!=2 or not now < slot:
        return None
    if scope not in ("map2","map3","map4","map5"):
        return None
    possible = []
    for eid, facts in catalog.items():
        if "event" not in facts:
            continue
        when, e = facts["event"]
        ts = instant(e["start"])
        if abs((ts-slot).total_seconds())>86400:
            continue
        teams = {key(t["aliases"][0]):t["id"] for t in e["teams"]}
        if set(teams)==pair:
            possible.append((eid, facts, e, ts, teams, when))
    if len(possible)!=1:
        return None
    eid, facts, e, ts, teams, when = possible[0]
    if (not eid.startswith(_PREFIX) or not eid[len(_PREFIX):].isdigit() or e["id"]!=eid
            or e["source"]!="vlr" or e["sport"]!="valorant" or e["status"]!="scheduled"
            or len(e["teams"])!=2 or len(set(teams.values()))!=2 or not all(teams.values())
            or e["context"].get("best_of") not in (3,5)
            or int(scope[3:])>e["context"]["best_of"] or "roster" not in facts
            or not when < ts <= now or not 0 < (slot-ts).total_seconds() <= 6*3600):
        return None
    seen, players = facts["roster"]
    if (seen>=ts or len(players)!=10 or len({p["id"] for p in players})!=10
            or any(sum(p["team_id"]==tid for p in players)!=5 for tid in teams.values())):
        return None
    roster = {}
    for p in players:
        who = (p["team_id"],key(p["name"]))
        if (who in roster or not who[1] or p["sport"]!="valorant" or p["event_id"]!=eid
                or not p["id"].startswith(_PREFIX) or not p["id"][len(_PREFIX):].isdigit()):
            return None
        roster[who] = p["id"]
    linked = {}
    for row in group:
        o = row["offer"]
        bid = o["player_id"]
        if (o["sport"]!="valorant" or _pair(o)!=pair or instant(o["start"])!=slot
                or scope!=o["scope"] or o.get("platform")!="prizepicks"
                or not bid.startswith(_BOOK) or not bid[len(_BOOK):].isdigit()
                or instant(o["observed_at"])>now):
            return None
        tid, opp = teams[key(o["team"])], teams[key(o["opponent"])]
        pid = roster.get((tid,key(o["player"])))
        if (not pid or (bid in linked and linked[bid][0]!=pid)
                or any((row.get("link") or {}).get(k,v)!=v for k,v in
                       (("player_id",pid),("event_id",eid),("team_id",tid),("opponent_id",opp)))
                or "forecast" in row or row.get("identity") or row.get("source_lock")):
            return None
        linked[bid] = (pid,tid,opp)
    if len(linked)!=10 or len({p[0] for p in linked.values()})!=10:
        return None
    return e, linked


def _summary(prior, stat):
    # A separate context item. These maps can never enter positional L10.
    recent = []
    for g in prior:
        statval = g["stats"].get(stat)
        rounds = g["stats"].get("rounds")
        if (type(statval) in (float,int) and math.isfinite(statval) and statval>=0
                and type(rounds) in (int,float) and 0<rounds<200):
            recent.append((statval,rounds))
    recent = recent[:10]
    if not recent:
        return None
    return {"count":len(recent), "avg":sum(x for x,_ in recent)/len(recent),
            "per_round":sum(x for x,_ in recent)/sum(y for _,y in recent)}


def _prior(g, pid, eid, cut):
    return (g["source"]=="vlr" and g["sport"]=="valorant" and g["player_id"]==pid
            and g["event_id"].startswith(_PREFIX) and g["event_id"]!=eid
            and instant(g["start"])<cut and instant(g["known_at"])<cut and instant(g["observed_at"])<cut
            and g["context"].get("completed") is True and g["scope"] in ("map1","map2","map3","map4","map5")
            and g["context"].get("map_position")==int(g["scope"][3:]))


def attach(directory, rows, as_of, room, seconds):
    if (os.environ.get("SPORTS_VLR_LATER","1")=="0" or room < 256 or seconds<=0
            or not (directory/"history.db").is_file()):
        return 0
    from .member_research import _against
    now = instant(as_of)
    deadline = time.monotonic()+min(2.0,seconds)
    groups = defaultdict(list)
    for r in rows:
        o = r["offer"]
        if o.get("platform")=="prizepicks" and str(o.get("event_id")).startswith(_BOOK):
            groups[o["event_id"]].append(r)
    if not any(len(g)>=10 and g[0]["offer"]["scope"] in ("map2","map3","map4","map5") for g in groups.values()):
        return 0
    try:
        catalog = _catalog(directory,now,deadline)
    except (OSError, ValueError, TypeError, sqlite3.Error):
        return 0
    if not catalog:
        return 0
    added = 0
    with store.history_batch() as history:
        @lru_cache(maxsize=24)
        def earlier(pid, eid, start):
            cut = instant(start)
            batch = history(directory/"history.db","valorant",pid,200,as_of=start)
            return sorted((g for g in batch if _prior(g,pid,eid,cut)),
                          key=lambda x:(instant(x["start"]),x["scope"]), reverse=True)

        for group in groups.values():
            if room<256 or time.monotonic()>=deadline:
                break
            try:
                match = _match(group,catalog,now)
                if not match:
                    continue
                e, linked = match
                eid, start = e["id"],e["start"]
                for row in group:
                    if room<256 or time.monotonic()>=deadline:
                        return added
                    o = row["offer"]
                    if ("research_log" in row or o["stat"] not in research.MARKETS["valorant"]
                            or not row.get("no_forecast") or not (row.get("quote") or {}).get("fresh")):
                        continue
                    pid,tid,opp = linked[o["player_id"]]
                    prior = earlier(pid,eid,start)
                    idx = int(o["scope"][3:])
                    exact = research.card(prior, "valorant",pid,o["stat"],o["line"],o["scope"],
                                          positions=(idx,), before=start,known_by=start,game_limit=20)["games"]
                    patch = {}
                    if exact:
                        games = [[g["event_id"],g["start"],g.get("opponent"),g["value"]] for g in exact]
                        if len({g[0] for g in games})!=len(games):
                            continue
                        patch["research_log"] = {"player_id":pid, "event_id":eid, "stat":o["stat"],
                                                 "scope":o["scope"], "games":games, "pregame_at":start,
                                                 "series_start":start, "active_series":True}
                        proof = {"source":"vlr","event_id":eid,"team_id":tid,"opponent_id":opp}
                        meetings = [g for g,raw in zip(games,exact) if _against(raw,proof,{})][:10]
                        if meetings:
                            patch["meetings"] = meetings
                    summary = _summary(prior,o["stat"])
                    if summary:
                        patch["vlr_prior"] = dict(summary, before=start, athlete=pid, event=eid,
                            book_event=o["event_id"], offer_id=o["offer_id"], player_id=o["player_id"],
                            stat=o["stat"], scope=o["scope"])
                    needed = len(json.dumps(patch,ensure_ascii=True,allow_nan=False).encode())+16
                    if patch and needed<=room and time.monotonic()<deadline:
                        row.update(patch)
                        room-=needed
                        added+=int(bool(exact))
            except (KeyError, IndexError, ValueError, TypeError, AttributeError, OSError, sqlite3.Error):
                continue
    return added
