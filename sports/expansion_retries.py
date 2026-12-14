"""Bounded worker diagnostics and fair retry of failed ESPN team lookups.

Only the job state contains the retry times. Never infer availability or stats
from failures, and never persist a response body, exception text or URL here.
"""
import re

from .contracts import parse_utc
from .net import HttpError


def _key(v):
    return v if isinstance(v,str) and re.fullmatch(r"[a-z0-9_.-]{1,48}", v) else "unknown"


def note(state, stage, comp, subject, exc):
    if state is None:
        return
    items = state.setdefault("source_errors", [])
    if len(items)>=12:
        return
    row = {"stage": _key(stage), "competition": _key(comp), "type": type(exc).__name__}
    # Numeric team and event IDs, or ESPN date windows only.
    if re.fullmatch(r"[0-9]{1,16}(?:-[0-9]{8})?", str(subject)):
        row["subject"] = str(subject)
    if isinstance(exc, HttpError):
        if type(exc.status) is int and 100<=exc.status<600:
            row["http"] = exc.status
        row["deferred"] = bool(exc.held)
    elif isinstance(exc, ValueError):
        reasons = {"summary competition mismatch": "wrong_competition",
                   "roster team mismatch": "wrong_roster_team",
                   "schedule team mismatch": "wrong_schedule_team"}
        row["reason"] = reasons.get(str(exc), "invalid_data")
        if str(exc) == "invalid final summary":
            row["reason"] = {"final identity mismatch":"final_identity", "foreign roster":"foreign_roster",
                             "two teams for player":"duplicate_player", "foreign stat":"foreign_stat"}.get(
                                 str(exc.__cause__), "invalid_summary")
    items.append(row)


def _age(saved, field, now):
    try:
        at = parse_utc(saved[field])
        return (now-at).total_seconds()
    except (KeyError, TypeError, AttributeError, ValueError, OverflowError):
        return None


def waiting(saved, now):
    seconds = _age(saved,"failed_at",now)
    count = saved.get("failures",0)
    if seconds is None or type(count) is not int or not 1<=count<=4:
        return False
    return 0 <= seconds < min(3600, 600 * 2**(count-1))


def failed(saved, now, exc):
    # An upstream hold is shared by the transport. A held request was never
    # sent. Do not charge it as a failing team or extend the hold locally.
    if isinstance(exc, HttpError) and (exc.held or exc.status in (429,503)):
        return
    count = saved.get("failures",0)
    age = _age(saved,"failed_at",now)
    count = count if age is not None and 0<=age<86400 and type(count) is int and 0<count<=4 else 0
    saved.update(failed_at=now.isoformat(), failures=min(count+1,4))


def success(saved):
    for k in ("failed_at","failures","first_attempt_at"):
        saved.pop(k,None)


def keep(state, now):
    # Preserve recent attempts even when the regular and first-look passes
    # write the same file in sequence. Abandon old failures independently.
    out = {}
    for key, saved in state.items():
        if not isinstance(saved,dict):
            continue
        checked = _age(saved,"checked_at",now)
        attempted = _age(saved,"first_attempt_at",now)
        failure = _age(saved,"failed_at",now)
        # Existing roster timestamp may be a few seconds after batch start.
        ok = checked is not None and -3600<checked<7*86400
        front = attempted is not None and -3600<attempted<3600
        recent = failure is not None and -3600<failure<86400
        if ok or front or recent:
            item = dict(saved) if ok else {k:saved[k] for k in ("first_attempt_at","failed_at","failures") if k in saved}
            if not front:
                item.pop("first_attempt_at",None)
            if not recent:
                item.pop("failed_at",None)
                item.pop("failures",None)
            out[key] = item
    return out
