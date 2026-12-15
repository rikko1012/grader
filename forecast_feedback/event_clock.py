"""Independent event timing for sealed, private point-forecast comparisons.

The scheduled start alone is never proof. We record either a dated first
game from the native results source, or a subsequent official pregame
sighting while the match is still listed as not started. Only observations
already recorded by the time of the settlement can support it. No
reconstruction from player names, no forecast mutation and no HTTP calls.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from . import opportunity as op

SOURCES = {
    "cs2": "hltv", "cod": "breakingpoint", "valorant": "vlr",
    "cbb": "espn", "cfb": "espn", "wnba": "espn", "nhl": "nhl", "mlb": "mlb",
    "soccer": "espn", "tennis": "espn", "lol": "lol_center", "dota": "dltv",
}
FIRST = {"lol", "dota"}
V = "clock-1214.1"


def enabled(folder, sport):
    return (sport in SOURCES and op.on(sport)
            and os.getenv("SCOUT_OPPORTUNITY_CLOCKS", "1") != "0"
            and (Path(folder) / op.FILE).is_file())


def _source(sport,event):
    if sport=="tennis" and isinstance(event,str) and re.fullmatch(
            r"(?:atp_challenger:atp:365scores:atp_challenger|wta125:wta:365scores:wta125):[1-9]\d*:[1-9]\d*",event):
        return "365scores"
    return SOURCES.get(sport)


def challenger(folder,sport,body,matches,checked):
    """The live lower-tour draw uses its own provider, identity and status vocabulary.
    A score or a running clock contradicts a scheduled label. Never use old draws.
    """
    if sport!="tennis" or not enabled(folder,sport):
        return 0
    games={}
    for raw in body.get("games") or []:
        if not isinstance(raw,dict):
            continue
        key=raw.get("id")
        if type(key) is int:
            games[key]=raw if key not in games else None
    proofs={}
    for m in matches:
        try:
            comp=m["competition"]
            tour={"atp_challenger":"atp","wta125":"wta"}[comp]
            event=comp+":"+m["event_id"]
            g=games.get(m["source_event_id"])
            if not g or m["status"]!="scheduled" or _source(sport,event)!="365scores":
                continue
            if (g.get("sportId")!=3 or g.get("statusGroup")!=2 or g.get("statusText")!="Scheduled"
                or g.get("stages") or g.get("gameTime")!=-1 or g.get("justEnded") or g.get("isLive")
                or op.ts(g["startTime"])!=op.ts(m["start"])
                or event!=f'{comp}:{tour}:365scores:{comp}:{g["competitionId"]}:{g["id"]}'):
                continue
            people=[g["homeCompetitor"],g["awayCompetitor"]]
            if (any(p.get("score")!=-1 or p.get("sportId")!=3 or p.get("type")!=4 for p in people)
                or len({p['id'] for p in people})!=2
                or [f'{tour}:player:365scores:{p["id"]}' for p in people]!=[p["id"] for p in m["participants"]]):
                continue
            proof=_proof(sport,event,False,checked,m["start"],g)
            proofs[event]=proof if event not in proofs or proofs[event]==proof else None
        except (AttributeError,ValueError,TypeError,KeyError,OverflowError):
            continue
    return _persist(folder,sport,proofs)


def _valid(sport, event):
    if not isinstance(event, str) or len(event) > 250 or event in ("", "None"):
        return False
    if sport in FIRST:
        return True
    if sport in ("soccer", "tennis"):
        # Match IDs are namespaced by sport/tour, competition, tournament and match.
        comp, sep, native = event.partition(":")
        return (_source(sport,event)=="365scores" or
                bool(sep and comp and (":espn:" + comp + ":") in native))
    prefix = "hltv:" if sport == "cs2" else sport + ":" + SOURCES[sport] + ":"
    return event.startswith(prefix) and event[len(prefix):].isdigit()


def _proof(sport, event, actual, observed, start, fingerprint):
    event = str(event)
    if not _valid(sport, event):
        raise ValueError("invalid event key")
    at, seen = op.ts(start), op.ts(observed)
    if actual != (sport in FIRST) or (seen >= at if not actual else seen <= at):
        raise ValueError("bad clock order")
    return dict(v=V, sport=sport, event=event, source=_source(sport,event),
                kind="first_game" if actual else "not_started", observed=op.iso(seen),
                start=op.iso(at), source_digest=op.digest(fingerprint))


def _persist(folder, sport, proofs, *, clock=time.time):
    # This function runs only after ingestion, in the background. Never create
    # a comparison store on an idle service or compete with a full writer.
    if not enabled(folder, sport) or not proofs:
        return 0
    path = Path(folder)/op.FILE
    if path.stat().st_size > op.CAP*.76 or shutil.disk_usage(folder).free < op.MIN_FREE:
        return 0
    start = time.monotonic()
    added = 0
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=rw", uri=True, timeout=.025)) as con, con:
        con.execute(f"PRAGMA max_page_count={op.CAP // con.execute('PRAGMA page_size').fetchone()[0]}")
        con.execute("BEGIN IMMEDIATE")
        con.execute("""CREATE TABLE IF NOT EXISTS audit_clock(
            sport TEXT, event TEXT, recorded REAL, seen REAL, start REAL, doc BLOB, checksum TEXT,
            PRIMARY KEY(sport,event,recorded)) WITHOUT ROWID""")
        for action in ("UPDATE","DELETE"):
            con.execute(f"""CREATE TRIGGER IF NOT EXISTS clock_{action} BEFORE {action} ON audit_clock
                       BEGIN SELECT RAISE(ABORT, 'sealed timing record'); END""")
        if not con.execute("SELECT 1 FROM pairs WHERE sport=? LIMIT 1", (sport,)).fetchone():
            return 0
        for event,p in proofs.items():
            if time.monotonic()-start > .075 or added >= 256:
                break
            now = clock()
            if not p or p["event"] != event or p["sport"] != sport:
                continue
            seen, at = op.ts(p["observed"]), op.ts(p["start"])
            if seen > now or not -7*86400 <= at-now <= 8*86400:
                continue
            if sport not in FIRST and not (now < at and now-seen < 1800):
                continue
            old = con.execute("""SELECT seen,start FROM audit_clock
                WHERE sport=? AND event=? ORDER BY recorded DESC LIMIT 1""", (sport,event)).fetchone()
            # Once before the match, then at most hourly until the last hour,
            # when we accept a fresh pregame observation every five minutes.
            if old:
                if seen < old[0]:
                    continue
                if at == old[1] and (sport in FIRST or seen-old[0] < (300 if at-now < 3600 else 3600)):
                    continue
            raw = op.encode(dict(p, recorded=op.iso(now)))
            con.execute("INSERT INTO audit_clock VALUES(?,?,?,?,?,?,?)",
                        (sport,event,now,seen,at,raw,hashlib.sha256(raw).hexdigest()))
            added += 1
    return added


def log_schedule(folder, sport, events, *, clock=time.time):
    """Fresh authoritative schedule records only, after a successful provider read."""
    if sport in FIRST or not enabled(folder,sport):
        return 0
    proofs = {}
    for e in events:
        try:
            if e["status"] != "scheduled" or e["sport"] != sport or e["source"] != SOURCES[sport]:
                continue
            k = str(e["id"])
            if _source(sport,k)!=e["source"]:
                continue  # a Challenger match must go through the draw checks
            p = _proof(sport,k,False,e["observed_at"],e["start"],e)
            proofs[k] = p if k not in proofs or proofs[k] == p else None
        except (ValueError,TypeError,KeyError,OverflowError):
            continue
    return _persist(folder,sport,proofs,clock=clock)


def expansion(folder, sport, matches, checked):
    if sport not in ("soccer","tennis") or not enabled(folder,sport):
        return 0
    return log_schedule(folder,sport,(
        {"source":"espn", "id": m["competition"]+":"+m["event_id"], "sport":sport, "start":m["start"],
         "status":m["status"], "observed_at":checked, "source_status":m.get("source_status")}
        for m in matches if m.get("source_status") == "STATUS_SCHEDULED"
    ))


def game_clocks(folder, sport, games, *, clock=time.time):
    """A completed game one with an observed start and positive duration.
    Never substitute the start of a later map or the scheduled series time."""
    if sport not in FIRST or not enabled(folder,sport):
        return 0
    proofs = {}
    floor = clock()-7*86400
    for g in games:
        try:
            if g.get("number") != 1 or g.get("timing_verified") is not True:
                continue
            sid = str(g["series_id"])
            if not floor < op.ts(g["started_at"]) < op.ts(g["ended_at"]) <= op.ts(g["observed_at"]) <= clock():
                continue
            p = _proof(sport,sid,True,g["observed_at"],g["started_at"],
                       [sid,g.get("id"),1,g["started_at"],g["ended_at"]])
            proofs[sid] = p if sid not in proofs else None
        except (TypeError,KeyError,ValueError,OverflowError):
            continue
    return _persist(folder,sport,proofs,clock=clock)


def lol(con, folder=None, *, clock=time.time):
    if folder is None:
        folder = Path(con.execute("PRAGMA database_list").fetchone()[2]).parent
    if not enabled(folder,"lol"):
        return 0
    now = clock()
    # c_games holds the provider game time, separately from the published
    # series schedule. Require a finished game-one record with a real length.
    games = (dict(number=1,series_id=sid,id=gid,timing_verified=True,started_at=t,
                  ended_at=op.iso(op.ts(t)+length),observed_at=op.iso(now))
             for sid,gid,t,length in con.execute("""
              SELECT sid,gid,start_utc,length_s FROM c_games
              WHERE game_n=1 AND length_s>0 AND coalesce(remake,0)=0 AND coalesce(chronobreak,0)=0 AND start_utc>=? ORDER BY start_utc DESC LIMIT 500
             """, (op.iso(now - 7*86400),))
             if op.number(length))
    return game_clocks(folder, "lol", games, clock=clock)


def find(con, sport, event, result_time):
    rows = con.execute("""SELECT recorded,doc,checksum FROM audit_clock
        WHERE sport=? AND event=? AND recorded<=? ORDER BY recorded DESC LIMIT 1""",
        (sport,event,result_time)).fetchone()
    if not rows:
        return None
    recorded, raw, checksum = rows
    if hashlib.sha256(raw).hexdigest()!=checksum:
        raise ValueError("changed event proof")
    payload = json.loads(raw)
    if payload.get("recorded")!=op.iso(recorded) or payload["sport"]!=sport or payload["event"]!=event:
        raise ValueError("event proof mismatch")
    # Rescheduled and conflicting source times are reported as unverified.
    if con.execute("""SELECT 1 FROM audit_clock WHERE sport=? AND event=?
            AND recorded<=? AND start<>? LIMIT 1""", (sport,event,result_time,op.ts(payload["start"]))).fetchone():
        return None
    return {"source":payload, "digest":checksum}


def confirmed(f, r):
    info = r.get("timing")
    if info is None:
        return False
    doc = info["source"]
    sport, event = f["row"]["sport"],f["row"]["event"]
    if (doc.get("v")!=V or doc.get("source")!=_source(sport,event) or sport not in SOURCES
            or doc.get("event")!=event or doc.get("sport")!=sport or not _valid(sport,event)
            or op.digest(doc)!=info.get("digest")
            or not re.fullmatch("[a-f0-9]{64}",doc.get("source_digest",""))):
        raise ValueError("invalid timing witness")
    sealed, observed, recorded, at = map(op.ts, (f["sealed"],doc["observed"],doc["recorded"],doc["start"]))
    if not observed <= recorded <= op.ts(r["observed"]):
        return False
    if sport in FIRST:
        return doc["kind"]=="first_game" and sealed<at<observed and at<op.ts(r["available"])
    return (doc["kind"]=="not_started" and sealed<observed<=recorded<at
            and at==op.ts(f["row"]["start"]) and observed<op.ts(r["available"]))

_last_check = 0.


def hltv_clock(folder, connect, *, clock=time.time):
    """One bounded read from the existing HLTV store per five-minute window.
    An old cached fixture is never stamped with the current time."""
    global _last_check
    now = clock()
    if 0 < now - _last_check < 300:
        return 0
    from . import esports_single
    primary = enabled(folder, "cs2")
    extra = Path(folder) / esports_single.STORE
    single = esports_single.enabled("cs2") and enabled(extra, "cs2")
    if not (primary or single):
        return 0
    _last_check = now
    con = connect()
    try:
        with con.cursor() as cur:
            cur.execute("""SELECT matchid,time,live,scraped_at FROM upcoming_matches
                WHERE matchid IS NOT NULL AND time>now() AND live IS FALSE
                AND scraped_at>=now()-interval '30 minutes' AND scraped_at<time
                ORDER BY time LIMIT 500""")
            games = cur.fetchall()
    finally:
        con.close()
    events = [
        dict(source="hltv",sport="cs2",id="hltv:"+str(mid),observed_at=seen.isoformat(),
             start=at.isoformat(),status="scheduled")
        for mid,at,live,seen in games if live is False and seen and at]
    # A single fresh provider query feeds both independent archives.
    count = log_schedule(folder, "cs2", events, clock=clock) if primary else 0
    if single:
        count += log_schedule(extra, "cs2", events, clock=clock)
    return count


def _record(kind, *args):
    """Diagnostics are isolated from the collections and the production grader."""
    try:
        return {"added": {
            "hltv":hltv_clock, "lol":lol, "game":game_clocks,
            "schedule":log_schedule, "expansion":expansion, "challenger":challenger,
        }[kind](*args)}
    except Exception as exc:
        # Provider changes, contention, storage pressure and a missing optional
        # table must never block a grade, a calendar refresh or a settlement.
        print("opportunity timing", kind, type(exc).__name__, flush=True)
        return {"error":type(exc).__name__}


def record(kind, *args):
    result = _record(kind, *args)
    if kind in {"schedule", "expansion", "challenger"} and len(args) > 1:
        # Some slates have no two-sided quotes at all. Independently seal
        # the same fresh source observation only when a supplement exists.
        try:
            from . import single_offer
            folder, sport = args[:2]
            extra = Path(folder) / single_offer.STORE
            if sport in single_offer.SPORTS and single_offer.enabled() and enabled(extra, sport):
                result["single"] = _record(kind, extra, *args[1:])
        except Exception as exc:
            result["single"] = {"error": type(exc).__name__}
        if kind == "schedule":
            try:
                from . import published_offer as pub
                if sport in pub.SPORTS and pub.enabled(sport):
                    for basis, name in pub.STORES.items():
                        if basis == "published_side" and not single_offer.enabled():
                            continue
                        target = Path(folder) / name
                        if enabled(target, sport):
                            result[basis] = _record(kind, target, *args[1:])
            except Exception as exc:
                result["published"] = {"error": type(exc).__name__}
    return result
