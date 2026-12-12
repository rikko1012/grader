"""Bounded, read-only provider status for ops; a successful worker exit isn't feed success."""
import json
import math
import os
import time
from pathlib import Path

MAX_BYTES = 65536
MEMBER_TTL_S = 300      # = member.QUOTE_MAX_AGE_S (not imported: member pulls in gradecore; pinned by a test)
EMPTY_LIMIT_S = 1200    # PrizePicks empty rows under quotes' 15 min empty backoff (900 s + queue/pacing margin)


def status(root, *, env=None, now=None):
    env = os.environ if env is None else env
    now = time.time() if now is None else now
    from .offers import PP_LEAGUES
    from .underdog import SPORT_IDS
    out = []
    for platform, suffix, sports, flag in (
        ('prizepicks', 'quote-status.json', PP_LEAGUES, 'SCOUT_NEW_SPORTS_PRIZEPICKS'),
        ('underdog', 'underdog-quote-status.json', SPORT_IDS, 'SCOUT_NEW_SPORTS_UNDERDOG'),
    ):
        if env.get(flag, env.get('SCOUT_NEW_SPORTS_HISTORY', '0')) != '1':
            continue
        for sport in sports:
            row = {'platform':platform, 'sport':sport}
            p = Path(root) / sport / suffix
            try:
                with p.open('rb') as f:
                    raw = f.read(MAX_BYTES + 1)
                if len(raw) > MAX_BYTES:
                    raise ValueError('oversized status')
                data = json.loads(raw)
                stamp = data['checked_at']
                if isinstance(stamp, bool) or not isinstance(stamp, (int,float)) or not math.isfinite(stamp):
                    raise ValueError('invalid timestamp')
                age = now - stamp
                if age < -5 or data.get('sport') != sport:
                    raise ValueError('future timestamp or wrong sport')
                row['age_s'] = round(max(0,age))
                # Counts from the provider poll, separately from the last published
                # snapshot. An empty source and a join failure are different problems.
                if data.get('status') == 'captured':
                    for key in ('received', 'offers'):
                        if type(data.get(key)) is int and data[key] >= 0:
                            row[key] = data[key]
                    excluded = data.get('excluded')
                    if isinstance(excluded, dict):
                        row['excluded'] = {k: v for k, v in list(excluded.items())[:32]
                                           if k.isidentifier() and len(k) <= 64 and type(v) is int and v >= 0}
                    row['within_quote_window'] = 0 <= age <= 300
                if data.get('status') == 'retry_scheduled':
                    row.update(state='provider_retry', error=data.get('error'), retry_at=data.get('retry_at'))
                elif data.get('status') != 'captured':
                    row['state'] = 'invalid_status'
                elif data.get('history_error'):
                    row.update(state='history_write_failed', error=data['history_error'])
                else:
                    # Empty source polls are valid results, but still need refresh.
                    empty = data.get('received') == 0
                    limit = 600
                    if empty and platform == 'prizepicks' and env.get('SCOUT_NEW_SPORTS_EMPTY_BACKOFF', '1') != '0':
                        limit = EMPTY_LIMIT_S       # nsx-empty-1212: an off-season league is rechecked every 15 min
                    row.update(state='stale' if age > limit else ('empty' if empty else 'fresh'), limit_s=limit)
                # nsx-held-1212: on a captured row, what the read kept and why the
                # rest was refused (offers.py reasons), and whether the file is
                # already past the member quote TTL (300 s; checked_at is the tick
                # start, so it can flag up to ~30 s early) while 'fresh' here.
                # Report-only: no state or alert depends on these fields.
                for key in ('received', 'offers'):
                    if isinstance(data.get(key), int) and not isinstance(data.get(key), bool):
                        row[key] = data[key]
                if isinstance(data.get('excluded'), dict) and len(data['excluded']) <= 32:
                    row['excluded'] = {str(k): v for k, v in data['excluded'].items()
                                       if isinstance(v, int) and not isinstance(v, bool)}
                if data.get('status') == 'captured':    # checked_at = the capture: the file's own age
                    row['over_member_ttl'] = age > MEMBER_TTL_S
            except FileNotFoundError:
                row['state'] = 'missing'
            except (OSError, ValueError, TypeError, KeyError):
                row['state'] = 'unreadable'
            out.append(row)
    return out


def alerts(rows, uptime_s=0):
    out = []
    for row in rows:
        state = row.get('state')
        if state in ('fresh','empty') or (state == 'missing' and uptime_s <= 1800):
            continue
        out.append({'level':'warn', 'code':'new_sports_capture_unhealthy', 'detail':row})
    return out
