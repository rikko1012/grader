"""Soccer worker recovery never merges prices, periods or fixture bindings."""
from types import SimpleNamespace

from offer_contracts.expansion_context import binding
from sports import expansion_history as history, expansion_research as research
from sports.tests.test_soccer_history_1203 import _soccer_research_root, RNOW, START


def line(i, variant='standard', book='prizepicks', stat='shots'):
    return dict(sport='soccer', platform=book, event_id=f'soccer:{book}:event', player_id=f'soccer:{book}:{i:03d}',
                player=f'P{i}', team='A', teams=['A', 'B'], start=START, stat=stat, scope='full_game',
                variant=variant, offer_id=f'{book}:{variant}:{stat}:{i}', line=.5)


def setup_board(root, monkeypatch, offers):
    monkeypatch.setenv('SPORTS_SOCCER_RECOVERY_1226', '1')
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(root))
    monkeypatch.setattr(research, 'now_utc', lambda: RNOW)
    monkeypatch.setattr(research.boards, 'board', lambda req: (200, {'offers': offers}))


def test_recovery_advances_both_books_and_alternates_without_restarting(tmp_path, monkeypatch):
    offers = [line(i, 'demon') for i in range(30)]
    offers += [line(i) for i in range(30, 180)]
    offers += [line(9, 'balanced', 'underdog', stat) for stat in ('goals', 'shots', 'cards')]
    setup_board(tmp_path, monkeypatch, offers)
    (tmp_path / 'soccer').mkdir()
    clock, seen = [0], []
    def resolver(*args):
        def resolve(o):
            seen.append(o)
            clock[0] += 1
        return resolve
    monkeypatch.setattr(research, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(research, '_resolver', resolver)
    prior = {}
    for active in (17, 17, 10):
        if prior and len(prior) == 40:
            monkeypatch.setenv('SPORTS_SOCCER_RECOVERY_1226', '0')
        seen.clear()
        research.publish('soccer', budget_s=20, results_at=RNOW)
        saved = research.saved('soccer')['players']
        assert len(seen) == 20 and sum(o['variant'] != 'demon' for o in seen) == active
        if not prior:
            assert seen[0]['platform'] == 'underdog' and any(o['stat'] == 'cards' for o in seen)
        assert all(saved[k] == v for k, v in prior.items())
        assert len(saved) == len(prior) + 20
        prior = saved


def test_conflict_invalidates_even_a_carried_sibling(tmp_path, monkeypatch):
    root, offer = _soccer_research_root(tmp_path, monkeypatch, 'ita.1')
    target = dict(offer, event_id='soccer:prizepicks:event', player_id='soccer:prizepicks:p')
    variant = dict(target, line=1.5, variant='demon', offer_id='other')
    offers = [variant, target] + [line(i) for i in range(102)]
    setup_board(tmp_path, monkeypatch, offers)
    k = research.key(target)
    counted = []
    original = history.store._latest_rows
    def read(con, kind, clause, *args, **kwargs):
        if kind == 'stat':
            counted.append(clause)
        return original(con, kind, clause, *args, **kwargs)
    monkeypatch.setattr(history.store, '_latest_rows', read)
    research.publish('soccer', results_at=RNOW)
    row = research.saved('soccer')['players'][k]
    assert len(row['games']) == 6 and row['fixture_binding'] == binding(variant) == binding(target)
    assert counted == ['player_id=?']
    variant['teams'] = ['Juventus', 'Other']
    research.publish('soccer', budget_s=0, results_at=RNOW)
    assert k not in research.saved('soccer')['players']
