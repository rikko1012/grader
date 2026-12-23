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


def game(pid, i, pts=12, event=None, start=None, sport='wnba'):
    start = start or (NOW - timedelta(days=2 * i + 1))
    return {'sport': sport, 'source': 'espn', 'event_id': event or f'{sport}:espn:h{i}:{pid}', 'player_id': f'{sport}:espn:{pid}',
            'name': pid, 'team': 'AAA', 'opponent': 'BBB', 'start': iso(start), 'observed_at': iso(start + timedelta(hours=4)),
            'known_at': iso(start + timedelta(hours=4)), 'scope': 'full_game',
            'stats': {'min': 25, 'pts': pts, 'reb': 4, 'ast': 3, 'stl': 1, 'blk': 0, 'tov': 1, 'fg3m': 1},
            'context': {'position': 'G', 'completed': True}}


def offer(oid='o1', line=14.5, start=START, sport='wnba', **kw):
    return {'sport': sport, 'platform': 'prizepicks', 'offer_id': oid, 'event_id': f'{sport}:prizepicks:g1',
            'player_id': f'{sport}:prizepicks:p1', 'player': 'Pat One', 'role': 'G', 'team': 'AAA', 'team_name': 'Aces',
            'teams': ['AAA', 'BBB'], 'opponent': 'BBB', 'stat': 'points', 'scope': 'full_game', 'line': line,
            'variant': 'standard', 'start': iso(start), 'sides': {'over': {'multiplier': None}, 'under': {'multiplier': None}},
            'observed_at': iso(NOW - timedelta(minutes=1)), 'revision': f'rev-{oid}-{line}', **kw}


def build(root, offers, at=NOW, history=True, sport='wnba', start=START):
    d = root / sport
    (d / 'calendar').mkdir(parents=True, exist_ok=True)
    (d / 'rosters').mkdir(parents=True, exist_ok=True)
    seen = iso(at - timedelta(minutes=5))
    (d / 'offers.json').write_text(json.dumps({'sport': sport, 'built_at': iso(at - timedelta(minutes=1)), 'offers': offers}))
    event = {'id': f'{sport}:espn:E1', 'sport': sport, 'source': 'espn', 'status': 'scheduled', 'start': iso(start),
             'observed_at': seen, 'teams': [{'id': 'T1', 'aliases': ['AAA', 'Aces']}, {'id': 'T2', 'aliases': ['BBB']}]}
    (d / 'calendar' / '2026-09-01.json').write_text(json.dumps({'observed_at': seen, 'events': [event]}))
    (d / 'rosters' / 'T1.json').write_text(json.dumps({'observed_at': seen, 'players': [
        {'id': f'{sport}:espn:p1', 'sport': sport, 'team_id': 'T1', 'name': 'Pat One', 'aliases': [], 'observed_at': seen}]}))
    if history and sport == 'wnba':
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
    # Lead J through the real path (store.append -> store.history / population_rows -> capture): every input row and
    # every population row carries its stored source revision.
    assert got[0]['inputs'] and all(isinstance(i['revision'], str) and i['revision'] for i in got[0]['inputs'])
    fp = got[0]['prior'][0]['population_fingerprint']
    assert fp['count'] > 0 and fp['unrevisioned'] == 0 and all(r[3] != 'None' for r in fp['refs'])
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
    assert out['feedback']['learned'] == 1
    got = receipts(tmp_path, 'receipts', settle.DB_NAME)
    latest = {r['side']: r for r in got if r['seq'] == 2}
    assert latest['over']['status'] == 'win' and latest['under']['status'] == 'loss' and latest['over']['value'] == 19
    # Rerun: before the re-check is due nothing is read; when due, the same final writes nothing.
    assert shadow.run(tmp_path, env=ON, now=iso(at + timedelta(minutes=5)))['settle'] == {}
    assert shadow.run(tmp_path, env=ON, now=iso(at + timedelta(days=1, minutes=1)))['settle'] == \
        {'unchanged:loss': 1, 'unchanged:win': 1}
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
    # run start, the cheap pass (wnba: sport, after the read, 3 offers; 6 sports without files: 1 each), capture offer 1,
    # then past the budget
    ticks = iter([0.0] * 13 + [1000.0] * 50)
    out = shadow.run(tmp_path, env=ON, now=iso(NOW), budget_s=10, clock=lambda: next(ticks))
    assert out['status'] == 'budget' and out['capture'] == {'inserted:ok': 1, 'not_attempted_budget': 2}
    assert len(receipts(tmp_path)) == 1 and json.loads((tmp_path / shadow.REPORT).read_text().splitlines()[-1])['status'] == 'budget'
    mem = shadow.run(tmp_path, env=ON, now=iso(NOW + timedelta(minutes=1)), rss=lambda: 9999.0)
    # the RSS guard now also covers the cheap pass: nothing is even examined (was not_attempted_memory 2 + recent 1)
    assert mem['status'] == 'memory' and mem['capture'] == {'not_examined_memory:sport': 7}
    assert len(receipts(tmp_path)) == 1
    capped = shadow.run(tmp_path, env=ON, now=iso(NOW + timedelta(minutes=2)), max_offers=1)
    assert capped['capture'] == {'inserted:ok': 1, 'not_attempted_max_offers': 1, 'recent_capture': 1}


@pytest.mark.parametrize('space', [(0, 0), (10**11, 10**12)], ids=['full-disk', 'free-disk'])
@pytest.mark.parametrize('store', ['forecasts', 'settlements', 'ledger'])
def test_corrupt_storage_stops_with_exit_2(tmp_path, monkeypatch, capsys, store, space):
    from sports import disk_room
    monkeypatch.setattr(disk_room, 'room', lambda *a, **k: space)     # with free disk the limits read each store before the run
    build(tmp_path, [offer()])
    (tmp_path / shadow._store_files()[store]).write_bytes(b'this is not a database' * 100)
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
    # ns-shadow-wait-1212: the child's own RSS guard follows the job cap (--max-rss-mb cap - margin)
    assert spec['argv'][-4:] == ['-m', 'sports.new_sports.shadow', '--max-rss-mb', str(spec['cap_mb'] - 20)] \
        and spec['flag'] == 'SCOUT_NEW_SPORTS_SHADOW'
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


def test_view_only_market_does_not_spend_forecast_slot(tmp_path):
    real_root(tmp_path)
    path = tmp_path / 'nhl' / 'underdog-offers.json'
    doc = json.loads(path.read_text())
    original, = doc['offers']
    doc['offers'].insert(0, dict(original, offer_id="aaa", stat="first_goal_scorer"))
    doc['offers'].insert(0, dict(original, offer_id="aab", stat="plus_minus"))
    path.write_text(json.dumps(doc))
    out = shadow.run(tmp_path, env=ON, now=SEEN, max_offers=1)
    assert out["capture"]["unmodelled_market_period"] == 2
    receipt, = receipts(tmp_path)
    assert receipt["market"] == "shots_on_goal"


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


# ---------------------------------------------------------------- Codex re-review of 2d274f66 (each fails on 2d274f66)

def test_leadA_a_heavy_first_sport_cannot_starve_a_later_one(tmp_path):
    late = START + timedelta(days=1)                               # the later sport's game is AFTER every wnba game
    for run_i in range(3):
        at = NOW + timedelta(minutes=2 * run_i)
        # 10 wnba quotes that change every run (new revision each time) - the busiest possible first sport.
        build(tmp_path, [offer(f'w{i}', 10.5 + i, revision=f'r{run_i}', observed_at=iso(at - timedelta(minutes=1)))
                         for i in range(10)], at=at, history=run_i == 0)
        build(tmp_path, [offer('c1', 12.5, sport='cbb', start=late, observed_at=iso(at - timedelta(minutes=1)))],
              at=at, sport='cbb', start=late)
        out = shadow.run(tmp_path, env=ON, now=iso(at), max_offers=3, sports=('wnba', 'cbb'))
        if run_i == 0:
            assert any(r['sport'] == 'cbb' for r in receipts(tmp_path))    # served in the very first run
            assert out['capture_order'] == ['wnba', 'cbb']
        if run_i == 1:
            assert out['capture_order'] == ['cbb', 'wnba']                # durable rotation across runs
    assert out['capture']['not_attempted_max_offers'] > 0


def _captured_then_due(tmp_path, offers):
    build(tmp_path, offers)
    shadow.run(tmp_path, env=ON, now=iso(NOW))


def test_leadB_settlement_queue_is_paged_fair_and_resumable(tmp_path, monkeypatch):
    monkeypatch.setattr(shadow, 'QUEUE_PAGE', 3)
    _captured_then_due(tmp_path, [offer(f'o{i}', 10.5 + i) for i in range(7)])
    store.append(tmp_path / 'wnba' / 'history.db', [game('p1', 0, pts=19, event='wnba:espn:E1', start=START)])
    seen, at = set(), START + timedelta(hours=5)
    for k in range(5):
        out = shadow.run(tmp_path, env=ON, now=iso(at + timedelta(minutes=k)), max_settle=2)
        assert out['queue_fed'] <= 3 and out['queue_due_taken'] <= 2          # bounded pages, never all payloads
        assert out['queue_overdue'] >= out['queue_due_taken'] and out['queue_rows'] <= 7    # saturation visible
        seen |= {r['offer_id'] for r in receipts(tmp_path, 'receipts', settle.DB_NAME)}
    assert seen == {f'o{i}' for i in range(7)}                                 # every offer reached, none starved


def test_leadC_settlement_uses_the_full_identity_with_sides(tmp_path):
    _captured_then_due(tmp_path, [offer()])
    # The same offer id / line re-quoted Over-only: a second forecast identity; the earlier two-sided one still settles.
    later = NOW + timedelta(minutes=3)
    build(tmp_path, [offer(sides={'over': {'multiplier': None}}, observed_at=iso(later - timedelta(minutes=1)))], at=later,
          history=False)
    shadow.run(tmp_path, env=ON, now=iso(later))
    assert len(receipts(tmp_path)) == 2
    store.append(tmp_path / 'wnba' / 'history.db', [game('p1', 0, pts=19, event='wnba:espn:E1', start=START)])
    shadow.run(tmp_path, env=ON, now=iso(START + timedelta(hours=5)))
    sides = sorted(r['side'] for r in receipts(tmp_path, 'receipts', settle.DB_NAME))
    assert 'under' in sides


def test_leadD_late_corrections_and_late_finals_still_progress(tmp_path):
    _captured_then_due(tmp_path, [offer()])
    db = tmp_path / 'wnba' / 'history.db'
    # No final for 20 days (beyond the old 14-day window): the record keeps retrying with a capped backoff.
    for day in (1, 5, 12, 19):
        shadow.run(tmp_path, env=ON, now=iso(START + timedelta(days=day)))
    final = game('p1', 0, pts=19, event='wnba:espn:E1', start=START)
    store.append(db, [{**final, 'observed_at': iso(START + timedelta(days=20)), 'known_at': iso(START + timedelta(days=20))}])
    out = shadow.run(tmp_path, env=ON, now=iso(START + timedelta(days=20, hours=7)))
    assert out['settle'] == {'correction:loss': 1, 'correction:win': 1}
    # A correction published 10 days after the decided result (beyond the old 72 h) is still appended.
    fixed = {**final, 'stats': {**final['stats'], 'pts': 9}, 'observed_at': iso(START + timedelta(days=30)),
             'known_at': iso(START + timedelta(days=30))}
    store.append(db, [fixed])
    for day in (21, 22, 25, 31, 38):
        shadow.run(tmp_path, env=ON, now=iso(START + timedelta(days=day)))
    latest = {}
    for r in receipts(tmp_path, 'receipts', settle.DB_NAME):
        if r['seq'] > latest.get(r['side'], {}).get('seq', 0):
            latest[r['side']] = r
    assert latest['over']['status'] == 'loss' and latest['under']['status'] == 'win' and latest['over']['value'] == 9


def test_leadE_every_store_stops_before_its_cap_with_archive_required(tmp_path):
    build(tmp_path, [offer('o1'), offer('o2', 15.5)])
    out = shadow.run(tmp_path, env=ON, now=iso(NOW), store_caps_mb={'forecasts': 0.000001})
    assert out['status'] == 'archive_required' and out['archive_required'] == ['forecasts']
    assert out['capture'].get('archive_required') == 1 and len(receipts(tmp_path)) == 1       # stopped before growing
    store.append(tmp_path / 'wnba' / 'history.db', [game('p1', 0, pts=19, event='wnba:espn:E1', start=START)])
    s1 = shadow.run(tmp_path, env=ON, now=iso(START + timedelta(hours=5)), store_caps_mb={'settlements': 0.000001})
    assert len(receipts(tmp_path, 'receipts', settle.DB_NAME)) <= 2
    s2 = shadow.run(tmp_path, env=ON, now=iso(START + timedelta(hours=12)), store_caps_mb={'ledger': 0.000001})
    assert s2['status'] == 'archive_required' and 'ledger' in s2['archive_required']
    assert s1['status'] in ('ok', 'archive_required')
    # A store over its threshold is reported on every run, even when no phase had anything to write to it.
    s3 = shadow.run(tmp_path, env=ON, now=iso(START + timedelta(days=3)), store_caps_mb={'forecasts': 0.000001})
    assert s3['status'] == 'archive_required' and s3['archive_required'] == ['forecasts']


def test_phase_failure_is_reported_and_exits_zero(tmp_path, monkeypatch, capsys):
    _captured_then_due(tmp_path, [offer()])
    def broken(*a, **k):
        raise sqlite3.OperationalError('database is locked')
    monkeypatch.setattr(shadow, '_ledger', broken)
    out = shadow.run(tmp_path, env=ON, now=iso(START + timedelta(hours=5)))
    assert out['status'] == 'error' and {e['phase'] for e in out['errors']} == {'phase:capture', 'phase:settle'}
    monkeypatch.setenv(shadow.ENV_FLAG, '1')
    assert shadow.main(['--root', str(tmp_path), '--now', iso(START + timedelta(hours=6))]) == 0


# ---------------------------------------------------------------- Codex shadow recheck (43fc7949): the CHEAP candidate pass
# (discovery + offer preselection) honours the run budget and the RSS guard, with bounded reads. Each fails on 98901a0f.

def _counting_resolve(monkeypatch):
    from sports.new_sports import identity
    seen, real = [], identity.resolve

    def resolve(o, *a, **k):
        seen.append(o['offer_id'])
        return real(o, *a, **k)
    monkeypatch.setattr(identity, 'resolve', resolve)
    return seen


def test_cheap_pass_huge_offer_file_and_tiny_budget_stops_cleanly_with_the_reason(tmp_path, monkeypatch):
    build(tmp_path, [offer(f'h{i}', 10.5 + i % 40) for i in range(5000)])
    seen = _counting_resolve(monkeypatch)
    tick = iter(range(10**6))
    out = shadow.run(tmp_path, env=ON, now=iso(NOW), budget_s=100, clock=lambda: float(next(tick)), sports=('wnba',))
    assert out['status'] == 'budget'
    assert 0 < len(seen) < 100                                   # stopped inside the cheap pass, not after 5,000 resolves
    assert out['capture']['not_examined_budget'] == 5000 - len(seen)
    assert out['forecasts_attempted'] <= len(seen) and len(receipts(tmp_path)) == out['forecasts_attempted']
    # an offer file above the byte cap is never parsed (no full materialisation)
    monkeypatch.setattr(shadow, 'OFFER_FILE_MAX_BYTES', 1024)
    out = shadow.run(tmp_path, env=ON, now=iso(NOW), sports=('wnba',))
    assert out['capture'].get('snapshot_oversize:prizepicks') == 1 and out['forecasts_attempted'] == 0


def test_cheap_pass_is_rss_guarded(tmp_path, monkeypatch):
    build(tmp_path, [offer(f'm{i}', 10.5 + i) for i in range(50)])
    seen = _counting_resolve(monkeypatch)
    loads = []
    from sports.new_sports import discover
    real_load = discover.load
    monkeypatch.setattr(discover, 'load', lambda *a, **k: loads.append(1) or real_load(*a, **k))
    out = shadow.run(tmp_path, env=ON, now=iso(NOW), rss=lambda: 9999.0, sports=('wnba',))
    assert out['status'] == 'memory' and seen == [] and loads == []      # neither discovery nor preselection ran
    assert out['capture'].get('not_examined_memory:sport') == 1 and out['settlements_attempted'] == 0
    # memory crossing the guard mid-pass stops the pass there (sampled every RSS_EVERY offers)
    monkeypatch.setattr(shadow, 'RSS_EVERY', 8)
    levels = iter([10.0] * 3 + [9999.0] * 10**4)
    seen.clear()
    out = shadow.run(tmp_path, env=ON, now=iso(NOW), rss=lambda: next(levels), sports=('wnba',))
    assert out['status'] == 'memory' and len(seen) < 50 and out['capture'].get('not_examined_memory', 0) + len(seen) == 50


def test_cheap_pass_fairness_cursor_progresses_under_a_tiny_budget(tmp_path, monkeypatch):
    build(tmp_path, [offer(f'f{i:03d}', 10.5 + i) for i in range(60)])
    build(tmp_path, [offer('c1', 12.5, sport='cbb', start=START + timedelta(days=1))], sport='cbb',
          start=START + timedelta(days=1))
    seen = _counting_resolve(monkeypatch)
    orders, firsts = [], []
    for k in range(4):
        tick = iter(range(10**6))
        before = len(seen)
        out = shadow.run(tmp_path, env=ON, now=iso(NOW + timedelta(seconds=k)), budget_s=60,
                         clock=lambda: float(next(tick)), sports=('wnba', 'cbb'))
        orders.append(out['capture_order'])
        firsts.append([o for o in seen[before:] if o.startswith('f')][:1])
    assert orders[0] == ['wnba', 'cbb'] and orders[1] == ['cbb', 'wnba'] and orders[2] == ['wnba', 'cbb']
    assert 'c1' in seen                                            # the later sport is reached
    wnba_firsts = [f[0] for f in firsts if f]
    assert len(set(wnba_firsts)) == len(wnba_firsts) >= 2          # each run resumes where the last one stopped


def test_ordinary_refresh_repairs_identity_without_an_offer_rewrite(tmp_path):
    # Run with the isolated worker checks. shadow.run reads the process's real RSS.
    from sports.tests import test_cbb_roster_numbers_1216 as cbb

    root=tmp_path/'cbb'
    (root/'calendar').mkdir(parents=True)
    (root/'rosters').mkdir()
    (root/'calendar'/'2026-12-16.json').write_text(json.dumps(dict(observed_at=cbb.NOW,events=[cbb.game()])))
    schedule=root/'rosters'/'58.json'
    schedule.write_text(json.dumps(dict(observed_at=cbb.NOW,players=cbb.roster(cbb.other(jersey=None)))))
    offers=root/'underdog-offers.json'
    offers.write_text(json.dumps(dict(sport='cbb',built_at=cbb.NOW,offers=[cbb.parse(cbb.feed())])))
    original=offers.read_bytes()
    at=datetime.fromisoformat(cbb.NOW)
    store.append(root/'history.db', [game(pid, i, sport='cbb', start=at-timedelta(days=2*i+1))
                                    for pid in ['5313548']+[str(88+j) for j in range(18)] for i in range(12)])
    settings={shadow.ENV_FLAG:'1'}
    shadow.run(tmp_path, env=settings, now=cbb.NOW)
    assert not receipts(tmp_path)
    schedule.write_text(json.dumps(dict(observed_at=cbb.NOW,players=cbb.roster(cbb.other()))))
    second=shadow.run(tmp_path,env=settings,now=(at+timedelta(seconds=30)).isoformat())
    assert second['capture']=={'inserted:ok':1}
    saved=receipts(tmp_path)
    assert saved[0]['player_id']=='cbb:espn:5313548' and saved[0]['identity']['proof']['cbb_number']=='4'
    assert list(saved[0]['quote']['sides'])==['over']
    shadow.run(tmp_path,env=settings,now=(at+timedelta(seconds=60)).isoformat())
    assert offers.read_bytes()==original and receipts(tmp_path)==saved
