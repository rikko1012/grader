"""soccer-collapse-1201, esports side (workspace_expansion): the member soccer / tennis board's coverage per build against the build
before. A drop of half or more is logged with its side - "offers" (the sports service's current offers fell; its quotes job
classes the cause), "identity_missing" (offers stayed, their research identity did not: a mapping failure) or "history_missing"
(identity there, no saved games / graded forecast: an incomplete history load) - and served at /admin/expansion_watch.json.
An offer that is still current but whose research did not load is "not confirmed" on a slip recheck (retry), never "gone".
No sports import (root tests may not import sports)."""
import hashlib
import json
from datetime import datetime, timedelta, timezone

import pytest

import workspace_expansion as we
import workspace_sports


def offer(i, now):
    return {'sport': 'soccer', 'platform': 'prizepicks', 'offer_id': f'o{i}', 'revision': 'r1', 'player_id': f'p{i}',
            'event_id': 'e1', 'player': f'Player {i}', 'team': 'Example FC', 'opponent': 'Test FC', 'role': 'Forward',
            'match': 'Example vs Test', 'stat': 'shots', 'label': 'Shots', 'scope': 'full_game', 'variant': 'standard',
            'line': 1.5, 'start': (now + timedelta(hours=3)).isoformat(), 'observed_at': now.isoformat(),
            'sides': {'over': {}, 'under': {}}}


def research(i, now, games=True, identity=True):
    r = {'scope': 'regulation', 'games': [{'event_id': f'g{k}', 'date': (now - timedelta(days=k + 1)).isoformat(),
                                           'opponent': 'X', 'value': k % 4, 'source': 'espn', 'known_at': now.isoformat()}
                                          for k in range(10)] if games else [],
         'stats': [], 'context': {}}
    if identity:
        r['identity'] = {'event_id': 'soccer:event:1', 'player_id': f'soccer:player:{i}', 'competition': 'eng.1'}
    return r


def doc(n=20, keep_offers=None, identity_ok=None, games_ok=None):
    now = datetime.now(timezone.utc)
    offers = [offer(i, now) for i in range(n if keep_offers is None else keep_offers)]
    res = {}
    for i, o in enumerate(offers):
        ident = identity_ok is None or i < identity_ok
        g = games_ok is None or i < games_ok
        res[we._key(o)] = research(i, now, games=g, identity=ident)
    return {'sport': 'soccer', 'offers': offers, 'research': res, 'research_at': now.isoformat(),
            'sources': {'prizepicks': {'ok': True, 'checked_at': now.isoformat()}}}


class Srv:
    def shared(self, key, fn, ttl=0):
        return fn()


@pytest.fixture
def feed(monkeypatch):
    we.reset()
    we._WATCH.clear()
    box = {}
    monkeypatch.setattr(workspace_sports, 'call', lambda srv, path, query=None, **kw: (box['doc'], None))
    yield box
    we._WATCH.clear()
    we.reset()


def build(feed, d):
    feed['doc'] = d
    return json.loads(we._build(Srv(), 'soccer')[1])


def events():
    return we.watch_doc()['sports']['soccer']['events']


def test_steady_builds_log_nothing_and_the_member_answer_is_unchanged(feed):
    a = build(feed, doc())
    b = build(feed, doc())
    keys = ('current_offers', 'with_history', 'pending_history')
    assert [a['coverage'][k] for k in keys] == [b['coverage'][k] for k in keys] == [20, 20, 0]
    assert set(a['coverage']) == set(keys) | {'history_at'}
    assert set(a) == {'sport', 'records', 'feeds', 'coverage', 'platforms'}         # nothing new on a member answer
    assert events() == [] and we.watch_doc()['sports']['soccer']['builds'] == 2


def test_offers_falling_is_classed_offers(feed, capsys):
    build(feed, doc())
    build(feed, doc(keep_offers=1))
    ev = events()
    assert [e['cause'] for e in ev] == ['offers']
    assert ev[0]['before']['current_offers'] == 20 and ev[0]['after']['current_offers'] == 1
    assert 'expansion board drop:' in capsys.readouterr().err


def test_identity_missing_is_classed_identity_missing(feed):
    build(feed, doc())
    build(feed, doc(identity_ok=2))
    assert [e['cause'] for e in events()] == ['identity_missing']
    assert we.watch_doc()['sports']['soccer']['counts'] == {'identity_missing': 1}


def test_history_missing_is_classed_history_missing(feed):
    build(feed, doc())
    build(feed, doc(games_ok=2))
    assert [e['cause'] for e in events()] == ['history_missing']


def test_small_or_partial_drops_are_not_events(feed):
    build(feed, doc(n=8))
    build(feed, doc(n=8, keep_offers=1))                  # under WATCH_MIN before
    build(feed, doc(n=20))
    build(feed, doc(n=20, keep_offers=11))                # 45 %: under WATCH_DROP
    assert events() == []


def test_a_current_offer_without_loaded_history_is_retry_on_recheck_never_gone(feed, monkeypatch):
    build(feed, doc())
    d = doc(games_ok=0)
    feed['doc'] = d
    monkeypatch.setattr(we, 'snapshot', lambda srv, sport: (we._build(srv, sport), we._SNAP.get(sport))[1])
    o = d['offers'][3]
    rid = 'e-' + hashlib.sha256(str(o['offer_id']).encode()).hexdigest()[:24]
    leg = {'book': 'prizepicks', 'row_id': rid, 'side': 'over', 'line': 1.5, 'rev': 'r1'}
    out = we.check_leg(Srv(), leg, 'soccer', datetime.now(timezone.utc))
    assert out['ok'] is False and [p['code'] for p in out['problems']] == ['retry']
    gone = we.check_leg(Srv(), dict(leg, row_id='e-' + '0' * 24), 'soccer', datetime.now(timezone.utc))
    assert [p['code'] for p in gone['problems']] == ['gone']                 # a withdrawn offer is still gone at once


def test_admin_route_serves_the_watch(feed):
    import server
    build(feed, doc())
    src = open(server.__file__, encoding='utf-8').read()
    assert '"/admin/expansion_watch.json" and self.authed(q.get("token"))' in src
    json.dumps(we.watch_doc())
