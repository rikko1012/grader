"""Bind a late-announced CoD fixture to a read-only player history.

A tournament can leave the second team open until the prior series ends.
The published start may already have passed when both rosters first appear.
The true roster clock is retained. Never use this as pregame evidence.
"""
from datetime import timedelta
import json
import os
from pathlib import Path

from . import facts
from .identity import instant


def evidence(raw, mid, observed):
    from .history import cod_page
    match = cod_page(raw).get("initialMatchState") or {}
    if (str(match.get("id")) != mid or match.get("status") != "upcoming"
            or match.get("games") != [] or match.get("winner_id") or match.get("completed_at")
            or match.get("started_at") or match.get("deleted_at")
            or not all(k in match and match[k] is None for k in ("team_1_score","team_2_score"))):
        return None
    return {"match":mid, "unplayed_as_of":observed}


def _read(path):
    with path.open("rb") as f:
        data = f.read(65537)
    if len(data) > 65536:
        raise ValueError("oversize")
    d = json.loads(data)
    if not isinstance(d, dict):
        raise ValueError("bad source")
    return d


def proof(directory, event, people, now, latest_at):
    """Require a recent active index, matching detail and the same two facts."""
    if os.getenv("SPORTS_COD_DELAY_HISTORY","1") != "1":
        return
    eid = event["id"]
    mid = eid.removeprefix("cod:breakingpoint:")
    start = instant(event["start"])
    if (not mid.isascii() or not mid.isdigit() or len(mid) > 12 or not start <= instant(latest_at) <= now
            or now - start > timedelta(hours=4)):
        return
    root = Path(directory)/"upcoming"
    try:
        index = _read(root/"index.json")
        source = _read(root/(mid+".json"))
        stamp = source["unplayed"]["unplayed_as_of"]
        seen = instant(stamp)
        checked = instant(index["observed_at"])
        if (not isinstance(index["ids"], list) or index["ids"].count(mid)!=1 or mid in index.get("pending_teams", ())
                or source.get("error") or source.get("pending_teams")
                or source["unplayed"]["match"]!=mid
                or not now - timedelta(minutes=10) <= min(checked, seen) <= max(checked, seen) <= now
                or instant(latest_at)>seen or instant(source["event"]["observed_at"])!=seen
                or any(instant(p["observed_at"])!=seen for p in source["players"])
                or facts.content(source["event"])!=event or facts.content(source["players"])!=people):
            return
        return stamp
    except (OSError, TypeError, ValueError, KeyError, AttributeError, IndexError, RecursionError, OverflowError):
        return
