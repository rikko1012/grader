"""A demand that joined a price refresh can use that refresh's remaining attempt."""
import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

import board_handoff
import self_audit
import workspace_ready as ready
from tests.test_board_inline_recheck_1230 import expired
from tests.test_board_withdrawal_1229 import _keys, _merge


@pytest.mark.parametrize("race", ["hold", "panel", "second_pull", "repeated", "pressure", "unobserved"])
def test_joined_warm_recheck(monkeypatch, expired, race):
    p = expired
    entered, release = threading.Event(), threading.Event()
    monkeypatch.setattr(ready, "ONE", threading.Lock())
    monkeypatch.setattr(ready.membudget, "optional_room", lambda: race != "pressure" or not release.is_set())
    monkeypatch.setattr(ready, "STATS", dict.fromkeys(ready.STATS, 0))
    monkeypatch.setattr(ready, "_ENDED", {})
    monkeypatch.setattr(ready, "_FAILED", {})
    initial = p.make

    def changed(*args):
        result = initial(*args)
        if len(p.made) == 1:
            entered.set()
            assert release.wait(5)
            if race == "hold":
                self_audit._STATE.update(gen=11, holds={p.lg: {p.key: {}}})
            else:
                p.token = "new panel"
        elif race == "repeated":
            p.token = "newest panel"
        elif race == "second_pull":
            _merge(p, p.now - 58, p.rows)
        return result

    p.make = changed
    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(ready.refresh, p.srv, p.lg, p.make, True)
        try:
            assert entered.wait(4)
            token = ready._RUNNING[p.lg]
            wait = token.wait

            def joined(timeout):
                assert token.demanded
                release.set()
                return wait(timeout)

            monkeypatch.setattr(token, "wait", joined)
            if race == "unobserved":
                release.set()
            elif race in ("hold", "panel"):
                got = p.answer()
                assert got is ready._READY[p.lg] and got is not p.old
                assert _keys(got) == _keys(p.old)
                if race == "hold":
                    row = next(r for r in json.loads(got["body"])["records"] if self_audit.rkey(r) == p.key)
                    assert not row["scout"].get("units") and not row["scout"].get("units_model")
                    assert row["scout"].get("chance_withheld") or row["scout"].get("source_hold") == "chance_withheld"
            else:
                with pytest.raises(board_handoff.NotYet):
                    p.answer()
        finally:
            release.set()
        job.result(timeout=5)
    assert len(p.made) == (1 if race in ("unobserved", "pressure") else 2)
    assert not ready._RUNNING and not ready._FAILED and not ready.STATS["errors"]
    assert ready.STATS["refreshed"] <= 1
