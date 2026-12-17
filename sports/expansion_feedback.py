"""Fit shadow trials from committed publications and current reviews, never inside grade writes."""
import json
import os
import sqlite3
import time
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone

from forecast_feedback import settled_feedback as fb


def _opportunity_step(step, root, sport, doc, opts):
    """Recover one rolled-back outcome batch within the original worker slot."""
    from . import opportunity_expansion as exp

    deadline = time.monotonic() + opts.get("budget", .8)
    try:
        return step(root, sport, doc, **opts)
    except TimeoutError as exc:
        # Never retry a failed pregame commit, expired offer or unrelated job.
        if (step is not exp.observe or str(exc) != "opportunity settlement budget"
                or os.getenv("SPORTS_REVIEW_RETRY_1216", "1") != "1"
                or time.monotonic() >= deadline):
            raise
        single = opts.get("single", False)
        journal = exp.single_offer.journal(root) if single else root
        # Stock observer aborted the complete transaction. Advance checked only
        # for this prefix, alongside its original results and availability times.
        reviews, checked = exp._reviews(root, sport, time.time(), single=single)
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not checked:
            raise
        prefix = checked[:8]
        outcomes = [row for row in reviews if row[1] in prefix]
        result = exp.op.write(journal, outcomes=outcomes, checked=prefix, budget=min(.25, remaining))
        if result.get("paused"):
            return result
        result.update(retry_checked=len(prefix), deferred_checks=len(checked) - len(prefix))
        # A backlog should not suppress newly offered pregame observations.
        # Recheck freshness with the real clock and enforce the same write guard.
        if time.monotonic() < deadline:
            counts = Counter()
            rows = exp._outputs(root, sport, doc, time.time(), deadline, counts, single=single)
            result.update(counts)
            remaining = deadline - time.monotonic()
            if rows and remaining > 0:
                result.update(exp.op.write(journal, rows, budget=min(.25, remaining)))
        return result


def _paired_roles(root, sport, doc, **options):
    if sport == "soccer" and os.getenv("SCOUT_SOCCER_PRECISION_1217", "1") == "1":
        from .projection_candidates import soccer_precision_capture_1217
        return soccer_precision_capture_1217.observe(root, sport, doc, single=False, **options)
    # Load in the isolated step so even a missing optional dependency cannot
    # suppress any existing trial, results check or publication.
    from .projection_candidates import soccer_tennis_capture_1217
    return soccer_tennis_capture_1217.observe(root, sport, doc, **options)


def _single_roles(root, sport, doc, **options):
    if sport == "soccer" and os.getenv("SCOUT_SOCCER_PRECISION_1217", "1") == "1":
        from .projection_candidates import soccer_precision_capture_1217
        return soccer_precision_capture_1217.observe(root, sport, doc, single=True, **options)
    from .projection_candidates import soccer_tennis_single_1217
    return soccer_tennis_single_1217.observe(root, sport, doc, **options)


def _opportunities(root, sport, doc, stats):
    """Worker process only. Restore the cache and release every reader on error."""
    from . import opportunity_expansion as exp, expansion_history as history
    jobs = [("opportunity", exp.observe, {}), ("one_side", exp.observe, dict(budget=.55, single=True))]
    if sport == "tennis":
        jobs.append(("all_courts", exp.observe_all_courts, {}))
        from . import tennis_matchup
        jobs.append(("tennis_matchup", tennis_matchup.observe, {}))
        if os.getenv("SCOUT_TENNIS_BO3_RECONCILE", "1") == "1":
            from . import tennis_bo3_receipts_1215
            jobs.append(("tennis_bo3_reconciliation", tennis_bo3_receipts_1215.observe, {}))
    elif sport == "soccer":
        from . import soccer_period_results, soccer_combined, soccer_team_trial
        jobs.append(("private_halves", soccer_period_results.recover, {}))
        jobs.append(("paired_counts", soccer_combined.observe, {}))
        jobs.append(("team_pressure", soccer_team_trial.observe, {}))
    if sport in {"soccer", "tennis"}:
        jobs.append(("tennis_balanced" if sport == "tennis" else "soccer_roles", _paired_roles, dict(budget=.7)))
        jobs.append(("single_roles", _single_roles, dict(budget=.6)))
    own = not history._EVENTS_ON[0] and os.getenv("SCOUT_FORECAST_READ_CACHE", "1") == "1"
    try:
        if own:
            history._EVENTS_ON[0] = True
        for name, step, opts in jobs:
            try:
                result = _opportunity_step(step, root, sport, doc, opts)
                if result:
                    stats[name] = result
            except Exception as exc:
                stats[name] = {"error": type(exc).__name__}
    finally:
        if own:
            history._EVENTS_ON[0] = False
            history._EVENTS.clear()
            history.close_research_readers()


def run(root, sport, now=None):
    source = root/'forecasts.db'
    published = root/'forecasts.json'
    if os.getenv('SCOUT_SETTLED_FEEDBACK', '1') == '0' or not source.exists():
        return {}
    at = fb._ts(now) if now else datetime.now(timezone.utc).timestamp()
    stats, doc = {}, {}
    # The first publication for a player and market is frozen. Older or carried
    # publications cannot seed a trial after the match has started.
    if published.exists() and published.stat().st_size <= 4_000_000:
        doc = json.loads(published.read_text(encoding='utf-8'))
        if doc.get('sport') == sport and 0 <= at - fb._ts(doc['at']) <= 300:
            stats = fb.batch(root, [(r, None) for r in doc['forecasts'].values()
                                    if r.get('sport') == sport and not r.get('archived')], now=now)
    if now is None:
        try:
            _opportunities(root, sport, doc, stats)
        except Exception as exc:
            stats["opportunity"] = {"error": type(exc).__name__}
    path = root/'residual-v1.db'
    if not path.exists() or 'error' in stats:
        return stats
    with closing(sqlite3.connect(source.resolve().as_uri()+'?mode=ro', uri=True, timeout=.05)) as src, \
            closing(fb._open(path)) as trials, trials:
        # Bounded fanout by primary key. New finals take priority, while older
        # outcomes keep rotating for delayed corrections and voids.
        due = trials.execute('SELECT k,ref FROM follow WHERE start<=? ORDER BY checked,k LIMIT 256', (at,)).fetchall()
        for k, ref in due:
            saved = src.execute("""SELECT f.payload,r.payload FROM forecasts f JOIN reviews r ON f.id=r.forecast_id
                WHERE f.id=? ORDER BY r.rowid DESC LIMIT 1""", (ref,)).fetchone()
            if saved:
                f, review = map(json.loads, saved)
                if (f.get('sport') == sport and f['id'] == review['forecast_id'] == ref and
                        fb._key(f)[0] == k and fb._ts(review['known_at']) <= at):
                    stats['learned'] = stats.get('learned', 0) + fb._result(trials, f, f['side'], review['actual'], at)
            trials.execute('UPDATE follow SET checked=? WHERE k=?', (at, k))
        stats['checked'] = len(due)
    return stats
