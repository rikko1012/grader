"""Member-side reader of the frozen Dota pre-match forecasts (SCOUT_DOTA_FORECAST_SHOW, default ON since 2026-12-04; =0 hides them).

The forecast worker (dota_forecast_worker, SCOUT_DOTA_FORECAST_JOB) writes append-only forecasts to
DATA_DIR/dota/forecast/forecasts.db. This module only READS that file (sqlite mode=ro; it never creates the folder or the
file), in a background thread, at most once per CHECK_S and only when the file changed: the board build reads the in-memory
index, never SQLite, and never fits or projects anything. A member request never reaches this file at all.

Per board row the index gives the LATEST forecast made for that exact offer revision (platform + platform offer id + board
revision, then event, player, stat, scope and line re-checked against the row). What a member sees is decided by the registered
gradecore Dota policy (gradecore.dota_policy.grade, dota-gp-1, fail closed): label "Model estimate", the exact card explanation,
chances for OFFERED sides only, no letter, no stake, no pick. A decision WITH letters (dota-grades-on-1211: the owner override
SCOUT_DOTA_GRADES_OWNER_ON=<model_version>, or a passing look + SCOUT_DOTA_GRADES_PROMOTED) carries the shared policy's letter /
Lean, stake, side and label (gradecore.policy.grade_offer, unchanged) and the private fields the board's scout block and slip
settlement read (_LETTER_KEYS); workspace_dota fills scout from them. A withheld decision's view is exactly main's.

"Strongest measured reasons" come from the forecast's own stored inputs (inputs.values: only the keys the fitted artifact
consumed) and that artifact's coefficients: for each input, how far the model's mean for this scope moves when that one input is
set to its training median, every other input unchanged. Inputs the artifact did not consume are never reasons.
"""
import json
import math
import os
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

SHOW_FLAG = 'SCOUT_DOTA_FORECAST_SHOW'
PLATFORM_CLOCK_FLAG = 'SCOUT_AUDIT1215_DOTAPLAT'      # audit-1215 #19: per-platform pass clock gate (default off)
CHECK_S = 30.0              # s: how often the background loader looks at the journal file (a reload only when it changed)
BUSY_MAX = 120.0            # s: a load still running after this no longer blocks the next one
STATS = ('kills', 'assists', 'deaths')                  # dota_projection.STATS (column order of the artifact's coefficients)
STAT_COLUMNS = {'kills': (0,), 'assists': (1,), 'deaths': (2,), 'kills_assists': (0, 1)}
REASONS_MAX = 4
REASON_MIN = 0.05           # a contribution under this (stat units, whole scope) is not listed
ROLE_NAMES = {1: 'Carry', 2: 'Mid', 3: 'Offlane', 4: 'Soft support', 5: 'Hard support'}
LANE_NAMES = {'safe': 'Safe lane', 'mid': 'Mid lane', 'off': 'Off lane'}

_LOCK = threading.Lock()
_S = {'key': None, 'checked': 0.0, 'busy': 0.0, 'gen': 0, 'index': {}, 'loaded_at': None, 'stats': {}, 'error': None,
      'reasons': {}, 'conflicts': 0, 'pass': None}
# es-stale-1211: a forecast is appended only when its inputs change, so its made_at says nothing about whether the worker still
# stands behind it. The worker's last SUCCESSFUL pass (pass_status.json ok_at, carried unchanged across failed / refused passes)
# does: each successful pass re-checks every listed offer (writes, keeps or withdraws). Once that time is older than
# esports_stale.DOTA_PASS_MAX_AGE_S (or missing) no estimate is handed to the board, card or slips - the rows read as rows without an
# estimate (owner rule: hide, never label). The forecasts and their true times are unchanged.
PASS_FILE = 'pass_status.json'
PASS_MAX_BYTES = 1024 * 1024


def show_enabled():
    # owner 2026-12-04: "show the projections ... just keep units at 0" - on unless SCOUT_DOTA_FORECAST_SHOW=0 (rollback).
    # Estimates only: no letter, stake, pick or slip leg (scout fields stay empty, slip_ok False - see workspace_dota).
    return os.environ.get(SHOW_FLAG, '1').strip().lower() not in ('0', 'false', 'off', 'no')


def reset():
    with _LOCK:
        _S.update(key=None, checked=0.0, busy=0.0, gen=_S['gen'] + 1, index={}, loaded_at=None, stats={}, error=None,
                  reasons={}, conflicts=0)
        _S['pass'] = None


def read_pass():
    """{'ok_at', 'read_at'} from the worker's pass_status.json (bounded read). A missing file = no known success (ok_at None); an
    unreadable one raises (the caller keeps what it had). A status written before ok_at existed counts its finished_at only when
    that pass neither failed nor was refused."""
    path = journal_path().with_name(PASS_FILE)
    try:
        if path.stat().st_size > PASS_MAX_BYTES:
            raise ValueError('pass status too large')
    except FileNotFoundError:
        return {'ok_at': None, 'read_at': time.time()}
    doc = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(doc, dict):
        raise ValueError('pass status is not an object')
    ok = doc.get('ok_at') if 'ok_at' in doc else (
        doc.get('finished_at') if not doc.get('failed') and not doc.get('refused') else None)
    out = {'ok_at': ok, 'read_at': time.time()}
    if isinstance(doc.get('ok_at_by_platform'), dict):          # audit-1215 #19: absent in a status from before the per-platform clock
        out['ok_at_by_platform'] = doc['ok_at_by_platform']
    return out


def _pass_refresh():
    try:
        p = read_pass()
    except (OSError, ValueError) as e:
        with _LOCK:                         # unreadable now: the last good read (its true ok_at) stays; none yet = no known success
            if _S['pass'] is None:
                _S['pass'] = {'ok_at': None, 'read_at': time.time(), 'error': type(e).__name__}
        return
    with _LOCK:
        _S['pass'] = p


def _pass():
    """The last pass read. Reads the file once if this process has not read it yet (the background loader keeps it current every
    CHECK_S; after a first read, even a failed one, a request never reads the file)."""
    with _LOCK:
        p = _S['pass']
    if p is None:
        _pass_refresh()
        with _LOCK:
            p = _S['pass']
    return p or {}


def forecasts_fresh(now_ts=None):
    """True while the worker's last successful pass is known and within esports_stale.DOTA_PASS_MAX_AGE_S."""
    import esports_stale
    return esports_stale.fresh(_pass().get('ok_at'), esports_stale.DOTA_PASS_MAX_AGE_S,
                               esports_stale.clock() if now_ts is None else now_ts)


def journal_path():
    import dota_capture
    return dota_capture.journal_dir() / 'forecasts.db'


def release_dir():
    base = os.environ.get('DOTA_RELEASE_DIR')
    if base:
        return Path(base)
    from bo3 import DATA_DIR
    return Path(DATA_DIR) / 'dota_release'


def _stat(path):
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _file_key(path):
    from gradecore import dota_policy
    return (str(path), _stat(path), _stat(path.with_name(path.name + '-wal')), _stat(release_dir() / 'looks.json'),
            os.environ.get(dota_policy.PROMOTE_ENV, ''), os.environ.get(dota_policy.OWNER_ENV, ''), _ga_key())


def journal_current(index):
    """Is this in-memory view still from the same file generation? Metadata only."""
    with _LOCK:
        key = _S["key"]
        if not key or index is not _S["index"]:
            return False
    path = journal_path()
    # SQLite can create an empty WAL just by opening a read-only handle.
    before = key[2]
    after = _stat(path.with_name(path.name + "-wal"))
    return (key[:2] == (str(path), _stat(path)) and key[1] is not None
            and (before if before and before[1] else None) == (after if after and after[1] else None))


def bound_current(rec, estimate):
    """A cached detail or slip cannot outlive a withdrawn exact account forecast."""
    with _LOCK:
        index = _S["index"]
    if not index or not journal_current(index) or not forecasts_fresh():
        return False
    fresh = estimate_for(rec, index)
    return bool(fresh and all(fresh.get(k) == estimate.get(k)
                              for k in ("identity", "made_at", "forecast_id", "projection", "chances")))


def _ga_key():
    from gradecore import open_grades
    return open_grades.key()


# ga-1 keep-guard (owner 2026-12-21 opened Dota letters for every version and cell): the sports plausibility holds with the
# same constants (sports/board_view sg-1 ratio RATIO_LOW / RATIO_HIGH / RATIO_MIN_LINE, sg-2 MU_FLOOR / CERTAIN_P). Applies only
# to a decision the ga-1 override lettered: the owner's own pinned override and artifact paths are exactly as before.
GA_RATIO_LOW, GA_RATIO_HIGH, GA_RATIO_MIN_LINE, GA_MU_FLOOR, GA_CERTAIN_P = 0.25, 4.0, 2.0, 0.05, 0.999
# xrg-1 / extreme_check rule (a) (= sports/expansion_elig RATIO_*): a >= 85% side whose projection is over 2x the line (Over)
# or under half of it (Under), line >= 1
GA_X_P, GA_X_LOW, GA_X_HIGH, GA_X_MIN_LINE = 0.85, 0.5, 2.0, 1.0


def ga_implausible(projection, line, chances):
    """-> 'ratio_low' / 'ratio_high' / 'floor' / 'certain' / 'extreme' / None for one Dota forecast. chances = {side: p}
    (or a tuple of chances: then the side rule cannot run)."""
    sides = chances if isinstance(chances, dict) else {}
    chances = tuple(sides.values()) if isinstance(chances, dict) else tuple(chances)
    try:
        line = float(line)
        mu = None if projection is None else float(projection)
    except (TypeError, ValueError):
        return 'no_line'
    if mu is not None and line >= GA_RATIO_MIN_LINE:
        if mu < GA_RATIO_LOW * line:
            return 'ratio_low'
        if mu > GA_RATIO_HIGH * line:
            return 'ratio_high'
    if mu is not None and mu <= GA_MU_FLOOR + 1e-9:
        return 'floor'
    if any(_num(c) and c >= GA_CERTAIN_P - 1e-12 for c in chances):
        return 'certain'
    if mu is not None and line >= GA_X_MIN_LINE:
        for side, c in sides.items():
            if _num(c) and c >= GA_X_P - 1e-12 and ((side == 'over' and mu > GA_X_HIGH * line) or
                                                    (side == 'under' and mu < GA_X_LOW * line)):
                return 'extreme'
    return None


# ------------------------------------------------------------------------------------------------------------ reasons

def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def scope_maps(scope):
    from dota_history import scope_numbers
    return scope_numbers(scope or '') or []


def stat_key(label):
    """dota_projection_candidate.stat_key (pinned equal by a test), without importing the engine (numpy) into the web process."""
    label = (label or '').casefold()
    if 'fantasy' in label:
        return None
    if 'kills' in label and 'assists' in label:
        return 'kills_assists'
    for k in ('kills', 'assists', 'deaths'):
        if k in label:
            return k
    return None


def _means(artifact, values, override=None):
    """Per-map means of the three stats (dota_projection_fit.predict_map, pure Python): log mu = c0 + sum coef * z + sum coef * missing."""
    logs, _ = _logs(artifact, values)
    if override is not None:
        i = artifact['keys'].index(override)
        v = values.get(override)
        if _num(v):                                            # this input at its training median (z = 0, not missing)
            z = (v - artifact['median'][i]) / artifact['scale'][i]
            logs = [logs[c] - artifact['coefficients'][1 + i][c] * z for c in range(len(STATS))]
        else:                                                  # missing: its missing term is replaced by z = 0
            k = len(artifact['keys'])
            logs = [logs[c] - artifact['coefficients'][1 + k + i][c] for c in range(len(STATS))]
    return [math.exp(x) for x in logs]


def _logs(artifact, values):
    """(log means per stat, per-key z) in one pass over the keys: O(keys)."""
    keys, med, scale, coef = artifact['keys'], artifact['median'], artifact['scale'], artifact['coefficients']
    k = len(keys)
    logs = [coef[0][c] for c in range(len(STATS))]
    zs = {}
    for i, key in enumerate(keys):
        v = values.get(key)
        if _num(v):
            z = (v - med[i]) / scale[i]
            zs[key] = (i, z)
            for c in range(len(STATS)):
                logs[c] += coef[1 + i][c] * z
        else:
            for c in range(len(STATS)):
                logs[c] += coef[1 + k + i][c]
    return logs, zs


def _metric_text(metric, v):
    if metric in ('won', 'kill_share', 'assist_share', 'kill_participation', 'death_share', 'expected_lane_rate'):
        return f'{v * 100:.0f}%'
    if metric.endswith('per_min'):
        return f'{v:.2f}'
    if metric in ('gpm', 'xpm'):
        return f'{v:,.0f}'
    if metric == 'duration':
        return f'{v / 60:.1f} min'
    if metric == 'damage':
        return f'{v:,.0f}'
    if metric in ('sample', 'coverage', 'observed_maps', 'games', 'sample_maps'):
        return f'{v:.0f}'
    return f'{v:.1f}'


METRICS = {'kills': 'kills a map', 'assists': 'assists a map', 'deaths': 'deaths a map', 'duration': 'map length',
           'team_kills': 'team kills a map', 'opponent_kills': 'kills conceded a map', 'kills_per_min': 'kills a minute',
           'assists_per_min': 'assists a minute', 'deaths_per_min': 'deaths a minute', 'gpm': 'gold a minute',
           'xpm': 'experience a minute', 'damage': 'hero damage a map', 'won': 'map win rate', 'kill_share': 'kill share',
           'assist_share': 'assist share', 'kill_participation': 'kill participation', 'death_share': 'death share',
           'coverage': 'players with history', 'sample': 'maps sampled'}
PREFIXES = (('same_role_opponent_', 'Opposing player in the same position'), ('lane_opponent_', 'Expected lane opponents'),
            ('lane_partner_', 'Expected lane partner'), ('opponent_allowed_', 'Opponent allows this position'),
            ('opponent_role_', 'Opponent vs this position'), ('opponent_', 'Opponent team'), ('team_', 'Own team'),
            ('recent_', 'Recent maps'), ('hero_comfort_', 'Recent heroes, comfort'), ('hero_', 'This hero'),
            ('role_', 'Players in this position'), ('player_', 'Player history'))
SPECIAL = {'sample_maps': ('Maps in player history', 'sample_maps'), 'role': ('Position', 'role'),
           'lane_h2h_games': ('Past lanes against these opponents', 'games'),
           'player_lane_observed_maps': ('Maps with lane data', 'observed_maps'),
           'player_expected_lane_rate': ('Plays the expected lane', 'expected_lane_rate'),
           'pred_lane_gold_diff10': ('Predicted lane gold difference at 10:00', 'gold_diff'),
           'pred_lane_xp_diff10': ('Predicted lane XP difference at 10:00', 'gold_diff'),
           # lane inputs (dota_projection.History.lane_features): their own windows and groups, never 'Last N maps'
           'player_lh_10': ('Expected-lane maps: last hits at 10:00', 'count10'),
           'player_kills_10': ('Expected-lane maps: kills by 10:00', 'count10'),
           'player_deaths_10': ('Expected-lane maps: deaths by 10:00', 'count10'),
           'player_lane_strength_gold': ('Own lane (player and lane partners): gold at 10:00 vs typical', 'gold_diff'),
           'player_lane_strength_xp': ('Own lane (player and lane partners): XP at 10:00 vs typical', 'gold_diff'),
           'opponent_lane_strength_gold': ('Opposite-lane players: gold at 10:00 vs typical', 'gold_diff'),
           'opponent_lane_strength_xp': ('Opposite-lane players: XP at 10:00 vs typical', 'gold_diff'),
           'hero_sample': ('Maps on this hero', 'sample')}
PLAYER_MAPS = 40                # History.features: the player's own rows, newest 40 (dota_projection.History.before default)
RECENT_MAPS = 10                # recent_*: the newest 10 of those


def _window(prefix, n_hist):
    """'Last N maps' with the real count (fewer when the player has fewer maps in the window)."""
    cap = RECENT_MAPS if prefix == 'recent_' else PLAYER_MAPS
    n = min(cap, int(n_hist)) if _num(n_hist) else None
    if n is None:
        return 'Recent maps' if prefix == 'recent_' else 'Player history'
    return f'Last {n} map' if n == 1 else f'Last {n} maps'


def describe(key, v, n_hist=None):
    """(label, value text) of one engine input in plain words. n_hist: the forecast's own sample_maps (the real window)."""
    if key in SPECIAL:
        label, metric = SPECIAL[key]
        if metric == 'role':
            return label, ROLE_NAMES.get(int(v), str(v)) if _num(v) else str(v)
        if metric == 'gold_diff':
            return label, f'{v:+,.0f}'
        return label, _metric_text(metric, v)
    for prefix, head in PREFIXES:
        if key.startswith(prefix):
            metric = key[len(prefix):]
            if prefix in ('player_', 'recent_'):
                head = _window(prefix, n_hist)
            return f'{head}: {METRICS.get(metric, metric.replace("_", " "))}', _metric_text(metric, v)
    return key.replace('_', ' ').capitalize(), _metric_text(key, v)


def reasons(body, artifact, stat, n_maps):
    """The strongest measured contributions to this forecast's model mean (see module doc). [] when the body is slim (no stored
    inputs), the artifact is not the forecast's, or the recomputed mean does not reproduce the stored base projection."""
    inputs = (body.get('inputs') or {}).get('values')
    cols = STAT_COLUMNS.get(stat)
    if not isinstance(inputs, dict) or not artifact or not cols or not n_maps:
        return []
    if artifact.get('id') != (body.get('identity') or {}).get('artifact_id'):
        return []
    try:
        logs, zs = _logs(artifact, inputs)
        mean = sum(math.exp(logs[c]) for c in cols) * n_maps
        base = body.get('base_projection')
        if not _num(base) or abs(mean - base) > 1e-6 * max(1.0, abs(base)):
            return []
        coef, out = artifact['coefficients'], []
        # the player's real window: the frozen C1 basis always carries sample_maps (consumed or not)
        n_hist = ((body.get('inputs') or {}).get('c1_basis') or {}).get('sample_maps', inputs.get('sample_maps'))
        for key, (i, z) in zs.items():                        # inputs missing for this forecast are never reasons
            # that ONE input at its training median: its own term leaves the log mean, every other term stays (O(keys) total)
            alt = sum(math.exp(logs[c] - coef[1 + i][c] * z) for c in cols) * n_maps
            delta = mean - alt
            if abs(delta) < REASON_MIN:
                continue
            label, text = describe(key, inputs[key], n_hist)
            out.append({'key': key, 'label': label, 'value': text, 'effect': round(delta, 2)})
    except (KeyError, IndexError, TypeError, ValueError, OverflowError, ZeroDivisionError):
        return []
    out.sort(key=lambda r: -abs(r['effect']))
    return out[:REASONS_MAX]


# ------------------------------------------------------------------------------------------------------------ the gate

def _ledger():
    try:
        doc = json.loads((release_dir() / 'looks.json').read_text(encoding='utf-8'))
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def artifact_for(model_version, ledger):
    """The newest DOTA-REL-1 look file of this model version's cohort (owner tools write it), loaded by gradecore; None if none."""
    from gradecore import dota_policy
    looks = ledger.get(model_version) or []
    if not looks or not isinstance(looks[-1], dict) or not looks[-1].get('file'):
        return None
    name = Path(str(looks[-1]['file'])).name                 # a file name inside the release folder only
    return dota_policy.load(str(release_dir() / name))


def decide(body, ledger, memo):
    """gradecore.dota_policy.grade for one forecast (fail closed). memo: model_version -> artifact, one load per cohort."""
    from gradecore import dota_policy
    ident = body.get('identity') or {}
    mv = ident.get('model_version')
    if mv not in memo:
        memo[mv] = artifact_for(mv, ledger)
    return dota_policy.grade(body['p_over'], body['p_under'], body['p_push'], body.get('offered_sides') or [],
                             ident.get('platform'), mv, artifact=memo[mv])


# ------------------------------------------------------------------------------------------------------------ loader

# The latest forecast per offer revision, among forecasts whose frozen start is within the window: the window is read through
# the forecasts_start index and each latest row through forecasts_offer, so the append-only table is never scanned whole.
QUERY = '''SELECT f.id, f.made_at, f.body FROM forecasts f JOIN (
    SELECT platform, offer_id, revision, max(made_at) AS m FROM forecasts INDEXED BY forecasts_start WHERE start_utc >= ?
    GROUP BY platform, offer_id, revision
) l ON f.platform = l.platform AND f.offer_id = l.offer_id AND f.revision = l.revision AND f.made_at = l.m
WHERE f.start_utc >= ?'''
# dota_forecast_worker writes an append-only 'withdrawn' mark when a pass no longer forecasts an offer it forecast before
# (identity no longer proven, an input after made_at, an engine refusal): the display hides any forecast older than the mark.
WITHDRAWN_QUERY = '''SELECT platform, offer_id, revision, max(at) FROM withdrawals WHERE start_utc >= ?
GROUP BY platform, offer_id, revision'''

NOT_USED_WORDS = {'patch (game_meta)': 'Game patch', 'odds / prematch odds': 'Betting odds',
                  'DLTV 10:00 gold lead and kills': 'Team gold and kills at 10:00', 'draft': 'Draft',
                  'rankings': 'Team rankings', 'event tier': 'Event tier', 'confirmed hero': 'Confirmed hero picks',
                  'lineup stand-in flag (recorded, not a model input)': 'Stand-in status'}


def not_used(body):
    """The inputs the worker recorded as NOT consumed by this forecast (provenance.not_consumed), in plain words."""
    return [NOT_USED_WORDS.get(x, str(x)) for x in (body.get('provenance') or {}).get('not_consumed') or []]


def _ts(v):
    return datetime.fromisoformat(str(v).replace('Z', '+00:00')).astimezone(timezone.utc)


def _view(body, facts, artifact, decision, reasons_list):
    """The member view of one forecast: whitelisted fields only (no provenance, no residual counts, no release fields)."""
    from gradecore import dota_policy
    ident = body['identity']
    maps = scope_maps(ident.get('scope'))
    sides = [s for s in ('over', 'under') if s in (body.get('offered_sides') or [])]
    chances = {s: dota_policy.display_chance(decision['chances'][s]) for s in sides
               if _num((decision.get('chances') or {}).get(s))}
    lane = None
    if isinstance(facts, dict):
        lf = facts.get('lane_forecast') or {}
        lane = {'lane': (facts.get('lane') or {}).get('lane'), 'opposing_lane': (facts.get('lane') or {}).get('opposing_lane'),
                'basis': (facts.get('lane') or {}).get('basis'),
                'partners': (facts.get('lane') or {}).get('partners') or [], 'opponents': (facts.get('lane') or {}).get('opponents') or [],
                'pred_gold_diff10': lf.get('pred_gold_diff10'), 'sd_gold_diff10': lf.get('sd_gold_diff10'),
                'h2h_games': lf.get('h2h_games'), 'past': facts.get('past_lanes') or [],
                'gold_diff_consumed': bool((facts.get('consumed') or {}).get('pred_lane_gold_diff10'))}
    dltv = (body.get('dltv') or {}).get('player_id')
    identity = {k: ident.get(k) for k in ('platform', 'offer_key', 'revision', 'event_id', 'player_id', 'stat', 'scope', 'line')}
    identity['dltv_player_id'] = None if dltv in (None, '') else str(dltv)      # the DLTV player the worker's proof chain named
    view = {'identity': identity,
            'model_version': ident.get('model_version'), 'made_at': body.get('made_at'), 'start_utc': body.get('start_utc'),
            'label': decision['label'], 'explanation': decision['explanation'], 'chances': chances,
            'offered_sides': sides, 'letter': None, 'stake_units': 0.0, 'slip_ok': False,
            'policy': decision.get('policy'),
            'projection': body.get('projection'), 'median': body.get('median'), 'range80': body.get('range80'),
            'p_push': body.get('p_push'), 'p_void': body.get('p_void'), 'maps': maps,
            'reasons': reasons_list,
            'not_used': not_used(body),
            'lane': lane}
    held = None
    if decision.get('override') == dota_policy.GA_OVERRIDE and decision.get('letters'):
        held = ga_implausible(body.get('projection'), ident.get('line'), dict(decision.get('chances') or {}))
        if held:
            view['hold'] = held
    if held or not (decision.get('letters') and decision.get('letter') and decision.get('chosen_side') in sides):
        # withheld (or a letter decision the shared policy could not grade): the withheld label and explanation, as on main
        view.update(label=dota_policy.MEMBER_LABEL, explanation=dota_policy.CARD_EXPLANATION)
        return view
    dec = {s: decision['chances'][s] for s in ('over', 'under') if _num((decision.get('chances') or {}).get(s))}
    po, pu = body.get('p_over'), body.get('p_under')
    both = {'over': po / (po + pu), 'under': pu / (po + pu)} if _num(po) and _num(pu) and po + pu > 0 else dec
    dltv = body.get('dltv') or {}
    view.update(label=decision['label'], explanation='', letter=decision['letter'], stake_units=float(decision['stake_units'] or 0.0),
                slip_ok=bool(decision.get('slip_ok')), chosen_side=decision['chosen_side'],
                chosen_p=dota_policy.display_chance(decision['chosen_p']),
                # private (never on the board body or the card, see board_block / workspace_dota.line_doc): the model's decided
                # chance of BOTH sides (offer_sides reads them on an Over-only line), the forecast id and what slip settlement needs
                decided={k: dota_policy.display_chance(v) for k, v in both.items() if _num(v)},
                forecast_id=body.get('id'), override=decision.get('override'),
                settle={'series_id': dltv.get('series_id'), 'dltv_player_id': dltv.get('player_id'),
                        'graded_by': body.get('graded_by'), 'stat': stat_key(ident.get('stat')),
                        'scope': 'maps_' + '_'.join(map(str, maps)) if maps else None, 'scoped_maps': len(maps),
                        'start_utc': body.get('start_utc')})
    return view


# what a lettered view adds (dota-grades-on-1211); never on the board body or the card
_LETTER_KEYS = ('chosen_side', 'chosen_p', 'decided', 'forecast_id', 'override', 'settle')


def load(path, now=None, cache=None):
    """-> (index, stats). index: (platform, offer_key, revision) -> member view of the latest forecast for that revision, unless
    the worker withdrew that revision after it. cache: forecast id -> reasons, carried across reloads (a forecast is frozen, so its
    reasons never change; only new forecasts are computed). The frozen start is NOT a filter here: a rescheduled match keeps its
    forecast, and estimate_for checks the row's CURRENT start."""
    now = datetime.now(timezone.utc) if now is None else now
    cache = {} if cache is None else cache
    stats = {'rows': 0, 'indexed': 0, 'errors': 0, 'reasons': 0, 'lane': 0, 'policy_letters': 0, 'withdrawn': 0,
             'reasons_computed': 0}
    if not path.is_file():
        stats['missing'] = True
        return {}, stats
    con = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=1)
    try:
        con.execute('PRAGMA query_only=ON')
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        # start_utc is an ISO text with the platform's offset: compare a date two days back (any offset is within it)
        since = (now - timedelta(days=2)).date().isoformat()
        rows = con.execute(QUERY, (since, since)).fetchall()
        withdrawn = {}
        if 'withdrawals' in tables:
            for platform, offer_id, revision, at in con.execute(WITHDRAWN_QUERY, (since,)):
                withdrawn[(platform, offer_id, revision)] = at
        bodies = []
        for fid, made, b in rows:
            body = json.loads(b)
            ident = body.get('identity') or {}
            at = withdrawn.get((ident.get('platform'), ident.get('offer_id'), ident.get('revision')))
            if at is not None and _ts(at) > _ts(made):
                stats['withdrawn'] += 1
                continue
            bodies.append(body)
        stats['rows'] = len(rows)
        ids = sorted({(b.get('identity') or {}).get('artifact_id') for b in bodies} - {None})
        arts = {}
        for i in range(0, len(ids), 400):
            chunk = ids[i:i + 400]
            q = 'SELECT artifact_id, body FROM models WHERE artifact_id IN (%s)' % ','.join('?' * len(chunk))
            for aid, ab in con.execute(q, chunk):
                arts[aid] = (json.loads(ab) or {}).get('artifact')
        facts = {}
        if 'card_facts' in tables and bodies:
            want = [b['id'] for b in bodies if b.get('id')]
            for i in range(0, len(want), 400):
                chunk = want[i:i + 400]
                q = 'SELECT forecast_id, body FROM card_facts WHERE forecast_id IN (%s)' % ','.join('?' * len(chunk))
                for fid, fb in con.execute(q, chunk):
                    facts[fid] = json.loads(fb)
    finally:
        con.close()
    ledger, memo, index, keep = _ledger(), {}, {}, {}
    for b in bodies:
        try:
            ident = b['identity']
            decision = decide(b, ledger, memo)
            # a promoted cohort is counted for the owner only: member letters / stakes / slips are not wired (module doc)
            stats['policy_letters'] += bool(decision.get('letters'))
            fid = b.get('id')
            if fid in cache:
                rs = cache[fid]
            else:
                art = arts.get(ident.get('artifact_id'))
                rs = reasons(b, art, stat_key(ident.get('stat')), len(scope_maps(ident.get('scope')))) if art else []
                stats['reasons_computed'] += 1
            keep[fid] = rs
            view = _view(b, facts.get(fid), arts.get(ident.get('artifact_id')), decision, rs)
            index[(ident['platform'], ident['offer_key'], ident['revision'])] = view
            stats['reasons'] += bool(view['reasons'])
            stats['lane'] += bool(view['lane'])
        except Exception:
            stats['errors'] += 1
    cache.clear()
    cache.update(keep)                  # only the forecasts still indexed: the cache never outgrows the two-day window
    stats['indexed'] = len(index)
    return index, stats


def letters_published():
    """True when the forecasts in memory carry letters now (a model change ends the owner's switch, which names one exact version).
    Memory only: False until the first member board read after a start."""
    with _LOCK:
        return bool(show_enabled() and (_S.get('stats') or {}).get('policy_letters'))


def _refresh(gen):
    _pass_refresh()                         # every CHECK_S, also when the journal did not change (a stopped worker changes nothing)
    try:
        path = journal_path()
        key = _file_key(path)
        with _LOCK:
            same = key == _S['key']
        if same:
            return
        with _LOCK:
            cache = dict(_S['reasons'])
        index, stats = load(path, cache=cache)
        with _LOCK:
            if gen == _S['gen']:
                _S.update(key=key, index=index, stats=stats, loaded_at=time.time(), error=None, reasons=cache)
    except Exception as e:
        with _LOCK:
            if gen == _S['gen']:
                _S['error'] = type(e).__name__          # the last good index stays
    finally:
        with _LOCK:
            if gen == _S['gen']:
                _S['busy'] = 0.0


def platform_fresh(platform, now_ts=None):
    """audit-1215 #19 (SCOUT_AUDIT1215_DOTAPLAT, default off): the worker's last successful pass that actually LISTED this platform
    is within esports_stale.DOTA_PASS_MAX_AGE_S. A pass can succeed while one platform's capture read is too old to list (that
    platform's offers are then neither re-checked nor withdrawn). Flag off, or a status without the per-platform clock: True (the
    global ok_at gate in current() alone, as before)."""
    if os.environ.get(PLATFORM_CLOCK_FLAG, '0').strip().lower() not in ('1', 'true', 'on', 'yes'):
        return True
    by = _pass().get('ok_at_by_platform')
    if not isinstance(by, dict):
        return True
    import esports_stale
    return esports_stale.fresh(by.get(platform), esports_stale.DOTA_PASS_MAX_AGE_S,
                               esports_stale.clock() if now_ts is None else now_ts)


def current(now=None):
    """(index, loading) from memory. Starts at most one background load per CHECK_S; loading is True only until the first load
    after a start finishes (the board then asks for a short rebuild). Never reads the file on the caller's thread."""
    if not show_enabled():
        return {}, False
    now = time.time() if now is None else now
    with _LOCK:
        busy = bool(_S['busy']) and now - _S['busy'] < BUSY_MAX
        start = not busy and now - _S['checked'] >= CHECK_S
        if start:
            _S['gen'] += 1
            _S.update(busy=now, checked=now)
            gen = _S['gen']
        index, first = _S['index'], _S['loaded_at'] is None
    if start:
        threading.Thread(target=_refresh, args=(gen,), daemon=True, name='dota-estimates').start()
    if index and not forecasts_fresh():
        index = {}                          # es-stale-1211: no successful pass within its limit - nothing is handed out
    return index, first and (start or busy)


def publication_clock():
    """Last completed index swap and active read start, without polling disk."""
    with _LOCK:
        return _S["loaded_at"], _S["busy"]


def ready():
    """True once a forecast load has completed in this process (or estimates are off). dota-coldstart-1211: until then the board
    holds back every row a forecast would decide (transient-failure rule: a cold start never shows a lettered line as ungraded)."""
    if not show_enabled():
        return True
    with _LOCK:
        return _S['loaded_at'] is not None


def status():
    with _LOCK:
        return {'loaded_at': _S['loaded_at'], 'stats': dict(_S['stats']), 'error': _S['error'], 'indexed': len(_S['index']),
                'identity_conflicts': _S['conflicts'], 'pass_ok_at': (_S['pass'] or {}).get('ok_at')}


def count_conflict():
    """An estimate withheld because the card's DLTV player differs from the forecast's (owner status only)."""
    with _LOCK:
        _S['conflicts'] += 1


def estimate_for(rec, index, now=None):
    """The member view for one board row, or None: the exact offer revision and the same event / player / stat / scope / line,
    the row not stale, its match not started (the row's CURRENT start: a reschedule moves it), the forecast made before that
    start, at least one offered side with a chance. Only the row's offered sides keep a chance."""
    if not index or rec.get('stale'):
        return None
    o = rec['offer']
    if not platform_fresh(o.get('platform')):
        return None
    view = index.get((o['platform'], o['offer_id'], o['revision']))
    if not view:
        return None
    ident = view['identity']
    if (ident.get('event_id'), ident.get('player_id'), ident.get('stat'), ident.get('scope')) != (
            rec['event']['id'], rec['player']['id'], rec['market']['stat'], rec['market']['period']):
        return None
    try:
        if float(ident.get('line')) != float(o['line']):
            return None
        start = _ts(rec['event']['start_utc'])
        now = datetime.now(timezone.utc) if now is None else now
        if start <= now or _ts(view['made_at']) >= start:
            return None
    except (TypeError, ValueError, KeyError):
        return None
    offered = [s for s in ('over', 'under') if (o.get(s) or {}).get('offered')]
    chances = {s: p for s, p in view['chances'].items() if s in offered}
    if not chances:
        return None
    return {**view, 'chances': chances, 'offered_sides': [s for s in view['offered_sides'] if s in offered]}


def identity_conflict(est, dltv_id):
    """True when the card's DLTV player (dltv_id: the row's history entry) is known and is not the player the forecast was
    made for. Then neither the estimate nor that player data is shown on the card."""
    if est is None or dltv_id in (None, ''):
        return False
    mine = (est.get('identity') or {}).get('dltv_player_id')
    return mine is not None and str(dltv_id) != str(mine)


def board_block(est):
    """The small part the board body carries (700 members read it): label and numbers, no reasons, no lane, no inputs."""
    return {k: est[k] for k in ('label', 'explanation', 'chances', 'projection', 'median', 'range80', 'p_push', 'p_void', 'made_at')}


def settlement_status(platform, **kw):
    """Dota slip settlement (workspace_dota.leg_result) through this module's one gradecore boundary, gradecore.dota_policy."""
    from gradecore import dota_policy
    return dota_policy.settlement_status(platform, **kw)
