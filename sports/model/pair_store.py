"""Bounded private paired research ledgers and compact read-only card data."""

from collections import Counter
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import time
import zlib
from forecast_feedback import opportunity as op
from history_point import paired
from .. import store
from . import pair_forms as pf, period_book as journal

DIRECTORY = paired.DIRECTORY
MAX_BYTES = paired.MAX_BYTES


def decode(raw, digest, key):
    dec = zlib.decompressobj()
    payload = dec.decompress(raw, journal.PACKED_LIMIT + 1)
    if len(payload) > journal.PACKED_LIMIT or not dec.eof or dec.unused_data:
        raise ValueError("bad size")
    r = json.loads(payload)
    q = r["quote"]
    if (
        op.digest(r) != digest
        or r["protocol"] != pf.DIGEST
        or pf.identity(q, r["forecast"]["model"]) != key
        or not max(op.ts(pf.REG), op.ts(q["seen"]), op.ts(q["history_at"]))
        <= op.ts(r["issued"])
        <= op.ts(r["sealed"])
        < pf.deadline(q)
    ):
        raise ValueError("bad receipt")
    return r


def freeze(db, rows, clock, issued, production):
    batch = []
    end = float("inf")
    sealed = clock()
    for key, q, x, f in rows:
        if not (
            max(op.ts(pf.REG), op.ts(q["seen"]), op.ts(q["history_at"]))
            <= issued
            <= sealed
            < pf.deadline(q) - 1
            and pf.identity(q) == key
            and f["model"] == pf.MODEL
        ):
            continue
        data = dict(
            protocol=pf.DIGEST,
            quote=q,
            samples=x,
            forecast=f,
            issued=op.iso(issued),
            sealed=op.iso(sealed),
            production=production,
        )
        raw = op.encode(data)
        if len(raw) > journal.PACKED_LIMIT:
            raise ValueError("oversize")
        batch.append((key, q["event"], op.ts(q["start"]), sealed, zlib.compress(raw, 1), op.digest(data)))
        end = min(end, pf.deadline(q))
    if not batch:
        return 0
    with db:
        n = db.executemany(
            "INSERT INTO pregame(k,event,started,sealed,body,digest) VALUES(?,?,?,?,?,?) ON CONFLICT(k) DO NOTHING",
            batch,
        ).rowcount
        if not sealed <= clock() < end:
            raise TimeoutError("expired")
    return n


def actual(q, observations):
    totals = []
    for pos, p in enumerate(q["players"]):
        box = observations.get(p["pid"])
        if not box:
            return dict(state="no_verified_appearance")
        team, opponent, stats = box
        if team != p["club"] or opponent != q["players"][1 - pos]["club"]:
            return dict(state="assignment_changed")
        v = stats.get(q["stat"])
        if not paired.number(v):
            return dict(state="not_reported")
        totals.append(v)
    return dict(state="observed", actual=sum(totals), parts=totals)


def final(games, lg, eid, at):
    idx = eid.rsplit(":", 1)[1]
    sql = (
        pf.SELECT.replace(" INDEXED BY sports_game_players_ath", "").split("AND p.athlete_id IN")[0]
        + " AND p.event_id=? AND p.played=1 LIMIT 201"
    )
    raw = list(games.execute(sql, (lg, idx)))
    if not raw or len(raw) > 200:
        return None
    done = {}
    seen = set()
    for row in raw:
        pid = str(row["athlete_id"])
        if pid in seen:
            return None
        seen.add(pid)
        try:
            checked = pf.box(lg, row, at)
        except (KeyError, TypeError, ValueError, OverflowError):
            checked = None
        if checked:
            done[pid] = checked
    return dict(start=raw[0]["start"], known=raw[0]["fetched_at"], rows=done) if done else None


def result(r, facts, box):
    from . import fwdrec

    q = r["quote"]
    if not box or facts["status"] != "final":
        return dict(state="final_unverified")
    if (
        not facts.get("start_utc")
        or op.ts(facts["start_utc"]) != op.ts(q["start"])
        or op.ts(box["start"]) != op.ts(q["start"])
    ):
        return dict(state="changed_schedule")
    _, reject, why = fwdrec._timing(facts, r["issued"], r["sealed"])
    if reject:
        return dict(state=why or "unconfirmed_start")
    resolved = actual(q, box["rows"])
    if resolved["state"] == "observed":
        resolved["known"] = box["known"]
    return resolved


def review(db, scon, games, lg, at, end):
    from .fwdrec import _event_facts

    saved = 0
    due = list(
        db.execute(
            """SELECT p.event FROM pregame p LEFT JOIN reviewed r ON r.event=p.event
        WHERE p.started<? AND coalesce(r.stamp,0)<? GROUP BY p.event
        ORDER BY coalesce(r.stamp,0),p.started LIMIT 3""",
            (at - 1800, at - 7200),
        )
    )
    for (eid,) in due:
        if time.monotonic() >= end:
            return saved
        facts = _event_facts(scon, eid)
        pending = []
        if (
            facts["status"] == "final"
            or db.execute(
                "SELECT 1 FROM pregame p JOIN outcomes o USING(k) WHERE p.event=? LIMIT 1", (eid,)
            ).fetchone()
        ):
            box = final(games, lg, eid, at) if facts["status"] == "final" else None
            for key, raw, digest, previous in db.execute(
                """SELECT k,body,digest,
                (SELECT revision FROM outcomes o WHERE o.k=p.k ORDER BY seq DESC LIMIT 1)
                FROM pregame p WHERE event=?""",
                (eid,),
            ):
                if time.monotonic() >= end:
                    return saved
                receipt = decode(raw, digest, key)
                answer = result(receipt, facts, box)
                revision = op.digest({k: v for k, v in answer.items() if k != "known"})
                if revision != previous:
                    pending.append((key, at, revision, op.encode(answer)))
        with db:
            db.executemany("INSERT INTO outcomes(k,logged,revision,result) VALUES(?,?,?,?)", pending)
            db.execute("INSERT OR REPLACE INTO reviewed VALUES (?,?)", (eid, at))
        saved += len(pending)
    return saved


def _capture(root, lg, db, clock, end, report, stage):
    at = report["checked"]
    counts = report["counts"]
    stage("read")
    offers = pf.collect(root, lg, at, counts)
    if not offers and not db.execute("SELECT 1 FROM pregame LIMIT 1").fetchone():
        return {}
    stage("databases")
    with (
        closing(store.connect(root.parent / "canonical.db", read_only=True)) as scon,
        closing(
            sqlite3.connect((root.parent / "games.db").resolve().as_uri() + "?mode=ro", uri=True, timeout=0.03)
        ) as games,
    ):
        games.row_factory = sqlite3.Row
        for con in (scon, games):
            con.execute("PRAGMA busy_timeout=35")
            con.execute("PRAGMA cache_size=-2048")
            con.set_progress_handler(lambda: int(time.monotonic() >= end), 2500)
        stage("finals")
        counts["corrections_and_finals"] = review(db, scon, games, lg, at, end)
        if not offers:
            return {}
        players = {p["pid"] for q in offers for p in q["players"]}
        if len(offers) > 750 or len(players) > 400:
            raise OverflowError("offer limit")
        members, events = pf.slate_scope.current(scon, lg, at, players, stage)
        stage("matching")
        accepted = {}
        for q in offers:
            q = pf.eligible(q, members, events)
            if not q:
                counts["unconfirmed_event_team"] += 1
                continue
            k = pf.identity(q)
            if k in accepted and q != accepted[k]:
                accepted[k] = None
                counts["conflict"] += 1
                continue
            accepted[k] = q
        stage("history")
        logs = pf.logs(games, lg, [p["pid"] for q in accepted.values() if q for p in q["players"]], at, end)
    batch = []
    public = {}
    issued = clock()
    stage("estimates")
    for key, q in accepted.items():
        if not q or issued >= pf.deadline(q) - 2:
            continue
        inputs = [logs.get((p["pid"], p["club"], q["stat"]), []) for p in q["players"]]
        prediction = pf.predict(q, inputs, at)
        if prediction is None:
            counts["missing_stats"] += 1
            continue
        counts["head_to_head"] += int(prediction["opponent"] is not None)
        batch.append((key, q, inputs, prediction))
        public[q["signature"]] = prediction["display"]
    if time.monotonic() >= end:
        raise TimeoutError("time")
    stage("commit")
    for i in range(0, len(batch), journal.WRITE_BATCH):
        counts["saved"] += freeze(
            db, batch[i : i + journal.WRITE_BATCH], clock, issued, bool(os.environ.get("RENDER_SERVICE_ID"))
        )
    return public


def run(root, lg, seconds=1.35, clock=time.time):
    if lg not in ("nba", "nfl") or not pf.enabled():
        return {"status": "off"}
    root = Path(root)
    start = time.monotonic()
    end = start + min(seconds, 2.5)
    path = root / DIRECTORY / (lg + ".db")
    if (
        shutil.disk_usage(root).free < 1024**3
        or path.is_file()
        and path.stat().st_size > 0.93 * journal.FILE_CAP
    ):
        return {"status": "reserve"}
    path.parent.mkdir(parents=True, exist_ok=True)
    report = dict(checked=clock(), model=pf.MODEL, counts=Counter(), phase="setup", stage_ms={})
    mark = start

    def stage(key=None):
        nonlocal mark
        now = time.monotonic()
        report["stage_ms"][report["phase"]] = round((now - mark) * 1000, 1)
        if key is not None:
            if now >= end:
                raise TimeoutError("time")
            report["phase"], mark = key, now

    with closing(sqlite3.connect(path, timeout=0.04)) as db:
        journal.schema(db)
        try:
            out = _capture(root, lg, db, clock, end, report, stage)
            stage("publish")
            # This optional sidecar never changes the standard inventory or history.
            final = path.with_suffix(".json")
            raw = op.encode(dict(v=paired.VERSION, sport=lg, at=clock(), pairs=out))
            if len(raw) > MAX_BYTES:
                raise OverflowError("sidecar size")
            tmp = path.with_suffix(".part")
            tmp.write_bytes(raw)
            os.replace(tmp, final)
            report.update(status="ok", published=len(out), bytes=len(raw))
        except Exception as e:
            report.update(status="budget" if time.monotonic() >= end else "error", failure=type(e).__name__)
        stage()
        report["ms"] = round(1000 * (time.monotonic() - start), 1)
        with db:
            db.execute("INSERT OR REPLACE INTO worker VALUES(1,?)", (json.dumps(report),))
    return report
