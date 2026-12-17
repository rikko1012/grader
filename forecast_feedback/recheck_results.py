"""Recheck settled shadow NBA/NFL totals with the same stat-part reader as settlement."""
import json
import math
import time
from collections import Counter
from gradecore import stat_revisions as ledger

PAGE = 768
SECONDS = .65


SCHEMA = """
CREATE TABLE IF NOT EXISTS fwd_stat_observations (
    seq INTEGER PRIMARY KEY, sport TEXT NOT NULL, event TEXT NOT NULL, player TEXT NOT NULL,
    stat TEXT NOT NULL, seen TEXT NOT NULL, payload TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS fwd_observation_identity ON fwd_stat_observations
    (sport, event, player, stat, seq);
CREATE TRIGGER IF NOT EXISTS fwd_observation_no_update BEFORE UPDATE ON fwd_stat_observations
    BEGIN SELECT RAISE(ABORT,'result observations are append-only'); END;
CREATE TRIGGER IF NOT EXISTS fwd_observation_no_delete BEFORE DELETE ON fwd_stat_observations
    BEGIN SELECT RAISE(ABORT,'result observations are append-only'); END;
"""


def current(con):
    """Resolve one consistent private export against the observed stat revisions."""
    return ledger.review(con)


def _times(src):
    times = {s["stat"]: ledger.epoch(s["observed_at"]) for s in src if s["record_id"]}
    if not src or len(times) != len(src):
        raise ValueError("missing or duplicate component")
    return times


def _fresh(r, result, now):
    state, value, at, src, reason = result
    if state not in ("played", "void") or not src or not at:
        return
    if state == "played" and (type(value) not in (int, float) or not math.isfinite(value)):
        return
    if state == "void" and (reason != "did_not_play" or value is not None):
        return
    a, b = _times(r["result_sources"]), _times(src)
    if a.keys() != b.keys() or any(a[k] > b[k] for k in a):
        return
    if not max(b.values()) == ledger.epoch(at) <= ledger.epoch(now):
        return
    return dict(status=state, actual=value, available=at, result_observed_at=at,
                result_sources=src, void_reason=reason)


def _window(con, last, ceiling, cap):
    # Freeze the upper edge of each pass. New rows cannot starve old corrections.
    if last >= ceiling:
        last = 0
        ceiling = con.execute("SELECT coalesce(max(rowid),0) FROM fwd_results").fetchone()[0]
    return ceiling, con.execute(
        """SELECT rowid,cohort,result_json,settled_at FROM fwd_results
           WHERE rowid>? AND rowid<=? ORDER BY rowid LIMIT ?""",
        (last, ceiling, cap)).fetchall()


def check(scon, con, source, clock, *, cohorts, budget=SECONDS, cap=PAGE):
    """Keep the native clock. No member receipts or predictions are ever changed."""
    out = Counter()
    if budget <= 0 or cap <= 0:
        return dict(out)
    stop = time.monotonic() + min(budget, SECONDS)
    state = dict(con.execute("SELECT k,v FROM fwd_cursor WHERE k IN ('stats_last','stats_end')"))
    last = state.get("stats_last", 0)
    end, rows = _window(con, last, state.get("stats_end", 0), min(cap, PAGE))
    if not rows:
        if last:
            con.execute("UPDATE fwd_cursor SET v=0 WHERE k IN ('stats_last','stats_end')")
        return dict(out)
    apply = current(con)
    seen = set()
    cached = {}
    changes = []
    for idx, cohort, doc, received in rows:
        if time.monotonic() >= stop:
            out["budget"] += 1
            break
        try:
            r = json.loads(doc)
            if (cohort not in cohorts or cohorts[cohort] != r.get("sport")
                    or r.get("timing_unresolved") is not False or not r.get("result_sources")
                    or r.get("status") not in ("played", "void")):
                continue
            k = ledger.identity(r)
            if k in seen:
                continue
            previous, prior_time = apply(r, received)
            if k not in cached:
                cached[k] = source(scon, *k), clock()  # sample AFTER the stat read
                out["checked"] += 1
            result, now = cached[k]
            if ledger.epoch(now) < ledger.epoch(prior_time):
                continue
            new = _fresh(previous, result, now)
            if not new:
                continue
            # Multiple offers may have settled at different times. If the first
            # already has current data, allow an older sibling to detect a revision.
            if new["result_sources"] == previous["result_sources"]:
                continue
            # A newer seal can carry this source before an older one was repaired.
            stored = con.execute(
                "SELECT payload FROM fwd_stat_observations WHERE sport=? AND event=? AND player=? "
                "AND stat=? ORDER BY seq DESC LIMIT 1", k).fetchone()
            if stored:
                prior = json.loads(stored[0])
                if prior == new or not _fresh(prior, result, now):
                    continue
            seen.add(k)
            changes.append((*k, now, json.dumps(new, sort_keys=True, separators=(",", ":"), allow_nan=False)))
        except (ValueError, TypeError, OverflowError, KeyError, IndexError):
            out["invalid"] += 1
        finally:
            last = idx
            out["examined"] += 1
    if not out["examined"]:
        return dict(out)
    con.executemany("INSERT INTO fwd_stat_observations(sport,event,player,stat,seen,payload)"
                    " VALUES (?,?,?,?,?,?)", changes)
    con.executemany("INSERT INTO fwd_cursor VALUES (?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                    (("stats_last", last), ("stats_end", end)))
    out["corrections"] = len(changes)
    return dict(out)
