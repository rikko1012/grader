"""Reuse pregame sightings already returned beside final scores, with zero extra requests."""

from __future__ import annotations

import json
import os
import time
from collections import Counter
from email.utils import parsedate_to_datetime
from pathlib import Path
from datetime import datetime, timezone

from . import entities


def source_time(date, age, requested):
    """Use the earliest plausible server clock, never the end of the download."""
    try:
        age = int(age or 0)
        stamp = parsedate_to_datetime(date)
    except (TypeError, ValueError, OverflowError):
        return None
    if stamp.tzinfo is None or not 0 <= age <= 300:
        return None
    t = min(requested, stamp.timestamp()) - age
    if requested - t > 300 or stamp.timestamp() > requested + 5:
        return None
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def _teams(e):
    ids = {str(t["id"]) for t in e["teams"] if t.get("id")}
    return ids if len(ids) == 2 else set()


def _clockable(raw, sport):
    """Require each provider to be explicitly pregame. No delayed or live fixtures."""
    if sport in ("wnba", "cbb", "cfb"):
        rows = []
        for group in raw.get("events", []):
            comps = group.get("competitions") or []
            if len(comps) != 1:
                continue
            game = comps[0]
            states = [x["status"]["type"] for x in (group, game) if x.get("status")]
            if (
                not states
                or any(
                    q.get("state") != "pre"
                    or q.get("completed") is not False
                    or q.get("name") != "STATUS_SCHEDULED"
                    for q in states
                )
                or not group.get("id")
                or game.get("id") != group.get("id")
                or (group.get("date") and game.get("date") and group["date"] != game["date"])
            ):
                continue
            rows.append(group)
        return {"events": rows}
    if sport == "nhl":
        return {
            "games": [
                g
                for g in raw.get("games", [])
                if g.get("gameState") in {"FUT", "PRE"}
                and g.get("gameScheduleState") == "OK"
                and not g.get("periodDescriptor", {}).get("number")
            ]
        }
    if sport == "mlb":
        return {
            "dates": [
                {
                    "games": [
                        g
                        for g in day.get("games", [])
                        if g.get("status", {}).get("detailedState") in {"Scheduled", "Pre-Game", "Warmup"}
                        and not g.get("resumedFrom")
                        and not g.get("resumeDate")
                    ]
                }
                for day in raw.get("dates", [])
            ]
        }
    return {}


def capture(root, sport, day, raw, response):
    from forecast_feedback import event_clock, opportunity as op

    if (
        os.getenv("SPORTS_INDEX_CLOCKS", "1") != "1"
        or os.getenv("SCOUT_OPPORTUNITY_CLOCKS", "1") == "0"
        or not op.on(sport)
        or not response
    ):
        return {}
    # Only compare games that the roster collector already paired to the active
    # offer slate. The cached calendar is a filter, never evidence of start time.
    folder = Path(root) / sport
    path = folder / "calendar" / f"{day}.json"
    if not path.is_file() or path.stat().st_size > 3_000_000:
        return {}
    at = source_time(*response)
    if not at or not 0 <= time.time() - op.ts(at) <= 300:
        return {"unconfirmed_date": 1}
    old = json.loads(path.read_bytes())
    if not 0 <= op.ts(at) - op.ts(old["observed_at"]) <= 24 * 3600:
        return {}
    # Reject duplicate identifiers even when only one of the copies says "pre".
    if sport in ("wnba", "cbb", "cfb"):
        raw_ids = (x.get("id") for x in raw.get("events", ()))
    elif sport == "mlb":
        raw_ids = (g.get("gamePk") for day_entry in raw.get("dates", ()) for g in day_entry.get("games", ()))
    else:
        raw_ids = (x.get("id") for x in raw.get("games", ()))
    unique = Counter(map(str, raw_ids))
    current = [
        e for e in entities.schedule(_clockable(raw, sport), sport, at) if unique[e["id"].split(":")[-1]] == 1
    ]
    ids = Counter(e["id"] for e in current)
    previous = old["events"]
    earlier = Counter(e["id"] for e in previous)
    teams = {
        e["id"]: _teams(e)
        for e in previous
        if e.get("sport") == sport and e.get("source") == event_clock.SOURCES[sport]
    }
    usable = [
        e
        for e in current
        if ids[e["id"]] == earlier[e["id"]] == 1
        and teams.get(e["id"])
        and _teams(e) == teams[e["id"]]
        and 0 < op.ts(e["start"]) - op.ts(at) <= 6 * 3600
    ]
    if not usable:
        return {"eligible": 0}
    summary = {"eligible": len(usable), "records": 0}

    def save(directory):
        stats = event_clock.record("schedule", directory, sport, usable)
        queue = [stats]
        while queue:
            item = queue.pop()
            summary["records"] += int(item.get("added", 0))
            if item.get("error"):
                summary["error"] = item["error"]
            queue.extend(v for v in item.values() if isinstance(v, dict))

    save(root)
    if sport in ("nhl", "cfb"):
        save(folder)
        from forecast_feedback import period_receipts

        if period_receipts.enabled(sport):
            save(folder / period_receipts.STORE)
    return summary
