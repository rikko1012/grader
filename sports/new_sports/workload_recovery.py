"""Restart-safe retry of missed ns-base-3 pairs on the worker, never on demand.

Only read real, unexpired pregame control receipts. Use the original as-of
cutoff for history and wall time for the *new* prediction and its seal. No
replay clocks. Corrections follow the same offer and saved forecast inputs.
"""
from __future__ import annotations

from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import time

from forecast_feedback import opportunity as op, single_offer
from . import forecast, settle, store, workload

CURSOR = "new-retry:" + workload.VERSION


def _recent(db, start):
    # Fresh entries remain in the live file. The archiver only segments old,
    # decided offers. An indexed rowid range bounds both cold and regular runs.
    with closing(sqlite3.connect(db.resolve().as_uri()+"?mode=ro", uri=True, timeout=.06)) as con:
        con.execute("BEGIN")
        end = con.execute("SELECT coalesce(max(rowid),0) FROM forecasts").fetchone()[0]
        if not start:
            start = max(0,end-4096)
        todo = con.execute("""
            SELECT rowid,sport,event_id,player_id,stat,scope,platform,offer_id,forecast_at,start,version,status
            FROM forecasts WHERE rowid>? ORDER BY rowid LIMIT 1024
        """, (start,)).fetchall()
        return end, todo


def _key(entry):
    _,sp,event,player,stat,period,platform,offer,*_ = entry
    return dict(sport=sp,event=str(event),player=str(player),stat=stat,period=period,platform=platform,
                offer=offer,version=forecast.VERSION+"@"+forecast.ARTIFACT_SHA256,candidate_version=workload.VERSION)


def _capture(root, end_time, clock, *, single=False):
    path = root / forecast.DB_NAME
    if not path.is_file():
        return {}
    journal = single_offer.journal(root) if single else root
    registered = op.ts(single_offer.REGISTERED if single else op.REGISTERED)
    after = op.cursor(journal, CURSOR)
    end, todo = _recent(path, after)
    if not todo:
        return {}
    valid, seen = {}, Counter()
    now = clock()
    for entry in todo:
        idx, sp, *_, at, starts, version, status = entry
        if (sp not in forecast.NEW_SPORTS or version != forecast.VERSION or status != "ok" or not op.on(sp)
                or (single and entry[6] != "underdog")
                or not max(registered, now - forecast.QUOTE_FRESH_S) <= op.ts(at) <= now < op.ts(starts)):
            continue
        valid[idx] = _key(entry)
    done = op.recorded(journal, valid.values())
    rows, pos, last = [], after, (None,None)
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=.06)) as con:
        for entry in todo:
            idx = entry[0]
            if time.monotonic() >= end_time or len(rows) >= 160:
                break
            if idx not in valid or op.identity(valid[idx]) in done:
                pos = idx
                continue
            try:
                payload = con.execute("SELECT payload FROM forecasts WHERE rowid=?", (idx,)).fetchone()
                if not payload:
                    raise ValueError("receipt_unavailable")
                f = json.loads(payload[0])
                shadow = f.get("shadow") or {}
                key = _key(entry)
                if (shadow.get("clock") != "wall" or f["artifact_sha256"] != forecast.ARTIFACT_SHA256
                        or f.get("evidence") != "prospective" or f["version"] != forecast.VERSION
                        or not op.ts(f["forecast_at"]) <= op.ts(f["captured_at"]) <= now
                        or not 0 <= now - op.ts(f["quote_known_at"]) < forecast.QUOTE_FRESH_S):
                    seen["not_fresh_live"] += 1
                elif (len(f["quote"]["sides"]) != (1 if single else 2)
                      or single and not single_offer.offered(f["sport"], f["platform"], f["quote"])):
                    seen["other_quote_type"] += 1
                else:
                    sp = f["sport"]
                    k = (sp,f["player_id"],f["forecast_at"])
                    if k != last[0]:
                        last = (k,store.history(root/sp/"history.db", sp, f["player_id"], 500, as_of=f["forecast_at"]))
                    row = workload.prediction(f, last[1], shadow.get("title_id"), single=single)
                    if row is not None:
                        if op.identity(row) != op.identity(key):
                            raise ValueError("receipt_mismatch")
                        rows.append(row)
                        done.add(op.identity(row))
                    else:
                        seen["ineligible"] += 1
            except (ValueError, KeyError, TypeError) as exc:
                seen["unusable:" + type(exc).__name__] += 1
            pos = idx
    result = op.write(journal, rows, clock=clock)
    # A failure after the first commit may only repeat an immutable insert.
    if pos > after and not any(result.get(k) for k in ("deferred", "paused", "reserve_full")):
        op.write(journal, cursor=(CURSOR,pos), clock=clock)
    return dict(result, remaining=max(0,end-pos), scanned=len(todo), filtered=dict(seen))


def _reconcile(root, end_time, clock, *, single=False, journal=None):
    path = root / settle.DB_NAME
    if not path.is_file():
        return {}
    if journal is None:
        journal = single_offer.journal(root) if single else root
    updates, checked, rejected, reverified = [], [], 0, 0
    for sport in forecast.NEW_SPORTS:
        if not op.on(sport):
            continue
        for ref, link in op.due(journal,sport,limit=12,clock=clock):
            if time.monotonic() >= end_time:
                break
            refparts, inputs = link["identity"],link["inputs"]
            platform,offer,event,player,_,_,stat,scope,line = refparts[:9]
            side = link.get("side") if single else "over"
            if (op.digest([sport,refparts]) != ref or side not in ("over", "under")
                    or (single and platform != "underdog")):
                rejected += 1
                continue
            key = settle.offer_key(dict(sport=sport,platform=platform,offer_id=offer,side=side,line=line))
            history = settle.history_of(path,key)
            checked.append(ref)
            if not history or history[-1]["status"] not in settle.DECIDED:
                continue
            r = history[-1]
            shadow = r.get("shadow") or {}
            if (r["side"] != side or settle.offer_key(r) != key or shadow.get("clock") != "wall"
                    or [r["event_id"],r["player_id"],r["stat"],r["scope"]] != [event,player,stat,scope]
                    or not inputs):
                rejected += 1
                continue
            if shadow.get("forecast_inputs_hash") != inputs:
                from . import refresh_proof
                if not refresh_proof.confirms(root, sport, link, r, end_time):
                    rejected += 1
                    continue
                reverified += 1
            void = r["status"] == "void"
            updates.append(op.resolution(sport,refparts,None if void else r["value"],r["settled_at"],void=void))
    return dict(op.write(journal,outcomes=updates,checked=checked,clock=clock), checked=len(checked), rejected=rejected,
                refreshed_verified=reverified)


def recover(root, *, budget=1., clock=time.time, single=False):
    if not op.on() or budget <= 0 or (single and not single_offer.enabled()):
        return {}
    started = time.monotonic()
    results = _reconcile(Path(root), started+budget*.32, clock, single=single)
    capture = _capture(Path(root), started+budget, clock, single=single) if time.monotonic() < started+budget else {}
    return dict(results=results, capture=capture)
