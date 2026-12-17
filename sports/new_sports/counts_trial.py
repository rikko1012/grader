"""Counts-1 Maps 1-2 research pass. No new table, worker or member switch.
Use the native prospective control, an exact active quote and the existing
opportunity journal. One completed historical scan per eligible sport at most.
"""

from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timezone
from itertools import islice
import json
import os
from pathlib import Path
import sqlite3
import time

from forecast_feedback import opportunity as op
from . import counts_1 as model, forecast, settle, source_archive, workload

VERSION = op.version(
    "counts-1",
    __file__,
    model.__file__,
    Path(model.__file__).with_name("counts_1.json"),
    forecast.__file__,
    op.__file__,
    settle.__file__,
    workload.__file__,
)
MAX_PAIRS = 192
READ_CAP = 4096


class ArchiveOverlap(Exception):
    """No sample is emitted unless its entire history window is available."""


def _guard(end, room):
    if time.monotonic() >= end or not room():
        raise TimeoutError("counts resource guard")


def _enabled(env, sp):
    return (
        env.get("SCOUT_NS_COUNTS_TRIAL", "1") == "1"
        and env.get("SCOUT_NS_COUNTS_" + sp.upper(), "1") == "1"
        and op.on(sp)
    )


def _key(f):
    return dict(
        sport=f["sport"],
        event=str(f["event_id"]),
        player=str(f["player_id"]),
        stat=f["market"],
        period=f["period"],
        platform=f["platform"],
        offer=str(f["offer_id"]),
        version=f["version"] + "@" + f["artifact_sha256"],
        candidate_version=VERSION,
    )


def _valid(f, live, now):
    sp = f["sport"]
    q, i = f["quote"], f["identity"]
    at = op.ts(f["forecast_at"])
    shadow = f.get("shadow") or {}
    native = shadow.get("offer")
    if not (
        sp in model.TRIALS
        and f["market"] in model.TRIALS[sp]
        and f["period"] == "maps1_2"
        and f["status"] == "ok"
        and f["evidence"] == "prospective"
        and f["availability_mode"] == "observed"
        and f["version"] == forecast.VERSION
        and f["artifact_sha256"] == forecast.ARTIFACT_SHA256
        and f.get("inputs_hash")
        and op.number(f["projection"])
        and f["platform"] in ("prizepicks", "underdog")
        and f["member_visible"] is False
        and shadow.get("clock") == "wall"
        and native
        and i.get("resolved") is True
        and i.get("team_id")
        and i.get("opponent_id")
        and str(i["team_id"]) != str(i["opponent_id"])
        and f["player_id"] == i["player_id"]
        and f["event_id"] == i["event_id"]
        and op.ts(op.REGISTERED) <= at <= op.ts(f["captured_at"]) <= now
        and now + 2 < min(op.ts(f["start_at"]), op.ts(i["source_start"]))
        and 0 <= now - op.ts(f["quote_known_at"]) < forecast.QUOTE_FRESH_S
        and max(op.ts(f["inputs_known_through"]), op.ts(f["quote_known_at"])) <= at
        and q["variant"] == "standard"
        and sorted(q["sides"]) == ["over", "under"]
        and q["fresh"] is True
        and q["platform"] == f["platform"]
        and str(q["offer_id"]) == str(f["offer_id"])
        and q["line"] == f["line"]
        and q["stat"] == f["market"]
        and q["scope"] == f["period"]
        and q["start"] == f["start_at"]
        and f["quote_hash"] in live
        and forecast._digest(q) == f["quote_hash"]
        and forecast.quote_of(native, f["forecast_at"])[0] == q
        and native.get("observed_at") == f["quote_known_at"]
        and not settle.identity_problem(native, i, at=f["forecast_at"], max_age_s=forecast.IDENTITY_MAX_AGE_S)
    ):
        return False
    return sp != "cod" or bool(shadow.get("title_id"))


def _active(root, sp, end, room):
    from .shadow import read_offers

    _guard(end, room)
    now = datetime.now(timezone.utc)
    out = set()
    for offer in read_offers(root, sp, now, Counter()):
        if (
            offer.get("sport") != sp
            or offer.get("stat") not in model.TRIALS[sp]
            or offer.get("scope") != "maps1_2"
        ):
            continue
        q, digest, _ = forecast.quote_of(offer, now)
        if q["fresh"] and q["variant"] == "standard" and sorted(q["sides"] or []) == ["over", "under"]:
            out.add(digest)
    return out


def _pending(root, sports, end, room):
    path = root / forecast.DB_NAME
    if not path.is_file():
        return {}
    now = time.time()
    chosen = defaultdict(list)
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.05)) as con:
        con.execute("BEGIN")
        items = con.execute(
            """SELECT rowid,sport,event_id,player_id,stat,scope,platform,offer_id,forecast_at,
            start,version,status FROM forecasts ORDER BY rowid DESC LIMIT ?""",
            (READ_CAP,),
        ).fetchall()
        possible = {}
        for rid, sp, ev, pid, k, period, platform, offer, at, start, ver, status in items:
            if (
                sp not in sports
                or k not in model.TRIALS[sp]
                or period != "maps1_2"
                or status != "ok"
                or ver != forecast.VERSION
                or platform not in ("prizepicks", "underdog")
            ):
                continue
            try:
                if not now - forecast.QUOTE_FRESH_S < op.ts(at) <= now < op.ts(start):
                    continue
            except ValueError:
                continue
            possible[rid] = dict(
                sport=sp,
                event=str(ev),
                player=str(pid),
                stat=k,
                period=period,
                platform=platform,
                offer=str(offer),
                version=ver + "@" + forecast.ARTIFACT_SHA256,
                candidate_version=VERSION,
            )
        if not possible:
            return {}
        done = op.recorded(root, possible.values())
        active = {}
        for rid, key in possible.items():
            sp = key["sport"]
            if len(chosen[sp]) >= MAX_PAIRS or op.identity(key) in done:
                continue
            if sp not in active:
                active[sp] = _active(root, sp, end, room)
            if not active[sp]:
                continue
            _guard(end, room)
            raw = con.execute(
                "SELECT payload FROM forecasts WHERE rowid=? AND length(payload)<=262144", (rid,)
            ).fetchone()
            if not raw:
                continue
            try:
                f = json.loads(raw[0])
                if (
                    _key(f) != key
                    or not _valid(f, active[sp], time.time())
                    or chosen[sp]
                    and op.ts(f["forecast_at"]) != op.ts(chosen[sp][0]["forecast_at"])
                ):
                    continue
                chosen[sp].append(f)
                done.add(op.identity(key))
            except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
                continue
    return {sp: v for sp, v in chosen.items() if v}


def _stream(con, sp, cut, players, end, room):
    # Rank lightweight rowids once, enforcing import availability BEFORE
    # revision selection. Never take a role or a mode from the target game.
    imported = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='import_availability'"
    ).fetchone()
    field = "i.imported_at" if imported else "NULL"
    join = "LEFT JOIN import_availability i ON i.revision=o.revision" if imported else ""
    test = "AND (i.imported_at IS NULL OR i.imported_at<=?)" if imported else ""

    def iso(t):
        return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="microseconds")

    args = [sp, iso(cut), iso(cut - 400 * model.DY), iso(cut - model.DY)]
    if imported:
        args.append(iso(cut))
    args += sorted(players)
    sql = f"""WITH ranked AS (
       SELECT o.rowid rid,o.start,o.player,o.event,o.scope,{field} imported,
       ROW_NUMBER() OVER(PARTITION BY o.player,o.event,o.scope ORDER BY o.observed DESC,o.rowid DESC) rn
       FROM observations o {join} WHERE o.sport=? AND o.observed<=? AND o.start>=? AND o.start<=? {test}
       ), chosen AS (
       SELECT rid,player,imported,ROW_NUMBER() OVER(ORDER BY start DESC,event,scope,player) pos FROM ranked WHERE rn=1
       ) SELECT rid,imported FROM chosen WHERE pos<={model.MAX_POP} OR player IN ({",".join("?" for _ in players)})
       ORDER BY CASE WHEN pos<={model.MAX_POP} THEN pos ELSE -pos END DESC"""
    cur = con.execute(sql, args)
    while batch := cur.fetchmany(192):
        _guard(end, room)
        ids = [b[0] for b in batch]
        source = {
            i: (rev, text)
            for i, rev, text in con.execute(
                "SELECT rowid,revision,payload FROM observations WHERE rowid IN ("
                + ",".join("?" for _ in ids)
                + ")",
                ids,
            )
        }
        for rid, imp in batch:
            rev, raw = source[rid]
            r = json.loads(raw)
            r["_revision"] = rev
            if imp:
                r["imported_at"] = imp
                r["known_at"] = max(imp, r["known_at"], key=op.ts)
            yield r


def _build(root, sp, items, end, room):
    at = items[0]["forecast_at"]
    cut = op.ts(at)
    players = {f["player_id"] for f in items}
    low = op.iso(cut - 400 * model.DY)
    path = root / sp / "history.db"
    if not path.is_file():
        raise FileNotFoundError("history")
    _guard(end, room)
    # The optional pass cannot budget an archive union or use partial history.
    # Pin the manifest and rows in the same read-only snapshot and defer on overlap.
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.05)) as con:
        con.execute("PRAGMA query_only=ON")
        con.execute("BEGIN")
        if source_archive._relevant(con, "history", low):
            raise ArchiveOverlap("history requires archived segments")
        con.execute("PRAGMA cache_size=-6144")
        con.execute("PRAGMA temp_store=FILE")
        con.set_progress_handler(lambda: int(time.monotonic() >= end), 10000)
        try:
            records = _stream(con, sp, cut, players, end, room)
            return model.build_index(
                sp,
                at,
                islice(records, model.MAX_POP),
                players,
                older=records,
                budget_s=max(0.0, end - time.monotonic()),
            )
        finally:
            con.set_progress_handler(None, 0)


def _issue_time(index, end, room):
    """Bracket a real batch stamp between index completion and the current wall clock.

    On coarse Windows clocks datetime.now() may truncate the same 15.6ms
    tick that fromtimestamp(time.time()) rounds up. A float tick can also
    precede its own rounded microsecond. Re-read after one real tick only in
    those cases. Never adjust an issue stamp or relax eligibility checks.
    """
    ready = op.ts(index["ready_at"])
    issued = op.now()
    if op.ts(issued) < ready:
        if ready - op.ts(issued) > 0.000002:
            raise TimeoutError("counts wall clock reversed")
        _guard(end - 0.025, room)
        time.sleep(0.016)
        issued = op.now()
    if op.ts(issued) > time.time():
        _guard(end - 0.025, room)
        time.sleep(0.016)
    _guard(end, room)
    if not ready <= op.ts(issued) <= time.time():
        raise TimeoutError("counts clock stalled")
    return issued


def _pair(index, f, issued):
    k = _key(f)
    at = f["forecast_at"]
    lock = min(f["start_at"], f["identity"]["source_start"], key=op.ts)
    stamp = model.candidate(
        index,
        sport=k["sport"],
        event_id=k["event"],
        player_id=k["player"],
        market=k["stat"],
        period=k["period"],
        at=issued,
        start=lock,
        title=f["shadow"].get("title_id"),
    )
    if (
        stamp is None
        or stamp["as_of"] != at
        or op.ts(stamp["known_through"]) > op.ts(at)
        or stamp["mean"] <= 0
    ):
        return None
    ref = workload.reference(f)
    q = f["quote"]
    row = op.prediction(
        sport=k["sport"],
        event=k["event"],
        player=k["player"],
        stat=k["stat"],
        period=k["period"],
        platform=k["platform"],
        offer=k["offer"],
        revision=f["quote_hash"],
        line=f["line"],
        model=k["version"],
        variant=VERSION,
        base=f["projection"],
        baseline_at=at,
        known=at,
        start=lock,
        ref=ref,
        locator={"identity": ref, "inputs": f["inputs_hash"]},
        quote=(q["variant"], q["sides"], f["quote_known_at"]),
        result=op.estimate(stamp["mean"], counts=stamp),
    )
    row["quote_until"] = op.iso(op.ts(f["quote_known_at"]) + forecast.QUOTE_FRESH_S)
    return row


def capture(root, *, sports=None, env=None, budget=12.0, room):
    """Worker tail only. No new store and no mutation of the baseline or its retry cursor."""
    env = os.environ if env is None else env
    selected = [s for s in model.TRIALS if (not sports or s in sports) and _enabled(env, s)]
    if not selected or not os.getenv("RENDER_SERVICE_ID") or budget < 1 or not room():
        return {}
    end = time.monotonic() + min(budget, 16.0)
    root = Path(root)
    if (root / op.FILE).exists() and (root / op.FILE).stat().st_size >= op.CAP * 0.8:
        return {"paused": "reserve_full"}
    try:
        pending = _pending(root, selected, end - 0.5, room)
    except Exception as exc:
        return {"error": type(exc).__name__}
    report = {}
    for sp, items in pending.items():
        index = None
        try:
            _guard(end - 0.6, room)
            index = _build(root, sp, items, end - 0.5, room)
            live = _active(root, sp, end - 0.35, room)
            issued = _issue_time(index, end - 0.30, room)
            rows = []
            for f in items:
                if time.monotonic() >= end - 0.3:
                    break
                if _valid(f, live, time.time()):
                    row = _pair(index, f, issued)
                    if row:
                        rows.append(row)
            _guard(end - 0.25, room)
            sealed = op.write(root, rows, budget=min(0.20, end - time.monotonic() - 0.04))
            report[sp] = dict(
                eligible=len(items),
                paired=len(rows),
                saved=sealed,
                source_rows=index["rows"],
                older=index["older"],
                elapsed_s=round(index["elapsed"], 3),
                version=VERSION,
            )
        except Exception as exc:
            report[sp] = dict(error=type(exc).__name__)
    return report
