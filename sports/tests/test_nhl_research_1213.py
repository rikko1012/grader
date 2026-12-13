"""Offer history remains independent of price and prediction."""
import pytest
from sports.new_sports import identity

AT = '2026-12-13T18:35:00+00:00'
GAME = '2026-12-14T01:00:00+00:00'
OFFER = dict(sport='nhl', platform='underdog', player='Jeff Viel', team='TB', opponent='STL',
             teams=['TB','STL'], player_id='nhl:underdog:d1023827-0aa8-4727-9b39-ab65a78c0169',
             event_id='nhl:underdog:201666',start=GAME)
EVENT = dict(id='nhl:nhl:2026020530',sport='nhl',source='nhl',observed_at=AT,start=GAME,status='scheduled',
             teams=[dict(id=14,aliases=['TBL']),dict(id=19,aliases=['STL'])])
VIEL = dict(sport='nhl',id='nhl:nhl:8479705',name='Jeffrey Viel',team_id=14,observed_at=AT)


@pytest.mark.parametrize('memo', [None,{}])
def test_verified_tampa_alias(memo):
    proof = identity.resolve(OFFER,[EVENT],[VIEL],now=AT,memo=memo)
    assert proof['resolved'] and proof['player_id']==VIEL['id']
    assert proof['team_id']==14 and proof['opponent_id']==19


@pytest.mark.parametrize('wrong', [
    dict(team_id=19),dict(id='nhl:nhl:8479706'),dict(sport='mlb'),
    dict(name='Jeffrey Viel II'),dict(name='A. Viel'),dict(observed_at='2026-12-13T12:34:59Z')
])
def test_not_generalized(wrong):
    assert not identity.resolve(OFFER,[EVENT],[dict(VIEL,**wrong)],now=AT)['resolved']


def test_both_identities_refused_and_other_books_untouched():
    other = dict(VIEL,id='nhl:nhl:8479706',name='Jeff Viel')
    assert identity.resolve(OFFER,[EVENT],[VIEL,other],now=AT).get('reason')=='ambiguous_identity'
    for clash in [dict(platform='prizepicks'),dict(player_id='nhl:underdog:other')]:
        assert not identity.resolve(dict(OFFER,**clash),[EVENT],[VIEL],now=AT)['resolved']
    assert identity.resolve(dict(OFFER,player='Jeffrey Viel'),[EVENT],[VIEL],now=AT)['resolved']
