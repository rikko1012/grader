"""Dota member board, Codex decisions 1-3 (2026-12-03): (3) a fresh successful PrizePicks snapshot with zero Dota lines is the normal
empty state, never an error, while a failed, incomplete or stale snapshot stays an error; (2) fantasy-point rows say their history is
unavailable for that scoring format (never a guessed or zero-filled number); (1) Underdog lines whose side multiplier is not 1.0x are
kept apart by dota_underdog.parse for capture and never reach the default board. No network: every read is replaced."""
import copy
import json
import time
from datetime import datetime, timezone, timedelta

import pytest

import dota_history
import dota_underdog as du
import prizepicks
import workspace_dota as d
from tests.test_workspace_dota import feed
from tests.test_workspace_dota_ud import (build, isolated, join_ud_threads, one_line, pp_down, sample, shifted,  # noqa: F401
                                         ud_loaded, SAMPLE_AT)


def saved_board(monkeypatch, body, age_min):
    """The collector's saved snapshot (scraper_state.prizepicks_board_v1) read through the real unpack_board: its expiry rules apply."""
    observed = (datetime.now(timezone.utc) - timedelta(minutes=age_min)).isoformat()
    raw = json.dumps({'observed_at': observed, 'body': body})
    monkeypatch.setattr(dota_history, 'board',
                        lambda max_age=dota_history.FRESH_SECONDS: dota_history.unpack_board(raw, datetime.now(timezone.utc), max_age))
    monkeypatch.setattr(dota_history, 'read', lambda rows: {})
    return observed


def empty_pp():
    """A complete PrizePicks league-174 answer with no Dota projections (the live answer of 2026-12-03, ops dota_ud_1203/pp_dota_174.json)."""
    return {'data': [], 'links': {'self': 'partner-api.prizepicks.com/projections?league_id=174'}, 'meta': {'current_page': 1, 'total_pages': 1}}


# ------------------------------------------------------------------------------------------- (3) fresh empty vs failure

@pytest.mark.parametrize('ud', ['0', '1'])
def test_fresh_empty_snapshot_is_an_ok_empty_feed(monkeypatch, ud):
    observed = saved_board(monkeypatch, empty_pp(), age_min=5)
    monkeypatch.setenv('SCOUT_DOTA_UD', ud)
    st, body = build()
    assert st == 200 and body['records'] == []
    assert body['feeds']['prizepicks'] == {'state': 'ok', 'at': observed, 'error': None}


def test_fresh_empty_prizepicks_beside_underdog_rows(monkeypatch):
    saved_board(monkeypatch, empty_pp(), age_min=5)
    ud_loaded(shifted())
    st, body = build()
    assert st == 200 and {r['offer']['platform'] for r in body['records']} == {'underdog'}
    assert body['feeds']['prizepicks']['state'] == 'ok' and body['feeds']['prizepicks']['error'] is None
    assert not any(r.get('stale') for r in body['records'])


def test_fresh_empty_prizepicks_while_underdog_is_loading_is_still_a_board(monkeypatch):
    saved_board(monkeypatch, empty_pp(), age_min=5)
    st, body = build()                       # Underdog not read yet (its background read fails in tests)
    join_ud_threads()
    assert st == 200 and body['records'] == []
    assert body['feeds']['prizepicks']['state'] == 'ok'


@pytest.mark.parametrize('ud', ['0', '1'])
def test_stale_empty_snapshot_stays_stale(monkeypatch, ud):
    observed = saved_board(monkeypatch, empty_pp(), age_min=45)
    monkeypatch.setenv('SCOUT_DOTA_UD', ud)
    st, body = build()
    assert st == 200 and body['records'] == []
    assert body['feeds']['prizepicks'] == {'state': 'stale', 'at': observed, 'error': None}


def test_expired_empty_snapshot_is_failed_never_empty(monkeypatch):
    saved_board(monkeypatch, empty_pp(), age_min=prizepicks.STALE_MIN + 1)
    monkeypatch.setenv('SCOUT_DOTA_UD', '0')
    with pytest.raises(ValueError):
        d._build()                           # PrizePicks only: no board at all (the page says the refresh did not complete)
    monkeypatch.delenv('SCOUT_DOTA_UD')
    ud_loaded(shifted())
    st, body = build()
    assert st == 200 and body['feeds']['prizepicks'] == {'state': 'failed', 'at': None, 'error': du.FAILED}


def test_failed_read_is_failed_never_empty(monkeypatch):
    pp_down(monkeypatch)
    monkeypatch.setenv('SCOUT_DOTA_UD', '0')
    with pytest.raises(OSError):
        d._build()
    monkeypatch.delenv('SCOUT_DOTA_UD')
    ud_loaded(shifted())
    _, body = build()
    assert body['feeds']['prizepicks'] == {'state': 'failed', 'at': None, 'error': du.FAILED}


@pytest.mark.parametrize('doc', [
    {'data': [], 'links': {'next': 'partner-api.prizepicks.com/projections?page=2'}},       # a next page: not the whole board
    {'data': None},                                                                            # no list at all
    {'links': {}},
], ids=['next-page', 'data-null', 'no-data'])
def test_incomplete_snapshot_is_failed_never_empty(monkeypatch, doc):
    saved_board(monkeypatch, doc, age_min=5)
    monkeypatch.setenv('SCOUT_DOTA_UD', '0')
    with pytest.raises(ValueError):
        d._build()
    monkeypatch.delenv('SCOUT_DOTA_UD')
    ud_loaded(shifted())
    _, body = build()
    assert body['feeds']['prizepicks'] == {'state': 'failed', 'at': None, 'error': du.FAILED}
    assert {r['offer']['platform'] for r in body['records']} == {'underdog'}


def test_full_page_snapshot_is_incomplete(monkeypatch):
    doc = feed()
    doc['data'] = doc['data'] * prizepicks.DIRECT_PER_PAGE
    saved_board(monkeypatch, doc, age_min=5)
    monkeypatch.setenv('SCOUT_DOTA_UD', '0')
    with pytest.raises(ValueError):
        d._build()


# ---------------------------------------------------------------------------------------------- (2) fantasy-point rows

UNAVAILABLE = 'History unavailable for this scoring format'


def ud_two_stats():
    body = one_line(name='MidOne')
    body['over_under_lines'].append(copy.deepcopy(body['over_under_lines'][0]))
    body['over_under_lines'][1].update(id='L2', stat_value='70.5')
    body['over_under_lines'][1]['over_under']['appearance_stat'].update(stat='fantasy_points_on_games_1_2',
                                                                        display_stat='Fantasy Points in Games 1+2')
    return body


@pytest.mark.parametrize('card_data', ['0', None])
def test_fantasy_card_says_history_is_unavailable_for_its_scoring_format(monkeypatch, card_data):
    """SCOUT_DOTA_CARD_DATA=0: the Underdog fantasy card says HISTORY_UNAVAILABLE (Codex decision 2, the card before
    dota-cards-1203). On (default): Underdog's scoring is owner-confirmed (dota_history.UD_FANTASY), so no such sentence; these rows
    carry no last hits, so no series counts (never a guessed or 0 value)."""
    if card_data is None:
        monkeypatch.delenv('SCOUT_DOTA_CARD_DATA', raising=False)
    else:
        monkeypatch.setenv('SCOUT_DOTA_CARD_DATA', card_data)
    at = datetime.now(timezone.utc) - timedelta(days=2)
    rows = [(11, 1, at, 5, 2, 9, 'Hero', 500, 600, 1, 1, 'Team', 'Opponent'),
            (11, 2, at, 8, 3, 7, 'Hero', 500, 600, 1, 1, 'Team', 'Opponent')]
    saved_board(monkeypatch, feed(), age_min=5)
    monkeypatch.setattr(dota_history, 'read', lambda recs: {'midone': {'id': 10, 'role': 2, 'rows': rows}})
    ud_loaded(ud_two_stats())
    build()
    join_ud_threads()
    _, b = build()
    ud = {r['market']['stat']: r for r in b['records'] if r['offer']['platform'] == 'underdog'}
    st, doc = d.line_doc(None, 'dota', 'underdog', ud['MAPS 1-2 Fantasy Points']['offer']['offer_id'])
    assert st == 200
    if card_data == '0':
        assert doc['history'] == {'series': [], 'tally': None, 'avg': None, 'unavailable': UNAVAILABLE}   # never a guessed or 0 value
        assert all(ud['MAPS 1-2 Fantasy Points']['history'][k] is None for k in ('l5', 'l10', 'l20', 'avg'))
    else:
        assert doc['history'] == {'series': [], 'tally': {'n': 0, 'over': 0, 'under': 0, 'push': 0}, 'avg': None}
        assert ud['MAPS 1-2 Fantasy Points']['history']['avg'] is None
    # a kills row keeps its history and gets no such note (its card is unchanged)
    st, doc = d.line_doc(None, 'dota', 'underdog', ud['MAPS 1-2 Kills']['offer']['offer_id'])
    assert set(doc['history']) == {'series', 'tally', 'avg'} and [g['value'] for g in doc['history']['series']] == [13]


def test_prizepicks_fantasy_row_gets_the_same_note_and_kills_rows_do_not(monkeypatch):
    doc = feed()
    doc['data'].append(copy.deepcopy(doc['data'][0]))
    doc['data'][1]['id'] = '43'
    doc['data'][1]['attributes']['stat_display_name'] = 'MAPS 1-2 Fantasy Score'
    saved_board(monkeypatch, doc, age_min=5)
    monkeypatch.setenv('SCOUT_DOTA_UD', '0')
    _, b = build()
    by = {r['market']['stat']: r for r in b['records']}
    assert set(by) == {'MAPS 1-2 Kills', 'MAPS 1-2 Fantasy Score'}
    assert d.line_doc(None, 'dota', 'prizepicks', by['MAPS 1-2 Fantasy Score']['offer']['offer_id'])[1]['history']['unavailable'] == UNAVAILABLE
    assert 'unavailable' not in d.line_doc(None, 'dota', 'prizepicks', by['MAPS 1-2 Kills']['offer']['offer_id'])[1]['history']


def test_kills_row_without_a_matched_player_keeps_todays_history_shape(monkeypatch):
    saved_board(monkeypatch, feed(), age_min=5)
    monkeypatch.setenv('SCOUT_DOTA_UD', '0')
    _, b = build()
    assert d.line_doc(None, 'dota', 'prizepicks', b['records'][0]['offer']['offer_id'])[1]['history'] == {'series': [], 'tally': None, 'avg': None}


# ------------------------------------------------------------------------------------------- (1) adjusted Underdog lines

def test_default_board_parse_is_unchanged_for_adjusted_lines():
    now = time.time()
    for body in (one_line(mult='1.25'), one_line(line_type='discounted'), one_line((('higher', 'active'), ('lower', 'active')), mult='0.85')):
        assert du.parse(body, now) == []
        assert du.parse(body, now, adjusted=[]) == []          # the regular list never takes an adjusted line


def test_adjusted_lines_are_kept_apart_with_the_exact_side_multiplier():
    now = time.time()
    body = one_line((('higher', 'active'), ('lower', 'active')))
    opts = body['over_under_lines'][0]['options']
    opts[0]['payout_multiplier'] = '1.03'
    opts[1]['payout_multiplier'] = '0.88'
    kept = []
    assert du.parse(body, now, adjusted=kept) == []
    assert len(kept) == 1
    row = kept[0]
    assert row['sides'] == {'over': {'multiplier': 1.03}, 'under': {'multiplier': 0.88}}
    assert row['line_type'] == 'balanced' and row['line_id'] == 'L1' and row['line'] == 15.5
    assert (row['stat'], row['period'], row['player'], row['team'], row['opponent']) == ('MAPS 1-2 Kills', 'Maps 1-2', 'MidOne', 'Team', 'Opponent')
    assert not any('payout' in k or 'entry' in k for k in row)           # a per-pick multiplier, never an entry payout
    # a non-balanced line type paying 1.0x is not the standard line either; a side with no multiplier stays None (never 1.0)
    body = one_line((('higher', 'active'), ('lower', 'active')), line_type='discounted')
    body['over_under_lines'][0]['options'][1]['payout_multiplier'] = None
    kept = []
    assert du.parse(body, now, adjusted=kept) == []
    assert kept[0]['line_type'] == 'discounted' and kept[0]['sides'] == {'over': {'multiplier': 1.0}, 'under': {'multiplier': None}}


def test_adjusted_list_applies_the_same_filters():
    now = time.time()
    past = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    for body in (one_line(mult='1.25', status='suspended'), one_line(mult='1.25', start=past),
                 one_line(mult='1.25', stat=('assists_on_maps_1_2', 'Assists on Maps 1+2')),
                 one_line((('higher', 'suspended'),), mult='1.25')):
        kept = []
        assert du.parse(body, now, adjusted=kept) == [] and kept == []


def test_regular_lines_never_enter_the_adjusted_list():
    kept = []
    rows = du.parse(sample(), SAMPLE_AT.timestamp(), adjusted=kept)
    assert len(rows) == 212 and kept == []
    assert rows == du.parse(sample(), SAMPLE_AT.timestamp())


def test_adjusted_lines_never_reach_the_board_index_or_card(monkeypatch):
    saved_board(monkeypatch, feed(), age_min=5)
    body = shifted()
    ln = body['over_under_lines']
    ln[0]['options'][0]['payout_multiplier'] = '1.15'
    ln[1]['line_type'] = 'discounted'
    adjusted_ids = {ln[0]['id'], ln[1]['id']}
    ud_loaded(body)
    _, b = build()
    ud = [r for r in b['records'] if r['offer']['platform'] == 'underdog']
    assert len(ud) == 210
    kept = []
    du.parse(body, time.time(), adjusted=kept)
    assert {r['line_id'] for r in kept} == adjusted_ids
    regular_ids = {r['line_id'] for r in du.parse(body, time.time())}
    assert not regular_ids & adjusted_ids
    # the board index holds exactly the regular rows; a card for an adjusted line's contract id does not exist
    adj_recs = d.ud_normalize(kept, du.stamp(time.time()))
    for rec in adj_recs:
        assert ('underdog', rec['offer']['offer_id']) not in d._SNAP['index']
        assert d.line_doc(None, 'dota', 'underdog', rec['offer']['offer_id'])[0] == 404
    assert all(x['market']['line_type'] == 'standard' for x in ud)
