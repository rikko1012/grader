"""Prospective PG-05C count simulation on immutable, currently offered lines.

Offline only. PG-04F has its own stricter gate on the original control issue
time. A refreshed quote does not create a new forecast for either test.
"""
from collections import Counter
import time

from scripts import grading_tennis as gt
from sports import expansion_forecasts as fc, expansion_research as research
from sports import pregame_calibration as evidence


def _issue(o, board, at, control_after):
    f = board["forecasts"].get(fc.offer_key(o))
    fact = board["research"].get(research.key(o))
    z = evidence.blank(o, f, at)
    published = evidence.epoch(board["forecasts_at"])
    z.update(policy="pg05c-1", published=evidence.utc(published), calibration=None,
             capture_build=None, control_after_pg04f_open=False)
    reason = evidence.paired_input(o, f, z, at, published, fact, control_after)
    if reason:
        return dict(z, reason=reason)
    checked = evidence.epoch(fact.get("checked_at"))
    if not 0 <= at - checked <= 600:
        return dict(z, reason="research_stale")
    mass = z["p_over"] + z["p_under"]
    return dict(z, reason=None, fact_checked=fact["checked_at"], control=z["p_over"]/mass,
                control_after_pg04f_open=evidence.epoch(f["made_at"]) >= evidence.OPEN)


def _offer(z):
    return dict(sport=z["sport"], player_id=z["player"], event_id=z["event"],
                line=z["line"], scope=z["scope"], stat=z["stat"], start=z["start"],
                platform=z["platform"], made_at=z["made_at"], identity_ok=True,
                offer_key=z["offer_id"], offer_revision=z["revision"])


def issue(board, schedule, models, courts, *, scheduled_at, rules_known_at,
          registered_at, fit_completed_at, clock=time.time):
    """Use the clock now, again after simulation and again before persistence."""
    schedule = list(schedule)
    seen = Counter(m["event_id"] for m in schedule)
    by = {m["event_id"]:m for m in schedule if seen[m["event_id"]] == 1}
    rows = []
    events = {}
    rejected = {}
    now = clock()
    floor = evidence.epoch(registered_at)
    if (floor < evidence.epoch("2026-12-13T14:49:21Z") or not max(floor, evidence.epoch(rules_known_at), evidence.epoch(fit_completed_at)) <= now
            or not 0 <= now - evidence.epoch(scheduled_at) <= 1800):
        raise ValueError("missing registration, court rules, fit or live schedule")
    for o in board["offers"]:
        if o.get("sport") != "tennis":
            raise ValueError("mixed board")
        try:
            z = _issue(o, board, now, floor)
        except (KeyError, ValueError, TypeError, OverflowError):
            z = dict(sport="tennis", platform=o.get("platform"), offer_id=o.get("offer_id"),
                     revision=o.get("revision"), reason="offer_invalid", eligible_for_release=False)
        rows.append(z)
        if z["reason"]:
            continue
        key = z["event"]
        m = by.get(key)
        if not m or m.get("competition") != z["competition"]:
            z["reason"] = "missing_or_ambiguous_schedule"
            continue
        if key in rejected:
            z["reason"] = rejected[key]
            continue
        if key not in events:
            try:
                events[key] = gt.paths(m, models, courts, scheduled_at=scheduled_at,
                                       forecast_at=evidence.utc(now), rules_known_at=rules_known_at,
                                       rule_version=gt.RULES)
            except ValueError as e:
                rejected[key] = z["reason"] = str(e)
                continue
        try:
            candidate = gt.forecast(*events[key], _offer(z))
            p = candidate["p_over_if_decided"]
            if not evidence.numeric(p) or not 0 <= p <= 1:
                raise ValueError("no decided mass")
        except ValueError as e:
            z["reason"] = str(e)
            continue
        choice = evidence.direction(p)
        z.update(simulation=candidate, candidate=p, neutral_side=choice,
                 side_offered=z["offered"][choice], eligible_for_release=False)
    done = clock()
    if not now <= done < evidence.END:
        raise ValueError("clock regression or expired trial")
    for r in rows:
        r["simulation_completed_at"] = evidence.utc(done)
        if r["reason"]:
            continue
        if (evidence.epoch(r["start"]) - done < 1800 or
                done - evidence.epoch(r["observed_at"]) > 300 or
                done - evidence.epoch(r["published"]) > 600 or
                done - evidence.epoch(r["fact_checked"]) > 600 or
                done - evidence.epoch(scheduled_at) > 1800):
            r.update(reason="late_before_save", candidate=None, simulation=None)
    return dict(schema="pg05c-1", registered_at=registered_at, started_at=evidence.utc(now),
                completed_at=evidence.utc(done), scheduled_at=scheduled_at, rules_known_at=rules_known_at,
                control_board=evidence.digest(board), fit_completed_at=fit_completed_at, rows=rows,
                eligible_for_release=False)
