"""Read-only operational checks; a successful check does not authorize grades.

No provider calls, model execution, migrations or database writes. Database checks
have a time limit and report incomplete work rather than returning a false pass.
Counts describe the hot database only, not archived or full-year coverage.
"""
import argparse
import json
import math
import sqlite3
import time
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from .catalog import NEW_SPORTS
from .identity import instant


def database(path, sport, seconds=3):
    result = {'present': path.is_file(), 'scope': 'hot_store_only', 'problems': []}
    if not result['present']:
        result['problems'].append('missing_history')
        return result
    deadline = time.monotonic() + seconds
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=1)) as con:
            con.execute('PRAGMA query_only=ON')
            con.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
            result['quick_check'] = [r[0] for r in con.execute('PRAGMA quick_check(1)')]
            if result['quick_check'] != ['ok']:
                result['problems'].append('sqlite_integrity')
            counts = con.execute('SELECT COUNT(*), MIN(start), MAX(start), MAX(observed) FROM observations').fetchone()
            result.update(observations=counts[0], earliest_start=counts[1], latest_start=counts[2], latest_observed=counts[3])
            wrong = con.execute('SELECT COUNT(*) FROM observations WHERE sport IS NULL OR sport != ? '
                                'OR player IS NULL OR substr(player,1,?) != ? '
                                'OR event IS NULL OR substr(event,1,?) != ?',
                                (sport, len(sport)+1, sport+':', len(sport)+1, sport+':')).fetchone()[0]
            result['wrong_sport_rows'] = wrong
            if wrong:
                result['problems'].append('cross_sport_identity')
            if not counts[0]:
                result['problems'].append('empty_history')
            # Bounded payload sample catches column/payload joins and broken times.
            sampled = invalid = 0
            for sp, player, event, payload in con.execute(
                    'SELECT sport,player,event,payload FROM observations ORDER BY rowid DESC LIMIT 1000'):
                sampled += 1
                try:
                    row = json.loads(payload)
                    valid = (row['sport'] == sp == sport and row['player_id'] == player and row['event_id'] == event
                             and instant(row['start']) < instant(row['observed_at'])
                             and instant(row['known_at']) >= instant(row['observed_at']))
                    invalid += not valid
                except (ValueError, KeyError, TypeError):
                    invalid += 1
            result.update(payload_rows_sampled=sampled, invalid_sampled_payloads=invalid)
            if invalid:
                result['problems'].append('invalid_sampled_payload')
            result['completed'] = True
    except (OSError, sqlite3.Error) as exc:
        result.update(completed=False, error_type=type(exc).__name__)
        result['problems'].append('database_check_incomplete')
    return result


def quotes(path, sport, platform, now):
    result = {'present': path.is_file(), 'problems': []}
    if not result['present']:
        result['state'] = 'not_captured'
        return result
    try:
        if path.stat().st_size > 16 * 1024 * 1024:
            raise ValueError('oversized')
        doc = json.loads(path.read_text(encoding='utf-8'))
        if doc['sport'] != sport or not isinstance(doc['offers'], list) or len(doc['offers']) > 10000:
            raise ValueError('invalid snapshot')
        age = (now - instant(doc['built_at'])).total_seconds()
        result.update(age_seconds=age, offers=len(doc['offers']), exclusions=doc.get('excluded', {}))
        if not 0 <= age <= 1800:
            result['problems'].append('stale_or_future_snapshot')
        reasons = Counter()
        for row in doc['offers']:
            if not isinstance(row, dict):
                reasons['invalid_offer_row'] += 1
                continue
            if row.get('sport') != sport or row.get('platform') != platform:
                reasons['wrong_sport_or_platform'] += 1
            sides = row.get('sides')
            if not isinstance(sides, (list, dict, tuple)) or not sides or any(s not in ('over', 'under') for s in sides):
                reasons['invalid_offered_sides'] += 1
            line = row.get('line')
            if isinstance(line, bool) or not isinstance(line, (float, int)) or not math.isfinite(line):
                reasons['invalid_line'] += 1
            try:
                if not 0 <= (now - instant(row['observed_at'])).total_seconds() <= 1800:
                    reasons['stale_or_future_quote'] += 1
                if instant(row['start']) <= now:
                    reasons['event_started'] += 1
            except (ValueError, KeyError, TypeError):
                reasons['invalid_quote_time'] += 1
        result['row_problems'] = dict(reasons)
        result['problems'].extend(reasons)
        result['state'] = 'attention' if result['problems'] else 'captured' if doc['offers'] else 'no_current_offers'
    except (OSError, ValueError, KeyError, TypeError):
        result['problems'].append('invalid_snapshot')
        result['state'] = 'attention'
    return result


def inspect(root, sports=NEW_SPORTS, now=None, seconds=3):
    at = instant(now) if now else datetime.now(timezone.utc)
    reports = {}
    for sport in sports:
        if sport not in NEW_SPORTS:
            raise ValueError('unsupported sport')
        directory = Path(root) / sport
        reports[sport] = {
            'history': database(directory/'history.db', sport, seconds),
            'providers': {book: quotes(directory/name, sport, book, at) for book, name in
                          (('prizepicks', 'offers.json'), ('underdog', 'underdog-offers.json'))}}
    return {'checked_at': at.isoformat(), 'sports': reports, 'member_ready': False,
            'limitations': ['No grade authorization or accuracy assessment',
                            'Hot-store counts exclude archives; no full-year coverage claim',
                            'Payload checks sample the latest 1000 observations',
                            'Canonical player/event joins require the private preview check']}


def main():
    from ..config import DATA_DIR
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', type=Path, default=DATA_DIR/'new_sports')
    parser.add_argument('--sport', choices=NEW_SPORTS, action='append')
    args = parser.parse_args()
    report = inspect(args.root, args.sport or NEW_SPORTS)
    print(json.dumps(report, sort_keys=True))
    return int(any(r['history']['problems'] or any(p['problems'] for p in r['providers'].values())
                   for r in report['sports'].values()))


if __name__ == '__main__':
    raise SystemExit(main())
