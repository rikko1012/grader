"""Private first-half scoring evidence for sealed soccer predictions.

No line, grade, payment or tracked-pick settlement can read this worker's
results. They belong to the pregame comparison journal only. Ordinary forecast
reviews deliberately do not settle this market. A missing stat is not a zero.
"""

from __future__ import annotations
import math
import os
import sqlite3
import time
from collections import Counter
from contextlib import closing

from forecast_feedback import opportunity as op, single_offer
from . import expansion_board as boards, store
from .expansion import COMPETITIONS, isolated_database


def _folders(root):
    if (
        os.getenv("SCOUT_SOCCER_PERIOD_RESULTS", "1") == "0"
        or not op.on("soccer")
        or root.resolve() != boards.root("soccer").resolve()
    ):
        return
    for folder in (root, root / single_offer.STORE):
        if folder != root and not single_offer.enabled():
            continue
        if (folder / op.FILE).is_file():
            yield folder


def _count(value):
    if not op.number(value) or not 0 <= value <= 50 or value != math.floor(value):
        raise ValueError("invalid tally")
    return int(value)


def _digits(value):
    if not isinstance(value, (int, str)) or not str(value).isascii() or not str(value).isdigit():
        raise ValueError("invalid id")
    return str(value)


def _identity(event):
    comp, sport, source, code, eid, contest = event.split(":")
    if comp != code or sport != "soccer" or source != "espn" or COMPETITIONS.get(comp, (None,))[0] != "soccer":
        raise ValueError("unexpected competition")
    _digits(eid)
    _digits(contest)
    return comp, event.split(":", 1)[1], eid


def first_half(summary, match):
    """Accept a complete, reconciled two-half final. Ignore assists and own goals
    in the player's tally while including own goals in the team's score.
    """
    h = summary["header"]
    (game,) = h["competitions"]
    comp, event, eid = _identity(match["competition"] + ":" + match["event_id"])
    status = game["status"]
    if (
        h["league"]["slug"] != comp
        or _digits(h["id"]) != eid
        or _digits(game["id"]) != event.split(":")[-1]
        or match["status"] != "final"
        or status["type"]["completed"] is not True
        or status["type"]["name"] not in {"STATUS_FULL_TIME", "STATUS_FINAL"}
        or status.get("period", 2 if status["type"]["name"] == "STATUS_FULL_TIME" else None) != 2
    ):
        raise ValueError("not a regulation final")
    expected = {}
    for team in game["competitors"]:
        team_id = _digits(team["id"])
        goals = tuple(int(_digits(x["displayValue"])) for x in team["linescores"])
        if team_id in expected or len(goals) != 2 or sum(goals) != int(_digits(team["score"])):
            raise ValueError("incomplete scoring by half")
        expected[team_id] = goals
    if (
        len(expected) != 2
        or len(match["participants"]) != 2
        or {"soccer:team:espn:" + t for t in expected} != {p["id"] for p in match["participants"]}
    ):
        raise ValueError("team mismatch")
    lineups = set()
    team_of = {}
    starters = set()
    totals = {}
    for roster in summary["rosters"]:
        tid = _digits(roster["team"]["id"])
        if tid not in expected or tid in lineups:
            raise ValueError("unmatched lineup")
        lineups.add(tid)
        if sum(r.get("starter") is True for r in roster["roster"]) != 11:
            raise ValueError("incomplete lineup")
        for r in roster["roster"]:
            pid = _digits(r["athlete"]["id"])
            if pid in team_of:
                raise ValueError("duplicate participant")
            team_of[pid] = tid
            if r.get("starter") is True:
                starters.add(pid)
            facts = {}
            for stat in r.get("stats") or []:
                k = stat.get("name")
                if k in ("appearances", "totalGoals", "ownGoals"):
                    if k in facts:
                        raise ValueError("duplicate tally")
                    facts[k] = _count(stat.get("value"))
            if facts.get("appearances") == 1 and "totalGoals" in facts:
                totals[pid] = facts
    if lineups != set(expected):
        raise ValueError("missing team")
    seen = set()
    score, first, all_goals, own = Counter(), Counter(), Counter(), Counter()
    for item in summary["keyEvents"]:
        if item.get("scoringPlay") is not True:
            continue
        key = _digits(item["id"])
        beneficiary = _digits(item["team"]["id"])
        half = item["period"]["number"]
        kind = item["type"]["type"]
        # ESPN 401878738 and 401879204 record headers as 137.
        # 401878733 and 401878734 record volleys as 173.
        # Require both source tokens and still reconcile every team and player.
        if (kind, item["type"].get("id")) in (("goal---header", "137"), ("goal---volley", "173")):
            kind = "goal"
        if (
            key in seen
            or type(half) is not int
            or half not in (1, 2)
            or item.get("shootout") is not False
            or beneficiary not in expected
            or kind not in {"goal", "penalty---scored", "own-goal"}
        ):
            raise ValueError("ambiguous scoring timeline")
        seen.add(key)
        pid = _digits(item["participants"][0]["athlete"]["id"])
        if pid not in totals or (team_of[pid] != beneficiary) != (kind == "own-goal"):
            raise ValueError("unmatched scorer")
        score[beneficiary, half] += 1
        if kind == "own-goal":
            own[pid] += 1
        else:
            all_goals[pid] += 1
            first[pid] += int(half == 1)
    for tid, halves in expected.items():
        if (score[tid, 1], score[tid, 2]) != halves:
            raise ValueError("timeline disagrees with linescore")
    for pid, facts in totals.items():
        if all_goals[pid] != facts["totalGoals"] or (
            ("ownGoals" in facts or own[pid]) and facts.get("ownGoals") != own[pid]
        ):
            raise ValueError("timeline disagrees with individual totals")
    return {"soccer:player:espn:" + pid: first[pid] for pid in starters if pid in totals}


def _read_pair(ref, body, receipt):
    (r,) = op.verified(body, receipt)["forecasts"]
    if (r["sport"], r["stat"], r["period"]) != ("soccer", "goals", "first_half"):
        return None
    if r["ref"] != ref or op.digest(["soccer", r["locator"]]) != ref:
        raise ValueError("outcome key mismatch")
    return r


def on_final(root, summary, match, known, *, clock=time.time):
    """After a validated summary commits, append outcomes, including corrections.
    Use the native event index and never scan an entire season of forecasts.
    """
    # Capture future opponents even where this final has no first-half lines.
    try:
        from . import soccer_team_boxes
        soccer_team_boxes.capture(root, summary, match, known, clock=clock)
    except (ArithmeticError, AttributeError, ImportError, KeyError, OSError, RuntimeError, TypeError, ValueError, sqlite3.Error) as exc:
        # Private inputs must never interrupt independent result collection.
        import logging
        logging.getLogger(__name__).debug("Skipped private team box (%s)", type(exc).__name__)
    if not (root / "forecasts.db").is_file():
        return {}
    folders = list(_folders(root))
    if not folders:
        return {}
    at = op.ts(known)
    if not op.ts(op.REGISTERED) < at <= clock():
        return {}
    comp, eid = match["competition"], match["event_id"]
    with closing(
        sqlite3.connect((root / "forecasts.db").resolve().as_uri() + "?mode=ro", uri=True, timeout=0.05)
    ) as db:
        refs = [
            op.digest(["soccer", rid])
            for (rid,) in db.execute(
                "SELECT id FROM forecasts WHERE competition=? AND event_id=? LIMIT 2049", (comp, eid)
            )
        ]
    if not refs:
        return {}
    if len(refs) > 2048:
        return {"too_many": 1}
    scores = None
    counts = Counter()
    for folder in folders:
        outcomes = {}
        with closing(op.reader(folder)) as con:
            for off in range(0, len(refs), 256):
                chunk = refs[off : off + 256]
                for ref, body, receipt in con.execute(
                    "SELECT ref,body,receipt FROM pairs WHERE sport='soccer' "
                    "AND ref IN (" + ",".join("?" for _ in chunk) + ")",
                    chunk,
                ):
                    r = _read_pair(ref, body, receipt)
                    if not r or r["event"] != comp + ":" + eid:
                        continue
                    if scores is None:
                        scores = first_half(summary, match)
                    if r["player"] in scores:
                        outcomes[ref] = op.resolution("soccer", r["locator"], scores[r["player"]], known)
        result = op.write(folder, outcomes=list(outcomes.values()), clock=clock)
        counts.update({k: v for k, v in result.items() if k not in {"bytes", "cap"} and type(v) is int})
        if result.get("paused"):
            counts["paused"] += 1
    return dict(counts)


def _final_totals(path, event, eid, now):
    """Only current, explicit, final ESPN stats. Never use a rate, a missing
    box value or an absence from the goal timeline as a player result.
    """
    with closing(store.connect(path, read_only=True)) as con:
        con.execute("PRAGMA busy_timeout=60")
        con.execute("BEGIN")

        def facts(kind):
            rows = store._latest_rows(con, kind, "event_id=?", [event], op.iso(now), 1501)
            if len(rows) > 1500:
                raise ValueError("oversized box")
            for v in rows:
                f = store._rec(v)
                if f.league == "soccer" and f.source == "espn" and f.event_id == event and not f.validate():
                    yield f, max(op.ts(f.observed_at), op.ts(f.known_at), op.ts(v["known_at"]))

        starters = {
            r.subject_id: known
            for r, known in facts("context")
            if r.kind == "starter" and r.present == "yes" and r.status == "source_listed"
        }
        return {
            r.participant_id: (starters[r.participant_id], known)
            for r, known in facts("stat")
            if r.participant_id in starters
            and r.source_ref == eid
            and r.scope == "regulation"
            and r.stat == "goals"
            and r.participant_type == "player"
            and r.includes_overtime == "no"
            and r.participation == "played"
            and r.final is True
            and r.unit == "count"
            and op.number(r.value)
            and r.value == 0
        }


def recover(root, sport, _doc, *, clock=time.time, budget=0.65):
    """Period goals are nonnegative. A starter's final zero implies first-half
    zero. A positive full-match tally alone cannot identify the scoring half.
    The native sweep rotates checked refs. Reuse its most recent batch here.
    """
    if sport != "soccer" or budget <= 0:
        return {}
    now, until = clock(), time.monotonic() + budget
    cache = {}
    counts = Counter()
    for folder in _folders(root):
        with closing(op.reader(folder)) as con:
            pending = con.execute(
                """SELECT p.ref,p.body,p.receipt FROM pending q
                JOIN pairs p ON p.ref=q.ref AND q.sport=p.sport
                WHERE q.sport='soccer' AND q.start<=?
                 AND NOT EXISTS(SELECT 1 FROM results r WHERE r.ref=q.ref)
                ORDER BY q.checked DESC,q.start DESC LIMIT 192""",
                (now,),
            ).fetchall()
        outcomes = {}
        for ref, body, receipt in pending:
            if time.monotonic() > until:
                counts["deferred"] += 1
                break
            try:
                r = _read_pair(ref, body, receipt)
                if not r:
                    continue
                comp, event, eid = _identity(r["event"])
                if event not in cache:
                    if len(cache) >= 6:
                        counts["deferred"] += 1
                        continue
                    path = isolated_database(root.parent, comp)
                    if not path.is_file():
                        continue
                    cache[event] = _final_totals(path, event, eid, now)
                fact = cache[event].get(r["player"])
                if not fact or not op.ts(r["start"]) <= fact[1] <= now or fact[0] > now:
                    continue
                outcomes[ref] = op.resolution("soccer", r["locator"], 0.0, op.iso(max(fact)))
            except (KeyError, AttributeError, TypeError, ValueError, OSError, sqlite3.Error):
                counts["unverified"] += 1
        result = op.write(folder, outcomes=list(outcomes.values()), clock=clock)
        counts.update({k: v for k, v in result.items() if k not in {"bytes", "cap"} and type(v) is int})
        if result.get("paused"):
            counts["paused"] += 1
    return dict(counts)
