"""Fit shadow trials from committed publications and current reviews, never inside grade writes."""
import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone

from forecast_feedback import settled_feedback as fb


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
    own = not history._EVENTS_ON[0] and os.getenv("SCOUT_FORECAST_READ_CACHE", "1") == "1"
    try:
        if own:
            history._EVENTS_ON[0] = True
        for name, step, opts in jobs:
            try:
                result = step(root, sport, doc, **opts)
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
