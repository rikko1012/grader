"""Dota Underdog lines on the Dota member board (dota_underdog + workspace_dota, SCOUT_DOTA_UD). No network: every test
replaces dota_underdog._fetch, and the PrizePicks snapshot / DLTV history reads are replaced too."""
import collections
import copy
import json
import threading
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

import pytest

import dota_history
import dota_underdog as du
import workspace_dota as d
from tests.test_workspace_dota import feed

SAMPLE = Path(__file__).parent / 'fixtures' / 'underdog_dota_2026-12-03.json'
SAMPLE_AT = datetime(2026, 12, 3, 2, 45, tzinfo=timezone.utc)       # when the sample was read


@pytest.mark.parametrize("change", [{"sport_id": "LOL"}, {"match_id": "wrong"}, {"match_type": "SoloGame"}])
def test_dota_fantasy_and_kills_never_bind_a_competing_event(change):
    body = sample()
    assert len(du.parse(body, SAMPLE_AT.timestamp())) == 212
    for line in body["over_under_lines"]:
        line["over_under"]["appearance_stat"].update(change)
    assert not du.parse(body, SAMPLE_AT.timestamp())


def test_dota_underdog_maps_1_3_parses_to_maps_1_3_not_1_2():
    kills = du.parse(one_line(stat=('kills_on_maps_1_2_3', 'Kills on Maps 1+2+3')), time.time())
    assert len(kills) == 1 and kills[0]['stat'] == 'MAPS 1-3 Kills' and kills[0]['period'] == 'Maps 1-3'
    assert dota_history.scope_numbers(kills[0]['period']) == [1, 2, 3]
    fp = du.parse(one_line(stat=('fantasy_points_on_games_1_2_3', 'Fantasy Points in Games 1+2+3')), time.time())
    assert len(fp) == 1 and fp[0]['stat'] == 'MAPS 1-3 Fantasy Points' and fp[0]['period'] == 'Maps 1-3'
    assert dota_history.scope_numbers(fp[0]['period']) == [1, 2, 3]


def sample():
    return json.loads(SAMPLE.read_text(encoding='utf-8'))


def shifted(body=None, ahead=None):
    """The sample with every match moved so it starts as far after now as it did after the sample's read."""
    body = copy.deepcopy(body or sample())
    delta = (ahead or (datetime.now(timezone.utc) - SAMPLE_AT))
    for g in body['games']:
        t = datetime.fromisoformat(g['scheduled_at'].replace('Z', '+00:00')) + delta
        g['scheduled_at'] = t.isoformat().replace('+00:00', 'Z')
    return body


def one_line(choices=(('higher', 'active'),), stat=('kills_on_maps_1_2', 'Kills on Maps 1+2'), start=None, line_type='balanced',
             mult='1.0', name='MidOne', status='active'):
    start = start or (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    return {'over_under_lines': [{'id': 'L1', 'line_type': line_type, 'status': status, 'stat_value': '15.5',
                                  'options': [{'choice': c, 'status': s, 'payout_multiplier': mult} for c, s in choices],
                                  'over_under': {'id': 'OU1', 'appearance_stat': {'appearance_id': 'A1', 'stat': stat[0], 'display_stat': stat[1]}}}],
            'appearances': [{'id': 'A1', 'match_id': 7, 'player_id': 'P1', 'team_id': 'T1'}],
            'players': [{'id': 'P1', 'first_name': '', 'last_name': name}],
            'games': [{'id': 7, 'scheduled_at': start, 'full_team_names_title': 'Team vs Opponent',
                       'away_team_id': 'T1', 'home_team_id': 'T2'}]}


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    calls = {'fetch': 0, 'pp': 0, 'read': 0}

    def no_network():
        calls['fetch'] += 1
        raise RuntimeError('no network in tests')
    monkeypatch.setattr(du, '_fetch', no_network)
    monkeypatch.delenv('SCOUT_DOTA_UD', raising=False)
    d.reset()
    du.reset()
    yield calls
    join_ud_threads()          # no background read outlives the test's fakes (monkeypatch undoes them after this)
    d.reset()
    du.reset()


def pp_ok(monkeypatch, age_min=5, read=None):
    observed = (datetime.now(timezone.utc) - timedelta(minutes=age_min)).isoformat()
    doc = feed()                                    # one start time for every build in a test
    monkeypatch.setattr(dota_history, 'board', lambda max_age=0: (copy.deepcopy(doc), observed))
    monkeypatch.setattr(dota_history, 'read', read or (lambda rows: {}))
    return observed


def pp_down(monkeypatch):
    """The Dota database down: the snapshot read AND the history read fail (one Postgres)."""
    def down(*a, **k):
        raise OSError('database unavailable')
    monkeypatch.setattr(dota_history, 'board', down)
    monkeypatch.setattr(dota_history, 'read', down)


def ud_loaded(body, age_s=60, error=None):
    """A board read age_s ago (as a finished background read leaves it)."""
    at = time.time() - age_s
    du._B.update(at=at, tried=at, body=body, seen=du.stamp(at), error=error, busy=0.0)


def build():
    st, body = d._build()
    return st, json.loads(body)


# ------------------------------------------------------------------------------------------------------------------ parse

def test_sample_counts_by_stat_and_every_line_is_over_only():
    rows = du.parse(sample(), SAMPLE_AT.timestamp())
    assert len(rows) == 212
    assert collections.Counter(r['stat'] for r in rows) == {'MAPS 1-2 Kills': 107, 'MAPS 1-2 Fantasy Points': 105}
    assert all(set(r['sides']) == {'over'} for r in rows)          # Underdog lists the higher option only: no Under made up
    assert {r['period'] for r in rows} == {'Maps 1-2'}
    assert all(r['player'] and r['player'] == r['player'].strip() for r in rows)   # nickname from last_name, first_name ''/None
    recs = d.ud_normalize(rows, '2026-12-03T02:45:00+00:00')
    assert all(r['offer']['over']['offered'] and not r['offer']['under']['offered'] for r in recs)
    # 'A vs B' is away vs home: checked on the sample's rosters (Topson on OG, Yatoro on Team Spirit, Ame on Xtreme Gaming)
    team = {r['player']['name']: r['player']['team'] for r in recs}
    assert team['Topson'] == 'OG' and team['Yatoro'] == 'Team Spirit' and team['Ame'] == 'Xtreme Gaming' and team['miCKe'] == 'Team Liquid'


def test_kills_land_on_the_prizepicks_stat_and_period_labels():
    pp = d.normalize(feed(), time.time())[0]
    ud = d.ud_normalize(du.parse(one_line(), time.time()), du.stamp(time.time()))[0]
    assert (ud['market']['stat'], ud['market']['period'], ud['market']['period_label']) == \
           (pp['market']['stat'], pp['market']['period'], pp['market']['period_label']) == ('MAPS 1-2 Kills', 'Maps 1-2', 'Maps 1-2')
    assert dota_history.scope_numbers(ud['market']['period']) == [1, 2]      # never 'Maps 1+2' (which reads as Map 1 only)
    assert ud['market']['line_type'] == 'standard' and ud['offer']['platform'] == 'underdog'
    assert ud['event']['id'] == 'ud-7' and ud['player']['id'] == 'ud-P1' and ud['event']['id_kind'] == 'underdog'
    assert ud['scout']['hold'] == pp['scout']['hold'] == {'short': 'No forecast', 'reason': 'Grader has no forecast for this line.'}     # dw-1211
    assert ud['slip_ok'] is False and ud['scout']['grade'] is None and ud['scout']['side'] is None
    assert ud['offer']['offer_id'] != 'L1' and ud['offer']['offer_id'].startswith('e-')    # the shared contract's row id


def test_sides_follow_what_underdog_lists():
    now = time.time()
    side = lambda body: [sorted(r['sides']) for r in du.parse(body, now)]
    assert side(one_line((('higher', 'active'), ('lower', 'active')))) == [['over', 'under']]   # lower appears when listed
    assert side(one_line((('higher', None), ('lower', None)))) == [['over', 'under']]
    assert side(one_line((('higher', 'active'), ('lower', 'suspended')))) == [['over']]
    assert side(one_line((('higher', 'suspended'), ('lower', 'active')))) == [['under']]
    assert side(one_line((('higher', 'suspended'), ('lower', 'suspended')))) == []
    assert side(one_line(())) == []
    rec = d.ud_normalize(du.parse(one_line((('higher', 'active'), ('lower', 'active'))), now), du.stamp(now))[0]
    assert rec['offer']['over']['offered'] and rec['offer']['under']['offered']


def test_only_standard_lines_of_the_two_exact_stats():
    now = time.time()
    assert du.parse(one_line(line_type='discounted'), now) == []
    assert du.parse(one_line(mult='1.25'), now) == []                       # a boosted side is not the standard line
    assert du.parse(one_line(status='suspended'), now) == []
    assert du.parse(one_line(stat=('assists_on_maps_1_2', 'Assists on Maps 1+2')), now) == []
    assert du.parse(one_line(stat=('kills_on_maps_1_5', 'Kills on Maps 1-5')), now) == []
    assert du.parse(one_line(stat=('kills_on_maps_1_2', 'Kills on Maps 1+2+3')), now) == []    # code and label must agree
    assert len(du.parse(one_line(stat=('fantasy_points_on_games_1_2', 'Fantasy Points in Games 1+2')), now)) == 1


def test_started_matches_are_dropped():
    now = float(int(time.time()))
    # 'starts exactly now' uses the same instant as now, in whole seconds (datetime.now() read after time.time() can be a few
    # microseconds later, and a fractional now does not round-trip through isoformat: the case depended on the clock)
    for start in ((datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(), datetime.fromtimestamp(now, timezone.utc).isoformat()):
        assert du.parse(one_line(start=start), now) == []
    rows = du.parse(sample(), datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc).timestamp())   # the 11:00 match has started
    assert rows and all(r['start'] > datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc) for r in rows)
    assert len(rows) < 212


def test_constants_match_the_cs2_underdog_and_prizepicks_rules():
    import comparison
    import prizepicks
    import underdog
    assert du.STALE_MIN == comparison.STALE_MIN and du.REFRESH == underdog.REFRESH and du.KEEP_MIN == prizepicks.STALE_MIN


# --------------------------------------------------------------------------------------------------- feeds, kept apart

def test_both_feeds_side_by_side(monkeypatch):
    pp_ok(monkeypatch)
    ud_loaded(shifted())
    st, body = build()
    assert st == 200
    by = collections.Counter(r['offer']['platform'] for r in body['records'])
    assert by['prizepicks'] == 1 and by['underdog'] == 212
    assert body['platforms'] == {'prizepicks': {'label': 'PrizePicks', 'kind': 'pickem'}, 'underdog': {'label': 'Underdog', 'kind': 'pickem'}}
    assert body['feeds']['prizepicks']['state'] == 'ok' and body['feeds']['underdog']['state'] == 'ok'
    assert set(d._SNAP['index']) == {(r['offer']['platform'], r['offer']['offer_id']) for r in body['records']}
    assert not any(r.get('stale') for r in body['records'])


def test_prizepicks_down_keeps_the_underdog_rows(monkeypatch):
    pp_down(monkeypatch)
    ud_loaded(shifted())
    st, body = build()
    assert st == 200 and len(body['records']) == 212
    assert {r['offer']['platform'] for r in body['records']} == {'underdog'}
    assert body['feeds']['prizepicks'] == {'state': 'failed', 'at': None, 'error': du.FAILED}
    assert body['feeds']['underdog']['state'] == 'ok'
    # the history read failed too (one database): the lines show, with no history numbers
    assert all(r['history']['l10'] is None for r in body['records'])


def test_underdog_down_keeps_the_prizepicks_rows_unchanged(monkeypatch, isolated):
    pp_ok(monkeypatch)
    monkeypatch.setenv('SCOUT_DOTA_UD', '0')
    _, before = d._build()
    pp_only = json.loads(before)['records']
    d.reset(); du.reset()
    monkeypatch.delenv('SCOUT_DOTA_UD')
    st, body = build()                     # first read: starts one background read, which fails; the board never waits for it
    for t in threading.enumerate():
        if t.name == 'dota-underdog':
            t.join(5)
    st, body = build()
    assert st == 200 and isolated['fetch'] == 1
    assert body['records'] == pp_only
    assert body['feeds']['underdog'] == {'state': 'failed', 'at': None, 'error': du.FAILED}
    st, body = build()
    assert isolated['fetch'] == 1           # a failed read is not retried before REFRESH


def test_nothing_at_all_is_no_board(monkeypatch):
    pp_down(monkeypatch)
    with pytest.raises(ValueError):
        d._build()                          # PrizePicks down and Underdog not read yet: no board, as before


def test_underdog_keeps_its_last_good_board_then_goes_stale_then_drops(monkeypatch):
    pp_ok(monkeypatch)
    body = shifted()
    ud_loaded(body, age_s=10 * 60, error='ConnectionError: x')       # last read failed, the good board is 10 min old
    _, b = build()
    assert b['feeds']['underdog']['state'] == 'ok' and len([r for r in b['records'] if r['offer']['platform'] == 'underdog']) == 212
    d.reset(); du.reset()
    ud_loaded(body, age_s=20 * 60, error='ConnectionError: x')
    _, b = build()
    ud = [r for r in b['records'] if r['offer']['platform'] == 'underdog']
    assert b['feeds']['underdog']['state'] == 'stale' and len(ud) == 212 and all(r['stale'] for r in ud)
    assert not any(r.get('stale') for r in b['records'] if r['offer']['platform'] == 'prizepicks')
    d.reset(); du.reset()
    ud_loaded(body, age_s=91 * 60, error='ConnectionError: x')
    _, b = build()
    assert b['feeds']['underdog']['state'] == 'failed' and {r['offer']['platform'] for r in b['records']} == {'prizepicks'}


def test_seen_at_is_scouts_read_time():
    ud_loaded(one_line(), age_s=120)
    rows, _h, feed_ = d._ud_part(time.time())
    assert rows[0]['offer']['seen_at'] == du._B['seen'] == feed_['at']


def test_flag_off_is_todays_board_byte_for_byte(monkeypatch, isolated):
    """SCOUT_DOTA_UD=0: the body is assembled exactly as before Underdog existed, and Underdog is never read."""
    observed = pp_ok(monkeypatch, age_min=45)
    monkeypatch.setenv('SCOUT_DOTA_UD', '0')
    ud_loaded(shifted())
    frozen = time.time()
    monkeypatch.setattr(d.time, 'time', lambda: frozen)
    st, body = d._build()
    rows = d.normalize(dota_history.board()[0], frozen)
    for r in rows:
        r['offer']['seen_at'] = observed
        r['stale'] = True
    expected = json.dumps({'sport': 'dota', 'records': rows, 'feeds': {'prizepicks': {'state': 'stale', 'at': observed, 'error': None}},
                           'platforms': {'prizepicks': {'label': 'PrizePicks', 'kind': 'pickem'}}}).encode()
    assert st == 200 and body == expected
    assert set(d._SNAP['index']) == {('prizepicks', rows[0]['offer']['offer_id'])}
    assert isolated['fetch'] == 0 and not [t for t in threading.enumerate() if t.name == 'dota-underdog']
    pp_down(monkeypatch)
    with pytest.raises(OSError):
        d._build()                          # and a PrizePicks failure is still no board, as before
    st, doc = (lambda r: d.line_doc(None, 'dota', 'prizepicks', r))(rows[0]['offer']['offer_id'])
    assert doc['context']['rows'][0] == {'label': 'Source', 'value': 'PrizePicks', 'group': 'Line'} and len(doc['books']) == 1


def test_prizepicks_rows_are_identical_with_underdog_on(monkeypatch):
    pp_ok(monkeypatch)
    frozen = time.time()
    monkeypatch.setattr(d.time, 'time', lambda: frozen)
    monkeypatch.setenv('SCOUT_DOTA_UD', '0')
    _, off = d._build()
    d.reset()
    monkeypatch.delenv('SCOUT_DOTA_UD')
    ud_loaded(shifted())
    du._B['at'] = du._B['tried'] = frozen - 60
    _, on = d._build()
    pp_on = [r for r in json.loads(on)['records'] if r['offer']['platform'] == 'prizepicks']
    assert json.dumps(pp_on) == json.dumps(json.loads(off)['records'])
    assert json.loads(on)['feeds']['prizepicks'] == json.loads(off)['feeds']['prizepicks']


# ------------------------------------------------------------------------------------------------------------- the card

def history_rows(at):
    return [(11, 1, at, 5, 2, 9, 'Hero', 500, 600, 1, 1, 'Team', 'Opponent'),
            (11, 2, at, 8, 3, 7, 'Hero', 500, 600, 1, 1, 'Team', 'Opponent')]


def test_line_doc_for_an_underdog_row_and_kills_history(monkeypatch):
    at = datetime.now(timezone.utc) - timedelta(days=2)
    reads = []

    def read(records):
        reads.append(sorted(r['player']['name'] for r in records))
        return {'midone': {'id': 10, 'role': 2, 'rows': history_rows(at)}, 'player': {'id': 10, 'role': 2, 'rows': history_rows(at)}}
    pp_ok(monkeypatch, read=read)
    body = one_line(name='MidOne')
    body['over_under_lines'].append(copy.deepcopy(body['over_under_lines'][0]))
    body['over_under_lines'][1].update(id='L2', stat_value='70.5')
    body['over_under_lines'][1]['over_under']['appearance_stat'].update(stat='fantasy_points_on_games_1_2', display_stat='Fantasy Points in Games 1+2')
    ud_loaded(body)
    build()                                                     # starts the background Underdog history read
    join_ud_threads()
    _, b = build()                                              # and this build uses what it left
    ud = {r['market']['stat']: r for r in b['records'] if r['offer']['platform'] == 'underdog'}
    kills, fantasy = ud['MAPS 1-2 Kills'], ud['MAPS 1-2 Fantasy Points']
    assert ['MidOne'] in reads                                  # the Underdog history read: kills rows only
    st, doc = d.line_doc(None, 'dota', 'underdog', kills['offer']['offer_id'])
    assert st == 200
    assert doc['context']['rows'][:2] == [{'label': 'Source', 'value': 'Underdog', 'group': 'Line'},
                                          {'label': 'Period', 'value': 'Maps 1-2', 'group': 'Line'}]
    assert [g['value'] for g in doc['history']['series']] == [13] and doc['history']['tally'] == {'n': 1, 'over': 0, 'under': 1, 'push': 0}
    assert doc['record']['player']['role'] == 'Mid' and doc['forecast'] is None
    assert [x['row_id'] for x in doc['books']] == [kills['offer']['offer_id']]
    # Fantasy points (dota-cards-1203, SCOUT_DOTA_CARD_DATA default on): scored with the owner-confirmed Underdog formula. These
    # rows carry no last hits, so no series counts - never zero-filled, and no 'unavailable' sentence (that is PrizePicks' / flag 0;
    # tests/test_dota_cards.py has the hand-computed values and the flag-off card)
    st, doc = d.line_doc(None, 'dota', 'underdog', fantasy['offer']['offer_id'])
    assert st == 200 and doc['history'] == {'series': [], 'tally': {'n': 0, 'over': 0, 'under': 0, 'push': 0}, 'avg': None}
    assert fantasy['history']['l10'] == {'n': 0, 'over': 0, 'under': 0, 'push': 0} and fantasy['history']['avg'] is None
    assert d.line_doc(None, 'dota', 'prizepicks', kills['offer']['offer_id'])[0] == 404    # index keyed by platform


def test_line_doc_player_data_on_every_row_never_on_the_board(monkeypatch):
    """dota-grading-1203-hist: every Dota card (PrizePicks and Underdog, kills and fantasy) carries the player's DLTV data from
    the refresh's shared read; the board body (700 members) carries only the tallies, as before; nothing enters scout."""
    at = datetime.now(timezone.utc) - timedelta(days=2)
    entry = {'id': 10, 'role': 2, 'rows': history_rows(at)}
    pp_ok(monkeypatch, read=lambda records: {'midone': entry, 'player': entry})
    body = one_line(name='MidOne')
    body['over_under_lines'].append(copy.deepcopy(body['over_under_lines'][0]))
    body['over_under_lines'][1].update(id='L2', stat_value='70.5')
    body['over_under_lines'][1]['over_under']['appearance_stat'].update(stat='fantasy_points_on_games_1_2', display_stat='Fantasy Points in Games 1+2')
    ud_loaded(body)
    build()
    join_ud_threads()
    _, b = build()
    assert not any('player_data' in r or 'games' in r['history'] for r in b['records'])
    for r in b['records']:
        assert all(r['scout'].get(k) is None for k in ('side', 'p_side', 'grade', 'units')) and r['slip_ok'] is False
        st, doc = d.line_doc(None, 'dota', r['offer']['platform'], r['offer']['offer_id'])
        pd = doc['player_data']
        assert st == 200 and pd['source'] == 'DLTV' and [g['kills'] for g in pd['games']] == [8, 5]   # newest first: Map 2 before Map 1
        assert pd['shares']['maps'] == 0                        # older rows without team totals: no share invented
        if 'Fantasy' in r['market']['stat']:      # Underdog fantasy: owner formula; these rows have no last hits -> nothing counted
            assert pd['tallies']['l10'] == r['history']['l10'] == {'n': 0, 'over': 0, 'under': 0, 'push': 0}
            assert not any(g['counts_for_scope'] for g in pd['games']) and all(g['fp'] is None for g in pd['games'])
        else:
            assert pd['tallies']['l10'] == r['history']['l10'] and pd['scope']['unit'] == 'series total of maps 1+2'
    monkeypatch.setattr(dota_history, 'card', lambda *a: 1 / 0)    # a card-data defect never breaks the line card
    d._SNAP['at'] = time.time()
    rid = b['records'][0]['offer']
    st, doc = d.line_doc(None, 'dota', rid['platform'], rid['offer_id'])
    assert st == 200 and doc['player_data'] is None


def test_history_read_failure_keeps_the_last_good_history(monkeypatch):
    at = datetime.now(timezone.utc) - timedelta(days=2)
    pp_ok(monkeypatch, read=lambda records: {'midone': {'id': 10, 'role': 2, 'rows': history_rows(at)}})
    ud_loaded(one_line())
    build()
    join_ud_threads()
    _, b = build()
    rid = [r for r in b['records'] if r['offer']['platform'] == 'underdog'][0]['offer']['offer_id']
    assert len(d._SNAP['histories'][rid]) == 1

    def down(records):
        raise OSError('db blip')
    monkeypatch.setattr(dota_history, 'read', down)
    d._UD_HIST['at'] = 0.0                                       # due for a new read
    d._build()
    join_ud_threads()
    assert d._UD_HIST['failed']                                  # the read ran and failed
    d._build()
    assert len(d._SNAP['histories'][rid]) == 1


def rec_like(platform, name='MidOne', team='RISE', teams=('RISE', 'PARIVISION'), start='2026-12-03T11:00:00+00:00',
             stat='MAPS 1-2 Kills', period='Maps 1-2'):
    return {'offer': {'platform': platform}, 'market': {'stat': stat, 'period': period},
            'player': {'name': name, 'team': team}, 'event': {'teams': list(teams), 'start_utc': start}}


def test_same_prop_needs_exact_evidence_never_names_alone():
    pp = rec_like('prizepicks')
    assert d.same_prop(pp, rec_like('underdog'))
    assert d.same_prop(pp, rec_like('underdog', name='MIDONE ', teams=('parivision', 'rise'), team='rise',
                                    start='2026-12-03T11:30:00+00:00'))
    for other in (rec_like('prizepicks'),                                         # same platform
                  rec_like('underdog', name='MidOne2'),
                  rec_like('underdog', team='PARIVISION'),
                  rec_like('underdog', teams=('RISE', 'Team Spirit')),
                  rec_like('underdog', teams=('RISE',)),
                  rec_like('underdog', start='2026-12-03T11:31:00+00:00'),
                  rec_like('underdog', stat='MAPS 1-2 Fantasy Points'),
                  rec_like('underdog', period='Maps 1-3'),
                  rec_like('underdog', name='')):
        assert not d.same_prop(pp, other)


def test_card_lists_the_other_app_only_when_proven(monkeypatch):
    pp_ok(monkeypatch)
    start = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    doc = feed()
    doc['data'][0]['attributes']['start_time'] = start
    monkeypatch.setattr(dota_history, 'board', lambda max_age=0: (doc, datetime.now(timezone.utc).isoformat()))
    pp_rec = d.normalize(doc, time.time())[0]
    assert pp_rec['player']['team'] == 'Team' and pp_rec['player']['name'] == 'Player'
    # PrizePicks' fixture has no opponent text: its team pair is one team, so even the same name and start prove nothing
    ud_loaded(one_line(name='Player', start=start))
    _, b = build()
    ud = [r for r in b['records'] if r['offer']['platform'] == 'underdog'][0]
    assert len(d.line_doc(None, 'dota', 'underdog', ud['offer']['offer_id'])[1]['books']) == 1
    assert len(d.line_doc(None, 'dota', 'prizepicks', pp_rec['offer']['offer_id'])[1]['books']) == 1
    # with the opponent on the PrizePicks line (same team pair, team, name, stat, period, start): listed both ways
    doc['data'][0]['attributes']['description'] = 'Opponent'
    d.reset()
    ud_loaded(one_line(name='Player', start=start))
    _, b = build()
    ud = [r for r in b['records'] if r['offer']['platform'] == 'underdog'][0]
    books = d.line_doc(None, 'dota', 'underdog', ud['offer']['offer_id'])[1]['books']
    assert [x['platform'] for x in books] == ['underdog', 'prizepicks']
    books = d.line_doc(None, 'dota', 'prizepicks', pp_rec['offer']['offer_id'])[1]['books']
    assert [x['platform'] for x in books] == ['prizepicks', 'underdog']


# ------------------------------------------------------------------------------------------------------- single flight

def test_700_board_reads_start_one_underdog_read(monkeypatch):
    gate = threading.Event()
    calls = []

    def slow():
        calls.append(1)
        gate.wait(5)
        return shifted()
    monkeypatch.setattr(du, '_fetch', slow)
    out = []
    ts = [threading.Thread(target=lambda: out.append(du.board())) for _ in range(700)]
    t0 = time.time()
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert time.time() - t0 < 5 and len(out) == 700           # nobody waited for Underdog
    gate.set()
    for t in threading.enumerate():
        if t.name == 'dota-underdog':
            t.join(5)
    assert len(calls) == 1 and du._B['body'] is not None and du._B['error'] is None
    for _ in range(50):
        du.board()
    assert len(calls) == 1                                     # fresh: no new read until REFRESH


def test_a_hung_read_does_not_block_refreshes_for_ever(monkeypatch, isolated):
    stuck = time.time() - du.BUSY_MAX - 1
    du._B.update(busy=stuck, tried=stuck - du.REFRESH)
    old_gen = du._B['gen']
    du.board()                                                 # the stuck read no longer blocks: one new read starts
    for t in threading.enumerate():
        if t.name == 'dota-underdog':
            t.join(5)
    assert isolated['fetch'] == 1 and du._B['gen'] == old_gen + 1
    monkeypatch.setattr(du, '_fetch', lambda: shifted())
    du._refresh(old_gen)                                       # the old read finishing late never overwrites the board
    assert du._B['body'] is None and du._B['at'] == 0.0


def test_research_path_does_not_read_underdog():
    root = Path(__file__).resolve().parent.parent
    for f in list(root.glob('dota_projection*.py')) + [root / 'dota_history.py']:
        assert 'dota_underdog' not in f.read_text(encoding='utf-8'), f.name
        assert 'underdog' not in f.read_text(encoding='utf-8').lower() or f.name == 'dota_history.py', f.name


# ------------------------------------------------------------------- review dota-ud-1203: nothing slow inside the board build

def join_ud_threads(timeout=10):
    for t in threading.enumerate():
        if t.name.startswith('dota-underdog'):
            t.join(timeout)


def test_underdog_history_read_never_runs_inside_the_board_build(monkeypatch):
    """The DLTV history read for the Underdog kills rows (up to ~107 names) runs in the background: a blocked read never holds the
    shared board build that members wait on. The PrizePicks history read is unchanged (it stays in the build, as before)."""
    gate = threading.Event()
    reads = []
    at = datetime.now(timezone.utc) - timedelta(days=2)

    def read(records):
        reads.append({r['player']['name'] for r in records})
        if 'MidOne' in reads[-1]:
            gate.wait(10)                                             # the Underdog read hangs (a slow database)
        return {'midone': {'id': 10, 'role': 2, 'rows': history_rows(at)}}
    pp_ok(monkeypatch, read=read)
    ud_loaded(one_line(name='MidOne'))
    try:
        t0 = time.time()
        st, b = build()
        assert st == 200 and time.time() - t0 < 2                     # the build answered with the history read still blocked
        rid = [r for r in b['records'] if r['offer']['platform'] == 'underdog'][0]['offer']['offer_id']
        assert d._SNAP['histories'][rid] == []                        # nothing yet: no numbers until the read lands
        t0 = time.time()
        build()                                                       # a second build while the read hangs: no second read
        assert time.time() - t0 < 2 and sum('MidOne' in x for x in reads) == 1
    finally:
        gate.set()
    join_ud_threads()
    build()                                                           # the next build uses the history the read left
    assert len(d._SNAP['histories'][rid]) == 1
    assert sum('MidOne' in x for x in reads) == 1


def test_fresh_player_proof_refreshes_one_background_read_before_next_slate(monkeypatch, tmp_path):
    import dota_identity as identity

    monkeypatch.setenv("DOTA_FORECAST_DIR", str(tmp_path / "alias # store"))
    monkeypatch.setenv("SCOUT_DOTA_CARD_DATA", "1")
    key = ("underdog", "stable-id")
    alias = dota_history.alias_key(key)
    records = [{"player": {"name": "old handle", "id": "ud-stable-id"}}]
    calls = []

    def read(batch):
        assert threading.current_thread().name == "dota-underdog-history"
        calls.append(batch)
        match = dota_history.verified_aliases({key})
        if key in match and match[key] is None:
            raise OSError("test failed DLTV read after revocation")
        return {alias: {"id": match[key]}} if key in match else {}

    def get():
        saved, busy = d._ud_saved(records, "same-board", time.time())
        join_ud_threads()
        return saved, busy

    monkeypatch.setattr(dota_history, "read", read)
    assert get() == ({}, True)
    assert get() == ({}, False)
    con = identity.aliases_db()
    try:
        con.execute("PRAGMA journal_mode=WAL")
        identity.add_event(con, key[0], "player", key[1], 78, "proven", {})
        assert get()[1] and get() == ({alias: {"id": 78}}, False)
        assert len(calls) == 2
        identity.add_event(con, key[0], "player", "unrelated", 45, "proven", {})
        get()
        assert get() == ({alias: {"id": 78}}, False) and len(calls) == 2
        identity.add_event(con, key[0], "player", key[1], 78, "revoked", {})
        assert get()[1]
        assert get() == ({alias: None}, False)
        assert len(calls) == 3
    finally:
        con.close()


def test_failed_underdog_history_read_waits_a_refresh_before_trying_again(monkeypatch):
    """A database outage: the Underdog history read fails once and is not retried on every build (each would wait up to a 5 s
    connect timeout); it is tried again after dota_underdog.REFRESH."""
    ud_reads = []

    def read(records):
        if any(r['player']['name'] == 'MidOne' for r in records):
            ud_reads.append(1)
            raise OSError('database unavailable')
        return {}
    pp_ok(monkeypatch, read=read)
    ud_loaded(one_line(name='MidOne'))
    for _ in range(5):
        d._build()
        join_ud_threads()
    assert len(ud_reads) == 1
    d._UD_HIST['failed'] = time.time() - du.REFRESH - 1               # a refresh later
    d._build()
    join_ud_threads()
    assert len(ud_reads) == 2


def test_board_is_rebuilt_soon_while_underdog_is_loading(monkeypatch):
    """After a restart the first board has Underdog 'loading'; it is kept 5 s (not the full 60 s) so the Underdog rows show once
    the first read lands. A normal board keeps the 60 s TTL, and a flag-off board returns exactly what it returned before."""
    pp_ok(monkeypatch)
    out = d._build_shared()
    assert len(out) == 3 and out[2] == 5 and json.loads(out[1])['feeds']['underdog']['state'] == 'loading'
    join_ud_threads()
    d.reset(); du.reset()
    ud_loaded(shifted())
    out = d._build_shared()                                       # Underdog 'ok', its history read just started: kept 5 s too
    assert len(out) == 3 and out[2] == 5 and json.loads(out[1])['feeds']['underdog']['state'] == 'ok'
    join_ud_threads()
    out = d._build_shared()                                       # history in: the normal 60 s TTL
    assert len(out) == 2 and json.loads(out[1])['feeds']['underdog']['state'] == 'ok'
    monkeypatch.setenv('SCOUT_DOTA_UD', '0')
    out = d._build_shared()
    assert len(out) == 2


def test_snapshot_uses_the_short_keep(monkeypatch):
    import server
    pp_ok(monkeypatch)
    server._RESULTS.clear()
    calls = []
    real = server.shared

    def spy(key, compute, ttl=60, wait=None):
        calls.append((key, compute, ttl))
        return real(key, compute, ttl, wait)
    monkeypatch.setattr(server, 'shared', spy)
    assert d.snapshot(server, 'dota') is not None
    assert calls[0][0] == ('ws_dota',) and calls[0][2] == 60 and calls[0][1] is d._build_shared
    join_ud_threads()
    server._RESULTS.clear()


def test_a_due_refresh_never_makes_a_member_wait(monkeypatch):
    """Review dota-ud-1203: with a board in memory and its 5-minute refresh due, the read that starts hangs; board() and the
    board build still answer at once from the board in memory, and exactly one read runs."""
    gate = threading.Event()
    calls = []

    def hung():
        calls.append(1)
        gate.wait(10)
        return shifted()
    monkeypatch.setattr(du, '_fetch', hung)
    pp_ok(monkeypatch)
    ud_loaded(shifted(), age_s=du.REFRESH + 1)
    try:
        t0 = time.time()
        b = du.board()
        assert time.time() - t0 < 0.5 and b['body'] is not None         # the old board, at once
        t0 = time.time()
        st, body = build()
        assert st == 200 and time.time() - t0 < 1
        assert len([r for r in body['records'] if r['offer']['platform'] == 'underdog']) == 212
        for _ in range(20):
            build()
        deadline = time.time() + 5
        while not calls and time.time() < deadline:
            time.sleep(0.01)
        assert len(calls) == 1
    finally:
        gate.set()
    join_ud_threads()
    assert len(calls) == 1 and du._B['error'] is None


def test_one_match_label_per_underdog_game():
    """Review minor: the game's header and every card name the teams in Underdog's title order (away vs home), whichever side the
    player is on; the player's own team and opponent stay the player's."""
    recs = d.ud_normalize(du.parse(sample(), SAMPLE_AT.timestamp()), '2026-12-03T02:45:00+00:00')
    by_event = collections.defaultdict(set)
    for r in recs:
        by_event[r['event']['id']].add(r['event']['label'])
    assert len(by_event) == 11 and all(len(v) == 1 for v in by_event.values())
    topson = next(r for r in recs if r['player']['name'] == 'Topson')
    assert topson['player']['team'] == 'OG' and topson['player']['opponent'] and topson['player']['opponent'] != 'OG'
    assert topson['event']['label'] in (f"OG vs {topson['player']['opponent']}", f"{topson['player']['opponent']} vs OG")


# ------------------------------------------------------------------------------------------ dw-1211: ungraded row wording

# never on a Dota row with no letter: Dota letters are live (owner override), so "not published" / "Player research" were false
DW_BANNED = ('not published', 'not released', 'Player research', 'Line available', 'hit rate', 'Hit rate', 'still building',
             'not yet', 'pending review', 'unvalidated')


def test_ungraded_dota_rows_read_like_main_ungraded_sports_rows():
    """dw-1211: a Dota row without a letter names why in main's own sports words (workspace_sports.no_forecast): a stat Grader's
    model does not cover (Underdog fantasy points) reads "Stat not graded"; any other row with no forecast (an unmatched player, a
    line with no saved forecast) reads "No forecast". Same fields as before (hold short + reason, validation kind / label / detail);
    the history note stays; no status or hedge words."""
    import workspace_sports as ws
    recs = d.ud_normalize(du.parse(sample(), SAMPLE_AT.timestamp()), '2026-12-03T02:45:00+00:00') + d.normalize(feed(), time.time())
    assert {r['market']['stat_label'] for r in recs} >= {'Kills', 'Fantasy Points'}
    text = json.dumps(recs)
    for banned in DW_BANNED:
        assert banned not in text, banned
    reason, short = ws.no_forecast('Market not supported', 'Fantasy Points')
    reason_nf, short_nf = ws.no_forecast(None, 'Kills')
    for r in recs:
        s = r['scout']
        want = (short, reason) if r['market']['stat_label'] == 'Fantasy Points' else (short_nf, reason_nf)
        assert s['hold'] == {'short': want[0], 'reason': want[1]}
        assert s['validation'] == {'kind': 'history', 'label': want[0], 'detail': 'Historical results at this line, not a predicted chance.'}
        assert (s['grade'], s['side'], s['p_side'], s['units'], r['slip_ok'], r['research_only']) == (None, None, None, None, False, True)
    assert (short, reason) == ('Stat not graded', "Grader's model does not cover Fantasy Points.")
    assert (short_nf, reason_nf) == ('No forecast', 'Grader has no forecast for this line.')
