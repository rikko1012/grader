"""ms-shadow-1: pregame soccer input capture is off by default, logs only on state change, never raises, stays in its
own folder, bounds its storage and its lineup poll."""
import gzip
import json
from datetime import datetime, timedelta, timezone

import pytest

from sports import expansion_ms_shadow as ms

NOW = datetime(2026, 12, 5, 18, 0, tzinfo=timezone.utc)
ISO = lambda dt: dt.strftime('%Y-%m-%dT%H:%M:%SZ')


def forecast(fid, start, stat='passes_attempted', letter_basis=None, eid='soccer:espn:eng.1:401:401', pid='soccer:player:espn:7'):
    return {'id': fid, 'stat': stat, 'scope': 'full_game', 'line': 34.5, 'platform': 'prizepicks', 'offer_id': 'o' + fid,
            'offer_revision': 'r' + fid, 'start': ISO(start), 'made_at': ISO(NOW - timedelta(hours=5)), 'side': 'under',
            'p_side': .7, 'p_over': .3, 'p_under': .7, 'p_push': 0, 'projection': 30.1, 'sample': 10,
            'model_version': 'expansion-count-predictive-v1.1', 'letter_basis': letter_basis,
            'identity': {'competition': 'eng.1', 'event_id': eid, 'player_id': pid}}


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path))
    monkeypatch.delenv(ms.FLAG, raising=False)
    monkeypatch.delenv(ms.POLL_FLAG, raising=False)
    r = tmp_path / 'soccer'
    r.mkdir()
    return r


def publish(root, items):
    (root / 'forecasts.json').write_text(json.dumps({'sport': 'soccer', 'at': ISO(NOW), 'forecasts': {f['id']: f for f in items}}))


def reader_ok(calls=None):
    def read(comp, pid, eid, stat, before):
        if calls is not None:
            calls.append((comp, pid, eid, stat, before))
        return {'games': [{'event_id': 'e1', 'date': '2026-11-30', 'min': 90.0, 'min_known_at': '2026-12-01T10:00:00Z',
                           'x': 41.0, 'x_known_at': '2026-12-01T10:00:00Z', 'start': True}], 'role': 'Defender', 'target': None}
    return read


def lines(root):
    out = []
    for p in sorted((root / ms.DIR_NAME).glob('inputs-*')):
        opener = gzip.open if p.suffix == '.gz' else open
        with opener(p, 'rt', encoding='utf-8') as fh:
            out += [json.loads(x) for x in fh]
    return out


def lineup_body(starter_ids, eid='401', comp='eng.1'):
    def team(tid, ids):
        rows = [{'athlete': {'id': i}, 'starter': True} for i in ids] + [{'athlete': {'id': 900 + tid}, 'starter': False}]
        return {'team': {'id': tid}, 'roster': rows}
    return {'header': {'id': eid, 'league': {'slug': comp}},
            'rosters': [team(1, starter_ids), team(2, list(range(100, 111)))]}


def test_off_by_default_writes_nothing(root):
    publish(root, [forecast('a', NOW + timedelta(hours=3))])
    before = sorted(p.name for p in root.iterdir())
    assert ms.run('soccer', ISO(NOW), read_history=reader_ok()) is None
    assert ms.run('tennis', ISO(NOW)) is None
    assert sorted(p.name for p in root.iterdir()) == before


def test_logs_eligible_pregame_forecasts_once(root, monkeypatch):
    monkeypatch.setenv(ms.FLAG, '1')
    publish(root, [forecast('a', NOW + timedelta(hours=3)),
                   forecast('started', NOW - timedelta(minutes=1)),
                   forecast('goblin', NOW + timedelta(hours=3), letter_basis='chance_payout_unknown'),
                   forecast('fantasy', NOW + timedelta(hours=3), stat='fantasy_outfield')])
    forecasts_before = (root / 'forecasts.json').read_bytes()
    out = ms.run('soccer', ISO(NOW), read_history=reader_ok())
    assert out['logged'] == 1 and 'error' not in out
    [rec] = lines(root)
    assert rec['forecast_id'] == 'a' and rec['line'] == 34.5 and rec['offer_revision'] == 'ra'
    assert rec['history'][0]['min'] == 90.0 and rec['history'][0]['min_known_at']
    assert rec['lineup'] == {'state': 'none', 'source': None, 'observed_at': None}
    assert rec['logged_at'] == ISO(NOW)
    # second run: same forecast, same lineup state -> nothing new, and no store read outside the lineup window
    calls = []
    out = ms.run('soccer', ISO(NOW + timedelta(minutes=3)), read_history=reader_ok(calls))
    assert out['logged'] == 0 and out['unchanged'] == 1 and calls == []
    assert len(lines(root)) == 1
    assert (root / 'forecasts.json').read_bytes() == forecasts_before          # never touches the publication
    assert sorted(p.name for p in root.iterdir()) == ['forecasts.json', ms.DIR_NAME]


def test_lineup_poll_logs_state_change_pregame_only(root, monkeypatch):
    monkeypatch.setenv(ms.FLAG, '1')
    monkeypatch.setenv(ms.POLL_FLAG, '1')
    start = NOW + timedelta(minutes=50)
    publish(root, [forecast('a', start, pid='soccer:player:espn:7')])
    asked = []

    def get(url, params):
        asked.append((url, params))
        return lineup_body([7] + list(range(20, 30)))
    out = ms.run('soccer', ISO(NOW), get=get, read_history=reader_ok())
    assert out['polls'] == 1 and out['logged'] == 1
    assert asked == [(ms.ESPN_SUMMARY.format(comp='eng.1'), {'event': '401'})]
    rec = lines(root)[-1]
    assert rec['lineup'] == {'state': 'starter', 'source': 'espn_poll', 'observed_at': ISO(NOW)}
    # confirmed for both teams -> never polled again; same state -> not logged again
    out = ms.run('soccer', ISO(NOW + timedelta(minutes=10)), get=get, read_history=reader_ok())
    assert out['polls'] == 0 and out['logged'] == 0 and len(asked) == 1
    # after kickoff nothing is polled or logged
    out = ms.run('soccer', ISO(start + timedelta(minutes=1)), get=get, read_history=reader_ok())
    assert out['polls'] == 0 and out['logged'] == 0


def test_poll_without_lineup_waits_and_is_capped(root, monkeypatch):
    monkeypatch.setenv(ms.FLAG, '1')
    monkeypatch.setenv(ms.POLL_FLAG, '1')
    publish(root, [forecast(str(i), NOW + timedelta(minutes=30 + i), eid=f'soccer:espn:eng.1:{500 + i}:{500 + i}')
                   for i in range(5)] + [forecast('far', NOW + timedelta(hours=4), eid='soccer:espn:eng.1:600:600')])
    asked = []

    def get(url, params):
        asked.append(params['event'])
        return {'header': {'id': params['event'], 'league': {'slug': 'eng.1'}}, 'rosters': []}
    out = ms.run('soccer', ISO(NOW), get=get, read_history=reader_ok())
    assert out['polls'] == ms.POLL_MAX_PER_RUN == len(asked) and '600' not in asked
    out = ms.run('soccer', ISO(NOW + timedelta(minutes=2)), get=get, read_history=reader_ok())
    assert out['polls'] == 2                                   # the two not yet asked; the first three wait 8 min
    out = ms.run('soccer', ISO(NOW + timedelta(minutes=4)), get=get, read_history=reader_ok())
    assert out['polls'] == 0


def test_poll_needs_both_flags(root, monkeypatch):
    monkeypatch.setenv(ms.POLL_FLAG, '1')
    assert not ms.poll_on()
    monkeypatch.setenv(ms.FLAG, '1')
    assert ms.poll_on()


def test_never_raises(root, monkeypatch):
    monkeypatch.setenv(ms.FLAG, '1')
    monkeypatch.setenv(ms.POLL_FLAG, '1')
    publish(root, [forecast('a', NOW + timedelta(minutes=30))])

    def boom(*a, **k):
        raise RuntimeError('store locked')
    out = ms.run('soccer', ISO(NOW), get=boom, read_history=boom)
    assert out['poll_errors'] == 1 and out['history_errors'] >= 1 and out['logged'] == 1
    assert lines(root)[0]['history_error'] == 'read_failed'
    (root / 'forecasts.json').write_text('{not json')
    assert 'error' not in ms.run('soccer', ISO(NOW), read_history=boom)
    monkeypatch.setattr(ms, '_run', boom)
    assert ms.run('soccer', ISO(NOW))['error'].startswith('RuntimeError')


def test_day_cap_and_housekeeping(root, monkeypatch):
    monkeypatch.setenv(ms.FLAG, '1')
    monkeypatch.setattr(ms, 'DAY_CAP_BYTES', 1500)
    publish(root, [forecast(str(i), NOW + timedelta(hours=3)) for i in range(5)])
    out = ms.run('soccer', ISO(NOW), read_history=reader_ok())
    assert out['logged'] >= 1 and out['dropped_day_cap'] == 5 - out['logged']
    d = root / ms.DIR_NAME
    assert (d / f"inputs-{NOW.strftime('%Y%m%d')}.jsonl").stat().st_size <= 1500
    old = d / 'inputs-20261001.jsonl.gz'
    old.write_bytes(b'x')
    yday = d / f"inputs-{(NOW - timedelta(days=1)).strftime('%Y%m%d')}.jsonl"
    yday.write_text('{"a":1}\n')
    ms.run('soccer', ISO(NOW), read_history=reader_ok())
    assert not old.exists()                                    # past the 45-day retention
    assert not yday.exists() and (d / (yday.name + '.gz')).exists()
    state = json.loads((d / 'state.json').read_text())
    assert set(state) == {'v', 'at', 'logged', 'lineups'}


def test_parse_lineup_needs_exactly_eleven_and_the_right_match():
    players, teams = ms.parse_lineup(lineup_body(list(range(1, 12))), 'eng.1', '401')
    assert teams == 2 and players['soccer:player:espn:1'] == 'yes' and players['soccer:player:espn:901'] == 'no'
    players, teams = ms.parse_lineup(lineup_body(list(range(1, 11))), 'eng.1', '401')    # 10 starters: not a lineup
    assert teams == 1 and 'soccer:player:espn:1' not in players
    assert ms.parse_lineup(lineup_body(list(range(1, 12))), 'eng.1', '999') == ({}, 0)
    assert ms.parse_lineup(lineup_body(list(range(1, 12))), 'esp.1', '401') == ({}, 0)


def test_learning_cycle_adds_nothing_when_off(root, monkeypatch):
    from sports import expansion_learning as learn
    monkeypatch.delenv('SPORTS_FORECAST', raising=False)
    publish(root, [forecast('a', NOW + timedelta(hours=3))])
    off = learn.cycle('soccer', ISO(NOW))
    assert 'ms_shadow' not in off and not (root / ms.DIR_NAME).exists()
    monkeypatch.setenv(ms.FLAG, '1')
    monkeypatch.setattr(ms, '_read_history', reader_ok())
    on = learn.cycle('soccer', ISO(NOW))
    assert on['ms_shadow']['logged'] == 1 and on['ms_shadow']['version'] == ms.VERSION
    assert {k: v for k, v in on.items() if k != 'ms_shadow'}.keys() == off.keys()


def test_read_history_real_store_with_domestic_games(root, tmp_path):
    from contextlib import closing
    from sports import store
    from sports.contracts import ContextSnapshot, Event, StatObservation
    from sports.expansion import isolated_database
    pid = 'soccer:player:espn:7'

    def put(comp, games, extra=()):
        path = isolated_database(tmp_path, comp)
        rows = list(extra)
        for i, (day, mins, passes) in enumerate(games):
            eid = f'soccer:espn:{comp}:{comp[:3]}{i}:{comp[:3]}{i}'
            start, known = f'2026-11-{day:02}T15:00:00Z', f'2026-11-{day + 1:02}T10:00:00Z'
            rows += [Event(eid, 'soccer', 2026, 'unknown', None, None, start, 'espn', status='final', observed_at=known, known_at=known),
                     StatObservation(eid, 'soccer', pid, 'player', 'regulation', 'no', 'minutes', 'minutes', mins, 'played', 'fotmob', str(i), True, known, known),
                     StatObservation(eid, 'soccer', pid, 'player', 'regulation', 'no', 'passes_attempted', 'count', passes, 'played', 'fotmob', str(i), True, known, known)]
        with closing(store.connect(path)) as c:
            assert not store.put_many(c, rows).get('quarantined', 0)
        return path
    first = 'soccer:espn:uefa.champions:uef0:uef0'
    put('uefa.champions', [(4, 90.0, 51.0)],
        [ContextSnapshot('soccer', 'starter', pid, first, 'source_listed', 'yes', source='espn',
                         observed_at='2026-11-05T10:00:00Z', known_at='2026-11-05T10:00:00Z')])
    put('eng.1', [(1, 90.0, 48.0), (8, 20.0, 9.0)])
    got = ms._read_history('uefa.champions', pid, 'soccer:espn:uefa.champions:target:target', 'passes_attempted', '2026-11-20T00:00:00Z')
    [g] = got['games']
    assert g['min'] == 90.0 and g['x'] == 51.0 and g['start'] is True and g['min_known_at'] == '2026-11-05T10:00:00Z'
    assert got['domestic']['competition'] == 'eng.1'
    assert [x['min'] for x in got['domestic']['games']] == [20.0, 90.0]           # newest first
    early = ms._read_history('uefa.champions', pid, 'x', 'passes_attempted', '2026-11-03T00:00:00Z')
    assert early['games'] == [] and early['domestic']['games'][0]['x'] == 48.0     # nothing known after `before`
