from types import SimpleNamespace
import pytest
import prizepicks as pp


def test_outage_and_recovery(monkeypatch):
    state = dict(at=100, tried=0, rows=[], status=dict(last_ok=100), busy=False, error=None)
    monkeypatch.setattr(pp, "_S", state)
    monkeypatch.setattr(pp.hltv, "dsn", lambda: None)
    monkeypatch.setattr(pp.time, "time", lambda: 6000)
    for wait in [120, 240, 480, 600, 600]:
        pp._load()
        assert pp.next_wait(6000) == wait
        assert pp.next_wait(200) == 120
        assert state["status"]["last_ok"] == 100
    monkeypatch.setattr(pp, "_direct", lambda: {})
    monkeypatch.setattr(pp, "parse_direct", lambda *_: [])
    monkeypatch.setattr(pp, "_first_seen", lambda *a, **k: [])
    monkeypatch.setattr(pp, "_history", lambda *a: [])
    monkeypatch.setattr(pp, "_ingest_log", lambda *_: None)
    pp._load()
    assert state["error"] is None and state["fails"] == 0
    assert pp.next_wait(20000) == 120


@pytest.mark.parametrize("header,expected", [("9999",600), ("invalid",0), ("-1",0),
    ("Thu, 01 Jan 1970 00:05:00 GMT",200)])
def test_provider_delay(header, expected):
    error = SimpleNamespace(response=SimpleNamespace(headers={"Retry-After": header}))
    assert pp._provider_delay(error, 100) == expected


def test_board_respects_cooldown(monkeypatch):
    state = dict(at=0, tried=100, rows=[], status={}, busy=False, error="offline", fails=4)
    monkeypatch.setattr(pp, "_S", state)
    calls = []
    monkeypatch.setattr(pp, "_load", lambda: calls.append(True))
    pp.board(now=699, wait=True)
    assert not calls
    pp.board(now=700, wait=True)
    assert calls == [True]
