"""audit_1128 expmodel: half-thin-guard-1 (SOCCER_HALF_THIN_GUARD) and th-depth-1 (TENNIS_HISTORY_DEPTH).
Both are grade-moving and default OFF; off = byte-identical payloads and ids."""
from contextlib import closing
from datetime import date
import json

import pytest

from sports import expansion_board as boards, expansion_forecasts as model, expansion_history as history
from sports import expansion_research as research, store
from sports.contracts import Event, StatObservation
from sports.expansion import isolated_database
from sports.expansion_history import atomic_json
from sports.tests.test_expansion_forecasts import fixture, NOW
from sports.tests.test_expansion_history import tennis_match, tennis_offer


@pytest.fixture(autouse=True)
def _flags(monkeypatch):
    for k in ('SOCCER_HALF_THIN_GUARD', 'TENNIS_HISTORY_DEPTH', 'SOCCER_GA_PRIOR', 'TENNIS_POP_SHRINK',
              'TENNIS_THIN_LEAN_CAP', 'SOCCER_FM_ZERO_FILL', 'SOCCER_SA_INPUTS', 'TENNIS_UD_CHANCE_LETTER',
              'TENNIS_SAMPLE', 'TENNIS_SAMPLE_FROM'):
        monkeypatch.delenv(k, raising=False)


# ---------------------------------------------------------------- half-thin-guard-1

def _half(scope='first_half'):
    offer, facts = fixture()
    offer.update(stat='shots', scope=scope, line=0.5, role='Forward')
    facts.update(scope=scope, games=[], role='Forward')
    return offer, facts


@pytest.mark.parametrize('scope', ['first_half', 'second_half'])
def test_half_line_never_priced_with_the_full_match_prior_with_the_flag(scope, monkeypatch):
    offer, facts = _half(scope)
    full_offer, full_facts = _half()
    full_offer['scope'], full_facts['scope'] = 'full_game', 'regulation'
    off, _ = model.make_forecast(offer, facts, NOW)
    full, _ = model.make_forecast(full_offer, full_facts, NOW)
    # the defect (main): the half line is the full-match thin-1 forecast to the last digit
    assert off['thin_model']['version'] == 'thin-1' and off['projection'] == pytest.approx(full['projection'])
    monkeypatch.setenv('SOCCER_HALF_THIN_GUARD', '1')
    assert model.make_forecast(offer, facts, NOW) == (None, 'more_exact_history_needed')
    # full-match thin lines and half lines WITH 5+ exact half games are untouched by the flag
    assert model.make_forecast(full_offer, full_facts, NOW)[0] == full
    o5, f5 = fixture()
    o5['scope'], f5['scope'] = scope, scope
    with_flag = model.make_forecast(o5, f5, NOW)[0]
    monkeypatch.delenv('SOCCER_HALF_THIN_GUARD')
    assert with_flag == model.make_forecast(o5, f5, NOW)[0] and with_flag['sample'] == 10


def test_half_guard_off_is_byte_identical():
    offer, facts = _half()
    a, b = model.make_forecast(offer, facts, NOW), model.make_forecast(offer, facts, NOW)
    assert a[0]['id'] == b[0]['id'] and 'half' not in json.dumps(a[0]).replace('first_half', '')


# ---------------------------------------------------------------- th-depth-1: fit

def _tennis_full(n_top_bo5=5, n_top_bo3=15, n_extra=10):
    offer, facts = fixture('tennis')
    offer.update(stat='games_played', scope='full_game', line=21.5)
    facts.update(scope='full_game', context={'best_of': 3}, games=[])
    day = 0

    def game(bo):
        nonlocal day
        day += 1
        stamp = f'2026-10-{31 - day:02}T12:00:00+00:00'
        return {'event_id': f'tennis:old:{day}', 'date': stamp, 'known_at': stamp, 'value': 18 + day % 9,
                'source': '365scores', 'best_of': bo}
    facts['games'] = [game(5) for _ in range(n_top_bo5)] + [game(3) for _ in range(n_top_bo3)]
    facts['history_extra'] = [{**game(3), 'deep': True} for _ in range(n_extra)]
    return offer, facts


def test_depth_off_ignores_history_extra_byte_identical():
    offer, facts = _tennis_full()
    bare = {k: v for k, v in facts.items() if k != 'history_extra'}
    with_extra, _ = model.make_forecast(offer, facts, NOW)
    without, _ = model.make_forecast(offer, bare, NOW)
    assert with_extra == without and with_extra['sample'] == 15 and 'history_depth' not in with_extra


def test_depth_on_fills_the_format_filtered_sample_back_to_20(monkeypatch):
    offer, facts = _tennis_full()
    monkeypatch.setenv('TENNIS_HISTORY_DEPTH', '1')
    f, _ = model.make_forecast(offer, facts, NOW)
    assert f['sample'] == 20 and f['history_depth'] == 'th-depth-1'
    assert sum(bool(g.get('deep')) for g in f['inputs']) == 5          # newest first, capped at 20 as before
    # nothing to add -> the forecast is the off forecast (no marker, same id)
    offer2, facts2 = _tennis_full(n_top_bo5=0, n_top_bo3=20)
    on, _ = model.make_forecast(offer2, facts2, NOW)
    monkeypatch.delenv('TENNIS_HISTORY_DEPTH')
    assert on == model.make_forecast(offer2, facts2, NOW)[0]


def test_depth_never_applies_to_set_lines_or_soccer(monkeypatch):
    offer, facts = fixture('tennis')
    facts['history_extra'] = [{**facts['games'][0], 'event_id': 'x', 'deep': True}]
    off = model.make_forecast(offer, facts, NOW)[0]
    monkeypatch.setenv('TENNIS_HISTORY_DEPTH', '1')
    assert model.make_forecast(offer, facts, NOW)[0] == off


# ---------------------------------------------------------------- th-depth-1: history reads

def _past(tmp_path, monkeypatch, n=30, catalog_bo3=(5, 15), index=(15, 30), surface=None):   # n <= 30
    """n past ATP full-match games_played results (newest = i 0). Catalog: i < 5 a Grand Slam (no best-of rule), 5..14
    non-major; 15+ pruned from the catalog but kept in formats.json (non-major). surface: (current, i -> surface)."""
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path))
    m = {**tennis_match(), 'major': False, 'status': 'scheduled'}
    if surface:
        m['surface'] = surface[0]
    pid = m['participants'][0]['id']
    root = tmp_path / 'tennis'
    root.mkdir()
    atomic_json(root / 'current-matches.json', [m])
    path = isolated_database(tmp_path, 'atp')
    rows, catalog, formats = [], {m['event_id']: m}, {}
    for i in range(n):
        start = f'2026-10-{30 - i:02}T12:00:00Z'
        known = start.replace('T12', 'T18')
        eid = f'atp:espn:atp:tour:old{i}'
        rows += [Event(eid, 'atp', 2026, 'unknown', None, None, start, 'espn', status='final', observed_at=known,
                       known_at=known),
                 StatObservation(eid, 'atp', pid, 'player', 'full_game', 'no', 'games_played', 'count',
                                 float(18 + i % 9), 'played', 'espn', str(i), True, known, known)]
        if i < catalog_bo3[0]:
            catalog[eid] = {'event_id': eid, 'start': start, 'major': True, 'name': 'Slam'}
        elif i < catalog_bo3[1]:
            catalog[eid] = {'event_id': eid, 'start': start, 'major': False, 'name': 'Tour 500',
                            **({'surface': surface[1](i)} if surface else {})}
        elif index[0] <= i < index[1]:
            formats[eid] = {'start': start, 'major': False, 'name': 'Tour 250'}
    rows.append(Event(m['event_id'], 'atp', 2026, 'unknown', None, None, m['start'], 'espn', status='scheduled',
                      observed_at=NOW, known_at=NOW))
    with closing(store.connect(path)) as c:
        assert not store.put_many(c, rows).get('quarantined', 0)
    atomic_json(path.parent / 'matches.json', catalog)
    atomic_json(path.parent / history.FORMAT_FILE, formats)
    offer = {**tennis_offer(), 'platform': 'prizepicks', 'offer_id': 'gp', 'revision': 'r1', 'player_id': 'native',
             'event_id': 'native', 'stat': 'games_played', 'scope': 'full_game', 'line': 21.5, 'variant': 'standard',
             'observed_at': NOW, 'sides': {'over': {}, 'under': {}}}
    monkeypatch.setattr(boards, 'board', lambda req: (200, {'offers': [offer]}))
    return path, offer


def test_history_limit_reads_past_20_and_default_is_unchanged(tmp_path, monkeypatch):
    path, _ = _past(tmp_path, monkeypatch)
    args = (str(path), history._file_signature(path), 'atp:player:espn:1', 'games_played', 'full_game',
            '2026-11-18T00:00:00Z')
    assert len(history.history_games(*args)) == 20 and len(history.history_games(*args, 60)) == 30
    assert history.history_games(*args) == history.history_games(*args, 60)[:20]


def test_research_end_to_end_sample_before_and_after(tmp_path, monkeypatch):
    path, offer = _past(tmp_path, monkeypatch)
    research.publish('tennis')
    facts = research.saved('tennis')['players'][research.key(offer)]
    assert 'history_extra' not in facts and len(facts['games']) == 20
    off, _ = model.make_forecast(offer, facts, NOW)
    assert off['sample'] == 10                   # the defect: 5 Slam + 5 pruned of the newest 20 dropped, none refilled
    displayed = [(g['event_id'], g['value']) for g in facts['games']]
    monkeypatch.setenv('TENNIS_HISTORY_DEPTH', '1')
    research.publish('tennis')                   # the carry signature changes with the flag -> re-read at once
    facts = research.saved('tennis')['players'][research.key(offer)]
    assert [(g['event_id'], g['value']) for g in facts['games']] == displayed   # member list unchanged
    assert len(facts['history_extra']) == 5 and all(g['best_of'] == 3 for g in facts['history_extra'])
    on, _ = model.make_forecast(offer, facts, NOW)
    assert on['sample'] == 20 and on['history_depth'] == 'th-depth-1'
    assert all(g['best_of'] == 3 for g in on['inputs'])


def test_depth_on_keeps_format_index_best_of_without_history_extra(tmp_path, monkeypatch):
    # review fix: n=20 -> nothing past the newest 20, so no history_extra; 5 pruned games (i 15..19) carry their
    # best-of from formats.json. Before: the rollback null-out ran with the flag ON and dropped them (sample 10).
    path, offer = _past(tmp_path, monkeypatch, n=20, index=(15, 20))
    research.publish('tennis')
    main, _ = model.make_forecast(offer, research.saved('tennis')['players'][research.key(offer)], NOW)
    assert main['sample'] == 10 and 'history_depth' not in main
    monkeypatch.setenv('TENNIS_HISTORY_DEPTH', '1')
    research.publish('tennis')
    built_on = research.saved('tennis')['players'][research.key(offer)]
    assert 'history_extra' not in built_on and sum(bool(g.get('format_index')) for g in built_on['games']) == 5
    on, _ = model.make_forecast(offer, built_on, NOW)
    assert on['sample'] == 15 and on['history_depth'] == 'th-depth-1'
    assert sum(bool(g.get('format_index')) for g in on['inputs']) == 5
    monkeypatch.delenv('TENNIS_HISTORY_DEPTH')           # flag off: byte-identical to main
    off, _ = model.make_forecast(offer, built_on, NOW)
    assert off == main and json.dumps(off, sort_keys=True) == json.dumps(main, sort_keys=True)


def test_depth_room_counts_only_games_fit_keeps(tmp_path, monkeypatch):
    # review fix: 15 best-of-3 games in the newest 20, but 5 are on another surface (fit drops them). The old room
    # (20 - 15 = 5) left the sample at 15; counting with fit's filters gives room 10 -> sample 20.
    clay = lambda i: 'clay' if i < 10 else 'hard'
    path, offer = _past(tmp_path, monkeypatch, n=30, catalog_bo3=(5, 30), index=(30, 30), surface=('hard', clay))
    monkeypatch.setenv('TENNIS_HISTORY_DEPTH', '1')
    research.publish('tennis')
    facts = research.saved('tennis')['players'][research.key(offer)]
    assert len(facts['history_extra']) == 10 and all(g['surface'] == 'hard' for g in facts['history_extra'])
    on, _ = model.make_forecast(offer, facts, NOW)
    assert on['sample'] == 20 and all(g['surface'] == 'hard' for g in on['inputs'])


def test_replay_script_room_matches_research(tmp_path, monkeypatch):
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location(
        'replay_th_depth_1', Path(__file__).resolve().parents[2] / 'scripts' / 'replay_th_depth_1.py')
    replay = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(replay)
    clay = lambda i: 'clay' if i < 10 else 'hard'
    path, offer = _past(tmp_path, monkeypatch, n=30, catalog_bo3=(5, 30), index=(30, 30), surface=('hard', clay))
    monkeypatch.setenv('TENNIS_HISTORY_DEPTH', '1')
    research.publish('tennis')
    facts = research.saved('tennis')['players'][research.key(offer)]
    f = {'identity': facts['identity'], 'made_at': NOW, 'start': offer['start'], 'stat': 'games_played',
         'history_scope': 'full_game', 'context_used': {'best_of': 3, 'surface': 'hard'}}
    rebuilt = replay.facts_for(f, True, {}, {})
    assert [g['event_id'] for g in rebuilt['history_extra']] == [g['event_id'] for g in facts['history_extra']]


def test_history_input_kept_is_fits_filter():
    ident = {'competition': 'atp', 'event_id': 'atp:espn:atp:tour:10'}
    ctx = {'best_of': 3, 'surface': 'hard'}
    sup = model.tennis_full_support('games_played', 3)
    g = {'event_id': 'e1', 'value': 20, 'source': 'espn', 'best_of': 3, 'surface': 'hard'}
    kept = lambda x: model.history_input_kept(x, ident, 'tennis', 'games_played', 'full_game', ctx, sup)
    assert kept(g)
    for bad in ({'best_of': 5}, {'surface': 'clay'}, {'value': 99}, {'value': True}, {'value': 20.5},
                {'event_id': ident['event_id']}, {'source': 'nowhere'}):
        assert not kept({**g, **bad}), bad


# ---------------------------------------------------------------- formats.json

def test_remember_formats_merges_keeps_400_days_and_only_the_flag(tmp_path):
    folder = tmp_path
    today = date(2026, 11, 28)
    first = {'a': {'start': '2026-11-01T00:00:00Z', 'major': False, 'name': 'X', 'participants': [1, 2]},
             'b': {'start': '2025-01-01T00:00:00Z', 'major': True, 'name': 'Old'},
             'c': {'start': '2026-11-02T00:00:00Z', 'name': 'no flag'}}
    kept = history.remember_formats(folder, first, today)
    assert kept == {'a': {'start': '2026-11-01T00:00:00Z', 'major': False, 'name': 'X'}}
    # a later catalog that pruned 'a' keeps it; a new flag is added
    kept = history.remember_formats(folder, {'d': {'start': '2026-11-20T00:00:00Z', 'major': True, 'name': 'AO'}}, today)
    assert set(kept) == {'a', 'd'} and history.load_formats(folder) == kept
    (folder / history.FORMAT_FILE).write_text('not json', encoding='utf-8')
    assert history.load_formats(folder) == {}


def test_rollback_with_research_built_on_reads_like_main(tmp_path, monkeypatch):
    path, offer = _past(tmp_path, monkeypatch)
    research.publish('tennis')
    main, _ = model.make_forecast(offer, research.saved('tennis')['players'][research.key(offer)], NOW)
    monkeypatch.setenv('TENNIS_HISTORY_DEPTH', '1')
    research.publish('tennis')
    built_on = research.saved('tennis')['players'][research.key(offer)]
    assert any(g.get('format_index') for g in built_on['games'])
    monkeypatch.delenv('TENNIS_HISTORY_DEPTH')           # flag off, entry carried before research re-reads it
    assert model.make_forecast(offer, built_on, NOW)[0] == main


def test_collector_checkpoint_writes_formats_json(tmp_path, monkeypatch):
    from sports.tests.test_expansion_history import scoreboard
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path))
    monkeypatch.setattr('sports.expansion_collect.PHASES', {'soccer': (), 'tennis': ()})
    board = scoreboard()
    board['events'][0]['major'] = False
    monkeypatch.setattr(history.net, 'get_json', lambda url, **kw: board)
    history.collect('tennis', max_requests=2)
    folder = isolated_database(tmp_path, 'atp').parent
    saved = history.load_formats(folder)
    assert saved and all(v['major'] is False and v['start'] for v in saved.values())
    assert set(saved) <= set(json.loads((folder / 'matches.json').read_text(encoding='utf-8')))
