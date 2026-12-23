"""Dec 23, 2026: a restart does not re-read the whole moneyline archive again (every file was read two minutes after every start)."""
import json
import time
from datetime import datetime, timezone

import pytest

import ml_store


@pytest.fixture
def adir(tmp_path, monkeypatch):
    d = tmp_path / "ml_archive"
    d.mkdir()
    monkeypatch.setattr(ml_store, "_paths", lambda db=None, a=None: (tmp_path / "ml.db", d))
    monkeypatch.setattr(ml_store, "_VERIFY", {})
    return d


def iso(t):
    return ml_store._now_iso(datetime.fromtimestamp(t, timezone.utc))


def test_a_restart_waits_until_the_checks_are_due(adir, monkeypatch):
    now = time.time()
    assert ml_store._last_times(now) == (0.0, 0.0)                               # never done: both are due
    monkeypatch.setattr(ml_store, "verify_archive", lambda: {})
    monkeypatch.setattr(ml_store, "_files", lambda *a: [1, 2, 3])
    first = ml_store.verify_now()
    ml_store._remember(**{"pass": now})
    ml_store._VERIFY.clear()                                                     # a new process
    done, seen = ml_store._last_times(now + 60)
    assert done == now and abs(seen - now) < 5
    assert ml_store._VERIFY == first and first["files"] == 3                     # the admin page still shows the last re-read
    assert ml_store._last_times(now + ml_store.VERIFY_EVERY + 60)[1] == 0.0      # a day later it is due


def test_a_problem_or_an_unread_archive_is_read_again_at_once(adir):
    now = time.time()
    for bad in ({"at": iso(now), "files": 3, "problems": {"a.gz": "mismatch"}}, {"at": iso(now), "files": None, "problems": {"_": "OSError"}},
                {"at": "nonsense", "files": 3, "problems": {}}, {"files": 3}, "text", None, {"at": iso(now + 9e6), "files": 3, "problems": {}}):
        ml_store._remember(verify=bad)
        assert ml_store._last_times(now)[1] == 0.0
        assert ml_store._VERIFY == {}
    (adir / "last_checks.json").write_text("{half a fi", encoding="utf-8")
    assert ml_store._last_times(now) == (0.0, 0.0)
    ml_store._remember(**{"pass": now + 9e6})                                    # a clock that jumped
    assert ml_store._last_times(now)[0] == 0.0


def test_only_a_finished_pass_is_remembered():
    ok = ml_store._nothing_left
    assert ok({"error": None, "days": [], "pending_days": 0}) and ok({"error": None, "days": ["a", "b"], "pending_days": 2})
    assert not ok({"error": None, "days": [], "pending_days": 2}) and not ok({"error": "disk", "days": []}) and not ok(None)
    assert not ok({"error": "another pass is running", "days": []})


def test_nothing_is_written_where_no_archive_is(tmp_path, monkeypatch):
    monkeypatch.setattr(ml_store, "_paths", lambda db=None, a=None: (tmp_path / "ml.db", tmp_path / "ml_archive"))
    ml_store._remember(**{"pass": 1.0})
    assert not list(tmp_path.iterdir())


def test_the_loop_uses_the_remembered_times(adir, monkeypatch):
    calls = []
    now = time.time()
    monkeypatch.setattr(ml_store, "refresh_state", lambda: None)
    monkeypatch.setattr(ml_store, "archive_pass", lambda: calls.append("pass") or {"error": None, "days": [], "pending_days": 0})
    monkeypatch.setattr(ml_store, "verify_now", lambda: calls.append("verify"))

    class Stop:
        def __init__(self):
            self.n = 0

        def wait(self, s):
            return False

        def is_set(self):
            self.n += 1
            return self.n > 1

    class Kick:
        def is_set(self):
            return False

        def clear(self):
            pass

        def wait(self, s):
            pass
    monkeypatch.setattr(ml_store, "_KICK", Kick())
    monkeypatch.setattr(ml_store, "_STOP", Stop())
    ml_store._loop()
    assert calls == ["pass", "verify"] and json.loads((adir / "last_checks.json").read_text(encoding="utf-8"))["pass"] >= now
    calls.clear()
    monkeypatch.setattr(ml_store, "_STOP", Stop())
    ml_store._loop()                                                             # the next start, minutes later
    assert calls == []
