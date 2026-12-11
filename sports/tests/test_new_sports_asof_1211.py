"""A model replay must see the revision available at prediction time."""
import copy
import pytest
from sports.new_sports import store, research


def row(value, at):
    return {'sport':'cbb','player_id':'cbb:espn:1','event_id':'cbb:espn:2',
            'scope':'full_game','start':'2026-12-01T00:00:00+00:00',
            'known_at':at,'observed_at':at,'stats':{'pts':value},
            'opponent':'opponent','context':{}}


def test_replay_uses_original_then_corrected_revision(tmp_path):
    path=tmp_path/'history.db'
    original=row(12,'2026-12-02T00:00:00+00:00')
    correction=row(14,'2026-12-04T00:00:00+00:00')
    store.append(path,[original,correction])
    before='2026-12-03T00:00:00Z'
    old=store.history(path,'cbb','cbb:espn:1',as_of=before)
    assert len(old)==1 and old[0]['stats']['pts']==12
    assert store.history(path,'cbb','cbb:espn:1')[0]['stats']['pts']==14
    assert store.history(path,'cbb','cbb:espn:1',as_of='2026-12-01T12:00:00Z')==[]
    card=research.card([original,correction],'cbb','cbb:espn:1','points',13,
                       before=before,known_by=before)
    assert card['windows']['l10']=={'n':1,'over':0,'under':1,'push':0}
    assert card['grade'] is None


def test_newly_backfilled_old_games_are_not_pregame_evidence(tmp_path):
    path=tmp_path/'history.db'
    old_game=row(20,'2026-12-10T00:00:00+00:00')
    store.append(path,[old_game])
    assert not store.history(path,'cbb','cbb:espn:1',as_of='2026-12-05T00:00:00Z')
    assert research.card([old_game],'cbb','cbb:espn:1','points',13,
                         before='2026-12-05T00:00:00Z',known_by='2026-12-05T00:00:00Z')['games']==[]
    # Current research is allowed to show the real backfilled result.
    assert research.card([old_game],'cbb','cbb:espn:1','points',13,
                         before='2026-12-11T00:00:00Z')['average']==20


def test_future_and_naive_cutoffs_refused(tmp_path):
    path=tmp_path/'history.db';store.append(path,[row(1,'2026-12-02T00:00:00Z')])
    with pytest.raises(ValueError):
        store.history(path,'cbb','cbb:espn:1',as_of='2026-12-03')
    with pytest.raises(ValueError):
        research.card([],'cbb','cbb:espn:1','points',13,before='2026-12-03T00:00:00Z',
                      known_by='2026-12-04T00:00:00Z')
