"""fa-1 (Codex decision E, 2026-12-03): confirmed-at provenance for forward forecasts. Display / provenance only - no
grade, chance, stake, forecast record, content hash, forecast_key, settlement or replay reads or changes anything here.

Four times, kept distinct and named
  forecast_at    PREDICTION CREATION TIME - when the immutable forecast record was first made. Meaning unchanged: an
                 unchanged input key keeps its first forecast_at for days (store._put 'unchanged' writes nothing).
  confirmed_at   LAST SUCCESSFUL EVALUATION - the forecast_at (input-read time) of the latest model-forward league pass
                 that re-derived the SAME forecast identity (same input key = same offer revision, input record ids,
                 model / artifact / data / calibration / policy versions and outputs) AND read every upstream source
                 that forecast consumes within the source's bound below. store table forecast_confirmations.
  source as-of   INPUT-SOURCE FRESHNESS, per source: ESPN injury report read time, history-through + this run's
                 refresh state, ESPN schedule (event) read time. Saved with each confirmation (`sources`).
  quote time     OFFER OBSERVED (last_seen_at, the board's q.t). Never part of confirmed_at.

Rules
  - Only an 'unchanged' re-evaluation can confirm. An inserted forecast is new: its forecast_at IS its evaluation.
  - forecast_league only COLLECTS ids in memory (out["fa1"]); fwd.run commits them (one write transaction per league)
    only after EVERY league pass, the model snapshot, the run record, its publish and the fo-1 complete stamp returned
    without an exception - stricter than the fo-1 ok_at stamp, which is written per league. A pass that raised (an
    nba8-1 sub-pass included), a later league, the snapshot or the run-record write / publish raising, a killed
    process (900 s timeout / memory cap) or a contract-error skip commits nothing. Nothing after the commit can fail
    the job (the fa-1 re-write of the run record is best effort).
  - Fail closed: a missing / unparseable / future-dated source time, or one past its bound -> no advance for every
    forecast that consumes that source. Not advancing only keeps an older, TRUE time.
  - Monotonic: confirmed_at only moves later (store.CONFIRM_SQL).
Sources per forecast (by data_version)
  ds-1:<sha>  sm-1 / mi-1 / tw-1 / nba8-1 feature rows: history (both leagues), ESPN injury report (NBA only: the
              teammate-absence share is in every NBA row), schedule (the forecast's event)
  quotes      mc-1 / mkt-<book>: schedule. Its book quotes passed the market age rule (market.quote_prob) IN this pass,
              otherwise its input ids - and so its identity - would differ and it could not be 'unchanged'.
Not a gated source: roster membership (main behaviour, main-session decision 2026-12-03). It is identity only: a roster
  change the store has seen moves team / opponent rows and so the input key (a new forecast, never a confirmation).
  ESPN roster reads are cached 12 h (worker._espn_roster) and a failed fetch quarantines and continues, so an as-of
  gate would mostly measure the cache.
Not read from confirmed_at: ctx-rec-1 ('Injury report since this projection', sports/snapshots.build ev_times and
  web/sports/app.js) stays keyed on forecast_at, as on main: an injury change the model does not read (for example
  a teammate Questionable -> Doubtful) leaves the forecast 'unchanged' and so confirmable, and keying on confirmed_at
  would drop it from that list. confirmed_at is shown only as its own label ('Projected <t>' + 'First made').
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

VERSION = "fa-1"
# ESPN injury report: ingest-<league> reads it every 300 / 600 / 900 s (hot / game day / idle) through
# worker._espn_injuries_raw = cache.fetch(..., 1800 s) - a cache hit is at most 30 min old and there is no
# stale-on-error path (a failed fetch raises and writes nothing, so last_seen_at does not move). The measured age is
# (forecast_at - newest report read) + the cache life. Bound: 15 min cadence + a ~12 min EXCLUSIVE model-forward wait +
# 30 min cache, about 2x.
INJURY_CACHE_H = 0.5
INJURY_MAX_H = 2.5
# ESPN schedule: build_resolver re-reads the scoreboard every ingest cycle (NBA days -1..+2, NFL -1..+7), cache 300 s for
# upcoming days (espn.scoreboard_raw). Measured age = (forecast_at - the event's newest ESPN read) + 5 min.
SCHEDULE_CACHE_H = 300 / 3600
SCHEDULE_MAX_H = 2.0
# history (fwd history.db): this run's refresh must have read its source ("ok"; NFL "fresh" = a successful reload
# within NFL_REFRESH_EVERY_H) - "failed" / "off" / "partial" / "skipped" / absent never pass - and, for NBA, no crawl
# item may have failed IN this run (nba_crawl's `failed`; an item is retried up to 4 times, then never selected again,
# so a permanently bad day cannot hold confirmations forever). `pending` is NOT used: it counts permanently failed
# crawl items too (live 2026-12-02: pending 4, failed 0, state ok). Gap check: the newest FINAL
# store event that started more than HISTORY_LAG_H before forecast_at (refresh_days' 32 h lag + one ESPN day) must be in
# the history (history_through >= its start - HISTORY_TOL_H; nflverse and ESPN start times differ by time zone rules).
HISTORY_OK = {"nba": ("ok",), "nfl": ("ok", "fresh")}
HISTORY_LAG_H = 56.0
HISTORY_TOL_H = 6.0


def _dt(s):
    if not s or not isinstance(s, str):
        return None
    try:
        t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _age_h(at, src, extra_h=0.0):
    """Hours from a source time to the pass's forecast_at (+ the source's cache life). None = missing, unparseable or
    LATER than forecast_at (fail closed)."""
    a, s = _dt(at), _dt(src)
    if a is None or s is None or s > a:
        return None
    return round((a - s).total_seconds() / 3600 + extra_h, 3)


def kind_of(fc):
    dv = str(getattr(fc, "data_version", "") or "")
    if dv.startswith("ds-1:"):
        return "model"
    if dv == "quotes":
        return "market"
    return "other"                                     # unknown inputs: never confirmed (fail closed)


# ---------------------------------------------------------------------------------------- collection (forecast_league)
def start(league, forecast_at):
    return {"rule": VERSION, "league": league, "forecast_at": forecast_at, "ids": [], "events": {},
            "injury_read_at": None, "history_through": None, "history_expected": None}


def event_seen(scon, event_id, forecast_at):
    """Newest ESPN read of the event (the schedule source), known at forecast_at, NEVER later than forecast_at. None when
    there is none. The cap (as availability.seen_at caps the injury read): the light books job runs beside
    model-forward and rebuilds the ESPN resolver, re-putting the unchanged event (store._put duplicate -> only
    last_seen_at moves) while this pass runs, and note() reads lazily. Such a row was known before forecast_at and
    re-seen unchanged after it, so at forecast_at it was current - the read counts as forecast_at, not as a future
    time (which _age_h fails closed). A row last seen before forecast_at keeps its own, older time."""
    try:
        r = scon.execute("SELECT MAX(COALESCE(last_seen_at, observed_at, known_at)) FROM records WHERE kind='event' "
                         "AND source='espn' AND source_key=? AND late=0 AND known_at <= ?",
                         (event_id, forecast_at)).fetchone()
    except Exception:                                  # noqa: BLE001 - an unreadable source never confirms
        return None
    seen = r[0] if r else None
    t, cap = _dt(seen), _dt(forecast_at)
    if t is not None and cap is not None and t > cap:
        return forecast_at
    return seen


def note(fa1, scon, res, fc):
    """One store.put result of this pass. Only 'unchanged' (the same input key re-derived) is collected."""
    if fa1 is None or not isinstance(res, dict) or res.get("status") != "unchanged" or not res.get("record_id"):
        return
    eid = getattr(fc, "event_id", None)
    if eid and eid not in fa1["events"]:
        fa1["events"][eid] = event_seen(scon, eid, fa1["forecast_at"])
    fa1["ids"].append((res["record_id"], eid, kind_of(fc)))


def history_state(hcon, league, events, forecast_at):
    """-> (history_through, expected_through) for the gap check. expected = the newest FINAL store event that started
    at least HISTORY_LAG_H before forecast_at (None when there is none)."""
    through = None
    try:
        r = hcon.execute("SELECT MAX(start_utc) FROM games WHERE league = ? AND status = 'final'", (league,)).fetchone()
        through = r[0] if r else None
    except Exception:                                  # noqa: BLE001
        through = None
    at = _dt(forecast_at)
    exp = None
    if at is not None:
        lim = at - timedelta(hours=HISTORY_LAG_H)
        for e in events:
            t = _dt(getattr(e, "start_utc", None))
            if getattr(e, "status", None) == "final" and t is not None and t <= lim and (exp is None or t > exp[0]):
                exp = (t, e.start_utc)
    return through, (exp[1] if exp else None)


# ------------------------------------------------------------------------------------------------ judgement + commit
def judge(league, fa1, refresh):
    """Per-source freshness of one league pass. -> {"injury_report", "history", "schedule": {event_id: {...}}}; each
    entry has "ok". refresh = this run's refresh result for the league (fwd.refresh_nba / refresh_nfl)."""
    at = fa1["forecast_at"]
    out = {}
    if league == "nba":
        age = _age_h(at, fa1.get("injury_read_at"), INJURY_CACHE_H)
        out["injury_report"] = {"as_of": fa1.get("injury_read_at"), "age_h": age, "max_h": INJURY_MAX_H,
                                "ok": age is not None and age <= INJURY_MAX_H}
    state = (refresh or {}).get("state")
    thr, exp = fa1.get("history_through"), fa1.get("history_expected")
    gap_ok = True
    if exp is not None:
        t, e = _dt(thr), _dt(exp)
        gap_ok = t is not None and e is not None and t >= e - timedelta(hours=HISTORY_TOL_H)
    failed = (refresh or {}).get("failed") or 0
    out["history"] = {"through": thr, "refresh": state, "refresh_failed_items": failed, "expected_through": exp,
                      "ok": state in HISTORY_OK.get(league, ()) and not failed and _dt(thr) is not None and gap_ok}
    sch = {}
    for eid, seen in (fa1.get("events") or {}).items():
        age = _age_h(at, seen, SCHEDULE_CACHE_H)
        sch[eid] = {"as_of": seen, "age_h": age, "ok": age is not None and age <= SCHEDULE_MAX_H}
    out["schedule"] = sch
    return out


def _needs(league, kind):
    if kind == "model":
        return ("history", "schedule") + (("injury_report",) if league == "nba" else ())
    if kind == "market":
        return ("schedule",)
    return None


def plan(league, fa1, refresh):
    """-> (rows to commit, summary). Pure: no store access."""
    j = judge(league, fa1, refresh)
    at = fa1["forecast_at"]
    rows, held, n_ok = [], {}, 0
    for fid, eid, kind in fa1.get("ids") or []:
        need = _needs(league, kind)
        if need is None:
            held["unknown inputs"] = held.get("unknown inputs", 0) + 1
            continue
        bad = [s for s in need if s != "schedule" and not j[s]["ok"]]
        if "schedule" in need and not (j["schedule"].get(eid) or {}).get("ok"):
            bad.append("schedule")
        if bad:
            for s in bad:
                held[s] = held.get(s, 0) + 1
            continue
        src = {"history": j["history"]["through"]} if kind == "model" else {}
        if kind == "model" and league == "nba":
            src["injury_report"] = j["injury_report"]["as_of"]
        src["schedule"] = (j["schedule"].get(eid) or {}).get("as_of")
        rows.append((fid, league, at, VERSION, json.dumps(src, sort_keys=True, separators=(",", ":")),
                     fa1.get("run_started_at")))
        n_ok += 1
    sch = j["schedule"]
    summary = {"rule": VERSION, "confirmed_at": at, "re_evaluated": len(fa1.get("ids") or []), "confirmed": n_ok,
               "not_confirmed": held,
               "sources": {k: v for k, v in j.items() if k != "schedule"},
               "schedule": {"events": len(sch), "fresh": sum(1 for v in sch.values() if v["ok"]),
                            "max_h": SCHEDULE_MAX_H,
                            "oldest_as_of": min((v["as_of"] for v in sch.values() if v["as_of"]), default=None)}}
    return rows, summary


def apply(scon, league, result, fa1, refresh, run_started_at=None):
    """Commit one league pass's confirmations (fwd.run, once every league pass and the model snapshot succeeded).
    result = forecast_league's output, fa1 = its collected ids + source times. Never raises: a failed commit leaves
    every confirmed_at where it was. -> summary for the run record."""
    from .. import store
    if not fa1 or (result or {}).get("error"):
        return {"rule": VERSION, "state": "not run", "confirmed": 0}
    fa1 = dict(fa1, run_started_at=run_started_at)
    try:
        rows, summary = plan(league, fa1, refresh)
        summary["written"] = store.confirm_forecasts(scon, rows) if rows else 0
        summary["state"] = "applied"
        return summary
    except Exception as e:                             # noqa: BLE001 - provenance never fails the forecast job
        return {"rule": VERSION, "state": "failed", "error": f"{type(e).__name__}: {str(e)[:200]}", "confirmed": 0}


# ------------------------------------------------------------------------------------------------------ the snapshot
def view_fields(fc_forecast_at, conf):
    """forecast_view's fa-1 keys: confirmed_at + sources ONLY when a confirmation is later than forecast_at; else {}."""
    if not conf or not conf.get("confirmed_at") or not fc_forecast_at:
        return {}
    c, f = _dt(conf["confirmed_at"]), _dt(fc_forecast_at)
    if c is None or f is None or c <= f:
        return {}
    return {"confirmed_at": conf["confirmed_at"], "confirmed_rule": conf.get("rule") or VERSION,
            "source_as_of": conf.get("sources")}


def age_from(f):
    """The time a forecast's age is measured from (fa-1): confirmed_at when present, else forecast_at."""
    return (f or {}).get("confirmed_at") or (f or {}).get("forecast_at")
