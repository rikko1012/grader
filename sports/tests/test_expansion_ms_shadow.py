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
    out = ms.run('soccer', ISO(NOW), read_history=reader_ok(), clock=Clock(NOW))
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
    out = ms.run('soccer', ISO(NOW), get=get, read_history=reader_ok(), clock=Clock(NOW))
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
    assert old.exists()                                        # no retention: capture rows are never deleted
    assert not yday.exists() and (d / (yday.name + '.gz')).exists()
    state = json.loads((d / 'state.json').read_text())
    assert set(state) == {'v', 'at', 'logged', 'lineups', 'poll_backoff_until'}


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


# ---------------------------------------------------------------------------------------- review fixes (model_1203 soccer)
class Clock:
    """Injectable wall clock: the poll's fake ESPN can move it forward (time spent waiting on a request)."""
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def test_slow_poll_cannot_starve_the_logger(root, monkeypatch):
    # review finding 6: a 3.9 s ESPN answer used the whole shared 4 s deadline -> nothing logged in the lineup window
    import time as _t
    monkeypatch.setenv(ms.FLAG, '1')
    monkeypatch.setenv(ms.POLL_FLAG, '1')
    publish(root, [forecast(str(i), NOW + timedelta(minutes=40 + i), eid=f'soccer:espn:eng.1:{700 + i}:{700 + i}')
                   for i in range(3)])

    def slow(url, params):                                           # the reviewer's probe: 3.9 s per answer, 4.0 s budget
        _t.sleep(3.9)
        return lineup_body(list(range(1, 12)), eid=params['event'])
    t0 = _t.monotonic()
    out = ms.run('soccer', ISO(NOW), budget_s=4.0, get=slow, read_history=reader_ok(), clock=Clock(NOW))
    took = _t.monotonic() - t0
    assert out['logged'] == 3 and out['budget_left'] == 0
    assert out['poll_timeouts'] == 1 and out['polls'] == 1          # the first slow answer stops polling for this run
    assert took < 3.5                                                 # poll's hard budget (1.6 s), then the logger
    st = json.loads((root / ms.DIR_NAME / 'state.json').read_text())
    assert st['poll_backoff_until']                                   # the failure is cached: no retry next run


def test_poll_failure_is_cached_and_stops_the_run(root, monkeypatch):
    monkeypatch.setenv(ms.FLAG, '1')
    monkeypatch.setenv(ms.POLL_FLAG, '1')
    publish(root, [forecast(str(i), NOW + timedelta(minutes=30 + i), eid=f'soccer:espn:eng.1:{800 + i}:{800 + i}')
                   for i in range(3)])
    asked = []

    def bad(url, params):
        asked.append(params['event'])
        raise RuntimeError('HTTP 503')
    out = ms.run('soccer', ISO(NOW), get=bad, read_history=reader_ok(), clock=Clock(NOW))
    assert out['poll_errors'] == 1 and asked == ['800'] and out['logged'] == 3
    later = NOW + timedelta(minutes=9)                                  # past the 8 min per-match spacing
    out = ms.run('soccer', ISO(later), get=bad, read_history=reader_ok(), clock=Clock(later))
    assert out['polls'] == 0 and out['poll_skipped_backoff'] == 1 and asked == ['800']


def test_poll_per_match_cap(root, monkeypatch):
    monkeypatch.setenv(ms.FLAG, '1')
    monkeypatch.setenv(ms.POLL_FLAG, '1')
    publish(root, [forecast('a', NOW + timedelta(minutes=70))])
    asked = []

    def empty(url, params):
        asked.append(1)
        return {'header': {'id': params['event'], 'league': {'slug': 'eng.1'}}, 'rosters': []}
    t = NOW
    for _ in range(ms.POLL_MAX_PER_MATCH + 3):
        ms.run('soccer', ISO(t), get=empty, read_history=reader_ok(), clock=Clock(t))
        t += timedelta(seconds=ms.POLL_EVERY_S + 1)
        publish(root, [forecast('a', t + timedelta(minutes=5))])      # keep the match inside the window
    assert len(asked) == ms.POLL_MAX_PER_MATCH


def test_wall_clock_at_request_and_log_time(root, monkeypatch):
    # review finding 9: the cycle's start time was used for the lead check, confirmed_at and logged_at. Here the ESPN
    # answer arrives after kickoff: nothing may be logged as pregame with that lineup.
    monkeypatch.setenv(ms.FLAG, '1')
    monkeypatch.setenv(ms.POLL_FLAG, '1')
    start = NOW + timedelta(seconds=30)
    publish(root, [forecast('a', start)])
    clock = Clock(NOW)

    def late(url, params):
        clock.t = NOW + timedelta(seconds=40)
        return lineup_body([7] + list(range(20, 30)))
    out = ms.run('soccer', ISO(NOW), get=late, read_history=reader_ok(), clock=clock)
    for rec in lines(root):
        assert rec['logged_at'] < rec['start']
        assert rec['lineup']['observed_at'] is None or rec['lineup']['observed_at'] <= rec['logged_at']
    assert out['logged'] == 0                                          # by log time the match had started
    ev = json.loads((root / ms.DIR_NAME / 'state.json').read_text())['lineups']['soccer:espn:eng.1:401:401']
    assert ev['confirmed_at'] == ISO(NOW + timedelta(seconds=40))      # stamped when the answer arrived


def test_logged_at_is_the_write_time(root, monkeypatch):
    monkeypatch.setenv(ms.FLAG, '1')
    publish(root, [forecast('a', NOW + timedelta(hours=3))])
    clock = Clock(NOW + timedelta(seconds=17))
    ms.run('soccer', ISO(NOW), read_history=reader_ok(), clock=clock)
    assert lines(root)[0]['logged_at'] == ISO(NOW + timedelta(seconds=17))


def test_never_deletes_capture_files_total_cap_skips_and_counts(root, monkeypatch):
    monkeypatch.setenv(ms.FLAG, '1')
    d = root / ms.DIR_NAME
    d.mkdir()
    old = d / 'inputs-20261001.jsonl.gz'                               # older than any retention window
    old.write_bytes(b'x' * 3000)
    monkeypatch.setattr(ms, 'TOTAL_CAP_BYTES', 3500)
    publish(root, [forecast(str(i), NOW + timedelta(hours=3)) for i in range(5)])
    out = ms.run('soccer', ISO(NOW), read_history=reader_ok(), clock=Clock(NOW))
    assert old.exists() and old.stat().st_size == 3000                 # holdout rows are never deleted
    assert out['dropped_total_cap'] == 5 and out['logged'] == 0
    assert sum(p.stat().st_size for p in d.glob('inputs-*')) <= 3500


def test_gzip_of_a_finished_day_is_lossless(root, monkeypatch):
    monkeypatch.setenv(ms.FLAG, '1')
    d = root / ms.DIR_NAME
    d.mkdir()
    yday = d / f"inputs-{(NOW - timedelta(days=1)).strftime('%Y%m%d')}.jsonl"
    yday.write_text('{"a":1}\n{"b":2}\n')
    publish(root, [])
    ms.run('soccer', ISO(NOW), read_history=reader_ok(), clock=Clock(NOW))
    gz = d / (yday.name + '.gz')
    assert not yday.exists() and gzip.open(gz, 'rt').read() == '{"a":1}\n{"b":2}\n'


def test_append_failure_is_counted_and_state_still_saved(root, monkeypatch):
    monkeypatch.setenv(ms.FLAG, '1')
    d = root / ms.DIR_NAME
    d.mkdir()
    (d / f"inputs-{NOW.strftime('%Y%m%d')}.jsonl").mkdir()             # the day file cannot be opened for append
    publish(root, [forecast('a', NOW + timedelta(hours=3))])
    out = ms.run('soccer', ISO(NOW), read_history=reader_ok(), clock=Clock(NOW))
    assert 'error' not in out and out['write_errors'] == 1 and out['logged'] == 0
    assert (d / 'state.json').exists()


def test_unreadable_publication_is_counted(root, monkeypatch):
    monkeypatch.setenv(ms.FLAG, '1')
    publish(root, [forecast('a', NOW + timedelta(hours=3))])
    monkeypatch.setattr(ms, 'FORECASTS_MAX_BYTES', 10)
    out = ms.run('soccer', ISO(NOW), read_history=reader_ok(), clock=Clock(NOW))
    assert out['forecasts_unreadable'] == 1 and out['logged'] == 0


def test_live_env_fingerprint_is_logged_allowlist_only(root, monkeypatch):
    monkeypatch.setenv(ms.FLAG, '1')
    monkeypatch.setenv('SOCCER_FM_ZERO_FILL', '1')
    monkeypatch.setenv('SOCCER_SECRET_TOKEN', 'do-not-log')
    monkeypatch.setenv('RENDER_GIT_COMMIT', 'abc123')
    publish(root, [forecast('a', NOW + timedelta(hours=3))])
    ms.run('soccer', ISO(NOW), read_history=reader_ok(), clock=Clock(NOW))
    rec = lines(root)[0]
    assert rec['live_env']['SOCCER_FM_ZERO_FILL'] == '1' and set(rec['live_env']) == set(ms.LIVE_ENV_KEYS)
    assert rec['git_commit'] == 'abc123' and 'do-not-log' not in json.dumps(rec)


def test_target_match_context_lineup_is_logged(root, monkeypatch):
    # review finding 13: the espn_context target path (a starter row already stored for the target match)
    monkeypatch.setenv(ms.FLAG, '1')
    start = NOW + timedelta(minutes=50)
    publish(root, [forecast('a', start)])
    seen = ISO(NOW - timedelta(minutes=5))

    def read(comp, pid, eid, stat, before):
        h = reader_ok()(comp, pid, eid, stat, before)
        h['target'] = {'state': 'sub', 'source': 'espn_context', 'observed_at': seen}
        return h
    ms.run('soccer', ISO(NOW), read_history=read, clock=Clock(NOW))
    assert lines(root)[-1]['lineup'] == {'state': 'sub', 'source': 'espn_context', 'observed_at': seen}


def test_read_history_target_context_row_real_store(root, tmp_path):
    from contextlib import closing
    from sports import store
    from sports.contracts import ContextSnapshot
    from sports.expansion import isolated_database
    pid, target = 'soccer:player:espn:7', 'soccer:espn:eng.1:t1:t1'
    path = isolated_database(tmp_path, 'eng.1')
    with closing(store.connect(path)) as c:
        store.put_many(c, [ContextSnapshot('soccer', 'starter', pid, target, 'source_listed', 'yes', source='espn',
                                           observed_at='2026-11-20T14:00:00Z', known_at='2026-11-20T14:00:00Z')])
    got = ms._read_history('eng.1', pid, target, 'passes_attempted', '2026-11-20T14:30:00Z')
    assert got['target'] == {'state': 'starter', 'source': 'espn_context', 'observed_at': '2026-11-20T14:00:00Z'}
    assert ms._read_history('eng.1', pid, target, 'passes_attempted', '2026-11-20T13:59:00Z')['target'] is None


def test_cycle_passes_wall_clock_not_its_start_time(root, monkeypatch):
    from sports import expansion_learning as learn
    monkeypatch.delenv('SPORTS_FORECAST', raising=False)
    seen = []
    monkeypatch.setattr(ms, 'run', lambda sport, now=None, **k: seen.append(now))
    learn.cycle('soccer')
    learn.cycle('soccer', ISO(NOW))
    assert seen == [None, ISO(NOW)]          # production (no explicit now): the shadow reads the wall clock itself


def test_cycle_publication_identical_flag_on_and_off(root, monkeypatch):
    from sports import expansion_learning as learn
    monkeypatch.delenv('SPORTS_FORECAST', raising=False)
    publish(root, [forecast('a', NOW + timedelta(hours=3))])
    before = (root / 'forecasts.json').read_bytes()
    learn.cycle('soccer', ISO(NOW))                                    # first run creates the side stores
    off = learn.cycle('soccer', ISO(NOW))
    monkeypatch.setenv(ms.FLAG, '1')
    monkeypatch.setenv(ms.POLL_FLAG, '1')
    monkeypatch.setattr(ms, '_read_history', reader_ok())
    on = learn.cycle('soccer', ISO(NOW))
    assert (root / 'forecasts.json').read_bytes() == before

    def same(x):                                                       # everything but timings and the new key
        if isinstance(x, dict):
            return {k: same(v) for k, v in x.items() if k not in ('ms_shadow', 'storage', 'seconds')}
        return x
    assert on['ms_shadow']['logged'] == 1 and same(on) == same(off)


def test_ops_alert_surfaces_ms_shadow_problems():
    from sports import service
    base = {'flags': {}, 'scheduler': {'jobs': {}, 'uptime_s': 1}, 'feeds': {}, 'db_pool': {},
            'service': {'requests': 0, 'rejected_busy': 0, 'errors_5xx': 0}, 'token_configured': True,
            'rss_mb': 0, 'rss_max_mb': 1}

    def codes(ms_report):
        o = dict(base, expansion_learning={'soccer': {'enabled': True, 'forecasts_age_s': 1,
                                                      'report': {'ms_shadow': ms_report}}})
        return [a for a in service.alerts(o) if a['code'] == 'expansion_ms_shadow_degraded']
    assert codes({'version': ms.VERSION, 'logged': 3, 'history_errors': 0, 'write_errors': 0}) == []
    [a] = codes({'version': ms.VERSION, 'error': 'RuntimeError: x'})
    assert a['level'] == 'warn' and a['detail']['error'] == 'RuntimeError: x'
    [a] = codes({'version': ms.VERSION, 'logged': 0, 'write_errors': 2, 'budget_left': 40})
    assert a['detail']['write_errors'] == 2 and a['detail']['budget_left'] == 40


def test_fast_history_read_matches_the_live_history_rule(root, tmp_path):
    # the shadow reads events through the records_event index; it must return exactly what the live history_games does
    from contextlib import closing
    from sports import store, expansion_history as history
    from sports.contracts import Event, StatObservation
    from sports.expansion import isolated_database
    pid = 'soccer:player:espn:7'
    path = isolated_database(tmp_path, 'eng.1')
    rows = []
    for i in range(25):
        eid = f'soccer:espn:eng.1:g{i}:g{i}'
        start, known = f'2026-10-{1 + i:02}T15:00:00Z', f'2026-10-{2 + i:02}T10:00:00Z'
        rows.append(Event(eid, 'soccer', 2026, 'unknown', None, None, start, 'espn', status='final', observed_at=known, known_at=known))
        rows.append(StatObservation(eid, 'soccer', pid, 'player', 'regulation', 'no', 'minutes', 'minutes', 60.0 + i, 'played', 'fotmob', str(i), True, known, known))
        rows.append(StatObservation(eid, 'soccer', pid, 'player', 'regulation', 'no', 'passes_attempted', 'count', 30.0 + i, 'played', 'fotmob', str(i), True, known, known))
        if i == 3:      # a second provider that disagrees: the live rule drops the game
            rows.append(StatObservation(eid, 'soccer', pid, 'player', 'regulation', 'no', 'passes_attempted', 'count', 99.0, 'played', 'espn', str(i), True, known, known))
        if i == 4:      # a second provider that agrees: one game, lowest source name
            rows.append(StatObservation(eid, 'soccer', pid, 'player', 'regulation', 'no', 'passes_attempted', 'count', 34.0, 'played', 'espn', str(i), True, known, known))
    with closing(store.connect(path)) as c:
        assert not store.put_many(c, rows).get('quarantined', 0)
    ms._reset_run_cache()
    try:
        for before in ('2026-10-20T00:00:00Z', '2026-11-30T00:00:00Z', '2026-10-05T12:00:00Z'):
            for stat in ('minutes', 'passes_attempted'):
                live = history.history_games(str(path), history._file_signature(path), pid, stat, 'regulation', before)
                fast = ms._player_stat_games(ms._con(path), path, pid, stat, 'regulation', before)
                assert fast == live and len(live) <= 20
    finally:
        ms._reset_run_cache()


def _store_with_games(tmp_path, comp, pid, n=5):
    from contextlib import closing
    from sports import store
    from sports.contracts import Event, StatObservation
    from sports.expansion import isolated_database
    path = isolated_database(tmp_path, comp)
    rows = []
    for i in range(n):
        eid = f'soccer:espn:{comp}:{comp[:3]}{i}:{comp[:3]}{i}'
        start, known = f'2026-11-{1 + i:02}T15:00:00Z', f'2026-11-{2 + i:02}T10:00:00Z'
        rows += [Event(eid, 'soccer', 2026, 'unknown', None, None, start, 'espn', status='final', observed_at=known, known_at=known),
                 StatObservation(eid, 'soccer', pid, 'player', 'regulation', 'no', 'minutes', 'minutes', 90.0, 'played', 'fotmob', str(i), True, known, known),
                 StatObservation(eid, 'soccer', pid, 'player', 'regulation', 'no', 'passes_attempted', 'count', 40.0, 'played', 'fotmob', str(i), True, known, known)]
    with closing(store.connect(path)) as c:
        store.put_many(c, rows)
    return path


def test_history_read_never_uses_the_full_event_scan(root, tmp_path, monkeypatch):
    # local measurement: store._any_event scans every event row (~2.5 s a forecast on 12k events); the shadow must not
    from sports import store
    pid = 'soccer:player:espn:7'
    _store_with_games(tmp_path, 'eng.1', pid)

    def scan(*a, **k):
        raise AssertionError('full event scan used')
    monkeypatch.setattr(store, '_any_event', scan)
    reset = getattr(ms, '_reset_run_cache', lambda: None)
    reset()
    try:
        got = ms._read_history('eng.1', pid, 'x', 'passes_attempted', '2026-11-30T00:00:00Z')
    finally:
        reset()
    assert len(got['games']) == 5 and got['games'][0]['min'] == 90.0


def test_domestic_scan_stops_at_the_deadline(root, tmp_path, monkeypatch):
    import time as _t
    pid = 'soccer:player:espn:7'
    _store_with_games(tmp_path, 'uefa.champions', pid, 2)
    _store_with_games(tmp_path, 'eng.1', pid, 3)
    ms._reset_run_cache()
    try:
        ms._RUN['deadline'] = _t.monotonic() - 1
        got = ms._read_history('uefa.champions', pid, 'x', 'passes_attempted', '2026-11-30T00:00:00Z')
        assert got['domestic'] == {'competition': None, 'games': [], 'incomplete': 'budget'} and len(got['games']) == 2
        ms._RUN['deadline'] = None
        assert ms._read_history('uefa.champions', pid, 'x', 'passes_attempted', '2026-11-30T00:00:00Z')['domestic']['competition'] == 'eng.1'
    finally:
        ms._reset_run_cache()
