"""Incomplete handoffs must be visible to GitHub recovery automation."""
import pytest

from scripts import upload_sport_history as sender


@pytest.mark.parametrize('state', ['partial', 'awaiting_commit', 'no_history', 'unexpected'])
def test_incomplete_delivery_fails_cli_without_touching_preserved_data(tmp_path, monkeypatch, state):
    root = tmp_path / 'history'
    root.mkdir()
    cursor = root / 'handoff-cursor.json'
    cursor.write_text('{"rowid": 17}')
    monkeypatch.setenv('GITHUB_ACTIONS', 'true')
    monkeypatch.setenv('RUNNER_TEMP', str(tmp_path))
    monkeypatch.setenv('SPORTS_DATA_DIR', str(root))
    monkeypatch.setattr('sys.argv', ['upload_sport_history', '--sport', 'mlb'])
    monkeypatch.setattr(sender, 'upload', lambda *a: {'state': state, 'uploaded': 17})
    with pytest.raises(SystemExit) as error:
        sender.main()
    assert error.value.code
    assert cursor.read_text() == '{"rowid": 17}'


def test_caught_up_delivery_remains_successful(tmp_path, monkeypatch):
    monkeypatch.setenv('GITHUB_ACTIONS', 'true')
    monkeypatch.setenv('RUNNER_TEMP', str(tmp_path))
    monkeypatch.setenv('SPORTS_DATA_DIR', str(tmp_path / 'history'))
    monkeypatch.setattr('sys.argv', ['upload_sport_history', '--sport', 'mlb'])
    monkeypatch.setattr(sender, 'upload', lambda *a: {'state': 'caught_up', 'uploaded': 0})
    assert sender.main() is None


def test_budget_exhaustion_preserves_prefix_and_resume_finishes(tmp_path, monkeypatch):
    import json
    from sports.new_sports import handoff, store
    from sports.tests.test_new_sport_import import row, records

    source = tmp_path / 'new_sports' / 'mlb' / 'history.db'
    store.append(source, [row(i, event=str(i)) for i in range(106)])
    spool, target = tmp_path / 'spool', tmp_path / 'target'
    clock = [0]
    monkeypatch.setattr(sender.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(sender, 'WINDOW', 1)

    def send(body=None, packet_id=None):
        handoff.flush(body, spool)
        handoff.drain(spool, target)
        clock[0] += 10
        return handoff.status(body['id'], spool)

    first = sender.upload(tmp_path, 'mlb', seconds=5, send=send)
    assert first == {'state': 'partial', 'uploaded': 100, 'rowid': 100}
    cursor = source.parent / 'handoff-cursor.json'
    assert json.loads(cursor.read_text())['rowid'] == 100
    assert len(records(source)) == 106
    assert len(records(target / 'mlb' / 'history.db')) == 100
    again = sender.upload(tmp_path, 'mlb', seconds=30, send=send)
    assert again == {'state': 'caught_up', 'uploaded': 6, 'rowid': 106}
    assert records(source) == records(target / 'mlb' / 'history.db')
