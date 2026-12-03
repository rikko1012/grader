"""tn-shadow-1: tennis pregame input capture (shadow only, TENNIS_TN_SHADOW default OFF)."""
from contextlib import closing
import gzip
import json
import sqlite3

import pytest

from sports import expansion_learning as learn, expansion_tn_shadow as tn, store
from sports.contracts import Event, StatObservation
from sports.expansion import isolated_database
from sports.expansion_forecasts import offer_key
from sports.expansion_history import atomic_json
from sports.tests.test_expansion_learning import setup as learning_setup  # noqa: F401 (pytest fixture)

NOW = '2026-12-03T10:00:00Z'
START = '2026-12-03T14:00:00Z'
EID = 'wta:365scores:wta125:7903:4904956'
TWIN = 'wta:espn:wta:801-2026:186861'
P1, P2 = 'wta:player:365scores:68662', 'wta:player:365scores:71863'
T1, T2 = 'wta:player:espn:8681', 'wta:player:espn:14080'


def _games(n=20, value=5.0):
    return [{'event_id': f'wta:365scores:wta125:1:{i}', 'date': f'2026-11-{i % 28 + 1:02}T12:00:00Z', 'value': value,
             'source': '365scores', 'known_at': f'2026-11-{i % 28 + 1:02}T18:00:00Z', 'opponent': 'Some Opponent Name',
             'best_of': 3, 'surface': None, 'match': 'Weronika Falkowska vs Some Opponent Name'} for i in range(n)]


def _forecast(offer, fid, start=START, **kw):
    return {'id': fid, 'identity': {'competition': 'wta125', 'event_id': EID, 'player_id': P1}, 'sport': 'tennis',
            'stat': offer['stat'], 'scope': offer['scope'], 'line': offer['line'], 'platform': offer['platform'],
            'offer_id': offer['offer_id'], 'offer_revision': offer['revision'], 'start': start,
            'made_at': '2026-12-03T09:00:00Z', 'side': 'over', 'p_side': 0.62, 'p_over': 0.62, 'p_under': 0.38,
            'p_push': 0.0, 'projection': 4.9, 'range80': [3, 7], 'sample': 20, 'grade': 'Lean',
            'model_version': 'expansion-count-predictive-v1.1', 'distribution': 'finite-score-dirichlet',
            'context_used': {'best_of': 3}, **kw}


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path))
    monkeypatch.delenv(tn.FLAG, raising=False)
    r = tmp_path / 'tennis'
    r.mkdir()
    offer = {'sport': 'tennis', 'platform': 'underdog', 'offer_id': 'ud-1', 'revision': 'rev1', 'stat': 'games_won',
             'scope': 'set1', 'line': 3.5, 'variant': 'balanced', 'player': 'Weronika Falkowska',
             'opponent': 'Veronika Podrez', 'tour': 'wta', 'start': START, 'observed_at': '2026-12-03T08:59:00Z',
             'sides': {'over': {'multiplier': 0.85}, 'under': {'multiplier': 1.12}}}
    started = {**offer, 'offer_id': 'ud-2', 'start': '2026-12-03T09:30:00Z'}
    pair = {**offer, 'offer_id': 'ud-3'}
    k1, k2, k3 = offer_key(offer), offer_key(started), offer_key(pair)
    fc = {k1: _forecast(offer, 'f1'), k2: _forecast(started, 'f2', start=started['start']),
          k3: _forecast(pair, 'f3', doubles_model={'version': 'doubles-1'})}
    atomic_json(r / 'forecasts.json', {'sport': 'tennis', 'at': NOW, 'forecasts': fc})
    atomic_json(r / 'board.json', {'sport': 'tennis', 'built_at': '2026-12-03T08:59:00Z', 'offers': [offer, started, pair]})
    atomic_json(r / 'current-matches.json', [
        {'event_id': EID, 'competition': 'wta125', 'start': START, 'status': 'scheduled', 'best_of': 3,
         'participants': [{'id': P1, 'name': 'Weronika Falkowska'}, {'id': P2, 'name': 'Veronika Podrez'}]},
        {'event_id': TWIN, 'competition': 'wta', 'start': '2026-12-03T14:20:00Z', 'status': 'scheduled',
         'participants': [{'id': T2, 'name': 'Veronika Podrez'}, {'id': T1, 'name': 'Weronika Falkowska'}]}])
    atomic_json(r / 'market-prices.json', {EID: {'kalshi': {'venue': 'kalshi', 'checked_at': '2026-12-03T09:55:00Z',
        'start': START, 'outcomes': [{'label': 'Weronika Falkowska', 'participant_id': P1, 'market_id': 'K1',
                                      'bid': 0.55, 'ask': 0.58, 'mid': 0.565},
                                     {'label': 'Veronika Podrez', 'participant_id': P2, 'market_id': 'K2',
                                      'bid': 0.42, 'ask': 0.45, 'mid': 0.435}]}}})
    atomic_json(r / 'match-context.json', {EID: {'event_id': EID, 'known_at': '2026-12-03T06:00:00Z', 'round': 'R16',
                                                 'players': {P1: {'rank': 120}, P2: {'rank': 88}}}})
    with closing(sqlite3.connect(r / 'forecasts.db')) as c:
        c.execute('CREATE TABLE forecasts(id TEXT PRIMARY KEY, offer_key TEXT, competition TEXT, event_id TEXT, '
                  'start TEXT, payload TEXT)')
        c.execute('INSERT INTO forecasts VALUES (?,?,?,?,?,?)',
                  ('f1', k1, 'wta125', EID, START, json.dumps({**fc[k1], 'inputs': _games()})))
        c.commit()
    return r


class Reader:
    def __init__(self, n=20):
        self.calls, self.n = [], n

    def __call__(self, comp, pid, stat, scope, before):
        self.calls.append((comp, pid, stat, scope, before))
        # real-length store ids (wta:365scores:wta125:7903:4904956 style) so the record sizes below are honest
        return [[f'wta:365scores:{comp}:7903:49049{i:02}', f'2026-11-{i % 28 + 1:02}T12:00:00Z', 12.0,
                 f'2026-11-{i % 28 + 1:02}T18:04:31Z'] for i in range(self.n)]


def _records(root):
    out = []
    for p in sorted((root / tn.DIR_NAME).glob('inputs-*.jsonl*')):
        opener = gzip.open if p.suffix == '.gz' else open
        with opener(p, 'rt', encoding='utf-8') as fh:
            out += [json.loads(line) for line in fh]
    return out


def _snapshot(root):
    return {p.name: p.read_bytes() for p in root.iterdir() if p.is_file()}


def test_off_by_default_writes_nothing(root):
    before = _snapshot(root)
    assert tn.run('tennis', NOW, read_history=Reader()) is None
    assert not (root / tn.DIR_NAME).exists() and _snapshot(root) == before
    assert tn.run('soccer', NOW) is None


def test_logs_forecast_match_and_price_once_and_touches_nothing_else(root, monkeypatch):
    monkeypatch.setenv(tn.FLAG, '1')
    before = _snapshot(root)
    reader = Reader()
    out = tn.run('tennis', NOW, read_history=reader)
    assert out['f'] == 1 and out['m'] == 1 and out['x'] == 1 and not out['history_errors']
    assert _snapshot(root) == before                      # forecasts.json / board.json / forecasts.db etc. byte-identical
    recs = _records(root)
    f = next(r for r in recs if r['kind'] == 'f')
    assert f['forecast_id'] == 'f1' and f['line'] == 3.5 and f['p_side'] == 0.62     # started / doubles not logged
    assert f['offer'] == {'found': True, 'variant': 'balanced', 'sides': ['over', 'under'], 'mult_over': 0.85,
                          'mult_under': 1.12, 'player': 'Weronika Falkowska', 'opponent': 'Veronika Podrez',
                          'tour': 'wta', 'observed_at': '2026-12-03T08:59:00Z', 'board_built_at': '2026-12-03T08:59:00Z'}
    assert len(f['inputs']) == 20 and all(g[3] for g in f['inputs'])        # each fitted game with its known_at
    m = next(r for r in recs if r['kind'] == 'm')
    assert [p['id'] for p in m['participants']] == [P1, P2]
    assert set(m['strength']) == {P1, P2} and set(m['strength'][P2]) == {'sets_won|full_game', 'games_won|full_game',
                                                                         'games_played|full_game'}
    assert m['twin']['event_id'] == TWIN and m['twin']['player_ids'] == {P1: T1, P2: T2}
    assert set(m['twin']['history'][T1]) >= {'games_won|set1', 'sets_won|full_game'}
    assert set(m['own_offered'][P1]) == {'games_won|set1'}
    assert m['thescore']['players'][P2]['rank'] == 88 and m['context']['best_of'] == 3
    x = next(r for r in recs if r['kind'] == 'x')
    assert x['venue'] == 'kalshi' and x['checked_at'] == '2026-12-03T09:55:00Z' and x['outcomes'][0]['mid'] == 0.565
    # every history read is as of the run time (before the match): never a later row
    assert {c[4] for c in reader.calls} == {'2026-12-03T10:00:00Z'}
    # the same run again: nothing new; 31 minutes later with the same content: no new match record either
    again = tn.run('tennis', NOW, read_history=Reader())
    assert again['f'] == again['m'] == again['x'] == 0
    later = tn.run('tennis', '2026-12-03T10:31:00Z', read_history=Reader())
    assert later['m'] == 0 and later['f'] == 0 and len(_records(root)) == 3


def test_price_change_relogged_after_interval_and_new_forecast_id_logged(root, monkeypatch):
    monkeypatch.setenv(tn.FLAG, '1')
    tn.run('tennis', NOW, read_history=Reader())
    doc = json.loads((root / 'market-prices.json').read_text())
    doc[EID]['kalshi']['outcomes'][0]['mid'] = 0.6
    atomic_json(root / 'market-prices.json', doc)
    assert tn.run('tennis', '2026-12-03T10:05:00Z', read_history=Reader())['x'] == 0      # inside 15 min
    assert tn.run('tennis', '2026-12-03T10:16:00Z', read_history=Reader())['x'] == 1
    fc = json.loads((root / 'forecasts.json').read_text())
    k = next(iter(fc['forecasts']))
    fc['forecasts'][k] = {**fc['forecasts'][k], 'id': 'f1-refit', 'p_side': 0.6}
    atomic_json(root / 'forecasts.json', fc)
    out = tn.run('tennis', '2026-12-03T10:17:00Z', read_history=Reader())
    assert out['f'] == 1
    assert next(r for r in _records(root) if r.get('forecast_id') == 'f1-refit')['inputs'] is None   # not in the store


def test_after_start_nothing_is_logged(root, monkeypatch):
    monkeypatch.setenv(tn.FLAG, '1')
    out = tn.run('tennis', '2026-12-03T14:00:00Z', read_history=Reader())
    assert out['f'] == out['m'] == out['x'] == 0


def test_errors_are_counted_never_raised(root, monkeypatch):
    monkeypatch.setenv(tn.FLAG, '1')

    def broken(*a):
        raise OSError('locked')
    out = tn.run('tennis', NOW, read_history=broken)
    assert out['history_errors'] > 0 and out['f'] == 1 and out['m'] == 1
    (root / 'current-matches.json').write_text('{not json')
    assert 'error' not in tn.run('tennis', '2026-12-03T11:00:00Z', read_history=Reader())
    monkeypatch.setattr(tn, '_run', lambda *a: 1 / 0)
    assert tn.run('tennis', NOW)['error'].startswith('ZeroDivisionError')


def test_day_cap_gzip_and_nothing_is_ever_deleted(root, monkeypatch):
    monkeypatch.setenv(tn.FLAG, '1')
    d = root / tn.DIR_NAME
    d.mkdir()
    (d / 'inputs-20260901.jsonl.gz').write_bytes(b'old')              # far past any retention: KEPT (never deleted)
    (d / 'inputs-20261202.jsonl').write_bytes(b'{"kind":"f"}\n')          # a finished day: gzipped, verified
    monkeypatch.setattr(tn, 'DAY_CAP_BYTES', 500)
    out = tn.run('tennis', NOW, read_history=Reader())
    assert out['dropped_day_cap'] >= 1
    names = sorted(p.name for p in d.iterdir())
    assert 'inputs-20260901.jsonl.gz' in names and (d / 'inputs-20260901.jsonl.gz').read_bytes() == b'old'
    assert 'inputs-20261202.jsonl.gz' in names and 'inputs-20261202.jsonl' not in names
    assert gzip.decompress((d / 'inputs-20261202.jsonl.gz').read_bytes()) == b'{"kind":"f"}\n'
    assert not [n for n in names if n.endswith('.tmp')]


def test_total_cap_skips_and_counts_and_never_removes_old_days(root, monkeypatch):
    monkeypatch.setenv(tn.FLAG, '1')
    d = root / tn.DIR_NAME
    d.mkdir()
    old = {f'inputs-202610{i:02}.jsonl.gz': bytes([i]) * 400 for i in range(1, 6)}       # 2,000 bytes of held days
    for name, body in old.items():
        (d / name).write_bytes(body)
    monkeypatch.setattr(tn, 'TOTAL_CAP_BYTES', 2_500)
    out = tn.run('tennis', NOW, read_history=Reader())
    assert out['dropped_total_cap'] >= 1                 # over the cap: skipped and counted
    for name, body in old.items():                       # the holdout's days are all still there, unchanged
        assert (d / name).read_bytes() == body
    total = sum(p.stat().st_size for p in d.glob('inputs-*.jsonl*'))
    assert total <= 2_500


def test_record_sizes_match_the_documented_budget(root, monkeypatch):
    monkeypatch.setenv(tn.FLAG, '1')
    tn.run('tennis', NOW, read_history=Reader())
    sizes = {}
    for p in (root / tn.DIR_NAME).glob('inputs-*.jsonl'):
        for line in p.read_text(encoding='utf-8').splitlines():
            sizes.setdefault(json.loads(line)['kind'], []).append(len(line.encode()))
    assert max(sizes['f']) < 4_000 and max(sizes['x']) < 600
    assert max(sizes['m']) < 40_000             # with a twin block (2 players x 4 stats in the twin store + own offered)
    doc = json.loads((root / 'current-matches.json').read_text())
    atomic_json(root / 'current-matches.json', doc[:1])                 # no twin listed
    (root / tn.DIR_NAME / 'state.json').unlink()
    tn.run('tennis', '2026-12-03T11:00:00Z', read_history=Reader())
    last = [json.loads(line) for p in (root / tn.DIR_NAME).glob('inputs-*.jsonl')
            for line in p.read_text(encoding='utf-8').splitlines()][-1]
    assert 'twin' not in last and len(json.dumps(last, separators=(',', ':'))) < 16_000


def test_real_store_reader_keeps_only_rows_known_before(tmp_path, monkeypatch):
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path))
    path = isolated_database(tmp_path, 'atp')
    pid = 'atp:player:espn:1'
    with closing(store.connect(path)) as c:
        rows = []
        for i, known in enumerate(['2026-11-01T18:00:00Z', '2026-11-02T18:00:00Z', '2026-12-05T18:00:00Z']):
            eid = f'atp:espn:atp:tour:old{i}'
            start = f'2026-11-0{i + 1}T12:00:00Z'
            rows += [Event(eid, 'atp', 2026, 'unknown', None, None, start, 'espn', status='final', observed_at=known,
                           known_at=known),
                     StatObservation(eid, 'atp', pid, 'player', 'full_game', 'no', 'sets_won', 'count', 2, 'played',
                                     'espn', str(i), True, known, known)]
        store.put_many(c, rows)
    got = tn._read_history('atp', pid, 'sets_won', 'full_game', '2026-12-03T10:00:00Z')
    assert [g[0] for g in got] == ['atp:espn:atp:tour:old1', 'atp:espn:atp:tour:old0']
    assert all(g[3] <= '2026-12-03T10:00:00Z' for g in got)


def test_learning_cycle_output_unchanged_when_off(learning_setup, monkeypatch):
    monkeypatch.delenv(tn.FLAG, raising=False)
    out = learn.cycle('tennis', '2026-11-17T21:00:00Z')
    assert 'tn_shadow' not in out
    root = learning_setup[0]
    assert not (root / tn.DIR_NAME).exists()
    monkeypatch.setenv(tn.FLAG, '1')
    out2 = learn.cycle('tennis', '2026-11-17T21:05:00Z')
    assert out2['tn_shadow']['version'] == tn.VERSION and 'error' not in out2['tn_shadow']
    assert out2['published_model'] == out['published_model']


def test_forecast_without_its_offer_is_retried_not_logged_priceless(root, monkeypatch):
    monkeypatch.setenv(tn.FLAG, '1')
    doc = json.loads((root / 'board.json').read_text())
    offers = doc['offers']
    atomic_json(root / 'board.json', {**doc, 'offers': []})
    out = tn.run('tennis', NOW, read_history=Reader())
    assert out['f'] == 0 and out['offer_missing'] == 1
    atomic_json(root / 'board.json', {**doc, 'offers': offers})
    out = tn.run('tennis', '2026-12-03T10:01:00Z', read_history=Reader())
    assert out['f'] == 1
    assert next(r for r in _records(root) if r['kind'] == 'f')['offer']['mult_under'] == 1.12


def test_budget_running_out_mid_match_writes_no_partial_match_record(root, monkeypatch):
    monkeypatch.setenv(tn.FLAG, '1')
    clock = iter(range(0, 10_000, 1))
    monkeypatch.setattr(tn.time, 'monotonic', lambda: next(clock))
    out = tn.run('tennis', NOW, budget_s=6, read_history=Reader())     # f logged, then the match runs out of time
    assert out['m'] == 0 and out['budget_left'] >= 1
    assert not [r for r in _records(root) if r['kind'] == 'm']


def _store_rows(path, pid, n_events, before_cut='2026-12-03T10:00:00Z'):
    """A fixture store exercising every branch of the live history rule."""
    rows = []
    for i in range(n_events):
        eid = f'wta:espn:wta:tour:e{i:03}'
        day = f'2026-{10 + i // 28:02}-{i % 28 + 1:02}'
        start, known = f'{day}T12:00:00Z', f'{day}T18:00:00Z'
        rows.append(Event(eid, 'wta', 2026, 'unknown', None, None, start, 'espn', status='final', observed_at=known,
                          known_at=known))
        for stat, value in (('games_won', 12 + i % 3), ('games_played', 22 + i % 4), ('sets_won', i % 3)):
            rows.append(StatObservation(eid, 'wta', pid, 'player', 'full_game', 'no', stat, 'count', value, 'played',
                                        'espn', f'{stat}{i}', True, known, known))
    # a match known only after the cut, a match that starts after the cut, a set-1 row (other scope)
    late = 'wta:espn:wta:tour:late'
    rows += [Event(late, 'wta', 2026, 'unknown', None, None, '2026-12-02T12:00:00Z', 'espn', status='final',
                   observed_at='2026-12-04T00:00:00Z', known_at='2026-12-04T00:00:00Z'),
             StatObservation(late, 'wta', pid, 'player', 'full_game', 'no', 'games_won', 'count', 9, 'played', 'espn',
                             'late', True, '2026-12-04T00:00:00Z', '2026-12-04T00:00:00Z')]
    fut = 'wta:espn:wta:tour:future'
    rows += [Event(fut, 'wta', 2026, 'unknown', None, None, '2026-12-03T12:00:00Z', 'espn', status='scheduled',
                   observed_at='2026-12-01T00:00:00Z', known_at='2026-12-01T00:00:00Z'),
             StatObservation(fut, 'wta', pid, 'player', 'full_game', 'no', 'games_won', 'count', 1, 'played', 'espn',
                             'fut', True, '2026-12-02T00:00:00Z', '2026-12-02T00:00:00Z'),
             StatObservation('wta:espn:wta:tour:e000', 'wta', pid, 'player', 'set1', 'no', 'games_won', 'count', 4,
                             'played', 'espn', 'set1', True, '2026-10-01T18:00:00Z', '2026-10-01T18:00:00Z')]
    with closing(store.connect(path)) as c:
        store.put_many(c, rows)


def test_store_reader_equals_the_live_history_rule_with_batched_event_lookups(tmp_path, monkeypatch):
    """Review 2026-12-03 major: one unmemoised store._any_event per stored match per stat (~12 ms each in production)
    starved the 'm' records. The capture reader must give the live rule's exact answer without per-event lookups."""
    from sports import expansion_history as history
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path))
    path = isolated_database(tmp_path, 'wta')
    pid = 'wta:player:espn:77'
    _store_rows(path, pid, 45)
    before = '2026-12-03T10:00:00Z'
    sig = history._file_signature(path)
    want = {stat: [[g['event_id'], g['date'], g['value'], g['known_at']]
                   for g in history._history.__wrapped__(str(path), sig, pid, stat, 'full_game', before)]
            for stat in ('games_won', 'games_played', 'sets_won')}
    assert len(want['games_won']) == 20 and want['games_won'][0][0] == 'wta:espn:wta:tour:e044'

    def no_single_lookups(*a, **k):
        raise AssertionError('per-event lookup')
    monkeypatch.setattr(store, '_any_event', no_single_lookups)
    got = {stat: tn._read_history('wta', pid, stat, 'full_game', before) for stat in want}
    assert got == want
    reader = tn.StoreReader()
    try:
        for stat in want:
            assert reader('wta', pid, stat, 'full_game', before) == want[stat]
        # 3 stat reads + ONE batched event statement for the player's 46 events (memo serves the other two stats)
        assert reader.statements == 4
    finally:
        reader.close()


def test_a_match_that_never_fits_does_not_block_the_others(root, monkeypatch):
    monkeypatch.setenv(tn.FLAG, '1')
    other_eid, q1, q2 = 'wta:365scores:wta125:7903:4904999', 'wta:player:365scores:1', 'wta:player:365scores:2'
    doc = json.loads((root / 'forecasts.json').read_text())
    board = json.loads((root / 'board.json').read_text())
    offer = {**board['offers'][0], 'offer_id': 'ud-9', 'player': 'Anna One', 'opponent': 'Bea Two',
             'start': '2026-12-03T16:00:00Z'}
    board['offers'].append(offer)
    doc['forecasts'][offer_key(offer)] = {**_forecast(offer, 'f9', start=offer['start']),
                                          'identity': {'competition': 'wta125', 'event_id': other_eid, 'player_id': q1}}
    atomic_json(root / 'forecasts.json', doc)
    atomic_json(root / 'board.json', board)
    matches = json.loads((root / 'current-matches.json').read_text())
    matches.append({'event_id': other_eid, 'competition': 'wta125', 'start': offer['start'], 'best_of': 3,
                    'participants': [{'id': q1, 'name': 'Anna One'}, {'id': q2, 'name': 'Bea Two'}]})
    atomic_json(root / 'current-matches.json', matches)
    clock = [0.0]
    monkeypatch.setattr(tn.time, 'monotonic', lambda: clock[0])

    class Slow(Reader):                     # the earlier match's players are too slow to ever fit in one run
        def __call__(self, comp, pid, stat, scope, before):
            if pid in (P1, P2, T1, T2):
                clock[0] += 100
            return super().__call__(comp, pid, stat, scope, before)
    seen = set()
    for minute in range(3):
        out = tn.run('tennis', f'2026-12-03T10:{minute:02}:00Z', budget_s=4, read_history=Slow())
        seen |= {r['event_id'] for r in _records(root) if r['kind'] == 'm'}
    assert other_eid in seen and out['m_timeouts'] >= 1


def test_store_that_fails_to_open_is_not_retried_in_the_same_run(root, monkeypatch):
    monkeypatch.setenv(tn.FLAG, '1')
    for comp in ('wta125', 'wta'):
        with closing(store.connect(isolated_database(root.parent, comp))):
            pass
    calls = []

    def broken(path=None, read_only=False):
        calls.append(str(path))
        raise sqlite3.OperationalError('database is locked')
    monkeypatch.setattr(store, 'connect', broken)
    out = tn.run('tennis', NOW)                          # the real reader
    assert out['m'] == 1 and out['store_errors'] == 2    # match record written (histories None), errors counted once
    assert sorted(calls) == sorted({str(isolated_database(root.parent, c)) for c in ('wta125', 'wta')})


def test_input_read_error_is_retried_then_logged_with_its_status(root, monkeypatch):
    monkeypatch.setenv(tn.FLAG, '1')
    (root / 'forecasts.db').write_bytes(b'not a database' * 100)
    for minute in range(tn.INPUT_TRIES - 1):
        out = tn.run('tennis', f'2026-12-03T10:0{minute}:00Z', read_history=Reader())
        assert out['f'] == 0 and out['input_errors'] == 1           # transient error: not logged, retried
    out = tn.run('tennis', '2026-12-03T10:09:00Z', read_history=Reader())
    assert out['f'] == 1
    f = next(r for r in _records(root) if r['kind'] == 'f')
    assert f['inputs'] is None and f['inputs_status'] == 'read_error' and f['offer']['mult_over'] == 0.85


def test_learning_status_is_written_before_the_shadow_runs(learning_setup, monkeypatch):
    from sports import expansion_board as boards
    monkeypatch.setenv(tn.FLAG, '1')
    status = boards.root('tennis') / 'learning-status.json'
    if status.exists():
        status.unlink()

    def killed(*a, **k):
        raise KeyboardInterrupt                           # stands in for a kill inside the shadow step
    monkeypatch.setattr(tn, 'run', killed)
    with pytest.raises(KeyboardInterrupt):
        learn.cycle('tennis', '2026-11-17T21:00:00Z')
    doc = json.loads(status.read_text(encoding='utf-8'))
    assert 'published_model' in doc and 'tn_shadow' not in doc
