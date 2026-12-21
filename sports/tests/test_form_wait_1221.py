"""A slow cold read may finish under bounded headroom, without old rows."""
from types import SimpleNamespace

import pytest

from sports.new_sports import member, member_research as mr, store
from sports.tests.test_cfb_usage_1217 import build, stamp
from sports.tests.test_nhl_research_1213 import EVENT, OFFER
from sports.tests.test_nhl_window_1213 import IDS, NOW, game


def delayed(monkeypatch, jump, cpu):
    clock = [0.0, 0.0]
    original = mr.identity.resolve

    def resolve(*args, **kw):
        result = original(*args, **kw)
        clock[:] = [jump, cpu]
        return result

    monkeypatch.setattr(mr, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(mr, 'process_time', lambda: clock[1])
    monkeypatch.setattr(mr.identity, 'resolve', resolve)


@pytest.mark.parametrize('jump,cpu,seconds,deadline,finish', [
    (11.5, 2., 60., 42., True),    # wait in a cold read
    (11.5, 2., 60., None, False),  # rollback
    (11.5, 2., 60., 11.5, False),  # shared job reserve
    (11.5, 2., 11.5, 42., False),  # per-sport cutoff
    (11.5, 11., 60., 42., False),  # actual CPU exhaustion
    (17., 2., 60., 42., False),    # no unbounded wait
])
def test_nhl_cold_refresh_preserves_all_clocks(tmp_path, monkeypatch, jump, cpu, seconds, deadline, finish):
    directory = tmp_path / 'nhl'
    store.append(directory/'history.db', [game(p, i) for p in IDS for i in range(6)])
    players = [dict(sport='nhl', id=p, team_id=14, name=f'Rink {i}', observed_at=NOW)
               for i, p in enumerate(IDS)]
    rows = [dict(offer=dict(OFFER, player=x['name'], player_id=f'nhl:underdog:p{i:02}',
                            stat='shots_on_goal', scope='full_game', line=1.5))
            for i, x in enumerate(players)]
    rows[-1].update(forecast={'original': True})
    rows[-2].update(link={'player_id': IDS[0]})  # another player is never substituted
    monkeypatch.setattr(mr.discover, 'load', lambda *a: ([dict(EVENT, observed_at=NOW)], players))
    delayed(monkeypatch, jump, cpu)
    metrics = {}
    got = mr.attach(directory, 'nhl', rows, NOW, 500000, seconds, metrics=metrics, form_deadline=deadline)
    assert got == (28 if finish else 1)
    assert metrics.get('history_wait_rechecked', 0) == (28 if finish else 0)
    assert metrics.get('history_time_deferred', 0) == (0 if finish else 28)
    assert metrics['meetings_deferred'] == 1
    assert rows[-1]['forecast'] == {'original': True}
    assert 'research_log' not in rows[-2]
    for i, row in enumerate(rows[:got]):
        assert row['research_log']['player_id'] == IDS[i]
        assert row['research_log']['point']['n'] == 6
        assert not (row.keys() & {'policy', 'forecast', 'join'})


def test_cfb_keeps_current_only_and_conflicts_still_refused(tmp_path, monkeypatch):
    from sports.new_sports import cfb_window
    doc, _ = build(tmp_path, monkeypatch)
    offer = doc['rows'][0]['offer']
    rows = [dict(offer=dict(offer, offer_id=str(i), line=200 + i/10)) for i in range(400)]
    rows[-1]['link'] = {'event_id': 'cfb:espn:wrong'}
    monkeypatch.setattr(cfb_window, 'prepare', lambda *a: None)
    delayed(monkeypatch, 12., 3.)
    got = mr.attach(tmp_path/'cfb', 'cfb', rows, stamp(0), 4_000_000, 60., form_deadline=42.)
    assert got == 399
    assert 'research_log' not in rows[-1]
    assert all('point' in row['research_log'] for row in rows[:-1])
    assert all('forecast' not in row and 'policy' not in row for row in rows)


@pytest.mark.parametrize('switch', ['0', '1'])
def test_run_shares_one_early_deadline_between_sports(tmp_path, monkeypatch, switch):
    collected = []
    for sport in ('cfb', 'nhl'):
        (tmp_path/sport).mkdir()

    def build_empty(root, sport, **kw):
        collected.append(kw['form_deadline'])
        return {'rows': [], 'counts': {}, 'built_at': NOW}

    monkeypatch.setattr(member, 'build', build_empty)
    monkeypatch.setattr(member, 'read_snapshot', lambda *a, **kw: {})
    env = {'SCOUT_NEWSPORT_MEMBER_SNAPSHOT': '1', 'SCOUT_FORM_WAIT_1221': switch}
    now = member.time.monotonic()
    assert member.run(tmp_path, sports=['cfb', 'nhl'], env=env)['status'] == 'ok'
    assert len(collected) == 2 and collected[0] == collected[1]
    if switch == '1':
        assert now + 42 <= collected[0] <= member.time.monotonic() + 42
    else:
        assert collected[0] is None
