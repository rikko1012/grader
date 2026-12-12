"""bc-1212 (owner 2026-12-12 "Fix the full board, we should have all lines for all sports"): every current standard line a book
offers is on the member board, with or without a letter.

1. Soccer / tennis (workspace_expansion._build): an offer whose player / match is not linked to our results, or with no saved
   games and no lettered forecast, was left off the board (counted as pending only). It is now a view-only row: no letter, no
   stake, no chance, main's "No forecast" words, never on a slip or tracked. EXPANSION_VIEW_ONLY=0 = the old hide.
2. "Open in Underdog" answered 409 on every tennis / Dota line: their entry_link always returned None. Both now build
   Underdog's market link (pplink.ud_link) from Underdog's own over_under id read with the line; no ids, no link (never invented).
Each test here fails on origin/main 279d61e4."""
import json
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest

import pplink
import workspace_expansion as wexp
import workspace_sports

OU = str(uuid.UUID(int=0x1234))


def _offer(sport, oid, **kw):
    now = datetime.now(timezone.utc)
    o = {'sport': sport, 'platform': 'prizepicks', 'offer_id': oid, 'revision': 'rev-' + oid,
         'player_id': f'{sport}:prizepicks:p-{oid}', 'event_id': f'{sport}:prizepicks:e-{oid}', 'player': f'Player {oid}',
         'team': 'Example FC', 'opponent': 'Test FC', 'role': '', 'match': 'Example FC · Test FC', 'teams': ['Example FC', 'Test FC'],
         'stat': 'shots', 'label': 'Shots', 'scope': 'full_game', 'variant': 'standard', 'line': 2.5,
         'start': (now + timedelta(hours=3)).isoformat(), 'observed_at': now.isoformat(),
         'sides': {'over': {'multiplier': None}, 'under': {'multiplier': None}}}
    o.update(kw)
    return o


def _doc(sport):
    now = datetime.now(timezone.utc)
    linked = _offer(sport, 'linked')
    unlinked = _offer(sport, 'unlinked')
    nogames = _offer(sport, 'nogames')
    demon = _offer(sport, 'demon', variant='demon')
    ud = _offer(sport, 'ud1', platform='underdog', variant='balanced', ud_ids=[OU, 987, 'Game'])
    games = [{'event_id': f'{sport}:old:{i}', 'date': (now - timedelta(days=i + 1)).isoformat(), 'opponent': f'O{i}',
              'value': i % 5, 'source': 'espn', 'known_at': now.isoformat()} for i in range(12)]
    ident = lambda o: {'event_id': f'{sport}:event:1', 'player_id': f'{sport}:player:{o["offer_id"]}', 'competition': 'eng.1'}
    research = {wexp._key(linked): {'identity': ident(linked), 'scope': 'full_game', 'games': games},
                wexp._key(ud): {'identity': ident(ud), 'scope': 'full_game', 'games': games},
                wexp._key(nogames): {'identity': ident(nogames), 'scope': 'full_game', 'games': []},
                wexp._key(unlinked): {'identity': None, 'scope': 'regulation', 'games': []}}
    return {'sport': sport, 'offers': [linked, unlinked, nogames, demon, ud], 'research': research,
            'research_at': now.isoformat(), 'built_at': now.isoformat(),
            'sources': {'prizepicks': {'ok': True, 'checked_at': now.isoformat()},
                        'underdog': {'ok': True, 'checked_at': now.isoformat()}}}


@pytest.fixture
def boards(monkeypatch):
    monkeypatch.setenv('SCOUT_SOCCER_ENABLED', '1')
    monkeypatch.setenv('SCOUT_TENNIS_ENABLED', '1')
    monkeypatch.delenv('EXPANSION_VIEW_ONLY', raising=False)
    docs = {s: _doc(s) for s in wexp.SPORTS}

    def call(srv, path, query=None, **kw):
        assert path == '/api/sports/expansion/board'
        return docs[query['sport']], None
    monkeypatch.setattr(workspace_sports, 'call', call)
    wexp.reset()
    yield docs
    wexp.reset()


class _Srv:
    def shared(self, key, fn, ttl=0, **kw):
        return fn()


@pytest.mark.parametrize('sport', wexp.SPORTS)
def test_every_offered_standard_line_is_on_the_board_unlinked_ones_view_only(boards, sport):
    snap = wexp.snapshot(_Srv(), sport)
    doc = json.loads(snap['body'])
    by = {r['offer']['offer_id']: r for r in doc['records']}
    rid = lambda oid: 'e-' + __import__('hashlib').sha256(oid.encode()).hexdigest()[:24]
    # the linked line, the unlinked line, the no-history line and the Underdog line; the PrizePicks demon stays off (every board
    # is standard-only)
    assert set(by) == {rid('linked'), rid('unlinked'), rid('nogames'), rid('ud1')}
    for oid in ('unlinked', 'nogames'):
        r = by[rid(oid)]
        sc = r['scout']
        assert sc['grade'] is None and sc['units'] is None and sc['stake_reason'] is None
        assert sc['p_side'] is sc['p_over'] is sc['p_under'] is sc['projection'] is None
        assert sc['hold'] == {'short': 'No forecast', 'reason': 'Grader has no forecast for this line.'}
        assert sc['validation']['label'] == 'No forecast'
        assert r['view_only'] is True and r['slip_ok'] is False and r['research_only'] is True
    u = by[rid('unlinked')]
    assert u['event']['id'] == f'{sport}:prizepicks:e-unlinked' and u['event']['id_kind'] == 'prizepicks'   # the feed's own id
    assert u['player']['key'] == f'{sport}:prizepicks:p-unlinked'
    assert 'view_only' not in by[rid('linked')] and by[rid('linked')]['scout']['hold']['short'] == 'Player research'
    # coverage keeps its meaning (lines with history) and names the view-only rows
    assert doc['coverage']['current_offers'] == 4 and doc['coverage']['with_history'] == 2
    assert doc['coverage']['pending_history'] == 2 and doc['coverage']['view_only'] == 2
    # the card opens (no 404 / crash) and states no forecast
    st, card = wexp.line_doc(_Srv(), sport, 'prizepicks', rid('unlinked'))
    assert st == 200 and card['forecast'] is None and card['history']['series'] == []


@pytest.mark.parametrize('sport', wexp.SPORTS)
def test_view_only_line_is_never_tracked_or_a_slip_leg(boards, sport):
    import slip_quality as sq
    snap = wexp.snapshot(_Srv(), sport)
    x = snap['index'][('prizepicks', 'e-' + __import__('hashlib').sha256(b'unlinked').hexdigest()[:24])]
    r = x['rec']
    leg = {'book': 'prizepicks', 'side': 'over', 'row_id': r['offer']['offer_id'], 'rev': r['offer']['revision'],
           'line': r['offer']['line'], 'read_rev': 'history-only', 'shown_p': None}
    got = wexp.check_leg(_Srv(), leg, sport, datetime.now(timezone.utc))
    assert got['ok'] is False and 'no_forecast' in {p['code'] for p in got['problems']}
    assert sq.exclusion(r, datetime.now(timezone.utc)) == 'held'


@pytest.mark.parametrize('sport', wexp.SPORTS)
def test_view_only_rollback_restores_the_hide(boards, sport, monkeypatch):
    monkeypatch.setenv('EXPANSION_VIEW_ONLY', '0')
    doc = json.loads(wexp.snapshot(_Srv(), sport)['body'])
    assert len(doc['records']) == 2 and 'view_only' not in doc['coverage']
    assert all('view_only' not in r for r in doc['records'])


@pytest.mark.parametrize('sport', wexp.SPORTS)
def test_underdog_line_opens_its_own_market_and_never_a_guess(boards, sport):
    snap = wexp.snapshot(_Srv(), sport)
    x = snap['index'][('underdog', 'e-' + __import__('hashlib').sha256(b'ud1').hexdigest()[:24])]
    assert x['rec']['offer']['has_entry_link'] is True
    url = wexp.entry_link(x, 'over')
    assert url == pplink.ud_link(OU, 987, 'Game') and pplink.ud_link_ok(url)
    assert wexp.entry_link({'offer': dict(x['offer'], ud_ids=None)}, 'over') is None          # a board written before the ids
    assert wexp.entry_link({'offer': dict(x['offer'], ud_ids=['not-a-uuid', 1, 'Game'])}, 'over') is None
    assert wexp.entry_link({'offer': dict(x['offer'], platform='prizepicks')}, 'over') is None


@pytest.mark.parametrize('sport', wexp.SPORTS)
def test_a_load_blip_never_turns_a_linked_line_into_no_forecast(boards, sport):
    """Transient-failure rule: a line that had research on an earlier build, or has a saved forecast of its revision, and loses
    its research now stays off the board (recheck = retry), never a 'No forecast' row."""
    import hashlib
    wexp.snapshot(_Srv(), sport)
    doc = boards[sport]
    linked = doc['offers'][0]
    doc['research'][wexp._key(linked)] = {'identity': None, 'games': [], 'scope': 'full_game'}       # identity read failed
    snap = wexp.snapshot(_Srv(), sport)
    rid = 'e-' + hashlib.sha256(b'linked').hexdigest()[:24]
    assert ('prizepicks', rid) not in snap['index'] and ('prizepicks', rid) in snap['pending']
    leg = {'book': 'prizepicks', 'side': 'over', 'row_id': rid, 'rev': 'rev-linked', 'line': 2.5}
    assert [p['code'] for p in wexp.check_leg(_Srv(), leg, sport, datetime.now(timezone.utc))['problems']] == ['retry']
    # a saved forecast of the exact revision also marks the line linked (after a restart, nothing remembered)
    wexp.reset()
    key = hashlib.sha256(json.dumps([linked[k] for k in ('sport', 'platform', 'offer_id', 'revision')], sort_keys=True,
                                    separators=(',', ':')).encode()).hexdigest()
    doc['forecasts'] = {key: {'id': 'f'}}
    snap = wexp.snapshot(_Srv(), sport)
    assert ('prizepicks', rid) not in snap['index'] and ('prizepicks', rid) in snap['pending']


# ---------------------------------------------------------------------------------------------------------------- Dota

def test_dota_underdog_line_opens_its_own_market(monkeypatch):
    import dota_underdog as du
    import workspace_dota as d
    from tests.test_workspace_dota_ud import one_line, pp_ok, ud_loaded, join_ud_threads
    monkeypatch.setattr(du, '_fetch', lambda: (_ for _ in ()).throw(RuntimeError('no network in tests')))
    monkeypatch.delenv('SCOUT_DOTA_UD', raising=False)
    d.reset(); du.reset()
    try:
        pp_ok(monkeypatch)
        body = one_line()
        body['over_under_lines'][0]['over_under']['id'] = OU
        ud_loaded(body)
        d._build()
        rid = 'e-' + __import__('hashlib').sha256(b'L1').hexdigest()[:24]
        rec = d._SNAP['index'][('underdog', rid)]
        assert rec['offer']['has_entry_link'] is True
        url = d.entry_link({'rec': rec, 'est': None}, 'over')
        assert url == pplink.ud_link(OU, 7, None) and pplink.ud_link_ok(url)
        # an id that is not Underdog's uuid: no link (the page's refusal stays)
        body['over_under_lines'][0]['over_under']['id'] = 'OU1'
        ud_loaded(body)
        d._build()
        assert 'has_entry_link' not in d._SNAP['index'][('underdog', rid)]['offer']
        assert d.entry_link({'rec': d._SNAP['index'][('underdog', rid)], 'est': None}, 'over') is None
        assert 'ud_ids' not in json.dumps(json.loads(d._SNAP['body']))        # kept beside the board, never in its rows
    finally:
        join_ud_threads()
        d.reset(); du.reset()
