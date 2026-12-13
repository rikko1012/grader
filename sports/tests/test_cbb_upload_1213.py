"""Bound the GitHub sender. A whole CBB batch can arrive between two drains."""
import json
from types import SimpleNamespace

import pytest

from scripts import upload_sport_history as sender
from sports.new_sports import handoff, store
from sports.tests.test_new_sport_import import row


def _batch(root, count):
    path = root / 'new_sports' / 'cbb' / 'history.db'
    data = [dict(row(), sport='cbb', source='espn', player_id='cbb:espn:7',
                 event_id=f'cbb:espn:{index+1}', stats={'pts': index % 36})
            for index in range(count)]
    assert sum(store.append(path, data[n:n + 500]) for n in range(0, count, 500)) == count
    return path.parent / 'handoff-cursor.json'


def _delayed(monkeypatch, worker_at):
    # Simulate one available import slot before the sender's hard deadline.
    clock = [0.]
    posted = {}
    def pause(t):
        clock[0] += t
    def request(body=None, packet_id=None):
        if body is not None:
            batch = handoff.decode(body)
            assert batch['sport'] == 'cbb'
            posted[body['id']] = (clock[0], len(batch['records']))
            return {'id': body['id'], 'state': 'accepted_not_committed'}
        at, count = posted[packet_id]
        if at < worker_at <= clock[0]:
            return {'id': packet_id, 'state': 'applied', 'rows': count}
        return {'state': 'queued'}
    monkeypatch.setattr(sender, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    return clock, posted, request, pause


def test_cbb_4275_rows_need_only_one_available_worker_pass(tmp_path, monkeypatch):
    cursor = _batch(tmp_path, 4275)
    clock, posted, request, pause = _delayed(monkeypatch, 315)
    result = sender.upload(tmp_path, 'cbb', 420, request, pause)
    assert result == dict(state='caught_up', uploaded=4275, rowid=4275)
    assert json.loads(cursor.read_text())['rowid'] == 4275
    assert len(posted) == 43
    assert clock[0] < 420


def test_cbb_cannot_spool_unbounded_or_advance_missing_receipts(tmp_path, monkeypatch):
    cursor = _batch(tmp_path, 4920)
    clock, posted, request, pause = _delayed(monkeypatch, 510)
    result = sender.upload(tmp_path, 'cbb', 420, request, pause)
    assert result == dict(state='awaiting_commit', uploaded=0, rowid=0)
    assert not cursor.exists()
    assert len(posted) == 48 and clock[0] == 420


@pytest.mark.parametrize('sport,seconds', [('cbb',600), ('nhl',420), ('cfb',420), ('cod',420)])
def test_primary_allocation_reserves_five_minutes_for_preservation(tmp_path, monkeypatch, sport, seconds):
    calls = []
    def upload(root, name, timeout):
        calls.append((name,timeout))
        return {'state': 'caught_up'}
    monkeypatch.setattr(sender, 'upload', upload)
    sender.upload_all(tmp_path, sport)
    sender.upload_all(tmp_path, sport, 10)
    assert calls == [(sport,seconds), (sport,10)]
    assert 40*60 + seconds <= (55-5)*60
