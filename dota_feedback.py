"""Predictions at real Dota lines and final map totals. No payout inference."""
import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone

from forecast_feedback import settled_feedback as fb


def row(doc):
    i, ids = doc['identity'], doc['dltv']
    side = 'over' if doc['p_over'] > doc['p_under'] else 'under'
    if doc['p_over'] == doc['p_under'] or side not in doc['offered_sides']:
        return None
    if not doc['provenance']['all_inputs_before_made_at']:
        return None
    return dict(id=doc['id'], model_version=i['model_version'], sport='dota',
                identity=dict(event_id=ids['series_id'], player_id=ids['player_id']),
                platform=i['platform'], stat=i['stat'], scope=i['scope'], line=i['line'],
                side=side, grade='ungraded', projection=doc['projection'], p_side=doc['side_chance'][side],
                made_at=doc['made_at'], start=doc['start_utc'])


def cycle(root, forecasts, maps, docs, now=None):
    """Only existing worker inputs. Revisit the least recently checked series for corrections."""
    from dota_projection_candidate import observed_result
    if os.getenv('SCOUT_SETTLED_FEEDBACK', '1') == '0':
        return {}
    at = fb._ts(now) if now else datetime.now(timezone.utc).timestamp()
    work = []
    for doc in docs:
        f = row(doc)
        if f:
            work.append((f, None))
    counts = fb.batch(root, work, now=now)
    path = root/'residual-v1.db'
    if not path.exists() or 'error' in counts:
        return counts
    with closing(fb._open(path)) as db, db:
        due = db.execute('SELECT k, ref FROM follow WHERE start<=? ORDER BY checked,k LIMIT 128', (at,)).fetchall()
        if not due:
            return counts
        by_series = {}
        for g in maps:
            if g.get('timing_verified') and fb._ts(g['ended_at']) <= at and fb._ts(g['observed_at']) <= at:
                by_series.setdefault(g['series_id'], []).append(g)
        refs = list({ref for _, ref in due if ref is not None})
        saved_map = {}
        for i in range(0, len(refs), 400):
            chunk = refs[i:i + 400]
            q = 'SELECT id, body FROM forecasts WHERE id IN (%s)' % ','.join('?' * len(chunk))
            for fid, fb_body in forecasts.execute(q, chunk):
                saved_map[fid] = fb_body
        for k, ref in due:
            raw_body = saved_map.get(ref)
            if raw_body:
                doc = json.loads(raw_body)
                f = row(doc)
                sid = doc['dltv']['series_id']
                result = observed_result(dict(doc, source_series_id=sid, source_player_id=doc['dltv']['player_id']),
                                         by_series.get(sid, ()))
                if f and result is not None and fb._key(f)[0] == k:
                    counts['learned'] = counts.get('learned', 0) + fb._result(db, f, f['side'], result['actual'], at)
            db.execute('UPDATE follow SET checked=? WHERE k=?', (at, k))
        counts['checked'] = len(due)
    return counts
