"""tennis-sides-1 (sports/tennis_sides.py): parity with the refit's out-of-time rows, flag off / shadow / c6 / c3, no look-ahead."""
import copy
import gzip
import json
import random
from contextlib import closing
from pathlib import Path

import pytest

from offer_contracts import expansion_px, expansion_reliability
from sports import board_view, expansion_archive as xa, expansion_board as board, expansion_forecasts as fc
from sports import expansion_research as research, expansion_settle as settle, tennis_sides as ts
from sports.tests.test_expansion_forecasts import fixture

NOW, LATER = '2026-11-17T23:00:00Z', '2026-11-17T23:10:00Z'
DATA = json.loads(gzip.decompress((Path(__file__).with_name('tennis_sides_fixture.json.gz')).read_bytes()))
COLS = ('event', 'player', 'platform', 'stat', 'scope', 'line', 'p_over', 'p_under', 'p_side', 'letter_basis', 'model_version',
        'made_at', 'start', 'sample', 'thin', 'projection', 'best_of', 'actual', 'outcome', 'known_at')


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('SCOUT_TENNIS_SIDES', '0')
    return tmp_path


def add(c, i, r, written=None):
    f = {k: r[k] for k in COLS[2:17] if k not in ('thin', 'best_of')}
    f.update(id=f'f{i}', identity={'event_id': r['event'], 'player_id': r['player'], 'competition': 'atp'}, side='over',
             context_used={'best_of': r['best_of']} if r['best_of'] else {})
    if r['thin']:
        f['thin_model'] = {'tier': 'failed'}
    c.execute('INSERT INTO forecasts VALUES (?,?,?,?,?,?)', (f['id'], f['id'], 'atp', r['event'], r['start'], fc.encode(f)))
    if r['known_at']:
        c.execute('INSERT INTO reviews VALUES (?,?,?,?)', (f'v{i}', f['id'], written or r['known_at'], fc.encode(
            {'forecast_id': f['id'], 'actual': r['actual'], 'outcome': r['outcome'], 'known_at': r['known_at']})))
    return f


def test_parity_with_the_refit_on_out_of_time_rows(root):
    """Real saved rows (players and matches renamed) in a real store, read back the way publish() reads them; each block's own fit."""
    rows = [dict(zip(COLS, r)) for r in DATA['rows']]
    with closing(fc.connect('tennis')) as c, closing(ts.history_store(root / 'tennis')) as h:
        saved = {}
        for i, r in enumerate(rows):
            saved.setdefault((r['event'], r['player'], r['platform'], r['stat'], r['scope'], r['line'], r['made_at']), add(c, i, r))
        c.commit()
        assert ts.sync(c, h, 60)
        matches = ts.match_rows(c, {('atp', e[0]) for e in DATA['expected']})
        past = ts.past_results(h, {(e[1], e[3], e[4]) for e in DATA['expected']})
        stats = set()
        for ev, pl, app, stat, scope, line, made, block, c3, c6 in DATA['expected']:
            f = ts._row(saved[(ev, pl, app, stat, scope, line, made)])
            got = ts.chances(DATA['blocks'][str(block)], ts.features(f, matches[ev], past.get((pl, stat, scope), [])), f'{stat}|{scope}')
            assert got == pytest.approx((c3, c6), abs=1e-6)
            stats.add((stat, scope))
    assert len(DATA['expected']) >= 300 and len(stats) == 8 and {e[7] for e in DATA['expected']} == {1, 2, 3, 4}


def base(**k):
    return {'event': 'm', 'player': 'a', 'platform': 'underdog', 'stat': 'games_won', 'scope': 'set1', 'line': 4.5, 'p_over': .6,
            'p_under': .4, 'p_side': .6, 'letter_basis': None, 'model_version': fc.VERSION, 'made_at': NOW, 'start': '2026-11-18T18:00:00Z',
            'sample': 9, 'thin': 0, 'projection': 4.9, 'best_of': 3, 'actual': None, 'outcome': None, 'known_at': None, **k}


def test_nothing_dated_after_the_forecast_is_read(root):
    """Later rows, results known or written later, and results inside the 24 h bound change nothing; what was there before does."""
    def read(extra):
        with closing(fc.connect('tennis')) as c, closing(ts.history_store(root / 'tennis')) as h:
            c.execute('DELETE FROM forecasts'); c.execute('DELETE FROM reviews'); h.execute('DELETE FROM results'); h.execute('DELETE FROM position')
            h.commit()
            f = add(c, 0, base())
            for i, (r, written) in enumerate(extra, 1):
                add(c, i, r, written)
            c.commit()
            assert ts.sync(c, h, 60)
            return ts.features(ts._row(f), ts.match_rows(c, {('atp', 'm')})['m'], ts.past_results(h, {('a', 'games_won', 'set1')}).get(('a', 'games_won', 'set1'), []))
    old = dict(event='m0', start='2026-11-10T10:00:00Z', made_at='2026-11-10T01:00:00Z', actual=6., outcome='over')
    none = read([])
    assert none['ophas'] == none['lhn'] == none['move'] == 0 and none['h5'] == none['ha'] == 0
    future = [(base(player='b', made_at=LATER), None), (base(line=5.5, made_at=LATER, letter_basis=ts.ALTERNATE), None),
              (base(platform='prizepicks', made_at=LATER, line=5.5), None), (base(stat='sets_won', scope='full_game', made_at=LATER), None),
              (base(**old, known_at='2026-11-17T00:00:00Z'), None),                                # known 23 h before
              (base(**{**old, 'event': 'm1'}, known_at='2026-11-10T14:00:00Z'), '2026-11-18T01:00:00Z'),   # written after
              (base(**{**old, 'event': 'm'}, known_at='2026-11-10T14:00:00Z'), None)]              # this match
    assert read(future) == none
    before = read([(base(player='b', line=5.5, made_at='2026-11-17T22:00:00Z'), None), (base(line=3.5, made_at='2026-11-17T21:00:00Z'), None),
                   (base(**old, known_at='2026-11-10T14:00:00Z'), None)])
    assert before['ophas'] == 1 and before['opl'] > 0 and before['move'] > 0 and before['lhn'] > 0 and before['ha'] > 0


# ------------------------------------------------------------------------------------------------ publish()
def slate(monkeypatch):
    """Two players of one match, both apps, plus a one-sided line."""
    offers, players = [], {}
    for i, (who, app, stat, scope, line, sides) in enumerate([
            ('1', 'underdog', 'games_won', 'set1', 4.5, ('over', 'under')), ('2', 'underdog', 'games_won', 'set1', 2.5, ('over', 'under')),
            ('1', 'prizepicks', 'games_won', 'set1', 2.5, ('over', 'under')), ('2', 'underdog', 'games_played', 'set1', 8.5, ('over', 'under')),
            ('1', 'underdog', 'games_played', 'set1', 9.5, ('over',))]):
        o, f = fixture('tennis')
        o.update(platform=app, offer_id=f'o{i}', stat=stat, scope=scope, line=line, player_id='native:' + who,
                 variant='standard' if app == 'prizepicks' else 'balanced', sides={s: {'multiplier': .9} if app == 'underdog' else {} for s in sides})
        f['identity'].update(player_id='tennis:player:' + who)
        if stat == 'games_played':
            for g in f['games']:
                g['value'] += 5
        offers.append(o)
        players[research.key(o)] = f
    monkeypatch.setattr(board, 'board', lambda req: (200, {'offers': copy.deepcopy(offers)}))
    monkeypatch.setattr(research, 'saved', lambda sport: {'players': copy.deepcopy(players)})
    return offers


def published(root):
    return json.loads((root / 'tennis/forecasts.json').read_text(encoding='utf-8'))


def stored(root):
    with closing(fc.connect('tennis')) as c:
        return {r['id']: json.loads(r['payload']) for r in c.execute('SELECT id,payload FROM forecasts ORDER BY rowid')}


def run(root, monkeypatch, flag, now=NOW):
    monkeypatch.setenv('SCOUT_TENNIS_SIDES', flag)
    out = fc.publish('tennis', now=now)
    assert not [k for k in out['pending'] if k.startswith('sides_error')], out
    return out, published(root), stored(root)


def without_hook(root, monkeypatch, now=NOW):
    """publish() as it was: the hook's two calls do nothing."""
    with monkeypatch.context() as m:
        m.setattr(ts, 'second_pass', lambda fc_, c, entries, *a: entries)
        m.setattr(ts, 'current_mode', lambda entries, m=None: entries)
        return fc.publish('tennis', now=now), (root / 'tennis/forecasts.json').read_bytes(), stored(root)


@pytest.mark.parametrize('flag', ['0', 'off', 'C9'])
def test_flag_off_is_byte_identical(root, monkeypatch, flag):
    slate(monkeypatch)
    want = without_hook(root, monkeypatch)
    for p in (root / 'tennis').glob('*'):
        p.unlink()
    out, _, rows = run(root, monkeypatch, flag)
    assert (out, (root / 'tennis/forecasts.json').read_bytes(), rows) == want
    assert not (root / 'tennis' / ts.HISTORY_DB).exists()


def test_shadow_changes_no_member_field_and_is_fixed_at_issue(root, monkeypatch):
    slate(monkeypatch)
    _, member, plain = without_hook(root, monkeypatch)
    for p in (root / 'tennis').glob('*'):
        p.unlink()
    out, _, rows = run(root, monkeypatch, 'shadow')
    assert (root / 'tennis/forecasts.json').read_bytes() == member
    assert {k: {a: b for a, b in f.items() if a != ts.RECORD} for k, f in rows.items()} == plain
    records = [f.get(ts.RECORD) for f in rows.values()]
    assert out['pending']['sides_recorded'] == 4 and sum(r is None for r in records) == 1      # the one-sided line
    for f in rows.values():
        r = f.get(ts.RECORD)
        if r:
            assert r['version'] == ts.VERSION and r['live'] == pytest.approx(f['p_over'] / (f['p_over'] + f['p_under']))
            assert ts.logit(r['c6']) == pytest.approx((ts.logit(r['c3']) + ts.logit(r['live'])) / 2)
            assert r['payout'] == ({'over': .9, 'under': .9} if f['platform'] == 'underdog' else {'over': None, 'under': None})
            assert len(fc.encode(r)) <= fc.SLIM_KEEP_BYTES
            assert fc.slim(f, 'part.jsonl.xz')[ts.RECORD] == r                                 # kept when the row is slimmed
            assert f['id'] == fc.digest({k: v for k, v in f.items() if k not in ('id', 'made_at', ts.RECORD, 'offered_payout')})
    assert run(root, monkeypatch, 'shadow', LATER)[2] == rows                                  # a later run rewrites nothing
    assert run(root, monkeypatch, '0', LATER)[1]['forecasts'] == json.loads(member)['forecasts']


@pytest.mark.parametrize('flag', ['c6', 'c3'])
def test_serving(root, monkeypatch, flag):
    """The new chance is the forecast's chance before px-1 and the holds; the live values stay beside it; turning it off restores them."""
    slate(monkeypatch)
    want = {'c': 0.}
    monkeypatch.setattr(ts, 'chances', lambda art, x, g: (want['c'], want['c']))
    _, live, plain = without_hook(root, monkeypatch)
    live = json.loads(live)['forecasts']
    for p in (root / 'tennis').glob('*'):
        p.unlink()
    want['c'] = .62
    out, doc, rows = run(root, monkeypatch, flag)
    doc = doc['forecasts']
    assert set(doc) == set(live)                                                               # tennis-live-1222: every line stays
    other = 0
    for f in rows.values():
        was = plain[f['id']]
        if ts.RECORD not in f:
            assert f == was
            continue
        assert f['side'] == 'over' and f['p_side'] == .62 and ts.live_view({k: v for k, v in f.items() if k != ts.RECORD}) == was
        other += board_view.lean_of(.62, .38, f['projection'], f['line']) != 'over'            # projection on the other side: lettered too
        assert f['grade'] and f['offered_payout']['side'] == 'over'
        assert len(fc.encode(f[ts.LIVE])) <= fc.SLIM_KEEP_BYTES
    assert other
    for k, f in doc.items():
        if f.get('px'):
            assert f['px'] == ts.MARK + flag and f['grade'] and f['p_side'] == .62 and ts.RECORD not in f and 'inputs' not in f
            assert expansion_px.correct(f, lambda p: 1 / 0) is f                               # px-1 never runs on it
            assert not expansion_reliability.applies(f)
            assert expansion_reliability.applies({**f, 'p_side': .86}) and (                   # 85% and 65% holds unchanged
                f['platform'] != 'underdog' or expansion_reliability.applies({**f, 'p_side': .66}))
    assert any(f.get('px') for f in doc.values())
    # the settlement store and the member record read the side members saw
    f = next(f for f in rows.values() if f.get('px') and f['grade'])
    with closing(fc.connect('tennis')) as c:
        from sports import expansion_review_worker as worker
        worker._write(c, f, LATER, f['line'] + 1, ['r'], LATER)
        c.commit()
        assert json.loads(c.execute('SELECT payload FROM reviews').fetchone()[0])['won'] is True
    assert settle.results('tennis', [f['id']])[f['id']]['side'] == 'over'
    # another mode, or off: members are back on the live values at once
    assert run(root, monkeypatch, '0', LATER)[1]['forecasts'] == live
    assert run(root, monkeypatch, flag, LATER)[1]['forecasts'] == doc


def test_a_served_row_is_an_input_at_its_live_chance(root, monkeypatch):
    """Player 1 issued under the mode, the opponent in a later run: the opponent's inputs are the same as in shadow."""
    offers = slate(monkeypatch)
    got = {}
    for flag in ('shadow', 'c6', 'c3'):
        for p in (root / 'tennis').glob('*'):
            p.unlink()
        for now, part in ((NOW, [0, 2]), (LATER, [0, 1, 2, 3])):
            monkeypatch.setattr(board, 'board', lambda req, part=part: (200, {'offers': [copy.deepcopy(offers[i]) for i in part]}))
            rows = run(root, monkeypatch, flag, now)[2]
        got[flag] = [f[ts.RECORD]['x'] for f in rows.values() if f['made_at'] == LATER]
        assert any(ts.LIVE in f for f in rows.values()) == (flag != 'shadow')
    assert len(got['shadow']) == 2 and dict(zip(ts.INPUTS, got['shadow'][0]))['ophas'] == 1
    assert got['c6'] == got['c3'] == got['shadow']


def test_carried_entries_follow_the_flag(root, monkeypatch):
    """A run cut by its budget republishes earlier entries: never a served chance under another mode."""
    slate(monkeypatch)
    live = json.loads(without_hook(root, monkeypatch)[1])['forecasts']
    for p in (root / 'tennis').glob('*'):
        p.unlink()
    monkeypatch.setattr(ts, 'chances', lambda *a: (.62, .62))
    served = run(root, monkeypatch, 'c6')[1]['forecasts']
    assert any(f.get('px') for f in served.values())
    monkeypatch.setenv('SCOUT_TENNIS_SIDES', '0')
    assert fc.publish('tennis', now=LATER, budget_s=-1)['pending']['carried'] == len(served)
    assert published(root)['forecasts'] == {k: live[k] for k in served}


def test_regrade_at_the_live_chance_is_the_live_forecast(root):
    """The letter rules are make_forecast's own: at its own chance nothing moves."""
    rnd, n = random.Random(1217), 0
    for i in range(250):
        o, facts = fixture('tennis')
        games = rnd.choice((3, 6, 10))
        facts['games'] = facts['games'][:games]
        for g in facts['games']:
            g['value'] = rnd.randint(1, 7)
        o.update(line=rnd.choice((2.5, 3.5, 4.5, 5.5, 5)), platform=rnd.choice(('underdog', 'prizepicks')))
        o['sides'] = {s: {'multiplier': rnd.choice((.6, .9, 1, 1.3))} if o['platform'] == 'underdog' else {} for s in ('over', 'under')}
        o['variant'] = 'balanced' if o['platform'] == 'underdog' else 'standard'
        f, _ = fc.make_forecast(o, facts, NOW)
        got = ts.regrade(fc, o, facts, f, ts.over(f))
        for k in ('p_over', 'p_under', 'p_side'):
            assert got.pop(k) == pytest.approx(f.pop(k))
        assert got == f
        n += f['grade'] not in (None, 'Lean')
    assert n > 20


@pytest.mark.parametrize('flag', ['shadow', 'c6'])
@pytest.mark.parametrize('broken', ['missing', 'edited', 'raises'])
def test_a_broken_model_keeps_the_live_values(root, monkeypatch, tmp_path, flag, broken):
    slate(monkeypatch)
    _, member, plain = without_hook(root, monkeypatch)
    for p in (root / 'tennis').glob('*'):
        p.unlink()
    bad = tmp_path / 'a.json'
    if broken == 'edited':
        bad.write_bytes(ts.ARTIFACT.read_bytes().replace(b'"fitted_rows": 5466', b'"fitted_rows": 5467'))
    if broken == 'raises':
        monkeypatch.setattr(ts, 'features', lambda *a: 1 / 0)
    else:
        monkeypatch.setattr(ts, 'ARTIFACT', bad)
    monkeypatch.setenv('SCOUT_TENNIS_SIDES', flag)
    out = fc.publish('tennis', now=NOW)
    assert out['pending'].get('sides_artifact') or out['pending'].get('sides_error_ZeroDivisionError')
    assert (root / 'tennis/forecasts.json').read_bytes() == member and stored(root) == plain


def test_no_record_until_the_history_is_read_and_slimmed_rows_still_count(root, monkeypatch):
    """The first runs read past reviews in slices; a forecast issued meanwhile keeps the live chance. Slimmed rows keep their result."""
    with closing(fc.connect('tennis')) as c:
        f = add(c, 0, base(event='m0', player='tennis:player:1', start='2026-11-10T10:00:00Z', made_at='2026-11-10T01:00:00Z', actual=6.,
                           outcome='over', known_at='2026-11-10T14:00:00Z'))
        f.update(inputs=['x' * 5000], offer_id='1', offer_revision='1', grade='A', history_scope='set1', sport='tennis')
        c.execute('UPDATE forecasts SET payload=? WHERE id=?', (fc.encode(fc.slim(f, 'part.xz')), f['id']))
        c.commit()
    slate(monkeypatch)
    monkeypatch.setattr(ts.sync, '__defaults__', (-1,))
    out, _, rows = run(root, monkeypatch, 'shadow')
    assert out['pending']['sides_history_building'] == 4 and not any(ts.RECORD in r for r in rows.values())
    monkeypatch.setattr(ts.sync, '__defaults__', (5,))
    for p in (root / 'tennis').glob('forecasts.json'):
        p.unlink()
    with closing(fc.connect('tennis')) as c:
        c.execute("DELETE FROM forecasts WHERE id<>'f0'")
        c.commit()
    _, _, rows = run(root, monkeypatch, 'shadow')
    lhn = [dict(zip(ts.INPUTS, r[ts.RECORD]['x']))['lhn'] for r in rows.values() if ts.RECORD in r]
    assert sorted(lhn) == [0, 0, pytest.approx(.69315), pytest.approx(.69315)]      # both apps' line of the player with one result


def test_a_result_taken_back_by_a_later_review_is_removed(root):
    key = ('a', 'games_won', 'set1')
    with closing(fc.connect('tennis')) as c, closing(ts.history_store(root / 'tennis')) as h:
        add(c, 0, base(actual=6., outcome='over', known_at='2026-11-19T14:00:00Z'))
        assert ts.sync(c, h, 5) and len(ts.past_results(h, {key})[key]) == 1
        c.execute('INSERT INTO reviews VALUES (?,?,?,?)', ('late', 'f0', '2026-11-20T00:00:00Z', fc.encode({'actual': None, 'outcome': None, 'known_at': '2026-11-20T00:00:00Z'})))
        assert ts.sync(c, h, 5) and ts.past_results(h, {key}) == {}


def test_soccer_never_enters(root, monkeypatch):
    offer, facts = fixture('soccer')
    monkeypatch.setattr(board, 'board', lambda req: (200, {'offers': [offer]}))
    monkeypatch.setattr(research, 'saved', lambda s: {'players': {research.key(offer): facts}})
    monkeypatch.setattr(ts, 'second_pass', lambda *a: 1 / 0)
    monkeypatch.setattr(ts, 'current_mode', lambda *a: 1 / 0)
    monkeypatch.setenv('SCOUT_TENNIS_SIDES', 'c6')
    assert fc.publish('soccer', now=NOW)['published'] == 1


def test_hidden_recording_is_the_default_and_zero_turns_it_off(monkeypatch):
    for value, want in ((None, 'shadow'), ('', 'shadow'), ('0', ''), ('off', ''), ('c6', 'c6'), ('shadow', 'shadow')):
        monkeypatch.delenv('SCOUT_TENNIS_SIDES', raising=False)
        if value is not None:
            monkeypatch.setenv('SCOUT_TENNIS_SIDES', value)
        assert ts.mode() == want


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
