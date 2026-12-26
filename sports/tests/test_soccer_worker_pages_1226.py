"""Bound both soccer queues to the original full-page row budget."""
import pytest

from sports import expansion_history as history, expansion_research as research
from sports.tests.test_soccer_history_1203 import _soccer_research_root, RNOW
from sports.tests.test_soccer_recovery_1226 import line, setup_board


@pytest.fixture
def pages(monkeypatch):
    calls = []
    monkeypatch.setattr(history, '_EVENTS_ON', [True])
    monkeypatch.setattr(history, '_PLAYER_ROWS', {})
    monkeypatch.setattr(history, '_history_reader', lambda *a: (None, False))
    def fetch(con, kind, where, args, before, limit):
        player = args[0]
        size = {'large': 1800, 'full': 2000}.get(player, 250)
        calls.append((player, limit))
        retained = sum(len(rows) for p in history._PLAYER_ROWS.values() for rows in p.values())
        assert retained + limit <= 2000
        return [{'stat': player}] * min(limit, size)
    monkeypatch.setattr(history.store, '_latest_rows', fetch)
    def read(player, path='a', sig=(1, 0), before=RNOW):
        assert history.research_stats(path, sig, player, before, keep_previous=True) == [player]
        assert len(history._PLAYER_ROWS) <= 2
        assert all(k[:2] == (path, sig) and k[3] == before for k in history._PLAYER_ROWS)
    return read, calls


def test_player_pages_rotate_and_never_cross_database_wal_or_minute(pages):
    read, calls = pages
    for player in 'ABACAB':
        read(player)
    assert [c[0] for c in calls] == list('ABCB')
    read('B', sig=(1, 2))
    read('B', sig=(2, 2))
    read('B', sig=(2, 2), before='2026-12-03T17:01:00Z')
    read('B', sig=(2, 2), before='2026-12-03T17:01:00Z', path='b')
    assert calls[4:] == [('B', 2000)] * 4


def test_truncated_page_never_replaces_a_complete_stat_query(pages):
    read, calls = pages
    read('A')
    read('large')
    assert calls[-2:] == [('large', 1750), ('large', 2000)]
    assert len(next(iter(history._PLAYER_ROWS.values()))['large']) == 1800
    read('full')
    assert calls[-2:] == [('full', 200), ('full', 2000)]
    assert not history._PLAYER_ROWS


@pytest.mark.parametrize('enabled,extra,expected', [('1', 101, True), ('1', 2, False), ('0', 101, False)])
def test_only_soccer_worker_recovery_keeps_a_second_page(tmp_path, monkeypatch, enabled, extra, expected):
    _, offer = _soccer_research_root(tmp_path, monkeypatch, 'ita.1')
    setup_board(tmp_path, monkeypatch, [offer] + [line(i) for i in range(extra)])
    monkeypatch.setenv('SPORTS_SOCCER_RECOVERY_1226', enabled)
    original, calls = history.research_stats, []
    def capture(*args, **kw):
        assert history._EVENTS_ON[0]
        calls.append(kw.get('keep_previous', False))
        return original(*args, **kw)
    monkeypatch.setattr(history, 'research_stats', capture)
    research.publish('soccer', results_at=RNOW)
    assert calls and set(calls) == {expected}
    assert not history._EVENTS_ON[0] and not history._PLAYER_ROWS
