"""valcod-1220: Valorant / CoD settlement overlay (valcod_settle), the NS-REL-3 evaluator + VAL_GRADES / COD_GRADES gate
(valcod_release). The agent / map / mode card data was dropped in review (Codex's offer_contracts/research_maps carries it
outside /line)."""
import copy
import json
import os
import sqlite3
import time
from datetime import timedelta

import pytest

from gradecore import new_sports_policy as nsp
from gradecore import new_sports_protocol as proto
from sports.new_sports import forecast, member, settle, shadow, valcod_release as vr, valcod_settle as vs
from sports.tests import test_new_sports_member_1211 as M
from sports.tests.test_new_sports_settle_1211 import V_AT, V_ID, offer as s_offer, series, vo


@pytest.fixture(autouse=True)
def fresh():
    M.clock()
    nsp._cache.update(key=None, doc=None, t=0.0)
    member._READ.clear()
    member._BOARD.clear()
    vr._PRINTS.clear()
    yield
    nsp._cache.update(key=None, doc=None, t=0.0)
    member._READ.clear()
    member._BOARD.clear()
    vr._PRINTS.clear()


# ---------------------------------------------------------------- settlement overlay

def test_underdog_valorant_overtime_grades_on_the_official_rule():
    before = copy.deepcopy(settle.RULES)
    out = vs.settle_rows(vo(), V_ID, 'over', series(overtime=(2,)), settled_at=V_AT, env={})
    assert out['status'] == 'win' and out['value'] == 20
    assert {'rule': 'valorant_overtime', 'basis': 'official'}.items() <= next(
        r for r in out['rules_applied'] if r['rule'] == 'valorant_overtime').items()
    assert settle.RULES == before                                         # restored after the call
    # rollback: exactly ns-settle-1
    off = vs.settle_rows(vo(), V_ID, 'over', series(overtime=(2,)), settled_at=V_AT, env={vs.UD_SWITCH: '0'})
    assert off == settle.settle(vo(), V_ID, 'over', series(overtime=(2,)), settled_at=V_AT)
    assert off['reason'] == 'rule_unverified'


def test_prizepicks_scoped_maps_grade_as_a_registered_assumption():
    three = series(maps=(1, 2, 3))
    out = vs.settle_rows(vo('prizepicks'), V_ID, 'over', three, settled_at=V_AT, env={})
    assert out['status'] == 'win' and out['value'] == 20                  # maps 1 + 2 only, map 3 not counted
    rule = next(r for r in out['rules_applied'] if r['rule'] == 'maps_beyond_scope_played')
    assert rule['basis'] == vs.ASSUMED
    ot = vs.settle_rows(vo('prizepicks'), V_ID, 'under', series(overtime=(1,)), settled_at=V_AT, env={})
    assert ot['status'] == 'loss' and next(r for r in ot['rules_applied'] if r['rule'] == 'valorant_overtime')['basis'] == vs.ASSUMED
    off = vs.settle_rows(vo('prizepicks'), V_ID, 'over', three, settled_at=V_AT, env={vs.PP_SWITCH: '0'})
    assert off['reason'] == 'rule_unverified' and off['rule'] == 'maps_beyond_scope_played'


def test_other_sports_and_cod_overtime_untouched():
    assert vs.overlay_for(s_offer('wnba', 'points', 14.5, '2026-07-01T23:00:00+00:00'), {}) == {}
    assert vs.overlay_for({'sport': 'nhl', 'platform': 'prizepicks'}, {}) == {}
    cod = vs.overlay_for({'sport': 'cod', 'platform': 'prizepicks'}, {})
    assert set(cod) == {'maps_beyond_scope_played'}                      # no Valorant overtime rule on CoD
    assert vs.overlay_for({'sport': 'cod', 'platform': 'underdog'}, {}) == {}


def test_overlay_restores_rules_when_settlement_raises(monkeypatch):
    before = copy.deepcopy(settle.RULES)

    def boom(*a, **k):
        assert settle.RULES['underdog']['valorant_overtime']['outcome'] == settle.GRADE
        raise RuntimeError('x')
    monkeypatch.setattr(settle, 'settle', boom)
    with pytest.raises(RuntimeError):
        vs.settle_rows(vo(), V_ID, 'over', [], settled_at=V_AT, env={})
    assert settle.RULES == before


# ---------------------------------------------------------------- evaluator

def _market(sport='valorant', platform='prizepicks', i=0, event=0, line=32.5, days=3):
    """Pregame source identity, a genuine forecast.capture payload and matching maps. Never use a future game's outcome."""
    src = 'vlr' if sport == 'valorant' else 'breakingpoint'
    prefix = f'{sport}:{src}:'
    at = M.NOW - timedelta(days=days)
    start = at + timedelta(hours=1)
    o = M.offer(sport, f'v{i}', stat='kills', scope='maps1_2', line=line, platform=platform, start=start,
                sides=('over',) if platform == 'underdog' else ('over', 'under'), seen=at - timedelta(minutes=1))
    ident = dict(M.proof(o), event_id=prefix + f'E{event}', player_id=prefix + f'P{i}', source=src,
                 checked_at=M.iso(at - timedelta(minutes=3)))
    seen = M.iso(at - timedelta(minutes=6))
    ident['proof'].update(event_observed_at=seen, player_observed_at=seen)

    def history(pid, day, pos):
        t = at - timedelta(days=day)
        stamp = M.iso(t + timedelta(hours=5))
        return {'sport': sport, 'source': src, 'event_id': prefix + f'H{day}', 'player_id': pid,
                'start': M.iso(t), 'known_at': stamp, 'observed_at': stamp, 'scope': f'map{pos}',
                'stats': {'kills': 15 + pos, 'rounds': 22, 'minutes': 9},
                'context': {'map_position': pos, 'title_id': 15, 'mode': 'Hardpoint' if pos == 1 else forecast.SND}}
    mine = [history(ident['player_id'], day, pos) for day in range(1, 6) for pos in (1, 2)]
    pop = [history(prefix + f'Q{j}', day, pos) for j in range(12) for day in range(1, 6) for pos in (1, 2)]
    r = forecast.forecast(o, ident, mine, pop, forecast_at=M.iso(at), title_id=15 if sport == 'cod' else None)
    assert r['status'] == 'ok', r.get('detail')
    r['shadow'] = {'runner': shadow.RUNNER, 'clock': 'wall', 'offer': {k: o.get(k) for k in shadow.OFFER_KEYS}}
    r['captured_at'] = M.iso(at + timedelta(seconds=10))
    return r


def _final(r, side, value, *, third=False, overtime=False):
    o, ident = r['shadow']['offer'], r['identity']
    start = proto._t(o['start'])
    observed = M.iso(start + timedelta(hours=4))
    rows = [{'sport': r['sport'], 'source': ident['source'], 'event_id': r['event_id'], 'player_id': r['player_id'],
             'team': 'AAA', 'opponent': 'BBB', 'start': o['start'], 'observed_at': observed, 'known_at': observed,
             'scope': f'map{pos}', 'stats': {'kills': value // 2 + (value % 2 if pos == 1 else 0),
                                             'rounds': 26 if overtime else 20},
             '_revision': f'{r["event_id"]}-{r["player_id"]}-{pos}-{value}',
             'context': {'map_position': pos, 'completed': True}} for pos in range(1, 4 if third else 3)]
    receipt = vs.settle_rows(o, ident, side, rows, settled_at=M.iso(start + timedelta(hours=5)), env={})
    assert receipt['status'] in ('win', 'loss', 'push'), receipt
    receipt['shadow'] = {'runner': shadow.RUNNER, 'clock': 'wall', 'forecast_inputs_hash': r['inputs_hash']}
    return receipt


def _cohort_receipts(root, n, events, p_over=0.7, over_share=0.7, platform='prizepicks', settle_all=True, start=0,
                     extra=None, sport='valorant'):
    """Control the test population's calibration, keeping genuine quotes, proof, scoped inputs and receipt shape."""
    offers = []
    con = settle._connect(root / settle.DB_NAME)
    try:
        for i in range(start, start + n):
            r = _market(sport, platform, i, i % events, days=3 if start == 0 else 2 if start == 320 else 1)
            r['outcome_probs'] = {'over': p_over, 'under': 1 - p_over, 'push': 0.0}
            M.put(root, r)
            offers.append(r)
            if settle_all:
                value = 35 if (i % 10) < round(over_share * 10) else 30
                for side in r['quote']['sides']:
                    rec = _final(r, side, value, third=bool((extra or {}).get('settle_overlay')))
                    rec.update(extra or {})
                    settle.record(root / settle.DB_NAME, rec, _connection=con)
    finally:
        con.close()
    return offers


def test_baseline_values_follow_the_protocol():
    o = M.offer('valorant', 'b1', stat='kills', scope='maps1_2', line=32.5)
    r = M.receipt(o)
    vals = vr.baseline_values(r)
    assert vals == [33.0] * 5                                             # series 0 is missing map 2: left out, never zero
    p = vr.baseline_probs(vals, 32.5)
    assert p == {'over': 6 / 7, 'under': 1 / 7, 'push': 0.0}
    w = vr.baseline_probs([33.0] * 5, 33)
    assert abs(sum(w.values()) - 1) < 1e-12 and w['push'] == 6 / 8
    assert vr.baseline_probs([33.0] * 4, 32.5) is None


def test_small_cohort_writes_a_failing_artifact_and_missing_counts(tmp_path):
    _cohort_receipts(tmp_path, 12, 4)
    st = vr.evaluate(tmp_path, force=True)
    assert st['state'] == 'published' and st['cohorts'] == 1
    name = vr.cohort_name('valorant', 'prizepicks', 'standard', 'kills', 'maps1_2')
    doc = json.loads((tmp_path / vr.LOOKS / (name + '.json')).read_text())
    assert not (tmp_path / vr.FOLDER / (name + '.json')).exists()      # a failing look never sits in the gate folder
    assert doc['digest'] == proto.body_digest(doc) and doc['verdict'] == 'not_eligible'
    assert doc['counts']['settled_offers'] == 12 and doc['counts']['events'] == 4
    assert proto.artifact_problems(doc, {**doc['cohort']})                # the gate refuses it
    s = vr.read(tmp_path)
    assert s['cohorts'][name]['missing'] == {'settled_offers': 288, 'events': 56}
    assert 1 in s['cohorts'][name]['failed'] and 2 in s['cohorts'][name]['failed']
    assert s['complete'] is True and s['letters_authorised'] == []
    assert set(doc['metrics']) >= {'brier_delta', 'log_loss', 'projection', 'calibration', 'sides'}


def test_exclusions_are_counted_not_scored(tmp_path):
    offers = _cohort_receipts(tmp_path, 4, 4, settle_all=False)
    for i, r in enumerate(offers[:3]):
        for side in r['quote']['sides']:
            rec = _final(r, side, 30 if i == 2 and side == 'under' else 35)
            if i == 1:
                rec.update(status='pending', reason='rule_unverified', outcome=None)
            settle.record(tmp_path / settle.DB_NAME, rec)
    vr.evaluate(tmp_path, force=True)
    c = vr.read(tmp_path)['cohorts'][vr.cohort_name('valorant', 'prizepicks', 'standard', 'kills', 'maps1_2')]
    assert c['settled_offers'] == 1
    assert c['exclusions'] == {'pending': 1, 'rule_unverified': 1, 'settlement_conflict': 1}
    assert len(offers) == 4


def test_evaluate_is_incremental_and_respects_the_cycle(tmp_path):
    _cohort_receipts(tmp_path, 6, 3)
    vr.evaluate(tmp_path, force=True)
    assert vr.evaluate(tmp_path) == 'recent'
    with sqlite3.connect(tmp_path / vr.INDEX) as db:
        cursor = json.loads(db.execute("SELECT v FROM meta WHERE k='cursor'").fetchone()[0])
        assert cursor >= 6 and db.execute('SELECT COUNT(*) FROM chosen').fetchone()[0] == 6
    assert vr.read(tmp_path / 'nothing') == {}


def _passing(tmp_path, monkeypatch):
    """Three complete eligible looks 24 h apart with 50 more settled offers each (the release streak); the last look at the
    real wall clock so the gate file is fresh."""
    base = time.time()
    offers = _cohort_receipts(tmp_path, 320, 320)
    name = vr.cohort_name('valorant', 'prizepicks', 'standard', 'kills', 'maps1_2')
    gate = tmp_path / vr.FOLDER / (name + '.json')
    for k, at in enumerate((base - 2 * 86400, base - 86400)):
        monkeypatch.setattr(vr, '_wall', lambda at=at: at)
        vr.evaluate(tmp_path, force=True)
        assert not gate.exists() and vr.read(tmp_path)['cohorts'][name]['passing_looks'] == k + 1
        offers += _cohort_receipts(tmp_path, 50, 50, start=320 + 50 * k)
    monkeypatch.setattr(vr, '_wall', time.time)
    vr.evaluate(tmp_path, force=True)
    return offers, json.loads((tmp_path / vr.LOOKS / (name + '.json')).read_text())


def test_a_cohort_that_passes_every_threshold_is_eligible_and_gate_accepted(tmp_path, monkeypatch):
    _, doc = _passing(tmp_path, monkeypatch)
    assert doc['verdict'] == proto.ELIGIBLE, doc['thresholds']
    gate = tmp_path / vr.FOLDER / (vr.cohort_name('valorant', 'prizepicks', 'standard', 'kills', 'maps1_2') + '.json')
    auth = json.loads(gate.read_text())
    assert auth['digest'] == proto.body_digest(auth) and auth['settle_rules'] == vs.OVERLAY_ID
    assert [n for _, n in auth['passing_looks']] == [320, 370, 420]
    assert all(auth[k] == v for k, v in doc.items() if k != 'digest')
    assert vr.read(tmp_path)['letters_authorised'] == [gate.stem]
    assert doc['metrics']['brier_delta']['ci95'][1] < 0
    assert nsp.artifact_problems(doc, 'valorant', proto.MODEL_VERSION, platform='prizepicks', stat='kills',
                                 scope='maps1_2', model_artifact_sha256=proto.MODEL_ARTIFACT_SHA256) == []
    # another cohort is never authorised by it
    assert nsp.artifact_problems(doc, 'valorant', proto.MODEL_VERSION, platform='underdog', stat='kills',
                                 scope='maps1_2', model_artifact_sha256=proto.MODEL_ARTIFACT_SHA256)


def test_val_grades_switch_letters_only_the_passing_cohort(tmp_path, monkeypatch):
    _passing(tmp_path, monkeypatch)
    o = M.offer('valorant', 'live1', stat='kills', scope='maps1_2', line=32.5)
    u = M.offer('valorant', 'live2', stat='kills', scope='maps1_2', line=32.5, platform='underdog', sides=('over',))
    M.offers_file(tmp_path, 'valorant', [o])
    M.offers_file(tmp_path, 'valorant', [u], platform='underdog')
    M.put(tmp_path, M.receipt(o, p_over=0.72))
    M.put(tmp_path, M.receipt(u, p_over=0.72))
    env = M.on('valorant')                                                # no owner-named artifact
    rows = {r['offer']['offer_id']: r for r in M.joined(member.build(tmp_path, 'valorant', env=env))}
    assert rows['live1']['policy']['letters'] and rows['live1']['policy']['letter']
    assert not rows['live2']['policy']['letters']                         # Underdog cohort has no artifact
    off = {r['offer']['offer_id']: r for r in M.joined(member.build(tmp_path, 'valorant', env={**env, 'VAL_GRADES': '0'}))}
    assert not any(r['policy']['letters'] for r in off.values())
    # board re-gates when the artifact is withdrawn (no stale letters from the encoded cache)
    member.run(tmp_path, env=env, sports=['valorant'])
    st, body = member.board(tmp_path, 'valorant', env=env)
    assert st == 200 and any(r['policy'].get('letters') for r in json.loads(body)['rows'] if 'policy' in r)
    leg = {'id': rows['live1']['row_id'], 'side': 'over', 'line': '32.5', 'rev': o['revision'], 'variant': 'standard'}
    assert member.validate(tmp_path, 'valorant', leg, env=env)[1]['ok']
    for flag in (vs.PP_SWITCH, 'VAL_GRADES', vr.RELEASE_SWITCH, 'SCOUT_NEW_SPORTS_PRIZEPICKS',
                 'SCOUT_NEW_SPORTS_SHADOW', 'SCOUT_NEW_SPORTS_HISTORY'):
        disabled = {**env, flag: '0'}
        _, cached = member.board(tmp_path, 'valorant', env=disabled)
        for row in M.joined(json.loads(cached)):
            pol = row['policy']
            assert not pol['letters'] and not pol['slip_ok'] and pol['letter'] is None and pol['stake_units'] == 0
        assert 'withheld' in member.validate(tmp_path, 'valorant', leg, env=disabled)[1]['problems']
        assert member.board(tmp_path, 'valorant', env=env)[1] == body
    assert member.validate(tmp_path, 'valorant', leg, env={**env, vs.UD_SWITCH: '0'})[1]['ok']
    assert member.validate(tmp_path, 'valorant', leg, env={**env, 'SCOUT_NEW_SPORTS_UNDERDOG': '0'})[1]['ok']
    for f in (tmp_path / vr.FOLDER).iterdir():
        f.unlink()
    st, body = member.board(tmp_path, 'valorant', env=env)
    assert not any(r['policy'].get('letters') for r in json.loads(body)['rows'] if 'policy' in r)


def test_todays_board_is_unchanged_without_a_passing_artifact(tmp_path):
    """No cohort artifact (today) or a failing one: every Valorant / CoD row exactly as before (Model estimate, no letter)."""
    o = M.offer('valorant', 'x1', stat='kills', scope='maps1_2', line=32.5)
    M.offers_file(tmp_path, 'valorant', [o])
    M.put(tmp_path, M.receipt(o, p_over=0.72))
    env = M.on('valorant')
    base = member.build(tmp_path, 'valorant', env={**env, 'VAL_GRADES': '0'})
    member._READ.clear()
    now = member.build(tmp_path, 'valorant', env=env)
    assert [r.get('policy') for r in now['rows']] == [r.get('policy') for r in base['rows']]
    _cohort_receipts(tmp_path, 12, 4)                                     # a failing artifact for the same cohort
    vr.evaluate(tmp_path, force=True)
    member._READ.clear()
    failing = member.build(tmp_path, 'valorant', env=env)
    pol = {r['offer']['offer_id']: r.get('policy') for r in failing['rows']}
    assert pol['x1'] == [r.get('policy') for r in base['rows'] if r['offer']['offer_id'] == 'x1'][0]
    assert not pol['x1']['letters']


def test_env_for_other_sports_untouched(tmp_path):
    env = {'X': '1'}
    assert vr.env_for(tmp_path, 'nhl', {'platform': 'prizepicks'}, env) is env
    assert vr.env_for(tmp_path, 'valorant', {'platform': 'prizepicks', 'variant': 'standard', 'stat': 'kills',
                                             'scope': 'maps1_2'}, env) is env      # no artifact file
    assert vr.fingerprint(tmp_path, 'nhl') == ()


@pytest.mark.parametrize('sport', ['valorant', 'cod'])
@pytest.mark.parametrize('platform', ['prizepicks', 'underdog'])
def test_rollback_is_scoped_to_the_affected_sport_and_platform(tmp_path, sport, platform):
    """Explicit review remains usable with enabled inputs. Disabled inputs cannot borrow an owner artifact."""
    art = M.artifact(tmp_path, sport=sport, platform=platform, stat='kills', scope='maps1_2')
    env = M.on(sport, art=art)
    offer = M.offer(sport, 'quote', stat='kills', scope='maps1_2', line=32.5, platform=platform)
    r = M.receipt(offer)

    def policy(flag):
        return member._policy(sport, offer, r, {**env, flag: '0'}, tmp_path)

    other = 'prizepicks' if platform == 'underdog' else 'underdog'
    assert policy(vs.SWITCH[other])['letters']
    assert policy('SCOUT_NEW_SPORTS_' + other.upper())['letters']
    for key in (vs.SWITCH[platform], vr.SWITCH[sport], vr.RELEASE_SWITCH, 'SCOUT_NEW_SPORTS_' + platform.upper()):
        p = policy(key)
        assert not p['letters'] and not p['slip_ok'] and p['letter'] is None and p['stake_units'] == 0


# ---------------------------------------------------------------- review follow-ups (valcod-1220)

@pytest.mark.parametrize('sport', ['valorant', 'cod'])
def test_real_settlement_receipts_join_the_selected_captures(tmp_path, sport):
    """forecast receipt -> valcod_settle -> settle.record -> evaluate: the evaluator's key equals settle.offer_key for a
    PrizePicks three-map series (assumption), a whole-number line (push) and an Underdog overtime map (official)."""
    ud = {'overtime': True} if sport == 'valorant' else {'third': True}
    cases = [('prizepicks', 19.5, {'third': True}), ('prizepicks', 20, {}), ('underdog', 19.5, ud)]
    for platform, line, kwargs in cases:
        r = _market(sport, platform, line=line)
        assert forecast.capture(tmp_path / forecast.DB_NAME, r, captured_at=r['captured_at']) == 'inserted'
        for side in r['quote']['sides']:
            settle.record(tmp_path / settle.DB_NAME, _final(r, side, 20, **kwargs))
    st = vr.evaluate(tmp_path, force=True)
    assert st['state'] == 'published', st
    c = vr.read(tmp_path)['cohorts']
    pp = c[vr.cohort_name(sport, 'prizepicks', 'standard', 'kills', 'maps1_2')]
    ud = c[vr.cohort_name(sport, 'underdog', 'standard', 'kills', 'maps1_2')]
    assert pp['settled_offers'] == 2 and pp['exclusions'] == {}
    assert pp['settled_by_rule_basis'].get(vs.ASSUMED) == 1               # the three-map series used the assumption
    assert ud['settled_offers'] == 1 and ud['settled_by_rule_basis'].get('official') == 1
    look = json.loads((tmp_path / vr.LOOKS / (vr.cohort_name(sport, 'prizepicks', 'standard', 'kills', 'maps1_2')
                                             + '.json')).read_text())
    assert look['metrics']['projection']['model']['n'] == 2 and look['metrics']['projection']['baseline']['mae'] == 13.0


@pytest.mark.parametrize('sport', ['valorant', 'cod'])
def test_wrong_market_or_time_cannot_count_even_when_the_side_keys_match(tmp_path, sport):
    """The v1 lookup accepted these keys, even for an entirely different match settled weeks earlier."""
    r = _market(sport)
    assert forecast.capture(tmp_path / forecast.DB_NAME, r, captured_at=r['captured_at']) == 'inserted'
    data = vr.compact(r, 'fixture')[0][3]
    path = tmp_path / settle.DB_NAME
    for side in data['sides']:
        settle.record(path, _final(r, side, 35, third=True))
    latest = vr.latest_receipts(path, [vr.side_key(data, s) for s in data['sides']])
    assert vr.outcome_of(data, latest) == ('decided', 'over')
    target = vr.side_key(data, 'under')
    rec = latest[target]
    wrong = [
        {'event_id': 'another'}, {'player_id': 'another'}, {'stat': 'assists'}, {'scope': 'map3'},
        {'provider_event_id': 'another'}, {'provider_player_id': 'another'}, {'platform': 'underdog'},
        {'sport': 'nhl'}, {'offer_id': 'other'}, {'side': 'over'}, {'line': 33.5}, {'value': 36},
        {'outcome': 'under'}, {'status': 'win'}, {'value': None}, {'settled_at': r['forecast_at']},
        {'settled_at': r['start_at']}, {'settled_at': M.iso(M.NOW + timedelta(days=1))},
        {'settled_at': '2026-12-19T20:00:00'}, {'settled_at': None}, {'revisions': rec['revisions'][:1]},
        {'revisions': [{**x, 'known_at': M.iso(M.NOW)} for x in rec['revisions']]},
        {'shadow': {**rec['shadow'], 'clock': 'supplied'}}, {'shadow': {}},
        {'shadow': {**rec['shadow'], 'forecast_inputs_hash': 'another'}},
        {'rules_applied': []}, {'settle_overlay': 'retired-rules'},
    ]
    for change in wrong:
        assert vr.outcome_of(data, {**latest, target: {**rec, **change}})[0] != 'decided', change
    unmarked = {k: v for k, v in rec.items() if k != 'settle_overlay'}
    assert vr.outcome_of(data, {**latest, target: unmarked})[0] != 'decided'
    # Simulate a reused provider offer id. The latest correction must replace, never rescue, the old decision.
    correction = _final(r, 'under', 36, third=True)
    correction.update(event_id='another', player_id='another', stat='assists', scope='map3')
    assert settle.record(path, correction) == 'correction'
    assert vr.evaluate(tmp_path, force=True)['letters'] == 0
    scored = next(iter(vr.read(tmp_path)['cohorts'].values()))
    assert scored['settled_offers'] == 0 and scored['exclusions'] == {'settlement_conflict': 1}


def test_unverified_capture_never_falls_back_to_an_earlier_forecast(tmp_path):
    r = _cohort_receipts(tmp_path, 1, 1)[0]
    ident, shadow_doc = r['identity'], r['shadow']
    for change in ({'identity': {**ident, 'player_id': 'valorant:vlr:other'}},
                   {'identity': {**ident, 'checked_at': r['start_at']}},
                   {'identity': {**ident, 'source_start': r['captured_at']}},
                   {'identity': {**ident, 'proof': {**ident['proof'], 'roster_basis': ['inferred']}}},
                   {'inputs_hash': 'unbound'}, {'inputs_known_through': r['start_at']}, {'quote_hash': 'unbound'},
                   {'shadow': {**shadow_doc, 'offer': {**shadow_doc['offer'], 'player_id': 'other'}}}):
        data = vr.compact({**r, **change}, 'fixture')[0][3]
        assert data['status'] == 'unverified_capture', change
    made = proto._t(r['captured_at']) + timedelta(seconds=1)
    M.put(tmp_path, dict(r, captured_at=M.iso(made), identity={**ident, 'event_id': 'valorant:vlr:other'}))
    vr.evaluate(tmp_path, force=True)
    c = next(iter(vr.read(tmp_path)['cohorts'].values()))
    assert c['selected'] == 1 and c['settled_offers'] == 0
    assert c['exclusions'] == {'forecast_refused:unverified_capture': 1}


def test_migration_reindexes_old_receipts_and_discards_legacy_gate_and_streak(tmp_path):
    r = _cohort_receipts(tmp_path, 1, 1)[0]
    old = tmp_path / 'valcod-release'
    old.mkdir()
    name = vr.cohort_name('valorant', 'prizepicks', 'standard', 'kills', 'maps1_2')
    p = M.artifact(old, sport='valorant', stat='kills', scope='maps1_2', name=name + '.json')
    legacy = json.loads(p.read_text())
    legacy['producer'] = 'valcod-release-1220'
    legacy['digest'] = proto.body_digest(legacy)
    vr._write_json(p, legacy)
    prior = tmp_path / 'valcod-release.db'
    db = sqlite3.connect(prior)
    try:
        vr._index(db)
        with db:
            db.execute("INSERT INTO meta VALUES ('cursor', '999')")
            db.execute("INSERT INTO meta VALUES ('streaks', ?)", (json.dumps({name: [[1, 320], [86401, 370]]}),))
    finally:
        db.close()
    vr._write_json(tmp_path / 'valcod-release-summary.json', {'complete': True, 'as_of': int(time.time())})
    assert not vr.read(tmp_path)
    for env in ({}, M.on('valorant', art=p)):
        assert not member._policy('valorant', r['shadow']['offer'], r, env, tmp_path)['letters']
    assert vr.evaluate(tmp_path)['index']['read'] == 1
    result = vr.read(tmp_path)['cohorts'][name]
    assert result['passing_looks'] == 0 and not result['letters'] and result['settled_offers'] == 1
    assert prior.is_file() and json.loads(p.read_text()) == legacy


def test_sealed_settlement_segments_are_read_in_batches(tmp_path, monkeypatch):
    from sports.new_sports import receipt_archive as ra
    _cohort_receipts(tmp_path, 6, 3)
    calls = []
    real = ra._lookup

    def spy(con, root, table, cols, where, params, rowid=None):
        calls.append(len(params))
        key = 'valorant|prizepicks|v0|over|32.5'
        body = {'settle_version': settle.VERSION, 'status': 'loss', 'offer_key': key, 'seq': 9, 'settled_at': V_AT,
                'outcome': 'under', 'value': 30}
        return [(key, 9, V_AT, 'loss', json.dumps(body))] if table == 'receipts' else []
    monkeypatch.setattr(ra, 'manifest', lambda con, table=None: [{'segment_id': 'x'}])
    monkeypatch.setattr(ra, '_lookup', spy)
    latest = vr.latest_receipts(tmp_path / settle.DB_NAME, [f'valorant|prizepicks|v{i}|{s}|32.5' for i in range(6)
                                                             for s in ('over', 'under')])
    assert calls == [12]                                                  # one batched scan, not one per key
    assert latest['valorant|prizepicks|v0|over|32.5']['outcome'] == 'under'   # higher archived seq wins
    assert real is not spy


def test_budget_and_partial_index_never_publish_and_never_wait(tmp_path, monkeypatch):
    _cohort_receipts(tmp_path, 8, 4)
    monkeypatch.setattr(vr, 'PAGE', 3)
    t = iter(range(0, 10000, 1))
    out = vr.evaluate(tmp_path, seconds=6, clock=lambda: next(t) * 1.0)   # 2 s per page with a 6 s budget: still behind
    assert out['state'] == 'indexing'
    s = vr.read(tmp_path)
    assert s['complete'] is False and s['state'] == 'indexing' and s['cohorts'] == {}
    assert not (tmp_path / vr.FOLDER).exists()
    assert vr.evaluate(tmp_path) == 'held_recent'                        # a held pass retries after 5 min, not 30
    monkeypatch.setattr(vr, '_wall', lambda: time.time() + vr.HELD_RETRY_S + 1)
    assert vr.evaluate(tmp_path) not in ('recent', 'held_recent')
    while vr.read(tmp_path).get('complete') is not True:
        vr.evaluate(tmp_path, force=True)
    assert vr.evaluate(tmp_path) == 'recent'


def test_board_cache_follows_the_default_root(tmp_path, monkeypatch):
    monkeypatch.setattr(member, '_default_root', lambda: tmp_path)
    assert vr.fingerprint(None, 'valorant', {}) == ()
    (tmp_path / vr.FOLDER).mkdir()
    # clock 1 s on: Windows time.time() ticks every 15.6 ms, so a file stat'd in the tick it was written can read ~0.2 us
    # in the future and _fresh (0 <= age) rejects it (~10% of local runs); this test is about the root, not freshness
    monkeypatch.setattr(vr, '_wall', lambda: time.time() + 1)
    (tmp_path / vr.FOLDER / 'valorant.prizepicks.standard.kills.maps1_2.json').write_text('{}')
    vr._PRINTS.clear()
    assert vr.fingerprint(None, 'valorant', {}) == ()           # not a valid authority, even with a fresh mtime
    assert vr.fingerprint(None, 'valorant', {'VAL_GRADES': '0'}) == ()


def test_shadow_runner_runs_the_evaluator_on_the_wall_clock(tmp_path):
    from sports.new_sports import shadow
    # rss pinned: the default guard reads THIS pytest process (VmRSS), which passes MAX_RSS_MB late in a full CI run and
    # stops the runner with status 'memory' (the guard has its own tests in test_new_sports_shadow_1211)
    out = shadow.run(tmp_path, env={shadow.ENV_FLAG: '1'}, sports=['valorant'], rss=lambda: 50.0)
    assert out['status'] in ('ok', 'budget'), out
    assert isinstance(out.get('valcod_release'), dict), out.get('valcod_release')
    off = shadow.run(tmp_path, env={shadow.ENV_FLAG: '1', 'SCOUT_VALCOD_RELEASE': '0'}, sports=['valorant'],
                     rss=lambda: 50.0)
    assert off['status'] in ('ok', 'budget'), off                       # the flag, not a memory stop, drops the evaluator
    assert 'valcod_release' not in off


# ---------------------------------------------------------------- second review (valcod-1220)

def test_only_receipts_an_overlay_rule_decided_are_stamped():
    ot = vs.settle_rows(vo(), V_ID, 'over', series(overtime=(2,)), settled_at=V_AT, env={})
    assert ot['settle_overlay'] == vs.OVERLAY_ID and vs.OVERLAY_ID.startswith(vs.TAG + ':')
    plain = vs.settle_rows(vo(), V_ID, 'over', series(), settled_at=V_AT, env={})
    assert 'settle_overlay' not in plain                                  # byte-identical to ns-settle-1
    assert plain == settle.settle(vo(), V_ID, 'over', series(), settled_at=V_AT)
    three = vs.settle_rows(vo('prizepicks'), V_ID, 'over', series(maps=(1, 2, 3)), settled_at=V_AT, env={})
    assert three['settle_overlay'] == vs.OVERLAY_ID
    assert vs.withdrawn(three, {}) is False and vs.withdrawn(three, {vs.PP_SWITCH: '0'}) is True
    assert vs.withdrawn(three, {vs.UD_SWITCH: '0'}) is False and vs.withdrawn(plain, {vs.UD_SWITCH: '0'}) is False


def test_stamped_receipts_feed_no_trial(tmp_path, monkeypatch):
    """A receipt an overlay rule decided is recorded (Track, evaluator) but feeds no private trial: no residual feedback,
    opponent / workload outcome or arrival hint (their versions hash settle.py only)."""
    from sports.new_sports import shadow, store
    from sports.tests import test_new_sports_shadow_1211 as S
    real = vs.settle_from_history

    def stamped(*a, **k):
        r = real(*a, **k)
        if r['status'] in settle.DECIDED:
            r['settle_overlay'] = vs.OVERLAY_ID
        return r
    monkeypatch.setattr(vs, 'settle_from_history', stamped)
    S.build(tmp_path, [S.offer()])
    # rss pinned (see test_shadow_runner_runs_the_evaluator_on_the_wall_clock): a memory stop would skip capture + settle
    first = shadow.run(tmp_path, env=S.ON, now=S.iso(S.NOW), rss=lambda: 50.0)
    assert first['status'] != 'memory', first
    store.append(tmp_path / 'wnba' / 'history.db', [S.game('p1', 0, pts=19, event='wnba:espn:E1', start=S.START)])
    out = shadow.run(tmp_path, env=S.ON, now=S.iso(S.START + timedelta(hours=5)), rss=lambda: 50.0)
    got = S.receipts(tmp_path, 'receipts', settle.DB_NAME)
    assert {r['status'] for r in got} == {'win', 'loss'} and all(r['settle_overlay'] == vs.OVERLAY_ID for r in got)
    assert sum(out['settle'].values()) == 2 and 'feedback' not in out    # unstamped, this run learns 1 (shadow test)


def test_rollback_withdraws_stamped_results_from_the_evaluator_and_track(tmp_path, monkeypatch):
    monkeypatch.delenv(vs.PP_SWITCH, raising=False)
    _cohort_receipts(tmp_path, 6, 3, extra={'settle_overlay': vs.OVERLAY_ID})
    name = vr.cohort_name('valorant', 'prizepicks', 'standard', 'kills', 'maps1_2')
    vr.evaluate(tmp_path, force=True)
    assert vr.read(tmp_path)['cohorts'][name]['settled_offers'] == 6
    monkeypatch.setenv(vs.PP_SWITCH, '0')
    vr.evaluate(tmp_path, force=True)
    c = vr.read(tmp_path)['cohorts'][name]
    assert c['settled_offers'] == 0 and c['exclusions'] == {'rule_unverified': 6}
    # member Track
    monkeypatch.delenv(vs.PP_SWITCH)
    f = {'sport': 'valorant', 'status': 'ok', 'platform': 'prizepicks', 'offer_id': 'o1', 'line': 20.5, 'market': 'kills',
         'period': 'maps1_2', 'identity': {'event_id': 'E', 'player_id': 'P'}, 'quote': {'sides': {'over': {}}}}
    rec = {'status': 'win', 'event_id': 'E', 'player_id': 'P', 'sport': 'valorant', 'stat': 'kills', 'scope': 'maps1_2',
           'line': 20.5, 'platform': 'prizepicks', 'outcome': 'over', 'value': 22, 'settle_overlay': vs.OVERLAY_ID}
    monkeypatch.setattr(member, '_forecast_by_id', lambda p, fid: f)
    monkeypatch.setattr(settle, 'history_of', lambda p, k: [rec])
    assert member.settle_answers(tmp_path, 'valorant', ['x'])['x']['sides']['over']['status'] == 'win'
    monkeypatch.setenv(vs.PP_SWITCH, '0')
    assert member.settle_answers(tmp_path, 'valorant', ['x']) == {}
    assert member.settle_answers(tmp_path, 'valorant', ['x']) == {} and os.environ[vs.PP_SWITCH] == '0'


def test_streak_needs_three_spaced_passing_looks_and_a_fail_resets_it():
    day, k = vr.STREAK_GAP_S, vr.STREAK_NEW
    s = vr._streak([], True, 0, 300)
    s = vr._streak(s, True, day - 1, 400)                                  # too soon: not counted
    assert s == [[0, 300]]
    s = vr._streak(s, True, day, 300 + k - 1)                              # too few new settled offers: not counted
    assert len(s) == 1
    s = vr._streak(vr._streak(s, True, day, 300 + k), True, 2 * day, 300 + 2 * k)
    assert len(s) == vr.STREAK_K == 3
    assert len(vr._streak(s, True, 3 * day, 300 + 3 * k)) == 3             # stays capped and published
    assert vr._streak(s, False, 3 * day, 999) == []                        # any complete failing look resets


def test_a_supplied_clock_never_reaches_the_gate(tmp_path):
    _cohort_receipts(tmp_path, 320, 320)
    vr.evaluate(tmp_path, force=True, now=time.time())
    name = vr.cohort_name('valorant', 'prizepicks', 'standard', 'kills', 'maps1_2')
    doc = json.loads((tmp_path / vr.LOOKS / (name + '.json')).read_text())
    assert doc['now_source'] == 'supplied_clock' and 'evaluated with a supplied clock' in proto.artifact_problems(
        doc, {**doc['cohort']})
    assert not (tmp_path / vr.FOLDER).exists() and vr.read(tmp_path)['letters_authorised'] == []


def test_an_expired_gate_file_gives_no_letter_through_the_cached_board(tmp_path, monkeypatch):
    _passing(tmp_path, monkeypatch)
    o = M.offer('valorant', 'live1', stat='kills', scope='maps1_2', line=32.5)
    M.offers_file(tmp_path, 'valorant', [o])
    M.put(tmp_path, M.receipt(o, p_over=0.72))
    env = M.on('valorant')
    member.run(tmp_path, env=env, sports=['valorant'])
    st, body = member.board(tmp_path, 'valorant', env=env)
    assert st == 200 and any(r['policy'].get('letters') for r in json.loads(body)['rows'] if 'policy' in r)
    assert member.board(tmp_path, 'valorant', env=env)[1] is body          # cached
    monkeypatch.setattr(vr, '_wall', lambda: time.time() + vr.STALE_S + 1)  # evaluator stalled for 6 h
    st, body = member.board(tmp_path, 'valorant', env=env)
    assert not any(r['policy'].get('letters') for r in json.loads(body)['rows'] if 'policy' in r)
    assert vr.env_for(tmp_path, 'valorant', {'platform': 'prizepicks', 'variant': 'standard', 'stat': 'kills',
                                             'scope': 'maps1_2'}, env) is env
    # SCOUT_VALCOD_RELEASE=0 stops letters at once (no new looks will come)
    monkeypatch.setattr(vr, '_wall', time.time)
    st, body = member.board(tmp_path, 'valorant', env={**env, vr.RELEASE_SWITCH: '0'})
    assert not any(r['policy'].get('letters') for r in json.loads(body)['rows'] if 'policy' in r)
    auth = next((tmp_path / vr.FOLDER).glob('*.json'))
    original = json.loads(auth.read_text())
    future_count = [*original['passing_looks'][:-1],
                    [original['passing_looks'][-1][0], original['counts']['settled_offers'] + 1]]
    for change in ({'passing_looks': future_count},
                   {'evaluated_at': M.iso(M.NOW - timedelta(hours=7))}, {'producer': 'valcod-release-1220'},
                   {'passing_looks': original['passing_looks'][:2]}, {'settle_rules': 'obsolete'},
                   {'evaluated_at': M.iso(M.NOW + timedelta(hours=1))}):
        changed = {**original, **change}
        changed['digest'] = proto.body_digest(changed)
        vr._write_json(auth, changed)
        _, cached = member.board(tmp_path, 'valorant', env=env)
        assert not any(r['policy']['letters'] for r in M.joined(json.loads(cached))), change
        vr._write_json(auth, original)
        _, restored = member.board(tmp_path, 'valorant', env=env)
        assert any(r['policy']['letters'] for r in M.joined(json.loads(restored)))


def test_sealed_forecast_segments_are_indexed_in_pages(tmp_path, monkeypatch):
    """A REAL sealed segment (receipt_archive.rotate): captures moved out of the live store are still indexed, page by page
    under the deadline, each segment once."""
    from sports.new_sports import forecast, receipt_archive as ra
    _cohort_receipts(tmp_path, 7, 7)
    with sqlite3.connect(tmp_path / forecast.DB_NAME) as con:
        rowids = [r[0] for r in con.execute('SELECT rowid FROM forecasts ORDER BY rowid')]
    monkeypatch.setattr(ra, '_candidates', lambda root, store, now, limit: (rowids[:-1], 10_000, 0))  # newest stays live
    assert ra.rotate(tmp_path, 'forecasts', max_rows=50)['status'] == 'archived'
    with sqlite3.connect(tmp_path / forecast.DB_NAME) as con:
        assert con.execute('SELECT COUNT(*) FROM forecasts').fetchone()[0] == 1     # 6 sealed, 1 live
    monkeypatch.setattr(vr, 'PAGE', 3)
    opened = []
    real_open = ra._open_segment
    monkeypatch.setattr(ra, '_open_segment', lambda root, e: opened.append(e['segment_id']) or real_open(root, e))
    st = vr.evaluate(tmp_path, force=True)
    name = vr.cohort_name('valorant', 'prizepicks', 'standard', 'kills', 'maps1_2')
    assert st['state'] == 'published' and st['index']['segments_read'] == 1 and st['index']['read'] == 7
    assert vr.read(tmp_path)['cohorts'][name]['settled_offers'] == 7
    vr.evaluate(tmp_path, force=True)
    assert len(opened) == 1                                                # an immutable segment is read once
    # a deadline mid-segment keeps the page cursor and holds (never a verdict from part of the record)
    (tmp_path / vr.INDEX).unlink()
    t = iter(range(0, 10000))
    held = vr.evaluate(tmp_path, force=True, seconds=9, clock=lambda: next(t) * 1.0)  # 1 s per clock read: one page
    assert held['state'] == 'indexing'
    with sqlite3.connect(tmp_path / vr.INDEX) as db:
        assert json.loads(db.execute("SELECT v FROM meta WHERE k='segment_cursor'").fetchone()[0])
    while not vr.read(tmp_path).get('complete'):
        vr.evaluate(tmp_path, force=True)
    assert vr.read(tmp_path)['cohorts'][name]['settled_offers'] == 7


def test_workload_recovery_skips_stamped_receipts(tmp_path, monkeypatch):
    """workload_recovery resolves counts-1 / deployment-2 outcomes straight from the latest receipt: a stamped one is
    rejected, an unstamped one still settles (the counts-1 test's own setup)."""
    from sports.tests import test_counts_trial as CT
    monkeypatch.setenv('RENDER_SERVICE_ID', 'test-service')               # the counts-1 test's own switches
    for k in ('SCOUT_OPPORTUNITY_TRIALS', 'SCOUT_SETTLED_FEEDBACK', 'SCOUT_OPPORTUNITY_VALORANT', 'SCOUT_OPPORTUNITY_COD',
              'SCOUT_NS_COUNTS_TRIAL', 'SCOUT_NS_COUNTS_VALORANT', 'SCOUT_NS_COUNTS_COD'):
        monkeypatch.setenv(k, '1')
    monkeypatch.setenv('SCOUT_LINE_FEEDBACK', '0')
    controls = CT.setup_offers(tmp_path, 'valorant')
    assert CT.trial.capture(tmp_path, room=lambda: True)['valorant']['saved']['forecast'] == 2
    f = controls['deaths']
    at = CT.op.ts(f['forecast_at'])
    CT.event_clock.log_schedule(tmp_path, 'valorant', [dict(sport='valorant', source=CT.model.SOURCE['valorant'],
                                id=f['event_id'], start=f['start_at'], status='scheduled',
                                observed_at=CT.op.iso(at + 200))], clock=lambda: at + 210)
    receipt = dict(settle_version=settle.VERSION, sport='valorant', platform=f['platform'], offer_id=f['offer_id'],
                   line=f['line'], event_id=f['event_id'], player_id=f['player_id'], stat=f['market'], scope=f['period'],
                   side='over', value=29, status='win', settled_at=CT.op.iso(at + 4500), outcome=1, revisions=[],
                   reason=None, rule=None, shadow=dict(clock='wall', forecast_inputs_hash=f['inputs_hash']),
                   settle_overlay=vs.OVERLAY_ID)
    settle.record(tmp_path / settle.DB_NAME, receipt)
    res = CT.retry.recover(tmp_path, budget=4, clock=lambda: at + 4600)['results']
    assert res.get('settled', 0) == 0 and res['rejected'] == 1
    plain = {k: v for k, v in receipt.items() if k != 'settle_overlay'}
    settle.record(tmp_path / settle.DB_NAME, dict(plain, value=30, settled_at=CT.op.iso(at + 4700)))
    assert CT.retry.recover(tmp_path, budget=4, clock=lambda: at + 9000)['results']['settled'] == 1


def test_gate_cache_returns_each_path_its_own_artifact(tmp_path):
    a, b = tmp_path / 'a.json', tmp_path / 'b.json'
    a.write_text(json.dumps({'n': 'a'}))
    b.write_text(json.dumps({'n': 'b', 'pad': 1}))
    assert nsp.load(a) == {'n': 'a'} and nsp.load(b)['n'] == 'b'
    assert nsp.load(a) == {'n': 'a'} and nsp._cache['key'][0] == str(a)  # the hit names the path just loaded
    assert nsp.load(b)['n'] == 'b' and nsp._cache['doc']['n'] == 'b'


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
