"""Explain the CS2 eight-hour health count without exporting members or full picks."""

from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import os
import sqlite3
import threading
import time

# Stages that are deliberate holds (a platform rule not published / a forfeit decision pending), not stuck rows.
RULE_PENDING = ("forfeit_in_scope", "forfeit_outside_scope", "other_rule_pending")

# fix-cs2-1220 DEF-4: the admin lag view is a single-caller report; under post-restart load the old 0.06 s lock wait /
# 1.0 s budget failed 4 of 5 reads. The /health split (D3) keeps a short budget (it runs inside ops_checks).
VIEW_TIMEOUT_S = 1.5
VIEW_BUDGET_S = 3.0


def classify(raw):
    """One open row's stage from its stored result text - the single rule the lag view and the health split share."""
    try:
        obj = json.loads(raw or "{}")
    except (ValueError, TypeError, RecursionError):
        obj = None
    if not isinstance(obj, dict):
        return "unknown_payload"
    if isinstance(obj.get("rule_pending"), dict):
        kind = obj["rule_pending"].get("rule")
        return kind if kind in ("forfeit_in_scope", "forfeit_outside_scope") else "other_rule_pending"
    if isinstance(obj.get("unresolved"), dict):
        return "unresolved"
    return "awaiting_source_or_identity"


def _rows(path, now, budget, timeout):
    if budget <= 0:
        raise TimeoutError("lag summary")
    end = time.monotonic() + budget
    cutoff = (now - timedelta(hours=8)).strftime("%Y-%m-%dT%H:%M:%S")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=timeout)) as db:
        db.set_progress_handler(lambda: int(time.monotonic() > end), 10000)
        for row in db.execute(
            """SELECT substr(match_slug,1,160), substr(match_start,1,19),substr(book,1,30),substr(scope,1,12),
            test,substr(result,1,8192) FROM picks WHERE status='open' AND test IN (0,2)
            AND match_start IS NOT NULL AND substr(match_start,1,19)<? LIMIT 5001""",
            (cutoff,),
        ):
            if time.monotonic() > end:
                raise TimeoutError("lag summary")
            yield cutoff, row


def read(path, *, now=None, budget=VIEW_BUDGET_S, timeout=VIEW_TIMEOUT_S):
    now = now or datetime.now(timezone.utc)
    cutoff = (now - timedelta(hours=8)).strftime("%Y-%m-%dT%H:%M:%S")
    groups = Counter()
    with closing(_rows(path, now, budget, timeout)) as rows:
        for _, (slug, start, book, scope, test, raw) in rows:
            groups[slug, start, book, scope, test, classify(raw)] += 1
            if len(groups) > 500:
                return {"state": "too_many_groups"}
    n = sum(groups.values())
    if n > 5000:
        return {"state": "too_many_rows"}
    return {
        "state": "complete",
        "cutoff_utc": cutoff + "Z",
        "open_after_8h": n,
        "groups": [
            dict(
                match=k[0],
                start_utc=k[1] + "Z",
                book=k[2],
                period=k[3],
                source="board" if k[4] == 2 else "member",
                stage=k[5],
                rows=v,
            )
            for k, v in groups.most_common()
        ],
    }


def split(path, *, now=None, budget=0.5, timeout=0.2):
    """fix-cs2-1220 D3: the /health eight-hour count split by stage. needs_attention = every row that is NOT a deliberate
    rule_pending hold (awaiting source / identity, unresolved without a hold, unreadable). Raises on any read failure
    (the caller then keeps the plain count); None when there are too many rows to classify within the bound."""
    now = now or datetime.now(timezone.utc)
    stages = Counter()
    with closing(_rows(path, now, budget, timeout)) as rows:
        for _, row in rows:
            stages[classify(row[5])] += 1
    total = sum(stages.values())
    if total > 5000:
        return None
    held = sum(stages[k] for k in RULE_PENDING)
    return {"total": total, "rule_pending": held, "unresolved_unheld": stages["unresolved"],
            "awaiting_source_or_identity": stages["awaiting_source_or_identity"],
            "unknown_payload": stages["unknown_payload"], "needs_attention": total - held}


# fix-cs2-1220 DEF-4: the admin view keeps its last complete report and never stacks reads (one at a time).
_LAST = {"report": None, "at": None}
_GATE = threading.Lock()


def _enabled():
    return os.getenv("CS2_LAG_VIEW_1220", "1").strip() != "0"


def _last_or_pending(why):
    last = _LAST["report"]
    if last is not None:
        return 200, dict(last, served="last_complete", as_of=_LAST["at"], why=why)
    return 202, {"state": "pending", "why": why}


def serve(path, *, now=None):
    """(HTTP status, body) for /admin/unresolved.json?view=lag. A fresh complete read when it can; otherwise the last complete
    report with its as_of time, or 202 {"state": "pending", "why": <exception name | 'in_progress'>} - never a bare 503.
    CS2_LAG_VIEW_1220=0: the previous behaviour (one short read, 503 'unavailable' on any failure)."""
    if not _enabled():
        try:
            return 200, read(path, now=now, budget=1.0, timeout=0.06)
        except Exception:
            return 503, {"state": "unavailable"}
    if not _GATE.acquire(blocking=False):
        return _last_or_pending("in_progress")
    try:
        try:
            report = read(path, now=now)
        except Exception as e:
            return _last_or_pending(type(e).__name__)
        if report.get("state") == "complete":
            _LAST["report"] = report
            _LAST["at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        return 200, report
    finally:
        _GATE.release()
