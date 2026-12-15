"""Prospective residual and calibration challenger. Never writes member forecasts.

One frozen observation per model, book, event, player, stat and period. An
alternate line, quote refresh or opposing side cannot multiply a game. Source
receipts remain authoritative. This small derived cache can be rebuilt.
"""
import hashlib
import json
import logging
import math
import os
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone

LOG = logging.getLogger(__name__)
VERSION = 'residual-v1'


def _id(*parts):
    return hashlib.sha256(json.dumps(parts, separators=(',', ':')).encode()).digest()[:20]


def _ts(value):
    dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    if dt.tzinfo is None:
        raise ValueError('missing timezone')
    return dt.timestamp()


def _cohort(f):
    ident = f['identity']
    version = f.get('model_version') or f.get('version')
    cohort = (VERSION, f['sport'], f['platform'], f.get('stat') or f.get('market'),
              f.get('scope') or f.get('period'), version, f.get('artifact_sha256') or version,
              f.get('component_model') or f.get('distribution') or version, f.get('thin_model') or version,
              ident.get('competition') or f['sport'], (f.get('quote') or {}).get('variant') or 'default')
    if not all(cohort) or not ident.get('event_id') or not ident.get('player_id'):
        raise ValueError('missing cohort')
    return cohort


def _key(f):
    ident = f['identity']
    group = _id(*_cohort(f))
    event = _id(f['sport'], ident['event_id'])
    return _id(group.hex(), event.hex(), ident['player_id']), group, event, _id(f.get('id') or f['inputs_hash'])


def _open(path):
    db = sqlite3.connect(path, timeout=0.05)
    try:
        db.execute('PRAGMA max_page_count='+str(64*1024*1024//db.execute('PRAGMA page_size').fetchone()[0]))
        db.execute("""CREATE TABLE IF NOT EXISTS trials(
            k BLOB PRIMARY KEY, cohort BLOB, event BLOB, source BLOB, at REAL, start REAL,
            side TEXT, grade TEXT, line REAL, base REAL, p REAL, candidate REAL, calibrated REAL,
            games INTEGER, actual REAL, known REAL, decided INTEGER) WITHOUT ROWID""")
        db.execute("CREATE TABLE IF NOT EXISTS groups_v1(cohort BLOB PRIMARY KEY, labels TEXT) WITHOUT ROWID")
        db.execute('CREATE INDEX IF NOT EXISTS feedback ON trials(cohort, known DESC) WHERE actual IS NOT NULL')
        db.execute("CREATE TABLE IF NOT EXISTS follow(k BLOB PRIMARY KEY, ref TEXT, start REAL, checked REAL) WITHOUT ROWID")
        db.execute("CREATE INDEX IF NOT EXISTS due ON follow(checked,k)")
        return db
    except Exception:
        db.close()
        raise


def _predict(db, f, side, grade, p, at):
    k, group, event, source = _key(f)
    if db.execute('SELECT 1 FROM trials WHERE k=?', (k,)).fetchone():
        return False
    start = _ts(f.get('start') or f['start_at'])
    made = _ts(f.get('made_at') or f['forecast_at'])
    base, line = float(f['projection']), float(f['line'])
    if not made <= at < start or not 0 <= p <= 1 or side not in ('over', 'under') or not all(map(math.isfinite, (base, line))):
        return False
    db.execute('INSERT OR IGNORE INTO groups_v1 VALUES(?,?)', (group, json.dumps(_cohort(f))))
    # Each match has one vote even if an entire roster played. Shrink the
    # correction toward zero with 30 neutral matches, and a grade-specific
    # probability residual with 50. These are candidate parameters only.
    games = {}
    for e, residual, old_side, old_grade, delta in db.execute("""
            SELECT event, actual-base, side, grade, decided-p FROM trials
            WHERE cohort=? AND actual IS NOT NULL AND known<? AND event<>?
            ORDER BY known DESC,k LIMIT 512""", (group, made, event)):
        errors, gaps = games.setdefault(e, ([], []))
        errors.append(residual)
        if delta is not None and old_side == side and old_grade == grade:
            gaps.append(delta)
    adjustment = sum(sum(a)/len(a) for a, _ in games.values()) / (30+len(games))
    gaps = [sum(b)/len(b) for _, b in games.values() if b]
    candidate = max(0., base + adjustment)
    calibrated = min(1., max(0., p + sum(gaps)/(50+len(gaps))))
    db.execute('INSERT INTO trials VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL,NULL,NULL)',
               (k, group, event, source, at, start, side, grade, line, base, p, candidate, calibrated, len(games)))
    if f['sport'] in ('dota', 'soccer', 'tennis'):
        db.execute('INSERT INTO follow VALUES(?,?,?,0)', (k, f['id'], start))
    return True


def _result(db, f, side, actual, at):
    k, _, _, source = _key(f)
    if actual is not None and not math.isfinite(actual):
        return False
    # A void/retraction removes the training contribution. A push informs
    # the count forecast but never counts as a win or loss.
    return db.execute("""UPDATE trials SET actual=:a, known=:t, decided=CASE
        WHEN :a IS NULL OR :a=line THEN NULL WHEN side='over' THEN :a>line ELSE :a<line END
        WHERE k=:k AND source=:s AND side=:side AND start<=:t AND (known IS NULL OR known<=:t)
        AND actual IS NOT :a""", dict(a=actual, t=at, k=k, s=source, side=side)).rowcount == 1


def batch(root, rows, now=None, budget=.2, policy_fn=None):
    """Run after durable writes. Feedback must never block publication or settlement."""
    if not rows or os.getenv('SCOUT_SETTLED_FEEDBACK', '1') == '0':
        return {}
    end = time.monotonic()+budget
    counts = {'predicted': 0, 'learned': 0}
    try:
        with closing(_open(root/'residual-v1.db')) as db, db:
            # One bounded lookup can still make progress when opening the
            # store used the whole window. Keep the original deadline for
            # every later row. Capture time below is read after opening, so
            # a delayed worker cannot backdate a trial across game start.
            for index, (f, result) in enumerate(rows):
                if not budget > 0 or (index and time.monotonic() >= end):
                    counts['partial'] = True
                    break
                try:
                    at = _ts(now) if now else datetime.now(timezone.utc).timestamp()
                    if result is not None:
                        side = result.get('side') or f.get('side')
                        value = result.get('value') if 'value' in result else result.get('actual')
                        if 'status' in result and result['status'] not in ('win', 'loss', 'push', 'void'):
                            continue
                        if result.get('status') == 'void':
                            value = None
                        counts['learned'] += _result(db, f, side, value, at)
                        continue
                    if 'outcome_probs' in f:
                        probs = f['outcome_probs']
                        offer = f['shadow']['offer']
                        side = 'over' if probs['over'] > probs['under'] else 'under'
                        if side not in offer['sides'] or probs['over'] == probs['under']:
                            continue
                        policy = policy_fn(f['sport'], offer, f, os.environ)
                        grade = (policy or {}).get('letter') or 'ungraded'
                        p = probs[side]/(probs['over']+probs['under'])
                    else:
                        side, grade, p = f['side'], f.get('grade') or 'ungraded', f['p_side']
                    counts['predicted'] += _predict(db, f, side, grade, p, at)
                except (KeyError, TypeError, ValueError, OverflowError):
                    counts['invalid'] = counts.get('invalid', 0)+1
            counts['cache_bytes'] = db.execute('PRAGMA page_count').fetchone()[0] * db.execute('PRAGMA page_size').fetchone()[0]
    except Exception as exc:
        LOG.warning('feedback unavailable: %s', type(exc).__name__)
        return {'error': type(exc).__name__}
    return counts


def comparison(path):
    # Offline only. Paired pregame estimates on the same outcomes. No automatic promotion.
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True, timeout=1)) as db:
        db.row_factory = sqlite3.Row
        for row in db.execute('''SELECT labels, side, grade, count(*) AS props, count(DISTINCT event) AS matches,
                count(decided) AS decisions, avg(decided) AS hit_rate,
                avg(abs(actual-base)) AS original_mae, avg(abs(actual-candidate)) AS candidate_mae,
                avg((decided-p)*(decided-p)) AS original_brier,
                avg((decided-calibrated)*(decided-calibrated)) AS candidate_brier
                FROM trials JOIN groups_v1 USING(cohort) WHERE actual IS NOT NULL AND games>0
                GROUP BY cohort,side,grade'''):
            yield dict(row)
