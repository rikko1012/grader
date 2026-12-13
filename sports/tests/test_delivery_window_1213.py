"""The importer commits a window together. Keep order without idling after each receipt."""

from types import SimpleNamespace
import json
import urllib.error

from scripts import upload_sport_history as sender
from sports.new_sports import handoff, store
from sports.tests.test_new_sport_import import row


def _sim(tmp_path, monkeypatch, count):
    source = tmp_path / "new_sports" / "mlb" / "history.db"
    for first in range(0, count, 1000):
        store.append(source, [row(i, event=str(i)) for i in range(first, min(first + 1000, count))])
    clock = [0.0]
    monkeypatch.setattr(sender, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    def pause(seconds):
        assert seconds > 0
        clock[0] += seconds

    return source.parent / "handoff-cursor.json", clock, pause


def test_durable_window_has_one_initial_wait(tmp_path, monkeypatch):
    count = sender.WINDOW * handoff.MAX_ROWS
    cursor, clock, pause = _sim(tmp_path, monkeypatch, count)
    posted, polls = [], []

    def send(body=None, packet_id=None):
        if body:
            posted.append(body["id"])
            return {"state": "accepted_not_committed"}
        assert clock[0] >= 2 and len(posted) == sender.WINDOW
        assert packet_id == posted[len(polls)]
        polls.append(packet_id)
        return {"state": "applied", "rows": handoff.MAX_ROWS, "id": packet_id}

    result = sender.upload(tmp_path, "mlb", seconds=12, send=send, pause=pause)
    assert result == {"state": "caught_up", "uploaded": count, "rowid": count}
    assert json.loads(cursor.read_text())["rowid"] == count
    assert len(polls) == sender.WINDOW and clock[0] == 2


def test_gap_waits_for_oldest_packet_and_respects_retry_after(tmp_path, monkeypatch):
    cursor, clock, pause = _sim(tmp_path, monkeypatch, 204)
    posted, polls = [], []

    def send(body=None, packet_id=None):
        if body:
            posted.append(body["id"])
            return {"state": "queued"}
        polls.append((packet_id, clock[0]))
        if len(polls) == 1:
            raise urllib.error.HTTPError("redacted", 429, "slow down", {"Retry-After": "9"}, None)
        if packet_id == posted[0]:
            assert clock[0] >= 11
            return {"state": "applied", "id": packet_id, "rows": 100}
        assert packet_id == posted[1]
        return {"state": "queued", "id": packet_id}

    result = sender.upload(tmp_path, "mlb", seconds=32, send=send, pause=pause)
    assert result == {"state": "awaiting_commit", "uploaded": 100, "rowid": 100}
    assert json.loads(cursor.read_text())["rowid"] == 100
    assert clock[0] == 32 and len(polls) <= 7
    assert all(b[1] - a[1] >= 2 for a, b in zip(polls, polls[1:]) if a[0] == b[0])
