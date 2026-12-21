"""Restart-safe retry of missed ns-base-3 pairs on the worker, never on demand.

Only read real, unexpired pregame control receipts. Use the original as-of
cutoff for history and wall time for the *new* prediction and its seal. No
replay clocks. Corrections follow the same offer and saved forecast inputs.
"""
from __future__ import annotations

from collections import Counter
from contextlib import closing, nullcontext
import json
import os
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


def _key(entry, candidate_version=workload.VERSION):
    _,sp,event,player,stat,period,platform,offer,*_ = entry
    return dict(sport=sp,event=str(event),player=str(player),stat=stat,period=period,platform=platform,
                offer=offer,version=forecast.VERSION+"@"+forecast.ARTIFACT_SHA256,candidate_version=candidate_version)


def _capture(root, end_time, clock, *, single=False, deployment=None):
    path = root / forecast.DB_NAME
    if not path.is_file():
        return {}
    journal = single_offer.journal(root) if single else root
    registered = op.ts(single_offer.REGISTERED if single else op.REGISTERED)
    # Different model versions must never mark each other's work complete.
    variant = deployment.VERSION if deployment else workload.VERSION
    select = getattr(deployment, "eligible", None)
    if select:
        registered = max(registered, op.ts(deployment.REGISTERED))
    cursor = "new-retry:" + variant if deployment else CURSOR
    after = op.cursor(journal, cursor)
    end, todo = _recent(path, after)
    if not todo:
        return {}
    valid, seen = {}, Counter()
    now = clock()
    for entry in todo:
        idx, sp, *_, at, starts, version, status = entry
        if (sp not in forecast.NEW_SPORTS or version != forecast.VERSION or status != "ok" or not op.on(sp)
                or (select and not select(sp, entry[4]))
                or (single and entry[6] != "underdog")
                or not max(registered, now - forecast.QUOTE_FRESH_S) <= op.ts(at) <= now < op.ts(starts)):
            continue
        valid[idx] = _key(entry, variant)
    done = op.recorded(journal, valid.values())
    rows, pos, last = [], after, (None,None)
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=.06)) as con:
        for entry in todo:
            idx = entry[0]
            if time.monotonic() >= end_time or len(rows) >= (96 if deployment else 160):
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
                key = valid[idx]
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
                    if deployment:
                        row = deployment.prediction(f, last[1], shadow.get("title_id"))
                    else:
                        row = workload.prediction(f, last[1], shadow.get("title_id"), single=single)
                    if row is not None:
                        if op.identity(row) != op.identity(key):
                            raise ValueError("receipt_mismatch")
                        rows.append(row)
                        done.add(op.identity(row))
                    else:
                        seen["ineligible"] += 1
            except (ValueError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError) as exc:
                seen["unusable:" + type(exc).__name__] += 1
            pos = idx
    result = op.write(journal, rows, clock=clock)
    # A failure after the first commit may only repeat an immutable insert.
    if pos > after and not any(result.get(k) for k in ("deferred", "paused", "reserve_full")):
        op.write(journal, cursor=(cursor,pos), clock=clock)
    return dict(result, remaining=max(0,end-pos), scanned=len(todo), filtered=dict(seen))


def capture_deployment(root, *, budget=.6, clock=time.time):
    """A spare-time second model. Use the normal outcome and correction path."""
    if budget <= 0 or not op.on() or os.getenv("SCOUT_NS_DEPLOYMENT_TRIAL", "1") == "0":
        return {}
    from . import deployment_model
    return _capture(Path(root), time.monotonic() + min(.8, budget), clock, deployment=deployment_model)


def arrival(f, side, action):
    """A wake-up hint, never evidence. The original journal and persisted result must agree."""
    if (action not in {"inserted", "correction"} or f.get("status") != "ok"
            or (f.get("shadow") or {}).get("clock") != "wall"):
        return None
    sport = f["sport"]
    if sport not in forecast.NEW_SPORTS or not op.on(sport):
        return None
    sides = set(f["quote"]["sides"])
    if sides == {"over", "under"} and side == "over":
        single = False
    elif sides == {side} and side in ("over", "under") and f["platform"] == "underdog":
        single = True
    else:
        return None
    return sport, op.digest([sport, workload.reference(f)]), single


def _matching_pending(journal, sport, hints, clock):
    ids = sorted(hints.get(sport, ()))[:300]
    if not ids:
        return []
    with closing(op.reader(journal)) as con:
        rows = con.execute(
            """SELECT ref,locator FROM pending WHERE sport=? AND start<=?
               AND ref IN (""" + ",".join("?" for _ in ids) + ")",
            (sport, clock(), *ids)).fetchall()
    return [(ref, json.loads(link)) for ref, link in rows]


def link_arrivals(root, recent, *, budget=.6, clock=time.time):
    """Wake only affected comparison stores after a first decision or correction.

    Never create missing journals. The normal retry sweep runs independently,
    including for archived rows, timeouts and a restart before the wake-up.
    """
    from forecast_feedback import published_offer as pub

    if not recent or not op.on() or budget <= 0:
        return {}
    root = Path(root)
    end = time.monotonic() + budget
    groups = {True: {}, False: {}}
    for sport, ref, one in recent[:300]:
        groups[one].setdefault(sport, set()).add(ref)
    # The regular two-sided control already receives a direct outcome from
    # the shadow job. The published and one-sided journals do not.
    targets = []
    if single_offer.enabled() and groups[True]:
        targets.append((root / single_offer.STORE, True))
        if pub.enabled():
            targets.append((root / pub.STORES["published_side"], True))
    if groups[False] and pub.enabled():
        targets.append((root / pub.STORES["published"], False))
    todo = [(folder, one) for folder, one in targets if (folder / op.FILE).is_file()]
    counts = Counter()
    for i, (folder, one) in enumerate(todo):
        now = time.monotonic()
        if now >= end:
            counts["deferred"] += len(todo) - i
            break
        try:
            got = _reconcile(root, now + (end-now)/(len(todo)-i), clock, journal=folder, single=one,
                             hints=groups[one])
            counts.update({k: v for k, v in got.items() if k in
                           ("checked", "rejected", "settled", "corrected", "refreshed_verified",
                            "same_outcome", "outcome_timing", "unmatched")})
        except (OSError, sqlite3.Error, KeyError, ValueError, TypeError, AttributeError, OverflowError):
            counts["errors"] += 1
    return dict(counts)


def _regular(journal, hints, clock, end_time):
    for sport in forecast.NEW_SPORTS:
        if not op.on(sport):
            continue
        if time.monotonic() >= end_time:
            break
        due = (op.due(journal, sport, limit=12, clock=clock) if hints is None
               else _matching_pending(journal, sport, hints, clock))
        for ref, link in due:
            yield sport, ref, link


def _reconcile(root, end_time, clock, *, single=False, journal=None, hints=None):
    path = root / settle.DB_NAME
    if not path.is_file():
        return {}
    if journal is None:
        journal = single_offer.journal(root) if single else root
    updates, checked, rejected, reverified = [], [], 0, 0
    fast = hints is None and os.getenv("SCOUT_FAST_OBSERVATIONS_1217", "1") == "1"
    if fast:
        from . import review_window
        window = review_window.Sources(root, end_time)
        queue = review_window.ready(journal, clock(), end_time)
    else:
        window = nullcontext()
        queue = _regular(journal, hints, clock, end_time)
    try:
        with window as sources, closing(queue) as jobs:
            for sport, ref, link in jobs:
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
                if sources:
                    r = sources.latest(key)
                else:
                    history = settle.history_of(path, key)
                    r = history[-1] if history else None
                checked.append(ref)
                if not r or r["status"] not in settle.DECIDED:
                    continue
                if r.get("settle_overlay"):             # valcod-1220: overlay-decided receipts feed no trial
                    rejected += 1
                    continue
                shadow = r.get("shadow") or {}
                if (r["side"] != side or settle.offer_key(r) != key or shadow.get("clock") != "wall"
                        or [r["event_id"],r["player_id"],r["stat"],r["scope"]] != [event,player,stat,scope]
                        or not inputs):
                    rejected += 1
                    continue
                if shadow.get("forecast_inputs_hash") != inputs:
                    from . import refresh_proof
                    if not refresh_proof.confirms(root, sport, link, r, end_time, sources=sources):
                        if time.monotonic() >= end_time:
                            # An interrupted read has no outcome and no new check time.
                            checked.pop()
                            break
                        rejected += 1
                        continue
                    reverified += 1
                void = r["status"] == "void"
                updates.append(op.resolution(sport,refparts,None if void else r["value"],r["settled_at"],void=void))
    except sqlite3.OperationalError as exc:
        # A progress-handler interrupt leaves verified prior reads intact.
        # The interrupted ref has not been visited. All other errors propagate.
        if (not fast or getattr(exc, "sqlite_errorcode", None) != sqlite3.SQLITE_INTERRUPT
                or time.monotonic() < end_time):
            raise
    # An immediate retry must never defer the regular recovery queue.
    mark = checked if hints is None else ()
    return dict(op.write(journal,outcomes=updates,checked=mark,clock=clock), checked=len(checked), rejected=rejected,
                refreshed_verified=reverified)


def recover(root, *, budget=1., clock=time.time, single=False):
    if not op.on() or budget <= 0 or (single and not single_offer.enabled()):
        return {}
    started = time.monotonic()
    results = _reconcile(Path(root), started+budget*.32, clock, single=single)
    capture = _capture(Path(root), started+budget, clock, single=single) if time.monotonic() < started+budget else {}
    return dict(results=results, capture=capture)
