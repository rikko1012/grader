"""Recheck each exact proposed leg, including during bursts from different members."""

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode
import pytest
import workspace_sports as sports


class TestServer:
    @staticmethod
    def shared(key, compute, **opts):
        return compute()[:2]


class Service:
    def __init__(self, change=None):
        self.calls = []
        self.lock = threading.Lock()
        self.current = self.peak = 0
        self.change = change

    def __call__(self, srv, path, query, timeout):
        items = json.loads(query["picks"])
        assert path == "/api/sports/picks/check"
        assert len(urlencode(query)) < 6200
        assert 1 <= len(items) <= 8
        assert len({(k["record_id"], k["side"]) for k in items}) == len(items)
        assert len({k["platform"] for k in items}) == 1
        with self.lock:
            self.calls.append(items)
            self.current += 1
            self.peak = max(self.current, self.peak)
        try:
            time.sleep(0.008)
            results = []
            for p in items:
                row = dict(record_id=p["record_id"], side=p["side"])
                if p["side"] == "under":
                    row.update(ok=False, code="side_not_offered")
                else:
                    row.update(ok=True, forecast_id=p["forecast_id"])
                results.append(row)
            if self.change:
                results = self.change(results)
            return dict(version="pk-1", results=results), None
        finally:
            with self.lock:
                self.current -= 1


def pick(i):
    return dict(p="underdog", r="record-" + str(i), fid="fc-" + str(i), po=0.55, pu=0.45, pp=0.0)


def burst(count, modify=None):
    barrier = threading.Barrier(count, timeout=10)

    def call(i):
        x = pick(i)
        if modify:
            modify(i, x)
        barrier.wait()
        return sports.live_check(TestServer, "nba", x, "under" if i % 2 else "over")

    with ThreadPoolExecutor(max_workers=count) as pool:
        return list(pool.map(call, range(count)))


@pytest.fixture
def service(monkeypatch):
    s = Service()
    monkeypatch.setenv("SCOUT_SPORTS_CHECK_BATCH", "1")
    monkeypatch.setattr(sports, "call", s)
    return s


def test_burst_does_not_mix_rejections_or_use_more_slots(service):
    rows = burst(48)
    assert len(service.calls) < 48 and service.peak <= 6
    for i, r in enumerate(rows):
        assert r["record_id"] == pick(i)["r"]
        if i % 2:
            assert r["ok"] is False and r["code"] == "side_not_offered"
        else:
            assert r["ok"] is True and r["forecast_id"] == pick(i)["fid"]


def test_wrong_id_side_forecast_or_incomplete_reply_never_authorizes(service):
    for fields in ({"record_id": "wrong"}, {"side": "under"}, {"forecast_id": "wrong"}, {"ok": 1}):
        service.change = lambda rows: [dict(rows[0], **fields)]
        assert burst(1) == [{"state": "retry"}]
    for response in (
        None,
        [],
        [{}],
        ["error"],
        [{}, {}],
        [{"ok": True, "record_id": "record-0", "side": "over"}],
    ):
        service.change = lambda rows: response
        assert burst(1) == [{"state": "retry"}]


def test_reordered_rows_fail_closed():
    import workspace_pick_checks as checks

    a = dict(ok=True, record_id="a", side="over", forecast_id="f1")
    b = dict(ok=True, record_id="b", side="over", forecast_id="f2")
    wrong = dict(version="pk-1", results=[b, a])
    assert checks._result(wrong, [a, b]) == [None, None]
    assert checks._result(dict(wrong, version="unknown"), [a, b]) == []
    assert checks._result(dict(wrong, results=[a, dict(b, forecast_id="stale")]), [a, b]) == [a, None]


def test_slots_unavailable_never_send_and_backlog_drains(monkeypatch, service):
    import workspace_pick_checks as checks

    class Held:
        def acquire(self, timeout):
            assert timeout == checks.BATCH_QUEUE_S
            return False

    with monkeypatch.context() as mp:
        mp.setattr(sports, "_CHECK", Held())
        assert burst(16) == [{"state": "retry"}] * 16
    assert not service.calls and not checks._open
    assert burst(1)[0]["ok"]


def test_same_record_distinct_forecasts_stay_separate(service):
    rows = burst(14, lambda i, x: x.update(r="same"))
    assert all(r["forecast_id"] == pick(i)["fid"] for i, r in enumerate(rows) if i % 2 == 0)


def test_separate_books_and_long_values(service):
    rows = burst(28, lambda i, x: x.update(r="?" * 275 + str(i), p="underdog" if i % 4 < 2 else "prizepicks"))
    assert all(x.get("ok") is (i % 2 == 0) for i, x in enumerate(rows))


def test_downstream_failure_wakes_every_waiter_and_next_read_succeeds(service):
    def fail(rows):
        raise sports.Down("temporarily unavailable")

    service.change = fail
    assert burst(24) == [{"state": "retry"}] * 24
    service.change = None
    assert burst(1)[0]["ok"] is True


def test_explicit_rollback_keeps_per_leg_check(monkeypatch, service):
    monkeypatch.setenv("SCOUT_SPORTS_CHECK_BATCH", "0")
    assert len(burst(12)) == len(service.calls) == 12
    assert all(len(k) == 1 for k in service.calls)


@pytest.mark.parametrize("wait", [1.5, 5.0])
def test_busy_batch_uses_remaining_network_budget_only(monkeypatch, service, wait):
    import workspace_pick_checks as checks
    from types import SimpleNamespace

    now = [10.0]
    issued = []

    class Busy:
        def acquire(self, timeout):
            if timeout < 1.5:
                return False
            now[0] += wait
            return True

        def release(self):
            issued.append("released")

    def timed_call(*args, timeout):
        issued.append(timeout)
        return service(*args, timeout=timeout)

    monkeypatch.setattr(sports, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(sports, "_CHECK", Busy())
    monkeypatch.setattr(sports, "call", timed_call)
    answer = sports.live_check(TestServer, "nba", pick(0), "over")
    if wait == 1.5:
        assert answer["ok"] and answer["forecast_id"] == "fc-0"
        assert issued == [pytest.approx(checks.total_budget(sports.CHECK_TIMEOUT) - wait), "released"]
    else:
        assert answer == {"state": "retry"}
        assert issued == ["released"] and not service.calls
    assert not checks._open
