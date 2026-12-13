"""Strict reciprocal start-slot proof for Call of Duty, independent of player projections.

A book and the tournament sometimes order two consecutive matches differently.
Never extend the single-match tolerance. Require all 16 exact players and both
complementary fixtures, then lock both offers at the earlier listed time.
"""
from collections import defaultdict
from .identity import instant, key, resolve


def person(o):
    return tuple(o.get(k) for k in ("event_id","start","player_id","player","team","opponent"))


def _candidate(books, events, players, now, *, series_start=False):
    event_id,start = books[0]["event_id"],books[0]["start"]
    platform=books[0]["platform"]
    prefix=f"cod:{platform}:"
    if not event_id.startswith(prefix) or instant(start)<=instant(now):
        return None
    people,teams={},set()
    for o in books:
        tag,opp=key(o["team"]),key(o["opponent"])
        pid=o["player_id"]
        if (not tag or not opp or tag==opp or not key(o.get("player"))
                or o["platform"]!=platform or not pid.startswith(prefix) or o.get("variant")!="standard"
                or not 0<=(instant(now)-instant(o["observed_at"])).total_seconds()<=300
                or pid in people and person(people[pid])!=person(o)):
            return None
        teams.update([tag,opp])
        people[pid]=o
    if len(people)!=8 or len(teams)!=2 or len({key(v["player"]) for v in people.values()})!=8:
        return None
    proof={}
    for o in people.values():
        r=resolve(o,events,players,now=now,start_tolerance_s=900 if series_start else 5400)
        if not r["resolved"] or r.get("source")!="breakingpoint" or r["proof"].get("roster_basis"):
            return None
        proof[person(o)]=r
    ids={r["event_id"] for r in proof.values()}
    if len(ids)!=1:return None
    eid=ids.pop()
    if not eid.startswith("cod:breakingpoint:"):return None
    src=[v for v in events if v["id"]==eid]
    if len(src)!=1:return None
    e=src[0]
    ctx=e["context"]
    if (not ctx.get("title_id") or not ctx.get("tournament_id") or ctx.get("best_of") not in (3,5,7,9)
            or abs((instant(e["start"])-instant(start)).total_seconds())!=(0 if series_start else 5400)):
        return None
    # No guessed roster, extra starter, reused tag, same-name rematch or conflicting alias.
    roster=[p for p in players if p.get("event_id")==eid and p.get("sport")=="cod"]
    if (len(roster)!=8 or any(p.get("roster_basis") for p in roster)
            or len({r["player_id"] for r in proof.values()})!=8
            or len({r["team_id"] for r in proof.values()})!=2):
        return None
    for t in e["teams"]:
        if sum(r["team_id"]==t["id"] for r in proof.values())!=4:return None
        aliases={key(a) for a in t["aliases"]}
        if len(teams & aliases)!=1:return None
        if any((key(k[4]) in aliases)!=(r["team_id"]==t["id"]) for k,r in proof.items()):return None
    if sum(1 for v in events if v.get('source')=='breakingpoint' and
           {t["id"] for t in v.get("teams",[])}=={t["id"] for t in e["teams"]} and
           abs((instant(v["start"])-instant(start)).total_seconds())<86400)!=1:
        return None
    return dict(platform=platform,book=event_id,source=eid,book_at=start,source_at=e["start"],
                title=ctx["title_id"],tournament=ctx["tournament_id"],proof=proof,
                teams=teams,ids={p["id"] for p in roster})


def third_map(offers, events, players, now):
    """Research only for PrizePicks' 0/20/40 minute map listings.

    Require a complete independently resolved first map, the same player's
    second-map offer and one event clock. A schedule alone never suffices.
    This helper is used only by member_research, never by the forecast path.
    """
    import os
    if os.getenv("SPORTS_COD_MAP_CLOCK_1213", "1") != "1":
        return {}
    groups = defaultdict(list)
    for o in offers:
        if o.get("sport") == "cod" and o.get("platform") == "prizepicks":
            groups[o.get("event_id")].append(o)
    out = {}
    for group in groups.values():
        try:
            first = [o for o in group if o.get("scope")=="map1" and o.get("stat")=="kills"
                     and o.get("variant")=="standard"]
            if not first or len({o["start"] for o in first}) != 1:
                continue
            base = _candidate(first, events, players, now, series_start=True)
            if not base:
                continue
            start = instant(base["source_at"])
            def confirmed(o, seconds):
                return (o.get("variant") == "standard" and 0 <= (instant(now) - instant(o["observed_at"])).total_seconds() <= 300
                        and (instant(o["start"]) - start).total_seconds() == seconds)
            seen = {person(dict(o, start=base["book_at"])) for o in group
                    if o.get("scope")=="map2" and o.get("stat")=="kills" and confirmed(o,1200)}
            for o in group:
                if o.get("stat")!="kd_ratio" or o.get("scope")!="map3" or not confirmed(o,2400):
                    continue
                anchor = person(dict(o,start=base["book_at"]))
                prior = base["proof"].get(anchor)
                if prior and anchor in seen:
                    out[person(o)] = dict(prior, resolved=False, history_only=True)
        except (KeyError, TypeError, AttributeError, ValueError, IndexError, OverflowError):
            continue
    return out


def paired(offers, events, players, now):
    grouped=defaultdict(list)
    for o in offers:
        if o.get("sport")=="cod" and o.get("platform") in ("prizepicks","underdog") and o.get("stat")!="combo_kills":
            grouped[o.get("event_id")].append(o)
    candidates=[]
    for group in grouped.values():
        try:
            if len({o["start"] for o in group})!=1:continue
            c=_candidate(group,events,players,now)
            if c:candidates.append(c)
        except (KeyError,ValueError,AttributeError,TypeError,IndexError):
            continue
    out={}
    def complement(a,b):
        return (a["platform"]==b["platform"] and a["book"]!=b["book"] and a["source"]!=b["source"]
                and a["title"]==b["title"] and a["tournament"]==b["tournament"]
                and instant(a["book_at"])==instant(b["source_at"])
                and instant(a["source_at"])==instant(b["book_at"])
                and not (a["teams"] & b["teams"] or a["ids"] & b["ids"]))
    for a in candidates:
        peers=[b for b in candidates if complement(a,b)]
        if len(peers)!=1 or sum(complement(peers[0],c) for c in candidates)!=1:
            continue
        b=peers[0]
        for k,r in a["proof"].items():
            slot=[k[4],k[5],a["source"],a["book_at"],a["source_at"]]
            r["proof"]["delayed_slot"]=slot
            r["proof"]["paired_slot"]=[b["book"],b["source"],b["book_at"],b["source_at"],
                                         a["title"],a["tournament"],k[3],r["player_id"]]
            out[k]=r
    return out


def reciprocal(offer, ident, delay):
    info=ident.get("proof") or {}
    other=info.get("paired_slot")
    platform=offer.get("platform")
    prefix=f"cod:{platform}:"
    if (platform not in ("prizepicks","underdog") or not str(offer.get("event_id")).startswith(prefix)
            or not str(offer.get("player_id")).startswith(prefix)):
        return False
    if (not isinstance(other,list) or len(other)!=8 or abs(delay)!=5400 or
            not all(other) or not str(other[0]).startswith(prefix)
            or not str(other[1]).startswith("cod:breakingpoint:")
            or offer.get("event_id")==other[0] or ident["event_id"]==other[1]
            or other[6]!=offer.get("player") or other[7]!=ident.get("player_id")):
        return False
    try:
        return (instant(other[2])==instant(ident["source_start"]) and
                instant(other[3])==instant(offer["start"]))
    except (TypeError,KeyError,ValueError):
        return False
