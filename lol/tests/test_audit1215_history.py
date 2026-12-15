"""audit-1215 #31, the LoL worker side: the lc-1 autofit's last result is kept in the store meta, so a restarted worker (empty
STATE) still reports it in status.json and /health no longer reads it as 'starting'. Imports lol only
(lol/tests/test_lol_isolation.py); the health check side is tests/test_audit1215_history.py."""
import pytest


@pytest.fixture
def wcon(tmp_path, monkeypatch):
    from lol.center import store
    monkeypatch.setenv("LOL_CENTER_DB", str(tmp_path / "center.db"))
    c = store.connect()
    yield c
    c.close()


def test_the_worker_keeps_the_last_autofit_result_across_a_restart(wcon, monkeypatch):
    from lol.center import store, worker
    monkeypatch.setitem(worker.STATE, "lc1_autofit", None)
    assert worker.lc1_last(wcon) is None                                   # nothing run yet
    out = {"at": "2026-12-14T06:05:00Z", "seconds": 12.0, "code": 0, "rows": 5}
    assert worker.lc1_remember(wcon, out) is out
    assert store.get_meta(wcon, worker.LC1_LAST_KEY) == out
    assert worker.lc1_last(wcon) == out                                    # a restarted worker (empty STATE) reads it back
    newer = {"at": "2026-12-14T07:05:00Z", "code": 1, "error": "boom"}
    monkeypatch.setitem(worker.STATE, "lc1_autofit", newer)
    assert worker.lc1_last(wcon) == newer                                  # this process's own result first
    assert worker.lc1_remember(wcon, None) is None and store.get_meta(wcon, worker.LC1_LAST_KEY) == out   # None keeps it
