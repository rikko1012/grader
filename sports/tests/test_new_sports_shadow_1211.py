"""S4a sports/new_sports/shadow.py: gated, bounded, fail-closed shadow capture + settlement runner."""
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from gradecore import new_sports_protocol as proto
from sports.new_sports import forecast as fc, settle, shadow, store

NOW = datetime(2026, 8, 31, 12, 0, tzinfo=timezone.utc)
START = datetime(2026, 9, 1, 23, 0, tzinfo=timezone.utc)
ON = {shadow.ENV_FLAG: '1'}


def iso(d):
    return d.isoformat()


def game(pid, i, pts=12, event=None, start=None):
    start = start or (NOW - timedelta(days=2 * i + 1))
    return {'sport': 'wnba', 'source': 'espn', 'event_id': event or f'wnba:espn:h{i}:{pid}', 'player_id': f'wnba:espn:{pid}',
            'name': pid, 'team': 'AAA', 'opponent': 'BBB', 'start': iso(start), 'observed_at': iso(start + timedelta(hours=4)),
            'known_at': iso(start + timedelta(hours=4)), 'scope': 'full_game',
            'stats': {'min': 25, 'pts': pts, 'reb': 4, 'ast': 3, 'stl': 1, 'blk': 0, 'tov': 1, 'fg3m': 1},
            'context': {'position': 'G', 'completed': True}}


def offer(oid='o1', line=14.5, start=START, **kw):
    return {'sport': 'wnba', 'platform': 'prizepicks', 'offer_id': oid, 'event_id': 'wnba:prizepicks:g1',
            'player_id': 'wnba:prizepicks:p1', 'player': 'Pat One', 'role': 'G', 'team': 'AAA', 'team_name': 'Aces',
            'teams': ['AAA', 'BBB'], 'opponent': 'BBB', 'stat': 'points', 'scope': 'full_game', 'line': line,
            'variant': 'standard', 'start': iso(start), 'sides': {'over': {'multiplier': None}, 'under': {'multiplier': None}},
            'observed_at': iso(NOW - timedelta(minutes=1)), 'revision': f'rev-{oid}-{line}', **kw}


def build(root, offers, at=NOW, history=True):
    d = root / 'wnba'
    (d / 'calendar').mkdir(parents=True, exist_ok=True)
    (d / 'rosters').mkdir(parents=True, exist_ok=True)
    seen = iso(at - timedelta(minutes=5))
    (d / 'offers.json').write_text(json.dumps({'sport': 'wnba', 'built_at': iso(at - timedelta(minutes=1)), 'offers': offers}))
    event = {'id': 'wnba:espn:E1', 'sport': 'wnba', 'source': 'espn', 'status': 'scheduled', 'start': iso(START),
             'observed_at': seen, 'teams': [{'id': 'T1', 'aliases': ['AAA', 'Aces']}, {'id': 'T2', 'aliases': ['BBB']}]}
    (d / 'calendar' / '2026-09-01.json').write_text(json.dumps({'observed_at': seen, 'events': [event]}))
    (d / 'rosters' / 'T1.json').write_text(json.dumps({'observed_at': seen, 'players': [
        {'id': 'wnba:espn:p1', 'sport': 'wnba', 'team_id': 'T1', 'name': 'Pat One', 'aliases': [], 'observed_at': seen}]}))
    if history:
        store.append(d / 'history.db', [game(f'q{j}', i, pts=10 + j % 3) for j in range(12) for i in range(6)]
                     + [game('p1', i, pts=16) for i in range(10)])


def receipts(root, table='forecasts', db=fc.DB_NAME):
    p = root / db
    if not p.exists():
        return []
    with sqlite3.connect(p) as con:
        return [json.loads(x) for (x,) in con.execute(f'SELECT payload FROM {table}')]


def test_model_sha_registered_in_the_protocol_is_the_live_artifact():
    assert proto.MODEL_ARTIFACT_SHA256 == fc.ARTIFACT_SHA256 and proto.MODEL_VERSION == fc.VERSION


def test_flag_off_writes_nothing(tmp_path):
    missing = tmp_path / 'nope'
    assert shadow.run(missing, env={}) == {'job': shadow.RUNNER, 'status': 'disabled'}
    assert not missing.exists()
    build(tmp_path, [offer()])
    before = sorted((p, p.stat().st_mtime_ns) for p in tmp_path.rglob('*'))
    for value in ('0', '', 'true', 'yes'):
        assert shadow.run(tmp_path, env={shadow.ENV_FLAG: value}, now=iso(NOW))['status'] == 'disabled'
    assert sorted((p, p.stat().st_mtime_ns) for p in tmp_path.rglob('*')) == before


def test_future_offer_is_captured_once_and_idempotent_on_rerun(tmp_path):
    build(tmp_path, [offer()])
    first = shadow.run(tmp_path, env=ON, now=iso(NOW))
    assert first['status'] == 'ok' and first['capture'] == {'inserted:ok': 1}
    got = receipts(tmp_path)
    assert len(got) == 1 and got[0]['shadow']['clock'] == 'supplied' and got[0]['shadow']['offer']['sides']
    assert got[0]['identity']['event_id'] == 'wnba:espn:E1' and got[0]['member_visible'] is False
    again = shadow.run(tmp_path, env=ON, now=iso(NOW + timedelta(minutes=5)))
    assert again['capture'] == {'recent_capture': 1} and len(receipts(tmp_path)) == 1
    # Past the re-capture interval the forecast is recomputed: same quote + same inputs -> the same receipt, nothing new.
    later = NOW + timedelta(hours=2)
    build(tmp_path, [offer(observed_at=iso(later - timedelta(minutes=1)))], at=later, history=False)
    third = shadow.run(tmp_path, env=ON, now=iso(later))
    assert third['capture'] == {'duplicate:ok': 1} and len(receipts(tmp_path)) == 1
    lines = (tmp_path / shadow.REPORT).read_text().splitlines()
    assert len(lines) == 3 and json.loads(lines[-1])['capture'] == {'duplicate:ok': 1}


def test_quote_change_is_a_new_capture(tmp_path):
    build(tmp_path, [offer()])
    shadow.run(tmp_path, env=ON, now=iso(NOW))
    changed = offer(sides={'over': {'multiplier': None}})              # Under pulled: a different quote
    build(tmp_path, [changed], history=False)
    out = shadow.run(tmp_path, env=ON, now=iso(NOW + timedelta(minutes=2)))
    assert out['capture'] == {'inserted:ok': 1} and len(receipts(tmp_path)) == 2


def test_past_offer_is_not_captured_after_start(tmp_path):
    after = START + timedelta(minutes=1)
    build(tmp_path, [offer()], at=after)
    out = shadow.run(tmp_path, env=ON, now=iso(after))
    assert out['capture'] == {'started': 1} and receipts(tmp_path) == []


def test_settles_after_the_final_and_appends_receipts_once(tmp_path):
    build(tmp_path, [offer()])
    shadow.run(tmp_path, env=ON, now=iso(NOW))
    # Before the final exists: pending, never guessed.
    early = START + timedelta(hours=3, minutes=1)
    out = shadow.run(tmp_path, env=ON, now=iso(early))
    assert out['settle'] == {'inserted:pending:no_final_for_event': 2}
    final = game('p1', 0, pts=19, event='wnba:espn:E1', start=START)
    store.append(tmp_path / 'wnba' / 'history.db', [final])
    at = START + timedelta(hours=5)
    out = shadow.run(tmp_path, env=ON, now=iso(at))
    assert out['settle'] == {'correction:loss': 1, 'correction:win': 1}
    got = receipts(tmp_path, 'receipts', settle.DB_NAME)
    latest = {r['side']: r for r in got if r['seq'] == 2}
    assert latest['over']['status'] == 'win' and latest['under']['status'] == 'loss' and latest['over']['value'] == 19
    # Rerun: within the re-settle interval nothing is read; after it, the same final writes nothing.
    assert shadow.run(tmp_path, env=ON, now=iso(at + timedelta(minutes=5)))['settle'] == {'recently_attempted': 1}
    assert shadow.run(tmp_path, env=ON, now=iso(at + timedelta(hours=1)))['settle'] == {'unchanged:loss': 1, 'unchanged:win': 1}
    assert len(receipts(tmp_path, 'receipts', settle.DB_NAME)) == 4


def test_one_bad_offer_does_not_stop_the_batch(tmp_path, monkeypatch):
    build(tmp_path, [offer('bad', start=START).copy() | {'start': 'not a time'}, offer('o2', 15.5), offer('o3', 16.5)])
    real = fc.forecast_from_history

    def boom(root, o, *a, **k):
        if o['offer_id'] == 'o2':
            raise RuntimeError('source row broke the model')
        return real(root, o, *a, **k)

    monkeypatch.setattr(fc, 'forecast_from_history', boom)
    out = shadow.run(tmp_path, env=ON, now=iso(NOW))
    assert out['status'] == 'ok' and out['capture'] == {'error:RuntimeError': 1, 'error:ValueError': 1, 'inserted:ok': 1}
    assert {e['key'].split('|')[2] for e in out['errors']} == {'bad', 'o2'}
    assert [r['offer_id'] for r in receipts(tmp_path)] == ['o3']


def test_budget_and_memory_guards_stop_cleanly(tmp_path):
    build(tmp_path, [offer('o1'), offer('o2', 15.5), offer('o3', 16.5)])
    ticks = iter([0.0, 0.0] + [1000.0] * 50)                     # run start, offer 1, then past the budget
    out = shadow.run(tmp_path, env=ON, now=iso(NOW), budget_s=10, clock=lambda: next(ticks))
    assert out['status'] == 'budget' and out['capture'] == {'inserted:ok': 1, 'not_attempted_budget': 2}
    assert len(receipts(tmp_path)) == 1 and json.loads((tmp_path / shadow.REPORT).read_text().splitlines()[-1])['status'] == 'budget'
    mem = shadow.run(tmp_path, env=ON, now=iso(NOW + timedelta(minutes=1)), rss=lambda: 9999.0)
    assert mem['status'] == 'memory' and mem['capture'] == {'not_attempted_memory': 3} and len(receipts(tmp_path)) == 1
    capped = shadow.run(tmp_path, env=ON, now=iso(NOW + timedelta(minutes=2)), max_offers=1)
    assert capped['capture'] == {'inserted:ok': 1, 'not_attempted_max_offers': 1, 'recent_capture': 1}


def test_corrupt_storage_stops_with_exit_2(tmp_path, monkeypatch, capsys):
    build(tmp_path, [offer()])
    (tmp_path / fc.DB_NAME).write_bytes(b'this is not a database' * 100)
    out = shadow.run(tmp_path, env=ON, now=iso(NOW))
    assert out['status'] == 'storage_corrupt'
    monkeypatch.setenv(shadow.ENV_FLAG, '1')
    assert shadow.main(['--root', str(tmp_path), '--now', iso(NOW)]) == 2
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])['status'] == 'storage_corrupt'


def test_cli_disabled_and_supplied_clock_refused_on_default_dir(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv(shadow.ENV_FLAG, raising=False)
    assert shadow.main(['--root', str(tmp_path / 'x')]) == 0 and not (tmp_path / 'x').exists()
    from sports import config
    monkeypatch.setattr(config, 'DATA_DIR', tmp_path)
    monkeypatch.setenv(shadow.ENV_FLAG, '1')
    assert shadow.main(['--now', iso(NOW)]) == 2
    assert not (tmp_path / 'new_sports').exists()


def test_scheduler_entry_is_off_by_default_and_bounded(monkeypatch):
    from sports import scheduler
    monkeypatch.delenv('SCOUT_NEW_SPORTS_SHADOW', raising=False)
    assert 'new-sports-shadow' not in scheduler.default_jobs()
    monkeypatch.setenv('SCOUT_NEW_SPORTS_SHADOW', '1')
    spec = scheduler.default_jobs()['new-sports-shadow']
    assert spec['argv'][-2:] == ['-m', 'sports.new_sports.shadow'] and spec['flag'] == 'SCOUT_NEW_SPORTS_SHADOW'
    assert spec['timeout_s'] > shadow.BUDGET_S and spec['locks'] == ('new-sports-shadow',)


# ---------------------------------------------------------------- real Underdog NHL / Valorant snapshots (copied fixtures)

REAL = Path(__file__).parent / 'fixtures' / 'new_sports_shadow_1211'
SEEN = '2026-12-11T10:00:00+00:00'


def real_root(root, at=SEEN):
    """Stored snapshots exactly as quotes.tick writes them, from the real Underdog NHL / VAL bodies, plus the real NHL
    schedule and SJS roster as discover.batch stores them."""
    from sports.new_sports import entities, underdog
    load = lambda name: json.loads((REAL / name).read_text(encoding='utf-8'))
    for sport, name in (('nhl', 'ud_nhl_real_1211.json'), ('valorant', 'ud_val_real_1211.json')):
        parsed = underdog.parse(load(name), sport, at)
        d = root / sport
        d.mkdir(parents=True, exist_ok=True)
        (d / 'underdog-offers.json').write_text(json.dumps({'sport': sport, 'built_at': at, **parsed, 'member_ready': False}))
    events = entities.schedule(load('nhl_calendar_sjs_real_1211.json'), 'nhl', at)
    players = entities.roster(load('nhl_roster_sjs_real_1211.json'), 'nhl', 28, at)
    (root / 'nhl' / 'calendar').mkdir(exist_ok=True)
    (root / 'nhl' / 'rosters').mkdir(exist_ok=True)
    (root / 'nhl' / 'calendar' / '2026-12-11.json').write_text(json.dumps({'observed_at': at, 'events': events}))
    (root / 'nhl' / 'rosters' / '28.json').write_text(json.dumps({'observed_at': at, 'team': {'id': 28}, 'players': players}))


def test_real_underdog_snapshots_run_end_to_end(tmp_path):
    real_root(tmp_path)
    out = shadow.run(tmp_path, env=ON, now=SEEN)
    # NHL: Celebrini resolves to the official game and roster; no history is stored here, so the receipt records the
    # refusal. Valorant: no upcoming VLR capture for FNC @ G2 -> unresolved, nothing written.
    assert out['capture'] == {'identity:unverified_player_event_team': 1, 'inserted:insufficient_history': 1}
    (r,) = receipts(tmp_path)
    assert r['identity']['event_id'] == 'nhl:nhl:2026020513' and r['market'] == 'shots_on_goal' and r['line'] == 3.5
    assert r['quote']['sides']['over']['multiplier'] == 1.04 and r['fitted_through'] is None
    after = '2026-12-12T06:30:00+00:00'
    settled = shadow.run(tmp_path, env=ON, now=after)
    assert settled['settle'] == {'inserted:pending:no_final_for_event': 2}
