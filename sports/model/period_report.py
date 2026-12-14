"""Point-in-time private receipts for the split trial, with paired point errors."""

from collections import defaultdict
from contextlib import closing
import json
import sqlite3
import time
import zlib
from pathlib import Path

from forecast_feedback import opportunity as op
from . import period_roles as roles, period_book as book


def admin(req, base):
    if (req.query or {}).get("basis") == "pairs":
        from . import pair_forms as pf, pair_store as ps

        return _page(
            req, base, "pairs", ps.DIRECTORY, pf.MODEL, pf.DIGEST, lambda sport: pf.enabled(), ps.decode
        )
    return _page(req, base, "splits", book.DIR, roles.MODEL, roles.PROTOCOL, roles.enabled, book.unpack)


def _page(req, base, basis, directory, version, protocol, enabled, unpack):
    if req.role != "admin":
        return 403, {"error": "admin_only"}
    params = req.query or {}
    sport = params.get("sport")
    if (
        sport not in roles.STATS
        or params.get("basis") != basis
        or set(params) - {"sport", "basis", "after", "top", "last"}
    ):
        return 400, {"error": "study_parameters"}
    path = Path(base) / "new_sports" / directory / (sport + ".db")
    result = dict(
        sport=sport,
        basis=basis,
        version=version,
        protocol=protocol,
        release=False,
        activated=enabled(sport),
        top=0,
        last=0,
        rows=[],
        worker=None,
    )
    try:
        if ("last" in params) != ("top" in params) or ("after" in params and "top" not in params):
            raise ValueError
        if not path.is_file():
            return (409, {"error": "snapshot_lost"}) if "top" in params else (200, result)
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.05)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            total, revision = db.execute("""SELECT coalesce(max(seq),0),
                             (SELECT coalesce(max(seq),0) FROM outcomes) FROM pregame""").fetchone()
            top, last, after = (
                int(params.get("top", total)),
                int(params.get("last", revision)),
                int(params.get("after", 0)),
            )
            if not (0 <= after <= top <= total and 0 <= last <= revision):
                raise ValueError
            result.update(top=top, last=last, bytes=path.stat().st_size)
            status = db.execute("SELECT doc FROM worker WHERE id=1").fetchone()
            if status:
                result["worker"] = json.loads(status[0])
                age = time.time() - result["worker"]["checked"]
                result["worker"].update(age_seconds=int(age), stale=not 0 <= age < 1200)
            rows = db.execute(
                """SELECT p.seq,p.k,p.body,p.digest,o.result,o.revision FROM pregame p
                LEFT JOIN outcomes o ON o.seq=(SELECT max(seq) FROM outcomes WHERE k=p.k AND seq<=?)
                WHERE p.seq>? AND p.seq<=? ORDER BY p.seq LIMIT 80""",
                (last, after, top),
            ).fetchall()
    except (ValueError, OverflowError, TypeError):
        return 400, {"error": "bad_cursor"}
    except (OSError, sqlite3.Error, KeyError):
        return 503, {"error": "unavailable"}
    try:
        for seq, key, body, digest, payload, revision in rows:
            item = unpack(body, digest, key)
            if item["quote"]["sport"] != sport:
                raise ValueError
            outcome = json.loads(payload) if payload is not None else {"state": "pending"}
            if payload is not None and revision != op.digest(
                {k: v for k, v in outcome.items() if k != "known"}
            ):
                raise ValueError
            result["rows"].append(dict(id=seq, key=key, digest=digest, record=item, result=outcome))
        if rows and rows[-1][0] < top:
            result["next"] = rows[-1][0]
        return 200, result
    except (ValueError, TypeError, KeyError, OverflowError, zlib.error):
        return 503, {"error": "integrity"}


def summarize(pages):
    """Strict, complete export. No hit rate or entry return from stat means."""
    expected = 1
    seen = set()
    header = None
    group = defaultdict(list)
    for page in pages:
        fields = tuple(page[k] for k in ("sport", "basis", "top", "last", "protocol", "version"))
        if header is None:
            header = fields
        if fields != header or page["basis"] != "splits" or page["protocol"] != roles.PROTOCOL:
            raise ValueError("mixed pages")
        for row in page["rows"]:
            receipt = row["record"]
            q = receipt["quote"]
            model = receipt["forecast"]["model"]
            if (
                row["id"] != expected
                or row["key"] in seen
                or row["digest"] != op.digest(receipt)
                or roles.identity(q, model) != row["key"]
                or q["sport"] != header[0]
                or receipt["protocol"] != roles.PROTOCOL
                or receipt["production"] is not True
                or max(op.ts(q["seen"]), op.ts(q["history_at"])) > op.ts(receipt["issued"])
                or not op.ts(roles.REGISTERED)
                <= op.ts(receipt["issued"])
                <= op.ts(receipt["sealed"])
                < book.cutoff(q)
            ):
                raise ValueError("invalid comparison")
            # Historical releases remain isolated by model hash. Never try to replay an
            # older calculation with a newer implementation.
            if model == roles.MODEL and not roles.reproduce(q, receipt["forecast"]):
                raise ValueError("unreproducible period forecast")
            expected += 1
            seen.add(row["key"])
            key = (model, q["sport"], q["stat"], q["period"], q["platform"], "+".join(sorted(q["offered"])))
            group[key].append((q, receipt["forecast"], row["result"]))
    if not header or expected != header[2] + 1:
        raise ValueError("incomplete")
    groups = []
    for key, entries in sorted(group.items()):
        for method in ("opportunity", "h2h"):
            sample = [
                (q, f, r["actual"])
                for q, f, r in entries
                if f[method] is not None and r["state"] == "observed" and op.number(r.get("actual"))
            ]
            facts = dict(zip(("model", "sport", "stat", "period", "book", "sides"), key))
            facts.update(
                method=method,
                offers=len(entries),
                eligible=sum(f[method] is not None for _, f, _ in entries),
                observed=len(sample),
                events=len({q["event"] for q, _, _ in sample}),
            )
            if sample:
                for name in dict.fromkeys(("line", "control", "opportunity", method)):
                    errors = [
                        (
                            q["line"]
                            if name == "line"
                            else q["control"]["projection"]
                            if name == "control"
                            else f[name]
                        )
                        - actual
                        for q, f, actual in sample
                    ]
                    facts[name + "_mae"] = sum(map(abs, errors)) / len(sample)
                    facts[name + "_bias"] = sum(errors) / len(sample)
            groups.append(facts)
    return groups
