"""Report the exact paired worker stage without publishing an expired result."""
import json
import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest
from sports.model import pair_store, slate_scope
from sports.tests.test_pair_forms_1214 import seed, NOW


@pytest.mark.parametrize("phase", ["read", "membership", "schedule"])
def test_interrupted_phase_does_not_refresh_previous_receipt(tmp_path, monkeypatch, phase):
    root, _ = seed(tmp_path, "nfl", monkeypatch)
    report = pair_store.run(root, "nfl", clock=lambda: NOW)
    assert report["status"] == "ok" and report["published"] == 1
    assert set(report["stage_ms"]) == {
        "setup", "read", "databases", "finals", "teams", "membership", "schedule",
        "matching", "history", "estimates", "commit", "publish",
    }
    path = root / pair_store.DIRECTORY / "nfl.json"
    previous = path.read_bytes()
    tick = [0.]
    monkeypatch.setattr(pair_store, "time", SimpleNamespace(monotonic=lambda: tick[0]))
    if phase == "read":
        old = pair_store.pf.collect

        def slow(*args):
            data = old(*args)
            tick[0] = 1.9
            return data

        monkeypatch.setattr(pair_store.pf, "collect", slow)
    else:
        def interrupted(*args):
            tick[0] = 1.9
            raise sqlite3.OperationalError("interrupted")

        if phase == "membership":
            monkeypatch.setattr(slate_scope, "_rosters", interrupted)
        else:
            before = slate_scope.current

            def late_schedule(db, lg, at, players, stage):
                def report(key):
                    stage(key)
                    if key == "schedule":
                        interrupted()

                return before(db, lg, at, players, report)

            monkeypatch.setattr(slate_scope, "current", late_schedule)
    out = pair_store.run(root, "nfl", seconds=1.8, clock=lambda: NOW + 2)
    assert out["status"] == "budget" and out["phase"] == phase
    assert out["stage_ms"][phase] == 1900
    assert "publish" not in out["stage_ms"]
    with closing(sqlite3.connect(path.with_suffix(".db"))) as db:
        assert json.loads(db.execute("SELECT doc FROM worker WHERE id=1").fetchone()[0]) == out
    assert path.read_bytes() == previous
