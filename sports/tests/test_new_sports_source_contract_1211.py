import copy
import json
from pathlib import Path
import pytest

from sports.new_sports import history, store

FIX = Path(__file__).parent / 'fixtures' / 'new_sports_1210'
AT = '2026-12-11T03:20:00+00:00'


def test_mlb_pitcher_start_comes_from_explicit_game_stat():
    body = json.loads((FIX / 'mlb.json').read_text(encoding='utf-8'))
    rows = history.mlb_box(body, '849844', '2026-10-02T00:00:00Z', AT, completed=True)
    source = {str(p['person']['id']): p for t in body['teams'].values() for p in t['players'].values()}
    starters = relievers = 0
    for row in rows:
        pitching = source[row['player_id'].split(':')[-1]].get('stats', {}).get('pitching') or {}
        value = pitching.get('gamesStarted')
        if value in (0, 1):
            assert row['context']['pitcher_started'] is (value == 1)
            assert row['context']['pitcher_started_source'] == 'stats.pitching.gamesStarted'
            starters += value == 1
            relievers += value == 0
        else:
            assert 'pitcher_started' not in row['context']
    assert starters == 2 and relievers > 0


def test_revision_returned_is_exact_saved_input_and_asof_preserves_correction(tmp_path):
    body = json.loads((FIX / 'mlb.json').read_text(encoding='utf-8'))
    row = history.mlb_box(body, '849844', '2026-10-02T00:00:00Z', AT, completed=True)[0]
    db = tmp_path / 'history.db'
    store.append(db, [row])
    first = store.history(db, 'mlb', row['player_id'])[0]
    assert len(first['_revision']) == 64
    changed = copy.deepcopy(row)
    changed['observed_at'] = changed['known_at'] = '2026-12-11T04:20:00+00:00'
    stat = next(iter(changed['stats']))
    changed['stats'][stat] += 1
    store.append(db, [changed])
    latest = store.history(db, 'mlb', row['player_id'])[0]
    prior = store.history(db, 'mlb', row['player_id'], as_of=AT)[0]
    assert prior == first
    assert latest['_revision'] != first['_revision']
    assert latest['stats'][stat] == first['stats'][stat] + 1


def test_goalie_starter_requires_exact_game_player_and_explicit_start(tmp_path):
    body = json.loads((FIX / 'nhl.json').read_text(encoding='utf-8'))
    rows = history.nhl_box(body, AT)
    goalie = next(r for r in rows if r['context']['role'] == 'goalie')
    pid = int(goalie['player_id'].split(':')[-1])
    summary = {'data': [{'gameId': body['id'], 'playerId': pid, 'gamesStarted': 0}], 'total': 1}
    later = '2026-12-11T04:20:00+00:00'
    result = history.nhl_goalie_starts(rows, summary, later)
    found = next(r for r in result if r['player_id'] == goalie['player_id'])
    assert found['context']['goalie_started'] is False
    assert found['known_at'] == later and found['stats'] == goalie['stats']
    assert 'goalie_started' not in goalie['context']
    wrong = copy.deepcopy(summary); wrong['data'][0]['gameId'] += 1
    assert history.nhl_goalie_starts(rows, wrong, later) == rows
    assert history.nhl_goalie_starts(rows, {'data': [], 'total': 0}, later) == rows
    with pytest.raises(ValueError):
        history.nhl_goalie_starts(rows, {'data': [], 'total': 1}, later)
    conflict = {'data': summary['data'] + [{**summary['data'][0], 'gamesStarted': 1}], 'total': 2}
    with pytest.raises(ValueError):history.nhl_goalie_starts(rows, conflict, later)
    db = tmp_path / 'history.db'
    assert store.append(db, result) == len(result)
    again = history.nhl_goalie_starts(rows, summary, '2026-12-11T05:20:00+00:00')
    assert store.append(db, again) == 0  # timestamps cannot grow unchanged history
