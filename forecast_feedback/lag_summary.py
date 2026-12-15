"""Explain the CS2 eight-hour health count without exporting members or full picks."""

from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import sqlite3
import time


def read(path, *, now=None, budget=1.0):
    now = now or datetime.now(timezone.utc)
    if budget <= 0:
        raise TimeoutError("lag summary")
    end = time.monotonic() + budget
    cutoff = (now - timedelta(hours=8)).strftime("%Y-%m-%dT%H:%M:%S")
    groups = Counter()
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.06)) as db:
        db.set_progress_handler(lambda: int(time.monotonic() > end), 10000)
        for slug, start, book, scope, test, raw in db.execute(
            """SELECT substr(match_slug,1,160), substr(match_start,1,19),substr(book,1,30),substr(scope,1,12),
            test,substr(result,1,8192) FROM picks WHERE status='open' AND test IN (0,2)
            AND match_start IS NOT NULL AND substr(match_start,1,19)<? LIMIT 5001""",
            (cutoff,),
        ):
            if time.monotonic() > end:
                raise TimeoutError("lag summary")
            try:
                obj = json.loads(raw or "{}")
            except (ValueError, TypeError, RecursionError):
                obj = None
            reason = "awaiting_source_or_identity"
            if not isinstance(obj, dict):
                reason = "unknown_payload"
            elif isinstance(obj.get("rule_pending"), dict):
                kind = obj["rule_pending"].get("rule")
                reason = (
                    kind if kind in ("forfeit_in_scope", "forfeit_outside_scope") else "other_rule_pending"
                )
            elif isinstance(obj.get("unresolved"), dict):
                reason = "unresolved"
            groups[slug, start, book, scope, test, reason] += 1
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
