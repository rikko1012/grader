"""Bounded, read-only DLTV history for Dota cards. Never reads HLTV tables."""
import os
import re
import json
import unicodedata
from datetime import datetime, timezone
from collections.abc import Mapping

from history_point import ud_esports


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
# SCOUT_DOTA_CARD_DATA=0 restores the read exactly as origin/main 0477ddc8 made it: 6 months / 300 rows per player, exact unique
# nickname only (no alias store), no availability filter in attach(), no capability / early-game / lane SELECTs (and workspace_dota
# keeps no per-offer entries). tests/test_dota_cards.py runs main's read+attach on the same fake rows to prove it.
OFF_HISTORY_WINDOW = '6 months'
OFF_HISTORY_ROWS = 300


def card_data_enabled():
    """SCOUT_DOTA_CARD_DATA (default on). '0' = the Dota card, board tallies and history read exactly as before dota-cards-1203."""
    return os.environ.get('SCOUT_DOTA_CARD_DATA', '1').strip() != '0'


# Every connection is read-only at the server (default_transaction_read_only) as well as in the driver session; the grader
# never writes schema dota. statement_timeout bounds each SELECT of a board refresh.
RO_OPTIONS = '-c default_transaction_read_only=on -c statement_timeout=5000'


# Underdog Dota fantasy points - OWNER-CONFIRMED scoring (owner message 2026-12-03, "League of Legends & Dota2": Kill 3, Assist 2,
# Death -1, Creep Score (CS) / Last Hits (LH) 0.02 fantasy points; the same table as Underdog's official esports Pick'em scoring
# page). The ONE place the formula lives: per map FP = 3*kills + 2*assists - 1*deaths + 0.02*last_hits (dota.game_players
# .last_hits; denies do NOT count; no bonuses). Underdog lines only: PrizePicks' Dota fantasy scoring is not confirmed, so its
# fantasy lines keep 'History unavailable for this scoring format' (workspace_dota.history_supported).
class FantasyFormula(Mapping):
    """A versioned fantasy-point scoring table: read-only weights (it compares equal to the plain dict it replaced) plus its
    provenance. A new table or a corrected weight is a new formula_version; an existing version is never edited."""

    def __init__(self, weights, **meta):
        self._w = dict(weights)
        self.meta = dict(meta)

    def __getitem__(self, key):
        return self._w[key]

    def __iter__(self):
        return iter(self._w)

    def __len__(self):
        return len(self._w)

    def __getattr__(self, name):
        try:
            return self.__dict__['meta'][name]
        except KeyError:
            raise AttributeError(name) from None

    def __repr__(self):
        return f"FantasyFormula({self._w!r}, formula_version={self.meta.get('formula_version')!r})"

    def provenance(self):
        return {'weights': dict(self._w), **self.meta}


# formula_version ud-dota-fp-1. Official text (Underdog help centre "Pick'em Scoring - Esports", lastUpdatedDate 2026-02-25,
# https://help.underdogsports.com/en/articles/10905524-pick-em-scoring-esports, fetched 2026-12-03T17:23:00Z, HTTP 200):
# "League of Legends & Dota2 / Kill 3 fantasy points / Assist 2 fantasy points / Death -1 fantasy points / Creep Score (CS)/Last
# Hits (LH) 0.02 fantasy points". Identical to the owner's formula (owner message 2026-12-03). The page lists no denies, no
# bonuses and no rounding rule; it says "Projections are only for the maps listed. In a Maps 1-2 projection, Map 3 does not
# count", "A player must play in all games/maps stated in their projection to be considered active", and a forfeit voids
# every pick on the match. It also says help articles are "general information, not the official Terms". Ties: Underdog's
# "Tied or voided picks" (https://help.underdogsports.com/en/articles/8974260-tied-or-voided-picks, updated 2026-11-25, fetched
# 2026-12-03T18:45Z): "In the event of a tied projection, that projection will be voided" (a tie is void, not a push).
UD_FANTASY = FantasyFormula(
    {'kills': 3, 'assists': 2, 'deaths': -1, 'last_hits': 0.02},
    formula_version='ud-dota-fp-1', platform='underdog', stat='Fantasy Points in Games 1+2',
    source='https://help.underdogsports.com/en/articles/10905524-pick-em-scoring-esports',
    source_title="Pick'em Scoring - Esports (Underdog help centre), section 'League of Legends & Dota2'",
    source_updated='2026-02-25', fetched_at='2026-12-03T17:23:00Z',
    confirmed_by='owner message 2026-12-03 + official help-centre page (same four weights)', confirmed_at='2026-12-03',
    last_hits_column='dota.game_players.last_hits (denies not counted: the page lists none)',
    tie_rule='void (https://help.underdogsports.com/en/articles/8974260-tied-or-voided-picks, updated 2026-11-25)')
_UD_FANTASY_CENTS = {k: int(round(v * 100)) for k, v in UD_FANTASY.items()}     # exact integer hundredths (300, 200, -100, 2)


def ud_fantasy_cents(kills, deaths, assists, last_hits):
    """One map's Underdog fantasy points in integer hundredths; None when any input is NULL (never zero-filled). Sum these over
    the scoped maps and divide by 100 once (fantasy_value), so a total equal to the line compares exactly (a push)."""
    return ud_esports.cents(kills, deaths, assists, last_hits)


def fantasy_value(cents):
    """Integer hundredths -> fantasy points (2 decimals): the float JSON gives for the same decimal (e.g. 6324 -> 63.24)."""
    return None if cents is None else round(cents / 100, 2)


def is_ud_fantasy(record):
    """An Underdog fantasy-point line (the only fantasy lines with a confirmed scoring table, UD_FANTASY)."""
    try:
        return (record['sport'] == 'dota' and record['offer']['platform'] == 'underdog'
                and record['market']['stat'] == ud_esports.DOTA and record['market']['period'] == 'Maps 1-2')
    except (KeyError, TypeError):
        return False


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


def alias_stamp():
    """Cheap signal for the existing background reader. SQLite may commit
    to a WAL without changing the database file. Neither path creates a DB."""
    if not card_data_enabled():
        return None
    path = alias_store_path()
    def stamp(file):
        try:
            stat = file.stat()
            return stat.st_mtime_ns, stat.st_size
        except OSError:
            return None
    wal = stamp(path.with_name(path.name + '-wal'))
    # A read-only open can create or remove an empty WAL. It carries no
    # commits, so its mere presence cannot change the last verified alias.
    return stamp(path), (wal if wal and wal[1] else None)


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
            con.execute('BEGIN')
            # alias_key indexes the exact (platform, kind, platform_id). Keep
            # one snapshot and avoid materialising the entire append-only log.
            rows = []
            for platform, pid in keys:
                row = con.execute("SELECT dltv_id,event FROM alias_events WHERE platform=? AND kind='player' "
                                  "AND platform_id=? ORDER BY id DESC LIMIT 1", (platform, pid)).fetchone()
                if row:
                    rows.append((platform, pid, *row))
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


def verified_fixture_ids(keys):
    """Read both current aliases from one snapshot for each (book, event, player).

    Only stable IDs already proven by the worker are accepted. This lookup is
    optional, read-only and limited to the actual candidate pairs on the board.
    """
    if not keys:
        return {}
    import sqlite3
    from contextlib import closing
    try:
        path = alias_store_path()
        if not path.is_file():
            return {}
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=0.2)) as con:
            con.execute('BEGIN')
            seen = {}
            for book, event, player in keys:
                for kind, value in (('event', event), ('player', player)):
                    lookup = book, kind, value
                    if lookup not in seen:
                        row = con.execute('SELECT dltv_id,event FROM alias_events WHERE platform=? AND kind=? '
                                          'AND platform_id=? ORDER BY id DESC LIMIT 1', lookup).fetchone()
                        seen[lookup] = (str(row[0]) if row and row[0] and row[1] in ('proven', 'owner_confirmed')
                                        else None)
        return {(book, event, player): (series, pid) for book, event, player in keys
                if (series := seen[book, 'event', event]) and (pid := seen[book, 'player', player])}
    except (OSError, sqlite3.Error):
        return {}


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
    on = card_data_enabled()
    span, cap = (HISTORY_WINDOW, HISTORY_ROWS) if on else (OFF_HISTORY_WINDOW, OFF_HISTORY_ROWS)
    con = _connect_ro(dsn)
    out = {}
    try:
        with con.cursor() as c:
            # flag off: no capability SELECT (so no first_seen_at column, no early game, no lanes) - main's two statements' worth
            caps = pdata.caps_from(_select(c, pdata.CAPS_SQL)) if on else pdata.caps_from(())
            names = {norm_name(r['player']['name']) for r in records}
            # Bounded candidate set; the name comparison itself happens in Python.
            candidates = _select(c, pdata.PLAYERS_SQL)
            teams = {row[0]: row[3] for row in candidates if len(row) > 3}     # players.team_id = newest identity
            roles = {row[0]: row[2] for row in candidates}
            identities = match_players(names, candidates)
            unique = {name: (*m[0], teams.get(m[0][0])) for name, m in identities.items() if len(m) == 1}
            # Verified stable-id aliases (grader-owned store) take precedence over the name for their records.
            aliases = verified_aliases({k for k in map(platform_key, records) if k is not None}) if on else {}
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
            window = dict(at=at, window=span)
            by_pid = _history(con, c, pdata.history_sql(caps), dict(window, ids=ids, cap=cap))
            for name, (pid, role, team) in unique.items():
                rows = by_pid.get(pid, [])
                out[name] = {'id': pid, 'role': role, 'rows': rows, 'read_at': at, 'window': span,
                             'cap': cap, 'team_id': team if team is not None else (rows[0][9] if rows else None),
                             'early_status': 'absent', 'lane_status': 'absent'}
            entries = [e for e in out.values() if e]
            if caps['early']:
                teams = sorted({e['team_id'] for e in entries if e['team_id'] is not None})
                try:
                    early = pdata.early_by_team(_select(c, pdata.EARLY_SQL, dict(window, teams=teams, cap=pdata.EARLY_ROWS))) if teams else {}
                    for e in entries:
                        e['early'], e['early_status'] = early.get(e['team_id'], []), 'ok'
                except Exception:
                    for e in entries:
                        e['early_status'] = 'failed'
            if caps['lanes']:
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


def scoped_series(record, saved, entry=None):
    """Complete pre-match series, before the 20-result chart limit."""
    entry = entry or entry_for(record, saved)
    maps = scope_numbers(record['market']['period'])
    stat = record['market']['stat'].casefold()
    columns = (3,5) if 'kills' in stat and 'assists' in stat else ((3,) if 'kills' in stat else (5,) if 'assists' in stat else (4,) if 'deaths' in stat else ())
    on = card_data_enabled()
    fantasy = on and is_ud_fantasy(record)   # Underdog fantasy points: UD_FANTASY over the same maps (never other platforms)
    if not entry or not maps or not (columns or fantasy):
        return None
    import dota_player_data as pdata
    ref = pdata.reference(record) if on else None          # flag off: no availability filter (origin/main)
    groups = pdata.scope_series(pdata.player_rows(entry, ref), maps, pdata.FANTASY_COLUMNS if fantasy else columns)
    games=[]
    for sid, rows in groups.items():
        if fantasy:
            value = pdata.fantasy_total(rows, maps)          # None unless all four inputs are recorded on every scoped map
            if value is None:
                continue
        else:
            value = sum(rows[m][col] for m in maps for col in columns)
        first=rows[maps[0]]
        games.append({'id':str(sid),'date':first[2].isoformat(),'value':value,
                      'opponent':first[12] if first[9]==first[10] else first[11], 'source':'DLTV',
                      'heroes':[rows[m][6] for m in maps]})
    return sorted(games,key=lambda x:x['date'],reverse=True)


def attach(record, saved):
    import workspace_h2h
    entry = entry_for(record, saved)
    series = scoped_series(record, saved, entry) if entry else None
    if series is None:
        return []
    fantasy = card_data_enabled() and is_ud_fantasy(record)
    games = series[:20]
    if series and card_data_enabled() and workspace_h2h.board_enabled():
        line = record['offer']['line']
        opponent = record['player'].get('opponent')
        record['history']['h2h'] = workspace_h2h.board_h2h(series, opponent, line)
        record['history']['season'] = workspace_h2h.board_season(series, line)
    record['player']['role']={1:'Carry',2:'Mid',3:'Offlane',4:'Soft support',5:'Hard support'}.get(entry['role'],'')
    record['player']['source_id']=str(entry['id'])
    from workspace_expansion import _tally
    record['history'].update({f'l{n}':_tally(games,record['offer']['line'],n) for n in (5,10,20)})
    record['history']['avg']=sum(g['value'] for g in games[:10])/len(games[:10]) if games else None
    if fantasy and games:
        record['history']['avg']=round(record['history']['avg'], 2)
    return games


def card(record, saved):
    """The card's player data block for one offer (dota_player_data.card), from the refresh's shared rows; None when the
    player has no exact DLTV identity. Display only: never an engine input or a grade."""
    entry = entry_for(record, saved)
    if not entry:
        return None
    import dota_player_data as pdata
    return pdata.card(record, entry, scope_numbers(record['market']['period']) or [])
