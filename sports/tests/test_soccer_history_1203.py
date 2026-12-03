"""soccer-history-1203: 0-game soccer lines that were role averages, not projections for the player.

Cause 1/2 (xc-1, SOCCER_XCOMP_HISTORY, default OFF): a cup fixture read only its own competition's store, and every
game was judged by the FIXTURE's competition, so a Coppa Italia line never used the same exact ESPN player's Serie A
games. Cups failed the walk-forward and the Champions League pass was calibration-only (selection / per-stat / real-line
checks not met), so XCOMP_PASSED_TARGETS is empty and the flag reads nothing; mechanism tests widen that list
explicitly (cup_target). Cause 3: FotMob 'Joshua King' never joined ESPN 'Josh King' (exact names only) - a verified
exact-id link, behind SOCCER_FM_LINK_1203 (default OFF; off also ignores rows already stored for him = rollback).
Cause 4 (ps-1, SOCCER_PRIOR_SHRINK, default OFF): the prior-only chance pulled toward 50%, side unchanged.
"""
import copy
import json
from pathlib import Path
from contextlib import closing
from datetime import datetime, timedelta, timezone

import pytest
from gradecore import policy

from sports import expansion_board as boards, expansion_forecasts as model, expansion_history as history
from sports import expansion_research as research, expansion_soccer_detail as detail, expansion_stats as stats, store
from sports.contracts import Event, StatObservation
from sports.expansion import isolated_database
from sports.expansion_history import atomic_json
from sports.tests.test_expansion_forecasts import fixture, NOW
from sports.tests.test_expansion_soccer_detail import fixture as detail_fixture
from sports.tests.test_expansion_stats_1120 import facts_with

CUP = 'ita.coppa_italia'


def cup_facts(values, comp='ita.1', stat_source='espn', own=()):
    """A Coppa Italia shots line; `values` are the player's games in `comp` (tagged, as research writes them)."""
    offer, facts = fixture()
    offer['role'] = 'Defender'
    facts['identity']['competition'] = CUP
    facts['scope_rule'] = {'version': 'sg-scope-1', 'extra_time': 'possible', 'basis': 'test', 'p_extra_time': 0.25}
    facts['games'] = [dict(g, source=stat_source) for g in own]
    for i, v in enumerate(values):
        stamp = (datetime(2026, 11, 15, tzinfo=timezone.utc) - timedelta(days=3 * i)).isoformat()
        facts['games'].append({'event_id': f'soccer:espn:{comp}:{i}:{i}', 'date': stamp, 'known_at': stamp,
                               'value': v, 'source': stat_source, 'competition': comp})
    return offer, facts


@pytest.fixture
def cup_target(monkeypatch):
    """Mechanism tests: widen the passed-target list (the shipped list is empty)."""
    monkeypatch.setattr(model, 'XCOMP_PASSED_TARGETS', frozenset({CUP, 'uefa.champions'}))


# ---------------------------------------------------------------- xc-1 (forecast side)

@pytest.mark.parametrize('comp', [CUP, 'uefa.champions'])
def test_no_competition_listed_cup_and_ucl_lines_stay_the_prior_with_the_flag_on(monkeypatch, comp):
    # review 2026-12-03: the UCL pass was calibration-only (side hit / per-stat / real-line checks not met)
    monkeypatch.setenv('SOCCER_XCOMP_HISTORY', '1')
    assert model.XCOMP_PASSED_TARGETS == frozenset() and not model.xcomp_applies(comp)
    offer, facts = cup_facts([2, 1, 3, 0, 2, 1, 2, 4])
    facts['identity']['competition'] = comp
    on, _ = model.make_forecast(offer, facts, NOW)
    monkeypatch.delenv('SOCCER_XCOMP_HISTORY')
    bare_offer, bare = cup_facts([])
    bare['identity']['competition'] = comp
    assert on == model.make_forecast(bare_offer, bare, NOW)[0] and on['sample'] == 0
    comp_offer, comp_facts = facts_with([1, 0, 2, 0, 1, 0, 1, 1], [['espn', 'assists'], ['espn', 'goals']], comp=CUP)
    comp_offer.update(stat='goals_assists', line=.5)
    comp_facts['scope_rule'] = {'version': 'sg-scope-1', 'extra_time': 'possible', 'basis': 'test', 'p_extra_time': .25}
    for g in comp_facts['games']:
        g['competition'] = 'ita.1'
    off_c = model.make_forecast(comp_offer, comp_facts, NOW)[0]
    monkeypatch.setenv('SOCCER_XCOMP_HISTORY', '1')
    assert model.make_forecast(comp_offer, comp_facts, NOW)[0] == off_c and off_c['sample'] == 0


def test_champions_league_line_with_no_own_games_reads_the_league(monkeypatch, cup_target):
    offer, facts = cup_facts([2, 1, 3, 0, 2, 1, 2, 4])
    facts['identity']['competition'] = 'uefa.champions'
    monkeypatch.setenv('SOCCER_XCOMP_HISTORY', '1')
    f, reason = model.make_forecast(offer, facts, NOW)
    assert reason is None and f['sample'] == 8 and 'thin_model' not in f
    assert f['history_competitions']['competitions'] == ['ita.1']
    monkeypatch.delenv('SOCCER_XCOMP_HISTORY')
    assert model.make_forecast(offer, facts, NOW)[0]['sample'] == 0


def test_cup_line_reads_the_players_league_games_when_on(monkeypatch, cup_target):
    offer, facts = cup_facts([2, 1, 3, 0, 2, 1, 2, 4])
    monkeypatch.setenv('SOCCER_XCOMP_HISTORY', '1')
    f, reason = model.make_forecast(offer, facts, NOW)
    assert reason is None and f['sample'] == 8 and 'thin_model' not in f
    assert f['distribution'].startswith('overdispersed-count-predictive')
    assert f['history_competitions'] == {'version': model.XCOMP_VERSION, 'competitions': ['ita.1']}
    assert all(g['competition'] == 'ita.1' for g in f['inputs'])


def test_cup_line_flag_off_is_the_prior_alone_byte_identical(monkeypatch):
    monkeypatch.delenv('SOCCER_XCOMP_HISTORY', raising=False)
    offer, facts = cup_facts([2, 1, 3, 0, 2, 1, 2, 4])
    bare_offer, bare = cup_facts([])
    f, _ = model.make_forecast(offer, facts, NOW)
    g, _ = model.make_forecast(bare_offer, bare, NOW)
    assert f == g and f['sample'] == 0 and f['thin_model']['games'] == 0 and 'history_competitions' not in f


def test_own_competition_with_five_games_is_untouched(monkeypatch, cup_target):
    monkeypatch.setenv('SOCCER_XCOMP_HISTORY', '1')
    offer, facts = fixture()                                       # eng.1, 10 own games
    plain = model.make_forecast(offer, copy.deepcopy(facts), NOW)[0]
    for i in range(6):
        stamp = (datetime(2026, 11, 17, 12, tzinfo=timezone.utc) - timedelta(hours=i)).isoformat()   # newer than own
        facts['games'].append({'event_id': f'soccer:espn:uefa.champions:{i}:{i}', 'date': stamp, 'known_at': stamp,
                               'value': 9, 'source': 'espn', 'competition': 'uefa.champions'})
    assert model.make_forecast(offer, facts, NOW)[0] == plain


def test_thin_own_history_is_topped_up_by_other_competitions(monkeypatch, cup_target):
    monkeypatch.setenv('SOCCER_XCOMP_HISTORY', '1')
    own = fixture()[1]['games'][:2]                               # 2 own eng.1 games
    offer, facts = cup_facts([2, 1, 3], comp='eng.1', own=own)      # a Champions League line, 2 own UCL games
    facts['identity']['competition'] = 'uefa.champions'
    f, _ = model.make_forecast(offer, facts, NOW)
    assert f['sample'] == 5 and 'thin_model' not in f
    assert f['history_competitions']['competitions'] == ['eng.1', 'uefa.champions']


def test_each_game_is_judged_by_its_own_competition(monkeypatch, cup_target):
    monkeypatch.setenv('SOCCER_XCOMP_HISTORY', '1')
    # aus.1 ESPN saves are not a forecast input (sg-scope: not promoted) - weight 0 even when borrowed
    offer, facts = cup_facts([3, 4, 2, 5, 3, 4], comp='aus.1')
    offer['stat'] = 'saves'
    f, _ = model.make_forecast(offer, facts, NOW)
    assert f['sample'] == 0 and f['thin_model']['games'] == 0
    # a game the fixture's own (non-input) competition holds never becomes an input by borrowing
    assert not model.history_input_kept({'event_id': 'x', 'value': 1, 'source': 'espn'}, {'competition': CUP,
                                        'event_id': 'e'}, 'soccer', 'shots', 'regulation', {}, None)
    assert model.history_input_kept({'event_id': 'x', 'value': 1, 'source': 'espn', 'competition': 'ita.1'},
                                    {'competition': CUP, 'event_id': 'e'}, 'soccer', 'shots', 'regulation', {}, None)


def test_component_line_borrows_by_each_games_competition(monkeypatch, cup_target):
    offer, facts = facts_with([1, 0, 2, 0, 1, 0, 1, 1], [['espn', 'assists'], ['espn', 'goals']], comp=CUP)
    offer['stat'] = 'goals_assists'
    offer['line'] = .5
    facts['scope_rule'] = {'version': 'sg-scope-1', 'extra_time': 'possible', 'basis': 'test', 'p_extra_time': 0.25}
    for g in facts['games']:
        g['competition'] = 'ita.1'
    monkeypatch.delenv('SOCCER_XCOMP_HISTORY', raising=False)
    off, _ = model.make_forecast(offer, facts, NOW)
    assert off['sample'] == 0 and 'history_competitions' not in off
    monkeypatch.setenv('SOCCER_XCOMP_HISTORY', '1')
    on, _ = model.make_forecast(offer, facts, NOW)
    assert on['sample'] == 8 and on['history_competitions']['competitions'] == ['ita.1']


def test_own_inputs_kept_counts_only_fixture_competition_input_games():
    ident = {'competition': 'eng.1'}
    games = [{'source': 'espn'}, {'source': 'fotmob'}, {'source': 'espn', 'competition': 'ita.1'}]
    assert model.own_inputs_kept(games, ident, 'shots') == 1
    assert model.own_inputs_kept(games, {'competition': CUP}, 'shots') == 0


# ---------------------------------------------------------------- xc-1 (worker side: index + research)

def test_player_competition_index_is_exact_ids_from_final_rosters(tmp_path):
    cat = {'ita.1': {'a': {'status': 'final', 'players': [{'id': 'soccer:player:espn:1'}, {'id': 'x:2'}]},
                     'b': {'status': 'scheduled', 'players': [{'id': 'soccer:player:espn:3'}]}},
           'uefa.champions': {'c': {'status': 'final', 'players': [{'id': 'soccer:player:espn:1'}]}},
           'atp': {'d': {'status': 'final', 'players': [{'id': 'soccer:player:espn:9'}]}}}
    assert history.player_competitions(cat) == {'soccer:player:espn:1': ['ita.1', 'uefa.champions']}
    assert history.write_player_competitions(tmp_path, cat) == 1
    assert history.load_player_competitions(tmp_path) == {'soccer:player:espn:1': ['ita.1', 'uefa.champions']}
    (tmp_path / history.PLAYER_COMPETITIONS).write_text('{bad')
    assert history.load_player_competitions(tmp_path) == {}


def test_player_competition_index_never_shrinks_when_a_catalog_was_not_read(tmp_path):
    one, two = 'soccer:player:espn:1', 'soccer:player:espn:2'
    final = lambda *ids: {'status': 'final', 'players': [{'id': i} for i in ids]}
    history.write_player_competitions(tmp_path, {'ita.1': {'a': final(one, two)}, 'uefa.champions': {'c': final(one)}})
    # ita.1's catalog failed to read this run: its players keep it; the read UCL catalog replaces its own part
    history.write_player_competitions(tmp_path, {'uefa.champions': {'c': final(two)}})
    assert history.load_player_competitions(tmp_path) == {one: ['ita.1'], two: ['ita.1', 'uefa.champions']}
    # a read catalog that no longer lists a player drops him from it
    history.write_player_competitions(tmp_path, {'ita.1': {'a': final(two)}, 'uefa.champions': {}})
    assert history.load_player_competitions(tmp_path) == {two: ['ita.1']}


def test_borrowed_games_never_push_out_own_competition_games():
    own = [{'event_id': f'o{i}', 'date': f'2026-10-0{i + 1}'} for i in range(3)]
    foreign = [{'event_id': f'f{i}', 'date': f'2026-11-{30 - i:02}', 'competition': 'ita.1'} for i in range(25)]
    out = research.with_borrowed(own, foreign)
    assert len(out) == 20 and {g['event_id'] for g in own} <= {g['event_id'] for g in out}
    assert [g['date'] for g in out] == sorted((g['date'] for g in out), reverse=True)
    assert [g['event_id'] for g in out[:17]] == [f'f{i}' for i in range(17)]
    assert research.with_borrowed(own, []) == sorted(own, key=lambda g: g['date'], reverse=True)


PID = 'soccer:player:espn:258307'
JUV, SAS = 'soccer:team:espn:111', 'soccer:team:espn:3997'
START = '2026-12-03T20:00:00Z'
RNOW = '2026-12-03T17:00:00Z'


def _soccer_research_root(tmp_path, monkeypatch, fixture_comp=CUP):
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path))
    root = tmp_path / 'soccer'
    root.mkdir()
    parts = [{'id': SAS, 'name': 'Sassuolo'}, {'id': JUV, 'name': 'Juventus'}]
    cup = {'event_id': f'soccer:espn:{fixture_comp}:9:9', 'competition': fixture_comp, 'start': START, 'status': 'scheduled',
           'participants': parts, 'players': [{'id': PID, 'name': 'Bremer', 'team_id': JUV}]}
    offer = {'sport': 'soccer', 'platform': 'prizepicks', 'offer_id': 'o1', 'revision': 'r1', 'event_id': 'pp:e',
             'player_id': 'pp:p', 'stat': 'shots', 'scope': 'full_game', 'line': .5, 'start': START, 'observed_at': RNOW,
             'sides': {'over': {}, 'under': {}}, 'player': 'Bremer', 'team': 'Juventus', 'teams': ['Sassuolo', 'Juventus'],
             'competition_code': fixture_comp, 'variant': 'standard'}
    atomic_json(root / 'board.json', {'sport': 'soccer', 'offers': [offer]})
    atomic_json(root / 'current-matches.json', [cup])
    league, catalog = isolated_database(tmp_path, 'ita.1'), {}
    with closing(store.connect(league)) as c:
        rows = []
        for i, v in enumerate([1, 0, 2, 1, 1, 0]):
            day = 20 + i
            start, known = f'2026-11-{day:02}T19:45:00Z', f'2026-11-{day:02}T23:00:00Z'
            eid = f'soccer:espn:ita.1:{700 + i}:{700 + i}'
            rows += [Event(eid, 'soccer', 2026, 'unknown', None, None, start, 'espn', status='final',
                           observed_at=known, known_at=known),
                     StatObservation(eid, 'soccer', PID, 'player', 'regulation', 'no', 'shots', 'count', v, 'played',
                                     'espn', str(i), True, known, known)]
            catalog[eid] = {'event_id': eid, 'competition': 'ita.1', 'start': start, 'status': 'final',
                            'participants': [{'id': JUV, 'name': 'Juventus'}, {'id': f't{i}', 'name': f'Team {i}'}],
                            'players': [{'id': PID, 'name': 'Bremer', 'team_id': JUV}]}
        assert not store.put_many(c, rows).get('quarantined', 0)
    atomic_json(league.parent / 'matches.json', catalog)
    with closing(store.connect(isolated_database(tmp_path, fixture_comp))) as c:
        store.put_many(c, [Event(cup['event_id'], 'soccer', 2026, 'unknown', None, None, START, 'espn',
                                 status='scheduled', observed_at=RNOW, known_at=RNOW)])
    atomic_json(isolated_database(tmp_path, fixture_comp).parent / 'matches.json', {cup['event_id']: cup})
    history.write_player_competitions(root, {'ita.1': catalog})
    monkeypatch.setattr(boards, 'board', lambda req: (200, {'offers': [offer]}))
    return root, offer


@pytest.mark.parametrize('comp', [CUP, 'uefa.champions'])
def test_research_flag_on_reads_no_other_store_with_the_shipped_targets(tmp_path, monkeypatch, comp):
    root, offer = _soccer_research_root(tmp_path, monkeypatch, comp)
    monkeypatch.setenv('SOCCER_XCOMP_HISTORY', '1')
    research.publish('soccer')
    on = research.saved('soccer')['players'][research.key(offer)]
    assert on['identity']['competition'] == comp and on['games'] == []
    assert '|xc1' not in json.loads((root / 'research-carry.json').read_text())[research.key(offer)]


def test_research_reads_the_other_store_only_with_the_flag(tmp_path, monkeypatch, cup_target):
    root, offer = _soccer_research_root(tmp_path, monkeypatch)
    monkeypatch.delenv('SOCCER_XCOMP_HISTORY', raising=False)
    research.publish('soccer')
    off = research.saved('soccer')['players'][research.key(offer)]
    assert off['identity']['competition'] == CUP and off['games'] == []
    carry_off = json.loads((root / 'research-carry.json').read_text())[research.key(offer)]
    assert '|xc1' not in carry_off
    history._history.cache_clear()
    (root / 'research.json').unlink()
    monkeypatch.setenv('SOCCER_XCOMP_HISTORY', '1')
    research.publish('soccer')
    on = research.saved('soccer')['players'][research.key(offer)]
    assert [g['value'] for g in on['games']] == [0, 1, 1, 2, 0, 1]          # newest first, exact player id
    assert {g['competition'] for g in on['games']} == {'ita.1'}
    assert on['games'][0]['match'] == 'Juventus vs Team 5' and on['games'][0]['opponent'] == 'Team 5'
    assert '|xc1|ita.1:' in json.loads((root / 'research-carry.json').read_text())[research.key(offer)]
    f, reason = model.make_forecast(offer, {**on, 'scope_rule': {'extra_time': 'possible', 'p_extra_time': .25,
                                                                 'basis': 'test'}}, RNOW)
    assert reason is None and f['sample'] == 6 and f['history_competitions']['competitions'] == ['ita.1']


# ---------------------------------------------------------------- cause 3: FotMob 'Joshua King' = ESPN 'Josh King'

KING = 'soccer:player:espn:409541'


def king_detail():
    match, body = detail_fixture()
    match.update(competition='eng.1', event_id='soccer:espn:eng.1:1:1')
    match['players'][0].update(id=KING, name='Josh King')
    body['general'].update(leagueId=47, parentLeagueId=47)
    body['content']['playerStats']['1'].update(id=1422593, name='Joshua King')
    match['participants'][0]['name'] = 'Santos'
    return match, body


def test_king_link_is_off_by_default_never_joined(monkeypatch):
    # review 2026-12-03 BLOCKER: the link moves live grades, so it waits behind SOCCER_FM_LINK_1203 (default OFF)
    monkeypatch.delenv('SOCCER_FM_LINK_1203', raising=False)
    match, body = king_detail()
    feed = detail.parse_detail(body, 'eng.1', [match], NOW)
    assert not feed.records and '1422593' not in detail.PLAYER_LINKS
    assert feed.rejected == [{'reason': 'fotmob_player_unlinked', 'fotmob_id': '1422593', 'name': 'Joshua King',
                              'team_id': 'a', 'event_id': 'soccer:espn:eng.1:1:1'}]
    assert not detail.repair_match(match)                   # off: his matches are never re-read (or marked repaired)


def test_fotmob_joshua_king_joins_espn_josh_king_by_exact_ids(monkeypatch):
    monkeypatch.setenv('SOCCER_FM_LINK_1203', '1')
    match, body = king_detail()
    records = detail.parse_detail(body, 'eng.1', [match], NOW).records
    assert {r.stat: r.value for r in records}['passes_attempted'] == 46
    assert {r.participant_id for r in records} == {'soccer:player:espn:409541'}
    other = copy.deepcopy(body)
    other['content']['playerStats']['1']['id'] = 1422594            # same name, another FotMob id: never joined
    feed = detail.parse_detail(other, 'eng.1', [match], NOW)
    assert not feed.records
    assert feed.rejected == [{'reason': 'fotmob_player_unlinked', 'fotmob_id': '1422594', 'name': 'Joshua King',
                              'team_id': 'a', 'event_id': 'soccer:espn:eng.1:1:1'}]


def test_unlinked_fotmob_players_are_listed_for_verified_links(tmp_path):
    match, body = detail_fixture()
    body['content']['playerStats']['1']['name'] = 'Unknown Name'
    listing = {'leagues': [{'primaryId': 268, 'matches': [{'id': 44, 'home': body['header']['teams'][0],
               'away': body['header']['teams'][1], 'status': body['header']['status']}]}]}
    detail.collect_details({'bra.1': {'one': match}}, lambda url, p: body if 'matchDetails' in url else listing,
                           lambda *a: True, tmp_path)
    saved = json.loads((tmp_path / detail.UNLINKED).read_text())
    assert saved == {}                                      # no FotMob id: nothing to link by
    body['content']['playerStats']['1']['id'] = 777
    detail.collect_details({'bra.1': {'one': dict(match, event_id='two')}},
                           lambda url, p: body if 'matchDetails' in url else listing, lambda *a: True, tmp_path)
    saved = json.loads((tmp_path / detail.UNLINKED).read_text())
    assert saved['777']['name'] == 'Unknown Name' and saved['777']['competition'] == 'bra.1'
    assert detail.trim_unlinked({'1422593': {'last_seen': NOW}}, datetime(2026, 11, 18, tzinfo=timezone.utc)) == {}


def king_repair_setup(tmp_path):
    match, body = detail_fixture()
    king = dict(match, event_id='king', players=[{'id': KING, 'name': 'Josh King', 'team_id': 'a'}])
    bidu = dict(match, event_id='bidu', players=[{'id': 'soccer:player:espn:287774', 'name': 'Matheus Bidu',
                                                    'team_id': 'a'}])
    plain = dict(match, event_id='plain')
    stamp = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    (tmp_path / 'detail-history-state.json').write_text(json.dumps({k: stamp for k in ('king', 'bidu', 'plain')}))
    (tmp_path / 'detail-identity-rechecks.json').write_text(json.dumps({'bidu': detail.IDENTITY_REPAIR}))
    return {'bra.1': {'k': king, 'b': bidu, 'p': plain}}


def test_king_link_off_never_rereads_or_marks_his_matches(tmp_path, monkeypatch):
    # off must leave his matches unmarked, or turning the flag on later would never re-read them
    monkeypatch.delenv('SOCCER_FM_LINK_1203', raising=False)
    asked = []
    detail.collect_details(king_repair_setup(tmp_path), lambda url, p: asked.append(p) or {'leagues': []},
                           lambda *a: True, tmp_path)
    assert asked == []
    assert json.loads((tmp_path / 'detail-identity-rechecks.json').read_text()) == {'bidu': detail.IDENTITY_REPAIR}


def test_king_link_rereads_only_his_matches_never_repaired_brazil_ones(tmp_path, monkeypatch):
    monkeypatch.setenv('SOCCER_FM_LINK_1203', '1')
    asked = []
    detail.collect_details(king_repair_setup(tmp_path), lambda url, p: asked.append(p) or {'leagues': []},
                           lambda *a: True, tmp_path)
    assert len(asked) == 1                                  # one date read: the King match is due, nothing else is
    saved = json.loads((tmp_path / 'detail-identity-rechecks.json').read_text())
    assert saved['bidu'] == detail.IDENTITY_REPAIR and saved['king']['version'] == detail.IDENTITY_REPAIR
    assert 'plain' not in saved


def king_facts(stat, values, source='fotmob', sources=None):
    """King's eng.1 line: `values` are stored games read from `source` (FotMob rows exist only through the link)."""
    offer, facts = fixture()
    offer.update(stat=stat, line=30.5 if stat == 'passes_attempted' else 9.5, role='Forward')
    facts['identity']['player_id'] = KING
    facts['games'] = []
    for i, v in enumerate(values):
        stamp = (datetime(2026, 11, 16, tzinfo=timezone.utc) - timedelta(days=i)).isoformat()
        g = {'event_id': f'soccer:old:{i}', 'date': stamp, 'known_at': stamp, 'value': v, 'source': source}
        if sources:
            g['sources'] = stats.pack_sources(sources)
        facts['games'].append(g)
    return offer, facts


FANTASY_SRC = [['espn', 'goals'], ['fotmob', 'minutes'], ['fotmob', 'passes_attempted']]


@pytest.mark.parametrize('stat,values,sources', [
    ('passes_attempted', [33, 29, 41, 30, 35, 28, 37, 31, 33, 34], None),
    ('fantasy_outfield', [8.35, 12.1, 5.6, 22.4, 9.05, 7.5, 11.0, 6.2], FANTASY_SRC)])
def test_king_flag_off_ignores_stored_fotmob_rows_rollback(monkeypatch, stat, values, sources):
    # flag on, rows stored, flag off: the forecast must be main's (no FotMob row ever joined him there)
    offer, facts = king_facts(stat, values, sources=sources)
    bare_offer, bare = king_facts(stat, [])
    monkeypatch.setenv('SOCCER_FM_LINK_1203', '1')
    on, _ = model.make_forecast(offer, copy.deepcopy(facts), NOW)
    assert on['sample'] == len(values)
    monkeypatch.setenv('SOCCER_FM_LINK_1203', '0')
    off, _ = model.make_forecast(offer, copy.deepcopy(facts), NOW)
    assert off == model.make_forecast(bare_offer, bare, NOW)[0] and off['sample'] == 0


def test_king_flag_off_keeps_his_espn_games_and_other_players_fotmob_games(monkeypatch):
    monkeypatch.delenv('SOCCER_FM_LINK_1203', raising=False)
    offer, facts = king_facts('shots', [2, 1, 3, 0, 2, 1], source='espn')
    offer['line'] = 1.5
    assert model.make_forecast(offer, facts, NOW)[0]['sample'] == 6
    offer, facts = king_facts('passes_attempted', [33, 29, 41, 30, 35, 28])
    facts['identity']['player_id'] = 'soccer:player:espn:1'
    assert model.make_forecast(offer, facts, NOW)[0]['sample'] == 6


def test_card_series_drops_what_the_forecast_may_not_read(monkeypatch):
    import workspace_expansion as wx
    own = [{'event_id': 'o', 'date': '2026-11-20', 'value': 30, 'source': 'espn'}]
    fm = [{'event_id': 'f', 'date': '2026-11-21', 'value': 31, 'source': 'fotmob'}]
    tagged = [{'event_id': 't', 'date': '2026-11-22', 'value': 2, 'source': 'espn', 'competition': 'ita.1'}]
    king = {'identity': {'player_id': KING, 'competition': 'eng.1'}, 'games': tagged + fm + own}
    monkeypatch.delenv('SOCCER_FM_LINK_1203', raising=False)
    monkeypatch.setenv('SOCCER_XCOMP_HISTORY', '1')
    assert wx.member_games(king) == own                    # xc-1 not applicable (no target) + King link off
    monkeypatch.setenv('SOCCER_FM_LINK_1203', '1')
    assert wx.member_games(king) == fm + own
    monkeypatch.setattr(wx, 'XCOMP_PASSED_TARGETS', frozenset({'eng.1'}))
    assert wx.member_games(king) == tagged + fm + own
    other = {'identity': {'player_id': 'soccer:player:espn:1', 'competition': 'eng.1'}, 'games': fm + own}
    monkeypatch.setenv('SOCCER_FM_LINK_1203', '0')
    assert wx.member_games(other) == fm + own              # only the gated player's FotMob rows are hidden


def test_card_rules_mirror_the_forecast_side_and_import_nothing_from_sports():
    import subprocess
    import sys
    import workspace_expansion as wx
    assert wx.XCOMP_PASSED_TARGETS == model.XCOMP_PASSED_TARGETS
    assert wx.GATED_FOTMOB_PLAYERS == detail.GATED_PLAYERS
    code = ("import sys, workspace_expansion as wx; "
            "wx.member_games({'identity': {'player_id': 'soccer:player:espn:409541', 'competition': 'eng.1'}, "
            "'games': [{'source': 'fotmob', 'competition': 'ita.1'}]}); "
            "print(sorted(m for m in sys.modules if m == 'sports' or m.startswith('sports.')))")
    out = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, cwd=str(Path(wx.__file__).parent))
    assert out.returncode == 0 and out.stdout.strip() == '[]', out.stderr[-500:]


# ---------------------------------------------------------------- cause 4: ps-1 prior-only chance shrink

@pytest.fixture
def lam(monkeypatch):
    monkeypatch.setattr(model, 'PRIOR_SHRINK_LAMBDA', {model.THIN_VERSION: 0.4, model.THIN2_VERSION: 0.3})
    return monkeypatch


def test_prior_shrink_off_is_byte_identical(lam):
    lam.delenv('SOCCER_PRIOR_SHRINK', raising=False)
    offer, facts = facts_with([], [['fotmob', 'passes_attempted']])
    offer.update(stat='passes_attempted', line=31.5, role='Forward')
    f, _ = model.make_forecast(offer, facts, NOW)
    lam.setattr(model, 'PRIOR_SHRINK_LAMBDA', None)
    lam.setenv('SOCCER_PRIOR_SHRINK', '1')
    assert model.make_forecast(offer, facts, NOW)[0] == f and 'prior_shrink' not in f


def test_prior_shrink_pulls_a_zero_game_chance_toward_half_side_unchanged(lam):
    offer, facts = facts_with([], [['fotmob', 'passes_attempted']])
    offer.update(stat='passes_attempted', line=31.5, role='Forward')     # Berardi: Under 92.1% from the F mean 14.19
    off, _ = model.make_forecast(offer, facts, NOW)
    lam.setenv('SOCCER_PRIOR_SHRINK', '1')
    on, _ = model.make_forecast(offer, facts, NOW)
    assert off['side'] == on['side'] == 'under' and off['p_side'] == pytest.approx(0.9206, abs=1e-4)
    assert on['p_side'] == pytest.approx(.5 + .3 * (off['p_side'] - .5))
    assert on['p_over'] + on['p_under'] + on['p_push'] == pytest.approx(1)
    assert on['projection'] == off['projection'] and on['grade'] == policy.LEAN and on['sample'] == 0
    assert on['prior_shrink'] == {'version': model.PRIOR_SHRINK_VERSION, 'lambda': .3,
                                  'p_over_model': off['p_over'], 'p_under_model': off['p_under']}
    assert on['id'] != off['id']
    from workspace_expansion import _forecast
    o = dict(offer, sides={'over': {}, 'under': {}})
    research_entry = {'identity': on['identity']}
    on2 = dict(on, made_at='2026-11-17T22:00:00Z', start='2026-11-18T18:00:00Z')
    assert _forecast(o, research_entry, {model.offer_key(o): on2}) is on2      # the board accepts the shrunk chances


def test_prior_shrink_never_touches_history_rows_components_or_tennis(lam):
    lam.setenv('SOCCER_PRIOR_SHRINK', '1')
    offer, facts = facts_with([30], [['fotmob', 'passes_attempted']])
    offer.update(stat='passes_attempted', line=52.5, role='Defender')
    assert 'prior_shrink' not in model.make_forecast(offer, facts, NOW)[0]          # 1 game: not prior-only
    offer, facts = facts_with([], [['fotmob', 'passes_attempted'], ['espn', 'goals']])
    offer.update(stat='fantasy_outfield', line=30.5, role='Defender')
    assert 'prior_shrink' not in model.make_forecast(offer, facts, NOW)[0]          # component: not tuned
    offer, facts = fixture('tennis')
    facts['games'] = []
    f = model.make_forecast(offer, facts, NOW)[0]
    assert f is None or 'prior_shrink' not in f


def test_failed_walk_forward_ships_no_lambda_so_the_flag_changes_nothing(monkeypatch):
    # wf_ps1.json (frozen definition): thin-1 and thin-2 both FAILED their holdout -> no family is listed
    assert model.PRIOR_SHRINK_LAMBDA is None
    assert set(model.PRIOR_SHRINK_TUNED) == set(model.PRIOR_SHRINK_FAMILIES)
    offer, facts = facts_with([], [['fotmob', 'passes_attempted']])
    offer.update(stat='passes_attempted', line=31.5, role='Forward')
    monkeypatch.delenv('SOCCER_PRIOR_SHRINK', raising=False)
    off = model.make_forecast(offer, facts, NOW)[0]
    monkeypatch.setenv('SOCCER_PRIOR_SHRINK', '1')
    assert not model.prior_shrink_on() and model.make_forecast(offer, facts, NOW)[0] == off
