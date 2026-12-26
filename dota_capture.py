"""dota_capture.py - grader-owned, append-only capture of every Dota PrizePicks and Underdog line revision (DOTA-REL-1 s1).

Runs only inside the Dota forecast worker process (dota_forecast_worker, SCOUT_DOTA_FORECAST_JOB=1), never on a member request
and never in the web process. Sources are the boards the grader already reads:
- PrizePicks: the board the web process's own partner-API reader saves (dota_pp_direct.load_saved); this module never calls
  dota_pp_direct.board(), so it never starts a second PrizePicks reader or writes the reader's line history.
- Underdog: one paced read of the same public feed dota_underdog reads (dota_underdog._fetch), parsed by dota_underdog.parse.
Both are turned into the member board's own records (workspace_dota.normalize / ud_normalize), so a captured revision is the
revision the board shows. Nothing here changes those functions.

Journal (SQLite, DATA_DIR/dota/forecast/lines.db, append-only: triggers abort every UPDATE and DELETE):
- offer_states: one row per distinct offer state (platform, platform offer id, board revision, line, offered sides with payout,
  start, player, event, stat, scope, platform ids). Row id = digest of the state; the first observation is kept.
- reads: one row per source observation (platform, observed_at, state ok/failed/suspect, number listed, digest of the listed
  state ids, and the full listed set only when it changed since the previous read). A failed read is an outage, never a
  withdrawal; an Underdog read with no Dota lines right after one that listed some is 'suspect' (not a withdrawal) until a
  second empty read confirms it (read_state). PrizePicks' empty board is real (dota_pp_direct: Codex 2026-12-03 decision 3).
The collector schema `dota` is never written; this module opens no Postgres connection except through ro_connect().
"""
import hashlib
import json
import os
import re
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

FLAG = 'SCOUT_DOTA_FORECAST_JOB'
RO_OPTIONS = '-c default_transaction_read_only=on -c statement_timeout=60000'
LINES_SOFT_BUDGET = 1024 * 1024 * 1024      # past this the owner status flags it (status_doc 'budget'); capture never stops


def enabled():
    """SCOUT_DOTA_FORECAST_JOB=1 turns on capture + forecasting (default off: nothing is started)."""
    return os.environ.get(FLAG) == '1'


def journal_dir():
    from bo3 import DATA_DIR
    return Path(os.environ.get('DOTA_FORECAST_DIR') or (Path(DATA_DIR) / 'dota' / 'forecast'))


def ro_connect():
    """The only Postgres connection of the capture / forecast path: a read-only session forced by the server options
    (default_transaction_read_only=on, statement_timeout 60 s) and by psycopg2's readonly session."""
    import hltv
    import psycopg2
    dsn = os.environ.get('DOTA_READ_DSN') or hltv.dsn()
    if not dsn:
        raise ValueError('no Dota read DSN')
    con = psycopg2.connect(dsn, connect_timeout=5, options=RO_OPTIONS)
    con.set_session(readonly=True)
    return con


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), default=str).encode()).hexdigest()


def safe_error(exc):
    """Exception type + a short message with URLs / DSNs / keys / quoted names (driver messages quote the host, user and
    database) / IP addresses / host names removed (status files never carry secrets or infrastructure names)."""
    msg = re.sub(r'\b\w+://\S+', '<url>', str(exc))
    msg = re.sub(r'(?i)(password|passwd|token|key|secret|dsn)\s*[=:]\s*\S+', r'\1=<redacted>', msg)
    msg = re.sub(r'(?i)\b(host|hostaddr|user|dbname|port)\s*=\s*\S+', r'\1=<redacted>', msg)
    msg = re.sub(r'(?i)\b(at|user|database|host|role|for)\s+("[^"]*"' + r"|'[^']*')", r'\1 "<redacted>"', msg)
    msg = re.sub(r'\b\d{1,3}(?:\.\d{1,3}){3}\b|\b[0-9a-fA-F]{0,4}(?::[0-9a-fA-F]{0,4}){2,7}\b', '<ip>', msg)
    msg = re.sub(r'\b[\w-]+(?:\.[\w-]+)+\.(?:com|net|org|io|internal|cloud|app|dev|local)\b', '<host>', msg)
    return f'{type(exc).__name__}: {msg[:160]}'


# ------------------------------------------------------------------------------------------------------------ journal

APPEND_ONLY = '''
CREATE TRIGGER IF NOT EXISTS {t}_no_update BEFORE UPDATE ON {t} BEGIN SELECT RAISE(ABORT, 'append-only'); END;
CREATE TRIGGER IF NOT EXISTS {t}_no_delete BEFORE DELETE ON {t} BEGIN SELECT RAISE(ABORT, 'append-only'); END;
'''


def connect(name, schema):
    d = journal_dir()
    d.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(d / name), timeout=10)
    con.execute('PRAGMA journal_mode=WAL')
    con.execute('PRAGMA busy_timeout=10000')
    con.executescript(schema)
    return con


LINES_SCHEMA = '''
CREATE TABLE IF NOT EXISTS offer_states(id TEXT PRIMARY KEY, platform TEXT NOT NULL, offer_id TEXT NOT NULL,
    revision TEXT NOT NULL, event_id TEXT NOT NULL, player_id TEXT NOT NULL, stat TEXT NOT NULL, scope TEXT NOT NULL,
    line REAL NOT NULL, start_utc TEXT NOT NULL, first_seen_at TEXT NOT NULL, captured_at TEXT NOT NULL, body TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS offer_states_offer ON offer_states(platform, offer_id);
CREATE INDEX IF NOT EXISTS offer_states_start ON offer_states(start_utc);
CREATE TABLE IF NOT EXISTS reads(id INTEGER PRIMARY KEY AUTOINCREMENT, platform TEXT NOT NULL, observed_at TEXT NOT NULL,
    captured_at TEXT NOT NULL, state TEXT NOT NULL, n INTEGER NOT NULL, set_digest TEXT, listed TEXT, error TEXT);
CREATE INDEX IF NOT EXISTS reads_platform ON reads(platform, id);
''' + APPEND_ONLY.format(t='offer_states') + APPEND_ONLY.format(t='reads')

# Ordinary reads, including upgrades of old journals, retain the original schema.
# Create this extension only on a C2 observation with an unsupported scoring rule.
_GRADING_SCHEMA = '''
CREATE TABLE IF NOT EXISTS grading_only(id TEXT PRIMARY KEY, platform TEXT NOT NULL, offer_id TEXT NOT NULL,
    observed_at TEXT NOT NULL, graded_by TEXT NOT NULL, body TEXT NOT NULL);
'''


def lines_db():
    return connect('lines.db', LINES_SCHEMA)


# ------------------------------------------------------------------------------------------------------------ extraction

def _contract_id(raw):
    """workspace_expansion._record's offer id for a raw platform offer id."""
    return 'e-' + hashlib.sha256(str(raw).encode()).hexdigest()[:24]


def _sides(rec):
    return {s: {'offered': bool(rec['offer'][s]['offered']), 'payout': rec['offer'][s].get('payout')}
            for s in ('over', 'under')}


def _state(rec, raw_id, ids):
    return {'platform': rec['offer']['platform'], 'offer_id': str(raw_id), 'offer_key': rec['offer']['offer_id'],
            'revision': rec['offer']['revision'], 'event_id': rec['event']['id'], 'player_id': rec['player']['id'],
            'player': rec['player']['name'], 'team': rec['player']['team'], 'opponent': rec['player']['opponent'],
            'teams': rec['event']['teams'], 'match': rec['event']['label'], 'start_utc': rec['event']['start_utc'],
            'stat': rec['market']['stat'], 'scope': rec['market']['period'], 'line': rec['offer']['line'],
            'sides': _sides(rec), 'ids': ids, 'variant': 'standard'}


def extract_pp(body, now):
    """PrizePicks board body -> offer states, through the member board's own normalize()."""
    import workspace_dota
    raw = {}
    for p in body.get('data') or []:
        rel = p.get('relationships') or {}
        def ref(name):
            d = (rel.get(name) or {}).get('data') or {}
            return str(d['id']) if d.get('id') is not None else None
        raw[_contract_id(p.get('id'))] = (str(p.get('id')), {'projection_id': str(p.get('id')), 'pp_player_id': ref('new_player'),
                                                             'game_id': ref('game'), 'league_id': ref('league')})
    out = []
    for rec in workspace_dota.normalize(body, now):
        rid, ids = raw.get(rec['offer']['offer_id'], (None, None))
        if rid is None:
            continue
        out.append(_state(rec, rid, ids))
    return out


def extract_ud(body, seen, now):
    """Underdog body -> offer states, through dota_underdog.parse + the member board's ud_normalize(). Keeps Underdog's stable
    ids (stable_id, over_under id, appearance, player, team and match ids) for the verified alias store."""
    import dota_underdog
    import workspace_dota
    apps = {a.get('id'): a for a in body.get('appearances') or [] if isinstance(a, dict)}
    by_line = {}
    for ln in body.get('over_under_lines') or []:
        if not isinstance(ln, dict) or not ln.get('id'):
            continue
        st = (ln.get('over_under') or {}).get('appearance_stat') or {}
        app = apps.get(st.get('appearance_id')) or {}
        by_line[str(ln['id'])] = {'line_id': str(ln['id']), 'stable_id': ln.get('stable_id'),
                                  'over_under_id': ln.get('over_under_id') or (ln.get('over_under') or {}).get('id'),
                                  'appearance_id': st.get('appearance_id'), 'ud_player_id': app.get('player_id'),
                                  'ud_team_id': app.get('team_id'), 'ud_match_id': app.get('match_id'),
                                  'pickem_stat_id': st.get('pickem_stat_id') or st.get('id')}
    # Underdog's own appearance_stat.graded_by per line (settlement amendment A1: a value other than the registered baseline
    # 'high_score' is never graded as an ordinary Over). Only with SCOUT_DOTA_FORECAST_C2=1 (default off: the stored bodies
    # stay exactly main's). Stored on the state body as 'graded_by' but left OUT of the state id (record_read,
    # STATE_ID_EXCLUDED): every state id - and so every cohort-1 revision and forecast - stays what main gave, flag on or off.
    keep_graded_by = os.environ.get('SCOUT_DOTA_FORECAST_C2') == '1'
    graded = {str(ln['id']): ((ln.get('over_under') or {}).get('appearance_stat') or {}).get('graded_by')
              for ln in body.get('over_under_lines') or [] if isinstance(ln, dict) and ln.get('id')}
    adjusted, grading_only = [], []
    rows = dota_underdog.parse(body, now, adjusted, grading_only=grading_only if keep_graded_by else None)
    out = []
    # Standard lines are the member board's rows. Adjusted lines (a line_type other than balanced, or a side paying other than
    # 1.0x; Codex 2026-12-03 decision 1) never reach the board; they are captured apart, variant 'adjusted', with Underdog's
    # own per-side multipliers and line_type, and are not forecast.
    for group, variant in ((rows, 'standard'), (adjusted, 'adjusted'), (grading_only, 'grading_only')):
        keyed = {_contract_id(r['line_id']): r for r in group}
        for rec in workspace_dota.ud_normalize(group, seen):
            row = keyed.get(rec['offer']['offer_id'])
            if row is None:
                continue
            st = _state(rec, row['line_id'], by_line.get(row['line_id'], {'line_id': row['line_id']}))
            if keep_graded_by:
                st['graded_by'] = row.get('graded_by', graded.get(str(row['line_id'])))
            if variant == 'grading_only':
                st['variant'] = variant
            if variant == 'adjusted':
                st.update(variant='adjusted', line_type=row.get('line_type'),
                          sides={s: {'offered': s in row['sides'], 'payout': (row['sides'].get(s) or {}).get('multiplier')}
                                 for s in ('over', 'under')})
            out.append(st)
    return out


# ------------------------------------------------------------------------------------------------------------ writing

STATE_ID_EXCLUDED = ('graded_by',)   # stored in the body, never part of the state id (ids equal main's for every offer)


def state_id(s):
    return digest({k: v for k, v in s.items() if k not in STATE_ID_EXCLUDED})


def record_read(con, platform, observed_at, states, state='ok', error=None, prev_digest=None):
    """Append one source observation and every offer state not seen before. Returns (new states written, set digest).
    A state first stored before graded_by was captured keeps its body (append-only): readers treat a missing graded_by as
    not captured."""
    captured = datetime.now(timezone.utc).isoformat()
    written = 0
    ids = []
    audit_ready = False
    with con:
        for s in states:
            # A rule observed by C2 is useful audit evidence, never a quote.
            # A separate key includes the rule, which regular state IDs exclude.
            if s.get('variant') == 'grading_only':
                if platform != 'underdog' or os.environ.get('SCOUT_DOTA_FORECAST_C2') != '1':
                    continue
                if not audit_ready:
                    # executescript would implicitly commit preceding regular offers.
                    con.execute(_GRADING_SCHEMA)
                    for trigger in APPEND_ONLY.format(t='grading_only').strip().splitlines():
                        con.execute(trigger)
                    audit_ready = True
                con.execute('INSERT OR IGNORE INTO grading_only VALUES(?,?,?,?,?,?)',
                            (digest(s), s['platform'], s['offer_id'], observed_at, s['graded_by'],
                             json.dumps(s, sort_keys=True, default=str)))
                continue
            sid = state_id(s)
            ids.append(sid)
            cur = con.execute('INSERT OR IGNORE INTO offer_states VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                              (sid, s['platform'], s['offer_id'], s['revision'], s['event_id'], s['player_id'], s['stat'],
                               s['scope'], float(s['line']), s['start_utc'], observed_at, captured,
                               json.dumps(s, sort_keys=True, default=str)))
            written += cur.rowcount
        ids = sorted(ids)
        set_digest = digest(ids) if state == 'ok' else None
        # the full set is stored whenever it changed (never skipped for storage: forecasting and the withdrawn rule need it)
        listed = json.dumps(ids) if state == 'ok' and set_digest != prev_digest else None
        con.execute('INSERT INTO reads(platform,observed_at,captured_at,state,n,set_digest,listed,error) VALUES(?,?,?,?,?,?,?,?)',
                    (platform, observed_at, captured, state, len(ids), set_digest, listed, error))
    return written, set_digest


def read_state(con, platform, states, confirm_empty=True):
    """'ok', or 'suspect' for an empty successful read right after a read that listed offers (confirm_empty: one more empty
    read is needed before the platform's offers count as withdrawn). Failed reads in between are skipped."""
    if not confirm_empty or any(s.get('variant') != 'grading_only' for s in states):
        return 'ok'
    row = con.execute("SELECT state,n FROM reads WHERE platform=? AND state IN ('ok','suspect') ORDER BY id DESC LIMIT 1",
                      (platform,)).fetchone()
    return 'suspect' if row and row[0] == 'ok' and row[1] > 0 else 'ok'


def last_digest(con, platform):
    row = con.execute("SELECT set_digest FROM reads WHERE platform=? AND state='ok' ORDER BY id DESC LIMIT 1", (platform,)).fetchone()
    return row[0] if row else None


def listed_now(con, platform, max_age_s, now=None):
    """The offer states listed by the platform's latest successful read, when that read is at most max_age_s old:
    (observed_at, [state dicts]) or (None, []). A digest-only read row refers back to the last full set with that digest."""
    now = time.time() if now is None else now
    row = con.execute("SELECT observed_at,set_digest,listed FROM reads WHERE platform=? AND state='ok' ORDER BY id DESC LIMIT 1",
                      (platform,)).fetchone()
    if not row:
        return None, []
    observed, sd, listed = row
    if now - datetime.fromisoformat(observed.replace('Z', '+00:00')).timestamp() > max_age_s:
        return None, []
    if listed is None:
        full = con.execute("SELECT listed FROM reads WHERE platform=? AND set_digest=? AND listed IS NOT NULL ORDER BY id DESC LIMIT 1",
                           (platform, sd)).fetchone()
        if not full:
            return None, []
        listed = full[0]
    ids = json.loads(listed)
    out = []
    for i in range(0, len(ids), 400):
        chunk = ids[i:i + 400]
        q = 'SELECT id,first_seen_at,body FROM offer_states WHERE id IN (%s)' % ','.join('?' * len(chunk))
        for sid, first, body in con.execute(q, chunk):
            s = json.loads(body)
            if s.get('variant') == 'grading_only' or (platform == 'underdog' and s.get('graded_by') not in (None, 'high_score')):
                continue
            s.update(state_id=sid, first_seen_at=first, listed_at=observed)
            out.append(s)
    return observed, out


def db_bytes(name):
    total = 0
    for suffix in ('', '-wal'):
        try:
            total += (journal_dir() / (name + suffix)).stat().st_size
        except OSError:
            pass
    return total


def counts(con):
    out = {}
    for platform, n in con.execute('SELECT platform,count(*) FROM offer_states GROUP BY platform'):
        out.setdefault(platform, {})['revisions'] = n
    for platform, n, ok, last in con.execute("SELECT platform,count(*),sum(state='ok'),max(observed_at) FROM reads GROUP BY platform"):
        out.setdefault(platform, {}).update(reads=n, reads_ok=ok, last_read=last)
    return out
