"""lu-1 for soccer / tennis (sports/expansion_line_usual.py + the research publish post-pass): closings per canonical player x stat
x scope x platform (standard lines only, insert-on-change, grade-time facts saved with each event), the usual line, definite
reasons pointing the way the line moved, the side store, the admin route, and the flag. Every name / number is a TEST FIXTURE."""
import functools
import json
import re
from pathlib import Path

import pytest

from sports import expansion_line_usual as X, expansion_research as research, expansion_board as boards
from sports import line_usual as lu
from sports.expansion_history import atomic_json
from sports.tests.test_expansion_learning import setup, NOW  # noqa: F401

PID = 'atp:player:espn:1'


def entry(event, games=(), **kw):
    return {'identity': {'competition': 'atp', 'event_id': event, 'player_id': PID}, 'games': list(games), **kw}


def offer(event, start, line, variant='standard', platform='prizepicks', stat='aces', scope='full_game', observed='2026-11-01T00:00:00Z'):
    return {'sport': 'tennis', 'platform': platform, 'event_id': f'tennis:{platform}:{event}', 'player_id': 'tennis:pp:9',
            'stat': stat, 'scope': scope, 'line': line, 'variant': variant, 'start': start, 'observed_at': observed}


def rkey(o):
    return o['event_id'] + '|' + o['variant']


def run(tmp_path, offers, players, now, contexts=None):
    return X.annotate('tennis', offers, players, rkey, tmp_path, contexts, now=now)


GAMES = [{'event_id': f'g{i}', 'date': f'2026-11-{20 - i:02d}T12:00:00Z', 'value': v} for i, v in enumerate((9, 8, 9, 7, 8))]


def history(tmp_path):
    """Three past events, best of 3, opponent ranks 40 / 50 / 60, closing aces lines 5.5 / 6.5 / 5.5 (one moved before close)."""
    for i, (line, rank) in enumerate(((5.5, 40), (6.5, 50), (5.5, 60)), 1):
        start = f'2026-11-0{2 * i}T12:00:00Z'
        o = offer(f'e{i}', start, 4.5 if i == 2 else line, observed=f'2026-11-0{2 * i}T08:00:00Z')
        ctx = {f'atp:e{i}': {'known_at': '2026-11-01T00:00:00Z', 'players': {PID: {'rank': 5}, 'atp:player:espn:2': {'rank': rank}}}}
        players = {rkey(o): entry(f'atp:e{i}', [{'event_id': 'x', 'date': f'2026-11-0{2 * i - 1}T12:00:00Z', 'value': 5}],
                                  context={'best_of': 3})}
        run(tmp_path, [o], players, f'2026-11-0{2 * i}T09:00:00Z', ctx)
        if i == 2:                                                  # the line moved before the start: the latest one closes
            o2 = dict(o, line=line, observed_at=f'2026-11-0{2 * i}T10:00:00Z')
            run(tmp_path, [o2], players, f'2026-11-0{2 * i}T10:30:00Z', ctx)
        alt = offer(f'e{i}', start, 12.5, variant='demon')          # an alternate line never enters the closings
        run(tmp_path, [alt], {rkey(alt): entry(f'atp:e{i}')}, f'2026-11-0{2 * i}T09:00:00Z', ctx)


def test_usual_line_reasons_side_store_and_insert_on_change(tmp_path):
    history(tmp_path)
    o = offer('now', '2026-11-25T12:00:00Z', 9.5, observed='2026-11-24T08:00:00Z')
    players = {rkey(o): entry('atp:now', GAMES, context={'best_of': 5})}
    ctx = {'atp:now': {'known_at': '2026-11-24T07:00:00Z', 'players': {PID: {'rank': 5}, 'atp:player:espn:2': {'rank': 180}}}}
    blocks, st = run(tmp_path, [o], players, '2026-11-24T09:00:00Z', ctx)
    b = blocks[rkey(o)]
    assert b['usual'] == round((5.5 + 6.5 + 5.5) / 3, 2) and b['n'] == 3 and b['dir'] == 'above'
    assert [r['code'] for r in b['reasons']] == ['format_longer', 'opponent_weaker', 'form_up', 'rest_change']
    texts = [r['text'] for r in b['reasons']] + [b['headline']]
    assert 'Opponent ranked 180 (2026-11-24) vs a median rank of 50 for the opponents behind the usual' in texts
    assert 'Last 5 matches average 8.2 (2026-11-16 to 2026-11-20) vs the usual line 5.83' in texts
    assert b['headline'] == 'Line 9.5 is 3.67 above the usual 5.83 (avg closing line, last 3)'
    assert not any(X.HEDGE.search(t) for t in texts)
    assert st['moved'] == 1 and st['explained'] == 1 and st['side_written'] == 1
    # the same pass again: no new closing, no duplicate side row
    _, st2 = run(tmp_path, [o], players, '2026-11-24T09:05:00Z', ctx)
    assert st2['closings_written'] == 0 and st2['side_written'] == 0
    import sqlite3
    con = sqlite3.connect(tmp_path / X.DB_NAME)
    assert con.execute("SELECT COUNT(*) FROM closings WHERE line >= 12").fetchone()[0] == 0          # demons never stored
    con.close()
    s = X.summary(tmp_path, 'tennis')
    assert s['moved'] == 1 and s['unexplained'] == 0 and s['closings']['rows'] == 5


def test_unmoved_line_has_a_block_without_reasons_and_thin_history_none(tmp_path):
    history(tmp_path)
    o = offer('now', '2026-11-25T12:00:00Z', 6.5)
    blocks, _ = run(tmp_path, [o], {rkey(o): entry('atp:now', GAMES, context={'best_of': 5})}, '2026-11-24T09:00:00Z')
    b = blocks[rkey(o)]
    assert b['dir'] is None and b['reasons'] == [] and b['explained'] is None and b['headline'] is None
    blocks, _ = run(tmp_path / 'empty', [o], {rkey(o): entry('atp:now', GAMES)}, '2026-11-24T09:00:00Z')
    assert blocks == {}


def test_unexplained_move_goes_to_the_admin_list_only(tmp_path):
    history(tmp_path)
    o = offer('now', '2026-11-25T12:00:00Z', 9.5)
    blocks, st = run(tmp_path, [o], {rkey(o): entry('atp:now', [], context={'best_of': 3})}, '2026-11-24T09:00:00Z')
    b = blocks[rkey(o)]
    assert b['dir'] == 'above' and b['explained'] is False and b['reasons'] == []
    s = X.summary(tmp_path, 'tennis')
    assert s['unexplained'] == 1 and s['unexplained_rate'] == 1.0 and s['latest_unexplained'][0]['event'] == 'atp:now'


def test_opponent_direction_only_for_one_way_stats():
    f = X.facts('tennis', {'scope': 'full_game', 'stat': 'double_faults', 'start': '2026-11-25T12:00:00Z'}, {}, {'opp_rank': 200},
                [{'ctx': {'opp_rank': 20}, 'start': 'x'}] * 3, {'usual': 3.0}, 'above')
    assert not [x for x in f if x['code'].startswith('opponent')]


def test_slate_repricing_from_the_other_players_on_the_event(tmp_path):
    offers, players = [], {}
    for p in range(5):
        for i in (1, 2, 3):
            o = dict(offer(f'e{i}', f'2026-11-0{2 * i}T12:00:00Z', 5.5), player_id=f'pp:{p}')
            o['event_id'] = f'tennis:prizepicks:e{i}:{p}'
            e = entry(f'atp:e{i}')
            e['identity']['player_id'] = f'P{p}'
            run(tmp_path, [o], {rkey(o): e}, f'2026-11-0{2 * i}T09:00:00Z')
        o = dict(offer('now', '2026-11-25T12:00:00Z', 7.5), event_id=f'tennis:prizepicks:now:{p}')
        e = entry('atp:now')
        e['identity']['player_id'] = f'P{p}'
        offers.append(o)
        players[rkey(o)] = e
    blocks, st = run(tmp_path, offers, players, '2026-11-24T09:00:00Z')
    assert len(blocks) == 5 and all([r['code'] for r in b['reasons']] == ['slate_repriced'] for b in blocks.values())


def test_publish_writes_the_map_and_attach_serves_it_flag_off_writes_nothing(setup, monkeypatch, tmp_path):
    root, path, match, off = setup
    off.update(player_id='native', event_id='native', sport='tennis', variant='balanced')
    atomic_json(path.parent / 'matches.json', {match['event_id']: match})
    monkeypatch.setattr(boards, 'board', lambda req: (200, {'offers': [off]}))
    monkeypatch.setattr(X, 'annotate', functools.partial(X.annotate, now=NOW))
    # three earlier closings of this player (canonical id) on Underdog, aces, full match: usual 4.5 -> 7.5 is above
    con = X.connect(root)
    for i in range(3):
        con.execute("INSERT INTO closings (platform, player, stat, scope, event, start, line, seen, ctx) VALUES (?,?,?,?,?,?,?,?,?)",
                    ('underdog', PID, 'aces', 'full_game', f'atp:old{i}', f'2026-11-0{i + 1}T12:00:00Z', 4.5,
                     f'2026-11-0{i + 1}T10:00:00Z', '{}'))
    con.commit()
    con.close()
    out = research.publish('tennis')
    k = research.key(off)
    doc = json.loads((root / 'research.json').read_text(encoding='utf-8'))
    b = doc['line_usual'][k]
    assert out['line_usual']['moved'] == 1 and b['usual'] == 4.5 and b['dir'] == 'above'
    assert [r['code'] for r in b['reasons']] == ['form_up']           # last 5 aces 10/8/6/4/2 = 6.0 vs 4.5
    served = research.attach('tennis', {'offers': [off]})
    assert served['research_line_usual'] == {k: b}
    players_on = doc['players']
    # off: no closings / side writes, no map, the players' research as before
    monkeypatch.setenv('SCOUT_LINE_USUAL', '0')
    (root / X.DB_NAME).unlink()
    for p in root.glob(X.DB_NAME + '-*'):
        p.unlink()
    out = research.publish('tennis')
    doc = json.loads((root / 'research.json').read_text(encoding='utf-8'))
    assert 'line_usual' not in out and 'line_usual' not in doc and not (root / X.DB_NAME).exists()
    strip = lambda ps: {kk: {a: v for a, v in e.items() if a != 'checked_at'} for kk, e in ps.items()}
    assert strip(doc['players']) == strip(players_on)
    assert 'research_line_usual' not in research.attach('tennis', {'offers': [off]})


def test_admin_route_is_admin_only_and_bounded(tmp_path, monkeypatch):
    from sports import web
    assert web.ROUTES['/api/sports/admin/expansion/line_usual'][1] == web.ADMIN
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path))
    history(tmp_path / 'tennis')
    code, body = X.http_admin(type('R', (), {'query': {'sport': 'tennis'}})())
    assert code == 200 and body['sports']['tennis']['closings']['rows'] == 4
    assert X.http_admin(type('R', (), {'query': {'sport': 'nba'}})())[0] == 404


def test_the_hedge_list_is_card_grade_inputs_word_for_word():
    src = (Path(__file__).resolve().parents[2] / 'card_grade_inputs.py').read_text(encoding='utf-8')
    pat = re.search(r'^HEDGE = re\.compile\(r"(.*)", re\.I\)$', src, re.M).group(1)
    assert X.HEDGE.pattern == pat


def test_research_line_usual_never_reaches_forecast_inputs():
    """forecasts read research.saved(...)['players'] only (forecast ids are a digest of their payload): the map is a sibling."""
    src = (Path(__file__).resolve().parents[1] / 'expansion_forecasts.py').read_text(encoding='utf-8')
    assert 'line_usual' not in src and "research.saved(sport).get('players',{})" in src


def test_soccer_extra_time_is_never_stated_as_a_reason():
    """expansion_scope.rule's 'possible' also covers stages it has not seen: not a definite fact, so no soccer format reason."""
    rows = [{'ctx': {'et': 'none'}, 'start': '2026-11-0%dT12:00:00Z' % i} for i in (1, 2, 3)]
    o = {'scope': 'full_game', 'stat': 'shots', 'platform': 'prizepicks', 'start': '2026-11-25T12:00:00Z'}
    assert X.facts('soccer', o, {}, {'et': 'possible'}, rows, {'usual': 2.5}, 'above') == []
    assert 'et' not in X.grade_ctx('soccer', o, {'identity': {'event_id': 'e'}, 'scope_rule': {'extra_time': 'possible'}}, {})


def test_admin_counts_the_latest_row_of_a_line_and_never_deletes_side_rows(tmp_path):
    history(tmp_path)
    o = offer('now', '2026-11-25T12:00:00Z', 9.5)
    run(tmp_path, [o], {rkey(o): entry('atp:now', [], context={'best_of': 3})}, '2026-11-24T09:00:00Z')       # unexplained
    run(tmp_path, [o], {rkey(o): entry('atp:now', GAMES, context={'best_of': 3})}, '2026-11-24T09:10:00Z')    # then form_up
    s = X.summary(tmp_path, 'tennis')
    assert s['moved'] == 1 and s['unexplained'] == 0 and s['latest_unexplained'] == []
    import sqlite3
    con = sqlite3.connect(tmp_path / X.DB_NAME)
    con.execute("DELETE FROM meta")
    con.commit()
    con.close()
    X._prune(X.connect(tmp_path), '2027-12-01T00:00:00Z')
    con = sqlite3.connect(tmp_path / X.DB_NAME)
    assert con.execute("SELECT COUNT(*) FROM side").fetchone()[0] == 2
    con.close()


def test_side_rows_are_append_only(tmp_path):
    import sqlite3
    history(tmp_path)
    o = offer('now', '2026-11-25T12:00:00Z', 9.5)
    run(tmp_path, [o], {rkey(o): entry('atp:now', [], context={'best_of': 3})}, '2026-11-24T09:00:00Z')
    con = X.connect(tmp_path)
    with pytest.raises(sqlite3.DatabaseError):
        con.execute("DELETE FROM side")
    with pytest.raises(sqlite3.DatabaseError):
        con.execute("UPDATE side SET explained = 1")
    con.close()
