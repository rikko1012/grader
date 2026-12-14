"""Observe the exact forecast on a freshly written snapshot using spare worker time.

No HTTP work, member writes, population replay or recalculated baseline. A
duplicate forecast receipt is not a new forecast. Always retain its original
timestamps and cutoff when the identical line has been observed again.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from forecast_feedback import opportunity as op, published_offer as pub, single_offer, tail_probability
from . import forecast, member, settle, store, workload, workload_recovery

VERSION = op.version(
    "published-workload-1", __file__, pub.__file__, workload.__file__, tail_probability.__file__
)
MAX_PICKS = 64
MAX_SNAPSHOT = 4 * 1024 * 1024


def _space(n=0):
    # Running after publication, leave space within the scheduler reservation.
    # The Linux scheduler has a 180 MiB cap on the current service.
    try:
        with open("/proc/self/status") as status:
            for line in status:
                if line.startswith("VmRSS:"):
                    used = int(line.split()[1]) * 1024
                    return used + 10 * n < 134 * 1024 * 1024
    except (OSError, ValueError):
        pass
    return True


def _key(row):
    f, o, i = row["forecast"], row["offer"], row["identity"]
    return dict(
        sport=o["sport"],
        platform=o["platform"],
        offer=str(o["offer_id"]),
        event=str(i["event_id"]),
        player=str(i["player_id"]),
        stat=o["stat"],
        period=o["scope"],
        version=f["version"] + "@" + f["artifact_sha256"],
        candidate_version=VERSION,
    )


def _match(sp, doc, row, fc, now):
    o, a, j, i = row["offer"], row["forecast"], row["join"], row["identity"]
    t = op.ts
    built = t(doc["built_at"])
    if not (
        sp == doc["sport"] == o["sport"] == fc["sport"]
        and o.get("platform") in ("prizepicks", "underdog")
        and o["variant"] == "standard"
        and o["revision"]
        and o["revision"] == j["offer_revision"]
        and j["quote_fresh"] is True
        and t(j["quote_observed_at"]) == t(o["observed_at"])
        and t(pub.REGISTERED) <= t(o["observed_at"]) <= built <= now
        and built == t(j["evaluated_at"])
        and t(j["source_checked_at"]) <= built
        and t(fc["forecast_at"]) <= t(j["forecast_confirmed_at"]) <= built
        and t(op.REGISTERED) <= t(fc["forecast_at"]) <= t(fc["captured_at"]) <= built
    ):
        raise ValueError("observation")
    lock = min(
        t(v) for v in (doc["expires_at"], j["expires_at"], fc["start_at"], fc["identity"]["source_start"])
    )
    lock = min(
        lock,
        t(fc["forecast_at"]) + member.FORECAST_MAX_AGE_S,
        built + member.SNAPSHOT_MAX_AGE_S,
        t(o["observed_at"]) + member.QUOTE_MAX_AGE_S,
        t(j["source_checked_at"]) + member.SOURCE_MAX_AGE_S,
    )
    if now + 2 >= lock:
        raise ValueError("expired")
    if member.join_problem(o, fc, datetime.fromtimestamp(built, timezone.utc)):
        raise ValueError("join")
    original = fc["shadow"]["offer"]
    q, digest, seen = forecast.quote_of(original, fc["forecast_at"])
    if not (
        o["sport"] == original["sport"]
        and q["fresh"]
        and q == fc["quote"]
        and seen == fc["quote_known_at"]
        and digest == a["quote_hash"] == fc["quote_hash"]
        and not settle.identity_problem(original, fc["identity"], at=fc["forecast_at"])
        and i["player_id"] == fc["player_id"]
        and i["event_id"] == fc["event_id"]
        and i["proof_sha256"] == op.digest(fc["identity"])
        and j["forecast_receipt_id"] == a["id"]
        and j["model_version"] == a["version"] == fc["version"]
        and j["artifact_sha256"] == a["artifact_sha256"] == fc["artifact_sha256"]
        and fc["inputs_hash"]
        and a["projection"] == fc["projection"]
        and a["forecast_at"] == fc["forecast_at"]
        and a["captured_at"] == fc["captured_at"]
        and all(a["p_" + k] == fc["outcome_probs"][k] for k in ("over", "under", "push"))
        and all(isinstance(d, dict) and d.get("offered", True) is True for d in o["sides"].values())
    ):
        raise ValueError("receipt")
    return op.iso(lock)


def capture(root, con, sp, doc, row, single, now):
    a = row["forecast"]
    # Read only a live, indexed, prospective forecast. Also reject a newer refusal.
    found = None
    for fid, body in member._receipts_for(con, sp, row["offer"]["platform"], row["offer"]["offer_id"]):
        f = json.loads(body)
        if (
            f.get("version") == forecast.VERSION
            and f.get("artifact_sha256") == forecast.ARTIFACT_SHA256
            and member.quote_matches(row["offer"], f)
        ):
            if fid == a["id"]:
                found = f
            break
    if found is None:
        raise ValueError("superseded")
    lock = _match(sp, doc, row, found, now)
    history = store.history(root / sp / "history.db", sp, found["player_id"], 500, as_of=found["forecast_at"])
    rec = workload.prediction(found, history, found["shadow"].get("title_id"), single=single)
    if rec is None:
        raise ValueError("unavailable")
    rec.update(
        candidate_version=VERSION,
        baseline_forecast_id=a["id"],
        original_quote=op.iso(op.ts(found["quote_known_at"])),
        original_capture=op.iso(op.ts(found["captured_at"])),
        published_protocol=pub.PROTOCOL,
        source_at=row["join"]["source_checked_at"],
        published_at=doc["built_at"],
        board_revision=row["offer"]["revision"],
        known=doc["built_at"],
        quote_at=op.iso(op.ts(row["offer"]["observed_at"])),
        quote_until=lock,
    )
    if not pub.valid(rec, "published_side" if single else "published") or op.identity(rec) != op.identity(
        _key(row)
    ):
        raise ValueError("invalid_seal")
    return rec


def _sample(root, sp, stamp, clock, deadline, out):
    path = root / sp / member.SNAPSHOT_NAME
    size = path.stat().st_size
    if size > MAX_SNAPSHOT or not _space(size):
        out["memory_deferred"] += 1
        return
    doc = member.read_snapshot(root, sp, datetime.fromtimestamp(clock(), timezone.utc), cache=False)
    if not doc or doc.get("built_at") != stamp:
        return
    # Alternate the first side group so a busy two-sided slate cannot
    # exclude available Underdog observations on every pass.
    journals = list(pub.STORES.items())
    if int(clock() // 60) % 2:
        journals.reverse()
    for basis, directory in journals:
        single = basis == "published_side"
        if (single and not single_offer.enabled()) or time.monotonic() >= deadline:
            continue
        accepts = []
        for row in doc["rows"]:
            if not row.get("forecast"):
                continue
            o = row["offer"]
            if single:
                if not single_offer.offered(sp, o.get("platform"), o):
                    continue
            elif set(o["sides"]) != {"over", "under"}:
                continue
            accepts.append(row)
        if not accepts:
            continue
        # Bound scanning even when many early receipts are ineligible.
        if len(accepts) > 256:
            offset = (int(clock() // 60) * 91) % len(accepts)
            accepts = (accepts[offset:] + accepts[:offset])[:256]
        folder = root / directory
        against = op.recorded(folder, [_key(r) for r in accepts])
        pending = []
        with closing(
            sqlite3.connect((root / forecast.DB_NAME).resolve().as_uri() + "?mode=ro", uri=True, timeout=0.04)
        ) as con:
            for row in accepts:
                if len(pending) >= MAX_PICKS or time.monotonic() >= deadline:
                    break
                if op.identity(_key(row)) in against:
                    continue
                try:
                    pred = capture(root, con, sp, doc, row, single, clock())
                    pending.append(pred)
                except (ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError) as exc:
                    out["rejected:" + type(exc).__name__] += 1
        if pending:
            folder.mkdir(exist_ok=True)
            wrote = op.write(folder, pending, budget=0.12, clock=clock)
            out["forecast"] += wrote.get("forecast", 0)
            out["skipped"] += len(pending) - wrote.get("forecast", 0)
            if "paused" in wrote or "reserve_full" in wrote:
                out["storage_pause"] += 1


def run(root, report, *, clock=time.time, budget=1.6):
    if (
        not pub.enabled()
        or not member.snapshot_on()
        or os.getenv("SCOUT_NEW_SPORTS_SHADOW") != "1"
        or budget <= 0
        or report.get("status") != "ok"
    ):
        return {}
    root = Path(root)
    started = time.monotonic()
    out = Counter()
    for i, (basis, directory) in enumerate(pub.STORES.items(), start=1):
        single = basis == "published_side"
        journal = root / directory
        if not (journal / op.FILE).is_file() or (single and not single_offer.enabled()):
            continue
        try:
            workload_recovery._reconcile(
                root, started + budget * 0.125 * i, clock, single=single, journal=journal
            )
        except Exception as exc:
            out["recovery:" + type(exc).__name__] += 1
    sports = [
        s
        for s, v in report["sports"].items()
        if v.get("status") == "ok"
        and s in pub.SPORTS
        and member.member_on(s)
        and pub.enabled(s)
        and v["counts"].get("rows_joined")
    ]
    if sports and (root / forecast.DB_NAME).is_file():
        # Change the first sport each minute. Slow or broken reads must not starve later sports.
        first = int(clock() // 60) % len(sports)
        for n, s in enumerate(sports[first:] + sports[:first]):
            left = started + budget - time.monotonic()
            if left <= 0:
                break
            try:
                _sample(
                    root,
                    s,
                    report["sports"][s]["built_at"],
                    clock,
                    time.monotonic() + left / (len(sports) - n),
                    out,
                )
            except Exception as exc:
                out["deferred:" + type(exc).__name__] += 1
    return dict(out)
