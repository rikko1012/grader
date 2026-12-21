import copy
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace

import pytest
from gradecore import policy

from sports import expansion_forecasts as model, expansion_board as boards, expansion_research as research
from sports.expansion_history import atomic_json
from sports.tests.test_expansion_learning import setup, result

NOW='2026-11-17T23:00:00Z'


def fixture(sport='soccer'):
    offer={'sport':sport,'platform':'prizepicks','offer_id':'o1','revision':'r1',
           'player_id':'native:p','event_id':'native:e','stat':'shots','scope':'full_game',
           'variant':'standard','line':2.5,'start':'2026-11-18T18:00:00Z',
           'sides':{'over':{},'under':{}}}
    identity={'event_id':sport+':event:1','player_id':sport+':player:1',
              'competition':'eng.1' if sport=='soccer' else 'atp_challenger'}
    facts={'identity':identity,'scope':'regulation','context':{},'games':[],
           'event':{'event_id':identity['event_id'],'status':'scheduled','start':offer['start']}}
    for i,value in enumerate([5,2,4,3,5,2,4,1,3,4]):
        stamp=(datetime(2026,11,16,tzinfo=timezone.utc)-timedelta(days=i)).isoformat()
        facts['games'].append({'event_id':f'{sport}:old:{i}','date':stamp,'known_at':stamp,'value':value,
                               'source':'espn' if sport=='soccer' else '365scores'})   # a FORECAST_INPUTS source
    if sport=='tennis':
        offer.update(stat='games_won',scope='set1',line=4.5)
        facts['scope']='set1'
    return offer,facts


@pytest.mark.parametrize('sport',['soccer','tennis'])
def test_finite_predictive_distribution_and_shared_letters(sport):
    offer,facts=fixture(sport)
    f,reason=model.make_forecast(offer,facts,NOW)
    assert reason is None and f['grade']
    assert sum(f['p_'+s] for s in ('over','under','push'))==pytest.approx(1)
    assert f['p_side']==pytest.approx(f['p_'+f['side']])
    assert f['sample']==10 and f['units'] is None and f['calibrated'] is False
    assert f['p_over'] != sum(g['value']>offer['line'] for g in facts['games'])/10
    assert f['range80'][0]<=f['projection']<=f['range80'][1]


def test_integer_push_is_separate_and_chance_conditional():
    offer,facts=fixture();offer['line']=3
    f,_=model.make_forecast(offer,facts,NOW)
    assert f['p_push']>0
    assert f['p_side']==pytest.approx(f['p_'+f['side']]/(1-f['p_push']))


def test_only_offered_side_unknown_payout_not_invented(monkeypatch):
    # xrg-1 (PREREG_ADDENDUM_3, default ON) holds this row (projection 3.35 < half of 8.5 at 98.9%); pinned off so the test
    # keeps checking the unknown-payout letter path (xrg-1 is covered in sports/tests/test_expansion_elig_1204.py)
    monkeypatch.setenv('EXPANSION_RATIO_GUARD', '0')
    offer,facts=fixture();offer.update(sides={'under':{}},variant='goblin',line=8.5)
    f,_=model.make_forecast(offer,facts,NOW)
    # soccer-grades-1120: the letter of the model chance at 0U; the payout is still never invented (no EV / stake)
    assert f['side']=='under' and f['grade']==policy.letter_for(f['p_side']) and f['units']==0.0
    assert f['letter_basis']=='chance_payout_unknown' and f['grade_policy'] and 'not published' in f['stake_reason']


def test_one_sided_app_grades_only_the_offered_side():
    # decision 1 (2026-11-20): the offered side with its own chance (a low chance is a Lean), never the other side
    offer,facts=fixture();offer.update(line=8.5,sides={'over':{}})
    f,_=model.make_forecast(offer,facts,NOW)
    assert f['side']=='over' and f['p_side']<.5 and f['grade']==policy.LEAN and 'letter_basis' not in f
    assert f['grade']==policy.grade(f['p_side'],'prizepicks','standard').letter


def test_leakage_duplicates_wrong_period_and_too_few_are_refused():
    # soccer-grades-1120: under 5 exact games the count model still refuses; thin-1 (population prior) grades it
    offer,facts=fixture();facts['games']=facts['games'][:4]
    assert model.fit(offer,facts,NOW)[0]['thin_model']['games']==4
    facts['games']*=4
    assert model.fit(offer,facts,NOW)[0]['thin_model']['games']==4       # duplicates never count
    offer,facts=fixture();facts['scope']='first_half'
    assert model.fit(offer,facts,NOW)[1]=='history_period_mismatch'
    offer,facts=fixture()
    for game in facts['games']:game['known_at']='2026-11-18T20:00:00Z'
    assert model.fit(offer,facts,NOW)[0]['thin_model']['games']==0       # future-known rows never read


def test_cup_regulation_does_not_become_full_match():
    offer,facts=fixture();facts['identity']['competition']='fifa.world'
    assert model.fit(offer,facts,NOW)[1]=='extra_time_scope_unverified'


def test_tennis_format_surface_and_period_are_exact():
    offer,facts=fixture('tennis');offer.update(stat='aces',scope='full_game');facts['scope']='full_game'
    assert model.fit(offer,facts,NOW)[1]=='match_format_missing'
    facts['context']={'best_of':3,'surface':'Hard'}
    # soccer-grades-1120 thin-t2: no mismatched match is ever borrowed - the line gets the tour prior alone (n = 0)
    for game in facts['games']:game.update(best_of=5,surface='Hard')
    assert model.fit(offer,facts,NOW)[0]['thin_model']['games']==0
    for game in facts['games']:game.update(best_of=3,surface='Clay')
    assert model.fit(offer,facts,NOW)[0]['thin_model']['games']==0
    for game in facts['games']:game['surface']='Hard'
    assert model.fit(offer,facts,NOW)[0]['sample']==10


def test_zero_results_are_uncertain_not_certain_under():
    offer,facts=fixture()
    for game in facts['games']:game['value']=0
    offer['line']=.5
    f,_=model.make_forecast(offer,facts,NOW)
    assert 0<f['p_over']<1 and 0<f['p_under']<1 and f['projection']>0


def test_worker_freezes_inputs_reuses_issuance_and_rejects_revision(tmp_path,monkeypatch):
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR',str(tmp_path))
    offer,facts=fixture()
    monkeypatch.setattr(boards,'board',lambda req:(200,{'offers':[offer]}))
    monkeypatch.setattr(research,'saved',lambda sport:{'players':{research.key(offer):facts}})
    assert model.publish('soccer',NOW)['published']==1
    with model.connect('soccer') as c:
        original=c.execute('SELECT payload FROM forecasts').fetchone()[0]
    model.publish('soccer','2026-11-17T23:01:00Z')
    with model.connect('soccer') as c:
        assert c.execute('SELECT count(*) FROM forecasts').fetchone()[0]==1
        assert c.execute('SELECT payload FROM forecasts').fetchone()[0]==original
    assert len(model.attach('soccer',{'offers':[offer]})['forecasts'])==1
    assert model.attach('soccer',{'offers':[dict(offer,revision='moved')]})['forecasts']=={}
    facts['games'][0]['value']=8
    model.publish('soccer','2026-11-17T23:02:00Z')
    with model.connect('soccer') as c:
        assert c.execute('SELECT count(*) FROM forecasts').fetchone()[0]==2
        assert c.execute('SELECT payload FROM forecasts ORDER BY rowid').fetchone()[0]==original


def test_reviews_append_corrections_without_rewriting_forecasts(setup,monkeypatch):
    root,path,match,offer=setup
    offer.update(sport='tennis',variant='standard',player_id='native',event_id='native')
    _,facts=fixture('tennis')
    facts.update(identity={'competition':'atp','event_id':match['event_id'],'player_id':match['participants'][0]['id']},
                 scope='full_game',context={'best_of':3},
                 event={'event_id':match['event_id'],'start':offer['start'],'status':'scheduled'})
    for game in facts['games']:game.update(best_of=3,source='thescore')   # ATP aces: a FORECAST_INPUTS source
    monkeypatch.setattr(boards,'board',lambda req:(200,{'offers':[offer]}))
    monkeypatch.setattr(research,'saved',lambda sport:{'players':{research.key(offer):facts}})
    from sports import expansion_feedback
    import sqlite3
    from contextlib import closing
    assert model.publish('tennis',NOW)['published']==1
    assert expansion_feedback.run(boards.root('tennis'),'tennis', NOW)['predicted'] == 1
    with model.connect('tennis') as c:original=c.execute('SELECT payload FROM forecasts').fetchone()[0]
    result(setup,10,'2026-11-18T18:00:00Z')
    assert model.settle('tennis','2026-11-18T18:30:00Z')['added']==1
    assert model.settle('tennis','2026-11-18T18:31:00Z')['added']==0
    result(setup,3,'2026-11-18T19:00:00Z')
    assert expansion_feedback.run(boards.root('tennis'),'tennis','2026-11-18T18:31:00Z')['learned'] == 1
    assert model.settle('tennis','2026-11-18T19:30:00Z')['added']==1
    assert expansion_feedback.run(boards.root('tennis'),'tennis','2026-11-18T19:30:00Z')['learned'] == 1
    with closing(sqlite3.connect(boards.root('tennis')/'residual-v1.db')) as feedback:
        assert feedback.execute('SELECT actual FROM trials').fetchall() == [(3,)]
    with model.connect('tennis') as c:
        assert c.execute('SELECT payload FROM forecasts').fetchone()[0]==original
        reviews=[json.loads(r[0]) for r in c.execute('SELECT payload FROM reviews ORDER BY rowid')]
    assert [r['actual'] for r in reviews]==[10,3]
    assert all(r['book_settlement'] is False for r in reviews)


def test_started_canonical_event_and_future_context_cannot_publish():
    offer,facts=fixture();facts['event']['status']='in_progress'
    assert model.fit(offer,facts,NOW)[1]=='canonical_event_not_scheduled'
    offer,facts=fixture('tennis');facts['context']={'surface':'Hard','surface_known_at':'2026-11-19T00:00:00Z'}
    assert model.fit(offer,facts,NOW)[1]=='future_context'


def test_st1_attach_names_the_publication_time(tmp_path, monkeypatch):
    """sweep 2026-11-23 ST-1: the member board tests the publication's freshness (forecasts_at), not the frozen made_at."""
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path))
    offer, facts = fixture()
    monkeypatch.setattr(boards, 'board', lambda req: (200, {'offers': [offer]}))
    monkeypatch.setattr(research, 'saved', lambda sport: {'players': {research.key(offer): facts}})
    model.publish('soccer', NOW)
    model.publish('soccer', '2026-11-18T17:30:00Z')            # 18.5 h later, same revision: the frozen made_at stays
    out = model.attach('soccer', {'offers': [offer]})
    (f,) = out['forecasts'].values()
    assert out['forecasts_at'] == '2026-11-18T17:30:00Z' and f['made_at'] <= NOW


def test_st2_offer_briefly_off_the_board_keeps_its_saved_letter(tmp_path, monkeypatch):
    """sweep 2026-11-23 ST-2: a PrizePicks league-tab row leaves board.json for a few minutes (300 s age rule) and returns.
    A publish in that gap used to drop its key, so the row came back with no letter until the next publish."""
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path))
    offer, facts = fixture()
    live = {'offers': [offer]}
    monkeypatch.setattr(boards, 'board', lambda req: (200, live))
    monkeypatch.setattr(research, 'saved', lambda sport: {'players': {research.key(offer): facts}})
    first = model.publish('soccer', NOW)
    assert first['published'] == 1
    saved = model.attach('soccer', {'offers': [offer]})['forecasts']
    live['offers'] = []                                        # off the board at this publish
    out = model.publish('soccer', '2026-11-17T23:03:00Z')
    assert out['published'] == 1 and out['pending'].get('carried_off_board') == 1
    assert model.attach('soccer', {'offers': []})['forecasts'] == {}           # nothing served while it is off the board
    live['offers'] = [offer]                                   # back on the board: the saved letter at once
    back = model.attach('soccer', {'offers': [offer]})
    assert back['forecasts'] == saved and back['forecasts_at'] == '2026-11-17T23:03:00Z'
    # a moved line (new revision) never matches the carried entry
    assert model.attach('soccer', {'offers': [dict(offer, revision='moved')]})['forecasts'] == {}
    # after the start the carried entry is dropped
    live['offers'] = []
    assert model.publish('soccer', '2026-11-18T18:00:01Z')['published'] == 0


def test_st2_on_board_offer_without_a_forecast_now_is_not_given_its_old_letter(tmp_path, monkeypatch):
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path))
    offer, facts = fixture()
    monkeypatch.setattr(boards, 'board', lambda req: (200, {'offers': [offer]}))
    players = {'players': {research.key(offer): facts}}
    monkeypatch.setattr(research, 'saved', lambda sport: players)
    assert model.publish('soccer', NOW)['published'] == 1
    players['players'] = {}                                    # research gone: make_forecast refuses this offer now
    out = model.publish('soccer', '2026-11-17T23:03:00Z')
    assert out['published'] == 0 and 'carried_off_board' not in out['pending']


def test_st2_carry_never_evicts_a_current_entry_and_fills_soonest_first():
    cur = {'c': {'start': '2026-11-18T10:00:00Z', 'pad': 'x' * 200}}
    prev = {'late': {'start': '2026-11-19T10:00:00Z', 'pad': 'y' * 200}, 'soon': {'start': '2026-11-18T09:00:00Z', 'pad': 'z' * 200},
            'past': {'start': '2026-11-17T22:00:00Z'}, 'arch': {'start': '2026-11-19T00:00:00Z', 'archived': 'f'},
            'c': {'start': '2026-11-18T10:00:00Z', 'old': True}, 'onb': {'start': '2026-11-19T00:00:00Z'}}
    limit = sum(model._entry_bytes(k, v) for k, v in cur.items()) + 64 + model._entry_bytes('soon', prev['soon'])
    got = model.carry_off_board(prev, cur, {'onb'}, NOW, limit=limit)
    assert got == {'soon': prev['soon']}
    assert set(model.carry_off_board(prev, cur, {'onb'}, NOW)) == {'soon', 'late'}


def test_st2_a_moved_line_is_superseded_not_carried(tmp_path, monkeypatch):
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path))
    offer, facts = fixture()
    live = {'offers': [offer]}
    monkeypatch.setattr(boards, 'board', lambda req: (200, live))
    monkeypatch.setattr(research, 'saved', lambda sport: {'players': {research.key(offer): facts}})
    assert model.publish('soccer', NOW)['published'] == 1
    live['offers'] = [dict(offer, revision='moved', line=3.5)]
    out = model.publish('soccer', '2026-11-17T23:03:00Z')
    assert 'carried_off_board' not in out['pending']
    saved = json.loads((tmp_path / 'soccer' / 'forecasts.json').read_text(encoding='utf-8'))['forecasts']
    assert all(v['offer_revision'] == 'moved' for v in saved.values())


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
