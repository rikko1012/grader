"""Bounded, read-only DLTV history for Dota cards. Never reads HLTV tables."""
import os
import re
import json
import unicodedata
from datetime import datetime, timezone


FRESH_SECONDS = 1800      # a snapshot this young is a current read ("ok")


def board(max_age=FRESH_SECONDS):
    """Read the collector's complete snapshot; never retry a blocked provider from Render."""
    import hltv
    import psycopg2
    con = psycopg2.connect(os.environ.get('DOTA_READ_DSN') or hltv.dsn(), connect_timeout=5)
    con.set_session(readonly=True)
    try:
        with con.cursor() as c:
            c.execute('SET statement_timeout=5000')
            c.execute("SELECT value FROM dota.scraper_state WHERE key='prizepicks_board_v1'")
            row = c.fetchone()
        return unpack_board(row[0] if row else None, datetime.now(timezone.utc), max_age)
    finally:
        con.close()


def unpack_board(raw, now, max_age=FRESH_SECONDS):
    if not raw:
        raise ValueError('Dota PrizePicks snapshot unavailable')
    saved = json.loads(raw)
    observed = datetime.fromisoformat(saved['observed_at'].replace('Z','+00:00'))
    age = (now-observed).total_seconds()
    if not 0 <= age <= max_age:
        raise ValueError('Dota PrizePicks snapshot expired')
    return saved['body'], saved['observed_at']


def feed_state(observed, now):
    """"ok" while the snapshot is a current read, then "stale" - the same words as the CS2 PrizePicks feed."""
    age = (now - datetime.fromisoformat(observed.replace('Z', '+00:00'))).total_seconds()
    return 'ok' if age <= FRESH_SECONDS else 'stale'


def scope_numbers(label):
    m = re.search(r'maps?\s*(\d)(?:\s*[-–]\s*(\d))?', label, re.I)
    if not m:
        return None
    lo, hi = int(m[1]), int(m[2] or m[1])
    return list(range(lo, hi + 1)) if 1 <= lo <= hi <= 5 else None


def norm_name(name):
    """One normalisation for both sides of nickname matching (NFKC + casefold + trim).

    SQL lower() and Python casefold() disagree (e.g. 'ß' -> 'ss', Greek final sigma),
    so matching is never split between the database and Python."""
    return unicodedata.normalize('NFKC', name or '').casefold().strip()


def match_players(names, candidates):
    """names: normalised record names; candidates: (player_id, nickname, role[, team_id]) rows."""
    identities = {}
    for row in candidates:
        pid, nickname, role = row[:3]
        key = norm_name(nickname)
        if key in names:
            identities.setdefault(key, []).append((pid, role))
    return identities


# Card history window: the Dota collector keeps a year of every active player's series (one-year
# player backfill, 2026-12-03), so cards show up to a year; the L5/L10/L20 tallies use the newest
# games of it. HISTORY_ROWS bounds one player's rows (about 100 series x 3 maps a year).
HISTORY_WINDOW = '12 months'
HISTORY_ROWS = 600
# SCOUT_DOTA_FORECAST_SHOW off (the default): main's card history read exactly (6 months, 300 rows per player, no team early
# game / lane SELECTs), so the member board, card and line_doc stay byte-identical to main with the flag off.
MAIN_WINDOW = '6 months'
MAIN_ROWS = 300
# Every connection is read-only at the server (default_transaction_read_only) as well as in the driver session; the grader
# never writes schema dota. statement_timeout bounds each SELECT of a board refresh.
RO_OPTIONS = '-c default_transaction_read_only=on -c statement_timeout=5000'


class WriteRefused(RuntimeError):
    pass


_WRITE_WORDS = re.compile(r'\b(INSERT|UPDATE|DELETE|MERGE|TRUNCATE|ALTER|DROP|CREATE|GRANT|REVOKE|COPY|CALL|DO|LOCK|SET)\b', re.I)


def _select(c, sql, params=None):
    """The only way read() runs SQL: SELECT / WITH statements only (a write cannot be issued from this module)."""
    head = sql.lstrip().split(None, 1)[0].upper() if sql.strip() else ''
    if head not in ('SELECT', 'WITH') or _WRITE_WORDS.search(sql):
        raise WriteRefused('dota_history runs SELECT statements only')
    c.execute(sql, params)
    return c.fetchall()


def _select_iter(c, sql, params=None, size=2000):
    """_select, yielding rows in chunks (fetchmany) so a large result is converted as it arrives, never held twice."""
    if not hasattr(c, 'fetchmany'):
        yield from _select(c, sql, params)
        return
    head = sql.lstrip().split(None, 1)[0].upper() if sql.strip() else ''
    if head not in ('SELECT', 'WITH') or _WRITE_WORDS.search(sql):
        raise WriteRefused('dota_history runs SELECT statements only')
    c.execute(sql, params)
    while True:
        chunk = c.fetchmany(size)
        if not chunk:
            return
        yield from chunk


def _history(con, c, sql, params):
    """The history SELECT through a server-side (named, WITH HOLD) cursor read in chunks, so neither libpq nor Python ever
    holds the whole year of every player at once (measured live 2026-12-03, 98 players / 25k rows: peak +32 MB with one client-side result, +26 MB this way).
    Falls back to the plain cursor where named cursors are unavailable."""
    import dota_player_data as pdata
    try:
        named = con.cursor(name='dota_card_history', withhold=True)
    except TypeError:
        return pdata.compact(_select_iter(c, sql, params))
    try:
        named.itersize = 2000
        return pdata.compact(_select_iter(named, sql, params))
    finally:
        named.close()


def _connect_ro(dsn):
    import psycopg2
    con = psycopg2.connect(dsn, connect_timeout=5, options=RO_OPTIONS)
    con.set_session(readonly=True, autocommit=True)   # autocommit: a failed optional SELECT never aborts the next one
    return con


def platform_key(record):
    """(platform, platform's stable player id) of a board record: the Underdog player uuid / PrizePicks new_player id
    (the keys of the grader-owned verified alias store, dota_identity.platform_player_key); None without one."""
    pid = str((record.get('player') or {}).get('id') or '')
    for prefix, platform in (('ud-', 'underdog'), ('pp-', 'prizepicks')):
        if pid.startswith(prefix) and len(pid) > len(prefix):
            return platform, pid[len(prefix):]
    return None


def alias_key(key):
    return '@%s:%s' % key


def alias_store_path():
    from pathlib import Path
    base = os.environ.get('DOTA_FORECAST_DIR')
    if not base:
        from bo3 import DATA_DIR
        base = Path(DATA_DIR) / 'dota' / 'forecast'
    return Path(base) / 'aliases.db'


def aliases_on():
    return os.environ.get('SCOUT_DOTA_FORECAST_SHOW') == '1'


def verified_aliases(keys):
    """{(platform, platform player id): DLTV player id, or None when the latest event is a conflict / revocation} from the
    grader-owned alias store (dota_identity: append-only alias_events, 'proven' by an exact proof chain or 'owner_confirmed'),
    opened READ-ONLY. No store file, or an unreadable one = {} (the exact-nickname behaviour). Keys not in the store are absent."""
    if not keys:
        return {}
    try:
        path = alias_store_path()
        if not path.is_file():
            return {}
        import sqlite3
        con = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=0.2)
        try:
            rows = con.execute("SELECT platform,platform_id,dltv_id,event FROM alias_events WHERE kind='player' ORDER BY id").fetchall()
        finally:
            con.close()
    except Exception:
        return {}
    out = {}
    for platform, pid, dltv, event in rows:
        k = (platform, str(pid))
        if k not in keys:
            continue
        if event in ('conflict', 'revoked'):
            out[k] = None
        elif event in ('proven', 'owner_confirmed') and dltv not in (None, ''):
            try:
                out[k] = int(dltv)
            except ValueError:
                out[k] = None
    return out


def entry_for(record, saved):
    """The shared DLTV entry of a record: a verified stable-id alias first (a conflicted / revoked alias = no entry, never a
    name guess), else the exact unique nickname."""
    if not saved:
        return None
    key = platform_key(record)
    if key is not None and alias_key(key) in saved:
        return saved[alias_key(key)]
    return saved.get(norm_name((record.get('player') or {}).get('name')))


def read(records, at=None):
    """ONE batched, read-only DLTV read for a whole board refresh: a fixed number of SELECTs whatever the number of players
    (capabilities, players, history, team early game, lanes). Returns {normalised name: entry} for names that match exactly one
    DLTV player (collisions and non-exact names stay unmatched, as before), plus {'@platform:id': entry or None} for records
    whose stable platform player id has a verified alias (verified_aliases; read with entry_for). entry['rows'] keeps the original 13-column tuple
    layout (dota_player_data appends its columns after it). Optional tables / columns missing, or an optional SELECT failing,
    leave that block out ('absent' / 'failed') and keep the base history."""
    import hltv
    import dota_player_data as pdata
    dsn = os.environ.get('DOTA_READ_DSN') or hltv.dsn()
    if not dsn or not records:
        return {}
    at = at or datetime.now(timezone.utc)
    con = _connect_ro(dsn)
    out = {}
    try:
        with con.cursor() as c:
            caps = pdata.caps_from(_select(c, pdata.CAPS_SQL))
            names = {norm_name(r['player']['name']) for r in records}
            # Bounded candidate set; the name comparison itself happens in Python.
            candidates = _select(c, pdata.PLAYERS_SQL)
            teams = {row[0]: row[3] for row in candidates if len(row) > 3}     # players.team_id = newest identity
            roles = {row[0]: row[2] for row in candidates}
            identities = match_players(names, candidates)
            unique = {name: (*m[0], teams.get(m[0][0])) for name, m in identities.items() if len(m) == 1}
            # Verified stable-id aliases (grader-owned store) take precedence over the name for their records.
            # Only with SCOUT_DOTA_FORECAST_SHOW=1: with it off the member board matches by exact nickname as before, even when
            # the capture worker (SCOUT_DOTA_FORECAST_JOB) has written the alias store.
            aliases = verified_aliases({k for k in map(platform_key, records) if k is not None}) if aliases_on() else {}
            for k, dltv in aliases.items():
                if dltv is None:
                    out[alias_key(k)] = None                    # conflicted / revoked: unmatched, never by name
                elif dltv in roles:
                    unique[alias_key(k)] = (dltv, roles[dltv], teams.get(dltv))
                else:
                    out[alias_key(k)] = None                    # alias to a player DLTV no longer lists: unmatched
            if not unique:
                return out
            ids = sorted({pid for pid, _, _ in unique.values()})
            show = aliases_on()
            span, cap = (HISTORY_WINDOW, HISTORY_ROWS) if show else (MAIN_WINDOW, MAIN_ROWS)
            window = dict(at=at, window=span)
            by_pid = _history(con, c, pdata.history_sql(caps), dict(window, ids=ids, cap=cap))
            for name, (pid, role, team) in unique.items():
                rows = by_pid.get(pid, [])
                out[name] = {'id': pid, 'role': role, 'rows': rows, 'read_at': at, 'window': span,
                             'cap': cap, 'team_id': team if team is not None else (rows[0][9] if rows else None),
                             'early_status': 'absent', 'lane_status': 'absent'}
            entries = [e for e in out.values() if e]
            if show and caps['early']:
                teams = sorted({e['team_id'] for e in entries if e['team_id'] is not None})
                try:
                    early = pdata.early_by_team(_select(c, pdata.EARLY_SQL, dict(window, teams=teams, cap=pdata.EARLY_ROWS))) if teams else {}
                    for e in entries:
                        e['early'], e['early_status'] = early.get(e['team_id'], []), 'ok'
                except Exception:
                    for e in entries:
                        e['early_status'] = 'failed'
            if show and caps['lanes']:
                try:
                    rows = _select(c, pdata.LANES_SQL, dict(window, ids=ids, per=pdata.LANE_MAPS, cap=pdata.LANE_ROWS + 1))
                    if len(rows) > pdata.LANE_ROWS:
                        for e in entries:
                            e['lane_status'] = 'over_budget'
                    else:
                        lanes, skipped = pdata.lane_results(rows, ids)
                        for e in entries:
                            e['lanes'], e['lane_status'], e['lane_maps_skipped'] = lanes.get(e['id'], []), 'ok', skipped
                except Exception:
                    for e in entries:
                        e['lane_status'] = 'failed'
    finally:
        con.close()
    return out


def attach(record, saved):
    entry = entry_for(record, saved)
    maps = scope_numbers(record['market']['period'])
    stat = record['market']['stat'].casefold()
    columns = (3,5) if 'kills' in stat and 'assists' in stat else ((3,) if 'kills' in stat else (5,) if 'assists' in stat else (4,) if 'deaths' in stat else ())
    if not entry or not maps or not columns:
        return []
    import dota_player_data as pdata
    ref = pdata.reference(record)
    groups = {}
    for row in entry['rows']:
        if row[1] in maps and pdata.available(row, ref):
            groups.setdefault(row[0],{})[row[1]]=row
    games=[]
    for sid, rows in groups.items():
        if set(rows) != set(maps) or any(rows[m][col] is None for m in maps for col in columns):
            continue
        first=rows[maps[0]]
        games.append({'id':str(sid),'date':first[2].isoformat(),'value':sum(rows[m][col] for m in maps for col in columns),
                      'opponent':first[12] if first[9]==first[10] else first[11], 'source':'DLTV',
                      'heroes':[rows[m][6] for m in maps]})
    games=sorted(games,key=lambda x:x['date'],reverse=True)[:20]
    record['player']['role']={1:'Carry',2:'Mid',3:'Offlane',4:'Soft support',5:'Hard support'}.get(entry['role'],'')
    record['player']['source_id']=str(entry['id'])
    from workspace_expansion import _tally
    record['history'].update({f'l{n}':_tally(games,record['offer']['line'],n) for n in (5,10,20)})
    record['history']['avg']=sum(g['value'] for g in games[:10])/len(games[:10]) if games else None
    return games


def card(record, saved):
    """The card's player data block for one offer (dota_player_data.card), from the refresh's shared rows; None when the
    player has no exact DLTV identity. Display only: never an engine input or a grade."""
    entry = entry_for(record, saved)
    if not entry:
        return None
    import dota_player_data as pdata
    return pdata.card(record, entry, scope_numbers(record['market']['period']) or [])
