"""A card can show verified regulation results without changing its decision."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

import workspace_expansion as wx
from tests.test_expansion_main_board import forecast_fixture, source


def fixture():
    doc = source('soccer')
    o = doc['offers'][0]
    q = doc['research'][wx._key(o)]
    o.update(player='Sample Player', role='Midfielder', team='Riyadh', opponent='Hilal',
             stat='passes_attempted', label='Passes Attempted', line=39.5)
    q['identity'].update(competition='ksa.1', event_id='soccer:espn:ksa.1:1:1',
                         player_id='soccer:player:espn:12345')
    q.update(event=dict(event_id=q['identity']['event_id'], start=o['start'], status='scheduled'),
             checked_at=o['observed_at'], stats_complete=True, stats=[])
    for i, g in enumerate(q['games']):
        g.update(event_id=f'soccer:espn:ksa.1:{10+i}:{10+i}', source='fotmob', value=35+i)
    empty = dict(q, games=[])
    f = dict(forecast_fixture(o, empty), side='under', p_under=.7, p_over=.3,
             grade='Lean', units=0, sample=0, projection=29.7, range80=[10, 50],
             thin_model=dict(version='thin-2', group='M', games=0, tier='failed', m0=29.7))
    r = wx._record(o, empty, f)
    alt = dict(o, platform='underdog', offer_id='second', line=45.5)
    alt_q = deepcopy(q)
    target = dict(rec=r, offer=o, research=empty, forecast=f)
    donor = dict(rec=wx._record(alt, alt_q), offer=alt, research=alt_q)
    pk = (r['event']['id'], r['player']['key'], o['stat'], o['scope'])
    return dict(index={('prizepicks', 'a'): target, ('underdog', 'b'): donor},
                props={pk: [('prizepicks', 'a'), ('underdog', 'b')]})


def card(snap):
    before = deepcopy(snap)
    status, payload = wx.line_doc(None, 'soccer', 'prizepicks', 'a', snap)
    assert status == 200 and before == snap
    return payload


@pytest.mark.parametrize('own', [True, False])
def test_position_prior_is_not_reported_as_using_the_player_log(monkeypatch, own):
    for k in ('EXPANSION_ELIG_ZERO_STAKE', 'EXPANSION_ELIG_DISPLAY', 'EXPANSION_CHANCE_WITHHOLD'):
        monkeypatch.setenv(k, '1')
    snap = fixture()
    target, donor = snap['index'].values()
    if own:
        target['research']['games'] = deepcopy(donor['research']['games'])
        target['rec'] = wx._record(target['offer'], target['research'], target['forecast'])
        donor['research']['games'] = []
    payload = card(snap)
    hist = payload['history']
    assert hist['tally'] == dict(n=10, over=5, under=5, push=0)
    assert len(hist['series']) == 20 and hist['avg'] == 39.5
    # No chance is shown, so nothing speaks of an estimate; the hold gives the one reason (cards audit, Dec 31, 2026).
    assert hist['scope'] == 'regulation' and hist['research_note'] == 'Recent games are shown for research.'
    context = {row['label']:row['value'] for row in payload['context']['rows']}
    assert 'Forecast sample' not in context and context['Verified results'] == 20
    assert context['Prediction method'] == 'Midfielder average'
    assert payload['record'] == target['rec'] and payload['forecast']['sample'] == 0
    assert payload['record']['scout']['units'] == 0 and payload['forecast']['grade'] == 'Lean'
    assert payload['record']['slip_ok'] is False
    assert 'p_side' not in payload['forecast'] and wx.elig_hold(target['forecast']) == 'zero'


@pytest.mark.parametrize('case', [
    'different_club', 'opponent', 'player', 'period', 'role', 'date', 'future', 'gated',
    'incomplete', 'stale', 'collision', 'contradiction', 'mixed_stat', 'book_only',
    'foreign', 'inactive', 'unverified', 'current_event', 'unplayed', 'expired', 'other_stat',
])
def test_research_never_crosses_the_identity_or_time_boundary(case, monkeypatch):
    snap = fixture()
    target, donor = snap['index'].values()
    q, p, o = donor['research'], donor['rec']['player'], donor['offer']
    game = q['games'][0]
    if case == 'different_club':
        p['team'] = o['team'] = 'Other'
    if case == 'opponent':
        p['opponent'] = 'Other'
    if case == 'player':
        p['id'] = q['identity']['player_id'] = 'soccer:player:espn:999'
    if case == 'period':
        q['scope'] = 'first_half'
    if case == 'role':
        p['role'] = 'Forward'
    if case == 'date':
        q['event']['start'] = o['observed_at']
    if case == 'future':
        game['known_at'] = o['start']
    if case == 'gated':
        game['competition'] = 'eng.1'
        monkeypatch.setenv('SOCCER_XCOMP_HISTORY', '0')
    if case == 'incomplete':
        q['stats_complete'] = False
    if case == 'stale':
        q['checked_at'] = game['date']
    if case == 'collision':
        game['event_id'] = q['games'][1]['event_id']
    if case == 'contradiction':
        more = deepcopy(donor)
        more['research']['games'][0]['value'] += 1
        snap['index']['other'] = more
        next(iter(snap['props'].values())).append('other')
    if case == 'mixed_stat':
        game['stat'] = 'shots'
    if case == 'other_stat':
        o['stat'] = 'shots'
    if case == 'book_only':
        target['rec']['event']['id_kind'] = 'prizepicks'
    if case == 'foreign':
        game['event_id'] = 'soccer:espn:eng.1:88:88'
    if case == 'inactive':
        q['event']['status'] = 'cancelled'
    if case == 'unverified':
        q['identity'] = {}
    if case == 'current_event':
        game['event_id'] = q['identity']['event_id']
    if case == 'unplayed':
        game['date'] = o['start']
    if case == 'expired':
        o['observed_at'] = (datetime.now(timezone.utc) - timedelta(minutes=6)).isoformat()
    hist = card(snap)['history']
    assert not hist['series'] and not hist['tally']['n'] and 'research_note' not in hist


def test_soccer_recovery_compares_the_clock_at_source_precision(monkeypatch):
    from math import nextafter
    snap = fixture()
    target, donor = snap['index'].values()
    checked = wx._soccer_stamp(target['research']['checked_at'])
    # time.time() and datetime.timestamp() can disagree within one microsecond.
    monkeypatch.setattr(wx.time, 'time', lambda: nextafter(checked, 0.0))
    assert card(snap)['history']['tally']['n'] == 10
    # Even the smallest representable future source timestamp is rejected.
    future = datetime.fromisoformat(donor['research']['checked_at']) + timedelta(microseconds=1)
    donor['research']['checked_at'] = future.isoformat()
    assert not card(snap)['history']['series']


def test_recovered_log_without_prior_never_claims_position_average():
    snap = fixture()
    target = snap['index']['prizepicks', 'a']
    target['forecast'] = None
    target['rec'] = wx._record(target['offer'], target['research'])
    payload = card(snap)
    assert payload['forecast'] is None
    assert payload['history']['research_note'] == 'Recent games are shown for research only.'


@pytest.mark.parametrize("enabled", [True, False])
def test_card_attributes_the_offered_line_only_when_used(monkeypatch, enabled):
    from offer_contracts import expansion_px, expansion_reliability

    monkeypatch.setenv("EXPANSION_PX1", "1" if enabled else "0")
    snap = fixture()
    target, donor = snap["index"].values()
    raw = dict(target["forecast"], model_version=expansion_reliability.COUNT,
               projection=29.7197, p_under=.60, p_over=.40, p_side=.60)
    raw["thin_model"] = dict(raw["thin_model"], m0=raw["projection"])
    f = expansion_px.correct(raw, lambda p: "Lean")
    target["forecast"] = f
    target["research"]["games"] = deepcopy(donor["research"]["games"][:8])
    target["rec"] = wx._record(target["offer"], target["research"], f)
    payload = card(snap)
    context = {r["label"]: r["value"] for r in payload["context"]["rows"]}
    assert context["Verified results"] == 8
    assert "Forecast sample" not in context and payload["history"]["research_note"] == "Recent games are shown for research."
    assert payload["forecast"]["projection"] == pytest.approx(36.663713 if enabled else 29.7197)
    assert context["Prediction method"].startswith("Midfielder average")
    assert ("offered line" in context["Prediction method"]) is enabled
    assert payload["record"]["scout"]["p_side"] is None
    assert payload["record"]["scout"]["units"] == 0 and not payload["record"]["slip_ok"]
