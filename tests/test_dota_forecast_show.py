"""Dota model estimates on the member board and cards (dota_estimates + workspace_dota, SCOUT_DOTA_FORECAST_SHOW, default off).

End to end on the real engine: the capture worker (dota_forecast_worker) forecasts an Underdog offer captured through the board's
own parse; the member board reads that journal through dota_estimates' in-memory index. Checks: flag off = today's board and
cards byte for byte (against origin/main 3a4f4470's own modules, vendored); the exact offer revision only; offered sides only;
the gradecore Dota policy decides the label (fail closed: no letter, no stake, no pick, slip_ok False, scout fields empty even
if a cohort were promoted); reasons are the forecast's own consumed inputs with their measured effect; the build never opens
SQLite; a missing journal is never created. No network, no database."""
import copy
import importlib.util
import json
import math
import sqlite3
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import dota_capture as cap
import dota_estimates as est
import dota_forecast_worker as w
import dota_history
import dota_underdog as du
import workspace_dota as d
from gradecore import dota_policy
from tests import test_dota_forecast_worker as wt
from tests.test_workspace_dota import feed
from tests.test_workspace_dota_ud import isolated, join_ud_threads, one_line, ud_loaded  # noqa: F401 (autouse fixture)

EXPLANATION = ("Dota predictions are being evaluated against upcoming match results. "
               "Letter grades and stakes are not available yet.")
MAIN = Path(__file__).parent / 'fixtures' / 'dota_main_3a4f4470'
PICK_FIELDS = ('side', 'p_side', 'p_over', 'p_under', 'grade', 'units', 'projection', 'range80', 'p_push')


def ud_body(line='4.5', name='11', start=None, choices=(('higher', 'active'),), stat=('kills_on_maps_1_2', 'Kills on Maps 1+2')):
    body = one_line(name=name, start=(start or wt.START).isoformat(), choices=choices, stat=stat)
    body['over_under_lines'][0]['stat_value'] = line
    body['games'][0]['full_team_names_title'] = 'Alpha vs Beta'        # away T1 = Alpha (the player's team), home T2 = Beta
    return body


def captured_pass(body):
    """Capture the Underdog body exactly as production does (dota_capture.extract_ud = the board's own parse + normalize),
    then one real forecast pass (synthetic maps / fixture of the worker tests)."""
    now = time.time()
    states = cap.extract_ud(body, du.stamp(now), now)
    con = cap.lines_db()
    cap.record_read(con, 'underdog', datetime.now(timezone.utc).isoformat(), states, prev_digest=cap.last_digest(con, 'underdog'))
    con.close()
    return wt.run()


def board_rows(body):
    now = time.time()
    return d.ud_normalize(du.parse(body, now), du.stamp(now))


@pytest.fixture(scope='module')
def journal(tmp_path_factory):
    """One real pass: Over-only kills offer '11' (Maps 1-2, 4.5) and a two-sided offer for '12' (Under offered too)."""
    import os
    root = tmp_path_factory.mktemp('show')
    old = {k: os.environ.get(k) for k in ('DOTA_FORECAST_DIR', 'DOTA_HEAVY_LOCK')}
    os.environ['DOTA_FORECAST_DIR'] = str(root / 'forecast')
    os.environ['DOTA_HEAVY_LOCK'] = str(root / 'heavy.lock')      # never the machine's real learning-cycle lock
    try:
        a = ud_body()
        b = ud_body(name='12', line='2.5', choices=(('higher', 'active'), ('lower', 'active')))
        b['over_under_lines'][0]['id'] = 'L9'
        b['over_under_lines'][0]['over_under']['id'] = 'OU9'
        b['appearances'][0].update(id='A9', player_id='P9')
        b['over_under_lines'][0]['over_under']['appearance_stat']['appearance_id'] = 'A9'
        b['players'][0]['id'] = 'P9'
        body = copy.deepcopy(a)
        for k in ('over_under_lines', 'appearances', 'players'):
            body[k] += b[k]
        st = captured_pass(body)
        return {'dir': root / 'forecast', 'body': body, 'pass': st}
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


@pytest.fixture
def show(monkeypatch, journal, tmp_path):
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_SHOW', '1')
    monkeypatch.setenv('DOTA_FORECAST_DIR', str(journal['dir']))
    monkeypatch.setenv('DOTA_RELEASE_DIR', str(tmp_path / 'release'))
    monkeypatch.delenv(dota_policy.PROMOTE_ENV, raising=False)
    est.reset()
    yield journal
    est.reset()


def loaded_index(journal):
    index, stats = est.load(journal['dir'] / 'forecasts.db')
    assert stats['errors'] == 0, stats
    return index


def build_with(monkeypatch, body, index):
    """The member board build (PrizePicks down, this Underdog body) with the estimate index already in memory."""
    monkeypatch.setattr(dota_history, 'board', lambda max_age=0: (_ for _ in ()).throw(OSError('pp down')))
    monkeypatch.setattr(dota_history, 'read', lambda rows: {})
    monkeypatch.setattr(est, 'current', lambda now=None: (index, False))
    monkeypatch.setitem(est._S, 'loaded_at', time.time())      # a load has completed (dota-coldstart-1211: else rows are held)
    ud_loaded(body)
    st, raw = d._build()
    join_ud_threads()
    return json.loads(raw)


# ------------------------------------------------------------------------------------------------------- end to end

def test_the_real_pass_forecast_reaches_its_exact_board_row(show, monkeypatch):
    assert show['pass']['written'] == 2, show['pass']
    index = loaded_index(show)
    b = build_with(monkeypatch, show['body'], index)
    recs = {r['player']['name']: r for r in b['records']}
    a, two = recs['11'], recs['12']
    for r in (a, two):
        e = r['dota_estimate']
        assert e['label'] == 'Model estimate' and e['explanation'] == EXPLANATION
        assert r['scout']['hold'] == {'short': 'Model estimate', 'reason': EXPLANATION}
        assert all(r['scout'][k] is None for k in PICK_FIELDS) and r['slip_ok'] is False
        assert 'grade' not in e and 'letter' not in e and 'units' not in e and 'reasons' not in e   # board body: numbers only
        assert e['range80'][0] <= e['median'] <= e['range80'][1] and e['projection'] > 0
    # offered sides only: the Over-only line has no Under chance at all; the two-sided line both (decided chances sum to 1)
    assert set(a['dota_estimate']['chances']) == {'over'}
    assert set(two['dota_estimate']['chances']) == {'over', 'under'}
    assert math.isclose(sum(two['dota_estimate']['chances'].values()), 1.0, abs_tol=1e-9)
    # the chance shown is the stored forecast's, conditional on a decided result (push and void separate)
    con = sqlite3.connect(str(show['dir'] / 'forecasts.db'))
    stored = {json.loads(x)['identity']['player_id']: json.loads(x) for (x,) in con.execute('SELECT body FROM forecasts')}
    con.close()
    f = stored[a['player']['id']]
    assert a['dota_estimate']['chances']['over'] == pytest.approx(f['p_over'] / (f['p_over'] + f['p_under']))
    assert a['dota_estimate']['p_push'] == f['p_push'] and a['dota_estimate']['p_void'] == f['p_void']
    g = stored[two['player']['id']]
    assert two['dota_estimate']['p_void'] == g['p_void'] and g['probabilities'] == 'conditional_on_all_scoped_maps_played'


def test_the_card_shows_reasons_lane_and_the_exact_explanation(show, monkeypatch):
    index = loaded_index(show)
    b = build_with(monkeypatch, show['body'], index)
    r = [x for x in b['records'] if x['player']['name'] == '11'][0]
    st, doc = d.line_doc(None, 'dota', 'underdog', r['offer']['offer_id'])
    assert st == 200 and doc['forecast'] is None                 # generic saved-pick readers see nothing
    e = doc['dota']['estimate']
    assert e['label'] == 'Model estimate' and e['explanation'] == EXPLANATION and set(doc['dota']) == {'estimate'}
    assert e['letter'] is None and e['stake_units'] == 0.0 and e['slip_ok'] is False and set(e['chances']) == {'over'}
    assert not {'identity', 'model_version', 'policy', 'provenance', 'inputs'} & set(e)   # no validation / internal detail
    assert e['reasons'] and all(set(x) == {'key', 'label', 'value', 'effect'} for x in e['reasons'])
    lane = e['lane']
    assert lane['lane'] == 'safe' and lane['opposing_lane'] == 'off' and lane['basis'] == 'expected_from_roles'
    assert [p['nickname'] for p in lane['partners']] == ['15'] and sorted(p['nickname'] for p in lane['opponents']) == ['23', '24']
    assert 'Team gold and kills at 10:00' in e['not_used'] and 'Confirmed hero picks' in e['not_used']
    assert set(e['not_used']) == {est.NOT_USED_WORDS[x] for x in w.NOT_CONSUMED}       # every recorded unused input, in words
    assert 'Validation' not in json.dumps(doc) and 'threshold' not in json.dumps(doc).lower()


def test_reasons_are_the_measured_effect_of_consumed_inputs(show):
    """Each reason = the model's mean for the scope minus its mean with that ONE input at the artifact's training median (the
    engine's own predict_map, numpy). Only consumed keys with a value; ranked by size. No factor is required to move it."""
    import numpy as np
    from dota_projection_fit import predict_map
    con = sqlite3.connect(str(show['dir'] / 'forecasts.db'))
    body = [json.loads(x) for (x,) in con.execute('SELECT body FROM forecasts') if json.loads(x)['identity']['scope'] == 'Maps 1-2'][0]
    art = json.loads(con.execute('SELECT body FROM models').fetchone()[0])['artifact']
    con.close()
    vals = body['inputs']['values']
    assert set(vals) <= set(art['keys'])                         # the body stores consumed inputs only
    base = predict_map(art, {'values': vals})
    assert base[0] * 2 == pytest.approx(body['base_projection'])  # kills, two maps
    rs = est.reasons(body, art, 'kills', 2)
    assert rs and [abs(x['effect']) for x in rs] == sorted((abs(x['effect']) for x in rs), reverse=True)
    for x in rs:
        i = art['keys'].index(x['key'])
        alt = predict_map(art, {'values': {**vals, x['key']: art['median'][i]}})
        assert x['effect'] == pytest.approx(round((base[0] - alt[0]) * 2, 2), abs=0.006)
        assert x['key'] in art['keys'] and isinstance(vals[x['key']], (int, float))
    # a body from another artifact, a slim body (no stored inputs) or a mean that does not reproduce: no reasons, never a guess
    assert est.reasons(body, {**art, 'id': 'other'}, 'kills', 2) == []
    assert est.reasons({k: v for k, v in body.items() if k != 'inputs'}, art, 'kills', 2) == []
    assert est.reasons({**body, 'base_projection': body['base_projection'] + 1}, art, 'kills', 2) == []
    assert np.isfinite(base).all()


def test_only_the_exact_offer_revision_gets_the_forecast(show, monkeypatch):
    index = loaded_index(show)
    moved = copy.deepcopy(show['body'])
    moved['over_under_lines'][0]['stat_value'] = '5.5'           # the line moved: a new revision, no forecast for it yet
    b = build_with(monkeypatch, moved, index)
    r = [x for x in b['records'] if x['player']['name'] == '11'][0]
    # no estimate: the row and the card stay main's (no 'No model estimate' status label: owner rule, hide rather than label)
    plain = [x for x in build_with(monkeypatch, moved, {})['records'] if x['player']['name'] == '11'][0]
    assert 'dota_estimate' not in r and r['scout']['hold'] == plain['scout']['hold']
    assert r['scout']['hold']['short'] == 'No forecast'          # dw-1211: main's sports words
    st, doc = d.line_doc(None, 'dota', 'underdog', r['offer']['offer_id'])
    assert 'dota' not in doc and 'No model estimate' not in json.dumps(doc)
    # same line, but the app now offers the Under too: a new revision (sides are part of it), so no forecast yet
    sided = copy.deepcopy(show['body'])
    sided['over_under_lines'][0]['options'].append({'choice': 'lower', 'status': 'active', 'payout_multiplier': '1.0'})
    b = build_with(monkeypatch, sided, index)
    r2 = [x for x in b['records'] if x['player']['name'] == '11'][0]
    assert r2['offer']['line'] == 4.5 and r2['offer']['under']['offered'] and 'dota_estimate' not in r2
    # the same revision but another stat / scope / line in the stored identity is refused too (exact identity, not the key)
    rec = board_rows(show['body'])[0]
    view = index[(rec['offer']['platform'], rec['offer']['offer_id'], rec['offer']['revision'])]
    key = (rec['offer']['platform'], rec['offer']['offer_id'], rec['offer']['revision'])
    assert est.estimate_for(rec, {key: view}) is not None
    for k, v in (('line', 9.5), ('scope', 'Map 1'), ('player_id', 'ud-other'), ('event_id', 'ud-0'), ('stat', 'MAPS 1-2 Assists')):
        assert est.estimate_for(rec, {key: {**view, 'identity': {**view['identity'], k: v}}}) is None


def test_unoffered_side_never_shown_and_stale_rows_hide_the_estimate(show):
    index = loaded_index(show)
    rec = [r for r in board_rows(show['body']) if r['player']['name'] == '12'][0]
    e = est.estimate_for(rec, index)
    assert set(e['chances']) == {'over', 'under'}
    one = copy.deepcopy(rec)
    one['offer']['under']['offered'] = False                     # the app stops offering the Under on the same revision
    assert set(est.estimate_for(one, index)['chances']) == {'over'} and est.estimate_for(one, index)['offered_sides'] == ['over']
    stale = dict(rec, stale=True)
    assert est.estimate_for(stale, index) is None


def test_a_promoted_cohort_now_writes_the_shared_policy_letter(show, monkeypatch):
    """dota-grades-on-1211 (owner "Turn on grades"): a decision with letters (passing look + owner flag, or the owner override) is
    now wired to members - the record's scout carries the shared policy's side, letter and stake (tests/test_dota_grades_on.py).
    Before this release this test pinned the opposite (scout empty, slip_ok False)."""
    real = dota_policy.status
    monkeypatch.setattr(dota_policy, 'status', lambda doc, mv, env=None: {**real(doc, mv, env), 'letters': True, 'reasons': []})
    index, stats = est.load(show['dir'] / 'forecasts.db')
    assert stats['policy_letters'] == 2
    b = build_with(monkeypatch, show['body'], index)
    for r in b['records']:
        assert r['scout']['grade'] and r['scout']['side'] == 'over' and r['scout']['hold'] is None
        assert r['dota_estimate']['label'] != 'Model estimate' and r['dota_estimate']['explanation'] == ''
        st, doc = d.line_doc(None, 'dota', 'underdog', r['offer']['offer_id'])
        assert doc['dota']['estimate']['letter'] == r['scout']['grade']


def test_the_gate_decision_comes_from_the_gradecore_policy(show, monkeypatch):
    calls = []
    real = dota_policy.grade

    def spy(*a, **k):
        calls.append((a, k))
        return real(*a, **k)
    monkeypatch.setattr(dota_policy, 'grade', spy)
    index, _ = est.load(show['dir'] / 'forecasts.db')
    assert len(calls) == 2 and all(k['artifact'] is None for _, k in calls)     # no look file: fail closed
    assert {a[5] for a, _ in calls} == {w.model_version()}
    assert all(v['label'] == dota_policy.MEMBER_LABEL and v['explanation'] == dota_policy.CARD_EXPLANATION for v in index.values())


def test_the_board_build_never_opens_sqlite_and_a_missing_journal_is_never_created(show, monkeypatch, tmp_path):
    index = loaded_index(show)

    def no_sqlite(*a, **k):
        raise AssertionError('the board build opened SQLite')
    monkeypatch.setattr(sqlite3, 'connect', no_sqlite)
    b = build_with(monkeypatch, show['body'], index)
    assert sum('dota_estimate' in r for r in b['records']) == 2
    monkeypatch.undo()
    # a missing journal (SHOW on, capture job off): no estimate, nothing created
    gone = tmp_path / 'never'
    index, stats = est.load(gone / 'forecasts.db')
    assert index == {} and stats.get('missing') and not gone.exists()


def test_background_loader_never_reads_on_the_callers_thread(show, monkeypatch):
    seen = []
    real = est.load
    monkeypatch.setattr(est, 'load', lambda path, now=None, **k: (seen.append(__import__('threading').current_thread().name), real(path, now, **k))[1])
    index, loading = est.current()
    assert index == {} and loading is True                      # first call: empty, a load started in the background
    for t in __import__('threading').enumerate():
        if t.name == 'dota-estimates':
            t.join(10)
    index, loading = est.current(now=time.time())
    assert seen == ['dota-estimates'] and len(index) == 2 and loading is False
    est.current(now=time.time() + est.CHECK_S + 1)              # file unchanged: a check, no reload
    for t in __import__('threading').enumerate():
        if t.name == 'dota-estimates':
            t.join(10)
    assert seen == ['dota-estimates']


def test_card_facts_are_saved_beside_the_forecast_and_model_version_is_unchanged(show):
    con = sqlite3.connect(str(show['dir'] / 'forecasts.db'))
    ids = {x for (x,) in con.execute('SELECT id FROM forecasts')}
    facts = {fid: json.loads(b) for fid, b in con.execute('SELECT forecast_id, body FROM card_facts')}
    bodies = [json.loads(x) for (x,) in con.execute('SELECT body FROM forecasts')]
    con.close()
    assert set(facts) == ids
    assert all('card_facts' not in json.dumps(b) and 'partners' not in json.dumps(b) for b in bodies)   # never in the body
    for f in facts.values():
        assert f['consumed']['pred_lane_gold_diff10'] in (True, False) and set(f['lane']) >= {'partners', 'opponents'}
    # the integration changes no stored number: the cohort the capture branch (c5e7433d) starts is this exact version
    assert w.model_version() == 'dota-lane-2+f66c4a53a572'


def test_stat_key_matches_the_engine():
    from dota_projection_candidate import stat_key
    for label in ('MAPS 1-2 Kills', 'Map 1 Kills', 'MAPS 1-2 Fantasy Points', 'Kills + Assists', 'MAPS 1-2 Assists',
                  'Deaths', 'Last Hits', ''):
        assert est.stat_key(label) == stat_key(label)
    import dota_projection
    assert est.STATS == dota_projection.STATS and est.ROLE_NAMES == dota_projection.ROLE_NAMES


# ------------------------------------------------------------------------------------------------- flag off = origin/main

def _qa1210_labels(text):
    """main's output with the qa-boards-1210 boards-11 Dota label cleanup applied, as the same bytes (json.dumps of main's own
    key order and separators): only market.stat_label / market.period_label strings change."""
    import re as _re
    def fix(m):
        return '"stat_label": ' + json.dumps(d.stat_word(json.loads(m.group(1)), json.loads(m.group(3)))) + m.group(2) + \
            '"period_label": ' + json.dumps(d.period_word(json.loads(m.group(3))))
    raw = isinstance(text, bytes)
    s = r'"(?:[^"\\]|\\.)*"'
    out = _re.sub(r'"stat_label": (' + s + r')(, "period": ' + s + r', )"period_label": (' + s + ')', fix, text.decode('utf-8') if raw else text)
    return out.encode('utf-8') if raw else out


DW_OLD_HOLD = {'short': 'Line available', 'reason': 'Dota projections are not published yet.'}


def _dw1211(text):
    """main's board bytes with dw-1211's wording on Kills rows with no forecast (json.dumps of main's own key order)."""
    old = '"hold": {"short": "Line available", "reason": "Dota projections are not published yet."}'
    new = '"hold": ' + json.dumps(d.HOLD)
    out = text.decode('utf-8') if isinstance(text, bytes) else text
    assert old in out
    out = out.replace(old, new).replace('"kind": "history", "label": "Player research"', '"kind": "history", "label": "No forecast"')
    return out.encode('utf-8') if isinstance(text, bytes) else out


def _load_main(name, file):
    spec = importlib.util.spec_from_file_location(name, MAIN / file)
    mod = importlib.util.module_from_spec(spec)
    return spec, mod


def _run_board(monkeypatch, mod, hist, body, pp_doc, observed, saved, frozen):
    """Build the board and every card with one module pair (workspace_dota, dota_history) installed as the live modules."""
    keep = sys.modules.get('dota_history'), sys.modules.get('workspace_dota')
    sys.modules['dota_history'], sys.modules['workspace_dota'] = hist, mod
    try:
        # monkeypatch: the live dota_history module is restored after the test (never leaks into later tests)
        monkeypatch.setattr(hist, 'board', lambda max_age=0: (copy.deepcopy(pp_doc), observed))
        monkeypatch.setattr(hist, 'read', lambda rows: copy.deepcopy(saved))
        mod.reset()
        ud_loaded(body)
        mod._build()                                             # starts the background Underdog history read
        join_ud_threads()
        st, raw = mod._build()
        join_ud_threads()
        cards = {}
        for r in json.loads(raw)['records']:
            cards[(r['offer']['platform'], r['offer']['offer_id'])] = json.dumps(
                mod.line_doc(None, 'dota', r['offer']['platform'], r['offer']['offer_id']), sort_keys=True, default=str)
        return raw, cards
    finally:
        sys.modules['dota_history'], sys.modules['workspace_dota'] = keep


@pytest.mark.parametrize('card_data', [None, '0'])
def test_flag_off_board_and_cards_are_byte_identical_to_main(monkeypatch, tmp_path, card_data):
    """SCOUT_DOTA_FORECAST_SHOW unset: the board body and every card are byte-identical to origin/main 3a4f4470's own
    workspace_dota + dota_history on the same feeds and the same saved history, with main's card data on (its default) and off
    (SCOUT_DOTA_CARD_DATA=0). dota_history itself is unchanged from main on this branch."""
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_SHOW', '0')
    if card_data is None:
        monkeypatch.delenv('SCOUT_DOTA_CARD_DATA', raising=False)
    else:
        monkeypatch.setenv('SCOUT_DOTA_CARD_DATA', card_data)
    monkeypatch.setenv('SCOUT_DOTA_PP_DIRECT', '0')
    monkeypatch.setenv('DOTA_FORECAST_DIR', str(tmp_path / 'forecast'))
    T = time.time()
    monkeypatch.setattr(time, 'time', lambda: T)
    at = datetime.now(timezone.utc) - timedelta(days=2)
    rows = [(11, 1, at, 5, 2, 9, 'Hero', 500, 600, 1, 1, 'Alpha', 'Beta'), (11, 2, at, 8, 3, 7, 'Hero', 500, 600, 1, 1, 'Alpha', 'Beta')]
    saved = {'player': {'id': 10, 'role': 1, 'rows': rows}, '11': {'id': 11, 'role': 1, 'rows': rows}}
    body = ud_body()
    pp_doc, observed = feed(), (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    outs = []
    for tag in ('main', 'branch'):
        if tag == 'main':
            hs, hist = _load_main('dota_history_main', 'dota_history_main.py')
            hs.loader.exec_module(hist)
            ms, mod = _load_main('workspace_dota_main', 'workspace_dota_main.py')
            ms.loader.exec_module(mod)
        else:
            hist, mod = dota_history, d
        outs.append(_run_board(monkeypatch, mod, hist, body, pp_doc, observed, saved, T))
    (board_main, cards_main), (board_branch, cards_branch) = outs
    recs = json.loads(board_branch)['records']
    assert len(recs) == 2 and {r['offer']['platform'] for r in recs} == {'prizepicks', 'underdog'}
    # qa-boards-1210 (boards-11): the one intended display difference from that main - the stat label without the period the feed
    # folds into it ('MAPS 1-2 Kills' -> 'Kills') and 'MAPS 1-2' -> 'Maps 1-2'; everything else byte-identical
    # dw-1211: and main's old 'Line available' / 'Dota projections are not published yet.' / 'Player research' on these rows (both
    # Kills, no forecast) reads main's sports words 'No forecast' / 'Grader has no forecast for this line.'
    assert board_branch == _dw1211(_qa1210_labels(board_main)) and board_branch != board_main
    def walk(o):        # the cards are sorted-key JSON: the same label fix on the parsed documents, everything else equal
        if isinstance(o, dict):
            o = {k: walk(v) for k, v in o.items()}
            if o == DW_OLD_HOLD:
                return dict(d.HOLD)
            if o.get('label') == 'Player research' and o.get('kind') == 'history':
                o['label'] = d.HOLD['short']
            if isinstance(o.get('stat_label'), str) and isinstance(o.get('period_label'), str):
                o.update(stat_label=d.stat_word(o['stat_label'], o['period_label']), period_label=d.period_word(o['period_label']))
            return o
        return [walk(v) for v in o] if isinstance(o, list) else o
    assert {k: json.loads(v) for k, v in cards_branch.items()} == {k: walk(json.loads(v)) for k, v in cards_main.items()}
    assert len(cards_main) == 2 and cards_branch != cards_main
    assert not any('dota_estimate' in r for r in recs) and not any('dota' in json.loads(c)[1] for c in cards_branch.values())


# ------------------------------------------------------------------------------------------- review fixes (dota-grading-1203)

def test_a_card_whose_history_player_differs_from_the_forecast_player_shows_neither(show, monkeypatch):
    """Identity lens major 2: the forecast's DLTV player comes from the worker's proof chain, the card's history from the
    nickname / alias entry. When both are known and differ, the estimate is not shown (board and card) and the card's player
    data is withheld; the owner status counts it."""
    index = loaded_index(show)
    view = next(iter(index.values()))
    assert view['identity']['dltv_player_id'] == '11'                 # carried for this check (never in the member JSON)
    b = build_with(monkeypatch, show['body'], index)
    r = [x for x in b['records'] if x['player']['name'] == '11'][0]
    assert r['dota_estimate']
    st, doc = d.line_doc(None, 'dota', 'underdog', r['offer']['offer_id'])
    assert 'dltv_player_id' not in json.dumps(doc) and doc['dota']['estimate']
    # the card's history entry is another DLTV player with the same nickname
    snap = d._SNAP
    key = ('underdog', r['offer']['offer_id'])
    monkeypatch.setitem(snap['player_src'], key, {dota_history.norm_name('11'): {'id': 99, 'role': 1, 'rows': []}})
    before = est.status()['identity_conflicts']
    st, doc = d.line_doc(None, 'dota', 'underdog', r['offer']['offer_id'])
    assert st == 200 and 'dota' not in doc and doc.get('player_data') is None
    assert est.status()['identity_conflicts'] == before + 1
    # the board: a row whose attached history player differs gets no estimate
    rows = board_rows(show['body'])
    for x in rows:
        x['player']['source_id'] = '99'
    monkeypatch.setattr(est, 'current', lambda now=None: (index, False))
    d._apply_estimates(rows)
    assert not any('dota_estimate' in x for x in rows)
    for x in rows:
        x['player']['source_id'] = x['player']['name']                # the same player: shown
    d._apply_estimates(rows)
    assert all('dota_estimate' in x for x in rows)


def test_reason_windows_use_the_forecasts_own_history_count(show):
    con = sqlite3.connect(str(show['dir'] / 'forecasts.db'))
    body = json.loads(con.execute('SELECT body FROM forecasts').fetchone()[0])
    art = json.loads(con.execute('SELECT body FROM models').fetchone()[0])['artifact']
    con.close()
    n = body['inputs']['c1_basis']['sample_maps']
    assert isinstance(n, int) and n > 0
    rs = est.reasons(body, art, est.stat_key(body['identity']['stat']), 2)
    labels = [x['label'] for x in rs if x['key'].startswith(('player_', 'recent_')) and x['key'] not in est.SPECIAL]
    assert all(l.startswith('Last ') for l in labels) and not any('or fewer' in l for l in labels)
    assert all(f'Last {min(40, n)} maps' in l for l in labels if not l.startswith('Last 10 ') and 'recent' not in l)


def test_reasons_are_computed_once_per_forecast_across_reloads(show):
    cache = {}
    index, stats = est.load(show['dir'] / 'forecasts.db', cache=cache)
    assert stats['reasons_computed'] == 2 and len(cache) == 2
    again, stats2 = est.load(show['dir'] / 'forecasts.db', cache=cache)
    assert stats2['reasons_computed'] == 0 and again == index         # a frozen forecast's reasons never change


def test_reasons_cost_is_linear_in_the_artifact_keys(show, monkeypatch):
    """Request-path lens major 1: one reload used to recompute all keys for every key (O(keys^2), ~4.5 ms a forecast with the
    production 77-key artifact). Each reason is now one subtraction from the full log mean."""
    con = sqlite3.connect(str(show['dir'] / 'forecasts.db'))
    body = json.loads(con.execute('SELECT body FROM forecasts').fetchone()[0])
    art = json.loads(con.execute('SELECT body FROM models').fetchone()[0])['artifact']
    con.close()
    calls = [0]
    real = est._num

    def counting(v):
        calls[0] += 1
        return real(v)
    monkeypatch.setattr(est, '_num', counting)
    est.reasons(body, art, 'kills', 2)
    assert calls[0] <= 3 * len(art['keys']) + 20, (calls[0], len(art['keys']))


def test_the_reload_query_never_scans_the_whole_forecasts_table(show):
    con = sqlite3.connect(str(show['dir'] / 'forecasts.db'))
    plan = ' | '.join(str(r[-1]) for r in con.execute('EXPLAIN QUERY PLAN ' + est.QUERY, ('2026-01-01', '2026-01-01')))
    con.close()
    assert 'SCAN f ' not in plan + ' ' and 'SCAN forecasts' not in plan and 'forecasts_start' in plan, plan
    assert 'SEARCH f USING INDEX forecasts_offer' in plan, plan


def test_reason_labels_name_the_real_window_group_and_unit():
    """Leakage lens minor 1: lane inputs were labelled 'Last 40 maps' / 'Opponent team'. Every key of the 12-month artifact
    (cost_retro.json) gets a label from its own group and window."""
    keys = ['hero_comfort_assists', 'hero_sample', 'lane_h2h_games', 'lane_opponent_gpm', 'lane_partner_won', 'opponent_allowed_kills',
            'opponent_lane_strength_gold', 'opponent_lane_strength_xp', 'opponent_role_sample', 'opponent_won', 'player_assist_share',
            'player_deaths_10', 'player_expected_lane_rate', 'player_kill_share', 'player_kills', 'player_kills_10',
            'player_lane_observed_maps', 'player_lane_strength_gold', 'player_lane_strength_xp', 'player_lh_10', 'pred_lane_gold_diff10',
            'pred_lane_xp_diff10', 'recent_kills', 'role', 'role_kills', 'same_role_opponent_xpm', 'sample_maps', 'team_won']
    labels = {k: est.describe(k, 3.0, 12)[0] for k in keys}
    assert all('Last 40 maps' not in v for v in labels.values()), labels
    assert labels['player_lh_10'] == 'Expected-lane maps: last hits at 10:00'
    assert labels['player_lane_strength_gold'].startswith('Own lane (player and lane partners)')
    assert labels['opponent_lane_strength_gold'].startswith('Opposite-lane players') and 'Opponent team' not in labels['opponent_lane_strength_xp']
    assert labels['player_kills'] == 'Last 12 maps: kills a map' and labels['recent_kills'] == 'Last 10 maps: kills a map'
    assert est.describe('player_kills', 3.0, 300)[0] == 'Last 40 maps: kills a map'
    assert est.describe('player_kills', 3.0, None)[0] == 'Player history: kills a map'      # no hedge wording
    assert all('or fewer' not in est.describe(k, 3.0, None)[0] for k in keys)
    assert labels['opponent_won'].startswith('Opponent team') and labels['team_won'].startswith('Own team')
    assert est.describe('player_kill_share', 0.25, 12)[1] == '25%'


def test_member_chances_stay_between_0_1_and_99_9_percent(show, monkeypatch):
    """UI lens minor 5: a bootstrap giving 1.0 / 0.0 showed 'Over 100.0% / Under 0.0%'. Display only: the policy's letter path
    and the release scoring keep the unclamped value."""
    assert dota_policy.display_chance(1.0) == 0.999 and dota_policy.display_chance(0.0) == 0.001
    assert dota_policy.display_chance(0.42) == 0.42
    g = dota_policy.grade(1.0, 0.0, 0.0, ['over', 'under'], 'underdog', 'mv')
    assert g['chances'] == {'over': 1.0, 'under': 0.0}                # the policy itself is unchanged
    real = dota_policy.grade
    monkeypatch.setattr(dota_policy, 'grade', lambda po, pu, pp, *a, **k: real(1.0, 0.0, 0.0, *a, **k))
    index, _ = est.load(show['dir'] / 'forecasts.db')
    two = [v for v in index.values() if set(v['chances']) == {'over', 'under'}][0]
    assert two['chances'] == {'over': 0.999, 'under': 0.001}


def test_the_card_request_never_opens_sqlite(show, monkeypatch):
    """Request-path lens major 2 (mutation MB2 was not caught): a card request with SHOW on reads memory only."""
    monkeypatch.delenv('DOTA_CANDIDATE_JOURNAL', raising=False)
    index = loaded_index(show)
    b = build_with(monkeypatch, show['body'], index)

    def no_sqlite(*a, **k):
        raise AssertionError('a card request opened SQLite')
    monkeypatch.setattr(sqlite3, 'connect', no_sqlite)
    for r in b['records']:
        st, doc = d.line_doc(None, 'dota', r['offer']['platform'], r['offer']['offer_id'])
        assert st == 200 and doc['dota']['estimate']


def test_the_web_process_never_imports_the_engine_or_numpy(show, tmp_path):
    """Request-path lens: the loader, the gate, a board build and every card import neither numpy nor the engine (a fresh
    process: pytest itself has imported them)."""
    import os
    import subprocess
    (tmp_path / 'body.json').write_text(json.dumps(show['body']), encoding='utf-8')
    code = r'''
import json, sys, time
from pathlib import Path
import dota_estimates as est, dota_underdog as du, workspace_dota as d
index, stats = est.load(Path(sys.argv[1]) / 'forecasts.db')
assert stats['indexed'] == 2 and stats['errors'] == 0, stats
est.current = lambda now=None: (index, False)
now = time.time()
rows = d.ud_normalize(du.parse(json.loads(Path(sys.argv[2]).read_text()), now), du.stamp(now))
d._pest().clear()
d._apply_estimates(rows)
assert sum('dota_estimate' in r for r in rows) == 2
d._SNAP = {'at': now, 'body': b'', 'index': {(r['offer']['platform'], r['offer']['offer_id']): r for r in rows}, 'histories': {},
           'lane_contexts': [], 'player_src': {}, 'feeds': {}, 'estimates': dict(d._pest())}
cards = [d.line_doc(None, 'dota', r['offer']['platform'], r['offer']['offer_id']) for r in rows]
assert all(st == 200 and doc['dota']['estimate'] for st, doc in cards), cards
bad = sorted(m for m in sys.modules if m == 'numpy' or (m.startswith('dota_projection') and m != 'dota_projection_public'))
print(json.dumps(bad))
'''
    env = dict(os.environ, SCOUT_DOTA_FORECAST_SHOW='1', DOTA_FORECAST_DIR=str(show['dir']))
    env.pop('DOTA_CANDIDATE_JOURNAL', None)
    out = subprocess.run([sys.executable, '-c', code, str(show['dir']), str(tmp_path / 'body.json')],
                         cwd=str(Path(__file__).resolve().parents[1]), env=env, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr[-2000:]
    assert json.loads(out.stdout.strip().splitlines()[-1]) == []


def test_show_flag_defaults_on_and_zero_rolls_back(monkeypatch):
    """Owner 2026-12-04: Dota projections show by default ("keep units at 0"); SCOUT_DOTA_FORECAST_SHOW=0 is the rollback."""
    import dota_estimates
    monkeypatch.delenv('SCOUT_DOTA_FORECAST_SHOW', raising=False)
    assert dota_estimates.show_enabled()
    for off in ('0', 'false', 'off', 'no', ' 0 '):
        monkeypatch.setenv('SCOUT_DOTA_FORECAST_SHOW', off)
        assert not dota_estimates.show_enabled()
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_SHOW', '1')
    assert dota_estimates.show_enabled()


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
