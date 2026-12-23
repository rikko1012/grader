"""DOTA-REL-1 prospective release evaluation (EVAL_PROTOCOL.md, sha256 in dota_policy.PROTOCOL_SHA256).

Frozen pre-match forecasts, scored on the real offered lines they were made for, against stored results. Pure: plain rows
in, a report out. The sport side (dota_release_export.py) turns the grader's journal, the line captures and the stored
DLTV results into rows; this module never reads a database or imports sport code.

Rows (one dict per line of JSONL, by "kind"):
  forecast     forecast_id, cohort, model_version, artifact_id, platform, offer_id, revision, event_id, player_id, stat,
               scope, line, offered_sides, made_at, start_at, series_start_at, series_id, dltv_player_id, identity_tier,
               inputs_ok, inputs_reason, p_over, p_under, p_push, p_void, c1_mean, maps, team {p_over, p_under, p_push}|None
  observation  platform, offer_id, revision, observed_at, start_at, event_id, player_id, stat, scope, line, offered_sides,
               source, variant
  capture      platform, observed_at                         a board capture ran (so an absent line was really absent)
  result       series_id, dltv_player_id, stat, scope, state (observed | void_map_not_played | dnp_or_standin | pending |
               unknown), actual
  refusal      platform, event_id, player_id, stat, scope, reason, at       why the job made no forecast for a prop

Protocol rules implemented here: eligibility (made before the scheduled start and the DLTV series start, inputs pass, the
line it was made for was the listed line at made_at); one leg per distinct prop = (platform, event, player, stat, scope),
the LAST eligible forecast made at least 30 minutes before start; withdrawn when that line is not listed in the final hour;
offered sides only; picked side = policy.grade_offer's choice; scored chance = P(side) / (P(over) + P(under)); pushes and
each void kind kept apart; match key = DLTV series id. Before thresholds 1 and 2 are both met, NO metric is computed:
the report holds counts, days and coverage only. A look is taken once per crossing (look 1 at the first run meeting 1 and 2,
then every 250 more decided legs, at most 4); re-running at the same count never spends a look. The clock is the wall clock (a supplied one is stamped and never
authorises letters); threshold 1 counts days only up to the newest timestamp in the rows.
"""
import hashlib
import json
import math
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import autoswitch, containment, payouts, policy, release, scorecard
from .dota_policy import ARTIFACT_SCHEMA, ELIGIBLE, PROTOCOL, PROTOCOL_SHA256, body_digest

SCHEMA = ARTIFACT_SCHEMA
# Owner 2026-12-22: no 7 days, no 500 legs, no last look. Rows 1 and 2 count and never block; a small sample widens the interval
# (autoswitch.widen) and shrinks a calibration gap instead. A look is written every LOOK_STEP new results, for good.
LOOK_STEP = 50
LEVEL = 0.9875                       # threshold 3: Bonferroni 0.05 / 4 looks, two-sided
SELECT_BEFORE = timedelta(minutes=30)
WITHDRAWN_WINDOW = timedelta(minutes=60)
MAX_BIN_GAP = 0.03
CT3_WINDOW = 300
STAT_CONTAIN_N = containment.STAT_CONTAIN_N
VOID_STATES = ("void_map_not_played", "dnp_or_standin")
STATES = ("observed", *VOID_STATES, "pending", "unknown")
NOT_EVALUABLE, NOT_PASSED, FAILED = "not_evaluable_yet", "not_passed_at_look", "failed"
DEVELOPMENT_NOTE = ("Historical (DEV-1) results are development evidence only and never enter this check. "
                    "'Not evaluable yet' applies to this prospective release check only, not to model testing.")


def ts(value):
    d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if d.tzinfo is None:
        raise ValueError("timestamps must include a timezone")
    return d.astimezone(timezone.utc)


def prop_key(r):
    return (r["platform"], str(r["event_id"]), str(r["player_id"]), r["stat"], r["scope"])


def _sides(r):
    return tuple(s for s in ("over", "under") if s in (r.get("offered_sides") or ()))


def _same_listing(obs, f):
    """The observation lists the forecast's line (and its sides, when the observation states them: a source that cannot
    say which sides were offered is compared on the line only). When both carry an offer revision (the capture journal and
    the worker's forecasts do), the revision must be the one the forecast was made for (EVAL_PROTOCOL section 1)."""
    if float(obs["line"]) != float(f["line"]):
        return False
    if obs.get("revision") and f.get("revision") and str(obs["revision"]) != str(f["revision"]):
        return False
    return obs.get("offered_sides") is None or _sides(obs) == _sides(f)


def decided_chances(p_over, p_under):
    d = p_over + p_under
    return (None, None) if d <= 0 else (p_over / d, p_under / d)


def poisson_at_line(mean, line):
    """C1: Poisson(mean) at the exact line -> (p_over, p_under, p_push)."""
    mu = max(float(mean), 1e-9)
    below = push = 0.0
    for k in range(int(math.floor(line)) + 1):
        p = math.exp(k * math.log(mu) - mu - math.lgamma(k + 1))
        if k < line:
            below += p
        else:
            push += p
    return max(0.0, 1.0 - below - push), below, push


# ------------------------------------------------------------------------------------------------- selection
def _observations(rows):
    by = {}
    for r in rows:
        if r.get("kind") == "observation" and (r.get("variant") or "standard") == "standard":
            by.setdefault(prop_key(r), []).append(r)
    for v in by.values():
        v.sort(key=lambda r: ts(r["observed_at"]))
    return by


def _captures(rows):
    by = {}
    for r in rows:
        if r.get("kind") == "capture":
            by.setdefault(r["platform"], []).append(ts(r["observed_at"]))
    return by


def _ineligible(f, obs):
    """Why a forecast cannot be the scored one, or None."""
    made, start = ts(f["made_at"]), ts(f["start_at"])
    if not made < start:
        return "made_at_not_before_start"
    if not f.get("series_start_at"):
        return "series_start_unknown"
    if not made < ts(f["series_start_at"]):
        return "made_at_not_before_series_start"
    if f.get("inputs_ok") is not True:
        return "inputs_not_verified"
    if f.get("series_id") in (None, "") or f.get("dltv_player_id") in (None, ""):
        return "identity_unmatched"
    if not _sides(f):
        return "no_side_offered"
    listed = [o for o in obs if ts(o["observed_at"]) <= made]
    if not listed:
        return "offer_not_captured_before_forecast"
    if not _same_listing(listed[-1], f):
        return "forecast_line_not_listed_at_made_at"
    return None


def select(rows):
    """-> (legs, exclusions{reason: n}). One leg per distinct prop with an eligible forecast."""
    legs, excl, _ = select_detail(rows)
    return legs, excl


def select_detail(rows):
    """select() plus {prop key: why no leg} for the props that had forecasts but no scorable one."""
    obs, caps = _observations(rows), _captures(rows)
    forecasts = {}
    for r in rows:
        if r.get("kind") == "forecast":
            forecasts.setdefault(prop_key(r), []).append(r)
    legs, excl = [], {}
    why_by_prop = {}
    for key, fs in sorted(forecasts.items()):
        o = obs.get(key, [])
        reasons = {}
        ok = []
        for f in fs:
            why = _ineligible(f, o)
            if why:
                reasons[why] = reasons.get(why, 0) + 1
            else:
                ok.append(f)
        # the latest observed scheduled start of the prop (a reschedule moves it); without an observation, the newest forecast's
        start = ts(o[-1]["start_at"]) if o and o[-1].get("start_at") else ts(max(fs, key=lambda f: ts(f["made_at"]))["start_at"])
        early = [f for f in ok if ts(f["made_at"]) <= start - SELECT_BEFORE]
        if not early:
            why = "no_eligible_forecast_30min_before_start" if ok else (max(reasons, key=reasons.get) if reasons else "none")
            excl[why] = excl.get(why, 0) + 1
            why_by_prop[key] = why
            continue
        sel = max(early, key=lambda f: (ts(f["made_at"]), f["forecast_id"]))
        window = [x for x in o if start - WITHDRAWN_WINDOW <= ts(x["observed_at"]) < start]
        if any(_same_listing(x, sel) for x in window):
            listing = "listed"
        elif window or any(start - WITHDRAWN_WINDOW <= t < start for t in caps.get(sel["platform"], ())):
            listing = "withdrawn"
        else:
            listing = "no_capture_in_final_hour"
        legs.append({**sel, "listing": listing, "snapshots": len(fs)})
    return legs, excl, why_by_prop


def pooled(legs):
    """Cross-platform duplicates: same DLTV player, series, stat, scope AND line -> keep the earlier forecast."""
    best = {}
    for leg in legs:
        k = (str(leg["series_id"]), str(leg["dltv_player_id"]), leg["stat"], leg["scope"], float(leg["line"]))
        if k not in best or (ts(leg["made_at"]), leg["forecast_id"]) < (ts(best[k]["made_at"]), best[k]["forecast_id"]):
            best[k] = leg
    keep = {id(v) for v in best.values()}
    return [leg for leg in legs if id(leg) in keep]


# -------------------------------------------------------------------------------------------------- outcomes
def settle(legs, rows):
    res = {}
    for r in rows:
        if r.get("kind") == "result":
            res[(str(r["series_id"]), str(r["dltv_player_id"]), r["stat"], r["scope"])] = r
    out = []
    for leg in legs:
        po, pu = decided_chances(leg["p_over"], leg["p_under"])
        side = policy.grade_offer(po, pu, _sides(leg), leg["platform"])["chosen_side"] if po is not None else None
        r = res.get((str(leg["series_id"]), str(leg["dltv_player_id"]), leg["stat"], leg["scope"]))
        state = r.get("state") if r else "unknown"
        if state not in STATES:
            state = "unknown"
        detail = state
        actual = r.get("actual") if r else None
        if leg["listing"] != "listed":
            detail = leg["listing"]
        elif state == "observed":
            if not isinstance(actual, (int, float)) or side is None:
                detail = "unknown"
            elif actual == float(leg["line"]):
                detail = "push"
            else:
                hit_over = actual > float(leg["line"])
                detail = "win" if hit_over == (side == "over") else "loss"
        status = {"win": "win", "loss": "loss", "push": "push", "void_map_not_played": "void",
                  "dnp_or_standin": "void", "pending": "pending"}.get(detail)
        p_side = None if side is None else (po if side == "over" else pu)
        c1 = poisson_at_line(leg["c1_mean"], float(leg["line"])) if isinstance(leg.get("c1_mean"), (int, float)) else None
        c1d = decided_chances(c1[0], c1[1]) if c1 else (None, None)
        t = leg.get("team") or None
        td = decided_chances(t["p_over"], t["p_under"]) if t else (None, None)
        out.append({**leg, "side": side, "p": p_side, "status_detail": detail, "status": status, "actual": actual,
                    "state": state, "match_key": str(leg["series_id"]),
                    "break_even": payouts.break_even(leg["platform"]),
                    "p_c1": None if side is None or c1d[0] is None else (c1d[0] if side == "over" else c1d[1]),
                    "p_team": None if side is None or td[0] is None else (td[0] if side == "over" else td[1]),
                    "p_over_decided": po, "line_kind": "whole" if float(leg["line"]).is_integer() else "half"})
    return out


# --------------------------------------------------------------------------------------------------- metrics
def _progress_counts(legs):
    """Counts shown before a look: no win / loss split (it gives the hit rate; EVAL_PROTOCOL section 8: no metric before the
    first look). 'decided' = win + loss."""
    c = _counts(legs)
    return {k: v for k, v in c.items() if k not in ("win", "loss")}


def _counts(legs):
    keys = ("win", "loss", "push", *VOID_STATES, "pending", "unknown", "withdrawn", "no_capture_in_final_hour")
    c = {k: 0 for k in keys}
    for leg in legs:
        c[leg["status_detail"]] = c.get(leg["status_detail"], 0) + 1
    c["decided"] = c["win"] + c["loss"]
    return c


def _ll(p, y):
    p = min(max(p, scorecard.EPS), 1 - scorecard.EPS)
    return -(y * math.log(p) + (1 - y) * math.log(1 - p))


def metrics(legs):
    """Brier / log loss / reliability / hit rate / EV for one group of settled legs (decided only), plus comparators."""
    d = [x for x in legs if x["status"] in ("win", "loss")]
    sc = scorecard.score([{"p": x["p"], "status": x["status"], "match_key": x["match_key"]} for x in legs
                          if x["status"] in scorecard.STATUSES])
    out = {"counts": _counts(legs), "score": sc}
    if not d:
        return out
    ev, lo, hi = scorecard.ev_ci([x for x in d if x.get("break_even")])
    out["ev"] = {"mean": ev, "ci95": None if lo is None else [lo, hi], "break_even": "each leg's platform standard 2-pick"}
    y = [1.0 if x["status"] == "win" else 0.0 for x in d]
    c1 = [(x, yy) for x, yy in zip(d, y) if x["p_c1"] is not None]
    if c1:
        diffs = [_ll(x["p"], yy) - _ll(x["p_c1"], yy) for x, yy in c1]
        m, lo, hi = scorecard.cluster_ci(diffs, [x["match_key"] for x, _ in c1], level=LEVEL)
        out["c1"] = {"n": len(c1), "log_loss": float(sum(_ll(x["p_c1"], yy) for x, yy in c1) / len(c1)),
                     "log_loss_diff_engine_minus_c1": m, "ci9875": None if lo is None else [lo, hi]}
    out["c0"] = {"log_loss": math.log(2.0), "note": "0.5 on the scored side"}
    t = [(x, yy) for x, yy in zip(d, y) if x["p_team"] is not None]
    if t:
        out["team_layer_diagnostic"] = {"n": len(t), "log_loss": float(sum(_ll(x["p_team"], yy) for x, yy in t) / len(t)),
                                        "engine_log_loss_same_legs": float(sum(_ll(x["p"], yy) for x, yy in t) / len(t))}
    return out


def all_lines(legs):
    """Diagnostic: P(over) on every settled leg whose Over was offered (two-sided lines once, Over only)."""
    rows = []
    for x in legs:
        if "over" in _sides(x) and x["state"] == "observed" and x["listing"] == "listed" \
                and isinstance(x["actual"], (int, float)) and x["actual"] != float(x["line"]):
            rows.append({"p": x["p_over_decided"], "status": "win" if x["actual"] > float(x["line"]) else "loss",
                         "match_key": x["match_key"]})
    return scorecard.score(rows)


def void_score(legs):
    rows = [(x["p_void"], 1.0 if x["state"] == "void_map_not_played" else 0.0) for x in legs
            if isinstance(x.get("p_void"), (int, float)) and x["state"] in ("observed", "void_map_not_played")
            and x["listing"] == "listed"]
    if not rows:
        return {"n": 0}
    return {"n": len(rows), "brier": scorecard.brier([p for p, _ in rows], [y for _, y in rows]),
            "voids": int(sum(y for _, y in rows))}


def _group(legs, *keys):
    g = {}
    for x in legs:
        g.setdefault("|".join(str(x.get(k)) for k in keys), []).append(x)
    return g


def thresholds(pool, first_made, now, evidence_until=None):
    """The protocol's six rows. pool = the pooled (deduplicated) settled legs of the cohort, oldest first. Days run from the
    cohort's first forecast to the newest timestamp the rows themselves carry (evidence_until), never past the run's clock:
    a clock alone cannot satisfy threshold 1."""
    until = min(now, evidence_until) if evidence_until else now
    days = max(0.0, (until - first_made).total_seconds() / 86400) if first_made else 0.0
    d = [x for x in pool if x["status"] in ("win", "loss")]
    rows = [{"id": 1, "rule": "days since the cohort's first captured forecast (counted, no minimum)", "value": round(days, 2),
             "pass": first_made is not None},
            {"id": 2, "rule": "settled distinct prospective legs, pooled (counted, no minimum)", "value": len(d),
             "pass": bool(d)}]
    return rows, d


def full_thresholds(rows, d):
    m = metrics(d)
    c1 = m.get("c1") or {}
    ci = c1.get("ci9875")
    full = c1.get("n", 0) == len(d)
    wide = autoswitch.widen(c1.get("log_loss_diff_engine_minus_c1"), ci, len({x["match_key"] for x in d}))
    rows.append({"id": 3, "rule": "log-loss difference engine minus C1: upper bound of the match-clustered 98.75% "
                                  "interval, widened for few matches, below 0, on every decided leg (each needs a frozen C1 chance)",
                 "value": {"ci9875": ci, "legs_with_c1": c1.get("n", 0), "decided_legs": len(d)},
                 "pass": full and bool(wide) and wide[1] < 0})
    bins = (m["score"].get("reliability") or [])
    worst = max((abs(autoswitch.shrink(b["gap"], b["n"])) for b in bins), default=None)
    rows.append({"id": 4, "rule": "every 5-point bin of the picked population within 3 points, each gap counted by its size", "value": worst,
                 "pass": bool(bins) and worst <= MAX_BIN_GAP})
    ct = containment.verdict([{k: x[k] for k in ("p", "status", "match_key", "break_even", "side")} for x in d],
                             min_legs=max(1, min(CT3_WINDOW, len(d))), min_side=0)
    rows.append({"id": 5, "rule": "ct-3 on the last 300 decided legs, or all of them (gap <= 2.5 pts overall and on each side, "
                                  "EV interval above 0)", "value": {k: ct.get(k) for k in
                                                                                       ("verdict", "why", "n", "gap", "ev_ci", "sides")},
                 "pass": ct.get("verdict") == "release"})
    failed = []
    for stat, legs in sorted(_group(d, "stat").items()):
        if len(legs) >= STAT_CONTAIN_N:
            hci = scorecard.score(legs).get("hit_ci")
            if hci and hci[1] < 0.5:
                failed.append(stat)
    rows.append({"id": 6, "rule": f"no stat with >= {STAT_CONTAIN_N} legs has a hit interval wholly below 50%",
                 "value": failed, "pass": not failed})
    return m, ct


def coverage(rows, legs, reasons=None):
    """Distinct offered props seen >= 30 min before start vs props with a selected forecast; exclusion reasons."""
    obs = _observations(rows)
    refusals = {}
    for r in rows:
        if r.get("kind") == "refusal":
            refusals[prop_key(r)] = r.get("reason") or "refused"
    selected = {prop_key(x): x for x in legs}
    seen = {}
    for key, o in obs.items():
        start = ts(o[0]["start_at"])
        if any(ts(x["observed_at"]) <= start - SELECT_BEFORE for x in o):
            seen[key] = o
    out = {"props_seen_30min_before_start": len(seen), "with_selected_forecast": 0, "excluded": {}, "by": {}}
    for key, o in seen.items():
        g = out["by"].setdefault("|".join((key[0], key[3], key[4])), {"seen": 0, "selected": 0})
        g["seen"] += 1
        if key in selected:
            out["with_selected_forecast"] += 1
            g["selected"] += 1
        else:
            why = (refusals.get(key) or (reasons or {}).get(key) or
                   ("unsupported_stat" if key[3] in (None, "fantasy_points") else "no_forecast_saved"))
            out["excluded"][why] = out["excluded"].get(why, 0) + 1
    return out


# ------------------------------------------------------------------------------------------------------ run
def _ledger(path):
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_once(path, doc):
    """A look file is evidence: created once, never replaced."""
    with open(path, "x", encoding="utf-8") as f:
        f.write(json.dumps(doc, indent=1, allow_nan=False, default=str))


def _atomic(path, doc):
    tmp = Path(str(path) + ".tmp")
    tmp.write_text(json.dumps(doc, indent=1, allow_nan=False, default=str), encoding="utf-8")
    os.replace(tmp, path)


def _finalise(doc):
    doc["digest"] = body_digest(doc)
    return doc


def _evidence_until(rows):
    """The newest timestamp the rows carry (forecast made_at, observation / capture observed_at)."""
    out = None
    for r in rows:
        v = r.get("made_at") if r.get("kind") == "forecast" else r.get("observed_at") if r.get("kind") in ("observation", "capture") else None
        if v:
            t = ts(v)
            out = t if out is None or t > out else out
    return out


def evaluate_cohort(rows, cohort, now, looks, now_source="wall_clock"):
    """-> (doc, new_look or None). looks = the ledger's earlier looks for this cohort (oldest first)."""
    legs_all, excl = select([r for r in rows if r.get("kind") != "forecast" or r.get("cohort") == cohort])
    settled = settle(legs_all, rows)
    pool = sorted(pooled(settled), key=lambda x: (ts(x["made_at"]), x["forecast_id"]))
    fs = [r for r in rows if r.get("kind") == "forecast" and r.get("cohort") == cohort]
    first = min((ts(r["made_at"]) for r in fs), default=None)
    model_version = fs[0].get("model_version") if fs else None
    trows, d = thresholds(pool, first, now, _evidence_until(rows))
    progress = {"forecast_snapshots": len(fs), "distinct_props_with_forecast": len({prop_key(r) for r in fs}),
                "selected_legs": len(settled), "pooled_legs": len(pool),
                "status_counts_by_platform": {k: _progress_counts(v) for k, v in sorted(_group(settled, "platform").items())},
                "status_counts_pooled": _progress_counts(pool), "selection_exclusions": excl,
                "first_forecast_at": first.isoformat() if first else None,
                "days_elapsed": trows[0]["value"], "decided_toward_500": trows[1]["value"]}
    doc = {"schema": SCHEMA, "kind": "progress", "protocol": PROTOCOL, "protocol_sha256": PROTOCOL_SHA256,
           "cohort": {"id": cohort, "model_version": model_version}, "generated_at": now.isoformat(), "now_source": now_source,
           "progress": progress, "development_note": DEVELOPMENT_NOTE, "release_allowed": False,
           "note": "Owner tools only: how Dota is doing. Dota letters do not wait for a look (SCOUT_DOTA_GRADES_OWNER_ON)."}
    readiness_hist = {"historical_gate_pass": False, "baseline_stage": "none: Dota has no saved published chances",
                      "candidate": {"reliability": []}}
    unregistered = sum(1 for r in fs if r.get("cohort_registered") is not True)
    if unregistered:
        # EVAL_PROTOCOL section 6: a cohort is one registered model version (engine code + fit settings). Forecasts without
        # one could mix engine revisions, so they never reach a look.
        doc.update(verdict=NOT_EVALUABLE, look=None, thresholds=trows,
                   why=f"{unregistered} forecast(s) carry no registered model version; cohort not evaluable")
        return _finalise(doc), None
    if not (trows[0]["pass"] and trows[1]["pass"]):
        doc.update(verdict=NOT_EVALUABLE, look=None, thresholds=trows,
                   readiness=release.readiness(readiness_hist, {"started_at": progress["first_forecast_at"],
                                                                "unique_forecasts": len(d)}, now.isoformat()))
        return _finalise(doc), None
    last = looks[-1] if looks else None
    due = (not last) or len(d) >= last["decided"] + LOOK_STEP
    if not due:
        doc.update(verdict=last["verdict"], look=last["look"], thresholds=trows,
                   note_look=f"No new look: next look at {last['decided'] + LOOK_STEP} decided legs")
        return _finalise(doc), None
    look = len(looks) + 1
    m, ct = full_thresholds(trows, d)
    passed = all(r["pass"] for r in trows)
    verdict = ELIGIBLE if passed else NOT_PASSED
    groups = {}
    for keys in (("platform",), ("stat",), ("scope",), ("line_kind",), ("platform", "stat", "scope")):
        groups["|".join(keys)] = {k: metrics(v) for k, v in sorted(_group(settled, *keys).items())}
    doc.update(kind="look", verdict=verdict, look=look, thresholds=trows, pooled=m, by=groups, all_lines_diagnostic=all_lines(pool),
               void=void_score(pool),
               readiness=release.readiness(readiness_hist, {"started_at": progress["first_forecast_at"],
                                                            "unique_forecasts": len(d),
                                                            "delta_ci": (m.get("c1") or {}).get("ci9875"),
                                                            "side_balance_pass": ct.get("side_balance_pass")},
                                           now.isoformat()),
               readiness_note="Dota has no saved published chances; C1 stands in as this protocol's comparator.")
    return _finalise(doc), {"look": look, "decided": len(d), "at": now.isoformat(), "verdict": verdict}


def _wall():
    return datetime.now(timezone.utc)


def _is_a1(model_version):
    """A c2 model version ('dota-lane-2+c2-<hash>'): evaluated under amendment A1, never under the pooled DOTA-REL-1 rules."""
    return isinstance(model_version, str) and "+c2-" in model_version


CLOCK_SLACK = timedelta(minutes=1)


def _valid(r):
    """A forecast / observation / capture row whose timestamps parse (with a timezone). Others are left out and counted."""
    try:
        if r.get("kind") == "forecast":
            ts(r["made_at"]), ts(r["start_at"])
            if r.get("series_start_at"):
                ts(r["series_start_at"])
        elif r.get("kind") in ("observation", "capture"):
            ts(r["observed_at"])
            if r.get("kind") == "observation":
                ts(r["start_at"])
        return True
    except (KeyError, TypeError, ValueError):
        return False


def _look_files(out, safe):
    """Look files already on disk for a cohort, digest-checked: {look number: ledger entry}. The ledger is rebuilt from them, so
    a lost or stale looks.json never re-spends a look and never hits an existing file."""
    found = {}
    for path in out.glob(f"dota_release_eval_{safe}_*.json"):
        tail = path.stem[len(f"dota_release_eval_{safe}_"):]
        if not tail.isdigit():
            continue
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            doc = None
        ok = isinstance(doc, dict) and doc.get("digest") == body_digest(doc) and doc.get("look") == int(tail)
        found[int(tail)] = {"look": int(tail), "decided": (doc or {}).get("thresholds", [{}, {}])[1].get("value") if ok else None,
                            "at": (doc or {}).get("generated_at") if ok else None, "verdict": (doc or {}).get("verdict") if ok else "unreadable",
                            "file": path.name, "digest": (doc or {}).get("digest") if ok else None, "rebuilt": True}
    return found


def run(rows, out_dir, now=None):
    """Evaluate every cohort in rows; write progress / look files and latest.json to out_dir. -> summary.

    The clock is the wall clock. A supplied `now` (a re-run of a past day) may not be later than the wall clock, is stamped
    now_source='supplied' into every document and never spends a look: a would-be look is written as a preview file, outside
    the ledger (gradecore.dota_policy would refuse it anyway)."""
    wall = _wall()
    if now:
        now, now_source = ts(now), "supplied"
        if now > wall + CLOCK_SLACK:
            raise ValueError("--now is later than the wall clock")
    else:
        now, now_source = wall, "wall_clock"
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    bad = {}
    for r in rows:
        if not _valid(r):
            bad[r.get("kind") or "row"] = bad.get(r.get("kind") or "row", 0) + 1
    rows = [r for r in rows if _valid(r)]
    ledger_path = out / "looks.json"
    ledger = _ledger(ledger_path)
    cohorts = sorted({r.get("cohort") for r in rows if r.get("kind") == "forecast" and r.get("cohort")})
    obs_legs, _, reasons = select_detail(rows)
    summary = {"schema": SCHEMA + "-summary", "protocol": PROTOCOL, "protocol_sha256": PROTOCOL_SHA256,
               "generated_at": now.isoformat(), "now_source": now_source, "coverage": coverage(rows, obs_legs, reasons),
               "cohorts": {}, "rows_left_out_without_timestamp": bad,
               "development_note": DEVELOPMENT_NOTE, "release_allowed": False}
    if not cohorts:
        summary["verdict"] = NOT_EVALUABLE
        summary["why"] = "no frozen pre-match forecast in the release rows"
    a1_cohorts = {r.get("cohort") for r in rows if r.get("kind") == "forecast" and r.get("cohort") and
                  _is_a1(r.get("model_version"))}
    for c in cohorts:
        if c in a1_cohorts:
            # cohort c2 is registered under amendment A1 (EVAL_AMENDMENT_C2.md): per-cell evaluation, per-platform settlement
            from . import dota_release_a1
            summary["cohorts"][c] = dota_release_a1.run_cohort(rows, c, out, now, now_source)
            continue
        safe = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in c)[:80]
        files = _look_files(out, safe)
        known = {int(x["look"]): x for x in (ledger.get(c) or []) if isinstance(x, dict) and str(x.get("look", "")).isdigit()}
        for n, entry in files.items():
            known.setdefault(n, entry)          # a look file the ledger lost still counts (never re-spent, never overwritten)
        looks = [known[n] for n in sorted(known)]
        if [x["look"] for x in looks] != list(range(1, len(looks) + 1)) or any(
                x.get("verdict") == "unreadable" or not isinstance(x.get("decided"), int) for x in looks):
            summary["cohorts"][c] = {"verdict": NOT_EVALUABLE, "why": "look ledger has gaps or an unreadable look file; owner "
                                     "review needed", "look": None, "looks": looks}
            continue
        doc, look = evaluate_cohort(rows, c, now, looks, now_source)
        if look and now_source != "wall_clock":
            # a supplied clock never spends a look (a terminal verdict would close the cohort with an artifact dota_policy
            # refuses): the would-be look is saved as a preview, outside the ledger
            doc.update(kind="preview", look=None, note_preview="Supplied clock: preview only, no look spent.")
            doc.pop("digest", None)
            _finalise(doc)
            look = None
            path = out / f"dota_release_eval_{safe}_preview.json"
            _atomic(path, doc)
        elif look:
            path = out / f"dota_release_eval_{safe}_{look['look']}.json"
            _write_once(path, doc)
            looks.append({**look, "file": path.name, "digest": doc["digest"]})
            ledger[c] = looks
            _atomic(ledger_path, ledger)
        elif doc.get("kind") != "preview":
            if looks != (ledger.get(c) or []):
                ledger[c] = looks
                _atomic(ledger_path, ledger)
            path = out / f"dota_release_eval_{safe}_progress.json"
            _atomic(path, doc)
        summary["cohorts"][c] = {"verdict": doc["verdict"], "why": doc.get("why"), "look": doc.get("look"), "file": path.name,
                                 "model_version": doc["cohort"]["model_version"], "progress": doc["progress"],
                                 "thresholds": [{k: t[k] for k in ("id", "rule", "value", "pass")} for t in doc["thresholds"]],
                                 "looks": ledger.get(c) or [],
                                 "readiness_reasons": (doc.get("readiness") or {}).get("reasons")}
    _atomic(out / "latest.json", summary)
    return summary
