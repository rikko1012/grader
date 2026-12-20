"""audit_1128 expsettle: soccer / tennis settlement and record defects (each test fails on origin/main ef3b2cd2).

- DNP: an ESPN unused substitute of a confirmed match-day squad is a did-not-play fact -> the leg voids.
- DNP kill switch SOCCER_DNP_VOID=0: no marker rows and no void (origin/main). A void is superseded (never deleted) once a
  stored row says the player played.
- FotMob omitted crosses / dribbles settle at 0 only with SOCCER_FM_ZERO_SETTLE=1 (default OFF since the 2026-11-28
  platform-rule check: no published rule settles an omitted stat at 0; starter status is not checked).
- 2nd-set total games settle from both players' stored set-2 games only with TENNIS_SET2_SETTLE=1 (default OFF: no
  published PrizePicks tennis rule); components with no stored result stay off slips.
- settle() rotation: an event checked at kickoff is rechecked first once results can exist; reviewed old events retire.
- A soccer summary read before the final is re-read at the final, not 24 h later.
- The record can leave out member-hidden demon / goblin forecasts. Codex F (2026-12-03) approved it for tennis: tennis
  default ON; unpark-3-1220 turned soccer default ON too. SOCCER_TENNIS_RECORD_VISIBLE=0 = the old population for both
  (rollback), =1 = both; SOCCER_RECORD_VISIBLE=0 = soccer-only rollback.
"""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json

import pytest

from sports import expansion_forecasts as model, expansion_history as history, expansion_settle as es
from sports import expansion_stats as stats, store
from sports.contracts import Event, StatObservation
from sports.expansion import isolated_database
from sports.expansion_soccer import parse_summary

APPEARANCE_STAT = 'appearance'      # sports.expansion_soccer.APPEARANCE_STAT (pinned below)

NOW = '2026-11-17T12:00:00Z'
KNOWN = '2026-11-18T20:00:00Z'


@pytest.fixture(autouse=True)
def _flags(monkeypatch):
    for k in ('SOCCER_FM_ZERO_FILL', 'SOCCER_FM_ZERO_SETTLE', 'SOCCER_TENNIS_SETTLE_ROTATION',
              'SOCCER_SUMMARY_FINAL_REREAD', 'SOCCER_TENNIS_RECORD_VISIBLE', 'SOCCER_RECORD_VISIBLE', 'SOCCER_DNP_VOID',
              'TENNIS_SET2_SETTLE', 'SOCCER_SUBVOID_1220'):
        monkeypatch.delenv(k, raising=False)


# ---------------------------------------------------------------- DNP

def _squad(unused=('u1',)):
    """A real-shaped ESPN summary roster: 11 starters, one used sub, unused subs (ESPN eng.1 401879234 field values)."""
    def row(pid, starter, sub, apps):
        return {'athlete': {'id': pid, 'displayName': pid}, 'starter': starter, 'subbedIn': sub,
                'stats': [{'name': 'appearances', 'value': apps}, {'name': 'totalShots', 'value': 1 if apps else 0}]}
    players = [row(f's{i}', True, False, 1) for i in range(11)] + [row('sub', False, True, 1)]
    players += [row(p, False, False, 0) for p in unused]
    return {'header': {'id': '1', 'competitions': [{'id': '1', 'status': {'period': 2, 'type': {'completed': True,
            'name': 'STATUS_FULL_TIME'}}, 'competitors': [{'id': 'a', 'type': 'team'}, {'id': 'b', 'type': 'team'}]}]},
            'rosters': [{'team': {'id': 'a'}, 'roster': players}]}


def test_unused_substitute_of_a_confirmed_squad_is_a_did_not_play_marker_only():
    from sports import expansion_soccer
    assert expansion_soccer.APPEARANCE_STAT == APPEARANCE_STAT
    rows = [r for r in parse_summary(_squad(), 'eng.1', '1', NOW).records if isinstance(r, StatObservation)]
    marks = [r for r in rows if r.participant_id == 'soccer:player:espn:u1']
    assert [(m.stat, m.value, m.participation) for m in marks] == [(APPEARANCE_STAT, 0.0, 'did_not_play')]
    assert not marks[0].validate()
    # no real stat key ever carries a did-not-play row (history / projections never see it); the used sub's own
    # soccer-subvoid-1220 marker is its own key too (sports/tests/test_soccer_subvoid_1220.py)
    assert all(r.participation == 'played' for r in rows if r.stat not in (APPEARANCE_STAT, expansion_soccer.SUB_STAT))
    # no confirmed lineup (10 starters) -> no fact
    b = _squad()
    b['rosters'][0]['roster'][0]['starter'] = False
    b['rosters'][0]['roster'][0]['subbedIn'] = True
    assert not [r for r in parse_summary(b, 'eng.1', '1', NOW).records
                if isinstance(r, StatObservation) and r.stat == APPEARANCE_STAT]


def _event_store(tmp_path, monkeypatch, rows, comp='eng.1', eid='soccer:espn:eng.1:9:9', start='2026-11-18T15:00:00Z'):
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path))
    path = isolated_database(tmp_path, comp)
    league = 'soccer' if comp == 'eng.1' else comp
    with closing(store.connect(path)) as c:
        got = store.put_many(c, [Event(eid, league, 2026, 'unknown', None, None, start, 'espn', status='final',
                                       observed_at=KNOWN, known_at=KNOWN), *rows])
        assert not got.get('quarantined', 0), got
    return eid


def _forecast(fid, eid, comp='eng.1', start='2026-11-18T15:00:00Z', **kw):
    f = {'id': fid, 'stat': 'shots', 'history_scope': 'regulation', 'line': 0.5, 'side': 'over', 'projection': 1.2,
         'identity': {'player_id': 'soccer:player:espn:u1', 'competition': comp, 'event_id': eid}, **kw}
    with closing(model.connect('tennis' if comp in ('atp', 'wta') else 'soccer')) as c:
        c.execute('INSERT INTO forecasts VALUES (?,?,?,?,?,?)', (fid, 'k' + fid, comp, eid, start, json.dumps(f)))
        c.commit()
    return f


def _obs(eid, pid, stat, value, part='played', source='espn', scope='regulation', league='soccer'):
    return StatObservation(eid, league, pid, 'player', scope, 'no', stat, 'count', value, part, source, '9', True,
                           KNOWN, KNOWN)


def test_did_not_play_marker_voids_the_leg_end_to_end(tmp_path, monkeypatch):
    eid = _event_store(tmp_path, monkeypatch, [
        _obs('soccer:espn:eng.1:9:9', 'soccer:player:espn:u1', APPEARANCE_STAT, 0.0, 'did_not_play'),
        _obs('soccer:espn:eng.1:9:9', 'soccer:player:espn:u2', APPEARANCE_STAT, 0.0, 'did_not_play'),
        _obs('soccer:espn:eng.1:9:9', 'soccer:player:espn:u2', 'minutes', 12.0, source='fotmob')])   # u2 played per FotMob
    _forecast('f1', eid)
    _forecast('f2', eid, identity={'player_id': 'soccer:player:espn:u2', 'competition': 'eng.1', 'event_id': eid})
    _forecast('f3', eid, component_model='goals_assists', stat='goals_assists')
    assert model.settle('soccer', now='2026-11-19T00:00:00Z')['added'] == 2
    got = es.results('soccer', ['f1', 'f2', 'f3'])
    assert sorted(got) == ['f1', 'f3'] and all(got[k]['void'] and got[k]['actual'] is None for k in got)


def test_dnp_kill_switch_off_is_the_main_rule(tmp_path, monkeypatch):
    monkeypatch.setenv('SOCCER_DNP_VOID', '0')
    assert not [r for r in parse_summary(_squad(), 'eng.1', '1', NOW).records
                if isinstance(r, StatObservation) and r.stat == APPEARANCE_STAT]      # no marker rows written
    eid = _event_store(tmp_path, monkeypatch, [
        _obs('soccer:espn:eng.1:9:9', 'soccer:player:espn:u1', APPEARANCE_STAT, 0.0, 'did_not_play')])
    _forecast('f1', eid)
    _forecast('f3', eid, component_model='goals_assists', stat='goals_assists')
    assert model.settle('soccer', now='2026-11-19T00:00:00Z')['added'] == 0          # ... and no void from stored ones
    assert es.results('soccer', ['f1', 'f3']) == {}
    monkeypatch.setenv('SOCCER_DNP_VOID', '1')
    assert model.settle('soccer', now='2026-11-19T00:00:01Z')['added'] == 2


def test_a_void_is_superseded_when_fotmob_later_says_the_player_played(tmp_path, monkeypatch):
    eid = _event_store(tmp_path, monkeypatch, [
        _obs('soccer:espn:eng.1:9:9', 'soccer:player:espn:u1', APPEARANCE_STAT, 0.0, 'did_not_play')])
    _forecast('f1', eid)                                                               # shots: no FotMob zero path
    _forecast('f3', eid, component_model='goals_assists', stat='goals_assists')
    assert model.settle('soccer', now='2026-11-19T00:00:00Z')['added'] == 2
    got = es.results('soccer', ['f1', 'f3'])
    assert sorted(got) == ['f1', 'f3'] and all(v['void'] for v in got.values())
    with closing(store.connect(isolated_database(tmp_path, 'eng.1'))) as c:            # the FotMob row lands after the marker
        store.put_many(c, [_obs(eid, 'soccer:player:espn:u1', 'minutes', 23.0, source='fotmob')])
    assert model.settle('soccer', now='2026-11-19T01:00:00Z')['added'] == 2
    assert es.results('soccer', ['f1', 'f3']) == {}                                    # pending again, not void
    with closing(model.connect('soccer')) as c:
        rows = [json.loads(r[0]) for r in c.execute("SELECT payload FROM reviews WHERE forecast_id='f1' ORDER BY rowid")]
    assert [r['participation'] for r in rows] == [['did_not_play'], ['played_unsettled']]   # the void row is kept
    assert rows[1]['actual'] is None and rows[1]['outcome'] is None
    assert model.settle('soccer', now='2026-11-19T02:00:00Z')['added'] == 0          # once only


# ---------------------------------------------------------------- FotMob zeros

def test_fotmob_omitted_crosses_settle_at_zero_only_when_enabled(tmp_path, monkeypatch):
    eid = _event_store(tmp_path, monkeypatch, [_obs('soccer:espn:eng.1:9:9', 'soccer:player:espn:u1', 'minutes', 88.0,
                                                    source='fotmob')])
    _forecast('f1', eid, stat='crosses', side='under')
    assert not history.fm_zero_settle_on()                                           # default OFF: the origin/main rule
    assert model.settle('soccer', now='2026-11-19T00:00:00Z')['added'] == 0
    for off in ('0', 'true', ''):
        monkeypatch.setenv('SOCCER_FM_ZERO_SETTLE', off)
        assert model.settle('soccer', now='2026-11-19T00:00:00Z')['added'] == 0
    monkeypatch.setenv('SOCCER_FM_ZERO_SETTLE', '1')                                 # only '1' enables
    assert model.settle('soccer', now='2026-11-19T00:00:01Z')['added'] == 1
    assert es.results('soccer', ['f1'])['f1']['actual'] == 0.0
    assert not history.fm_zero_fill_on()                                             # history fill untouched


# ---------------------------------------------------------------- components

def test_second_set_total_games_settle_from_both_players_set2_games(tmp_path, monkeypatch):
    eid = 'atp:espn:atp:1'
    rows = [_obs(eid, 'p1', 'games_won', 6.0, scope='set2', league='atp'),
            _obs(eid, 'p2', 'games_won', 4.0, scope='set2', league='atp'),
            _obs(eid, 'p2', 'games_won', 4.0, scope='set2', league='atp', source='365scores')]
    _event_store(tmp_path, monkeypatch, rows, comp='atp', eid=eid)
    _forecast('t1', eid, comp='atp', stat='games_played', scope='set2', history_scope='set2', line=9.5,
              component_model='set2_games', identity={'player_id': 'p1', 'competition': 'atp', 'event_id': eid})
    assert model.settle('tennis', now='2026-11-19T00:00:00Z')['added'] == 0          # default OFF: stays unsettled
    assert es.results('tennis', ['t1']) == {}
    monkeypatch.setenv('TENNIS_SET2_SETTLE', '1')
    assert model.settle('tennis', now='2026-11-19T00:00:00Z')['added'] == 1
    assert es.results('tennis', ['t1'])['t1']['actual'] == 10.0


def test_set2_with_one_player_or_a_disagreement_has_no_answer(monkeypatch):
    monkeypatch.setenv('TENNIS_SET2_SETTLE', '1')

    def o(v, src='espn'):
        return (({'record_id': src}), type('O', (), {'value': v, 'final': True, 'participation': 'played', 'source': src})())
    f = {'component_model': 'set2_games', 'history_scope': 'set2', 'identity': {'player_id': 'p1'}}
    assert stats.actual(f, {('p1', 'games_won', 'set2'): [o(6.0)]})[0] is None
    got = stats.actual(f, {('p1', 'games_won', 'set2'): [o(6.0)], ('p2', 'games_won', 'set2'): [o(4.0), o(3.0, 'x')]})
    assert got[0] is None and got[1]


def test_unsettled_components_are_pinned(monkeypatch):
    # the same literals are pinned against workspace_expansion in tests/test_audit1128_expsettle_slips.py
    assert stats.UNSETTLED == {'fantasy_goalie', 'fantasy_tennis', 'first_half_goals', 'set2_games'}
    assert stats.unsettled() == stats.UNSETTLED                                      # TENNIS_SET2_SETTLE default off

    def o(v, rid):
        return ({'record_id': rid}, type('O', (), {'value': v, 'final': True, 'participation': 'played'})())
    two = {('p', 'games_won', 'set2'): [o(6.0, 'a')], ('q', 'games_won', 'set2'): [o(4.0, 'b')]}
    for model_name in stats.unsettled():
        scope = 'set2' if model_name == 'set2_games' else 'regulation'
        assert stats.actual({'component_model': model_name, 'history_scope': scope,
                             'identity': {'player_id': 'p'}}, two) == (None, [])
    monkeypatch.setenv('TENNIS_SET2_SETTLE', '1')
    assert stats.unsettled() == {'fantasy_goalie', 'fantasy_tennis', 'first_half_goals'}


# ---------------------------------------------------------------- settle rotation

def test_an_event_checked_at_kickoff_is_rechecked_first_and_reviewed_old_events_retire(tmp_path, monkeypatch):
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path))
    now = '2026-11-28T12:00:00Z'
    with closing(model.connect('soccer')) as c:
        c.execute('CREATE TABLE IF NOT EXISTS checked(event_key TEXT PRIMARY KEY, at TEXT)')
        for i in range(60):                       # 60 older events, checked a while ago (well after their results)
            start = f'2026-11-2{i % 5}T12:00:00Z'
            c.execute('INSERT INTO forecasts VALUES (?,?,?,?,?,?)', (f'o{i}', 'k', 'eng.1', f'old{i}', start, '{}'))
            c.execute('INSERT INTO checked VALUES (?,?)', (f'eng.1|old{i}', f'2026-11-2{i % 5}T23:00:00Z'))
        # the new final: checked at kickoff (no result yet), most recent check of all
        c.execute('INSERT INTO forecasts VALUES (?,?,?,?,?,?)', ('n1', 'k', 'eng.1', 'new', '2026-11-28T06:00:00Z', '{}'))
        c.execute('INSERT INTO checked VALUES (?,?)', ('eng.1|new', '2026-11-28T06:05:00Z'))
        # a reviewed event already checked after its 7-day window: retired; an unreviewed one keeps rotating
        for eid, fid in (('done', 'd1'), ('open', 'p1')):
            c.execute('INSERT INTO forecasts VALUES (?,?,?,?,?,?)', (fid, 'k', 'eng.1', eid, '2026-11-01T12:00:00Z', '{}'))
            c.execute('INSERT INTO checked VALUES (?,?)', (f'eng.1|{eid}', '2026-11-09T12:00:00Z'))
        c.execute('INSERT INTO reviews VALUES (?,?,?,?)', ('r', 'd1', now, '{}'))
        c.commit()
        assert len(model._settle_queue(c, now)) == 50
        queue = [r['event_id'] for r in model._settle_queue(c, now)]
        assert queue[0] == 'new' and 'done' not in queue and queue[1] == 'open'
        monkeypatch.setenv('SOCCER_TENNIS_SETTLE_ROTATION', '0')
        old = [r['event_id'] for r in model._settle_queue(c, now)]
        assert 'new' not in old and 'done' in old                   # the old order: the new final waits a rotation


# ---------------------------------------------------------------- late summaries

def _iso(t):
    return t.strftime('%Y-%m-%dT%H:%M:%SZ')


def test_a_summary_read_before_the_final_is_due_again_at_the_final(monkeypatch):
    """1213. Verify both the explicit legacy wait and the current final-only retry."""
    now = datetime(2026, 11, 23, 18, tzinfo=timezone.utc)
    early = {'competition': 'eng.1', 'status': 'final', 'start': _iso(now - timedelta(hours=3)),
             'summary_checked_at': _iso(now - timedelta(hours=2, minutes=40)), 'summary_status': 'in_progress'}
    assert history.summary_due(early, {}, now)
    monkeypatch.setenv('SOCCER_SUMMARY_FINAL_REREAD', '0')
    assert not history.summary_due(early, {}, now)                 # off: the old 24 h wait
    monkeypatch.setenv('SOCCER_SUMMARY_FINAL_REREAD', '1')
    kickoff = now - timedelta(hours=3)
    m = {'competition': 'eng.1', 'status': 'final', 'start': _iso(kickoff),
         'summary_checked_at': _iso(kickoff + timedelta(minutes=20)), 'summary_status': 'in_progress'}
    assert history.summary_due(m, {}, now)
    legacy = {k: v for k, v in m.items() if k != 'summary_status'}
    assert history.summary_due(legacy, {}, now)                    # stored before summary_status existed
    assert not history.summary_due({**m, 'summary_status': 'final'}, {}, now)
    old = {**legacy, 'start': _iso(now - timedelta(days=5)), 'summary_checked_at': _iso(now - timedelta(days=5) + timedelta(minutes=20))}
    assert not history.summary_due({**old, 'summary_checked_at': _iso(now - timedelta(hours=1))}, {}, now)
    # no re-read burst of old finals: a legacy early read of a 5-day-old fixture waits its normal 24 h interval
    early_old = {**old, 'summary_checked_at': _iso(now - timedelta(days=5) + timedelta(minutes=20))}
    assert not history._read_before_final(early_old, now)
    monkeypatch.setenv('SOCCER_SUMMARY_FINAL_REREAD', '0')
    assert not history.summary_due(m, {}, now)


def test_an_early_read_final_goes_to_the_front_of_the_summary_queue(monkeypatch):
    t = datetime.now(timezone.utc)
    part = [{'id': 'soccer:team:espn:a'}, {'id': 'soccer:team:espn:b'}]
    fresh = {'event_id': 'e:early', 'competition': 'eng.1', 'status': 'final', 'participants': part,
             'start': _iso(t - timedelta(hours=3)), 'summary_checked_at': _iso(t - timedelta(hours=2, minutes=50)),
             'summary_status': 'in_progress'}
    others = [{'event_id': f'e:{i}', 'competition': 'eng.1', 'status': 'scheduled', 'participants': part,
               'start': _iso(t + timedelta(days=i + 1))} for i in range(8)]          # never-read future fixtures
    monkeypatch.setenv('SOCCER_SUMMARY_FINAL_REREAD', '1')
    assert history.summary_queue(others + [fresh], set())[0]['event_id'] == 'e:early'
    monkeypatch.setenv('SOCCER_SUMMARY_FINAL_REREAD', '0')
    assert 'e:early' not in [m['event_id'] for m in history.summary_queue(others + [fresh], set())]


# ---------------------------------------------------------------- record

def test_record_leaves_out_a_newer_demon_goblin_forecast_of_the_same_prop(monkeypatch, tmp_path):
    from sports.tests.test_expansion_settle import _seed, _f, _rv
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path))
    _seed('tennis', [('s1', 'k1', _f('s1', .58, 'over', 'B+', prop=('e', 'p'), made='2026-11-20T01:00:00Z'), [_rv(5)]),
                     ('g1', 'k2', {**_f('g1', .80, 'over', 'A+', line=1.5, prop=('e', 'p'), made='2026-11-20T02:00:00Z'),
                                   'letter_basis': 'chance_payout_unknown', 'platform': 'prizepicks'}, [_rv(5, 1.5)])])
    def bands():
        by = {b['name']: b for b in es.record('tennis')['bands']}
        return by['55-60%']['wins'], by['65%+']['wins']
    # audit_1128 intent kept explicit: the filter moves Auto-build ranked_chance, so it never turns on by accident for a
    # sport the owner has not approved, and exactly one value restores the old population. Codex F (2026-12-03) approved it
    # for tennis: tennis default ON, rollback only by the exact value '0'.
    assert es.record_visible_only_on() and es.record_visible_only_on('tennis')
    assert bands() == (1, 0)
    for on in ('1', 'true', 'yes', ''):
        monkeypatch.setenv('SOCCER_TENNIS_RECORD_VISIBLE', on)
        assert bands() == (1, 0)
    monkeypatch.setenv('SOCCER_TENNIS_RECORD_VISIBLE', '0')                       # only '0' rolls back (old population)
    assert bands() == (0, 1)


def test_soccer_record_filter_is_on_by_default_with_two_rollbacks(monkeypatch):
    """unpark-3-1220 (owner 2026-12-20): soccer default ON like tennis; SOCCER_RECORD_VISIBLE=0 rolls back soccer only,
    SOCCER_TENNIS_RECORD_VISIBLE=0 rolls back both, =1 forces both on."""
    assert es.record_visible_only_on('soccer') and es.record_visible_only_on('tennis')
    for on in ('true', 'yes', ''):
        monkeypatch.setenv('SOCCER_TENNIS_RECORD_VISIBLE', on)
        assert es.record_visible_only_on('soccer')
    monkeypatch.delenv('SOCCER_TENNIS_RECORD_VISIBLE')
    monkeypatch.setenv('SOCCER_RECORD_VISIBLE', '0')                               # soccer-only rollback
    assert not es.record_visible_only_on('soccer') and es.record_visible_only_on('tennis')
    monkeypatch.setenv('SOCCER_TENNIS_RECORD_VISIBLE', '1')                        # forced on for both
    assert es.record_visible_only_on('soccer')
    monkeypatch.delenv('SOCCER_RECORD_VISIBLE')
    monkeypatch.setenv('SOCCER_TENNIS_RECORD_VISIBLE', '0')                        # both rolled back
    assert not es.record_visible_only_on('soccer') and not es.record_visible_only_on('tennis')


def test_soccer_record_bands_hide_payout_unknown_rows_by_default(monkeypatch, tmp_path):
    """soccer's record() bands: default = main's hide=True population; each rollback = main's old (hide=False) population."""
    from sports.tests.test_expansion_settle import _seed, _f, _rv
    from sports.tests.test_tennis_record_1203 import record_before_branch, old_fields
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path))
    monkeypatch.delenv('SOCCER_TENNIS_RECORD_VISIBLE', raising=False)
    _seed('soccer', [('s1', 'k1', _f('s1', .58, 'over', 'B+', prop=('e', 'p'), made='2026-11-20T01:00:00Z'), [_rv(5)]),
                     ('g1', 'k2', {**_f('g1', .80, 'over', 'A+', line=1.5, prop=('e', 'p'), made='2026-11-20T02:00:00Z'),
                                   'letter_basis': 'chance_payout_unknown', 'platform': 'prizepicks'}, [_rv(1)]),
                     ('a1', 'k3', _f('a1', .62, 'under', 'B'), [_rv(2)]),
                     ('a2', 'k4', {**_f('a2', .67, 'over', 'A'), 'platform': 'underdog'}, [_rv(2.5)]),
                     ('a3', 'k5', _f('a3', .53, 'over', 'Lean'), [_rv(4)])])
    old_population = record_before_branch('soccer', hide=False)
    assert {b['name']: (b['wins'], b['losses'], b['pushes']) for b in old_population['bands']} == {
        '50-55%': (0, 0, 0), '55-60%': (0, 0, 0), '60-65%': (1, 0, 0), '65%+': (0, 1, 1)}     # g1 (hidden, newer) lost
    hidden = record_before_branch('soccer', hide=True)
    for v in (None, '1', 'true', ''):
        if v is None:
            monkeypatch.delenv('SOCCER_TENNIS_RECORD_VISIBLE', raising=False)
        else:
            monkeypatch.setenv('SOCCER_TENNIS_RECORD_VISIBLE', v)
        doc = es.record('soccer')
        assert old_fields(doc) == hidden, v
        assert {b['name']: b['wins'] for b in doc['bands']}['55-60%'] == 1              # s1 counts, g1 left out
    for k in ('SOCCER_RECORD_VISIBLE', 'SOCCER_TENNIS_RECORD_VISIBLE'):
        monkeypatch.delenv('SOCCER_RECORD_VISIBLE', raising=False)
        monkeypatch.delenv('SOCCER_TENNIS_RECORD_VISIBLE', raising=False)
        monkeypatch.setenv(k, '0')
        doc = es.record('soccer')
        assert old_fields(doc) == old_population, k
        assert doc['corrections']['hidden_filter'] is False and doc['corrections']['left_out_hidden'] == 0


def test_fm_zero_settle_doc_names_its_record_and_ranking_effect():
    doc = history.fm_zero_settle_on.__doc__
    assert 'expansion_settle.record' in doc and 'ranked_chance' in doc
    assert 'no projection, chance, side, letter or stake' in doc     # still true; the record effect is stated beside it
    assert 'DEFAULT OFF' in doc and 'starter status' in doc and 'no published' in doc


def test_did_not_play_markers_never_reach_history(tmp_path, monkeypatch):
    """The marker rows sit beside real stats in the event store; no history reader returns them (projections unchanged)."""
    eid = 'soccer:espn:eng.1:9:9'
    path_rows = [_obs(eid, 'soccer:player:espn:u1', APPEARANCE_STAT, 0.0, 'did_not_play'),
                 _obs(eid, 'soccer:player:espn:s1', 'shots', 2.0)]
    _event_store(tmp_path, monkeypatch, path_rows)
    path = isolated_database(tmp_path, 'eng.1')
    sig = history._file_signature(path)
    before = '2026-11-30T00:00:00Z'
    assert history._history(str(path), sig, 'soccer:player:espn:u1', APPEARANCE_STAT, 'regulation', before) == []
    assert [g['value'] for g in history._history(str(path), sig, 'soccer:player:espn:s1', 'shots', 'regulation', before)] == [2.0]
