"""Dota private research outcomes when a game was first captured while live.

First-seen times cannot prove when the final scoreboard was known. Never trust
them for this path. Read a finished game snapshot twice on a real refresh,
require the complete final score and both rosters, and timestamp it NOW.
No map mutation, new forecast, shared fit input, entry or customer receipt.
"""
from collections import Counter, defaultdict
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import time
import zlib

from . import esports_single, event_clock, opportunity as op

SERIES = 8
MAX_REFS = 96
BUDGET = .85
MARGIN = 7 * 86400
FLAGS = ("forfeit", "is_forfeit", "remake", "is_remake", "walkover", "is_walkover",
         "abandoned", "cancelled", "nullified")
# Refuse an abnormal flag if the collector supplies one. DLTV does not
# always name forfeits, so independently reconcile all games with the score.
_ABNORMAL = " OR ".join(
    f"lower(coalesce(to_jsonb({src})->>'{flag}','false')) NOT IN ('false','0','no','')"
    for src in ("s", "g") for flag in FLAGS)
SQL = f"""SELECT s.series_id, s.team1_id, s.team2_id, s.best_of, s.score1, s.score2,
       s.started_at AS series_start, s.ended_at, s.scraped_at, s.status,
       g.map_id,g.number,g.started_at,g.duration_seconds,g.winner_team_id,
       ({_ABNORMAL}) AS abnormal,
       ARRAY(SELECT ARRAY[p.player_id::bigint,p.team_id::bigint,p.kills,p.deaths,p.assists]
             FROM dota.game_players p WHERE p.map_id=g.map_id ORDER BY p.slot LIMIT 11) AS scoreboard
       FROM dota.series s JOIN dota.games g USING(series_id)
       WHERE s.series_id=ANY(%s) AND s.status='finished' AND s.ended_at<now()
       AND s.scraped_at>=s.ended_at ORDER BY s.series_id,g.number LIMIT %s"""


def _check(ok, why):
    if not ok:
        raise ValueError(why)


def _expired(stop):
    if time.monotonic() >= stop:
        raise TimeoutError("postgame time budget")


def _board(sid, exported, fresh, at):
    """Cross-check the bounded second source observation against the first."""
    _check(fresh and len(fresh) == len(exported) <= 5, "missing_games")
    fresh = sorted(fresh, key=lambda x: x["number"])
    exported = sorted(exported, key=lambda x: x["number"])
    s = fresh[0]
    bo, teams, scores = s["best_of"], (s["team1_id"], s["team2_id"]), (s["score1"], s["score2"])
    _check(bo in (3, 5) and all(type(x) is int and x > 0 for x in teams)
           and teams[0] != teams[1] and all(type(n) is int and n >= 0 for n in scores)
           and max(scores) == bo//2 + 1 and sum(scores) == len(fresh) <= bo, "series_score")
    end, scrape, start = map(op.ts, (s["ended_at"], s["scraped_at"], s["started_at"]))
    _check(at-MARGIN < start < end <= scrape <= at and
           abs(op.ts(s["series_start"])-start) <= 60, "series_clock")
    _check(exported[0]["timing_verified"] is False, "native_path")
    _check(len({r["map_id"] for r in fresh}) == len(fresh), "repeated_game")
    wins, games, lineup, finish = Counter(), [], None, start
    for n, (g, r) in enumerate(zip(exported, fresh), 1):
        _check(r["status"] == "finished" and r["abnormal"] is False
               and all(r[k] == s[k] for k in ("team1_id","team2_id","score1","score2","best_of",
                                               "series_start","ended_at","scraped_at"))
               and r["series_id"] == g["series_id"] == sid and r["number"] == g["number"] == n
               and r["map_id"] == g["map_id"] and r["map_id"] and r["winner_team_id"] == g["winner_team_id"]
               and g["maps_played"] == len(fresh) and g["best_of"] == bo and g["winner_team_id"] in teams
               and set(teams) == {g["radiant_team_id"],g["dire_team_id"]}, "map_identity")
        _check(max(wins.values(), default=0) < bo//2+1, "extra_game")
        wins[g["winner_team_id"]] += 1
        game, length = op.ts(r["started_at"]), r["duration_seconds"]
        _check(type(length) is int and length > 0 and length == g["duration_seconds"] and
               finish <= game < game + length <= end and op.ts(g["started_at"]) == op.ts(s["series_start"])
               and op.ts(g["ended_at"]) == end and end <= op.ts(g["observed_at"]) <= at
               and (g["timing_verified"] is True or op.ts(g["observed_at"]) == scrape), "map_clock")
        finish = game + length
        box = r["scoreboard"]
        _check(len(box) == 10 and all(len(line) == 5 and all(type(v) is int and v >= 0 for v in line)
                                      and line[0] and line[1] for line in box), "missing_stat")
        box = sorted([list(line) for line in box])
        _check(box == sorted([[p[k] for k in ("player_id","team_id","kills","deaths","assists")]
                              for p in g["players"]]), "changed_board")
        roster = [(p[0],p[1]) for p in box]
        _check(len({p for p, _ in roster}) == 10 and Counter(t for _, t in roster) == Counter({t:5 for t in teams})
               and (lineup is None or lineup == roster), "changed_roster")
        lineup = roster
        games.append([r["map_id"], game, length, g["winner_team_id"], box])
    _check(finish == end and tuple(wins[t] for t in teams) == scores, "unconfirmed_final")
    return dict(v="dota-completed-1", event=sid, start=start, series_start=op.ts(s["series_start"]),
                end=end, scraped=scrape, read=at, teams=teams, scores=scores, games=games)


def _receipt(db, ref, rid, opp, doc, single):
    """A mutable pending pointer is never enough to establish event, scope or line."""
    from dota_projection_candidate import stat_key
    d, i = doc["dltv"], doc["identity"]
    terms = dict(sport="dota",event=str(d["series_id"]),player=str(d["player_id"]),
                 stat=stat_key(i["stat"]),period="maps1_2",platform=i["platform"],
                 offer=str(i["offer_id"]),revision=str(i["revision"]),ref=ref,
                 version=f'{i["model_version"]}@{i["artifact_id"]}',line=i["line"],
                 baseline=doc["projection"],locator=[rid,opp],sides_offered=sorted(doc["offered_sides"]))
    seals = []
    for key, sealed, body, digest in db.execute("""SELECT k,sealed,body,receipt FROM pairs
               WHERE ref=? AND sport='dota' LIMIT 9""",(ref,)):
        stream = zlib.decompressobj()
        stream.decompress(body,8192)
        _check(stream.eof and not stream.unused_data,"invalid_receipt_size")
        payload = op.verified(body,digest)
        row, = payload["forecasts"]
        _check(payload["sealed"]==op.iso(sealed) and op.identity(row)==key
               and all(row[k]==v for k,v in terms.items())
               and op.ts(row["baseline_at"])==op.ts(doc["made_at"])
               and op.ts(row["quote_at"])==op.ts(doc["provenance"]["offer"]["listed_at"])
               and op.ts(row["start"])<=min(op.ts(doc["start_utc"]),op.ts(d["series_start"]))
               and (esports_single.valid(row) if single else row["sides_offered"]==["over","under"])
               and (not os.environ.get("RENDER_SERVICE_ID") or row["environment"]=="production"),
               "receipt_mismatch")
        seals.append(sealed)
    _check(0<len(seals)<=8,"missing_receipts")
    return max(seals)


def _claim(doc, ref, rid, opp, sealed, board):
    """Validate the exact frozen forecast, including all ten pregame IDs."""
    import dota_history, dota_identity
    from dota_projection_candidate import stat_key
    d, i = doc["dltv"], doc["identity"]
    _check(doc["id"] == rid and op.digest(["dota", rid]) == ref and
           op.digest({k:v for k,v in doc.items() if k != "id"}) == rid and
           doc["kind"] == "dota_prematch_forecast_v1" and doc["provenance"]["all_inputs_before_made_at"] is True
           and d["series_id"] == board["event"] and dota_history.scope_numbers(i["scope"]) == [1,2],
           "wrong_forecast")
    roster = sorted((str(p),str(t)) for p,t,_ in doc["inputs"]["lineup"])
    _check(roster == sorted((str(p),str(t)) for p,t,*_ in board["games"][0][4]) and
           (str(d["player_id"]),str(d["team_id"])) in roster and
           {str(d["team_id"]), str(opp)} == {str(t) for t in board["teams"]}, "lineup_mismatch")
    _check(op.ts(doc["made_at"]) <= sealed < min(board["start"],board["series_start"]) and
           abs(board["start"] - op.ts(d["series_start"])) <= dota_identity.MOVED_START_S, "not_prematch")
    indices = {"kills":(2,), "assists":(4,), "deaths":(3,), "kills_assists":(2,4)}[stat_key(i["stat"])]
    return sum(p[k] for game in board["games"][:2] for p in game[4]
               if str(p[0]) == str(d["player_id"]) for k in indices)


def _save(folder, rows, boards, clock, stop, counts):
    """One immutable proof per source revision and result ID in private research only."""
    proofs = {str(s):event_clock._proof("dota",s,True,op.iso(b["read"]),op.iso(b["start"]),
              ["dota-completed-1",s,b["games"][0][:2]]) for s,b in boards.items()}
    if not proofs:
        return
    _expired(stop)
    event_clock._persist(folder,"dota",proofs,clock=clock)
    with closing(sqlite3.connect((folder/op.FILE).resolve().as_uri()+"?mode=rw",uri=True,timeout=.025)) as db, db:
        db.set_progress_handler(lambda: int(time.monotonic() >= stop), 2000)
        db.execute(f"PRAGMA max_page_count={op.CAP // db.execute('PRAGMA page_size').fetchone()[0]}")
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='audit_clock'").fetchone():
            counts["clock_unavailable"] += len(rows)
            return
        db.execute("""CREATE TABLE IF NOT EXISTS dota_final_observations(
            id INTEGER PRIMARY KEY, ref TEXT NOT NULL, digest TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS dota_final_boards(
            digest TEXT PRIMARY KEY, doc BLOB NOT NULL) WITHOUT ROWID""")
        for table in ("dota_final_boards","dota_final_observations"):
            for action in ("UPDATE","DELETE"):
                db.execute(f"""CREATE TRIGGER IF NOT EXISTS {table}_{action} BEFORE {action}
                    ON {table} BEGIN SELECT RAISE(ABORT,'sealed outcome'); END""")
        snapshots = {}
        for ref, rid, sid, actual in rows:
            _expired(stop)
            b = boards[sid]
            existing = event_clock.find(db,"dota",str(sid), clock())
            if not existing or existing["source"]["source_digest"] != proofs[str(sid)]["source_digest"]:
                counts["clock_conflict"] += 1
                continue
            last = db.execute("""SELECT r.id,b.doc,x.digest FROM results r
                              LEFT JOIN dota_final_observations x ON x.id=r.id AND x.ref=r.ref
                              LEFT JOIN dota_final_boards b ON b.digest=x.digest
                              WHERE r.ref=? ORDER BY r.id DESC LIMIT 1""",(ref,)).fetchone()
            if last:
                if not last[1]:
                    counts["existing_native"] += 1
                    continue
                old = json.loads(last[1])
                if (hashlib.sha256(last[1]).hexdigest()!=last[2] or old["event"]!=sid
                        or old["scraped"] > b["scraped"] or old["read"] > b["read"]
                        or (old["scraped"]==b["scraped"] and old["games"]!=b["games"])
                        or [g[:2] for g in old["games"]] != [g[:2] for g in b["games"]]):
                    counts["revision_conflict"] += 1
                    continue
            result = op.resolution("dota",rid,actual,op.iso(b["read"]))
            status = op._resolve(db,result,clock)
            counts[status] += 1
            if status in ("settled","corrected"):
                result_id = db.execute("SELECT last_insert_rowid()").fetchone()[0]
                if sid not in snapshots:
                    blob = op.encode(b)
                    snapshots[sid] = hashlib.sha256(blob).hexdigest()
                    db.execute("INSERT OR IGNORE INTO dota_final_boards VALUES(?,?)",(snapshots[sid],blob))
                db.execute("INSERT INTO dota_final_observations VALUES(?,?,?)",(result_id,ref,snapshots[sid]))
        _expired(stop)


def observe(cur, folder, maps, *, clock=time.time, budget=BUDGET):
    """Only called on an actual, read-only Dota worker refresh, never a cached or replayed one."""
    if os.getenv("SCOUT_DOTA_POSTGAME","1") == "0" or not op.on("dota"):
        return {}
    stop = time.monotonic() + min(BUDGET, budget)
    folders = [Path(folder)]
    if esports_single.enabled("dota"):
        folders.append(Path(folder)/esports_single.STORE)
    folders = [p for p in folders if event_clock.enabled(p,"dota") and (p/op.FILE).stat().st_size < op.CAP*.75]
    if not folders or shutil.disk_usage(folder).free < op.MIN_FREE:
        return {}
    now = clock()
    exported = defaultdict(list)
    if len(maps) > 9000:
        return {"map_budget":1}
    for g in maps:
        if g.get("number")==1 and g.get("timing_verified") is False and now-MARGIN < op.ts(g["ended_at"]) <= now:
            exported[g["series_id"]]
    if not exported:
        return {}
    for g in maps:
        if g.get("series_id") in exported:
            exported[g["series_id"]].append(g)

    # Only saved first quotes can request work. The native pending queue
    # rotates by last check. Do not advance it or alter its selection policy.
    work, ids, counts = defaultdict(list), set(), Counter()
    with closing(sqlite3.connect((Path(folder)/"forecasts.db").resolve().as_uri()+"?mode=ro",
                                 uri=True,timeout=.025)) as source:
        for path in folders:
            _expired(stop)
            with closing(op.reader(path)) as db:
                db.set_progress_handler(lambda: int(time.monotonic() >= stop),2000)
                for ref,locator in db.execute("""SELECT ref,locator FROM pending p WHERE sport='dota' AND start BETWEEN ? AND ? AND length(locator)<512
                    ORDER BY checked,start LIMIT ?""",(now-MARGIN,now,MAX_REFS)):
                    _expired(stop)
                    try:
                        rid,opp = json.loads(locator)
                        _check(isinstance(rid,str) and len(rid)==64,"invalid_id")
                    except (ValueError,TypeError):
                        counts["invalid_locator"] += 1
                        continue
                    doc = source.execute("""SELECT series_id,body FROM forecasts
                            WHERE id=? AND length(body)<32768""",(rid,)).fetchone()
                    if not doc or not str(doc[0]).isdigit() or int(doc[0]) not in exported:
                        continue
                    sid = int(doc[0])
                    if sid not in ids and len(ids) >= SERIES:
                        counts["series_budget"] += 1
                        continue
                    try:
                        seal = _receipt(db,ref,rid,opp,json.loads(doc[1]),path!=Path(folder))
                    except (ValueError, KeyError, TypeError, OverflowError, zlib.error):
                        counts["invalid_receipt"] += 1
                        continue
                    ids.add(sid)
                    work[path].append((ref,rid,opp,seal,sid,doc[1]))
    if not ids:
        return dict(counts)
    _expired(stop)
    # Last statement on the existing read-only connection. One bounded
    # lookup, no retry, no extra session, no effect on the earlier export.
    millis = min(350, int((stop-time.monotonic())*1000)-50)
    if millis <= 0:
        return {"time_budget":1}
    cur.execute(f"SET LOCAL statement_timeout={millis}")
    cur.execute(SQL,(sorted(ids),5*SERIES+1))
    records = cur.fetchall()
    at = clock()
    if len(records)>5*SERIES:
        return {"row_budget":1}
    records_by_id = defaultdict(list)
    for r in records:
        records_by_id[r["series_id"]].append(r)
    boards = {}
    for sid in ids:
        _expired(stop)
        try:
            boards[sid] = _board(sid,exported[sid],records_by_id[sid],at)
        except (ValueError, KeyError, TypeError, OverflowError):
            counts["insufficient_final_evidence"] += 1
    for path, items in work.items():
        rows = []
        for ref,rid,opp,seal,sid,raw in items:
            if sid not in boards:
                continue
            _expired(stop)
            try:
                actual = _claim(json.loads(raw),ref,rid,opp,seal,boards[sid])
                rows.append((ref,rid,sid,actual))
            except (ValueError,KeyError,TypeError,OverflowError):
                counts["unmatched_receipt"] += 1
        if rows:
            _save(path,rows,{row[2]:boards[row[2]] for row in rows},clock,stop,counts)
    return dict(counts)
