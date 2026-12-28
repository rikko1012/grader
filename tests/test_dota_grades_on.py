"""dota-grades-on-1211: owner order 2026-12-11 "Turn on grades" (after the DOTA-REL-1 look did not pass) and "Wire into it".

SCOUT_DOTA_GRADES_OWNER_ON=<exact model_version> letters that cohort through the shared gradecore.policy (unchanged); unset or any
other value is today's board byte for byte. Lettered / Lean rows read like the other esports rows (scout side, chance, letter,
stake) and settleable ones are slip legs: recheck, track, Auto-build and settlement from stored DLTV results by the release
check's own rules (dota_release_export.result_rows + gradecore.dota_settlement)."""
import copy
import importlib.util
import json
import sqlite3
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import dota_estimates as est
import dota_forecast_worker as w
import dota_history
import dota_release_export
import dota_underdog as du
import slip_quality as sq
import workspace_api
import workspace_dota as d
from gradecore import dota_policy, policy
from tests.test_dota_forecast_show import EXPLANATION, build_with, journal, loaded_index, show  # noqa: F401 (fixtures)
from tests.test_workspace_dota_ud import history_rows, isolated, join_ud_threads, ud_loaded  # noqa: F401 (autouse fixture)

OWNER = dota_policy.OWNER_ENV
MAIN = Path(__file__).parent / 'fixtures' / 'dota_main_7acd77d9'


def mv():
    return w.model_version()


# ------------------------------------------------------------------------------------------------------- the policy

def test_override_covers_every_named_version_and_off_means_off():
    args = (0.62, 0.38, 0.0, ('over', 'under'), 'underdog')
    off = dota_policy.grade(*args, 'cohort-x', env={})
    assert off['letters'] is False and off['letter'] is None and off['stake_units'] == 0.0 and off['label'] == 'Model estimate'
    assert off['explanation'] == EXPLANATION and off['slip_ok'] is False and 'override' not in off
    # owner 2026-12-22: a new model version is graded at once, whatever version the switch was set for
    for flag in ('cohort-x', 'cohort-y', '1'):
        assert dota_policy.grade(*args, 'cohort-x', env={OWNER: flag})['letter'] is not None
    # off, an empty value or a forecast without a model version never letters
    for env, version in (({OWNER: '0'}, 'cohort-x'), ({OWNER: 'off'}, 'cohort-x'), ({OWNER: ''}, 'cohort-x'), ({OWNER: ' '}, ''),
                         ({OWNER: ''}, ''), ({OWNER: '1'}, '')):
        assert dota_policy.grade(*args, version, env=env) == dota_policy.grade(*args, version, env={})
        assert dota_policy.status(None, version, env)['letters'] is False
    # the promotion path is unchanged: the flag alone is still no letter
    assert dota_policy.grade(*args, 'cohort-x', env={dota_policy.PROMOTE_ENV: 'cohort-x'})['letters'] is False


@pytest.mark.parametrize('po,book', [(0.62, 'underdog'), (0.75, 'underdog'), (0.70, 'prizepicks'), (0.52, 'prizepicks'), (0.30, 'underdog')])
def test_override_letter_and_stake_come_from_the_shared_policy(po, book):
    g = dota_policy.grade(po, 1 - po, 0.0, ('over', 'under'), book, 'cohort-x', env={OWNER: 'cohort-x'})
    ref = policy.grade_offer(po, 1 - po, ('over', 'under'), book)
    assert g['letters'] is True and g['override'] == 'owner' and g['withheld'] == []
    assert g['letter'] == ref['grade'].letter and g['stake_units'] == ref['grade'].stake_units
    assert g['chosen_side'] == ref['chosen_side'] and g['chosen_p'] == ref['chosen_p'] and g['label'] == ref['label']
    assert dota_policy.status(None, 'cohort-x', {OWNER: 'cohort-x'}) == {'policy': dota_policy.POLICY, 'letters': True,
                                                                          'reasons': [], 'override': 'owner'}


def test_override_also_covers_an_a1_artifact_cohort():
    art = {'schema': dota_policy.A1_SCHEMA}               # a c2 look file that does not pass
    assert dota_policy.grade(0.7, 0.3, 0, ('over',), 'underdog', 'c2', artifact=art, env={}, cell=('underdog', 'kills', 'maps_1_2'))['letters'] is False
    g = dota_policy.grade(0.7, 0.3, 0, ('over',), 'underdog', 'c2', artifact=art, env={OWNER: 'c2'}, cell=('underdog', 'kills', 'maps_1_2'))
    assert g['letters'] is True and g['letter'] == policy.grade_offer(0.7, 0.3, ('over',), 'underdog')['grade'].letter


# ------------------------------------------------------------------------------------------------------- rollback

def _load_main(name, file):
    spec = importlib.util.spec_from_file_location(name, MAIN / file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _board_and_cards(monkeypatch, mod, emod, show, body):
    """The member board body and every card with one (workspace_dota, dota_estimates) pair installed as the live modules."""
    keep = sys.modules.get('workspace_dota'), sys.modules.get('dota_estimates')
    sys.modules['workspace_dota'], sys.modules['dota_estimates'] = mod, emod
    try:
        index, stats = emod.load(show['dir'] / 'forecasts.db')
        assert stats['errors'] == 0
        monkeypatch.setattr(emod, 'current', lambda now=None: (index, False))
        monkeypatch.setattr(dota_history, 'board', lambda max_age=0: (_ for _ in ()).throw(OSError('pp down')))
        monkeypatch.setattr(dota_history, 'read', lambda rows: {})
        mod.reset()
        ud_loaded(copy.deepcopy(body))
        st, raw = mod._build()
        join_ud_threads()
        cards = {}
        for r in json.loads(raw)['records']:
            cards[r['offer']['offer_id']] = json.dumps(mod.line_doc(None, 'dota', r['offer']['platform'], r['offer']['offer_id']),
                                                       sort_keys=True, default=str)
        return raw, cards
    finally:
        sys.modules['workspace_dota'], sys.modules['dota_estimates'] = keep


@pytest.mark.parametrize('flag', [None, '0', 'off'])
def test_rollback_unset_or_zero_is_byte_identical_to_main(show, monkeypatch, flag):
    T = time.time()
    monkeypatch.setattr(time, 'time', lambda: T)
    body = show['body']
    main = _board_and_cards(monkeypatch, _load_main('workspace_dota_main', 'workspace_dota_main.py'),
                            _load_main('dota_estimates_main', 'dota_estimates_main.py'), show, body)
    if flag is None:
        monkeypatch.delenv(OWNER, raising=False)
    else:
        monkeypatch.setenv(OWNER, flag)
    branch = _board_and_cards(monkeypatch, d, est, show, body)
    assert len(json.loads(main[0])['records']) == 2 and all('dota_estimate' in r for r in json.loads(main[0])['records'])
    # dw-1211: the one intended difference - a row with a model estimate and no letter no longer carries the 'Player research'
    # validation label; it names the estimate's own label ('Model estimate'). Everything else byte-identical.
    old, new = '"kind": "history", "label": "Player research"', '"kind": "history", "label": "Model estimate"'
    assert old.encode() in main[0] and old.encode() not in branch[0]
    assert branch[0] == main[0].replace(old.encode(), new.encode())
    assert branch[1] == {k: v.replace(old, new) for k, v in main[1].items()}


# ------------------------------------------------------------------------------------------------------- board and card

def lettered(monkeypatch, show, graded_by='high_score', *, with_history=True):
    """The member board with the owner override on for the live cohort. graded_by: Underdog's appearance_stat.graded_by."""
    monkeypatch.setenv(OWNER, mv())
    body = copy.deepcopy(show['body'])
    for ln in body['over_under_lines']:
        if graded_by is not None:
            ln['over_under']['appearance_stat']['graded_by'] = graded_by
    at = datetime.now(timezone.utc) - timedelta(days=2)
    saved = {str(pid): dict(id=pid, role=1, rows=history_rows(at)) for pid in (11, 12)} if with_history else {}
    monkeypatch.setattr(d, '_ud_saved', lambda *args: (saved, False))
    b = build_with(monkeypatch, body, loaded_index(show))
    return {r['player']['name']: r for r in b['records']}, b


@pytest.mark.parametrize("flag", ["0", "1"])
def test_dated_letter_waits_for_the_actual_log_before_funding(show, monkeypatch, flag):
    monkeypatch.setenv("SCOUT_UNITS_ALL", flag)
    cold, _ = lettered(monkeypatch, show, with_history=False)
    row = cold['11']
    k = ('underdog', row['offer']['offer_id'])
    saved = d._SNAP['estimates'][k]
    assert row['history']['l10'] is None and saved['slip_ok'] and saved['stake_units'] > 0
    status, doc = d.line_doc(None, 'dota', *k)
    assert status == 200
    for rec in (row, doc['record']):
        s = rec['scout']
        assert s['units'] == s['units_model'] == 0 and s['no_stake'] == 'missing_history'
        assert rec['research_only'] and not rec['slip_ok'] and 'sizes_pct' not in rec.get('parity', {})
        assert (s['grade'], s['projection'], s['p_side']) == (saved['letter'], saved['projection'], saved['chosen_p'])
    assert doc['dota']['estimate']['stake_units'] == 0 and not doc['dota']['estimate']['slip_ok']
    assert saved['slip_ok'] and saved['stake_units'] > 0
    warm, _ = lettered(monkeypatch, show)
    assert warm['11']['history']['l10']['n'] == 1 and warm['11']['slip_ok']
    assert warm['11']['scout']['units'] > 0 and warm['11']['scout']['read_rev'] == row['scout']['read_rev']


def test_a_lettered_row_carries_the_scout_grade_like_the_other_esports(show, monkeypatch):
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")  # Legacy comparison only.
    recs, b = lettered(monkeypatch, show)
    con = sqlite3.connect(str(show['dir'] / 'forecasts.db'))
    stored = {json.loads(x)['identity']['player_id']: json.loads(x) for (x,) in con.execute('SELECT body FROM forecasts')}
    con.close()
    for name in ('11', '12'):
        r = recs[name]
        f = stored[r['player']['id']]
        po = f['p_over'] / (f['p_over'] + f['p_under'])
        sides = tuple(s for s in ('over', 'under') if r['offer'][s]['offered'])
        ref = policy.grade_offer(po, 1 - po, sides, 'underdog')
        s = r['scout']
        assert s['side'] == ref['chosen_side'] and s['grade'] == ref['grade'].letter
        assert s['p_side'] == pytest.approx(dota_policy.display_chance(ref['chosen_p']))
        assert s['p_over'] == pytest.approx(dota_policy.display_chance(po)) and s['p_under'] == pytest.approx(dota_policy.display_chance(1 - po))
        assert s['units_model'] == ref['grade'].stake_units and s['units'] >= 0.5          # ua-1: the letter's stake, model's kept
        assert s['hold'] is None and s['read_rev'] == f['id'] and s['model_version'] == mv() and s['projection'] == f['projection']
        assert r['research_only'] is False and r['slip_ok'] is True
        assert r['dota_estimate']['label'] == ref['label'] and r['dota_estimate']['explanation'] == ''
        assert set(r['dota_estimate']) == {'label', 'explanation', 'chances', 'projection', 'median', 'range80', 'p_push', 'p_void', 'made_at'}
    # the Over-only line: Over, the model's own side; one-sided fact, still actionable
    assert recs['11']['scout']['offer_fact'] == {'kind': 'one_sided', 'actionable': True, 'text': 'Only Over offered'}
    # the card: the record's scout, the estimate's letter and stake, no private field
    r = recs['11']
    st, doc = d.line_doc(None, 'dota', 'underdog', r['offer']['offer_id'])
    assert st == 200 and doc['record']['scout']['grade'] == r['scout']['grade']
    e = doc['dota']['estimate']
    assert e['letter'] == r['scout']['grade'] and e['stake_units'] == r['scout']['units_model'] and e['slip_ok'] is True
    assert not set(est._LETTER_KEYS) & set(e) and not {'identity', 'model_version', 'policy'} & set(e)
    assert doc['books'][0]['scout_side'] == 'over' and doc['books'][0]['grade'] == r['scout']['grade']


def test_rows_without_an_estimate_stay_exactly_as_today(show, monkeypatch):
    """A moved line (new revision: no forecast, like a fantasy row) keeps main's row with the override on."""
    monkeypatch.setenv(OWNER, mv())
    body = copy.deepcopy(show['body'])
    for ln in body['over_under_lines']:
        ln['stat_value'] = '9.5'
    b = build_with(monkeypatch, body, loaded_index(show))
    for r in b['records']:
        assert 'dota_estimate' not in r and r['scout']['hold'] == d.HOLD and r['scout']['grade'] is None and r['scout']['side'] is None
        assert r['research_only'] is True and r['slip_ok'] is False


def _forced(recs, p_over):
    """The Over-only '11' row re-graded from an estimate whose model chance of Over is p_over (the shared policy on the offered side)."""
    r = copy.deepcopy(recs['11'])
    for k in ('offer_fact', 'units_model'):
        r['scout'].pop(k, None)
    g = dota_policy.grade(p_over, 1 - p_over, 0.0, ('over',), 'underdog', mv(), env={OWNER: mv()})
    e = {'letter': g['letter'], 'stake_units': g['stake_units'], 'slip_ok': g['slip_ok'], 'chosen_side': g['chosen_side'],
         'chosen_p': dota_policy.display_chance(g['chosen_p']), 'decided': {'over': p_over, 'under': 1 - p_over}, 'forecast_id': 'fc-x',
         'model_version': mv(), 'made_at': '2026-12-11T00:00:00+00:00', 'p_push': 0.0, 'projection': 9.0, 'range80': [4, 15],
         'settle': {'series_id': 900, 'dltv_player_id': 11, 'graded_by': 'high_score', 'stat': 'kills', 'scope': 'maps_1_2', 'scoped_maps': 2}}
    d._graded(r, e)
    return r, g


def test_model_side_not_offered_is_no_pick(show, monkeypatch):
    """MieRo` 11.5 (Underdog, Over only, model 33.4% Over): the shared policy grades the only offered side ("Lean Over"); os-3's
    documented rule for a forced side on a one-sided line (soccer / tennis, model_side_not_offered) applies - never a letter, no
    stake, no slip add; members read "Model: Under 66.6% · only Over offered"."""
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")  # Legacy comparison only.
    recs, _ = lettered(monkeypatch, show)
    r, g = _forced(recs, 0.334)
    assert g['letter'] == 'Lean' and g['chosen_side'] == 'over'                  # never a letter below 50%
    s = r['scout']
    assert s['offer_fact']['kind'] == 'model_side_not_offered' and s['offer_fact']['actionable'] is False
    assert s['units'] is None and s['units_model'] == 0.0 and r['slip_ok'] is False
    now = datetime.now(timezone.utc)
    assert sq.exclusion(r, now) is not None
    assert sq.pool([r], now=now, research_ok=True)[0] == []
    # the same line with the model on Over is a normal, actionable one-sided pick
    ok, _ = _forced(recs, 0.70)
    assert ok['scout']['offer_fact']['kind'] == 'one_sided' and ok['slip_ok'] is True and ok['scout']['grade'] == 'A'


@pytest.mark.parametrize('p_over,book,letter,model,shown', [
    (0.52, 'underdog', 'Lean', 0.0, 0.5),          # Lean: 0U Kelly -> the ua-1 floor
    (0.56, 'underdog', 'B', 0.0, 0.5),             # B under Underdog break-even: 0U Kelly -> the B table stake
    (0.60, 'prizepicks', 'B+', 0.0, 1.0),          # 0U Kelly -> the B+ table stake
    (0.62, 'underdog', 'A-', None, None),          # Kelly above 0: shown as the model's own (cs2_apply / LoL rule)
])
def test_stakes_follow_ua1_like_cs2_and_lol(show, monkeypatch, p_over, book, letter, model, shown):
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")  # Legacy comparison only.
    import units_all
    g = dota_policy.grade(p_over, 1 - p_over, 0.0, ('over', 'under'), book, mv(), env={OWNER: mv()})
    assert g['letter'] == letter
    sc = {'grade': g['letter'], 'units': g['stake_units']}
    units_all.dota_apply(sc)
    assert sc['units_model'] == g['stake_units']
    if model is not None:
        assert g['stake_units'] == model and sc['units'] == shown
    else:
        assert g['stake_units'] > 0 and sc['units'] == g['stake_units']
    assert sc['units'] == units_all.shown(g['stake_units'], g['letter'])     # exactly the shared ua-1 rule
    monkeypatch.setenv('SCOUT_UNITS_ALL', '0')                                # ua-1 rollback: the policy's own stake
    sc = {'grade': g['letter'], 'units': g['stake_units']}
    assert units_all.dota_apply(sc) == {'grade': g['letter'], 'units': g['stake_units']}


def test_underdog_line_without_high_score_grading_is_not_a_slip_leg(show, monkeypatch):
    recs, _ = lettered(monkeypatch, show, graded_by=None)
    assert all(r['scout']['grade'] and r['slip_ok'] is False for r in recs.values())     # letter shown; settlement could never decide it


# ------------------------------------------------------------------------------------------------------- slips

class FakeSource(dota_release_export.DbSource):
    """dota.series / games / game_players as the read-only Postgres session would return them (no network)."""
    def __init__(self, series, games, players):
        self.series_ids, self.t = [], {'series': series, 'games': games, 'game_players': players}

    def table(self, name):
        return [dict(r) for r in self.t[name]]

    def close(self):
        pass


def dltv(start, score=(2, 0), maps=(1, 2), kills=((3, 3), (3, 3)), status='finished', sid=900):
    games = [{'map_id': sid * 10 + m, 'series_id': sid, 'number': m, 'winner_team_id': 1} for m in maps]
    players = []
    for m, ks in zip(maps, kills):
        for i, k in enumerate(ks):
            players.append({'map_id': sid * 10 + m, 'player_id': 11 + i, 'kills': k, 'assists': 1, 'deaths': 1})
        players += [{'map_id': sid * 10 + m, 'player_id': 100 + j, 'kills': 0, 'assists': 0, 'deaths': 0} for j in range(8)]
    return FakeSource([{'series_id': sid, 'status': status, 'started_at': start, 'ended_at': None, 'best_of': 3,
                        'score1': score[0], 'score2': score[1]}], games, players)


def ref(platform='underdog', side='over', line=4.5, graded_by='high_score', player=11, start='2026-12-01T10:00:00+00:00'):
    return {'sport': 'dota', 'forecast_id': f'fc-{platform}-{player}-{line}', 'platform': platform, 'side': side, 'line': line,
            'series_id': 900, 'dltv_player_id': player, 'stat': 'kills', 'scope': 'maps_1_2', 'scoped_maps': 2, 'graded_by': graded_by,
            'start_utc': start}


def due(r):
    return {'settle_key': f"dota|{r['forecast_id']}|{r['platform']}|{r['side']}|{r['line']}", 'start_utc': r['start_utc'], 'ref': r}


def test_settlement_win_loss_and_void_by_the_release_rules():
    start = '2026-12-01T10:05:00+00:00'
    win, loss, under = ref(line=4.5), ref(platform='prizepicks', line=9.5), ref(platform='prizepicks', side='under', line=9.5, player=12)
    tie, nograde = ref(line=6.0, player=12), ref(line=4.5, graded_by=None)
    got = d.settle([due(x) for x in (win, loss, under, tie, nograde)], source=dltv(start))
    res = {k.split('|')[1]: v['result'] for k, v in got.items()}
    assert res == {win['forecast_id']: 'hit', loss['forecast_id']: 'miss', under['forecast_id']: 'hit', tie['forecast_id']: 'void'}
    assert got[due(win)['settle_key']]['actual'] == 6 and got[due(tie)['settle_key']]['actual'] is None
    # a scoped map never played (the series ended 1-0 after one map): void on both apps
    short = dltv(start, score=(1, 0), maps=(1,), kills=((5, 5),))
    got = d.settle([due(ref()), due(ref(platform='prizepicks', line=9.5))], source=short)
    assert sorted(v['result'] for v in got.values()) == ['void', 'void']
    # not finished, or not started yet: no answer (pending), never a loss
    assert d.settle([due(ref())], source=dltv(start, status='live')) == {}
    assert d.settle([due(ref(start='2999-01-01T00:00:00+00:00'))], source=dltv(start)) == {}
    # rescheduled more than 36 h: Underdog voids, PrizePicks has no published rule (pending)
    late = dltv('2026-12-03T10:00:00+00:00')
    got = d.settle([due(ref()), due(ref(platform='prizepicks', line=9.5))], source=late)
    assert [v['result'] for v in got.values()] == ['void'] and next(iter(got)).split('|')[2] == 'underdog'


def test_settle_keys_and_marks_are_stable():
    start = '2026-12-01T10:05:00+00:00'
    a = d.settle([due(ref())], source=dltv(start))
    b = d.settle([due(ref())], source=dltv(start))
    assert [v['mark'] for v in a.values()] == [v['mark'] for v in b.values()]
    assert workspace_api._sources()['dota'].page == workspace_api.LEG_PAGE


def test_pool_takes_a_graded_dota_leg_and_never_a_lean_or_unsettleable_one(show, monkeypatch):
    recs, _ = lettered(monkeypatch, show)
    now = datetime.now(timezone.utc)
    # owner 2026-11-06: a line that offers one side only is never put on a slip by Auto-build
    assert sq.pool([recs['11'], recs['12']], now=now, research_ok=True) == ([], {'side': 1, 'degenerate': 1})
    for r in (recs['11'], recs['12']):
        r['offer']['under'] = dict(r['offer'].get('under') or {}, offered=True)
    legs, why = sq.pool([recs['11'], recs['12']], now=now, research_ok=True)
    # '11' (A+ at the shown chance) is a leg; '12' states 99.9% (degenerate, as every sport)
    assert [l['row_id'] for l in legs] == [recs['11']['offer']['offer_id']] and why == {'degenerate': 1}
    l = legs[0]
    assert l['sport'] == 'dota' and l['side'] == 'over' and l['research'] is False and l['grade'] == recs['11']['scout']['grade']
    lean = copy.deepcopy(recs['11'])
    lean['scout']['grade'] = 'Lean'
    assert sq.exclusion(lean, now) == 'grade'
    assert sq.exclusion(dict(recs['11'], slip_ok=False), now) == 'settle'


# ------------------------------------------------------------------------------------------------------- over HTTP

from tests.test_workspace_all_sports import API, env  # noqa: E402,F401 (env is the fixture)
from tests.test_workspace_api import call  # noqa: E402


def _http_snap(monkeypatch, show):
    """Two lettered Underdog legs in two matches (the real '11' forecast and a copy of it for another player / match)."""
    recs, b = lettered(monkeypatch, show)
    snap = d._SNAP
    r = recs['11']
    e = snap['estimates'][('underdog', r['offer']['offer_id'])]
    r2 = copy.deepcopy(r)
    r2['offer']['offer_id'] = 'e-clone000000000000000000'
    r2['event'].update(id='ud-99', label='Gamma vs Delta', teams=['Gamma', 'Delta'])
    r2['player'].update(id='ud-P99', key='ud-P99', name='Clone', team='Gamma', opponent='Delta')
    r2['key'] = 'clone'
    e2 = copy.deepcopy(e)
    e2['forecast_id'] = 'fc-clone'
    r2['scout']['read_rev'] = 'fc-clone'
    records = [r, r2]
    now = time.time()
    snap = dict(snap, at=now, body=json.dumps(dict(json.loads(snap['body']), records=records)).encode(),
                index={('underdog', x['offer']['offer_id']): x for x in records},
                estimates={('underdog', r['offer']['offer_id']): e, ('underdog', r2['offer']['offer_id']): e2})
    monkeypatch.setattr(d, 'snapshot', lambda srv, sport='dota': snap if sport == 'dota' else None)
    monkeypatch.setattr(d, '_SNAP', snap)
    return records, snap


def wire(r, side):
    p = r['scout']['p_over'] if side == 'over' else r['scout']['p_under']
    return {'id': '|'.join(str(x) for x in (r['sport'], r['event']['id'], r['player']['id'], r['market']['stat'], r['market']['period'],
                                            r['offer']['platform'], side, r['offer']['line'])),
            'sport': r['sport'], 'book': r['offer']['platform'], 'row_id': r['offer']['offer_id'], 'side': side, 'line': r['offer']['line'],
            'rev': r['offer']['revision'], 'read_rev': r['scout']['read_rev'], 'shown_p': p, 'team': r['player']['team'],
            'player': r['player']['name'], 'event': r['event']['id']}


@pytest.mark.parametrize("withdrawn", [False, True], ids=["published", "reset"])
def test_autobuild_recheck_track_and_settle_a_dota_slip(show, env, monkeypatch, withdrawn):
    monkeypatch.setenv('SCOUT_DOTA_ENABLED', '1')
    # Reset first. A real reset removes the published board, and the
    # delivery guard correctly refuses picks from that old snapshot.
    workspace_api.reset()
    records, snap = _http_snap(monkeypatch, show)
    assert d._SNAP is snap
    # these fixture lines offer Over only, which Auto-build leaves out (owner 2026-11-06, the pool test above): read here as two-sided
    real = sq.exclusion
    def both(rec, *a, **k):
        o = rec['offer']
        return real(dict(rec, offer=dict(o, over=dict(o.get('over') or {}, offered=True), under=dict(o.get('under') or {}, offered=True))), *a, **k)
    monkeypatch.setattr(sq, 'exclusion', both)
    if withdrawn:
        workspace_api.reset()
        assert d._SNAP is None
    st, doc = call(env, 'GET', API + 'generate?platform=underdog&type=standard&slips=1&picks=2&sports=dota', user='u1')
    if withdrawn:
        assert st == 503 and doc['code'] == 'lines_changed' and not doc.get('slips')
        return
    assert st == 200 and doc['slips'], doc
    legs_out = doc['slips'][0]['legs']
    assert {l['sport'] for l in legs_out} == {'dota'} and {l['row_id'] for l in legs_out} == {r['offer']['offer_id'] for r in records}
    # the same generate with every sport ticked still finds them (Dota is a slip sport like the others)
    st, doc2 = call(env, 'GET', API + 'generate?platform=underdog&type=standard&slips=1&picks=2&sports=cs2,dota', user='u1')
    assert st == 200, doc2
    legs = [wire(r, 'over') for r in records]
    st, chk = call(env, 'POST', API + 'recheck', {'idem': 'idem-dota-1', 'legs': legs, 'entry_types': {'underdog': 'standard'}}, user='u1')
    assert st == 200, chk
    assert all(chk['legs'][l['id']]['ok'] for l in legs), chk
    assert chk['entries']['underdog']['ok'], chk['entries']
    # an Under on an Over-only line is refused (the offered sides rule)
    st, bad = call(env, 'POST', API + 'recheck', {'idem': 'idem-dota-2', 'legs': [wire(records[0], 'under')]}, user='u1')
    assert st == 200 and any(p['code'] == 'side' for p in bad['legs'][wire(records[0], 'under')['id']]['problems'])
    st, tr = call(env, 'POST', API + 'track', {'idem': 'idem-dota-3', 'legs': legs, 'entry_key': 'underdog', 'entry_type': 'standard'}, user='u1')
    assert st == 200 and tr['ok'], tr
    ids = [rc['id'] for rc in tr['receipts']]
    with workspace_api.store().reader(wait=5.0) as c:
        saved = {r['receipt_id']: dict(r) for r in c.execute(f"SELECT * FROM receipts WHERE receipt_id IN ({','.join('?' * len(ids))})", ids)}
        watch = {r['settle_key']: dict(r) for r in c.execute('SELECT * FROM leg_watch')}
    assert len(saved) == 2
    for rc in saved.values():
        assert rc['sport'] == 'dota' and rc['settle_key'].startswith('dota|') and rc['settle_key'] in watch
        p = json.loads(rc['payload'])
        assert p['grade'] == records[0]['scout']['grade'] and p['on_side'] is True
        ref_ = json.loads(watch[rc['settle_key']]['ref'])
        assert ref_['series_id'] == 900 and ref_['graded_by'] == 'high_score' and ref_['scope'] == 'maps_1_2' and ref_['stat'] == 'kills'
    # the store's own settle pass: started legs settle from the stored DLTV results
    con = sqlite3.connect(workspace_api.store().path)
    con.execute("UPDATE leg_watch SET start_utc = '2026-01-01T00:00:00Z'")
    con.commit()
    con.close()
    monkeypatch.setattr(d, '_source', lambda: dltv('2026-12-11T08:16:42+00:00', kills=((4, 0), (4, 0))))
    out = workspace_api.store().settle_once()
    assert out['first'] == 2, out
    st, m = call(env, 'GET', API + 'mine', user='u1')
    assert st == 200
    got = {x['player']: x['status'] for x in m['receipts']}
    assert got == {'11': 'hit', 'Clone': 'hit'}, got        # both copies read DLTV player 11: 8 kills over 4.5


def test_store_migrates_a_receipts_table_without_dota(tmp_path):
    import workspace_store
    old = workspace_store.RECEIPTS_DDL.replace(",'dota'", "")
    assert "'dota'" not in old and "'tennis'" in old
    path = tmp_path / 'workspace.db'
    con = sqlite3.connect(path)
    con.executescript(old)
    con.execute("INSERT INTO receipts(receipt_id, member, slip_id, leg_no, tracked_at, sport, platform, row_id, offer_rev, side, line, line_type, "
                "forecast_id, match_slug, match_key, nick, prop, scope, payload, settle_key) VALUES('rc-1','m','sl-1',0,'2026-11-01T00:00:00Z','tennis',"
                "'prizepicks','r1','v1','over',20.5,'standard','f1','g1','g1','p1','aces','full_game','{}','tennis|f1|over|20.5')")
    con.commit()
    con.close()
    st = workspace_store.Store(path)
    try:
        with st.reader(wait=5.0) as c:
            assert "'dota'" in c.execute("SELECT sql FROM sqlite_master WHERE name = 'receipts'").fetchone()[0]
            assert [r[0] for r in c.execute('SELECT receipt_id FROM receipts')] == ['rc-1']
    finally:
        st.close()


def test_a_lean_leg_is_added_and_saved_but_never_auto_built(show, env, monkeypatch):
    """The shared policy marks Leans slip_ok (as LoL / CS2 Leans): a member can add one with "+", recheck and track it; Auto-build
    takes letters only (DOTA_GRADES). The other side of a graded line (under 50% by the model) is never a Dota leg."""
    monkeypatch.setenv('SCOUT_DOTA_ENABLED', '1')
    g = dota_policy.grade(0.52, 0.48, 0.0, ('over', 'under'), 'underdog', mv(), env={OWNER: mv()})
    assert g['letter'] == 'Lean' and g['slip_ok'] is True
    records, snap = _http_snap(monkeypatch, show)
    for r in records:
        r['scout']['grade'] = 'Lean'
    for e in snap['estimates'].values():
        e['letter'] = 'Lean'
    workspace_api.reset()
    assert sq.pool(records, now=datetime.now(timezone.utc), research_ok=True)[0] == []
    legs = [wire(r, 'over') for r in records]
    st, chk = call(env, 'POST', API + 'recheck', {'idem': 'idem-dota-lean', 'legs': legs, 'entry_types': {'underdog': 'standard'}}, user='u2')
    assert st == 200 and all(chk['legs'][l['id']]['ok'] for l in legs), chk
    st, tr = call(env, 'POST', API + 'track', {'idem': 'idem-dota-lean-2', 'legs': legs, 'entry_key': 'underdog', 'entry_type': 'standard'}, user='u2')
    assert st == 200 and tr['ok'] and len(tr['receipts']) == 2, tr


def test_off_side_leg_on_a_two_sided_line_is_refused(show, env, monkeypatch):
    monkeypatch.setenv('SCOUT_DOTA_ENABLED', '1')
    records, snap = _http_snap(monkeypatch, show)
    r = records[0]
    r['offer']['under'] = dict(r['offer']['over'], offered=True)       # two-sided copy of the line; Grader's side stays Over
    workspace_api.reset()
    leg = wire(r, 'under')
    st, chk = call(env, 'POST', API + 'recheck', {'idem': 'idem-dota-off', 'legs': [leg]}, user='u3')
    assert st == 200 and any(p['code'] == 'side' for p in chk['legs'][leg['id']]['problems']), chk


def test_settlement_outage_and_missing_game_rows_never_void():
    start = '2026-12-01T10:05:00+00:00'

    class Down(FakeSource):
        def table(self, name):
            raise OSError('postgres down')
    with pytest.raises(OSError):                       # raises: workspace_store.settle_once keeps that sport's legs pending
        d.settle([due(ref())], source=Down([], [], []))
    # the series says 2 maps were played but the scraper has only map 1 so far: no answer (pending), not a void
    lag = dltv(start, maps=(1,), kills=((5, 5),))
    assert d.settle([due(ref())], source=lag) == {}


def test_settle_once_keeps_legs_pending_on_a_source_error(show, env, monkeypatch):
    monkeypatch.setenv('SCOUT_DOTA_ENABLED', '1')
    records, _ = _http_snap(monkeypatch, show)
    workspace_api.reset()
    legs = [wire(r, 'over') for r in records]
    st, tr = call(env, 'POST', API + 'track', {'idem': 'idem-dota-down', 'legs': legs, 'entry_key': 'underdog', 'entry_type': 'standard'}, user='u4')
    assert st == 200 and tr['ok'], tr
    con = sqlite3.connect(workspace_api.store().path)
    con.execute("UPDATE leg_watch SET start_utc = '2026-01-01T00:00:00Z'")
    con.commit()
    con.close()
    monkeypatch.setattr(d, '_source', lambda: (_ for _ in ()).throw(OSError('postgres down')))
    workspace_api.store().settle_once()
    st, m = call(env, 'GET', API + 'mine', user='u4')
    assert st == 200 and {x['status'] for x in m['receipts']} <= {'pending', 'open', 'tracked', None}, m['receipts']


def test_rollback_keeps_tracked_receipts_and_still_settles_them(show, env, monkeypatch):
    """Owner rule: a rollback preserves data. Track two Dota legs with the override on, unset it (the board is today's again, no
    letters), then the store still holds the receipts and their leg refs, and the settle pass still settles them from DLTV."""
    monkeypatch.setenv('SCOUT_DOTA_ENABLED', '1')
    records, _ = _http_snap(monkeypatch, show)
    workspace_api.reset()
    legs = [wire(r, 'over') for r in records]
    st, tr = call(env, 'POST', API + 'track', {'idem': 'idem-dota-rb', 'legs': legs, 'entry_key': 'underdog', 'entry_type': 'standard'}, user='u5')
    assert st == 200 and tr['ok'], tr
    monkeypatch.delenv(OWNER)
    b = build_with(monkeypatch, show['body'], loaded_index(show))       # the rolled-back board: no letters, nothing addable
    assert all(r['scout']['grade'] is None and r['slip_ok'] is False for r in b['records'])
    st, m = call(env, 'GET', API + 'mine', user='u5')
    assert st == 200 and len(m['receipts']) == 2 and {x['player'] for x in m['receipts']} == {'11', 'Clone'}
    con = sqlite3.connect(workspace_api.store().path)
    con.execute("UPDATE leg_watch SET start_utc = '2026-01-01T00:00:00Z'")
    con.commit()
    con.close()
    monkeypatch.setattr(d, '_source', lambda: dltv('2026-12-11T08:16:42+00:00', kills=((1, 0), (1, 0))))
    out = workspace_api.store().settle_once()
    assert out['first'] == 2, out
    st, m = call(env, 'GET', API + 'mine', user='u5')
    assert {x['status'] for x in m['receipts']} == {'miss'}, m['receipts']      # 2 kills under 4.5: both settled, both kept


def test_dw1211_graded_rows_unchanged_and_ungraded_rows_never_say_unpublished(show, monkeypatch):
    """dw-1211: the wording change touches rows with no estimate only. A lettered row keeps hold None and validation live; a row
    on the same board with no forecast (moved line) reads main's 'No forecast', never 'not published' / 'Player research'."""
    recs, b = lettered(monkeypatch, show)
    graded = [r for r in recs.values() if r['scout']['grade']]
    assert graded and all(r['scout']['hold'] is None and r['scout']['validation'] == {'kind': 'live'} for r in graded)
    assert 'not published' not in json.dumps(b) and 'Player research' not in json.dumps(b)
    body = copy.deepcopy(show['body'])
    for ln in body['over_under_lines']:
        ln['stat_value'] = '9.5'
    moved = build_with(monkeypatch, body, loaded_index(show))
    text = json.dumps(moved)
    assert 'not published' not in text and 'Player research' not in text and 'Line available' not in text
    for r in moved['records']:
        assert r['scout']['hold'] == {'short': 'No forecast', 'reason': 'Grader has no forecast for this line.'}
        st, doc = d.line_doc(None, 'dota', r['offer']['platform'], r['offer']['offer_id'])
        assert st == 200 and 'not published' not in json.dumps(doc) and 'Player research' not in json.dumps(doc)


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
