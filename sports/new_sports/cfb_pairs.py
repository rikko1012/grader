"""Full-game two-player CFB yardage, verified on both provider and ESPN IDs."""
from collections import Counter,defaultdict
import hashlib
import json
import math

from offer_contracts import cfb_pairs as contract
from offer_contracts import pp_final
from . import final_values, identity


def bind(duos, singles, body):
    """A combo ID is never a single athlete. Find both independent event IDs."""
    from .price_options import _contract, ERRORS
    by_id = Counter(str(x["id"]) for x in body["data"] if x.get("id"))
    raw = {str(x["id"]):x for x in body["data"] if x.get("id")}
    included = {(o.get("type"),str(o.get("id"))):o.get("attributes") for o in body.get("included",[])}
    if len(included) != len(body.get("included",[])):
        return []
    people = defaultdict(set)
    def group(o,stat):
        return (o["event_id"],o["start"],tuple(o["teams"]),stat,o["scope"])
    for o in singles:
        if o["stat"] not in contract.SINGLE.values():
            continue
        try:
            if by_id[o["offer_id"]] == 1 and _contract(o,raw,included):
                k = group(o,o["stat"]), (o["player"],o["team"],o["opponent"])
                people[k].add(tuple(o.get(f) for f in contract.KEYS))
        except ERRORS:
            continue
    ok = []
    for o in duos:
        try:
            slots = contract.slots(o)
            if not slots or by_id[o["offer_id"]]!=1 or not _contract(o,raw,included):
                continue
            found = [people[group(o,contract.SINGLE[o["stat"]]),slot] for slot in slots]
            if not all(len(p)==1 for p in found):
                continue
            o["pair"] = [list(next(iter(p))) for p in found]
            if contract.individuals(o):
                o["revision"] = hashlib.sha256(json.dumps([o["revision"],o["pair"]]).encode()).hexdigest()
                ok.append(o)
        except ERRORS:
            continue
    return ok


def amount(r,stat):
    """Only an explicit attempt and yardage in that same final are usable."""
    s = r["stats"]
    if r["context"].get("did_not_play") or r["context"].get("participation")=="did_not_play":
        return
    value, action = s.get(contract.SINGLE[stat]), s.get(contract.ATTEMPT[stat])
    if (all(type(x) in (float,int) and math.isfinite(x) and x == int(x) for x in (value,action))
            and 0 < action <= 200 and -1500 <= value <= 1500):
        return int(value)


def attach(row, events, players, at, memo, prior, budget):
    o = row["offer"]
    pair = contract.individuals(o)
    if not pair or "forecast" in row or "pair_log" in row:
        return 0
    resolved = [identity.resolve(x,events,players,now=at,memo=memo) for x in pair]
    for x,proof in zip(pair,resolved):
        refs = proof.get("proof") or {}
        if (not proof.get("resolved") or proof.get("source")!="espn" or proof.get("sport")!="cfb"
                or not x["role"] or proof.get("role") != x["role"] or not proof.get("opponent_id")
                or not proof.get("team_id") or str(proof["team_id"]) == str(proof["opponent_id"])
                or any(not pp_final.source_id("cfb",proof.get(k)) or refs.get("provider_"+k) != x[k]
                       for k in ("player_id","event_id"))
                or identity.instant(proof["source_start"]) != identity.instant(o["start"])):
            return 0
    a,b = resolved
    eid = a["event_id"]
    # member.build can already link this game through a different joined
    # market. The pair still needs both ESPN proofs. Never replace a player
    # link, conflicting event or any additional identity fields.
    if "link" in row and row["link"] != {"event_id": eid}:
        return 0
    if (b["event_id"] != eid or a["player_id"] == b["player_id"]
            or (pair[0]["team"] == pair[1]["team"]) != (a["team_id"] == b["team_id"])):
        return 0
    key = "cfb:espn-pair:" + "+".join(str(p["player_id"].rsplit(":",1)[1])+"-"+str(p["opponent_id"]) for p in resolved)
    if not contract.members(key):
        return 0
    logs=[]
    for proof in resolved:
        pid=proof["player_id"]
        games={}
        for r in prior(pid):
            if (r.get("player_id")!=pid or r.get("event_id")==eid or not final_values.valid(r,"cfb",at)
                    or identity.instant(r["start"]) >= identity.instant(o["start"])):
                continue
            v=amount(r,o["stat"])
            if v is None:
                continue
            if r["event_id"] in games:
                return 0
            games[r["event_id"]]=[r["event_id"],r["start"],r["known_at"],r["team"],r["opponent"],v]
        logs.append(dict(sorted(games.items(),key=lambda it:identity.instant(it[1][1]),reverse=True)))
    shared = set([e for e in logs[0] if e in logs[1]][:10])
    records = [[g for i,(e,g) in enumerate(log.items()) if i<5 or e in shared] for log in logs]
    extra = dict(link={"event_id":eid},pair_log=[contract.seal(row,eid,key,records),eid,key,records])
    size=len(json.dumps(extra,separators=(",",":"),allow_nan=False))+16
    if size <= budget:
        row.update(extra)
        return size
    return 0


def result(rows,event,key,stat,start,at):
    """Two complete final ESPN boxes from the selected event or no result."""
    group = contract.members(key)
    if not group or stat not in contract.LABELS:
        return
    parts=[]
    for pid,opponent in group:
        matches=[r for r in rows if r.get("player_id")==pid and r.get("event_id")==event and r.get("scope")=="full_game"]
        if len(matches)!=1:
            return
        r=matches[0]
        if (not final_values.valid(r,"cfb",at) or identity.instant(r["start"]) != identity.instant(start)
                or str(r["context"].get("opponent_id")) != opponent):
            return
        v=amount(r,stat)
        if v is None:
            return
        parts.append((r["team"],r["opponent"],v,r["known_at"]))
    a,b=parts
    if (a[:2] != (b[:2] if group[0][1]==group[1][1] else (b[1],b[0]))):
        return
    return dict(status="final",value=a[2]+b[2],at=max(a[3],b[3],key=identity.instant))
