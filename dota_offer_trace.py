"""Owner-only Dota diagnostics. No authority to publish forecasts, letters or units.

The worker and the member board each observe their own exact offer revisions.
The owner read joins those two observations, with a distinct code for each
boundary. No player names, vendor payloads, credentials or exception text.
"""
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import math
import os
import re
import sys
import time

VERSION = "dota-diagnostics-1"
MAX_ROWS = 2048
FILE_LIMIT = 1536 * 1024
FLAG = "SCOUT_DOTA_DIAGNOSTICS_1213"
ROUTES = {"ready", "identity_mismatch", "model_refusal", "not_supported",
          "started", "worker_error", "not_processed"}
PASS = "offer-trace-v1.json"
LAST = "offer-last-active-v1.json"


def enabled():
    return os.environ.get(FLAG, "1") == "1"


def _key(platform, offer, rev, event, player, stat, scope, line, start, over, under):
    when = datetime.fromisoformat(start.replace("Z", "+00:00"))
    if not all(isinstance(x, str) and x for x in (offer, rev, event, player, stat, scope)):
        raise ValueError("offer fields")
    if (when.tzinfo is None or platform not in ("prizepicks", "underdog")
            or isinstance(line, bool) or not math.isfinite(float(line))):
        raise ValueError("clock or price")
    # Never impute an unavailable direction. Capture represents presence by
    # a strict boolean, even though the live row can also contain None.
    basis = [platform, offer, rev, event, player, stat, scope, float(line),
             when.astimezone(timezone.utc).isoformat(), over is True, under is True]
    return hashlib.sha256(json.dumps(basis, separators=(",", ":")).encode()).hexdigest()


def worker_key(s):
    return _key(s["platform"], s["offer_key"], s["revision"], s["event_id"], s["player_id"],
                s["stat"], s["scope"], s["line"], s["start_utc"],
                s["sides"]["over"]["offered"], s["sides"]["under"]["offered"])


def board_key(r):
    o = r["offer"]
    return _key(o["platform"], o["offer_id"], o["revision"], r["event"]["id"], r["player"]["id"],
                r["market"]["stat"], r["market"]["period"], o["line"], r["event"]["start_utc"],
                (o.get("over") or {}).get("offered"), (o.get("under") or {}).get("offered"))


def begin(st, listed):
    if not enabled():
        return
    try:
        if len(listed) > MAX_ROWS:
            st["offer_trace"] = {"state": "oversize", "total": len(listed)}
            return
        pending = {}
        for s in listed:
            k = worker_key(s)
            if s["state_id"] in pending:
                raise ValueError("duplicate state")
            pending[s["state_id"]] = {"key": k, "platform": s["platform"],
                                      "stage": "not_processed", "detail": "not_reached"}
        st["_progress"] = pending
    except Exception:
        st["offer_trace"] = {"state": "unusable", "total": len(listed)}


def mark(st, s, stage, detail):
    if "_progress" not in st:
        return
    try:
        # Resolution codes only. Never pass through exception text or identity details.
        reason = detail if isinstance(detail, str) and re.fullmatch("[a-z][a-z0-9_]{0,55}", detail) else "other"
        st["_progress"][s["state_id"]].update(stage=stage, detail=reason)
    except Exception:
        st["offer_trace"] = {"state": "incomplete"}


def finish(st, folder, write):
    pending = st.pop("_progress", None)
    if pending is None or "offer_trace" in st:
        return
    try:
        rows = list(pending.values())
        counts = dict(Counter(r["stage"] for r in rows))
        doc = dict(version=VERSION, at=st["finished_at"], total=len(rows), counts=counts, rows=rows,
                   model=st.get("model_version"), ready=not (st.get("refused") or st.get("failed")))
        write(folder / PASS, doc)
        if rows:
            write(folder / LAST, doc)
        st["offer_trace"] = {"state": "saved", "counts": counts, "total": len(rows)}
    except Exception:
        st["offer_trace"] = {"state": "write_failed"}


def _load(path):
    with path.open("rb") as f:
        body = f.read(FILE_LIMIT + 1)
    if len(body) > FILE_LIMIT:
        raise ValueError("too large")
    return json.loads(body)


def _read(path):
    try:
        d = _load(path)
        if d["version"] != VERSION or not 0 <= d["total"] == len(d["rows"]) <= MAX_ROWS:
            raise ValueError()
        # Rebuild the owner result from a whitelist, even on a corrupted file.
        out = []
        for r in d["rows"]:
            if (r["stage"] not in ROUTES or r["platform"] not in ("prizepicks", "underdog")
                    or not re.fullmatch("[0-9a-f]{64}", r["key"])
                    or not re.fullmatch("[a-z][a-z0-9_]{0,55}", r["detail"])):
                raise ValueError()
            out.append({k: r[k] for k in ("key", "platform", "stage", "detail")})
        counts = dict(Counter(x["stage"] for x in out))
        if counts != d["counts"] or not re.fullmatch(r"dota-[\w.+-]{1,75}", d["model"]):
            raise ValueError()
        at = datetime.fromisoformat(d["at"].replace("Z", "+00:00"))
        if not at.tzinfo:
            raise ValueError()
        return dict(state="ok", at=at.astimezone(timezone.utc).isoformat(), model=d["model"],
                    ready=d["ready"] is True, rows=out, total=len(out), counts=counts)
    except FileNotFoundError:
        return {"state": "missing"}
    except Exception:
        return {"state": "invalid"}


def _reason(rec, joined, item, stage, visibility, warming, conflict):
    if rec.get("stale"):
        return "stale_line"
    if not visibility:
        return "display_disabled"
    if warming:
        return "loading"
    if conflict:
        return "identity_mismatch"
    if joined:
        return "graded" if joined.get("letter") else "withheld_letters"
    if stage != "fresh":
        return stage
    if not item:
        return "unmatched_revision"
    if item["stage"] != "ready":
        return item["stage"]
    return "index_or_join_gap"


def reconcile(worker, status, snap, now, visibility=True):
    """Return two denominators. A cold board does not imply a failed evaluation."""
    import esports_stale as clocks

    if not clocks.fresh(status.get("ok_at"), clocks.DOTA_PASS_MAX_AGE_S, now):
        stage = "stale_worker" if status.get("ok_at") else "no_success"
    elif status.get("failed"):
        stage = "worker_error"
    elif status.get("refused"):
        stage = "worker_refused"
    elif (worker.get("state") != "ok" or not worker.get("ready") or
          clocks.ts(worker.get("at")) != clocks.ts(status.get("finished_at")) or
          worker.get("model") != status.get("model_version")):
        stage = "trace_unavailable"
    else:
        stage = "fresh"
    out = dict(worker=stage, state="board_not_observed", rows=[], counts={}, total=None)
    if not snap:
        return out
    if not clocks.fresh(snap.get("at"), 120, now):
        return dict(out, state="board_expired")
    out["at"] = snap["at"]
    seen = Counter()
    by_key = {}
    if stage == "fresh":
        for w in worker["rows"]:
            seen[w["key"]] += 1
            by_key[w["key"]] = w
    index = snap.get("index") or {}
    warming = snap.get("warming") or {}
    if len(index) + len(warming) > MAX_ROWS:
        return dict(out, state="oversize")
    states = []
    for part in (index, warming):
        for ident, rec in part.items():
            try:
                k = board_key(rec)
                w = by_key.get(k) if seen[k] == 1 else None
                joined = (snap.get("estimates") or {}).get(ident)
                reason = _reason(rec, joined, w, stage, visibility, ident in warming,
                                 ident in (snap.get("conflicts") or ()))
                if seen[k] > 1 and reason == "unmatched_revision":
                    reason = "ambiguous_revision"
                states.append(dict(key=k, platform=rec["offer"]["platform"], stage=reason,
                                   worker_stage=w["stage"] if w else None,
                                   worker_detail=w["detail"] if w else None))
            except (AttributeError, ValueError, KeyError, TypeError, OverflowError):
                states.append(dict(stage="invalid_board_identity"))
    counts = dict(Counter(x["stage"] for x in states))
    return dict(out, state="observed", rows=states, counts=counts, total=len(states))


def admin():
    """Read only bounded trace files and the already-built board. No member request or new prediction."""
    if not enabled():
        return dict(state="off")
    try:
        import dota_capture
        import dota_estimates

        directory = dota_capture.journal_dir()
        worker = _read(directory / PASS)
        snap = getattr(sys.modules.get("workspace_dota"), "_SNAP", None)
        try:
            status = _load(directory / "pass_status.json")
        except (FileNotFoundError, ValueError, OSError):
            status = {}
        board = reconcile(worker, status, snap, time.time(), dota_estimates.show_enabled())
        # Idle passes must not erase the reason for yesterday's missing line.
        previous = _read(directory / LAST) if not worker.get("rows") else None
        return dict(version=VERSION, state="ok", worker=worker, board=board, last_active=previous,
                    release_allowed=False)
    except Exception:
        return dict(version=VERSION, state="unavailable", release_allowed=False)
