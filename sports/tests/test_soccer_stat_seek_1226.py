"""Seek the same player, source revision and as-of across hot and cold rows."""
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timezone

from sports import expansion_compact, expansion_history as history, store
from sports.expansion import isolated_database
from sports.tests.test_soccer_history_1203 import _soccer_research_root, PID, RNOW


def test_cold_page_keeps_latest_known_revision_and_original_order(tmp_path, monkeypatch):
    _soccer_research_root(tmp_path, monkeypatch, 'ita.1')
    path = isolated_database(tmp_path, 'ita.1')
    audit_time = datetime(2026, 12, 26, tzinfo=timezone.utc)
    assert expansion_compact.compact(path, 20, now=audit_time)['rows'] == 6
    revised = '2026-12-26T01:00:00Z'
    with closing(store.connect(path)) as con:
        def ordinary(player, before, limit):
            return store._latest_rows(con, 'stat', 'player_id=?', [player], before, limit)
        original = store._rec(ordinary(PID, RNOW, 1)[0])
        correction = replace(original, value=3, observed_at=revised, known_at=revised)
        assert not store.put_many(con, [correction]).get('quarantined')
        assert store._rec(ordinary(PID, revised, 1)[0]).value == 3
        assert store._rec(ordinary(PID, RNOW, 1)[0]).value == original.value != 3
        def extract(rows):
            return [(r['rid'], r['stat'], r['payload']) for r in rows]
        for player in (PID, 'unrelated'):
            for before in ('2026-11-19T00:00:00Z', '2026-11-22T23:00:00Z', RNOW, revised):
                for limit in (1, 3, 2000):
                    fast = history._soccer_stat_rows(con, player, before, limit)
                    assert extract(fast) == extract(ordinary(player, before, limit))


def test_only_recovering_worker_uses_player_seek(tmp_path, monkeypatch):
    _soccer_research_root(tmp_path, monkeypatch, 'ita.1')
    path = isolated_database(tmp_path, 'ita.1')
    sig = history._file_signature(path)
    original, reads = history._soccer_stat_rows, []
    def inspect(con, player, before, limit):
        reads.append((player, before, limit))
        return original(con, player, before, limit)
    monkeypatch.setattr(history, '_soccer_stat_rows', inspect)
    monkeypatch.setattr(history, '_EVENTS_ON', [False])
    monkeypatch.setattr(history, '_PLAYER_ROWS', {})
    monkeypatch.setattr(history, '_RESEARCH_READERS', {})
    try:
        for worker, recovering, setting in ((False, True, '1'), (True, False, '1'),
                                             (True, True, '0'), (True, True, '1')):
            history._EVENTS_ON[0] = worker
            monkeypatch.setenv('SPORTS_SOCCER_STAT_SEEK_1226', setting)
            history.close_research_readers()
            assert history.research_stats(str(path), sig, PID, RNOW, keep_previous=recovering) == ['shots']
        assert reads == [(PID, RNOW, 2000)]
    finally:
        history.close_research_readers()
