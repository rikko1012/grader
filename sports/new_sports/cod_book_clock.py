"""Research-only CoD card recovery when the book's clock is later than the series.

A scheduled event and its actual roster must already be on disk before the
series starts. Current book names only select that history. They cannot
create a new pregame identity or go to the forecaster or ledger.
"""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import timedelta
import hashlib
import json
import sqlite3
import time
from pathlib import Path

from .identity import instant, key, player_keys, team_keys


def _catalog(directory, now, deadline):
    # Only the live, very recent tail. Older/archived evidence cannot qualify.
    path = Path(directory) / "pregame.db"
    if not path.is_file():
        return {}
    cutoff = (now - timedelta(hours=10)).isoformat()
    latest = defaultdict(dict)
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.05)) as con:
        con.set_progress_handler(lambda: int(time.monotonic() >= deadline), 512)
        rows = con.execute(
            "SELECT object_id,kind,known_at,digest,substr(payload,1,32769) FROM facts "
            "WHERE sport='cod' AND known_at>=? AND known_at<=? ORDER BY id DESC LIMIT 257",
            (cutoff, now.isoformat()))
        for i, (eid, kind, stamp, digest, raw) in enumerate(rows):
            if i == 256 or time.monotonic() >= deadline:
                return {}  # Ambiguity check requires a complete window.
            if kind in latest[eid]:
                continue
            if len(raw)>32768 or hashlib.sha256(raw.encode()).hexdigest()!=digest:
                return {}
            latest[eid][kind] = stamp, json.loads(raw)
    return latest


def _sides(event, offer):
    teams = event["teams"]
    if len(teams)!=2 or teams[0]["id"]==teams[1]["id"]:
        return None
    keys = [team_keys(event, team) for team in teams]
    own, opp = key(offer["team"]), key(offer["opponent"])
    for i in (0,1):
        if own in keys[i]-keys[1-i] and opp in keys[1-i]-keys[i]:
            return teams[i]["id"], teams[1-i]["id"]
    return None


def _bind(facts, offers, now, directory=None):
    stamp, event = facts["event"]
    if "roster" not in facts:
        return
    seen, roster = facts["roster"]
    start = instant(event["start"])
    ctx = event["context"]
    at = max(stamp, seen, key=instant)
    late = active = None
    if directory is not None and instant(at) >= start:
        from . import cod_delayed
        late = cod_delayed.proof(directory, event, roster, now, at)
        if not late:
            from .cod_active import binding
            active = binding(directory, event, roster, now, at)
            late = active
    if (not isinstance(ctx,dict) or event["sport"]!="cod" or event["source"]!="breakingpoint" or event["status"]!="scheduled"
            or not str(event["id"]).startswith("cod:breakingpoint:") or not ctx.get("title_id")
            or ctx.get("best_of") not in (3,5,7,9) or len(roster)!=8
            or (not late and not 0 < (start-instant(at)).total_seconds() <= 1800)
            or (not late and not 0 < (start-min(instant(stamp), instant(seen))).total_seconds() <= 21600)
            or not start<=now or any(p.get("roster_basis") or p["sport"]!="cod"
                or p["event_id"]!=event["id"] or not p["id"].startswith("cod:breakingpoint:") for p in roster)
            or len({p["id"] for p in roster})!=8
            or sorted(Counter(p["team_id"] for p in roster).values())!=[4,4]):
        return
    people = {}
    for o in offers:
        sides = _sides(event, o)
        if not sides or not start<=instant(o["observed_at"])<=now<instant(o["start"])<=start+timedelta(hours=4):
            return
        own, opp = sides
        aliases = {t["id"]:team_keys(event,t) for t in event["teams"]}
        if (any(o.get(k) and key(o[k]) not in aliases[side]-aliases[other]
                for k,side,other in (("team_name",own,opp),("opponent_name",opp,own)))
                or (o.get("teams") and (len(o["teams"])!=2 or
                    any(sum(key(n) in aliases[t] for n in o["teams"])!=1 for t in sides)))):
            return
        matches = [p for p in roster if key(o["player"]) in player_keys(p,espn=False)]
        if len(matches)!=1 or matches[0]["team_id"]!=own:
            return
        entry = dict(id=matches[0]["id"], team_id=own, opponent=opp, event_id=event["id"],
                     binding=[o[k] for k in ("player_id","player","team","opponent")])
        if people.setdefault(o["player_id"], entry)!=entry:
            return
    if len(people)!=8 or len({p["id"] for p in people.values()})!=8:
        return
    return {"event":dict(event,observed_at=stamp),"people":people,"at":at,"from_facts":True,
            **({"late_roster_at":late} if late else {}), **({"active_series":True} if active else {})}


def recover(directory, rows, now, deadline, saved):
    groups = defaultdict(list)
    invalid = set()
    for row in rows:
        o = row["offer"]
        if (o["sport"]!="cod" or o["platform"] not in ("prizepicks","underdog")
                or o["variant"]!="standard" or o["stat"] not in ("kills","kd_ratio")
                or (o["scope"] not in ("map1","maps1_2","map2","map3","map4","map5","map6","map7","map8","map9")
                    and (o["scope"],o["stat"])!=("series","kd_ratio"))):
            continue
        app = o["event_id"]
        prefix = "cod:"+o["platform"]+":"
        quote = row.get("quote") or {}
        if (row.get("source_lock") or row.get("inferred_roster") or row.get("forecast")
                or not app.startswith(prefix) or not str(o.get("player_id") or "").startswith(prefix)
                or not quote.get("fresh") or instant(quote["evaluated_at"])!=now
                or not now<instant(quote["expires_at"]) or instant(quote["observed_at"])!=instant(o["observed_at"])
                or not 0<=(now-instant(o["observed_at"])).total_seconds()<=300):
            invalid.add(app)
            continue
        groups[app].append(o)
    wanted = {a:o for a,o in groups.items() if a not in invalid and len({r["player_id"] for r in o})==8}
    if not wanted:
        return {}
    latest = _catalog(directory, now, deadline)
    result, bindings = {}, Counter()
    for app, offers in wanted.items():
        if time.monotonic()>=deadline:
            return {}
        possible = []
        for eid, facts in latest.items():
            if "event" not in facts:
                continue
            event = facts["event"][1]
            if (event["id"]==eid and abs((instant(event["start"])-now).total_seconds())<=14400
                    and _sides(event,offers[0])):
                possible.append(facts)
        old = saved.get(app)
        if old and (len(possible)>1 or old["event"]["id"] in latest):
            # The older file must not override a later substitution or reschedule.
            result[app] = None
        if len(possible)==1:
            anchor = _bind(possible[0], offers, now, directory)
            if anchor:
                result[app] = anchor
                bindings[offers[0]["platform"],anchor["event"]["id"]] += 1
    return {a:v for a,v in result.items() if v is None or bindings[groups[a][0]["platform"],v["event"]["id"]]==1}
