"""Promote only active independently resolved siblings, without copying evidence."""
import json
from types import SimpleNamespace

from offer_contracts.expansion_context import binding
from sports import expansion_history as history, expansion_research as research
from sports.tests.test_soccer_history_1203 import _soccer_research_root, RNOW
from sports.tests.test_soccer_recovery_1226 import line, setup_board


def _fixture(tmp_path, monkeypatch, count=1):
    root, offer = _soccer_research_root(tmp_path, monkeypatch, 'ita.1')
    offer.update(event_id='soccer:prizepicks:e', player_id='soccer:prizepicks:p')
    main = [dict(offer, stat=s) for s in ('shots', 'goals', 'assists')]
    def peer(i):
        return dict(offer, offer_id=f'UD{i}', event_id='soccer:underdog:e', player_id=f'soccer:underdog:{i}',
                    player='Brémer', platform='underdog', variant='balanced', line=1.5)
    other = [peer(i) for i in range(count)]
    wrong = dict(peer(43), teams=['Juventus', 'Different'])
    alternate = dict(peer(44), variant='alternate')
    blocked = [peer(45), dict(peer(45), teams=['Juventus', 'Different'])]
    unrelated = [line(0, stat='goals')] + [line(i) for i in range(100)]
    setup_board(tmp_path, monkeypatch, main + other + unrelated + [wrong, alternate] + blocked)
    return root, main, other, wrong, alternate, blocked


def _bounded(monkeypatch, root, enabled, cost):
    # The next unrelated player uses up the rest of the member window.
    clock = [0.]
    original = research._resolver
    def traced(*args):
        resolve = original(*args)
        def one(o):
            if o['player'].startswith('P'):
                clock[0] += 1
            return resolve(o)
        return one
    old = history.research_stats
    def counted(*args, **kwargs):
        clock[0] += cost
        return old(*args, **kwargs)
    with monkeypatch.context() as m:
        m.setattr(research, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
        m.setattr(research, '_resolver', traced)
        m.setattr(history, 'research_stats', counted)
        m.setenv('SPORTS_SOCCER_WARM_MARKETS_1226', enabled)
        history.atomic_json(root / 'research.json', dict(sport='soccer', players={}))
        history.atomic_json(root / 'research-carry.json', {})
        research.publish('soccer', budget_s=1, results_at=RNOW)
        return research.saved('soccer')['players']


def test_exact_cross_book_sibling_only_and_own_scope(tmp_path, monkeypatch):
    root, main, other, wrong, alternate, blocked = _fixture(tmp_path, monkeypatch)
    off = _bounded(monkeypatch, root, '0', .001)
    fast = _bounded(monkeypatch, root, '1', .001)
    key = research.key(other[0])
    assert key not in off and key in fast
    assert all(research.key(o) not in fast for o in [wrong, alternate, *blocked])
    assert all(off[research.key(o)] == fast[research.key(o)] for o in main)
    assert fast[key]['fixture_binding'] == binding(other[0]) != binding(main[0])
    assert len(fast[key]['games']) == 6
    assert not fast[research.key(main[1])]['games']
    research.publish('soccer', results_at=RNOW)
    completed = research.saved('soccer')['players']
    assert not completed[research.key(wrong)]['identity']
    assert research.key(blocked[0]) not in completed


def test_bounded_sibling_count_and_time(tmp_path, monkeypatch):
    root, _, peers, *_ = _fixture(tmp_path, monkeypatch, count=10)
    cheap = _bounded(monkeypatch, root, '1', .0001)
    costly = _bounded(monkeypatch, root, '1', .021)
    seen = lambda entries: sum(research.key(o) in entries for o in peers)
    assert 4 <= seen(cheap) <= 6
    assert seen(costly) <= 1


def test_two_bound_athletes_with_same_name_are_never_siblings(tmp_path, monkeypatch):
    root, main, other, *_ = _fixture(tmp_path, monkeypatch)
    matches = json.loads((root / 'current-matches.json').read_text(encoding='utf-8'))
    event = dict(matches[0], event_id='soccer:espn:ita.1:10:10',
                 participants=[dict(id='a', name='Parma'), dict(id='b', name='Genoa')],
                 players=[dict(id='soccer:player:espn:999', name='Bremer', team_id='b')])
    matches.append(event)
    history.atomic_json(root / 'current-matches.json', matches)
    other[0].update(team='Genoa', teams=['Parma', 'Genoa'], event_id='soccer:underdog:another')
    first, second = history.resolve(main[0], matches), history.resolve(other[0], matches)
    assert first and second and first != second
    fast = _bounded(monkeypatch, root, '1', .001)
    assert research.key(other[0]) not in fast
    research.publish('soccer', results_at=RNOW)
    final = research.saved('soccer')['players'][research.key(other[0])]
    assert final['identity'] == second and not final['games']
