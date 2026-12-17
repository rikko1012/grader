"""Private soccer companion to the two existing role observers.

Keep their queue, input readers, native control and settlement owner. A second
comparison uses the SAME role sample and as-of stat page. No new player scans,
probability on a single offered side, historical write or member reader.
"""
from __future__ import annotations

from collections import Counter
from contextlib import closing
import os
import sqlite3
import time
from types import SimpleNamespace

from forecast_feedback import opportunity as op, single_offer, tail_probability as tail
from sports import opportunity_expansion as exp
from . import soccer_precision_1217 as model
from . import soccer_tennis_capture_1217 as pair, soccer_tennis_single_1217 as one

REGISTERED = "2026-12-17T15:00:00Z"
FIRST_DAY = "2026-12-18T00:00:00Z"
WEEK = 7 * 86400
SWITCH = "SCOUT_SOCCER_PRECISION_1217"
PASS_SWITCH = "SCOUT_SOCCER_PRECISION_PASSES"
DIRECT_SWITCH = "SCOUT_SOCCER_PRECISION_CHANCES"
SPEC = "03d02e54c3c751b676f8f93ef000cd113bb6eba662bdc36bca276f08d58ba833"
PROTOCOL = op.digest([REGISTERED, FIRST_DAY, WEEK, SPEC, model.VERSION, model.NATIVE,
                      "Pregame verified full-game regulation only. First complete week is warmup.",
                      "Passes: prior published weeks and known corrections, same book, no copied-line edge.",
                      "Independent xG, xA and attempts. Single quotes have point estimates only."])
MAX_SCAN = 4096
MAX_TRAIN = 1200


def version(single=False):
    control = one._versions("soccer", "regulation")["new"] if single else pair._version("soccer", "regulation")
    tag = "soccer-precision-single-1" if single else "soccer-precision-1"
    code = op.version(tag, __file__, model.__file__, one.__file__, one.adapters.__file__, single_offer.__file__)
    return tag + "@" + op.digest([control, code, PROTOCOL])[:20]


def _week(issue):
    first = op.ts(FIRST_DAY)
    return first + ((issue-first)//WEEK)*WEEK


def _index_passes(root, batch):
    """Register only opaque pass IDs. No historical scans or second forecast store.

    Register before the supplements. An unsealed ID left by a failed commit
    cannot join a pair or train anything. Existing rows are never rewritten.
    """
    keys = [(r["candidate_version"],op.ts(r["baseline_at"]),op.identity(r)) for r in batch
            if r["stat"] == "passes_attempted" and r["platform"] == "prizepicks"]
    if not keys:
        return
    uri = (root/op.FILE).resolve().as_uri()+"?mode=rw"
    with closing(sqlite3.connect(uri,uri=True,timeout=.025)) as con, con:
        con.execute("BEGIN IMMEDIATE")
        con.execute("""CREATE TABLE IF NOT EXISTS precision_pass_1217 (
                       trial TEXT NOT NULL, issued REAL NOT NULL, k BLOB NOT NULL,
                       PRIMARY KEY(trial,issued,k)) WITHOUT ROWID""")
        con.executemany("INSERT OR IGNORE INTO precision_pass_1217(trial,issued,k) VALUES(?,?,?)",keys)


def _training(root, block, number, deadline):
    """One bounded read of *past sealed trials* when a PP passes offer needs it.

    Only direct snapshots and official outcome revisions already observed by
    the previous UTC weekly boundary. Discard an incomplete scan. No event,
    history or forecast database traversal. Never use a candidate to train itself.
    """
    first = op.ts(FIRST_DAY)
    if block < first+WEEK or not (root/op.FILE).is_file():
        return []
    out = {}
    with closing(op.reader(root)) as con:
        con.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
        con.execute("BEGIN")
        if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='precision_pass_1217'").fetchone():
            return []
        scan = con.execute("""SELECT p.body,p.receipt,p.ref,p.sealed,t.k
                              FROM precision_pass_1217 AS t CROSS JOIN pairs AS p
                              WHERE t.trial=? AND t.issued>=? AND t.issued<? AND p.k=t.k
                              ORDER BY t.issued,t.k LIMIT ?""",(number,first,block,MAX_SCAN+1))
        for i,(body,receipt,ref,at,key_hash) in enumerate(scan):
            if i >= MAX_SCAN or time.monotonic() >= deadline:
                raise TimeoutError("incomplete previous soccer blocks")
            doc = op.verified(body,receipt)
            row, = doc["forecasts"]
            if (op.identity(row) != key_hash or row["sport"] != "soccer"
                    or row["candidate_version"] != number or row["ref"] != ref
                    or abs(op.ts(doc["sealed"])-at) > .000001 or row["version"] != model.NATIVE
                    or row["platform"] != "prizepicks" or row["period"] != "full_game"
                    or row["stat"] != "passes_attempted" or row["variant"] != "standard"
                    or row["sides_offered"] != ["over","under"]
                    or row["evidence"].get("scope_protocol") != PROTOCOL
                    or not first <= op.ts(row["baseline_at"]) <= at < op.ts(row["start"]) < block):
                continue
            comp,_,event = row["event"].partition(":")
            if not pair.soccer.pitch._espn_event(event,comp):
                continue
            key = event, row["player"]
            if key in out:
                continue  # first issued offer wins, *before* checking for a result
            if len(out) >= MAX_TRAIN:
                raise TimeoutError("soccer training reserve")
            out[key] = None
            review = con.execute("""SELECT id,actual,available,observed,status FROM results INDEXED BY latest
                                   WHERE ref=? AND observed<? ORDER BY id DESC LIMIT 1""", (ref,block)).fetchone()
            if not review or review[4] != "played":
                continue
            seq,y,known,recorded,_ = review
            if not op.ts(row["start"]) < known <= recorded < block or not op.number(y):
                continue
            f = dict(sport="soccer", platform=row["platform"], scope=row["period"], stat=row["stat"],
                     history_scope="regulation", model_version=row["version"], made_at=row["baseline_at"],
                     start=row["start"], id=ref, offer_revision=row["revision"], line=row["line"],
                     projection=row["baseline"], identity=dict(event_id=event, player_id=row["player"]))
            result = dict(id=ref, review_id=op.digest([receipt,seq,y,known,recorded]), known_at=op.iso(known),
                          actual=y, outcome="over" if y>f["line"] else "under" if y<f["line"] else "push")
            out[key] = f,result
    return [x for x in out.values() if x]


def _trial(root, f, data, page, single, number, fit, deadline):
    stamp = op.ts(f["made_at"])
    if (stamp < op.ts(REGISTERED) or f["model_version"] != model.NATIVE or f["scope"] != "full_game"
            or pair.soccer.verified_scope(f) != "regulation" or not data):
        return None
    block = _week(stamp)
    if f["stat"] in model.FEATURE and os.getenv(DIRECT_SWITCH,"1") == "1":
        result, triple = model.project(f, *data, page)
    elif (f["stat"] == "passes_attempted" and not single and f["platform"] == "prizepicks"
          and os.getenv(PASS_SWITCH,"1") == "1"):
        if block < op.ts(FIRST_DAY)+WEEK:
            result, triple = op.skip("previous_week_required"), None
        else:
            if block not in fit:
                fit[block] = None
                fit[block] = _training(root,block,number,min(deadline,time.monotonic()+.075))
            if fit[block] is None:
                return op.skip("previous_blocks_unavailable",scope_protocol=PROTOCOL),None
            result, triple = model.residual(f,*data,fit[block],op.iso(block))
            if result["candidate"] == f["line"]:
                result, triple = op.skip("matches_line_baseline",**result["evidence"]),None
    else:
        return None
    result["evidence"].update(scope_protocol=PROTOCOL, input_cutoff=f["made_at"], block_start=op.iso(block),
                               phase="prelude" if stamp < op.ts(FIRST_DAY) else
                                     "warmup" if block < op.ts(FIRST_DAY)+WEEK else "evaluation")
    return result,triple


def _receipt(o, f, game, now, single, number, result, triple, method):
    if single:
        # A full count distribution in a single-side journal could be used to
        # reconstruct an unoffered probability. Keep its point evidence only.
        evidence = {k:v for k,v in result["evidence"].items()
                    if k not in {"alpha","hold_probability","serve_point_win","baseline_observed_over_under_push"}}
        return exp._row("soccer",o,f,game,number,now,dict(result,evidence=evidence),single=True)
    row = exp._row("soccer",o,f,game,number,now,result)
    row["quote_until"] = op.iso(op.ts(o["observed_at"])+exp.boards.MAX_AGE)
    return tail.attach(row,tail.triple(f),method,lambda:triple)


def _observe(root, doc, single, clock, budget):
    now, start = clock(), time.monotonic()
    if not 0 <= now-op.ts(doc["at"]) <= 300:
        return {"stale_publication":1}
    status,board = exp.boards.board(SimpleNamespace(query={"sport":"soccer"}))
    if status != 200:
        return {"board_unavailable":1}
    if single and not any(len(o.get("sides") or {})==1 for o in board["offers"]):
        return {"no_single_offers":1}
    journal = single_offer.journal(root) if single else root
    file = journal/op.FILE
    reserve = file.is_file() and file.stat().st_size >= op.CAP*.7
    if single and reserve:
        return {"reserve_full":1}
    deadline = start + budget
    stats, original, extra, catalogs, pages, cache, fit = Counter(),[],[],{},{},{},{}
    if single:
        cursor_key = "soccer:single-roles-1217"
        offset = op.cursor(journal,cursor_key)
        batch = one._queue(root,journal,"soccer",board["offers"],doc,now,stats,deadline-.6*budget,offset)
        queue = [(s,o,f,g,p,c) for s,_,o,f,g,p,c in batch]
    else:
        batch = pair._queue(root,"soccer",board["offers"],doc,now,stats,deadline-.6*budget)
        queue = [(s,o,f,g,p,"new") for s,o,f,g,p in batch]
    stats["join_ms"] = int((time.monotonic()-start)*1000)
    checked = exp.research._checked_paths(root.parent,exp.history)
    stop = deadline-min(.12,budget*.2)
    number = version(single) if queue and not reserve else None
    for shell,o,f,game,people,cohort in queue:
        if time.monotonic() >= stop or len(original) >= (one.MAX_ROWS if single else 80):
            break
        try:
            # _estimate caches just this player's verified sample and original stat page.
            # It calls the same pair._inputs for one-sided and two-sided offers.
            result,reason = one._estimate(root,checked,"soccer",game,people,f,now,stop,catalogs,pages,cache)
            if reason:
                stats[reason]+=1
                continue
            data, = cache.values()
            if single:
                result["evidence"].update(scope_protocol=one.PROTOCOL,cohort=cohort,input_cutoff=f["made_at"])
                triple = None
            else:
                result,triple = pair.soccer.project(f,*data)
                result["evidence"]["scope_protocol"] = pair.PROTOCOL
            original.append(_receipt(o,f,game,now,single,shell["candidate_version"],result,triple,"played_role_mixture"))
        except TimeoutError:
            break
        except (ValueError,KeyError,TypeError,AttributeError,ArithmeticError,OSError,sqlite3.Error,RuntimeError) as exc:
            stats["input_error_"+type(exc).__name__]+=1
            continue
        if (not number or cohort != "new" or time.monotonic() >= stop
                or op.ts(o["observed_at"]) < op.ts(REGISTERED)):
            continue
        try:
            (page_key,(page,_)), = pages.items()
            if page_key[2:] != (people[0],pair.utc(f["made_at"])):
                stats["precision_page_changed"]+=1
                continue
            if not single and one.adapters.finish({k:v for k,v in o.items() if k!="revision"})["revision"] != o["revision"]:
                stats["precision_bad_quote_revision"]+=1
                continue
            answer = _trial(root,f,data,page,single,number,fit,stop)
            if answer:
                receipt = _receipt(o,f,game,now,single,number,*answer,"soccer_precision")
                extra.append(receipt)
                stats["precision_"+receipt.get("missing","prepared")]+=1
        except Exception as exc:
            # Never let a failed supplemental trial discard an original observation.
            stats["precision_error_"+type(exc).__name__]+=1
    cursor = None
    if single and stats["visited"] and (offset or stats["scan_deferred"]):
        cursor=(cursor_key, offset+stats["visited"])
    remaining = deadline-time.monotonic()
    if (original or cursor) and remaining>0:
        # Full controls first. A short write must always favor existing work.
        stats.update(op.write(journal,original,cursor=cursor,clock=clock,budget=min(.12,remaining)))
    remaining = deadline-time.monotonic()
    if (extra and remaining>0 and not stats.get("deferred") and not stats.get("paused")
            and not stats.get("reserve_full") and stats["forecast"]+sum(
                n for k,n in stats.items() if k.startswith("missing:"))==len(original)):
        try:
            if not single:
                _index_passes(journal,extra)
            remaining=deadline-time.monotonic()
            if remaining<=0:
                raise TimeoutError("supplement write deferred")
            for k,v in op.write(journal,extra,clock=clock,budget=min(.1,remaining)).items():
                stats["precision_saved_"+k]=v
        except Exception as exc:
            stats["precision_write_error_"+type(exc).__name__]+=1
    stats["queued"]=len(queue)-stats["forecast"]-sum(v for k,v in stats.items() if k.startswith("missing:"))
    stats["elapsed_ms"]=int((time.monotonic()-start)*1000)
    return dict(stats)


def observe(root, sport, doc, *, single=False, clock=time.time, budget=.7):
    """Drop-in only at the post-publication worker's two role entry points."""
    legacy=one.observe if single else pair.observe
    if (sport != "soccer" or os.getenv(SWITCH,"1") != "1" or not op.on(sport) or budget<=0
            or os.getenv(pair.SWITCH["soccer"],"1")!="1" or not doc or doc.get("sport")!="soccer"
            or root.resolve()!=exp.boards.root(sport).resolve() or op.ts(doc["at"])<op.ts(REGISTERED)
            or (single and (not single_offer.enabled() or os.getenv(one.SWITCH,"1")!="1"))):
        return legacy(root,sport,doc,clock=clock,budget=budget)
    return _observe(root,doc,single,clock,budget)
