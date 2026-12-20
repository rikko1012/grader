"""soccer-subvoid-1220: a substitute who CAME ON (starter False, subbedIn True, appearances 1) of a squad with its real
lineup (exactly 11 explicit starters) is void on PrizePicks and Underdog (both publish a start rule for soccer). His real
stats are stored exactly as before; only the settlement outcome changes. Rollback SOCCER_SUBVOID_1220=0."""
from contextlib import closing
import json

import pytest

from sports import soccer_subvoid as subvoid, expansion_forecasts as model, expansion_review_worker as worker, expansion_settle as es, store
from sports.contracts import Event, StatObservation
from sports.expansion import isolated_database
from sports.expansion_soccer import APPEARANCE_STAT, SUB_STAT, parse_summary

NOW = '2026-11-17T12:00:00Z'
KNOWN = '2026-11-18T20:00:00Z'
EID = 'soccer:espn:eng.1:1:1'
SUB, STARTER, UNUSED = ('soccer:player:espn:' + p for p in ('sub', 's0', 'u1'))


@pytest.fixture(autouse=True)
def _flags(monkeypatch):
    for k in ('SOCCER_SUBVOID_1220', 'SOCCER_DNP_VOID', 'SOCCER_FM_ZERO_SETTLE', 'SOCCER_TENNIS_SETTLE_ROTATION'):
        monkeypatch.delenv(k, raising=False)


def _squad(starters=11):
    """ESPN summary shape (eng.1 401879234 field values): starters, one used sub (2 shots), one unused sub."""
    def row(pid, starter, sub, apps, shots):
        return {'athlete': {'id': pid, 'displayName': pid}, 'starter': starter, 'subbedIn': sub,
                'stats': [{'name': 'appearances', 'value': apps}, {'name': 'totalShots', 'value': shots}]}
    players = [row(f's{i}', i < starters, i >= starters, 1, 1) for i in range(11)]
    players += [row('sub', False, True, 1, 2), row('u1', False, False, 0, 0)]
    return {'header': {'id': '1', 'competitions': [{'id': '1', 'status': {'period': 2, 'type': {'completed': True,
            'name': 'STATUS_FULL_TIME'}}, 'competitors': [{'id': 'a', 'type': 'team'}, {'id': 'b', 'type': 'team'}]}]},
            'rosters': [{'team': {'id': 'a'}, 'roster': players}]}


def _stats(body):
    return [r for r in parse_summary(body, 'eng.1', '1', NOW).records if isinstance(r, StatObservation)]


def _store(tmp_path, monkeypatch, body=None):
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path))
    with closing(store.connect(isolated_database(tmp_path, 'eng.1'))) as c:
        got = store.put_many(c, [Event(EID, 'soccer', 2026, 'unknown', None, None, '2026-11-18T15:00:00Z', 'espn',
                                       status='final', observed_at=KNOWN, known_at=KNOWN),
                                 *parse_summary(body or _squad(), 'eng.1', '1', KNOWN).records])
        assert not got.get('quarantined', 0), got


def _forecast(fid, pid=SUB, platform='prizepicks', **kw):
    f = {'id': fid, 'stat': 'shots', 'history_scope': 'regulation', 'scope': 'full_game', 'line': 1.5, 'side': 'under',
         'projection': 1.2, 'platform': platform, 'identity': {'player_id': pid, 'competition': 'eng.1', 'event_id': EID},
         **kw}
    with closing(model.connect('soccer')) as c:
        c.execute('INSERT INTO forecasts VALUES (?,?,?,?,?,?)', (fid, 'k' + fid, 'eng.1', EID, '2026-11-18T15:00:00Z',
                                                                  json.dumps(f)))
        c.commit()
    return f


def _reviews(fid):
    with closing(model.connect('soccer')) as c:
        return [json.loads(r[0]) for r in c.execute('SELECT payload FROM reviews WHERE forecast_id=? ORDER BY rowid', (fid,))]


# ---------------------------------------------------------------- parse_summary

def test_used_sub_keeps_his_real_stats_and_gets_one_marker():
    rows = _stats(_squad())
    sub = [(r.stat, r.value, r.participation) for r in rows if r.participant_id == SUB]
    assert ('shots', 2.0, 'played') in sub                       # real stats stored as before
    assert [x for x in sub if x[0] == SUB_STAT] == [(SUB_STAT, 0.0, 'did_not_play')]
    marker = next(r for r in rows if r.stat == SUB_STAT)
    assert not marker.validate() and marker.final
    # starters: no marker; the unused sub keeps only his own did-not-play marker
    assert not [r for r in rows if r.stat == SUB_STAT and r.participant_id != SUB]
    assert [(r.stat, r.participation) for r in rows if r.participant_id == UNUSED] == [(APPEARANCE_STAT, 'did_not_play')]
    # no real stat key carries a did-not-play row (history / projection readers never see a marker)
    assert all(r.participation == 'played' for r in rows if r.stat not in (APPEARANCE_STAT, SUB_STAT))


def test_no_marker_without_a_real_lineup_of_eleven_starters():
    rows = _stats(_squad(starters=10))                           # s10 is listed as a sub who came on: no lineup
    assert not [r for r in rows if r.stat in (SUB_STAT, APPEARANCE_STAT)]


def test_flag_off_parse_is_the_previous_output(monkeypatch):
    on = _stats(_squad())
    monkeypatch.setenv('SOCCER_SUBVOID_1220', '0')
    off = _stats(_squad())
    assert off == [r for r in on if r.stat != SUB_STAT]


# ---------------------------------------------------------------- settlement

def test_sub_who_came_on_is_void_and_a_starter_settles_normally(tmp_path, monkeypatch):
    _store(tmp_path, monkeypatch)
    _forecast('pp_sub')
    _forecast('ud_sub', platform='underdog', side='over')
    _forecast('cm_sub', component_model='goals_assists', stat='goals_assists')
    _forecast('pp_starter', pid=STARTER)
    _forecast('other_sub', platform='kalshi')                    # no start rule on file for it: graded as before
    assert worker.settle('soccer', now='2026-11-19T00:00:00Z')['added'] == 5
    got = es.results('soccer', ['pp_sub', 'ud_sub', 'cm_sub', 'pp_starter', 'other_sub'])
    for k in ('pp_sub', 'ud_sub', 'cm_sub'):
        assert got[k]['void'] is True and got[k]['actual'] is None, k
        assert _reviews(k)[-1]['void_rule'] == subvoid.SUB_RULE and _reviews(k)[-1]['outcome'] is None
    assert got['pp_starter'] == {**got['pp_starter'], 'void': False, 'actual': 1.0}
    assert got['other_sub']['void'] is False and got['other_sub']['actual'] == 2.0
    assert worker.settle('soccer', now='2026-11-19T01:00:00Z')['added'] == 0      # once only


def test_unused_sub_still_voids_as_before(tmp_path, monkeypatch):
    _store(tmp_path, monkeypatch)
    _forecast('pp_unused', pid=UNUSED)
    assert worker.settle('soccer', now='2026-11-19T00:00:00Z')['added'] == 1
    assert es.results('soccer', ['pp_unused'])['pp_unused']['void'] is True
    assert 'void_rule' not in _reviews('pp_unused')[-1]


def test_roster_without_eleven_starters_settles_the_sub_at_his_stats(tmp_path, monkeypatch):
    _store(tmp_path, monkeypatch, _squad(starters=10))
    _forecast('pp_sub')
    assert worker.settle('soccer', now='2026-11-19T00:00:00Z')['added'] == 1
    assert es.results('soccer', ['pp_sub'])['pp_sub'] == {**es.results('soccer', ['pp_sub'])['pp_sub'],
                                                          'void': False, 'actual': 2.0}


def test_flag_off_settles_the_sub_at_his_stats(tmp_path, monkeypatch):
    _store(tmp_path, monkeypatch)                                # markers already stored while the flag was on
    monkeypatch.setenv('SOCCER_SUBVOID_1220', '0')
    _forecast('pp_sub')
    assert worker.settle('soccer', now='2026-11-19T00:00:00Z')['added'] == 1
    got = es.results('soccer', ['pp_sub'])['pp_sub']
    assert got['void'] is False and got['actual'] == 2.0
    assert _reviews('pp_sub')[-1]['outcome'] == 'over'


def test_rollback_and_reenable_append_superseding_reviews(tmp_path, monkeypatch):
    """A line graded before the release, voided after it, released by the rollback, voided again: each flip is a new
    review (never deleted), the latest always matches the flag, and a repeat visit adds nothing."""
    _store(tmp_path, monkeypatch)
    _forecast('pp_sub')
    monkeypatch.setenv('SOCCER_SUBVOID_1220', '0')
    assert worker.settle('soccer', now='2026-11-19T00:00:00Z')['added'] == 1          # the pre-release grade
    monkeypatch.setenv('SOCCER_SUBVOID_1220', '1')
    assert worker.settle('soccer', now='2026-11-19T01:00:00Z')['added'] == 1
    assert es.results('soccer', ['pp_sub'])['pp_sub']['void'] is True
    monkeypatch.setenv('SOCCER_SUBVOID_1220', '0')
    assert worker.settle('soccer', now='2026-11-19T02:00:00Z')['added'] == 1          # same result ids as the first grade
    got = es.results('soccer', ['pp_sub'])['pp_sub']
    assert got['void'] is False and got['actual'] == 2.0
    assert worker.settle('soccer', now='2026-11-19T03:00:00Z')['added'] == 0
    monkeypatch.setenv('SOCCER_SUBVOID_1220', '1')
    assert worker.settle('soccer', now='2026-11-19T04:00:00Z')['added'] == 1
    assert es.results('soccer', ['pp_sub'])['pp_sub']['void'] is True
    assert worker.settle('soccer', now='2026-11-19T05:00:00Z')['added'] == 0
    rv = _reviews('pp_sub')
    assert [r['outcome'] for r in rv] == ['over', None, 'over', None]
    assert 'supersedes' not in rv[0] and all(r['supersedes'] for r in rv[1:])


def test_review_worker_applies_the_same_rule(tmp_path, monkeypatch):
    _store(tmp_path, monkeypatch)
    subs = {k: _forecast(k) for k in ('w_sub',)}
    starter = _forecast('w_starter', pid=STARTER)
    with closing(store.connect(isolated_database(tmp_path, 'eng.1'), read_only=True)) as src:
        rows = store._latest_rows(src, 'stat', 'event_id=?', [EID], '2026-11-19T00:00:00Z', 2000)
    by_key = {}
    for row in rows:
        obs = store._rec(row)
        by_key.setdefault((obs.participant_id, obs.stat, obs.scope), []).append((row, obs))
    with closing(model.connect('soccer')) as c:
        assert worker._stat_review(c, subs['w_sub'], by_key, '2026-11-19T00:00:00Z') == 1
        assert worker._stat_review(c, starter, by_key, '2026-11-19T00:00:00Z') == 1
        assert worker._stat_review(c, subs['w_sub'], by_key, '2026-11-19T01:00:00Z') == 0
        c.commit()
    got = es.results('soccer', ['w_sub', 'w_starter'])
    assert got['w_sub']['void'] is True and _reviews('w_sub')[-1]['void_rule'] == subvoid.SUB_RULE
    assert got['w_starter']['void'] is False and got['w_starter']['actual'] == 1.0
    monkeypatch.setenv('SOCCER_SUBVOID_1220', '0')
    with closing(model.connect('soccer')) as c:
        assert worker._stat_review(c, subs['w_sub'], by_key, '2026-11-19T02:00:00Z') == 1
        c.commit()
    assert es.results('soccer', ['w_sub'])['w_sub']['actual'] == 2.0


def test_marker_never_reaches_history_and_the_subs_real_games_stay(tmp_path, monkeypatch):
    from sports import expansion_history as history
    _store(tmp_path, monkeypatch)
    path = isolated_database(tmp_path, 'eng.1')
    sig = history._file_signature(path)
    before = '2026-11-30T00:00:00Z'
    assert history._history(str(path), sig, SUB, SUB_STAT, 'regulation', before) == []
    assert [g['value'] for g in history._history(str(path), sig, SUB, 'shots', 'regulation', before)] == [2.0]


def _add_marker(tmp_path):
    with closing(store.connect(isolated_database(tmp_path, 'eng.1'))) as c:
        store.put_many(c, [r for r in parse_summary(_squad(), 'eng.1', '1', KNOWN).records
                           if isinstance(r, StatObservation) and r.stat == SUB_STAT])


def test_worker_settle_flips_a_graded_line_on_deploy_and_back_on_rollback(tmp_path, monkeypatch):
    """Production path (expansion_review_worker.settle): a line graded before the marker existed becomes void once the
    re-read summary stores the marker; =0 with the store untouched brings the grade back as the latest review."""
    monkeypatch.setenv('SOCCER_SUBVOID_1220', '0')
    _store(tmp_path, monkeypatch)                                # summary read before deploy: no marker
    monkeypatch.delenv('SOCCER_SUBVOID_1220')
    _forecast('pp_sub')
    _forecast('pp_starter', pid=STARTER)
    assert worker.settle('soccer', now='2026-11-19T00:00:00Z')['added'] == 2
    assert es.results('soccer', ['pp_sub'])['pp_sub']['actual'] == 2.0
    _add_marker(tmp_path)                                        # the summary is re-read after deploy
    assert worker.settle('soccer', now='2026-11-19T06:00:00Z')['added'] == 1
    assert es.results('soccer', ['pp_sub'])['pp_sub']['void'] is True
    assert es.results('soccer', ['pp_starter'])['pp_starter']['actual'] == 1.0
    monkeypatch.setenv('SOCCER_SUBVOID_1220', '0')
    assert worker.settle('soccer', now='2026-11-19T12:00:00Z')['added'] == 1
    got = es.results('soccer', ['pp_sub'])['pp_sub']
    assert got['void'] is False and got['actual'] == 2.0
    assert worker.settle('soccer', now='2026-11-19T18:00:00Z')['added'] == 0
