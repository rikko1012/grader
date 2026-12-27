"""Do not hold an empty Dota lookup for a minute when a new pass is arriving."""
import json
import time

import dota_estimates as est
import workspace_dota as d
from tests.test_dota_coldstart_1211 import (
    _board, _ga1_rollback, _join_est, cold, isolated, journal, join_ud_threads, show,  # noqa: F401
)


def _warm_empty():
    with est._LOCK:
        est._S.update(key=("old",), index={}, loaded_at=time.time() - 100, checked=time.time())
    _board()
    join_ud_threads()
    assert len(d._build_shared()) == 2
    with est._LOCK:
        est._S["checked"] = 0.0


def test_arriving_forecasts_recheck_one_incomplete_warm_board(cold):
    _warm_empty()
    first = d._build_shared()
    cold["gate"].set()
    _join_est()
    assert not d._SNAP.get("warming")
    assert len(first) == 3 and first[2] == d.SHORT_KEEP
    assert not any(r.get("dota_estimate") for r in json.loads(first[1])["records"])
    updated = d._build_shared()
    assert len(updated) == 2 and len(cold["calls"]) == 1
    assert sum(bool(r.get("dota_estimate")) for r in json.loads(updated[1])["records"]) == 2


def test_pass_finishing_during_lookup_is_not_missed(cold, monkeypatch):
    _warm_empty()
    saved_current = est.current

    def fast_read():
        pair = saved_current()
        cold["gate"].set()
        _join_est()
        return pair

    monkeypatch.setattr(est, "current", fast_read)
    assert len(d._build_shared()) == 3
    assert len(d._build_shared()) == 2


def test_failed_pass_does_not_loop(cold):
    _warm_empty()
    cold["state"]["fail"] = True
    d._build_shared()
    cold["gate"].set()
    _join_est()
    assert len(d._build_shared()) == 2
    assert len(cold["calls"]) == 1


def test_no_shortening_for_stale_or_unsupported(cold):
    _warm_empty()
    records = [{"market":{"stat":"Fantasy Points"}, "stale":False},
               {"market":{"stat":"kills"}, "stale":True}]
    assert d._apply_estimates(records) is False
    assert d._apply_estimates([]) is False
