"""Match-specific ESPN lineup capture for PG-05C. No effect on grades.

Reuse the ordinary history worker, time envelope, source holds and observations.
The final-score queue and its timers are deliberately independent of this probe.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from collections import Counter
from pathlib import Path

from . import expansion_history as history, expansion_soccer, expansion_sources, net
from .contracts import now_utc, parse_utc, utc
from .expansion import COMPETITIONS

STATE = "pregame-xi-v1.json"
WITH_MINUTES = {"eng.1", "esp.1", "ger.1", "ita.1", "fra.1", "bra.1"}
CAP_REQUESTS = 2
MAX_STATE = 512


def _time(raw):
    if not isinstance(raw, str) or not raw:
        raise ValueError("zoned time required")
    return parse_utc(utc(raw))


def _identity(match):
    comp = match["competition"]
    sport, source, league, event, contest = match["event_id"].split(":")
    if (
        sport != "soccer"
        or source != "espn"
        or league != comp
        or COMPETITIONS.get(comp, [""])[0] != "soccer"
        or not event.isdigit()
        or not contest.isdigit()
        or match.get("status") != "scheduled"
    ):
        raise ValueError("invalid scheduled soccer identity")
    return comp, event, contest


def _teams(ids):
    ids = list(ids)
    if len(ids) != 2 or len(set(ids)) != 2 or not all(x.isdigit() and int(x) > 0 for x in ids):
        raise ValueError("two teams required")
    return set(ids)


def evidence(body, match, observed):
    comp, event, contest = _identity(match)
    header = body["header"]
    (game,) = header["competitions"]
    start = _time(match["start"])
    if (
        header["league"]["slug"] != comp
        or str(header["id"]) != event
        or str(game["id"]) != contest
        or game["status"]["type"]["state"] != "pre"
        or _time(game["date"]) != start
        or _time(observed) >= start
    ):
        raise ValueError("fixture changed or started")
    teams = _teams(p["id"].removeprefix("soccer:team:espn:") for p in match["participants"])
    if teams != _teams(str(x["id"]) for x in game["competitors"]) or teams != _teams(
        str(x["team"]["id"]) for x in body["rosters"]
    ):
        raise ValueError("teams changed")
    ids = set()
    for club in body["rosters"]:
        squad = club["roster"]
        if len(squad) > 50 or sum(p.get("starter") is True for p in squad) != 11:
            raise ValueError("missing explicit eleven")
        for p in squad:
            pid = str(p["athlete"]["id"])
            if not pid.isdigit() or int(pid) <= 0 or pid in ids:
                raise ValueError("ambiguous player")
            ids.add(pid)
    players = history.roster_identity(body, match)
    if len(players) != len(ids):
        raise ValueError("incomplete roster")
    # Never replace the player's authoritative board identity with research data.
    facts = expansion_soccer.parse_context(body, dict(match, players=players), observed)
    if sum(r.kind == "starter" and r.present == "yes" for r in facts.records) != 22:
        raise ValueError("incomplete starter identities")
    return facts


def _load(path, now):
    try:
        if path.stat().st_size > 262144:
            return {}
        data = json.loads(path.read_text(encoding="utf8"))
        if not isinstance(data, dict):
            return {}
    except (ValueError, OSError):
        return {}
    good = {}
    for key, v in data.items():
        try:
            age = (now - _time(v["at"])).total_seconds()
            if (
                0 <= age <= 7200
                and 0 < (_time(v["start"]) - now).total_seconds() <= 4200
                and isinstance(v["tries"], int)
                and 1 <= v["tries"] <= 3
                and isinstance(v["complete"], bool)
            ):
                good[key] = v
        except (KeyError, ValueError, TypeError, OverflowError):
            continue
    return good


def queue(catalogs, slate, seen, now):
    offered = {
        m["event_id"]
        for k in ("teams", "tabs")
        for side in (slate.get(k) or {}).values()
        for m in side.get("matches", ())
    }
    candidates = []
    for comp, rows in catalogs.items():
        for eid, m in rows.items():
            if m.get("status") != "scheduled" or (comp not in WITH_MINUTES and eid not in offered):
                continue
            try:
                if _identity(m)[0] != comp or eid != m["event_id"]:
                    continue
                seconds = (_time(m["start"]) - now).total_seconds()
                if not 45 < seconds <= 65 * 60:
                    continue
                prev = seen.get(eid, {})
                if prev.get("start") != m["start"]:
                    prev = {}
                attempts = prev.get("tries", 0)
                if attempts >= 3 or (prev.get("complete") and seconds > 15 * 60):
                    continue
                if (
                    prev.get("complete")
                    and (_time(m["start"]) - _time(prev["at"])).total_seconds() <= 15 * 60
                ):
                    continue
                recent = [
                    _time(t)
                    for t in (m.get("summary_attempt_at"), m.get("summary_checked_at"), prev.get("at"))
                    if t
                ]
                if recent and (now - max(recent)).total_seconds() < 600:
                    continue
                candidates.append(
                    (
                        (
                            eid not in offered,
                            bool(prev.get("complete")),
                            bool(attempts),
                            comp not in WITH_MINUTES,
                            seconds,
                            eid,
                        ),
                        m,
                        attempts,
                    )
                )
            except (KeyError, AttributeError, ValueError, TypeError, OverflowError):
                continue
    return [(m, n) for _, m, n in sorted(candidates, key=lambda item: item[0])]


def run(catalogs, slate, persist, directory, deadline):
    info = {"requests": 0, "ok": 0, "rows": 0, "complete": 0, "errors": [], "state": "idle"}
    if os.environ.get("SCOUT_SOCCER_LINEUPS_1213", "1") != "1":
        return dict(info, state="off")
    began = time.monotonic()
    end = min(deadline, began + 11)
    path = Path(directory) / STATE
    now = _time(now_utc())
    seen = _load(path, now)
    options = queue(catalogs, slate, seen, now)
    info["due"] = len(options)
    outcomes = Counter()
    for m, previous in options[:CAP_REQUESTS]:
        if history.stopping() or end - time.monotonic() < 5:
            info["state"] = "budget"
            break
        comp, event, _ = _identity(m)
        url = f"https://site.api.espn.com/apis/site/v2/sports/soccer/{comp}/summary"
        try:
            info["requests"] += 1
            info["state"] = "checked"
            raw = expansion_sources.get_json(
                "soccer",
                url,
                params={"event": event},
                timeout=4,
                tries=1,
                max_bytes=history.HISTORY_MAX_BYTES,
            )
            info["ok"] += 1
            observed = now_utc()
            seen[m["event_id"]] = {
                "at": observed,
                "tries": previous + 1,
                "start": m["start"],
                "complete": False,
            }
            try:
                feed = evidence(raw, m, observed)
            except (KeyError, IndexError, ValueError, TypeError, AttributeError, OverflowError):
                outcomes["not_confirmed"] += 1
                continue
            if not persist(feed, comp):
                outcomes["storage"] += 1
                break
            seen[m["event_id"]]["complete"] = True
            info["rows"] += len(feed.records)
            info["complete"] += 1
        except (net.HttpError, OSError, sqlite3.Error, ValueError) as exc:
            info["errors"].append(net.error_label(exc))
            info["state"] = "failed"
            break
    if info["requests"] and seen:
        history.atomic_json(path, dict(sorted(seen.items(), key=lambda item: item[1]["at"])[-MAX_STATE:]))
    info["seconds"] = round(time.monotonic() - began, 2)
    info["outcomes"] = dict(outcomes)
    return info
