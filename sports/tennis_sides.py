"""tennis-sides-1: a joint win model (C3) and its average with the live chance (C6) for tennis singles lines.

Frozen protocol 111b3450 (cs2_scout_ops/logs/proj_1217/tennis_build/PROTOCOL_tennis-sides-1.md), fitted 2026-12-17 on settled lines
of Nov 18 - Dec 16. Win rate on 3,530 walk-forward props: live 57.5%, C3 62.2%, C6 60.2%. Those rows had been looked at before, so
this is not a confirmation: that can only come from matches that start after the protocol's time.

SCOUT_TENNIS_SIDES
  0          nothing is computed, stored or shown.
  shadow     (the default since 2026-12-17) each NEW forecast is stored with its C3 and C6 chance, the live chance, both payouts and the version (RECORD). No member
             field, stored side, settlement value or px-1 value changes.
  c6 / c3    that chance replaces the live one in the forecast, before px-1 and the reliability holds. The stored side is the one
             members see (settlement and the record read it); the live values stay beside it (LIVE). px-1 is skipped: it was fitted on
             the live chance. The 65% / 85% holds read the new chance. A side the projection does not support is "No lean", the
             NBA / NFL rule (board_view.lean_of): no letter, and the line is not published.

The chance is computed once, in the run that issues the forecast, from what the store held then; later runs never change it. Anything
missing or broken (artifact, history still being read, one side offered, alternate line, best of five, doubles) keeps the live value.
"""
from contextlib import closing
from functools import lru_cache
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import time

from .contracts import parse_utc

VERSION = 'tennis-sides-1'
ARTIFACT = Path(__file__).with_name('tennis_sides_1.json')
ARTIFACT_SHA256 = '850e2a6ebc658c6ea91e8c2adcbb7c7f046a434f17e9cb9c4d2b5246c3091654'
RECORD, LIVE = 'tennis_sides', 'tennis_sides_live'     # payload keys; each stays under the 1,024 bytes slim() keeps
MARK = VERSION + ':'                                   # value of the 'px' key on a served forecast (expansion_px leaves those alone)
INPUTS = ('lp', 'gap', 'line', 'h5', 'ha', 'lhn', 'lsam', 'thin', 'move', 'odiff', 'ohas', 'altup', 'altdn', 'ahead',
          'opp', 'ophas', 'opl', 'swme', 'swop', 'bo5')
REVIEW_LAG_S = 24 * 3600                               # a result counts from known_at + this (protocol bound)
PP_LABELLED = '2026-11-21T13:27'                       # earlier PrizePicks rows did not name alternate lines
OLD_MODELS = ('expansion-count-predictive-v1', 'doubles-1')
ALTERNATE = 'chance_payout_unknown'
HISTORY_DB = 'tennis-sides.db'                         # a cache of settled results per player, rebuilt from the reviews if deleted
SYNC_S, SYNC_REVIEWS = 0.6, 1500


def mode():
    m = os.environ.get('SCOUT_TENNIS_SIDES', '').strip().lower() or 'shadow'
    return m if m in ('shadow', 'c6', 'c3') else ''


@lru_cache(maxsize=2)
def _load(path, stamp):
    raw = Path(path).read_bytes().replace(b'\r\n', b'\n')
    if hashlib.sha256(raw).hexdigest() != ARTIFACT_SHA256:
        return None
    a = json.loads(raw)
    return a if a['version'] == VERSION and set(a['inputs']) == set(INPUTS) else None


def artifact():
    """The committed coefficients, or None when the file is missing or is not the reviewed one."""
    try:
        return _load(str(ARTIFACT), ARTIFACT.stat().st_mtime_ns)
    except (OSError, ValueError, KeyError, TypeError):
        return None


# ------------------------------------------------------------------------------------------------ the model (pure)
def logit(p):
    p = min(.995, max(.005, p))
    return math.log(p / (1 - p))


def sigmoid(z):
    return 1 / (1 + math.exp(-z)) if z >= 0 else math.exp(z) / (1 + math.exp(z))


def over(r):
    """No-push chance of the Over."""
    return r['p_over'] / (r['p_over'] + r['p_under'])


def chances(art, x, group):
    """(C3, C6) no-push chances of the Over."""
    z = art['intercept'] + sum(art['inputs'][k] * x[k] for k in INPUTS)
    a, b, c = art['groups'].get(group, (0., 0., 0.))
    z += a + b * x['lp'] + c * x['line']
    return sigmoid(z), sigmoid((z + x['lp']) / 2)


def usable(r, cut):
    """A saved row an input may read: PrizePicks / Underdog, a current model, both chances, made before its start and by `cut`."""
    return (r['platform'] in ('prizepicks', 'underdog') and r['model_version'] not in OLD_MODELS
            and r['p_over'] is not None and r['p_under'] is not None and r['p_over'] + r['p_under'] > 0
            and parse_utc(r['made_at']) < parse_utc(r['start']) and parse_utc(r['made_at']) <= cut)


def one_sided(r):
    return r['platform'] == 'underdog' and r['p_side'] < .5


def standard(r):
    return (r['letter_basis'] != ALTERNATE and not one_sided(r)
            and not (r['platform'] == 'prizepicks' and r['made_at'] < PP_LABELLED))


def current(rows):
    """A prop's row now: PrizePicks before Underdog, newest, then nearest 50%, then the lower line. None: no row, or exactly 50%."""
    for app in ('prizepicks', 'underdog'):
        mine = [r for r in rows if r['platform'] == app]
        good = [r for r in mine if standard(r)]
        if not good or any(one_sided(r) for r in mine):
            continue
        newest = max(r['made_at'] for r in good)
        best = min((r for r in good if r['made_at'] == newest), key=lambda r: (abs(r['p_over'] - r['p_under']), r['line']))
        return best if best['p_over'] != best['p_under'] else None
    return None


def features(f, rows, results):
    """The protocol's inputs of forecast `f`. rows: saved rows of its match, oldest first. results: the player's settled props of this
    stat and period as (event, start, known_at, written, actual). Nothing after f's own made_at is read."""
    cut, line = parse_utc(f['made_at']), float(f['line'])
    scale = max(line, 1.) ** .5
    props = {}
    for r in rows:
        if usable(r, cut):
            props.setdefault((r['stat'], r['scope']), {}).setdefault(r['player_id'], []).append(r)

    def mine(stat, scope):
        return current(props.get((stat, scope), {}).get(f['player_id'], []))

    def theirs(stat, scope):
        found = [current(v) for p, v in sorted(props.get((stat, scope), {}).items()) if p != f['player_id']]
        return next((r for r in found if r), None)

    own = props.get((f['stat'], f['scope']), {}).get(f['player_id'], [])
    app = [r for r in own if r['platform'] == f['platform'] and standard(r)]
    first = min(app, key=lambda r: r['made_at'])['line'] if app else line
    other = [r for r in own if r['platform'] != f['platform'] and r['letter_basis'] is None]
    other = max(other, key=lambda r: r['made_at'])['line'] if other else None
    alternates = {r['line'] for r in own if r['letter_basis'] is not None}
    opponent = theirs(f['stat'], f['scope'])
    sets_me, sets_opponent = mine('sets_won', 'full_game'), theirs('sets_won', 'full_game')
    past = sorted((parse_utc(start), parse_utc(known), event, actual) for event, start, known, written, actual in results
                  if event != f['event_id'] and (cut - parse_utc(known)).total_seconds() >= REVIEW_LAG_S
                  and parse_utc(written) <= cut)
    past = [p[3] for p in past]

    def share(values, prior):
        wins = sum((a > line) + .5 * (a == line) for a in values)
        return (wins + prior * .5) / (len(values) + prior) - .5

    return {
        'lp': logit(over(f)), 'gap': (f['projection'] - line) / scale, 'line': line ** .5,
        'h5': share(past[-5:], 2), 'ha': share(past, 4), 'lhn': math.log1p(len(past)),
        'lsam': math.log1p(f['sample'] or 0), 'thin': float(bool(f['thin'])),
        'move': (line - first) / scale,
        'odiff': 0. if other is None else (other - line) / scale, 'ohas': float(other is not None),
        'altup': float(min(4, sum(a > line for a in alternates))), 'altdn': float(min(4, sum(a < line for a in alternates))),
        'ahead': min(48., (parse_utc(f['start']) - cut).total_seconds() / 3600),
        'opp': logit(over(opponent)) if opponent else 0., 'ophas': float(opponent is not None),
        'opl': (opponent['line'] - line) / scale if opponent else 0.,
        'swme': logit(over(sets_me)) if sets_me else 0., 'swop': logit(over(sets_opponent)) if sets_opponent else 0.,
        'bo5': float(f['best_of'] == 5)}


# ------------------------------------------------------------------------------------------------ reads
_FIELDS = ('platform', 'identity.player_id', 'stat', 'scope', 'line', 'p_over', 'p_under', 'p_side', 'letter_basis', 'model_version',
           'made_at', 'start')
_PATHS = ','.join(f"'$.{k}'" for k in (*_FIELDS, LIVE))


def match_rows(c, matches):
    """{event_id: saved rows, oldest first} of these (competition, event_id) matches: one read through the forecast_events index. A served
    row is read at its live values, the ones the model was fitted on."""
    out = {}
    for eid, raw in c.execute(f"""SELECT f.event_id, json_extract(f.payload,{_PATHS}) FROM json_each(?) e
            CROSS JOIN forecasts f INDEXED BY forecast_events
            ON f.competition=json_extract(e.value,'$[0]') AND f.event_id=json_extract(e.value,'$[1]') ORDER BY f.rowid""",
                              (json.dumps(sorted(matches)),)):
        *values, old = json.loads(raw)
        row = dict(zip(('platform', 'player_id', *_FIELDS[2:]), values))
        if old:
            row.update({k: None for k in old['added'] if k in row}, **{k: v for k, v in old['was'].items() if k in row})
        out.setdefault(eid, []).append(row)
    return out


def history_store(directory):
    h = sqlite3.connect(Path(directory) / HISTORY_DB, timeout=1)
    h.execute('PRAGMA journal_mode=WAL')
    h.execute('''CREATE TABLE IF NOT EXISTS results(player TEXT, stat TEXT, scope TEXT, event TEXT, start TEXT, known_at TEXT,
                 written TEXT, actual REAL, PRIMARY KEY(player,stat,scope,event)) WITHOUT ROWID''')
    h.execute('CREATE TABLE IF NOT EXISTS position(one INTEGER PRIMARY KEY CHECK(one=1), review INTEGER)')
    return h


def sync(c, h, budget_s=SYNC_S):
    """Bring the per-player results up to the newest review. Each changed match is rebuilt whole from its forecasts' latest reviews,
    keeping the earliest known result of a prop. -> True when nothing is left to read."""
    end = time.monotonic() + budget_s
    last = c.execute('SELECT COALESCE(MAX(rowid),0) FROM reviews').fetchone()[0]
    at = h.execute('SELECT review FROM position').fetchone()
    at = at[0] if at else 0
    if at > last:                       # the forecast store was replaced: start again
        h.execute('DELETE FROM results')
        at = 0
    while at < last:
        if time.monotonic() >= end:
            return False
        new = c.execute('SELECT rowid, forecast_id FROM reviews WHERE rowid>? ORDER BY rowid LIMIT ?', (at, SYNC_REVIEWS)).fetchall()
        matches = c.execute('''SELECT DISTINCT f.competition, f.event_id FROM json_each(?) e CROSS JOIN forecasts f ON f.id=e.value''',
                            (json.dumps([r[1] for r in new]),)).fetchall()
        best, seen = {}, set()
        for fid, eid, start, raw, written, review in c.execute("""SELECT f.id, f.event_id, f.start,
                    json_extract(f.payload,'$.identity.player_id','$.stat','$.scope'), r.made_at, r.payload
                FROM json_each(?) e CROSS JOIN forecasts f INDEXED BY forecast_events
                  ON f.competition=json_extract(e.value,'$[0]') AND f.event_id=json_extract(e.value,'$[1]')
                JOIN reviews r ON r.rowid=(SELECT MAX(x.rowid) FROM reviews x INDEXED BY reviews_forecast WHERE x.forecast_id=f.id)
                ORDER BY f.rowid""", (json.dumps([[m[0], m[1]] for m in matches]),)):
            v, key = json.loads(review), (*json.loads(raw), eid)
            seen.add(key)                       # a correction that takes a result away removes it here too
            if v.get('actual') is None or v.get('outcome') not in ('over', 'under', 'push'):
                continue
            if key[0] and (key not in best or v['known_at'] < best[key][1]):
                best[key] = (start, v['known_at'], written, float(v['actual']))
        with h:
            h.executemany('DELETE FROM results WHERE (player,stat,scope,event) IN (VALUES (?,?,?,?))', list(seen))
            h.executemany('INSERT INTO results VALUES (?,?,?,?,?,?,?,?)', [(*k, *v) for k, v in best.items()])
            h.execute('INSERT OR REPLACE INTO position VALUES (1,?)', (new[-1][0],))
        at = new[-1][0]
    return True


def past_results(h, keys):
    """{(player, stat, scope): [(event, start, known_at, written, actual)]}: one keyed read."""
    out = {}
    for p, s, sc, *rest in h.execute('''SELECT r.player, r.stat, r.scope, r.event, r.start, r.known_at, r.written, r.actual
            FROM json_each(?) e CROSS JOIN results r ON r.player=json_extract(e.value,'$[0]') AND r.stat=json_extract(e.value,'$[1]')
            AND r.scope=json_extract(e.value,'$[2]')''', (json.dumps(sorted(keys)),)):
        out.setdefault((p, s, sc), []).append(tuple(rest))
    return out


# ------------------------------------------------------------------------------------------------ one publish run
def _row(f):
    """The fields features() reads, from a saved forecast."""
    return {'event_id': f['identity']['event_id'], 'player_id': f['identity']['player_id'], 'thin': f.get('thin_model'),
            'best_of': (f.get('context_used') or {}).get('best_of'),
            **{k: f.get(k) for k in ('platform', 'stat', 'scope', 'line', 'projection', 'sample', 'p_over', 'p_under', 'made_at', 'start')}}


def tested(offer, f):
    """The lines the protocol scored. Everything else keeps the live chance."""
    return (f['platform'] in ('prizepicks', 'underdog') and {'over', 'under'} <= set(offer.get('sides') or {})
            and f.get('letter_basis') != ALTERNATE and not f.get('doubles_model') and f['p_over'] != f['p_under']
            and (f.get('context_used') or {}).get('best_of') != 5)


def regrade(fc, offer, fact, f, q):
    """`f` at the no-push Over chance q: side, chances and letter by make_forecast's own rules, the rest of the forecast as it is."""
    live = 1 - f['p_push']
    side = 'over' if q > .5 else 'under' if q < .5 else f['side']
    p = q if side == 'over' else 1 - q
    g = fc.policy.grade(p, offer['platform'], offer.get('variant') or 'unknown', multiplier=offer['sides'][side].get('multiplier'))
    if g.letter is None:
        return None
    out = {k: v for k, v in f.items() if k not in ('lean_cap', 'letter_basis', 'ud_chance')}
    out.update(p_over=live * q, p_under=live * (1 - q), side=side, p_side=p, grade=g.letter, grade_policy=g.policy,
               grade_reason=list(g.reasons), units=None if not (f.get('component_model') or f.get('thin_model')) else 0.)
    if offer['platform'] == 'underdog' and fc.ud_chance_letter_on():
        letter = fc.policy.letter_for(p)
        if letter != out['grade']:
            out.update(grade=letter, letter_basis='chance_payout_agnostic', ud_chance={'version': fc.UD_CHANCE_VERSION, 'policy_letter': g.letter})
    thin = f.get('thin_model') or {}
    if thin.get('tier') == 'failed' and fc.tennis_thin_cap_on() and out['grade'] not in (None, fc.policy.LEAN):
        out.update(lean_cap={'version': fc.TENNIS_CAP_VERSION, 'model_letter': out['grade']}, grade=fc.policy.LEAN,
                   grade_reason=[*out['grade_reason'], 'Lean: fewer than 5 past matches at this stat.'])
    from . import expansion_elig
    out = expansion_elig.apply(out, f, fact, fc.forecast_inputs(), fc.MIN_GAMES)
    if fc.PAYOUT_CAPTURE_KEY in f:
        out[fc.PAYOUT_CAPTURE_KEY] = fc.offered_payout(offer, out)
    return out


def serve(fc, offer, fact, f, q, which):
    """The forecast as members get it, with every replaced live value in LIVE. None: the letter rules give no letter."""
    out = regrade(fc, offer, fact, f, q)
    if out is None:
        return None
    from .board_view import lean_of
    if lean_of(q, 1 - q, f['projection'], float(f['line'])) != out['side']:
        out.update(grade=None, units=None, grade_reason=['No lean: the projection is not on this side of the line.'])
        out.pop('lean_cap', None)
    out['px'] = MARK + which
    out[LIVE] = {'was': {k: f[k] for k in f if out.get(k) != f[k] or k not in out}, 'added': [k for k in out if k not in f]}
    return out


def live_view(f):
    """A served forecast with its live values put back."""
    old = f.get(LIVE)
    if not old:
        return f
    return {**{k: v for k, v in f.items() if k not in old['added'] and k != LIVE}, **old['was']}


def _member(f, which):
    """One published entry: the served chance while this mode is on, else the live one. None: no lean, not published."""
    if RECORD not in f and LIVE not in f:
        return f
    if f.get('px') != MARK + which or not which:
        f = live_view(f)
    elif f['grade'] is None:
        return None
    # LIVE stays on a served entry so a later run can put it back without a read (member routes name their own fields)
    return {k: v for k, v in f.items() if k not in (RECORD, 'inputs', 'offered_payout')}


def _issue(fc, c, art, now, entries, offers, facts, m, counts):
    """Compute and store the record of every forecast this run issued. -> {offer key: stored payload}."""
    new = {}
    for key, f in entries.items():
        offer = offers.get(key)
        if f.get('made_at') == now and RECORD not in f and offer is not None:
            if tested(offer, f):
                new[key] = f
            else:
                counts['sides_untested'] = counts.get('sides_untested', 0) + 1
    with closing(history_store(fc.boards.root('tennis'))) as h:
        if not sync(c, h):
            counts['sides_history_building'] = len(new)
            return {}
        if not new:
            return {}
        results = past_results(h, {(f['identity']['player_id'], f['stat'], f['scope']) for f in new.values()})
    matches = match_rows(c, {(f['identity']['competition'], f['identity']['event_id']) for f in new.values()})
    payloads = dict(c.execute('SELECT f.id, f.payload FROM json_each(?) e CROSS JOIN forecasts f ON f.id=e.value',
                              (json.dumps([f['id'] for f in new.values()]),)).fetchall())
    out = {}
    for key, f in new.items():
        offer, r = offers[key], _row(f)
        x = features(r, matches.get(r['event_id'], []), results.get((r['player_id'], r['stat'], r['scope']), []))
        c3, c6 = chances(art, x, f"{r['stat']}|{r['scope']}")
        if not (math.isfinite(c3) and math.isfinite(c6)):
            continue
        saved = json.loads(payloads[f['id']])
        record = {'version': VERSION, 'artifact': ARTIFACT_SHA256[:12], 'mode': m, 'c3': c3, 'c6': c6, 'live': over(f),
                  'payout': {s: offer['sides'][s].get('multiplier') for s in ('over', 'under')}, 'x': [round(x[k], 5) for k in INPUTS]}
        if m in ('c6', 'c3'):
            served = serve(fc, offer, facts(offer), saved, c6 if m == 'c6' else c3, m)
            if served is not None:
                saved = served
                counts['sides_no_lean'] = counts.get('sides_no_lean', 0) + (served['grade'] is None)
        out[key] = {**saved, RECORD: record}
    c.execute('SAVEPOINT tennis_sides')
    try:
        c.executemany('UPDATE forecasts SET payload=? WHERE id=?', [(fc.encode(v), v['id']) for v in out.values()])
    except Exception:
        c.execute('ROLLBACK TO tennis_sides')
        raise
    finally:
        c.execute('RELEASE tennis_sides')
    counts['sides_recorded'] = len(out)
    return out


def second_pass(fc, c, entries, offers, facts, now, counts):
    """publish()'s hook, after every forecast of the run is saved and before the commit. Flag off and no earlier record: `entries`
    itself. A failure leaves every entry on its live values."""
    m = mode()
    if m:
        started = time.monotonic()
        try:
            art = artifact()
            if art is None:
                m = ''
                counts['sides_artifact'] = 1
            else:
                by_key = {fc.offer_key(o): o for o in offers}
                entries = {**entries, **_issue(fc, c, art, now, entries, by_key, facts, m, counts)}
        except Exception as e:          # noqa: BLE001 - this pass never blocks the grades
            m = ''
            counts['sides_error_' + type(e).__name__] = 1
        counts['sides_ms'] = round((time.monotonic() - started) * 1000)
    return current_mode(entries, m)


def current_mode(entries, m=None):
    """Publication entries under the flag as it is now (also the ones carried from an earlier publication)."""
    m = mode() if m is None else m
    which = m if m in ('c6', 'c3') else ''
    if not any(RECORD in f or LIVE in f for f in entries.values()):
        return entries
    out = {k: _member(f, which) for k, f in entries.items()}
    return {k: f for k, f in out.items() if f is not None}
