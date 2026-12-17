"""Bounded Maps 1–2 counter-lane comparison on already sealed native controls."""

from collections import Counter
from contextlib import closing
from pathlib import Path
import time

from . import dota_duration as first, dota_exposure as exposure
from . import esports_trial_1217 as plan, moba_matchup as matchup, opportunity as op
from .moba_exposure import Missing, enabled, require, stamp


def _parent(con, doc, now):
    t = exposure.target(doc)
    i = doc["identity"]
    require(exposure.dota_history.scope_numbers(i["scope"]) == [1, 2], "wrong_period")
    ref = op.digest(["dota", doc["id"]])
    key = dict(sport="dota", event=t.series, player=t.pid, stat=t.stat, period="maps1_2",
               platform=i["platform"], offer=str(i["offer_id"]), revision=str(i["revision"]),
               version=f"{i['model_version']}@{i['artifact_id']}", candidate_version=first.VERSION)
    receipt = con.execute("SELECT body,receipt,sealed FROM pairs WHERE k=? AND ref=?", (op.identity(key), ref)).fetchone()
    require(receipt is not None, "no_verified_control")
    raw, digest, sealed = receipt
    body = op.verified(raw, digest)
    seed, = body["forecasts"]
    start = min(stamp(doc["start_utc"]), stamp(doc["dltv"]["series_start"]), stamp(doc.get("verified_start") or doc["start_utc"]))
    require(all(seed[k] == v for k, v in key.items()) and seed["environment"] == "production"
            and seed["ref"] == ref and seed["locator"] == [doc["id"], t.opponent]
            and seed["line"] == i["line"] and seed["baseline"] == doc["projection"]
            and stamp(seed["quote_at"]) == stamp(doc["provenance"]["offer"]["listed_at"])
            and stamp(seed["start"]) == start and stamp(seed["baseline_at"]) == t.at
            and body["sealed"] == op.iso(sealed) and sealed <= now < op._deadline(seed), "control_changed")
    return t, seed, digest


def _history(maps, docs):
    index = exposure._index(maps, docs)
    # Restrict lineup copies to the teams in this worker pass.
    wanted = {g.gid for games in index.teams.values() for g in games}
    boxes = {}
    for g in maps:
        gid = str(g.get("map_id"))
        if gid not in wanted or g.get("timing_verified") is not True:
            continue
        if gid in boxes:
            raise Missing("duplicate_game_id")
        try:
            boxes[gid] = matchup.lineup("dota", g["players"]), g.get("patch")
        except (Missing, TypeError, KeyError):
            index.issues["unverified_roles"] += 1
    return index, boxes


def observe(folder, maps, docs, *, clock=time.time, budget=.45):
    if not docs or not plan.enabled("dota") or not enabled("dota") or not (Path(folder) / op.FILE).is_file():
        return {}
    stop = time.monotonic() + budget
    work, issues = {}, Counter()
    with closing(op.reader(folder)) as con:
        for j, doc in enumerate(docs):
            if time.monotonic() >= stop:
                issues["budget"] += len(docs) - j
                break
            if sorted(doc.get("offered_sides") or ()) != ["over", "under"]:
                continue
            try:
                t, seed, digest = _parent(con, doc, clock())
                signature = dict(seed, candidate_version=matchup.version("dota"))
                work.setdefault(op.identity(signature), (t, seed, digest, doc, signature))
            except Missing as exc:
                issues[str(exc)] += 1
            except (TypeError, KeyError, ValueError, ArithmeticError):
                issues["invalid_control"] += 1
    seen = op.recorded(folder, [packet[-1] for packet in work.values()])
    fresh = [packet for key, packet in work.items() if key not in seen]
    if not fresh:
        return dict(excluded=dict(issues), recorded=len(seen))
    index, boxes = _history(maps, [p[3] for p in fresh])
    rows = []
    for j, (t, seed, digest, doc, _) in enumerate(fresh):
        if time.monotonic() >= stop:
            issues["budget"] += len(fresh) - j
            break
        try:
            defenders = {str(doc["roles"][str(pid)]): str(pid) for pid, club in doc["lineup"]
                         if str(club) == t.opponent and str(doc["roles"][str(pid)]) in matchup.LANE[t.role]}
            rows.append(matchup.row(seed, doc, lambda: matchup.project(index, t, boxes, defenders=defenders),
                                    dict(verified_control=digest)))
        except Missing as exc:
            issues[str(exc)] += 1
        except (TypeError, KeyError, ValueError, ArithmeticError):
            issues["invalid_input"] += 1
    return dict(op.write(folder, rows, budget=.12, clock=clock), excluded=dict(issues), history_exclusions=dict(index.issues))
