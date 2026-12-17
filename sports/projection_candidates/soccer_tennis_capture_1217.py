"""Bounded follow-up to native soccer and tennis publication, isolated from serving.

The first eligible two-way offer and native model version form the comparison.
All outcome and correction processing is the existing native referee by forecast
ID. No recommendation writes, estimated prices, re-grading or historical inserts.
"""

from __future__ import annotations

import os
import sqlite3
import time
from collections import Counter
from types import SimpleNamespace

from forecast_feedback import opportunity as op
from forecast_feedback import tail_probability as tail

from .. import opportunity_expansion as exp, store
from .. import tennis_matchup as native
from ..contracts import utc
from . import soccer_roles_1217 as soccer, tennis_balanced_1217 as tennis

REGISTERED = "2026-12-17T13:32:00Z"
SWITCH = {"tennis": "SCOUT_TENNIS_BALANCED_1217", "soccer": "SCOUT_SOCCER_ROLES_1217"}
# Names and exact version hash separate every comparison, including the
# regulation-only arm from the native frozen extra-time assumption.
DESIGN = {
    "tennis": "balanced 120d two-player serve-return law or first-set fallback, court soft weights, BO3",
    "soccer": "starter roles, observed exposures or same-role event counts, six-appearance half-life",
    "basis": "same issued two-sided quote and native version, factual inputs through native issue only",
    "evaluation": "by sport/stat/period/version, event-clustered, paired MAE, no-push Brier and log loss",
    "availability": "retain abstentions, voids and pushes separately, no member promotion",
}
PROTOCOL = op.digest([REGISTERED, DESIGN])


def _version(sport, policy):
    files = [
        __file__, exp.__file__, exp.history.__file__, exp.forecasts.__file__,
        exp.research.__file__, exp.boards.__file__, store.__file__, op.__file__, tail.__file__,
    ]
    if sport == "tennis":
        files.extend([
            tennis.__file__, native.__file__, native.model.__file__, native.COURTS, native.existing.__file__,
            native.expansion_formats.__file__, native.tennis_draw_links.__file__, native.tennis_schedule.__file__,
        ])
        tag = "tennis-balanced-2"
    else:
        files.extend([
            soccer.__file__, soccer.scope.__file__, soccer.pitch.__file__,
            soccer.components.__file__, soccer.soccer_combined.__file__,
        ])
        tag = "soccer-roles-2" if policy == "regulation" else "soccer-roles-et-2"
    return op.version(tag, *files)


def _soccer_binding(o, f, facts, game, now):
    ident = f["identity"]
    pid = ident["player_id"]
    fixture = facts.get("event") or {}
    suffix = str(pid).removeprefix("soccer:player:espn:")
    if (not suffix or suffix == pid or not suffix.isascii() or not suffix.isdigit() or int(suffix) <= 0
            or not soccer.pitch._espn_event(ident["event_id"], ident["competition"])
            or not soccer._inputs(f) or not soccer.verified_scope(f)
            or fixture.get("event_id") != ident["event_id"] or fixture.get("status") != "scheduled"
            or op.ts(fixture["start"]) != op.ts(game["start"]) or op.ts(o["start"]) != op.ts(game["start"])
            or facts.get("scope") != "regulation" or op.ts(facts["checked_at"]) > now
            or not soccer.pitch.opponent(game, pid)):
        return None
    return (pid,)


def _queue(root, sport, offers, doc, now, stats, deadline):
    current = exp._read(root / "current-matches.json", 3_000_000, [])
    keys = [(m["competition"], m["event_id"]) for m in current]
    occurrences = Counter(keys)
    matches = {k: g for k, g in zip(keys, current) if occurrences[k] == 1}
    facts_by_offer = exp.research.saved(sport).get("players", {})
    if sport == "tennis":
        links = native.tennis_draw_links.checked(offers, current, op.iso(now))
        near = exp.history.kickoff_filter(current)
    pending, versions = {}, {}
    # Leave time to evaluate. On a large board a new pass should make
    # progress even if every previously scanned offer is already recorded.
    offset = int(now // 60) * 127 % len(offers) if len(offers) > 500 else 0
    for index in range(len(offers)):
        if time.monotonic() >= deadline:
            stats["scan_deferred"] = len(offers) - index
            break
        o = offers[(offset + index) % len(offers)]
        try:
            if (o.get("promotional") or op.ts(o["observed_at"]) < op.ts(REGISTERED)
                    or not 0 <= now - op.ts(o["observed_at"]) < exp.boards.MAX_AGE
                    or any(o.get(k) and op.ts(o[k]) > now for k in ("source_updated_at", "known_at"))
                    or any(v.get("offered", True) is not True for v in o["sides"].values())):
                continue
            pair = exp._join(sport, o, doc, facts_by_offer, matches, now)
            if not pair:
                continue
            f, facts, game = pair
            if (op.ts(f["made_at"]) < op.ts(REGISTERED) or op.ts(f["made_at"]) > op.ts(doc["at"])
                    or any(game.get(k) and op.ts(game[k]) > now for k in ("observed_at", "known_at"))):
                continue
            if sport == "tennis":
                if f["stat"] not in tennis.MARKETS.get(f["scope"], ()):
                    continue
                people = native._binding(o, f, facts, game, near, links, now)
                policy = "bo3"
            else:
                if f["stat"] not in soccer.MARKETS:
                    continue
                people = _soccer_binding(o, f, facts, game, now)
                policy = soccer.verified_scope(f)
            if not people:
                stats["unverified_fixture_or_scope"] += 1
                continue
            if policy not in versions:
                versions[policy] = _version(sport, policy)
            row = exp._row(sport, o, f, game, versions[policy], now, op.skip("not_computed"))
            pending.setdefault(op.identity(row), (row, o, f, game, people))
        except (AttributeError, KeyError, ValueError, TypeError, OverflowError):
            stats["invalid_publication"] += 1
    seen = op.recorded(root, [v[0] for v in pending.values()])
    stats.update(eligible=len(pending), repeat=len(seen))
    return sorted(
        (v for key, v in pending.items() if key not in seen),
        key=lambda v: (op.ts(v[0]["start"]), v[0]["event"], v[4], v[2]["made_at"]),
    )


def _page(con, kind, pid, cutoff, deadline):
    # ContextSnapshot has no stat. Constraining that null lets SQLite seek
    # (kind, player, stat, known_at) instead of scanning every context record.
    condition = "player_id=? AND stat IS NULL" if kind == "context" else "player_id=?"
    page = store._latest_rows(con, kind, condition, [pid], cutoff, 2000)
    if len(page) >= 2000:
        raise ValueError("incomplete history")
    rows = []
    for r in page:
        if time.monotonic() >= deadline:
            raise TimeoutError
        rows.append(store._rec(r))
    return rows


def _inputs(con, path, sig, sport, game, people, f, now, catalog, deadline, pages):
    before = utc(f["made_at"])
    eid, comp = game["event_id"], game["competition"]

    def event(key, asof=before):
        if time.monotonic() >= deadline:
            raise TimeoutError
        return exp.history._event(con, str(path), sig, key, asof)

    target, latest = event(eid), event(eid, utc(op.iso(now)))
    for row, cutoff in ((target, op.ts(before)), (latest, now)):
        if not row or not row.start_utc or op.ts(row.start_utc) != op.ts(game["start"]):
            return None
        if sport == "tennis":
            if not native._valid_event(row, eid, comp, cutoff, "scheduled"):
                return None
        elif (row.event_id != eid or row.status != "scheduled" or row.league != sport
              or row.start_source != "espn" or not soccer._clock(row, cutoff)
              or {p["id"] for p in game["participants"]} != {row.home_team_id, row.away_team_id}):
            return None
    if sport == "tennis":
        pair = [
            native._inputs(con, path, sig, game, player, before, catalog, bool(i), deadline)
            for i, player in enumerate(people)
        ]
        if time.monotonic() >= deadline:
            raise TimeoutError
        return tennis.distribution(pair, people, eid, native.court(game, op.ts(before)), before)
    pid = people[0]
    page_key = (path, sig, pid, before)
    if page_key not in pages:
        pages.clear()  # retain only the active player, even on a large board
        pages[page_key] = (_page(con, "stat", pid, before, deadline),
                           _page(con, "context", pid, before, deadline))
    records, context = pages[page_key]
    return soccer.sample(f, game, target, catalog, records, context, event)


def observe(root, sport, doc, *, clock=time.time, budget=0.7):
    if (sport not in SWITCH or not doc or doc.get("sport") != sport or not op.on(sport)
            or budget <= 0 or os.getenv(SWITCH[sport], "1") != "1"
            or root.resolve() != exp.boards.root(sport).resolve()):
        return {}
    now, deadline = clock(), time.monotonic() + budget
    if now < op.ts(REGISTERED) or not 0 <= now - op.ts(doc["at"]) <= 300:
        return {}
    status, board = exp.boards.board(SimpleNamespace(query={"sport": sport}))
    if status != 200:
        return {"board_unavailable": 1}
    stats, rows, cache, catalogs, pages = Counter(), [], {}, {}, {}
    stop = deadline - min(0.12, 0.2 * budget)
    queue = _queue(root, sport, board["offers"], doc, now, stats, stop - .4 * budget)
    checked = exp.research._checked_paths(root.parent, exp.history)
    for shell, o, f, game, people in queue:
        if time.monotonic() >= stop or len(rows) >= 80:
            break
        try:
            comp, event = game["competition"], game["event_id"]
            local = root / comp / "canonical.db"
            if not local.is_file():
                stats["history_not_local"] += 1
                continue
            path = checked(comp)
            if path.resolve() != local.resolve():
                raise ValueError("competition store changed")
            sig = exp.history._file_signature(path)
            key = (comp, event, people, f["made_at"], sig, None if sport == "tennis" else f["stat"])
            if key not in cache:
                if comp not in catalogs:
                    catalogs[comp] = exp._read(path.parent / "matches.json", 5_000_000, {})
                with exp.research._research_reader(exp.history, path, sig) as con:
                    data = _inputs(con, path, sig, sport, game, people, f, now, catalogs[comp], stop, pages)
                if sig != exp.history._file_signature(path):
                    stats["changed_history"] += 1
                    continue
                cache[key] = data
            data = cache[key]
            if data is None:
                stats["changed_fixture"] += 1
                continue
            if sport == "tennis":
                result, triple = tennis.project(f, data)
                method = "balanced_" + result["evidence"].get("arm", "unknown")
            else:
                result, triple = soccer.project(f, *data)
                method = "played_role_mixture"
            result = dict(result, evidence=dict(result["evidence"], scope_protocol=PROTOCOL))
            row = exp._row(sport, o, f, game, shell["candidate_version"], now, result)
            row["quote_until"] = op.iso(op.ts(o["observed_at"]) + exp.boards.MAX_AGE)
            tail.attach(row, tail.triple(f), method, lambda triple=triple: triple)
            rows.append(row)
        except TimeoutError:
            break
        except (ValueError, KeyError, TypeError, AttributeError, ArithmeticError, OSError,
                RuntimeError, sqlite3.Error) as exc:
            stats["input_error_" + type(exc).__name__] += 1
    remaining = deadline - time.monotonic()
    if rows and remaining > 0:
        for key, value in op.write(root, rows, budget=min(0.12, remaining), clock=clock).items():
            stats[key] = value
    stats["queued"] = len(queue) - int(stats.get("forecast", 0)) - sum(
        value for key, value in stats.items() if key.startswith("missing:")
    )
    return dict(stats)
