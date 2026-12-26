"""A member turn changes order only. Exercise real issuance, carry and the forecast store."""
from contextlib import closing
import json
from types import SimpleNamespace

import pytest

from offer_contracts import expansion_context
from sports import expansion_board as board, expansion_forecasts as fc, expansion_research as research
from sports.tests.test_expansion_forecasts import fixture, NOW

LATER = '2026-11-17T23:01:00Z'


def _row(key, alternate=False, platform='prizepicks'):
    o, h = fixture()
    prefix = 'soccer:' + platform + ':'
    o.update(offer_id=key, platform=platform, event_id=prefix+'e', player_id=prefix+key, observed_at=NOW)
    if alternate:
        o.update(variant='demon', sides={'over': {}}, line=5.5)
    h.update(checked_at=NOW, fixture_binding=expansion_context.binding(o))
    return o, h


def _setup(tmp_path, monkeypatch):
    monkeypatch.setenv('SPORTS_SOCCER_FORECAST_TURN_1226', '1')
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path))
    a, ha = _row('A', True)
    b, hb = _row('B')
    m, hm = _row('M')
    rows = [a, b]
    facts = {research.key(o): h for o, h in [(a, ha), (b, hb), (m, hm)]}
    monkeypatch.setattr(board, 'board', lambda req: (200, {'offers': rows}))
    monkeypatch.setattr(research, 'saved', lambda sport: {'players': facts})
    assert fc.publish('soccer', NOW)['published'] == 2
    path = tmp_path/'soccer'/'forecasts.json'

    def saved():
        return json.loads(path.read_bytes())['forecasts']

    prior = saved()
    assert prior[fc.offer_key(a)]['grade'] == 'Lean'
    # Queue a new row behind an existing grade, followed by unlinked rows.
    rows.extend([m] + [dict(a, offer_id=str(i), player_id='unlinked'+str(i)) for i in range(509)])
    real = fc.make_forecast
    calls = []

    def counted(o, h, now):
        calls.append(o['offer_id'])
        return real(o, h, now)

    monkeypatch.setattr(fc, 'make_forecast', counted)
    monkeypatch.setattr(fc, 'time', SimpleNamespace(monotonic=lambda: len(calls)))
    return SimpleNamespace(**locals())


def test_rechecks_and_persists_once_before_interleaving_ordinary_new_line(tmp_path, monkeypatch):
    s = _setup(tmp_path, monkeypatch)
    report = fc.publish('soccer', LATER, budget_s=2)
    assert s.calls == ['A', 'M']
    assert report['pending']['member_turns'] == report['pending']['carried'] == 1
    published = s.saved()
    assert all(published[k] == v for k, v in s.prior.items())
    assert published[fc.offer_key(s.m)]['made_at'] == LATER
    with closing(fc.connect('soccer')) as c:
        assert c.execute('SELECT count(*) FROM forecasts').fetchone()[0] == 3
    # Re-run without a time cut. The same three frozen rows are issued exactly once.
    s.calls.clear()
    fc.publish('soccer', LATER, budget_s=600)
    assert len(set(s.calls)) == len(s.calls) == 512
    assert s.saved() == published


@pytest.mark.parametrize('fault', [
    'prior_changed', 'facts_changed', 'alternate_held', 'alternate_postponed', 'alternate_archived',
    'wrong_binding', 'new_postponed', 'future_proof', 'incomplete', 'rollback', 'full', 'deadline',
])
def test_cannot_take_a_turn_without_a_current_unchanged_unheld_alternate(tmp_path, monkeypatch, fault):
    s = _setup(tmp_path, monkeypatch)
    ka, km = fc.offer_key(s.a), fc.offer_key(s.m)
    if fault == 'prior_changed':
        s.prior[ka]['units'] = 1
        s.path.write_text(json.dumps({'sport': 'soccer', 'forecasts': s.prior}))
    elif fault == 'facts_changed':
        s.ha['games'][0]['value'] += 1
    elif fault == 'alternate_held':
        s.ha['identity'] = None
    elif fault == 'alternate_postponed':
        s.ha['event']['status'] = 'postponed'
    elif fault == 'alternate_archived':
        with closing(fc.connect('soccer')) as c:
            c.execute('UPDATE forecasts SET payload=? WHERE id=?', ('{"archived":"old"}', s.prior[ka]['id']))
            c.commit()
    elif fault == 'wrong_binding':
        s.hm['fixture_binding'] = 'stale'
    elif fault == 'new_postponed':
        s.hm['event']['status'] = 'postponed'
    elif fault == 'future_proof':
        s.hm['checked_at'] = '2026-11-18T00:00:00Z'
    elif fault == 'incomplete':
        s.hm['stats_complete'] = False
    elif fault == 'rollback':
        monkeypatch.setenv('SPORTS_SOCCER_FORECAST_TURN_1226', '0')
    elif fault == 'full':
        monkeypatch.setattr(fc, 'storage', lambda sport: {'full': True})
    report = fc.publish('soccer', LATER, budget_s=1 if fault == 'deadline' else 2)
    assert s.calls == (['A'] if fault == 'deadline' else ['A', 'B'])
    assert not report['pending'].get('member_turns')
    assert km not in s.saved()
    if fault in ('alternate_held', 'alternate_postponed', 'alternate_archived'):
        assert ka not in s.saved()
        assert report['pending']['carry_declined'] == 1
    if fault == 'facts_changed':
        assert s.saved()[ka]['id'] != s.prior[ka]['id']
        with closing(fc.connect('soccer')) as c:
            assert c.execute('SELECT count(*) FROM forecasts').fetchone()[0] == 3


def test_changed_market_is_never_replaced_by_older_issuance(tmp_path, monkeypatch):
    s = _setup(tmp_path, monkeypatch)
    old = fc.offer_key(s.m)
    s.m.update(revision='raised', line=3.5)
    s.m['sides'] = {}
    report = fc.publish('soccer', LATER, budget_s=2)
    assert s.calls == ['A', 'M']
    assert report['pending']['member_turns'] == 1
    assert old not in s.saved() and fc.offer_key(s.m) not in s.saved()
    assert s.saved() == s.prior
