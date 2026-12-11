"""S1 new-sport settlement (sports/new_sports/settle.py): outcomes, proofs, scopes, corrections, append-only receipts."""
import json
import sqlite3
from pathlib import Path

import pytest

from sports.new_sports import history, settle, store

FIX = Path(__file__).parent / 'fixtures' / 'new_sports_1210'
AT = '2026-12-11T03:20:00+00:00'


def fixture_rows(sport):
    if sport == 'valorant':
        return history.vlr_match((FIX / 'valorant.html').read_text(encoding='utf-8'), '798094', AT)
    if sport == 'cod':
        body = json.loads((FIX / 'cod.json').read_text(encoding='utf-8'))
        return history.cod_match('<script id="__NEXT_DATA__">' + json.dumps({'props': {'pageProps': body}}) + '</script>', AT)
    body = json.loads((FIX / (sport + '.json')).read_text(encoding='utf-8'))
    if sport == 'mlb':
        return history.mlb_box(body, '849844', '2026-10-02T00:00:00Z', AT, completed=True)
    if sport == 'nhl':
        return history.nhl_box(body, AT)
    return history.espn_box(body, sport, AT)


def offer(sport, stat, line, start, scope='full_game', platform='prizepicks', sides=('over', 'under')):
    return {'sport': sport, 'platform': platform, 'offer_id': 'o1', 'event_id': f'{sport}:book:g1',
            'player_id': f'{sport}:book:p1', 'stat': stat, 'scope': scope, 'line': line, 'start': start,
            'sides': {s: {} for s in sides}, 'observed_at': '2026-01-01T00:00:00+00:00'}


def bound(sport, event_id, player_id, start, checked=None):
    """A resolve()-shaped proof bound to offer(sport, ...): provider ids, source start, pregame check time."""
    from datetime import timedelta
    checked = checked or (settle.instant(start) - timedelta(hours=1)).isoformat()
    return {'resolved': True, 'sport': sport, 'event_id': event_id, 'player_id': player_id, 'source_start': start,
            'checked_at': checked, 'proof': {'provider_event_id': f'{sport}:book:g1', 'provider_player_id': f'{sport}:book:p1',
                                             'event_observed_at': checked, 'player_observed_at': checked}}


def proof(row):
    return bound(row['sport'], row['event_id'], row['player_id'], row['start'])


def basketball_row(sport='wnba', **stats):
    base = {'min': 30, 'pts': 20, 'reb': 7, 'ast': 5, 'fg3m': 2, 'stl': 1, 'blk': 1, 'tov': 2}
    base.update(stats)
    return {'sport': sport, 'source': 'espn', 'event_id': f'{sport}:espn:e1', 'player_id': f'{sport}:espn:p1',
            'name': 'A', 'team': 'AAA', 'opponent': 'BBB', 'start': '2026-07-01T23:00:00+00:00',
            'observed_at': '2026-07-02T03:00:00+00:00', 'known_at': '2026-07-02T03:00:00+00:00', 'scope': 'full_game',
            'stats': {k: v for k, v in base.items() if v is not None}, 'context': {'completed': True}}


SETTLED = '2026-07-03T00:00:00+00:00'


def run(o, row, side='over', rows=None, **kw):
    return settle.settle(o, proof(row), side, [row] if rows is None else rows, settled_at=kw.pop('at', SETTLED), **kw)


def test_win_loss_push_on_points():
    r = basketball_row()
    o = offer('wnba', 'points', 19.5, r['start'])
    assert run(o, r)['status'] == 'win' and run(o, r, 'under')['status'] == 'loss'
    out = run(o, r)
    assert out['value'] == 20 and out['outcome'] == 'over' and out['revisions'][0]['known_at'] == r['known_at']
    assert [x['rule'] for x in out['rules_applied']] == ['played', 'overtime_in_box_total']
    assert out['rules_applied'][1]['basis'] == 'search_summary'          # never presented as a page read
    push = run(offer('wnba', 'points', 20, r['start']), r)
    assert push['status'] == 'push' and push['rule'] == 'tie_on_line' and push['rule_basis'] == 'official'
    assert run(offer('wnba', 'points', 20.5, r['start']), r)['status'] == 'loss'


def test_component_sums_and_missing_component_is_not_zero():
    r = basketball_row()
    assert run(offer('wnba', 'pra', 31.5, r['start']), r)['value'] == 32
    assert run(offer('wnba', 'stocks', 1.5, r['start']), r)['status'] == 'win'
    hole = basketball_row(ast=None)
    out = run(offer('wnba', 'pra', 31.5, hole['start']), hole)
    assert out['status'] == 'pending' and out['reason'] == 'stat_not_recorded' and out['value'] is None


def test_mlb_hits_runs_rbi_component_sum_from_real_box():
    rows = fixture_rows('mlb')
    hitter = next(r for r in rows if (r['stats'].get('plate_appearances') or 0) > 0)
    o = offer('mlb', 'hits_runs_rbi', 0.5, hitter['start'])
    out = settle.settle(o, proof(hitter), 'over', rows, settled_at='2026-12-11T04:00:00+00:00')
    expect = hitter['stats']['hits'] + hitter['stats']['runs'] + hitter['stats']['rbi']
    assert out['value'] == expect and out['status'] in ('win', 'loss')
    pitcher = next(r for r in rows if 'batters_faced' in r['stats'])
    held = settle.settle(offer('mlb', 'pitcher_strikeouts', 4.5, pitcher['start']), proof(pitcher), 'over', rows,
                         settled_at='2026-12-11T04:00:00+00:00')
    assert held['status'] == 'pending' and held['reason'] == 'rule_unverified' and held['rule'] == 'pitcher_or_goalie_start_rule'


def test_missing_box_row_is_pending_not_dnp():
    r = basketball_row()
    other = {**r, 'player_id': 'wnba:espn:p2'}
    out = run(offer('wnba', 'points', 9.5, r['start']), r, rows=[other])
    assert out['status'] == 'pending' and out['reason'] == 'no_final_row'
    assert run(offer('wnba', 'points', 9.5, r['start']), r, rows=[])['reason'] == 'no_final_for_event'


def test_void_only_with_proven_dnp():
    r = basketball_row()
    dnp = {'status': 'did_not_play', 'source': 'espn', 'ref': 'didNotPlay', 'observed_at': '2026-07-02T03:00:00+00:00'}
    other = {**r, 'player_id': 'wnba:espn:p2'}
    out = run(offer('wnba', 'points', 9.5, r['start']), r, rows=[other], participation=dnp)
    assert out['status'] == 'void' and out['rule'] == 'did_not_play_proven' and out['rule_basis'] == 'official'
    ud = run(offer('wnba', 'points', 9.5, r['start'], platform='underdog'), r, rows=[other], participation=dnp)
    assert ud['status'] == 'void'
    # A proof contradicted by a box row, a proof before tip-off or one learned after settle time: never a void.
    assert run(offer('wnba', 'points', 9.5, r['start']), r, participation=dnp)['reason'] == 'participation_conflict'
    early = {**dnp, 'observed_at': '2026-07-01T20:00:00+00:00'}
    assert run(offer('wnba', 'points', 9.5, r['start']), r, rows=[other], participation=early)['status'] == 'pending'
    late = {**dnp, 'observed_at': '2026-07-09T00:00:00+00:00'}
    assert run(offer('wnba', 'points', 9.5, r['start']), r, rows=[other], participation=late)['status'] == 'pending'


def test_identity_side_and_timing_guards():
    r = basketball_row()
    o = offer('wnba', 'points', 19.5, r['start'])
    assert settle.settle(o, None, 'over', [r], settled_at=SETTLED)['reason'] == 'identity_unresolved'
    assert settle.settle(o, {'resolved': False}, 'over', [r], settled_at=SETTLED)['reason'] == 'identity_unresolved'
    assert settle.settle(o, {**proof(r), 'player_id': 'nba:espn:p1'}, 'over', [r], settled_at=SETTLED)['reason'] == 'identity_mismatch'
    one = offer('wnba', 'points', 19.5, r['start'], sides=('over',))
    assert run(one, r, 'under')['reason'] == 'side_not_offered'
    assert run(o, r, at='2026-07-01T22:00:00+00:00')['reason'] == 'event_not_started'
    moved = {**r, 'start': '2026-07-02T23:00:00+00:00'}
    out = settle.settle(o, proof(r), 'over', [moved], settled_at='2026-07-04T00:00:00+00:00')
    assert out['reason'] == 'rule_unverified' and out['rule'] == 'start_changed'


def test_timezone_instants_compare_as_instants():
    r = basketball_row()
    r_local = {**r, 'start': '2026-07-01T18:00:00-05:00', 'known_at': '2026-07-01T22:00:00-05:00'}
    o = offer('wnba', 'points', 19.5, '2026-07-01T23:00:00Z')
    assert settle.settle(o, proof(r), 'over', [r_local], settled_at='2026-07-02T00:00:00-03:00')['status'] == 'win'
    # 21:00-03:00 is 00:00Z on 07-02: before the row became known (03:00Z) -> not visible yet.
    out = settle.settle(o, proof(r), 'over', [r], settled_at='2026-07-01T21:00:00-03:00')
    assert out['status'] == 'pending' and out['reason'] == 'no_final_for_event'
    with pytest.raises(ValueError):
        settle.settle(o, proof(r), 'over', [r], settled_at='2026-07-03T00:00:00')


def test_hockey_zero_toi_never_reaches_settle_and_goalie_rule_is_unverified():
    rows = fixture_rows('nhl')
    skater = next(r for r in rows if r['context']['role'] == 'skater')
    out = settle.settle(offer('nhl', 'shots_on_goal', 1.5, skater['start']), proof(skater), 'over', rows,
                        settled_at='2026-12-11T03:20:00+00:00')
    assert out['status'] in ('win', 'loss', 'push') and out['value'] == skater['stats']['shots_on_goal']
    ud = settle.settle(offer('nhl', 'shots_on_goal', 1.5, skater['start'], platform='underdog'), proof(skater), 'over', rows,
                       settled_at='2026-12-11T03:20:00+00:00')
    assert ud['status'] == out['status'] and ud['value'] == out['value']        # UD 'Shots' = shots on goal (official)
    goalie = next(r for r in rows if r['context']['role'] == 'goalie')
    g = settle.settle(offer('nhl', 'saves', 20.5, goalie['start']), proof(goalie), 'over', rows,
                      settled_at='2026-12-11T03:20:00+00:00')
    assert g['reason'] == 'rule_unverified'


# ---------------------------------------------------------------- esports map scopes

def vrows():
    return fixture_rows('valorant')


def test_valorant_maps_scope_sums_only_the_scoped_maps():
    rows = vrows()
    maps = sorted({r['scope'] for r in rows})
    pid = 'valorant:vlr:55845'
    mine = {r['scope']: r for r in rows if r['player_id'] == pid}
    first = mine['map1']
    o = offer('valorant', 'kills', 10.5, first['start'], scope='map1')
    out = settle.settle(o, proof(first), 'over', rows, settled_at='2026-12-11T04:00:00+00:00')
    if len(maps) > 1:          # a later map exists: PrizePicks has no documented rule for maps beyond the scope
        assert out['reason'] == 'rule_unverified' and out['rule'] == 'maps_beyond_scope_played'
    ud = settle.settle({**o, 'platform': 'underdog'}, proof(first), 'over', rows, settled_at='2026-12-11T04:00:00+00:00')
    if first['stats']['rounds'] <= 24:
        assert ud['value'] == first['stats']['kills'] and ud['status'] in ('win', 'loss')
    if 'map2' in mine:
        two = settle.settle({**o, 'platform': 'underdog', 'scope': 'maps1_2'}, proof(first), 'over', rows,
                            settled_at='2026-12-11T04:00:00+00:00')
        if all(mine[m]['stats']['rounds'] <= 24 for m in ('map1', 'map2')):
            assert two['value'] == mine['map1']['stats']['kills'] + mine['map2']['stats']['kills']
            assert {x['scope'] for x in two['revisions']} == {'map1', 'map2'}


def synthetic_map(pid, team, pos, kills=10, rounds=20, event='valorant:vlr:9'):
    return {'sport': 'valorant', 'source': 'vlr', 'event_id': event, 'player_id': pid, 'name': pid, 'team': team,
            'opponent': 'B' if team == 'A' else 'A', 'start': '2026-11-01T10:00:00+00:00',
            'observed_at': '2026-11-01T15:00:00+00:00', 'known_at': '2026-11-01T15:00:00+00:00', 'scope': f'map{pos}',
            'stats': {'kills': kills, 'deaths': 10, 'assists': 3, 'rounds': rounds},
            'context': {'map_position': pos, 'completed': True}}


def series(maps=(1, 2), missing=(), overtime=()):
    out = []
    for pos in maps:
        for team in 'AB':
            for i in range(5):
                pid = f'valorant:vlr:{team}{i}'
                if pid == 'valorant:vlr:A0' and pos in missing:
                    continue
                out.append(synthetic_map(pid, team, pos, rounds=26 if pos in overtime else 20))
    return out


V_AT = '2026-11-02T00:00:00+00:00'
V_ID = bound('valorant', 'valorant:vlr:9', 'valorant:vlr:A0', '2026-11-01T10:00:00+00:00')


def vo(platform='underdog', scope='maps1_2', line=19.5):
    return offer('valorant', 'kills', line, '2026-11-01T10:00:00+00:00', scope=scope, platform=platform,
                 sides=('over',) if platform == 'underdog' else ('over', 'under'))


def test_maps1_2_grade_push_and_maps_beyond_scope():
    out = settle.settle(vo(), V_ID, 'over', series(), settled_at=V_AT)
    assert out['status'] == 'win' and out['value'] == 20
    assert settle.settle(vo(line=20), V_ID, 'over', series(), settled_at=V_AT)['status'] == 'push'
    three = series(maps=(1, 2, 3))
    assert settle.settle(vo(), V_ID, 'over', three, settled_at=V_AT)['status'] == 'win'          # UD: official
    pp = settle.settle(vo('prizepicks'), V_ID, 'over', three, settled_at=V_AT)
    assert pp['reason'] == 'rule_unverified' and pp['rule'] == 'maps_beyond_scope_played'
    assert settle.settle(vo('prizepicks'), V_ID, 'over', series(), settled_at=V_AT)['status'] == 'win'


def test_map_not_proven_unplayed_stays_pending():
    out = settle.settle(vo(), V_ID, 'over', series(maps=(1,)), settled_at=V_AT)
    assert out['status'] == 'pending' and out['reason'] == 'scoped_map_absent_unproven'


def test_map_not_played_void_only_with_source_proof():
    proof_ = {'status': 'map_not_played', 'positions': [2], 'source': 'vlr', 'ref': 'forfeit',
              'observed_at': '2026-11-01T15:00:00+00:00'}
    ud = settle.settle(vo(), V_ID, 'over', series(maps=(1,)), settled_at=V_AT, participation=proof_)
    assert ud['status'] == 'void' and ud['rule'] == 'scoped_map_not_played' and ud['rule_basis'] == 'derived_official'
    pp = settle.settle(vo('prizepicks'), V_ID, 'over', series(maps=(1,)), settled_at=V_AT, participation=proof_)
    assert pp['status'] == 'pending' and pp['reason'] == 'rule_unverified' and pp['rule'] == 'scoped_map_not_played'
    # The proof is contradicted by map-2 rows, or names a map outside the scope: never a void.
    assert settle.settle(vo(), V_ID, 'over', series(), settled_at=V_AT, participation=proof_)['reason'] == 'participation_conflict'
    bad = {**proof_, 'positions': [3]}
    assert settle.settle(vo(), V_ID, 'over', series(maps=(1,)), settled_at=V_AT, participation=bad)['reason'] == \
        'invalid_participation_proof'


def test_player_missing_from_a_played_map_is_held_not_voided():
    # A stand-in played map 2 for A0: the source lists a full team of five without the player. Underdog's official rule
    # would void it; held until that inference is approved (coordinator: void only on explicit source proof).
    rows = series(missing=(2,)) + [synthetic_map('valorant:vlr:A5', 'A', 2)]
    for platform in ('underdog', 'prizepicks'):
        out = settle.settle(vo(platform), V_ID, 'over', rows, settled_at=V_AT)
        assert out['status'] == 'pending' and out['reason'] == 'player_absent_from_played_map'
        assert out['rule'] == 'player_missed_a_scoped_map'
    assert settle.RULES['underdog']['player_missed_a_scoped_map']['outcome'] == 'void'
    # Without the stand-in only four teammates are listed: the player's row may just be missing.
    assert settle.settle(vo(), V_ID, 'over', series(missing=(2,)), settled_at=V_AT)['reason'] == 'no_final_row'


def test_valorant_overtime_rule_unverified():
    out = settle.settle(vo(), V_ID, 'over', series(overtime=(2,)), settled_at=V_AT)
    assert out['reason'] == 'rule_unverified' and out['rule'] == 'valorant_overtime'


def test_headshots_offered_but_never_collected():
    out = settle.settle({**vo('prizepicks'), 'stat': 'headshots'}, V_ID, 'over', series(), settled_at=V_AT)
    assert out['reason'] == 'stat_not_in_history'


def test_cod_map_scope_from_real_fixture():
    rows = fixture_rows('cod')
    first = next(r for r in rows if r['scope'] == 'map1')
    o = offer('cod', 'kills', 0.5, first['start'], scope='map1', platform='underdog', sides=('over',))
    out = settle.settle(o, proof(first), 'over', rows, settled_at='2026-12-11T04:00:00+00:00')
    assert out['status'] == 'win' and out['value'] == first['stats']['kills']


# ---------------------------------------------------------------- history.db as-of reads and receipts

def test_corrected_final_appends_a_receipt_that_references_the_previous(tmp_path):
    db = tmp_path / 'wnba' / 'history.db'
    r = basketball_row()
    store.append(db, [r])
    o = offer('wnba', 'points', 20.5, r['start'])
    ident = proof(r)
    receipts = tmp_path / 'receipts.db'
    first = settle.settle_from_history(tmp_path, o, ident, 'over', settled_at='2026-07-02T04:00:00+00:00')
    assert first['status'] == 'loss' and first['revisions'][0]['revision']
    assert settle.record(receipts, first) == 'inserted'
    assert settle.record(receipts, settle.settle_from_history(tmp_path, o, ident, 'over',
                                                              settled_at='2026-07-02T05:00:00+00:00')) == 'unchanged'
    corrected = {**r, 'stats': {**r['stats'], 'pts': 22}, 'observed_at': '2026-07-02T09:00:00+00:00',
                 'known_at': '2026-07-02T09:00:00+00:00'}
    store.append(db, [corrected])
    # A settle as of before the correction still sees the original final.
    assert settle.settle_from_history(tmp_path, o, ident, 'over', settled_at='2026-07-02T08:00:00+00:00')['value'] == 20
    second = settle.settle_from_history(tmp_path, o, ident, 'over', settled_at='2026-07-02T10:00:00+00:00')
    assert second['status'] == 'win' and second['value'] == 22
    assert second['revisions'][0]['revision'] != first['revisions'][0]['revision']
    assert settle.record(receipts, second) == 'correction'
    chain = settle.history_of(receipts, second)
    assert [c['status'] for c in chain] == ['loss', 'win'] and chain[1]['supersedes'] == chain[0]['id']
    # A later pending read never replaces a decided receipt; receipts cannot be edited or deleted.
    assert settle.record(receipts, {**second, 'status': 'pending', 'reason': 'no_final_row',
                                    'settled_at': '2026-07-03T00:00:00+00:00'}) == 'kept'
    with sqlite3.connect(receipts) as con:
        with pytest.raises(sqlite3.DatabaseError):
            con.execute("UPDATE receipts SET status='void'")
        with pytest.raises(sqlite3.DatabaseError):
            con.execute('DELETE FROM receipts')
    with pytest.raises(ValueError):
        settle.record(receipts, {**second, 'value': 99, 'settled_at': '2026-07-01T00:00:00+00:00'})


def test_event_rows_respects_import_availability(tmp_path):
    db = tmp_path / 'wnba' / 'history.db'
    r = basketball_row()
    store.append(db, [r])
    with sqlite3.connect(db) as con:
        rev = con.execute('SELECT revision FROM observations').fetchone()[0]
        con.execute('CREATE TABLE import_availability (revision TEXT PRIMARY KEY, imported_at TEXT NOT NULL, sha256 TEXT NOT NULL)')
        con.execute('INSERT INTO import_availability VALUES (?,?,?)', (rev, '2026-07-05T00:00:00+00:00', 'x'))
    assert settle.event_rows(db, 'wnba', r['event_id'], '2026-07-04T00:00:00+00:00') == []
    got = settle.event_rows(db, 'wnba', r['event_id'], '2026-07-06T00:00:00+00:00')
    assert len(got) == 1 and got[0]['known_at'] == '2026-07-05T00:00:00+00:00'
    # Same semantics as store.history's as-of read for the player.
    assert [x['known_at'] for x in store.history(db, 'wnba', r['player_id'], as_of='2026-07-06T00:00:00+00:00')] == \
           [got[0]['known_at']]


# ---------------------------------------------------------------- Codex S1-S3 review blockers (each fails on 1cce5859)

def test_blocker2_settlement_proof_is_bound_to_the_exact_offer():
    r = basketball_row()
    o = offer('wnba', 'points', 19.5, r['start'])
    assert run(o, r)['status'] == 'win'
    good = proof(r)
    bad = {
        'other sport': {**good, 'sport': 'mlb'},
        'no sport': {k: v for k, v in good.items() if k != 'sport'},
        'other provider event': {**good, 'proof': {**good['proof'], 'provider_event_id': 'wnba:book:zz'}},
        'other provider player': {**good, 'proof': {**good['proof'], 'provider_player_id': 'wnba:book:zz'}},
        'no proof block': {k: v for k, v in good.items() if k != 'proof'},
        'checked after start': {**good, 'checked_at': '2026-07-01T23:30:00+00:00'},
        'no checked_at': {k: v for k, v in good.items() if k != 'checked_at'},
    }
    for name, ident in bad.items():
        out = settle.settle(o, ident, 'over', [r], settled_at=SETTLED)
        assert out['status'] == 'pending' and out['reason'] == 'identity_mismatch' and out['identity_detail'], name


def test_blocker3_settlement_proof_with_moved_source_start_is_refused():
    r = basketball_row()
    o = offer('wnba', 'points', 19.5, r['start'])
    moved = bound('wnba', r['event_id'], r['player_id'], '2026-07-03T23:00:00+00:00', checked='2026-07-01T20:00:00+00:00')
    out = settle.settle(o, moved, 'over', [r], settled_at=SETTLED)
    assert out['status'] == 'pending' and out['reason'] == 'identity_mismatch'


def test_blocker10_underdog_nhl_shots_settle_with_the_official_rule_recorded():
    rows = fixture_rows('nhl')
    skater = next(r for r in rows if r['context']['role'] == 'skater')
    ud = settle.settle(offer('nhl', 'shots_on_goal', 1.5, skater['start'], platform='underdog'), proof(skater), 'over', rows,
                       settled_at='2026-12-11T03:20:00+00:00')
    assert ud['status'] in ('win', 'loss', 'push') and ud['value'] == skater['stats']['shots_on_goal']
    rule = next(x for x in ud['rules_applied'] if x['rule'] == 'nhl_shots_definition')
    assert rule['basis'] == 'official' and 'underdog-nhl-rules.txt' in rule['ref']
    # The same page's starter / time-on-ice / overtime clauses are still not adopted.
    for name in ('pitcher_or_goalie_start_rule', 'zero_exposure_appearance'):
        assert settle.RULES['underdog'][name]['outcome'] is None
    assert settle.RULES['underdog']['overtime_in_box_total']['basis'] == 'search_summary'


# ---------------------------------------------------------------- Codex re-review of 2d274f66 (each fails on 2d274f66)

def dnp_row(sport='wnba', **ctx):
    r = basketball_row(sport)
    return {**r, 'stats': {}, '_revision': 'rev-dnp', '_observed': r['observed_at'],
            'context': {'completed': True, 'did_not_play': True, 'participation': 'did_not_play',
                        'participation_source': 'boxscore.players.statistics.athletes.didNotPlay', **ctx}}


def test_leadF_explicit_espn_dnp_row_is_bound_void_proof():
    for sport in ('wnba', 'cbb'):
        d = dnp_row(sport)
        for platform in ('prizepicks', 'underdog'):
            out = run(offer(sport, 'points', 9.5, d['start'], platform=platform), d)
            assert out['status'] == 'void' and out['rule'] == 'did_not_play_proven' and out['rule_basis'] == 'official'
            proof = out['participation']
            assert proof['revision'] == 'rev-dnp' and proof['source'] == 'espn' and proof['event_id'] == d['event_id']
            assert proof['player_id'] == d['player_id'] and proof['observed_at'] == d['observed_at']
    d = dnp_row()
    # The explicit proof passed alongside the source DNP row is consistent, not a conflict.
    passed = {'status': 'did_not_play', 'source': 'espn', 'ref': 'x', 'observed_at': d['observed_at']}
    assert run(offer('wnba', 'points', 9.5, d['start']), d, participation=passed)['status'] == 'void'
    # Not the contract (stats present, other source, partial marks) -> never a void; an absent player -> no_final_row.
    assert run(offer('wnba', 'points', 9.5, d['start']), {**d, 'stats': {'min': 3, 'pts': 2}})['reason'] == 'participation_conflict'
    assert run(offer('wnba', 'points', 9.5, d['start']), {**d, 'source': 'other'})['status'] == 'pending'
    other = {**basketball_row(), 'player_id': 'wnba:espn:p9'}
    assert run(offer('wnba', 'points', 9.5, d['start']), d, rows=[other])['reason'] == 'no_final_row'
    # A DNP row of another event is not proof for this one.
    assert run(offer('wnba', 'points', 9.5, d['start']), d, rows=[{**d, 'event_id': 'wnba:espn:e2'}])['status'] == 'pending'


def nhl_rows():
    rows = fixture_rows('nhl')
    return rows, next(r for r in rows if r['context']['role'] == 'skater'), next(r for r in rows if r['context']['role'] == 'goalie')


def test_leadG_underdog_nhl_goalie_start_and_ice_time_clauses():
    rows, skater, goalie = nhl_rows()
    at = '2026-12-11T03:20:00+00:00'
    ud = lambda stat, row, rs: settle.settle(offer('nhl', stat, 20.5, row['start'], platform='underdog'), proof(row), 'over',
                                             rs, settled_at=at)
    started = {**goalie, 'context': {**goalie['context'], 'goalie_started': True, 'goalie_started_source': 'NHL goalie/summary.gamesStarted'}}
    benched = {**goalie, 'context': {**goalie['context'], 'goalie_started': False}}
    out = ud('saves', started, [started])
    assert out['status'] in ('win', 'loss', 'push') and {'nhl_goalie_started', 'nhl_ice_time'} <= {x['rule'] for x in out['rules_applied']}
    void = ud('saves', benched, [benched])
    assert void['status'] == 'void' and void['rule'] == 'nhl_goalie_not_started' and 'underdog-nhl-rules.txt' in void['rule_ref']
    unknown = ud('saves', goalie, [goalie])
    assert unknown['status'] == 'pending' and unknown['reason'] == 'starter_unknown'
    no_ice = {**skater, 'stats': {**skater['stats'], 'minutes': 0.0}}
    assert ud('shots_on_goal', no_ice, [no_ice])['rule'] == 'nhl_no_ice_time'
    assert ud('shots_on_goal', no_ice, [no_ice])['status'] == 'void'
    one_second = {**skater, 'stats': {**skater['stats'], 'minutes': 1 / 60}}
    assert ud('shots_on_goal', one_second, [one_second])['status'] in ('win', 'loss')
    # PrizePicks keeps the unverified rules: the same facts change nothing there.
    pp = settle.settle(offer('nhl', 'saves', 20.5, goalie['start']), proof(started), 'over', [started], settled_at=at)
    assert pp['reason'] == 'rule_unverified' and pp['rule'] == 'pitcher_or_goalie_start_rule'
    pp0 = settle.settle(offer('nhl', 'shots_on_goal', 1.5, skater['start']), proof(no_ice), 'over', [no_ice], settled_at=at)
    assert pp0['reason'] == 'rule_unverified' and pp0['rule'] == 'zero_exposure_appearance'


def test_leadH_mlb_pitcher_start_is_recorded_but_no_rule_is_applied():
    rows = fixture_rows('mlb')
    pitcher = next(r for r in rows if r['context'].get('pitcher_started') is not None)
    for platform in ('prizepicks', 'underdog'):
        out = settle.settle(offer('mlb', 'pitcher_strikeouts', 4.5, pitcher['start'], platform=platform), proof(pitcher),
                            'over', rows, settled_at='2026-12-11T04:00:00+00:00')
        assert out['status'] == 'pending' and out['reason'] == 'rule_unverified' and out['rule'] == 'pitcher_or_goalie_start_rule'
        assert out['participation_facts']['pitcher_started'] == pitcher['context']['pitcher_started']
        assert out['participation_facts']['pitcher_started_source'] == 'stats.pitching.gamesStarted'


def test_leadF_real_espn_dnp_rows_void_through_the_stored_history(tmp_path):
    """The ESPN DNP rows exactly as history.espn_box produces them, stored, then read back by settle_from_history."""
    for sport in ('wnba', 'cbb'):
        rows = fixture_rows(sport)
        store.append(tmp_path / sport / 'history.db', rows)
        dnp = [r for r in rows if r['context'].get('participation') == 'did_not_play']
        assert dnp
        for d in dnp:
            out = settle.settle_from_history(tmp_path, offer(sport, 'points', 0.5, d['start']), proof(d), 'over',
                                             settled_at='2026-12-12T00:00:00+00:00')
            assert out['status'] == 'void' and out['rule'] == 'did_not_play_proven', (sport, d['player_id'], out)
            assert out['participation']['revision'] and out['participation']['observed_at']
            assert out['participation']['event_id'] == d['event_id'] and out['participation']['player_id'] == d['player_id']
        # A player with a real stat line in the same stored game is graded, not voided.
        played = next(r for r in rows if r['stats'].get('min'))
        out = settle.settle_from_history(tmp_path, offer(sport, 'points', 0.5, played['start']), proof(played), 'over',
                                         settled_at='2026-12-12T00:00:00+00:00')
        assert out['status'] in ('win', 'loss')


def test_leadG_real_goalie_start_join_reaches_underdog_settlement(tmp_path):
    """history.nhl_goalie_starts enriches the stored box-score row; settle reads that revision."""
    body = json.loads((FIX / 'nhl.json').read_text(encoding='utf-8'))
    rows = history.nhl_box(body, AT)
    goalies = [r for r in rows if r['context']['role'] == 'goalie']
    later = '2026-12-11T04:20:00+00:00'
    summary = {'data': [{'gameId': body['id'], 'playerId': int(g['player_id'].split(':')[-1]),
                         'gamesStarted': 1 if n == 0 else 0} for n, g in enumerate(goalies)], 'total': len(goalies)}
    db = tmp_path / 'nhl' / 'history.db'
    store.append(db, rows)
    ud = lambda g, at: settle.settle_from_history(tmp_path, offer('nhl', 'saves', 20.5, g['start'], platform='underdog'),
                                                  proof(g), 'over', settled_at=at)
    assert ud(goalies[0], '2026-12-11T04:00:00+00:00')['reason'] == 'starter_unknown'      # before the start fact exists
    store.append(db, history.nhl_goalie_starts(rows, summary, later))
    assert ud(goalies[0], '2026-12-11T05:00:00+00:00')['status'] in ('win', 'loss', 'push')
    if len(goalies) > 1 and goalies[1]['stats'].get('minutes'):
        assert ud(goalies[1], '2026-12-11T05:00:00+00:00')['status'] == 'void'
