"""Bounded, independent observation after publication. No imports from the web app."""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import json
import os
import shutil
import sqlite3
import time
import zlib

from .period_model import SOURCES, VERSION, PROTOCOL, Skip, canonical, digest, eligible, history_pair, instant

LIMIT_MB = 24
SOFT_MB = 18
ROOM_MB = 1024
END = instant("2027-01-14T00:00:00Z")
WATCH_TO = instant("2027-01-24T00:00:00Z")
DIR = "pg09"
DDL = """
CREATE TABLE IF NOT EXISTS predictions(
 seq INTEGER PRIMARY KEY, k TEXT NOT NULL UNIQUE, fixture TEXT NOT NULL, starts INTEGER NOT NULL,
 attr TEXT NOT NULL, data BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS by_fixture ON predictions(fixture,starts);
CREATE INDEX IF NOT EXISTS by_provider ON predictions(attr);
CREATE TABLE IF NOT EXISTS checked(fixture TEXT PRIMARY KEY, stamp INTEGER NOT NULL) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS revisions(
 id INTEGER PRIMARY KEY, k TEXT NOT NULL, at TEXT NOT NULL, state TEXT NOT NULL, observed REAL, evidence TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS by_prediction ON revisions(k,id);
CREATE TABLE IF NOT EXISTS passes(day TEXT PRIMARY KEY, builds INTEGER, previous TEXT, counts TEXT) WITHOUT ROWID;
"""


def utcnow():
    return datetime.now(timezone.utc)


def pack(data):
    return zlib.compress(canonical(data).encode(), 2)


def unpack(data):
    r=json.loads(zlib.decompress(data))
    if r["version"] != VERSION or r["protocol"] != PROTOCOL:
        raise ValueError("unknown_observation")
    return r


def size(db):
    return db.execute("pragma page_count").fetchone()[0]*db.execute("pragma page_size").fetchone()[0]


def ledger(path):
    db = sqlite3.connect(path, timeout=0.06)
    try:
        db.execute("PRAGMA cache_size=-512")
        db.execute("PRAGMA temp_store=MEMORY")
        limit = LIMIT_MB * 1024**2 // db.execute("pragma page_size").fetchone()[0]
        if db.execute(f"PRAGMA max_page_count={limit}").fetchone()[0] > limit:
            raise ValueError("full")
        db.executescript(DDL)
        return db
    except Exception:
        db.close()
        raise


def provider(o):
    """Only a fast read hint. Never use this key to resolve a person."""
    return digest([VERSION, o["sport"],o["platform"],o["event_id"],o["player_id"],
                   o["stat"],o["scope"],float(o["line"]) or 0.,sorted(o["sides"])])


def acquire(db, directory, doc, end, *, clock=utcnow, known=None):
    """Group before selecting any quote. Skip exact duplicate offers only once, exclude conflicts."""
    totals, ready = Counter(), defaultdict(list)
    sport, at = doc["sport"], doc["built_at"]
    now = clock()
    if now >= END or instant(at)>now or (now-instant(at)).total_seconds()>180:
        return {"expired": len(doc["rows"])}
    for row in doc["rows"]:
        try:
            o = eligible(sport,row,at,now)
            ready[provider(o)].append(row)
        except Skip as e:
            totals[str(e)] += 1
        except (TypeError,ValueError,KeyError,AttributeError,OverflowError):
            totals["malformed"] += 1
    if not ready:
        return dict(totals)

    # Identify conflicting source aliases before the time budget can cut the cohort short.
    resolved = Counter()
    def source_hint(row):
        o, log = row["offer"], row["research_log"]
        players=sorted(log.get("participants") or [log["player_id"]])
        return digest([log["event_id"],players,o["stat"],o["scope"],o["platform"],
                       float(o["line"]) or 0.,sorted(o["sides"])])
    for group in ready.values():
        for row in group:
            resolved[source_hint(row)] += 1
    candidates=[]
    for attr, group in ready.items():
        if len(group) > 1 and len({canonical(g["offer"]) for g in group}) != 1:
            totals["simultaneous_conflict"] += len(group)
            continue
        if resolved[source_hint(group[0])] != len(group):
            totals["resolved_conflict"]+=len(group)
            continue
        totals["duplicate"] += len(group)-1
        if db.execute("SELECT 1 FROM predictions WHERE attr=? LIMIT 1",(attr,)).fetchone():
            totals["retained"] += 1
            continue
        candidates.append((attr,group[0]))

    if not candidates:
        return dict(totals)
    if size(db) >= SOFT_MB*1024**2:
        totals["limit"] += len(candidates)
        return dict(totals)
    evaluate = history_pair(directory,sport,doc,known=known)
    pending = defaultdict(list)
    # Adjudicate all lines for the same individual together. No clock-dependent conflict wins.
    order = sorted(candidates,key=lambda x:(x[1]["offer"]["event_id"],x[1]["offer"]["player_id"],x[0]))
    for i,(attr,row) in enumerate(order):
        if time.monotonic() >= end:
            totals["budget"] += len(order)-i
            break
        try:
            obj=evaluate(row)
            pending[obj["key"]].append((attr,obj,row["quote"]["expires_at"]))
        except Skip as e:
            totals[str(e)] += 1
        except (KeyError,ValueError,AttributeError,TypeError,IndexError,OverflowError):
            totals["proof_error"] += 1

    issued=clock()
    stamp=issued.isoformat()
    for key, matches in pending.items():
        if len(matches) != 1:
            totals["resolved_conflict"] += len(matches)
            continue
        attr,obj,expires = matches[0]
        start=instant(obj["start"])
        if not now <= issued < min(start,instant(expires),END):
            totals["expired"]+=1
            continue
        obj["issued_at"] = stamp
        obj["expires_at"] = expires
        payload = pack(obj)
        if len(payload)>4096 or size(db)>=SOFT_MB*1024**2:
            totals["limit"]+=1
            continue
        done=db.execute("INSERT INTO predictions(k,fixture,starts,attr,data) VALUES(?,?,?,?,?) ON CONFLICT(k) DO NOTHING",
                        (key,obj["event"],int(start.timestamp()),attr,payload)).rowcount
        totals["recorded" if done else "retained"]+=1
    return dict(totals)


def observe(db, directory, sport, end, stamp):
    from . import cod_extra, settle
    from .period_outcomes import numeric

    at = int(stamp.timestamp())
    # A bounded revisit also catches withdrawal or a new split after a corrected box.
    fixtures = db.execute("""SELECT p.fixture,coalesce(c.stamp,0) t FROM predictions p LEFT JOIN checked c
          ON p.fixture=c.fixture WHERE p.starts < ? AND coalesce(c.stamp,0) < ?
          GROUP BY p.fixture ORDER BY t ASC,min(p.starts),p.fixture LIMIT 3""",(at,at-3600)).fetchall()
    changed=0
    for eid,_ in fixtures:
        if time.monotonic()>=end:
            break
        iso = stamp.isoformat()
        boxes = settle.event_rows(directory/"history.db",sport,eid,iso)
        detail = settle.event_rows(directory/"splits"/"history.db",sport,eid,iso) if sport != "cod" else []
        if len(boxes) >= 2000 or len(detail) >= 2000:
            raise ValueError("event_overflow")
        scores = cod_extra.read_scores(directory) if sport == "cod" else {}
        checked=True
        for k, data in db.execute("SELECT k,data FROM predictions WHERE fixture=?",(eid,)):
            if time.monotonic()>=end:
                checked = False
                break
            previous=db.execute("SELECT state,observed,evidence FROM revisions WHERE k=? ORDER BY id DESC LIMIT 1",(k,)).fetchone()
            observation = numeric(unpack(data),boxes,detail,scores,iso)
            revision = observation["status"],observation["result"],observation["evidence"]
            if previous != revision:
                db.execute("INSERT INTO revisions(k,at,state,observed,evidence) VALUES(?,?,?,?,?)",
                           (k,iso,*revision))
                changed+=1
        if checked:
            db.execute("INSERT INTO checked VALUES (?,?) ON CONFLICT(fixture) DO UPDATE SET stamp=excluded.stamp",(eid,at))
    return changed


def run_one(root, sport, end, *, clock=utcnow, known=None):
    from . import member
    start = clock()
    if sport not in SOURCES or start >= WATCH_TO:
        return {"status":"closed"}
    if not (root / sport / "history.db").is_file():
        return {"status":"no_history"}
    if shutil.disk_usage(root).free < ROOM_MB*1024**2:
        return {"status":"reserve"}
    path = root / DIR
    path.mkdir(exist_ok=True)
    with closing(ledger(path/f"{sport}.db")) as db:
        doc = member.read_snapshot(root,sport,start,cache=False) if start < END else None
        stats = {}
        if doc and time.monotonic() < end:
            key = start.date().isoformat()
            period = db.execute("SELECT builds,previous,counts FROM passes WHERE day=?",(key,)).fetchone()
            if not period or period[1] != doc["built_at"]:
                counts = Counter(json.loads(period[2]) if period else {})
                with db:
                    stats = acquire(db,root/sport,doc,end,clock=clock,known=known)
                    counts.update(stats)
                    db.execute("INSERT INTO passes VALUES(?,?,?,?) ON CONFLICT(day) DO UPDATE SET "
                               "builds=excluded.builds,previous=excluded.previous,counts=excluded.counts",
                               (key,(period[0] if period else 0)+1,doc["built_at"],canonical(counts)))
        with db:
            changed = observe(db,root/sport,sport,end,clock()) if time.monotonic() < end else 0
        return {"status":"ok" if doc or start>=END else "no_snapshot", "bytes":size(db),
                "pass":stats,"corrections_or_results":changed}


def run(root, seconds=2.0):
    """No new scheduler or network. Oldest visited sport is next after a restart."""
    if os.environ.get("SPORTS_PERIOD_TRIAL","1") not in ("1","true","on"):
        return {"status":"off"}
    root = Path(root)
    path = root / DIR
    now = utcnow()
    if now >= WATCH_TO or seconds < .2:
        return {"status":"inactive"}
    end = time.monotonic()+min(seconds,2.0)
    def age(s):
        file = path / (s+".status")
        return file.stat().st_mtime if file.exists() else 0
    if not root.is_dir() or shutil.disk_usage(root).free < ROOM_MB*1024**2:
        return {"status":"reserve"}
    # Advance the marker even if the selected sport has no history yet.
    path.mkdir(exist_ok=True)
    selected = min(SOURCES,key=age)
    try:
        status = run_one(root,selected,end)
    except Exception as exc:
        status = {"status":"error","kind":type(exc).__name__}
    report = dict(status,sport=selected,at=now.isoformat(),version=VERSION,protocol=PROTOCOL)
    if path.is_dir():
        dst = path/(selected+".status")
        tmp = path/(selected+".tmp")
        tmp.write_text(canonical(report),encoding="utf-8")
        os.replace(tmp,dst)
    return report
