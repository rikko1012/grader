"""dota_forecast_worker.py - Dota line capture + frozen pre-match forecasts, in a low-priority process of its own.

SCOUT_DOTA_FORECAST_JOB=1 (default off). server.py then starts supervise() in a thread, which keeps ONE worker process running
(python -m dota_forecast_worker, `nice -n 15` / BELOW_NORMAL priority), as lol_center_supervise does for the LoL worker. With
the flag off nothing is started, nothing is read and nothing is written. Nothing here runs in the web process or on a member
request; member pages never read these files (owner tools only: /admin/dota/capture.json).

The worker loop (light, always on):
- capture: every new PrizePicks board the web process's own reader saved, and one Underdog read every UD_EVERY, appended to
  the line journal (dota_capture). Capture never waits on, or depends on, the database, the fit or identity.
- every PASS_EVERY it starts one short-lived child (`python -m dota_forecast_worker pass`), after a memory admission check:
  refit the existing engine when the bundle is older than FIT_EVERY (or the engine code changed), reload the DLTV maps when
  the cached copy is older than MAPS_EVERY, resolve identities (dota_identity), project every listed, matched, supported offer
  with the existing engine (dota_projection_candidate.project), and append frozen forecasts.
The fit holds ~400 MB for ~4 minutes (FACTS 2026-12-03 F, 6-month window); it runs only in that child, never in this loop.

Journal (DATA_DIR/dota/forecast/, SQLite, append-only via triggers): lines.db (dota_capture), aliases.db (dota_identity),
forecasts.db (forecasts + model artifacts). Caches (overwritten, not evidence): cache/maps.json.gz, cache/bundle_<id>.json.
Storage: no per-run source dumps (a digest only), one bundle file per artifact (current + previous kept), forecasts written only
when the identity is new or its inputs changed (rate-limited), compact bodies; past the soft budget bodies get slimmer and a
counter rises. Capture and forecasting never stop for storage.

Model version = dota_projection.VERSION + sha256 of the engine source files and the fit settings (EVAL_PROTOCOL s6: a code
or settings change starts a new cohort automatically).
"""
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import traceback
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import dota_capture as cap

CAPTURE_EVERY = 60          # s: check for a new saved PrizePicks board (the web reader saves one every 2 min)
UD_EVERY = 300              # s: one Underdog read (dota_underdog.REFRESH)
PASS_EVERY = 300            # s: one forecast pass
PASS_TIMEOUT = 30 * 60      # s: a pass still running after this is stopped (counted)
FIT_EVERY = 6 * 3600        # s: refit the engine
FIT_RETRY_S = 30 * 60       # s: wait after a failed or memory-refused fit
MAPS_EVERY = 30 * 60        # s: reload the DLTV maps (cached copy otherwise)
MAPS_MAX_AGE = 24 * 3600    # s: a cached copy older than this is not used
LISTED_MAX_AGE = 15 * 60    # s: an offer is current only when its platform's latest successful read is this young
GAP_S = 60 * 60             # s: at most one new forecast per identity per hour when its inputs changed ...
NEAR_GAP_S = 20 * 60        # ... every 20 minutes within NEAR_S of the start
NEAR_S = 2 * 3600
FORECAST_SOFT_BUDGET = 2 * 1024 ** 3
PASS_RESERVE_MB = 350       # membudget.worker_headroom reserve to start a projection pass (measured 271 MB peak, fresh process)
FIT_RESERVE_MB = 600        # ... and to fit (measured 433 MB peak on the live 6-month window, 4,451 maps)
MAX_RSS_MB = 800            # a pass above this resident size stops (counted), keeping the last bundle
MAP_ROWS_LIMIT = 90000
FIT_SETTINGS = {'window_days': 183, 'alpha': 20.0, 'map_rows_limit': MAP_ROWS_LIMIT, 'timing': 'timed_maps',
                'holdout': 'evaluate(): chronological 70/30 series split, residuals from holdout series only',
                'hero': 'pre-draft (confirmed heroes stripped before features)'}
ENGINE_FILES = ('dota_projection.py', 'dota_projection_fit.py', 'dota_projection_team.py', 'dota_projection_candidate.py',
                'dota_projection_data.py', 'dota_projection_job.py')     # timed_maps (job) shapes the fit and History
NOT_CONSUMED = ['patch (game_meta)', 'odds / prematch odds', 'DLTV 10:00 gold lead and kills', 'draft', 'rankings', 'event tier',
                'confirmed hero', 'lineup stand-in flag (recorded, not a model input)']
BASE = Path(__file__).resolve().parent


def enabled():
    return cap.enabled()


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def _ts(value):
    return datetime.fromisoformat(str(value).replace('Z', '+00:00')).astimezone(timezone.utc)


def model_version():
    h = hashlib.sha256()
    for name in ENGINE_FILES:
        h.update(name.encode())
        h.update((BASE / name).read_bytes().replace(b'\r\n', b'\n'))
    h.update(json.dumps(FIT_SETTINGS, sort_keys=True).encode())
    from dota_projection import VERSION
    return f'{VERSION}+{h.hexdigest()[:12]}'


def rss_mb():
    try:
        with open('/proc/self/status') as f:
            vals = dict(l.split(':', 1) for l in f if ':' in l)
        return round(int(vals['VmRSS'].split()[0]) / 1024, 1), round(int(vals['VmHWM'].split()[0]) / 1024, 1)
    except (OSError, KeyError, ValueError):
        try:
            import psutil
            m = psutil.Process().memory_info()
            return round(m.rss / 1e6, 1), round(getattr(m, 'peak_wset', m.rss) / 1e6, 1)
        except Exception:
            return None, None


def _write_json(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f'.{os.getpid()}.part')
    tmp.write_text(json.dumps(doc, indent=1, sort_keys=True, default=str), encoding='utf-8')
    os.replace(tmp, path)


def _read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


# ------------------------------------------------------------------------------------------------------------ capture

class Capture:
    """The worker's capture state: last PrizePicks board captured, last Underdog read, last listed-set digests."""

    def __init__(self):
        self.pp_seen = None
        self.ud_at = 0.0
        self.errors = Counter()
        self.last_error = None
        self.written = Counter()

    def pp_board(self):
        import dota_pp_direct
        if dota_pp_direct.enabled():
            return dota_pp_direct.load_saved(dota_pp_direct.KEEP_S)
        import dota_history
        con = cap.ro_connect()
        try:
            with con.cursor() as c:
                c.execute("SELECT value FROM dota.scraper_state WHERE key='prizepicks_board_v1'")
                row = c.fetchone()
        finally:
            con.close()
        try:
            return dota_history.unpack_board(row[0] if row else None, datetime.now(timezone.utc), dota_pp_direct.KEEP_S)
        except ValueError:
            return None

    def once(self, now=None):
        now = time.time() if now is None else now
        con = cap.lines_db()
        try:
            try:
                saved = self.pp_board()
                if saved and saved[1] != self.pp_seen:
                    states = cap.extract_pp(saved[0], now)
                    n, _ = cap.record_read(con, 'prizepicks', saved[1], states, prev_digest=cap.last_digest(con, 'prizepicks'))
                    self.written['prizepicks'] += n
                    self.pp_seen = saved[1]
            except Exception as e:          # an outage row (never a withdrawal); Underdog is still read below
                self.errors['prizepicks'] += 1
                self.last_error = cap.safe_error(e)
                cap.record_read(con, 'prizepicks', now_iso(), [], state='failed', error=type(e).__name__)
            import dota_underdog
            if dota_underdog.enabled() and now - self.ud_at >= UD_EVERY:
                self.ud_at = now
                seen = dota_underdog.stamp(time.time())
                try:
                    body = dota_underdog._fetch()
                    states = cap.extract_ud(body, seen, time.time())
                    n, _ = cap.record_read(con, 'underdog', seen, states, state=cap.read_state(con, 'underdog', states),
                                           prev_digest=cap.last_digest(con, 'underdog'))
                    self.written['underdog'] += n
                except Exception as e:      # an outage row: never read as a withdrawal
                    self.errors['underdog'] += 1
                    self.last_error = cap.safe_error(e)
                    cap.record_read(con, 'underdog', seen, [], state='failed', error=type(e).__name__)
        finally:
            con.close()


# ------------------------------------------------------------------------------------------------------------ forecast pass

FORECAST_SCHEMA = '''
CREATE TABLE IF NOT EXISTS forecasts(id TEXT PRIMARY KEY, identity_key TEXT NOT NULL, inputs_digest TEXT NOT NULL,
    made_at TEXT NOT NULL, start_utc TEXT NOT NULL, platform TEXT NOT NULL, offer_id TEXT NOT NULL, revision TEXT NOT NULL,
    stat TEXT NOT NULL, scope TEXT NOT NULL, line REAL NOT NULL, model_version TEXT NOT NULL, artifact_id TEXT NOT NULL,
    series_id TEXT, dltv_player_id TEXT, body TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS forecasts_identity ON forecasts(identity_key, made_at);
CREATE INDEX IF NOT EXISTS forecasts_start ON forecasts(start_utc);
CREATE TABLE IF NOT EXISTS models(artifact_id TEXT PRIMARY KEY, model_version TEXT NOT NULL, fit_at TEXT NOT NULL, body TEXT NOT NULL);
''' + cap.APPEND_ONLY.format(t='forecasts') + cap.APPEND_ONLY.format(t='models')


def forecasts_db():
    return cap.connect('forecasts.db', FORECAST_SCHEMA)


def cache_dir():
    d = cap.journal_dir() / 'cache'
    d.mkdir(parents=True, exist_ok=True)
    return d


def load_maps_cached(force=False, read=None):
    """(maps, read_at, from_cache). DB read (read-only session) when the cache is older than MAPS_EVERY or force."""
    path = cache_dir() / 'maps.json.gz'
    cached = None
    try:
        with gzip.open(path, 'rt', encoding='utf-8') as f:
            cached = json.load(f)
    except (OSError, ValueError, EOFError):
        cached = None
    age = time.time() - _ts(cached['read_at']).timestamp() if cached else None
    if cached and not force and age < MAPS_EVERY:
        return cached['maps'], cached['read_at'], True
    try:
        maps = (read or read_maps)()
    except Exception:
        if cached and age < MAPS_MAX_AGE:
            return cached['maps'], cached['read_at'], True
        raise
    read_at = now_iso()
    tmp = path.with_name(path.name + f'.{os.getpid()}.part')
    with gzip.open(tmp, 'wt', encoding='utf-8') as f:
        json.dump({'read_at': read_at, 'maps': maps}, f)
    os.replace(tmp, path)
    return maps, read_at, False


def read_maps():
    """The engine's own 6-month export (dota_projection_data.export_maps) over a forced read-only session."""
    from psycopg2.extras import RealDictCursor
    from dota_projection_data import export_maps
    con = cap.ro_connect()
    try:
        with con.cursor(cursor_factory=RealDictCursor) as cur:
            return export_maps(cur, MAP_ROWS_LIMIT)
    finally:
        con.close()


def load_bundle():
    pointer = _read_json(cache_dir() / 'bundle_current.json')
    if not pointer:
        return None
    bundle = _read_json(cache_dir() / pointer['file'])
    if not bundle or bundle.get('artifact', {}).get('id') != pointer['artifact_id']:
        return None
    bundle['fit_at'] = pointer['fit_at']
    return bundle


def fit_bundle(maps, version):
    """The job path's fit (dota_projection_job.timed_maps + training_examples + evaluate). evaluate() gets an empty line list,
    so its line report scores nothing (no synthetic lines) - only the artifact and the holdout residuals are used here."""
    from dota_projection import training_examples, digest
    from dota_projection_fit import evaluate
    from dota_projection_job import timed_maps, verified_share
    selected, verified = timed_maps(maps)
    examples = training_examples(selected)
    artifact, residuals, report = evaluate(examples, [])
    artifact['timing_verified'] = verified
    artifact['timing_verified_share'] = verified_share(maps)
    artifact['id'] = digest({k: v for k, v in artifact.items() if k != 'id'})
    return {'artifact': artifact, 'residuals': residuals, 'model_version': version,
            'report': {k: report[k] for k in ('train_series', 'test_series', 'boundary', 'metrics')},
            'examples': len(examples), 'residuals_digest': digest(residuals)}


def save_bundle(bundle, fit_at, con, timing):
    d = cache_dir()
    aid = bundle['artifact']['id']
    name = f'bundle_{aid[:24]}.json'
    _write_json(d / name, {k: v for k, v in bundle.items() if k != 'fit_at'})
    prev = _read_json(d / 'bundle_current.json')
    _write_json(d / 'bundle_current.json', {'artifact_id': aid, 'file': name, 'fit_at': fit_at,
                                            'model_version': bundle['model_version']})
    keep = {name, prev['file'] if prev else None}
    for p in d.glob('bundle_*.json'):
        if p.name not in keep and p.name != 'bundle_current.json':
            try:
                p.unlink()                  # cache files only; the artifact itself stays in forecasts.db models
            except OSError:
                pass
    art = {k: v for k, v in bundle['artifact'].items()}
    body = {'artifact': art, 'model_version': bundle['model_version'], 'report': bundle['report'], 'examples': bundle['examples'],
            'residuals_digest': bundle['residuals_digest'], 'residual_rows': len(bundle['residuals']), 'fit': timing,
            'fit_settings': FIT_SETTINGS}
    with con:
        con.execute('INSERT OR IGNORE INTO models VALUES(?,?,?,?)', (aid, bundle['model_version'], fit_at,
                                                                     json.dumps(body, sort_keys=True, default=str)))


def stat_supported(stat):
    from dota_projection_candidate import stat_key
    return stat_key(stat) is not None


def to_record(state, resolution):
    """A board-shaped record for project(): the captured state, and the DLTV player the identity chain proved."""
    sides = state['sides']
    return {'sport': 'dota', 'key': '|'.join([state['event_id'], state['player_id'], state['stat'], state['scope'], str(state['line'])]),
            'event': {'id': state['event_id'], 'start_utc': state['start_utc'], 'teams': state.get('teams')},
            'player': {'id': state['player_id'], 'name': state['player'], 'team': state['team'],
                       'source_id': str(resolution['dltv_player_id'])},
            'market': {'stat': state['stat'], 'period': state['scope']},
            'offer': {'platform': state['platform'], 'offer_id': state['offer_key'], 'platform_offer_id': state['offer_id'],
                      'revision': state['revision'], 'line': state['line'], 'seen_at': state.get('listed_at'),
                      'over': {'offered': sides['over']['offered']}, 'under': {'offered': sides['under']['offered']}}}


def to_fixture(f):
    return {'series_id': f['series_id'], 'started_at': f['started_at'], 'observed_at': f['observed_at'],
            'best_of': f['best_of'], 'players': [{k: p[k] for k in ('player_id', 'nickname', 'team_id', 'role')} for p in f['players']]}


def provenance(forecast, state, resolution, fixture, maps_by_id, maps_read_at, fixtures_read_at, bundle, made_at):
    """Per-input availability. The live proof is the read time (each source read before made_at); the stored row times say
    how well each row's own availability is established (first_seen_at verified vs reconstructed from the match end)."""
    pid = str(resolution['dltv_player_id'])
    ids = forecast['facts'].get('input_map_ids') or []
    rows = [maps_by_id[m] for m in ids if m in maps_by_id]
    verified = sum(bool(g.get('timing_verified')) for g in rows)
    avail = [max(_ts(g['ended_at']), _ts(g['observed_at'])) for g in rows]
    lanes = [g.get('lanes_available') for g in rows if str(pid) in {str(k) for k in (g.get('lanes') or {})} and g.get('lanes_available')]
    return {
        'offer': {'state_id': state['state_id'], 'first_seen_at': state['first_seen_at'], 'listed_at': state['listed_at'],
                  'source': {'prizepicks': "grader's PrizePicks partner-API board (dota_pp_direct snapshot)",
                             'underdog': 'Underdog public feed read by this worker'}.get(state['platform'])},
        'player_history': {'maps': len(ids), 'latest_available_at': max(avail).isoformat() if avail else None,
                           'first_seen_at_verified': verified, 'reconstructed_from_match_end_unverified': len(rows) - verified,
                           'source_read_at': maps_read_at, 'rule': 'History.before: available < made_at, 183 days'},
        'lanes': {'player_lane_maps': len(lanes), 'latest_fetched_at': max(lanes) if lanes else None,
                  'rule': 'game_player_lanes.fetched_at < made_at (own availability per field; 10:00 chart columns not read)'},
        'roster': {'source': fixture.get('roster_source'), 'available_at': fixture['observed_at'], 'basis': fixture.get('roster_basis'),
                   'source_read_at': fixtures_read_at,
                   'stand_ins': sorted(str(p['player_id']) for p in fixture['players'] if p.get('stand_in'))},
        'model': {'artifact_id': bundle['artifact']['id'], 'trained_through': bundle['artifact']['trained_through'],
                  'fit_at': bundle.get('fit_at'), 'model_version': bundle['model_version']},
        'hero': 'pre_draft_expectation (no hero is consumed; confirmed drafts are not read)',
        'not_consumed': NOT_CONSUMED,
        'all_inputs_before_made_at': bool(all(a < _ts(made_at) for a in avail) and _ts(fixture['observed_at']) <= _ts(made_at)
                                          and all(_ts(x) < _ts(made_at) for x in lanes)
                                          and _ts(maps_read_at) <= _ts(made_at) and _ts(state['listed_at']) <= _ts(made_at)),
    }


def compact(forecast, state, resolution, fixture, prov, bundle, slim=False):
    """The frozen forecast body: identity (owner addendum e), probabilities (push and void separate, offered sides only),
    the inputs the artifact actually consumed, provenance. Never a letter, a stake or a pick."""
    from dota_projection import digest
    keys = set(bundle['artifact']['keys'])
    facts = forecast['facts']
    values = {k: v for k, v in facts['values'].items() if k in keys}
    sides = [s for s in ('over', 'under') if state['sides'][s]['offered']]
    decided = forecast['p_over'] + forecast['p_under']
    identity = {'platform': state['platform'], 'offer_id': state['offer_id'], 'offer_key': state['offer_key'],
                'revision': state['revision'], 'player_id': state['player_id'], 'platform_player_key': resolution['platform_player_key'],
                'event_id': state['event_id'], 'stat': state['stat'], 'scope': state['scope'], 'line': state['line'],
                'model_version': bundle['model_version'], 'artifact_id': bundle['artifact']['id']}
    team = facts.get('team_layer') or {}
    team = {k: team[k] for k in ('means', 'size', 'forecast', 'unavailable') if k in team}
    inputs = {'values': values, 'team_layer': team,
              'c1_basis': {k: facts['values'].get(k) for k in ('recent_kills', 'recent_assists', 'recent_deaths', 'sample_maps')},
              'lineup': sorted([str(p['player_id']), str(p['team_id']), p.get('role')] for p in fixture['players']),
              'input_map_ids': facts.get('input_map_ids') or [], 'void_basis': forecast.get('void_basis')}
    inputs_digest = digest(inputs)
    doc = {'kind': 'dota_prematch_forecast_v1', 'identity': identity, 'identity_key': digest(identity), 'made_at': forecast['made_at'],
           'start_utc': state['start_utc'],
           'dltv': {'series_id': fixture['series_id'], 'series_start': fixture['started_at'], 'player_id': resolution['dltv_player_id'],
                    'team_id': resolution['dltv_team_id'], 'tier': resolution.get('tier'), 'team_basis': resolution.get('team_basis'),
                    'match': resolution.get('reason'), 'stand_in': resolution.get('stand_in')},
           'offered_sides': sides,
           'p_over': forecast['p_over'], 'p_under': forecast['p_under'], 'p_push': forecast['p_push'],
           'probabilities': 'conditional_on_all_scoped_maps_played', 'p_void': forecast.get('p_void'),
           'side_chance': {s: (forecast['p_' + s] / decided if decided > 0 else None) for s in sides},
           'projection': forecast['projection'], 'median': forecast.get('median'), 'range80': forecast.get('range80'),
           'base_projection': forecast.get('base_projection'), 'residual_series': forecast.get('residual_series'),
           'residual_pool': forecast.get('residual_pool'), 'residual_kind': forecast.get('residual_kind'),
           'inputs_digest': inputs_digest, 'provenance': prov, 'release_allowed': False}
    if not slim:
        doc['inputs'] = inputs
        doc['lane_matchup'] = {k: facts['lane_matchup'].get(k) for k in ('lane', 'opposing_lane', 'basis')}
    doc['id'] = digest(doc)
    return doc


def write_forecast(con, doc, now=None):
    """Append unless the identity already has a forecast with the same inputs, or one younger than its gap. -> reason / 'written'."""
    now = time.time() if now is None else now
    row = con.execute('SELECT made_at,inputs_digest FROM forecasts WHERE identity_key=? ORDER BY made_at DESC LIMIT 1',
                      (doc['identity_key'],)).fetchone()
    if row and row[1] == doc['inputs_digest']:
        return 'unchanged'
    gap = NEAR_GAP_S if _ts(doc['start_utc']).timestamp() - now <= NEAR_S else GAP_S
    if row and now - _ts(row[0]).timestamp() < gap:
        return 'recent'
    i = doc['identity']
    with con:
        con.execute('INSERT OR IGNORE INTO forecasts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (doc['id'], doc['identity_key'], doc['inputs_digest'], doc['made_at'], doc['start_utc'], i['platform'],
                     i['offer_id'], i['revision'], i['stat'], i['scope'], float(i['line']), i['model_version'], i['artifact_id'],
                     str(doc['dltv']['series_id']), str(doc['dltv']['player_id']), json.dumps(doc, sort_keys=True, allow_nan=False)))
    return 'written'


def admission(reserve):
    import membudget
    return membudget.worker_headroom(membudget.process_memory(), reserve_mb=reserve)


def run_pass(read_maps_fn=None, read_fixtures_fn=None, now_fn=None):
    """One forecast pass (the child process). Returns the pass status (also written to pass_status.json)."""
    t0 = time.time()
    st = {'started_at': now_iso(), 'excluded': Counter(), 'written': 0, 'skipped': Counter(), 'errors': Counter(),
          'model_version': None}
    try:
        _run_pass(st, read_maps_fn, read_fixtures_fn, now_fn)
    except Exception as e:
        st['failed'] = cap.safe_error(e)
        st['errors'][type(e).__name__] += 1
    st['wall_s'] = round(time.time() - t0, 1)
    st['rss_mb'], st['peak_rss_mb'] = rss_mb()
    st['finished_at'] = now_iso()
    st = json.loads(json.dumps(st, default=lambda x: dict(x) if isinstance(x, Counter) else str(x)))
    _write_json(cap.journal_dir() / 'pass_status.json', st)
    return st


def _guard(st, step):
    rss, peak = rss_mb()
    st.setdefault('memory', {})[step] = {'rss_mb': rss, 'peak_rss_mb': peak}
    if rss is not None and rss > MAX_RSS_MB:
        raise MemoryError(f'resident {rss} MB above {MAX_RSS_MB} MB after {step}')


def _run_pass(st, read_maps_fn, read_fixtures_fn, now_fn):
    from dota_projection import History
    from dota_projection_candidate import project
    from dota_projection_job import timed_maps
    import dota_identity
    adm = admission(PASS_RESERVE_MB)
    st['admission'] = adm
    if not adm['allowed']:
        st['refused'] = 'memory_admission'
        return
    version = model_version()
    st['model_version'] = version
    fcon = forecasts_db()
    try:
        bundle = load_bundle()
        due = (bundle is None or bundle.get('model_version') != version
               or time.time() - _ts(bundle['fit_at']).timestamp() >= FIT_EVERY)
        fit_state = _read_json(cache_dir() / 'fit_state.json') or {}
        if due and time.time() - fit_state.get('failed_at', 0) < FIT_RETRY_S:
            due = False                     # a failed or refused fit is retried after FIT_RETRY_S, not every pass
            st['fit_backoff'] = True
        fadm = None
        if due:
            fadm = admission(FIT_RESERVE_MB)
            st['fit_admission'] = fadm
            if not fadm['allowed']:
                _write_json(cache_dir() / 'fit_state.json', {'failed_at': time.time(), 'reason': 'memory_admission'})
        # the database export is forced only for an admitted fit; otherwise the cached copy (re-read after MAPS_EVERY)
        maps, maps_read_at, cached = load_maps_cached(force=bool(fadm and fadm['allowed']), read=read_maps_fn)
        st['maps'] = {'count': len(maps), 'read_at': maps_read_at, 'from_cache': cached}
        _guard(st, 'maps')
        if fadm is not None:
            if fadm['allowed']:
                t = time.time()
                try:
                    fresh = fit_bundle(maps, version)
                    fit_at = now_iso()
                    rss, peak = rss_mb()
                    timing = {'wall_s': round(time.time() - t, 1), 'rss_mb': rss, 'peak_rss_mb': peak, 'maps': len(maps)}
                    save_bundle(fresh, fit_at, fcon, timing)
                    fresh['fit_at'] = fit_at
                    bundle = fresh
                    st['fit'] = {**timing, 'artifact_id': fresh['artifact']['id'], 'examples': fresh['examples']}
                except Exception as e:      # keep forecasting on the last bundle
                    st['fit_error'] = cap.safe_error(e)
                    st['errors']['fit:' + type(e).__name__] += 1
                    _write_json(cache_dir() / 'fit_state.json', {'failed_at': time.time(), 'reason': type(e).__name__})
            _guard(st, 'fit')
        if bundle is None or bundle.get('model_version') != version:
            st['refused'] = 'no_bundle_for_this_model_version'
            return
        st['artifact_id'] = bundle['artifact']['id']
        lcon = cap.lines_db()
        try:
            listed = []
            for platform in ('prizepicks', 'underdog'):
                at, rows = cap.listed_now(lcon, platform, LISTED_MAX_AGE)
                st.setdefault('listed', {})[platform] = {'read_at': at, 'offers': len(rows)}
                listed += rows
        finally:
            lcon.close()
        now = time.time() if now_fn is None else now_fn()
        listed = [s for s in listed if _ts(s['start_utc']).timestamp() > now]
        if not listed:
            return
        if read_fixtures_fn is None:
            con = cap.ro_connect()
            try:
                fixtures = dota_identity.load_fixtures(con)
            finally:
                con.close()
        else:
            fixtures = read_fixtures_fn()
        fixtures_read_at = now_iso()
        acon = dota_identity.aliases_db()
        try:
            resolved = dota_identity.resolve(listed, fixtures, acon)
        finally:
            acon.close()
        st['identity'] = dota_identity.summary(resolved)
        selected, _ = timed_maps(maps)
        maps_by_id = {g['map_id']: g for g in selected}
        history = History(selected)
        _guard(st, 'history')
        slim = cap.db_bytes('forecasts.db') > FORECAST_SOFT_BUDGET
        st['slim_bodies'] = slim
        for s in listed:
            if s.get('variant', 'standard') != 'standard':
                st['excluded']['adjusted_line_not_forecast'] += 1
                continue
            if not stat_supported(s['stat']):
                st['excluded']['unsupported_stat'] += 1
                continue
            r = resolved.get(s['state_id']) or {'status': 'unmatched', 'reason': 'not_resolved'}
            if r['status'] != 'matched':
                st['excluded'][f"identity_{r['status']}"] += 1
                continue
            fixture = r['fixture']
            made = datetime.now(timezone.utc) if now_fn is None else datetime.fromtimestamp(now_fn(), timezone.utc)
            made_at = made.isoformat()
            if not (made < _ts(s['start_utc']) and made < _ts(fixture['started_at'])
                    and (fixture.get('series_started_at') is None or made < _ts(fixture['series_started_at']))):
                st['excluded']['started'] += 1
                continue
            try:
                forecast = project(to_record(s, r), to_fixture(fixture), history, bundle, made_at)
                prov = provenance(forecast, s, r, fixture, maps_by_id, maps_read_at, fixtures_read_at, bundle, made_at)
                if not prov['all_inputs_before_made_at']:
                    st['excluded']['input_after_made_at'] += 1
                    continue
                doc = compact(forecast, s, r, fixture, prov, bundle, slim)
                if datetime.now(timezone.utc) >= _ts(s['start_utc']) and now_fn is None:
                    st['excluded']['started'] += 1
                    continue
                out = write_forecast(fcon, doc, now)
                if out == 'written':
                    st['written'] += 1
                else:
                    st['skipped'][out] += 1
            except ValueError as e:
                st['excluded']['engine:' + str(e)[:60]] += 1
            except Exception as e:          # one offer's failure never stops the others (counted by type)
                st['errors']['offer:' + type(e).__name__] += 1
                st['last_offer_error'] = cap.safe_error(e)
    finally:
        fcon.close()


# ------------------------------------------------------------------------------------------------------------ worker loop

def _spawn_pass():
    cmd = [sys.executable, '-m', 'dota_forecast_worker', 'pass']
    if os.name == 'posix' and shutil.which('nice'):
        cmd = ['nice', '-n', '5'] + cmd                 # on top of the worker's own nice 15
    log = cap.journal_dir() / 'pass.log'
    if log.exists() and log.stat().st_size > 2_000_000:
        log.replace(log.with_suffix('.log.1'))
    fh = open(log, 'ab')
    try:
        return subprocess.Popen(cmd, cwd=str(BASE), stdout=subprocess.DEVNULL, stderr=fh,
                                creationflags=getattr(subprocess, 'BELOW_NORMAL_PRIORITY_CLASS', 0) if os.name == 'nt' else 0)
    finally:
        fh.close()


def status_doc(capture, worker):
    lcon = cap.lines_db()
    try:
        lines = cap.counts(lcon)
    finally:
        lcon.close()
    fcon = forecasts_db()
    try:
        f = {'total': fcon.execute('SELECT count(*) FROM forecasts').fetchone()[0],
             'by_platform': dict(fcon.execute('SELECT platform,count(*) FROM forecasts GROUP BY platform').fetchall()),
             'last_made_at': fcon.execute('SELECT max(made_at) FROM forecasts').fetchone()[0],
             'models': fcon.execute('SELECT count(*) FROM models').fetchone()[0]}
    finally:
        fcon.close()
    import dota_identity
    acon = dota_identity.aliases_db()
    try:
        aliases = dict(acon.execute('SELECT event,count(*) FROM alias_events GROUP BY event').fetchall())
    finally:
        acon.close()
    return {'updated_at': now_iso(), 'release_allowed': False, 'lines': lines,
            'capture': {'written_this_run': dict(capture.written), 'errors': dict(capture.errors), 'last_error': capture.last_error,
                        'pp_board_seen': capture.pp_seen},
            'forecasts': f, 'alias_events': aliases, 'last_pass': _read_json(cap.journal_dir() / 'pass_status.json'),
            'worker': worker,
            'bytes': {n: cap.db_bytes(n) for n in ('lines.db', 'forecasts.db', 'aliases.db')},
            'budget': {n: {'bytes': cap.db_bytes(n), 'soft_budget': b, 'over': cap.db_bytes(n) > b}
                       for n, b in (('lines.db', cap.LINES_SOFT_BUDGET), ('forecasts.db', FORECAST_SOFT_BUDGET))}}


def main(sleep=time.sleep, loops=None):
    """The worker process. Capture every CAPTURE_EVERY, one pass child at a time every PASS_EVERY."""
    if os.name == 'posix':
        try:
            os.nice(5)
        except OSError:
            pass
    capture = Capture()
    worker = {'started_at': now_iso(), 'passes': 0, 'pass_timeouts': 0, 'pass_refused': 0, 'pid': os.getpid()}
    child, child_at, last_pass = None, 0.0, 0.0
    n = 0
    while loops is None or n < loops:
        n += 1
        if not enabled():
            sleep(CAPTURE_EVERY)
            continue
        try:
            capture.once()
        except Exception as e:
            capture.errors['capture'] += 1
            capture.last_error = cap.safe_error(e)
        now = time.time()
        if child is not None and child.poll() is not None:
            worker['last_pass_exit'] = child.returncode
            child = None
        if child is not None and now - child_at > PASS_TIMEOUT:
            child.kill()
            worker['pass_timeouts'] += 1
            child = None
        if child is None and now - last_pass >= PASS_EVERY:
            try:
                adm = admission(PASS_RESERVE_MB)
                if adm['allowed']:
                    child, child_at, last_pass = _spawn_pass(), now, now
                    worker['passes'] += 1
                else:
                    worker['pass_refused'] += 1
                    last_pass = now
                worker['admission'] = adm
            except Exception as e:
                worker['spawn_error'] = cap.safe_error(e)
                last_pass = now
        try:
            _write_json(cap.journal_dir() / 'status.json', status_doc(capture, worker))
        except Exception as e:
            capture.last_error = cap.safe_error(e)
        sleep(CAPTURE_EVERY)


SUP = {'proc': None, 'starts': 0, 'started_at': None, 'last_exit': None}


def supervise(sleep=time.sleep, popen=subprocess.Popen):
    """server.py thread (started only when SCOUT_DOTA_FORECAST_JOB=1): keep one worker process running at low priority, with
    backoff (1 min doubling to 30 min, reset after an hour up) - the lol_center_supervise pattern."""
    if not enabled():
        return
    sleep(int(os.environ.get('DOTA_FORECAST_START_DELAY', '120')))
    backoff = 60
    while enabled():
        cmd = [sys.executable, '-m', 'dota_forecast_worker']
        if os.name == 'posix' and shutil.which('nice'):
            cmd = ['nice', '-n', '15'] + cmd
        t0 = time.time()
        try:
            d = cap.journal_dir()
            d.mkdir(parents=True, exist_ok=True)
            log = d / 'worker.log'
            if log.exists() and log.stat().st_size > 5_000_000:
                log.replace(log.with_suffix('.log.1'))
            with open(log, 'ab') as fh:
                SUP['proc'] = popen(cmd, cwd=str(BASE), stdout=subprocess.DEVNULL, stderr=fh,
                                    creationflags=getattr(subprocess, 'BELOW_NORMAL_PRIORITY_CLASS', 0) if os.name == 'nt' else 0)
                SUP['starts'] += 1
                SUP['started_at'] = now_iso()
                SUP['proc'].wait()
            SUP['last_exit'] = {'at': now_iso(), 'code': SUP['proc'].returncode}
        except Exception as e:
            SUP['last_exit'] = {'at': now_iso(), 'error': cap.safe_error(e)}
        backoff = 60 if time.time() - t0 > 3600 else min(1800, backoff * 2)
        sleep(backoff)


def admin_status():
    """Owner tools only (/admin/dota/capture.json): the worker's status file and the supervisor's process state. Counts and
    timings only; no secrets, no bodies, no member-facing verdict."""
    p = SUP.get('proc')
    return {'enabled': enabled(), 'flag': cap.FLAG,
            'supervisor': {'running': bool(p and p.poll() is None), 'starts': SUP['starts'], 'started_at': SUP['started_at'],
                           'last_exit': SUP['last_exit']},
            'status': _read_json(cap.journal_dir() / 'status.json') or {'note': 'not written yet'}}


if __name__ == '__main__':
    if sys.argv[1:] == ['pass']:
        print(json.dumps(run_pass(), indent=1, default=str))
    else:
        try:
            main()
        except Exception:
            traceback.print_exc()
            raise
