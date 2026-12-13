"""Owner-only PG-09 evidence. Ordered pages with immutable count and revision bounds."""
from contextlib import closing
import json
import sqlite3
import zlib

from .period_trials import DIR, VERSION, PROTOCOL, SOURCES, unpack, size


def admin(req, root):
    if req.role != "admin":
        return 403, {"error":"admin_only"}
    q = req.query or {}
    sport = q.get("sport")
    try:
        if sport not in SOURCES or set(q) - {"sport","after","top","last"}:
            raise ValueError
        after = int(q.get("after",0))
        if after < 0 or after and ("top" not in q or "last" not in q):
            raise ValueError
        if ("top" in q) != ("last" in q):
            raise ValueError
        path = root / "new_sports" / DIR / f"{sport}.db"
        summary = path.with_suffix(".status")
        result = dict(version=VERSION,protocol=PROTOCOL,sport=sport,rows=[],after=after,
                      top=0,last=0,release=False,report=None)
        if summary.exists() and summary.stat().st_size <= 8192:
            result["report"] = json.loads(summary.read_bytes())
        if not path.is_file():
            return (409,{"error":"cursor_lost"}) if "top" in q else (200,result)
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True,timeout=.1)) as db:
            db.execute("PRAGMA query_only=1")
            db.execute("BEGIN")
            count,rev=db.execute("SELECT coalesce(max(rowid),0),(SELECT coalesce(max(id),0) FROM revisions) FROM predictions").fetchone()
            top,last=int(q.get("top",count)),int(q.get("last",rev))
            if not (0<=after<=top<=count and 0<=last<=rev):
                raise ValueError
            result.update(top=top,last=last,bytes=size(db))
            if not after:
                result["coverage_by_day"] = [
                    dict(day=day,passes=n,last_board=dt,observations=json.loads(c))
                    for day,n,dt,c in db.execute("SELECT day,builds,previous,counts FROM passes ORDER BY day DESC LIMIT 45")]
            rows=db.execute("""SELECT p.rowid,p.data,r.state,r.observed,r.at,r.evidence FROM predictions p
               LEFT JOIN revisions r ON r.id=(SELECT max(id) FROM revisions WHERE k=p.k AND id<=?)
               WHERE p.rowid>? AND p.rowid<=? ORDER BY p.rowid LIMIT 100""",(last,after,top)).fetchall()
        for i,data,state,observed,at,evidence in rows:
            result["rows"].append({"id":i,"record":unpack(data),"status":state or "pending",
                                   "outcome":observed,"known_at":at,"evidence":evidence})
        if rows and rows[-1][0] < top:
            result["next"] = rows[-1][0]
        return 200,result
    except (ValueError,TypeError,OverflowError):
        return 400, {"error":"bad_cursor"}
    except (OSError,sqlite3.Error,KeyError,zlib.error):
        return 503, {"error":"trial_unavailable"}
