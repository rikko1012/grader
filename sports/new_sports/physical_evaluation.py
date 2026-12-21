"""Forward release checks on actual pregame quotes for the five expansion leagues.

Separate cursors, memory bounds and evidence per league. Process at most one league
per worker tick. A partial scan never publishes a winner or counts a passing look.
"""
import json
import sqlite3
import time
from collections import defaultdict
from contextlib import closing
from pathlib import Path

from gradecore import new_sports_protocol as protocol
from . import physical_release as gate, settle, valcod_release as core

MAX_SELECTIONS = 20000
MAX_GROUP = 5000
MAX_GROUPS = 280
MAX_DB_BYTES = 96 * 1024 * 1024
JOIN_BATCH = 160


def _join(root, rows, wall, deadline, clock, env):
    wanted = [core.side_key(d, s) for d in rows if d["status"] == "ok" for s in d["sides"]]
    latest = core.latest_receipts(root / settle.DB_NAME, wanted, deadline=deadline, clock=clock)
    items = []
    for d in rows:
        item = {k: d[k] for k in ("event", "sides", "status", "probs")}
        if d["status"] == "ok":
            vals = d["baseline_values"]
            item["baseline"] = core.baseline_probs(vals, d["line"])
            item["settled"], item["outcome"] = core.outcome_of(d, latest, as_of=wall, env=env)
            if item["settled"] == "decided":
                item["value"], item["bases"] = core.decided_facts(d, latest)
                item["projection"] = d.get("projection")
                item["baseline_projection"] = sum(vals) / len(vals) if vals else None
        items.append(item)
    if clock() >= deadline:
        raise TimeoutError
    return items


def _score(root, db, group, ids, wall, when, deadline, clock, env, check_room):
    # A full group can contain 10,000 settlement payloads. Bound decoded receipts to one batch.
    items = []
    for pos in range(0, len(ids), JOIN_BATCH):
        check_room()
        part = ids[pos:pos + JOIN_BATCH]
        sql = "SELECT data FROM chosen WHERE rowid IN (%s) ORDER BY rowid" % ",".join("?" * len(part))
        rows = [json.loads(raw) for raw, in db.execute(sql, part)]
        if len(rows) != len(part) or any(tuple(d[k] for k in protocol.COHORT_KEYS) != group for d in rows):
            raise ValueError("selection changed during evaluation")
        items.extend(_join(root, rows, wall, deadline, clock, env))
    check_room()
    body = core.score_cohort(dict(zip(protocol.COHORT_KEYS, group)), items)
    return core.finish(dict(body, producer=gate.TAG, settle_rules=settle.VERSION), when)


def _publish(root, db, sport, docs, wall, when, env):
    looks, folder = root / gate.LOOKS, root / gate.FOLDER
    for target in (looks, folder):
        target.mkdir(exist_ok=True)
    key = [protocol.PROTOCOL_SHA256, protocol.MODEL_ARTIFACT_SHA256, settle.VERSION, gate.TAG]
    old = core._meta(db, "streaks", {}) if core._meta(db, "registration") == key else {}
    passed, streaks, cohorts = {}, {}, {}
    for name, doc in docs.items():
        c, m, group = doc["counts"], doc["metrics"], doc["cohort"]
        eligible = (doc["verdict"] == protocol.ELIGIBLE and gate.grades_on(sport, env)
                    and gate._platform_on(group["platform"], env)
                    and not protocol.artifact_problems(doc, group))
        prev = old.get(name) or []
        n = c["settled_offers"]
        if prev and (prev[-1][1] > n or prev[-1][0] > wall):
            prev = []
        history = core._streak(prev, eligible, wall, n)
        if history:
            streaks[name] = history
        if len(history) == core.STREAK_K:
            passed[name] = core.finish(dict(doc, passing_looks=history), when)
        cohorts[name] = {"settled": n, "events": c["events"], "looks": len(history),
                         "brier_delta": m["brier_delta"]["mean"], "gap": m["calibration"]["pooled"]["gap"],
                         "failed": [t["id"] for t in doc["thresholds"] if not t["pass"]]}
    # Withdraw failed proofs before writing a replacement. No forecast or result is deleted.
    for path in folder.glob(sport + ".*.json"):
        if path.stem not in passed:
            path.unlink(missing_ok=True)
    for name, doc in docs.items():
        core._write_json(looks / (name + ".json"), doc)
    with db:
        db.executemany("INSERT OR REPLACE INTO meta VALUES (?,?)",
                       [("registration", json.dumps(key)), ("streaks", json.dumps(streaks))])
    for name, doc in passed.items():
        core._write_json(folder / (name + ".json"), doc)
    return {"cohorts": cohorts, "letters_authorised": sorted(passed), "cohorts_as_of": when}


def run_due(root, env, sports=None, *, seconds=12, clock=time.monotonic, rss, max_rss_mb):
    root = Path(root)
    wall, deadline = time.time(), clock() + seconds
    prior = gate.read(root)
    due = []
    for sport in gate.SPORTS:
        if (sports is not None and sport not in sports) or not gate.grades_on(sport, env):
            continue
        prev = prior.get(sport, {})
        at = prev.get("as_of", 0)
        if type(at) is not int or at > wall:
            at = 0
        if wall - at >= (core.CYCLE_S if prev.get("complete") else core.HELD_RETRY_S):
            due.append((at, sport))
    if not due:
        return "recent"
    sport = min(due)[1]
    when = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(wall))

    def report(state, **details):
        info = dict(producer=gate.TAG, sport=sport, as_of=int(wall), evaluated_at=when,
                    state=state, complete=state == "published", **details)
        try:
            core._write_json(gate.summary_path(root, sport), info)
        except OSError:
            return dict(sport=sport, state="summary_unavailable", approved=0)
        return dict(sport=sport, state=state, approved=len(details.get("letters_authorised", ())))

    def check_room():
        used = rss()
        if not core._num(used) or not core._num(max_rss_mb) or used + 96 >= max_rss_mb:
            raise MemoryError
        if clock() >= deadline - 1:
            raise TimeoutError

    try:
        check_room()
        path = root / f"{gate.FOLDER}-{sport}.db"
        with closing(sqlite3.connect(path, timeout=0.5)) as db:
            page = db.execute("PRAGMA page_size").fetchone()[0]
            db.execute(f"PRAGMA max_page_count={MAX_DB_BYTES // page}")
            core._index(db)
            registration = [sport, protocol.PROTOCOL_SHA256, protocol.MODEL_ARTIFACT_SHA256, settle.VERSION, gate.TAG]
            with db:
                if core._meta(db, "selection_registration") != registration:
                    # Never read compact rows or streaks selected under a different model or protocol.
                    db.execute("DELETE FROM chosen")
                    db.execute("DELETE FROM meta")
                    db.execute("INSERT INTO meta VALUES('selection_registration', ?)", (json.dumps(registration),))
            idx = core.update_index(root, db, deadline=deadline - 2, clock=clock,
                                    sports=(sport,), page=100)
            if idx["state"] != "current":
                return report(idx["state"], index=idx)
            if db.execute("SELECT count(*) FROM chosen").fetchone()[0] > MAX_SELECTIONS:
                return report("selection_limit", index=idx)
            groups = defaultdict(list)
            # Keep only row IDs for other groups. Do not hold 20k full forecast histories while joining results.
            for i, (rid, raw) in enumerate(db.execute("SELECT rowid, data FROM chosen ORDER BY rowid")):
                if i % 100 == 0:
                    check_room()
                row = json.loads(raw)
                if row["sport"] != sport:
                    return report("invalid_index")
                group = tuple(row[k] for k in protocol.COHORT_KEYS)
                groups[group].append(rid)
                if len(groups[group]) > MAX_GROUP or len(groups) > MAX_GROUPS:
                    return report("group_limit")
            docs = {}
            # Reject a mixed read if any other connection commits results or rotates the manifest across batches.
            results = root / settle.DB_NAME
            if groups and not results.is_file():
                return report("no_settlement_store")
            if groups:
                with closing(sqlite3.connect(results.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.5)) as watch:
                    before = watch.execute("PRAGMA data_version").fetchone()
                    for group, ids in groups.items():
                        name = core.cohort_name(*group)
                        if name in docs or len(name) > 180:
                            return report("ambiguous_cohort")
                        docs[name] = _score(root, db, group, ids, wall, when, deadline - 1, clock, env, check_room)
                    if before != watch.execute("PRAGMA data_version").fetchone():
                        return report("settlements_changed")
            check_room()
            return report("published", index=idx, **_publish(root, db, sport, docs, wall, when, env))
    except (MemoryError, TimeoutError, OSError, sqlite3.Error, ValueError, TypeError, KeyError) as exc:
        return report(type(exc).__name__)
