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

# Health and the admin view share one bounded reader. Never start a second full scan to classify a count.
VIEW_TIMEOUT_S = 1.5
VIEW_BUDGET_S = 3.0
HEALTH_TIMEOUT_S = 0.2
HEALTH_BUDGET_S = 3.0
MAX_ROWS = 5000
MAX_GROUPS = 500


def classify(raw):
    """One open row's stage from its stored result text - the single rule the lag view and the health split share."""
    try:
        obj = json.loads(raw or "{}")
    except (ValueError, TypeError, RecursionError):
        obj = None
    if not isinstance(obj, dict):
        return "unknown_payload"
    note = obj.get("rule_pending")
    if note is not None:
        kind = note.get("rule") if isinstance(note, dict) else None
        if kind in ("forfeit_in_scope", "forfeit_outside_scope"):
            return kind
        if kind in ("rename-lineup", "reschedule", "player_missed_map_in_scope"):
            return "other_rule_pending"
        return "unknown_payload"  # a damaged or unrecognized note cannot excuse a missing result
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
            """SELECT match_slug, substr(match_start,1,19),substr(book,1,30),substr(scope,1,12),
            test,substr(result,1,8192) FROM picks WHERE status='open' AND test IN (0,2)
            AND match_start IS NOT NULL AND substr(match_start,1,19)<? LIMIT ?""",
            (cutoff, MAX_ROWS + 1),
        ):
            if time.monotonic() > end:
                raise TimeoutError("lag summary")
            yield cutoff, row
        if time.monotonic() > end:
            raise TimeoutError("lag summary")


def _snapshot(path, now, budget, timeout, days):
    """One consistent snapshot for the clock, policy split and optional owner groups. No schema change."""
    now = now or datetime.now(timezone.utc)
    cutoff = (now - timedelta(hours=8)).strftime("%Y-%m-%dT%H:%M:%S")
    old_cut = (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
    groups, stages, matches, old_matches = Counter(), Counter(), set(), set()
    oldest = None
    total = old = old_held = members = members_held = 0
    with closing(_rows(path, now, budget, timeout)) as rows:
        for _, (slug, start, book, scope, test, raw) in rows:
            total += 1
            if total > MAX_ROWS:
                return {"state": "too_many_rows"}, None
            stage = classify(raw)
            held = stage in RULE_PENDING
            stages[stage] += 1
            members += int(test == 0 and not held)
            members_held += int(test == 0 and held)
            if slug is not None:                      # same as COUNT(DISTINCT match_slug), before display truncation
                matches.add(slug)
            if oldest is None or start < oldest:
                oldest = start
            if start < old_cut:
                old += 1
                old_held += int(held)
                if slug is not None:
                    old_matches.add(slug)
            if len(groups) <= MAX_GROUPS:
                groups[slug[:160] if slug is not None else None, start, book, scope, test, stage] += 1
    held = sum(stages[k] for k in RULE_PENDING)
    summary = {"total": total, "matches": len(matches), "oldest_start": oldest, "hours": 8,
               "unresolved": old, "unresolved_matches": len(old_matches), "unresolved_after_days": days,
               "rule_pending": held, "unresolved_unheld": stages["unresolved"],
               "awaiting_source_or_identity": stages["awaiting_source_or_identity"], "unknown_payload": stages["unknown_payload"],
               "needs_attention": total - held, "attention_member": members, "attention_board": total - held - members, "held_member": members_held,
               "overdue_held": old_held, "overdue_unheld": old - old_held}
    if len(groups) > MAX_GROUPS:                      # the count is complete even when the owner detail is too large
        return {"state": "too_many_groups"}, summary
    report = {"state": "complete", "cutoff_utc": cutoff + "Z", "open_after_8h": total, "summary": summary,
              "groups": [dict(match=k[0], start_utc=k[1] + "Z", book=k[2], period=k[3],
                              source="board" if k[4] == 2 else "member", stage=k[5], rows=v)
                         for k, v in groups.most_common()]}
    return report, summary


def read(path, *, now=None, budget=VIEW_BUDGET_S, timeout=VIEW_TIMEOUT_S):
    """Read-only group detail for the authenticated view."""
    return _snapshot(path, now, budget, timeout, 14)[0]


_LAST = {"report": None, "at": None}
_GATE = threading.Lock()


def _remember(path, report):
    global _LAST
    if report.get("state") == "complete":
        _LAST = {"report": report, "at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "path": path.resolve()}


def split(path, *, now=None, budget=HEALTH_BUDGET_S, timeout=HEALTH_TIMEOUT_S, days=14):
    """Fresh counts only. A busy, unreadable or capped snapshot cannot clear a previous alarm."""
    if not _GATE.acquire(blocking=False):
        raise BlockingIOError("lag report in progress")
    try:
        report, summary = _snapshot(path, now, budget, timeout, days)
        _remember(path, report)
        return summary
    finally:
        _GATE.release()


def _enabled():
    return os.getenv("CS2_LAG_VIEW_1220", "1").strip() != "0"


def _last_or_pending(path, why):
    saved = _LAST
    if saved.get("report") is not None and saved.get("path") == path.resolve():
        return 200, dict(saved["report"], served="last_complete", as_of=saved["at"], why=why)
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
        return _last_or_pending(path, "in_progress")
    try:
        try:
            report = read(path, now=now)
        except Exception as e:
            return _last_or_pending(path, type(e).__name__)
        _remember(path, report)
        return 200, report
    finally:
        _GATE.release()
