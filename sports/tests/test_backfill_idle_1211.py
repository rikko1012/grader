import json
from scripts import github_sport_backfill as worker
from sports.games import backfill_job, store


def test_no_due_nba_work_exits_without_sleep_or_claiming_complete(monkeypatch, tmp_path):
    monkeypatch.setenv('GITHUB_ACTIONS', 'true')
    monkeypatch.setenv('RUNNER_TEMP', str(tmp_path))
    root = tmp_path / 'history-nba'
    monkeypatch.setenv('SPORTS_DATA_DIR', str(root))
    monkeypatch.delenv('SPORTS_DB_DSN', raising=False)
    monkeypatch.delenv('CS2_DATA_DIR', raising=False)
    monkeypatch.setattr('sys.argv', ['backfill', '--sport', 'nba'])
    closed = []
    class DB:
        def close(self): closed.append(True)
    monkeypatch.setattr(store, 'connect', DB)
    monkeypatch.setattr(backfill_job, 'run', lambda *args: {'budget': 'left'})
    def unexpected_sleep(*args):
        raise AssertionError('No due work must release the runner immediately')
    monkeypatch.setattr(worker.time, 'sleep', unexpected_sleep)
    worker.main()
    result = json.loads((root / 'backfill-report.json').read_text())
    assert result['stop_reason'] == 'no_work_due_until_collector_relist'
    assert result['coverage_complete'] is False
    assert result['batches'] == 0
    assert closed == [True]
