"""Tennis-only forward capture. The private ledger is the only write target."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
import unicodedata
from collections import Counter, defaultdict
from datetime import date
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace

from forecast_feedback import opportunity as op
from forecast_feedback import tail_probability as tail

from . import expansion_formats, store, tennis_draw_links, tennis_schedule
from . import opportunity_expansion as exp
from .contracts import utc
from .projection_candidates import opportunity_tennis as existing
from .projection_candidates import tennis_matchup as model

COURTS = Path(model.__file__).with_name("tennis_courts_1215.json")
LOWER = {"atp_challenger": "atp", "wta125": "wta"}
SURFACES = {"Hard", "Grass", "Clay", "Carpet"}


def version(arm):
    return op.version(
        "tennis-matchup-" + arm + "-1",
        __file__,
        model.__file__,
        COURTS,
        existing.__file__,
        expansion_formats.__file__,
        exp.__file__,
        exp.history.__file__,
        store.__file__,
        tennis_schedule.__file__,
        tennis_draw_links.__file__,
        op.__file__,
        tail.__file__,
    )


def _venue(name):
    text = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower()
    return re.sub("[^a-z0-9]", "", text.strip().removesuffix(" challenger"))


@lru_cache(maxsize=1)
def _weeks():
    weeks = defaultdict(list)
    for group in json.loads(COURTS.read_text("utf-8")):
        for venue, start, end, surface, *alias in group["weeks"]:
            weeks[group["competition"], _venue(venue)].append(
                (
                    date.fromisoformat(start),
                    date.fromisoformat(end),
                    alias[0] if alias else None,
                    (surface, group["known_at"], group["sha256"]),
                )
            )
    return weeks


def court(match, cutoff):
    """Exact dated venue evidence only. Disagreement never selects a court."""
    comp = match["competition"]
    known = match.get("surface_known_at")
    live = existing._court(match, cutoff)
    candidates = [(live, known, op.digest(match["surface_source"]))] if live else []
    if comp in LOWER:
        day = date.fromisoformat(utc(match["start"])[:10])
        series = match["event_id"].split(":")[3]
        for start, end, tournament, proof in _weeks().get((comp, _venue(match.get("name"))), ()):
            if (
                start <= day <= end
                and (not tournament or tournament == series)
                and op.ts(proof[1]) <= cutoff
                and proof[0] in SURFACES
            ):
                candidates.append(proof)
    if len({c[0] for c in candidates}) == 1 and len(candidates) - bool(live) <= 1:
        return tuple(candidates[0])
    return None


def _source(comp):
    return (LOWER[comp], "365scores") if comp in LOWER else (comp, "espn")


def _event_id(key, comp):
    league, source = _source(comp)
    tournament = "[1-9][0-9]*" if comp in LOWER else r"[1-9][0-9]*(?:-[0-9]{4})?"
    return re.fullmatch(f"{league}:{source}:{comp}:{tournament}:[1-9][0-9]*", key or "")


def _binding(o, f, facts, game, near, links, now):
    ident = f["identity"]
    comp = ident["competition"]
    league, source = _source(comp)
    fixture = facts.get("event") or {}
    people = sorted(p["id"] for p in game["participants"])
    if (
        comp not in {"atp", "wta", *LOWER}
        or not _event_id(ident["event_id"], comp)
        or game.get("competition") != comp
        or game["event_id"] != ident["event_id"]
        or str(game.get("source_event_id", game["event_id"].split(":")[-1])) != game["event_id"].split(":")[-1]
        or len(people) != 2
        or people[0] == people[1]
        or ident["player_id"] not in people
        or any(not re.fullmatch(f"{league}:player:{source}:[1-9][0-9]*", p) for p in people)
        or any(game.get(k) for k in ("doubles", "is_double", "no_ad", "short_sets", "cancelled", "canceled"))
        or facts.get("doubles")
        or f.get("component_model")
        or tennis_schedule.conflict(o, facts)
        or f.get("history_scope") != f["scope"]
        or facts.get("scope") != f["scope"]
        or fixture.get("event_id") != game["event_id"]
        or fixture.get("status") != "scheduled"
        or op.ts(fixture["start"]) != op.ts(game["start"])
        or op.ts(facts["checked_at"]) > now
        or abs(op.ts(o["start"]) - op.ts(game["start"])) > 7200
        or (game.get("major") is not False and (comp not in LOWER or game.get("major") is not None))
        or re.search(r"next[\s-]*gen|exhibition|fast4", str(game.get("name")), re.IGNORECASE)
        or (f.get("context_used") or {}).get("best_of") not in (None, 3)
        or (facts.get("context") or {}).get("best_of") not in (None, 3)
    ):
        return None
    if any(game.get(k) and op.ts(game[k]) > now for k in ("observed_at", "known_at")):
        return None
    nearby = near(o["start"])
    if any(
        other["competition"] == comp
        and other["event_id"] != game["event_id"]
        and any(p["id"] in people for p in other["participants"])
        for other in nearby
    ):
        return None
    rules = existing._rules(comp, game, op.ts(f["made_at"]))
    if rules is None or rules.best_of != 3:
        return None
    if "current_draw_link" in facts:
        resolved = links.resolve(o) if links else None
    else:
        resolved = exp.history.resolve(o, nearby)
    return tuple(people) if resolved == ident else None


def _available(record, cutoff):
    return (
        op.ts(record.observed_at) <= cutoff
        and op.ts(record.known_at) <= cutoff
        and (not record.source_updated_at or op.ts(record.source_updated_at) <= cutoff)
    )


def _valid_event(event, eid, comp, cutoff, status):
    league, src = _source(comp)
    return (
        event
        and event.status == status
        and event.event_id == eid
        and event.league == league
        and event.start_source == src
        and event.start_utc
        and _available(event, cutoff)
        and [v.source_id for v in event.source_ids if v.source == src] == [eid.split(":")[-1]]
    )


def _inputs(con, path, signature, game, player, before, catalog, mirror, deadline):
    """One dated player page. Preserve unit, participation, clocks and source revision."""
    comp, target = game["competition"], game["event_id"]
    league, source = _source(comp)
    cutoff = op.ts(before)
    arms = ("sets", "service") if comp in LOWER else ("sets",)
    allowed = {(model.FIELDS[a][0], k) for a in arms for k in model.FIELDS[a][1]}
    names = {k for _, k in allowed}
    page = store._latest_rows(con, "stat", "player_id=?", [player], before, 2000)
    if len(page) >= 2000:
        page = []
        for stat in sorted(names):
            subset = store._latest_rows(con, "stat", "player_id=? AND stat=?", [player, stat], before, 2000)
            if len(subset) >= 2000:
                raise ValueError("incomplete player page")
            page.extend(subset)
    columns, seen, events = defaultdict(dict), set(), {}
    for raw in page:
        if time.monotonic() >= deadline:
            raise TimeoutError
        if raw["stat"] not in names:
            continue
        r = store._rec(raw)
        e, key = r.event_id, (r.scope, r.stat)
        if key not in allowed or e == target or not _event_id(e, comp):
            continue
        if (key, e) in seen:
            columns[key].pop(e, None)
            continue
        seen.add((key, e))
        if (
            r.participant_id != player
            or r.participant_type != "player"
            or r.league != league
            or r.source != source
            or r.source_ref != e.split(":")[-1]
            or r.unit != "count"
            or r.participation != "played"
            or r.final is not True
            or r.includes_overtime != "no"
            or not _available(r, cutoff)
        ):
            continue
        if e not in events:
            event = exp.history._event(con, str(path), signature, e, before)
            events[e] = None
            if _valid_event(event, e, comp, cutoff, "final"):
                day = op.ts(event.start_utc)
                if cutoff - 365 * 86400 <= day < min(op.ts(event.known_at), op.ts(event.observed_at)):
                    past = catalog.get(e) or {}
                    surface = None
                    if (
                        past.get("event_id") == e
                        and past.get("competition") == comp
                        and past.get("status") == "final"
                        and op.ts(past["start"]) == day
                        and player in {p["id"] for p in past.get("participants", [])}
                    ):
                        surface = court(past, cutoff)
                    events[e] = (day, surface, event.known_at, event.observed_at)
        if events[e] and events[e][0] < min(op.ts(r.known_at), op.ts(r.observed_at)):
            columns[key][e] = (r.value, max(op.ts(r.observed_at), op.ts(r.known_at)), raw["record_id"])
    inputs = {}
    for arm in arms:
        scope, names = model.FIELDS[arm]
        cols = [columns[scope, name] for name in names]
        keys = [set(sorted(c, key=lambda k: (events[k][0], k), reverse=True)[:40]) for c in cols]
        rows = inputs[arm] = {}
        for e in set.intersection(*keys):
            parts = [c[e] for c in cols]
            values = model.counts(arm, [v[0] for v in parts], mirror)
            if values is not None:
                rows[e] = (
                    events[e][0],
                    max(x[1] for x in parts),
                    events[e][1],
                    values,
                    op.digest([player, e, events[e], parts]),
                )
    return inputs


def _work(root, board, doc, now, versions, stats):
    current = exp._read(root / "current-matches.json", 3_000_000, [])
    ids = Counter((m["competition"], m["event_id"]) for m in current)
    matches = {
        (m["competition"], m["event_id"]): m for m in current if ids[m["competition"], m["event_id"]] == 1
    }
    near = exp.history.kickoff_filter(current)
    links = tennis_draw_links.checked(board, current, op.iso(now))
    research = exp.research.saved("tennis").get("players", {})
    work = {}
    for o in board:
        try:
            if (
                o.get("stat") not in model.MARKETS.get(o.get("scope"), ())
                or o.get("promotional")
                or not op.ts(model.REGISTERED) <= op.ts(o["observed_at"]) <= now
                or now - op.ts(o["observed_at"]) >= exp.boards.MAX_AGE
                or (o.get("source_updated_at") and op.ts(o["source_updated_at"]) > now)
                or any(v.get("offered", True) is not True for v in o["sides"].values())
            ):
                continue
            pair = exp._join("tennis", o, doc, research, matches, now)
            if not pair:
                continue
            f, facts, game = pair
            people = _binding(o, f, facts, game, near, links, now)
            if not people:
                stats["unverified_fixture"] += 1
                continue
            for arm, tag in versions.items():
                if arm == "service" and game["competition"] not in LOWER:
                    continue
                row = exp._row("tennis", o, f, game, tag, now, op.skip("not_computed"))
                work.setdefault(op.identity(row), (row, arm, o, f, game, people))
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
            stats["invalid_publication"] += 1
    seen = op.recorded(root, [v[0] for v in work.values()])
    stats.update(eligible=len(work), repeat=len(seen))
    return sorted(
        (v for k, v in work.items() if k not in seen),
        key=lambda v: (op.ts(v[0]["start"]), v[0]["event"], v[3]["made_at"]),
    )


def observe(root, sport, doc, *, clock=time.time, budget=0.8):
    if (
        sport != "tennis"
        or not doc
        or doc.get("sport") != sport
        or not op.on(sport)
        or budget <= 0
        or os.environ.get("SCOUT_TENNIS_MATCHUP", "1") != "1"
        or root.resolve() != exp.boards.root(sport).resolve()
    ):
        return {}
    now, deadline = clock(), time.monotonic() + budget
    if now < op.ts(model.REGISTERED) or not 0 <= now - op.ts(doc["at"]) <= 300:
        return {}
    status, board = exp.boards.board(SimpleNamespace(query={"sport": sport}))
    if status != 200:
        return {"board_unavailable": 1}
    stats, rows, inputs, sims, catalogs = Counter(), [], {}, {}, {}
    versions = {arm: version(arm) for arm in model.FIELDS}
    queue = _work(root, board["offers"], doc, now, versions, stats)
    checked = exp.research._checked_paths(root.parent, exp.history)
    for _, arm, o, f, game, people in queue:
        if time.monotonic() >= deadline or len(rows) >= 150:
            break
        try:
            comp, event, before = game["competition"], game["event_id"], utc(f["made_at"])
            key = (comp, event, people, before)
            if key not in inputs:
                native = root / comp / "canonical.db"
                if not native.is_file():
                    stats["history_not_local"] += 1
                    continue
                path = checked(comp)
                if path.resolve() != native.resolve():
                    raise ValueError("competition path changed")
                signature = exp.history._file_signature(path)
                if comp not in catalogs:
                    catalogs[comp] = exp._read(path.parent / "matches.json", 5_000_000, {})
                with exp.research._research_reader(exp.history, path, signature) as con:
                    target = exp.history._event(con, str(path), signature, event, before)
                    latest = exp.history._event(con, str(path), signature, event, utc(op.iso(now)))
                    if (
                        not _valid_event(target, event, comp, op.ts(before), "scheduled")
                        or not _valid_event(latest, event, comp, now, "scheduled")
                        or op.ts(latest.start_utc) != op.ts(game["start"])
                        or op.ts(target.start_utc) != op.ts(game["start"])
                    ):
                        stats["changed_fixture"] += 1
                        continue
                    pair = [
                        _inputs(con, path, signature, game, p, before, catalogs[comp], bool(i), deadline)
                        for i, p in enumerate(people)
                    ]
                if signature != exp.history._file_signature(path):
                    stats["changed_history"] += 1
                    continue
                inputs[key] = pair
            if (key, arm) not in sims:
                if time.monotonic() >= deadline:
                    break
                bags = [x[arm] for x in inputs[key]]
                sims[key, arm] = model.distribution(
                    arm, bags, people, event, court(game, op.ts(before)), before
                )
            result, triple = model.project(f, sims[key, arm])
            result = dict(result, evidence=dict(result["evidence"], scope_protocol=model.PROTOCOL))
            row = exp._row("tennis", o, f, game, versions[arm], now, result)
            row["quote_until"] = op.iso(op.ts(o["observed_at"]) + exp.boards.MAX_AGE)
            tail.attach(row, tail.triple(f), "posterior_" + arm, lambda triple=triple: triple)
            rows.append(row)
            stats[arm + ("_skipped" if "missing" in result else "_ready")] += 1
        except TimeoutError:
            break
        except (
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            OverflowError,
            OSError,
            RuntimeError,
            sqlite3.Error,
        ) as exc:
            stats["input_error_" + type(exc).__name__] += 1
    stats["queued"] = len(queue) - len(rows)
    return {**stats, **(op.write(root, rows, clock=clock) if rows else {})}
