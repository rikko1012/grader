import copy
from sports.new_sports.identity import resolve

NOW='2026-12-11T00:00:00Z'


def world():
    offer={'sport':'nhl','player':'Zach Benson','team':'BUF','teams':['BUF','EDM'],
           'start':'2026-12-12T00:00:00Z','event_id':'nhl:prizepicks:1','player_id':'nhl:prizepicks:2'}
    event={'sport':'nhl','id':'nhl:nhl:10','start':offer['start'],'observed_at':NOW,
           'status':'scheduled','teams':[{'id':7,'aliases':['BUF','Buffalo Sabres']},{'id':22,'aliases':['EDM','Edmonton Oilers']}]}
    player={'id':'nhl:nhl:8484145','sport':'nhl','name':'Zach Benson','team_id':7,'observed_at':NOW}
    return offer,event,player


def test_full_identity_proof_required():
    o,e,p=world();assert resolve(o,[e],[p],now=NOW)['resolved']
    e['teams'][1]['aliases']=['NYR'];assert not resolve(o,[e],[p],now=NOW)['resolved']


def test_same_name_wrong_team_or_sport_never_resolves():
    o,e,p=world();p['team_id']=22
    assert not resolve(o,[e],[p],now=NOW)['resolved']
    p['team_id']=7;p['sport']='mlb'
    assert not resolve(o,[e],[p],now=NOW)['resolved']


def test_duplicate_names_ambiguous_stale_or_different_start_refused():
    o,e,p=world();second={**p,'id':'nhl:nhl:999'}
    assert resolve(o,[e],[p,second],now=NOW)['reason']=='ambiguous_identity'
    p['observed_at']='2026-12-09T00:00:00Z'
    assert not resolve(o,[e],[p],now=NOW)['resolved']
    p['observed_at']=NOW;e['start']='2026-12-13T00:00:00Z'
    assert not resolve(o,[e],[p],now=NOW)['resolved']


def test_esports_opponent_is_required_when_book_omits_team_pair():
    o,e,p=world();o['teams']=[]
    assert not resolve(o,[e],[p],now=NOW)['resolved']
    o['opponent']='EDM'
    assert resolve(o,[e],[p],now=NOW)['resolved']


def test_started_event_is_refused_even_when_source_still_says_scheduled():
    o,e,p=world()
    o['start']=e['start']=NOW
    assert resolve(o,[e],[p],now=NOW)['reason']=='event_started'
    # A book's later start must not override an official event already underway.
    o['start']='2026-12-11T00:10:00Z'
    assert not resolve(o,[e],[p],now=NOW)['resolved']


def test_live_source_status_cannot_be_overridden_by_future_book_time():
    o,e,p=world();e['status']='live'
    assert not resolve(o,[e],[p],now=NOW)['resolved']
