"""Track refused board reads at the actual response, without exposing any context to clients."""
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

import board_handoff as bh
import league_ready as lr
import workspace_api as api
import workspace_ready as wr


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(bh, "_RETRIES", {})


@pytest.mark.parametrize("sport,reason", [
    ("nhl", "board too old"), ("nba", "offer withdrawn"), ("nfl", "price or list ended"),
    ("tennis", None), ("wnba", None),
])
def test_all_board_paths_count_responses_but_keep_public_contract(monkeypatch, sport, reason):
    monkeypatch.setattr(api, "_sport_q", lambda *_: sport)
    monkeypatch.setattr(api, "_v3_request", lambda *_: sport != "wnba")
    def wait(*args, **kwargs):
        if reason:
            raise bh.NotYet(reason)
        raise bh.NotYet()
    for module in (lr, wr):
        monkeypatch.setattr(module, "answer", wait)
        monkeypatch.setattr(module, "on", lambda: True)
    monkeypatch.setattr(bh, "early", wait)
    h = SimpleNamespace(send=lambda *args, **kwargs: (args, kwargs))
    out = api.get_board(h, None, {}, None, None, "board")
    assert out == ((503, {"error": "board_starting"}), {"headers": {"Retry-After": str(bh.RETRY_S)}})
    assert bh.state()["board_retries"] == {sport: {reason or "first load": 1}}


def test_admin_counters_bounded_detached_and_thread_safe():
    with ThreadPoolExecutor(max_workers=12) as pool:
        list(pool.map(lambda _: bh.note_retry("nhl", bh.NotYet("document too old")), range(150)))
    bh.note_retry("nhl", bh.NotYet("unknown private text"))
    bh.note_retry("arbitrary", bh.NotYet())
    counts = bh.state()["board_retries"]
    assert counts == {"nhl": {"document too old": 150, "other": 1}}
    counts["nhl"].clear()
    assert bh.state()["board_retries"]["nhl"]["other"] == 1


def test_real_repair_cause_is_preserved(monkeypatch):
    monkeypatch.setattr(lr, "_READY", {"nhl": {"at": 5}})
    monkeypatch.setattr(lr, "_ASKED", {})
    monkeypatch.setattr(lr, "_late_ok", lambda *_: False)
    monkeypatch.setattr(lr, "_why_not", lambda *_: "switch or hold changed")
    monkeypatch.setattr(lr, "used", lambda *_: None)
    def slow(*args, **kwargs):
        assert kwargs["repair"]
        raise bh.NotYet()
    monkeypatch.setattr(lr, "_first", slow)
    with pytest.raises(bh.NotYet, match="switch or hold changed"):
        lr.answer(None, "nhl", None)


@pytest.mark.parametrize("sport", ["nhl", "nba", "nfl"])
def test_load_audit_before_stamping_first_build(monkeypatch, sport):
    import self_audit as audit
    import supplemental_quotes as sq
    reads = []
    monkeypatch.setenv("SCOUT_SELF_AUDIT", "1")
    monkeypatch.setattr(audit, "_STATE", dict(audit._STATE, gen=0, loaded=False, holds={}))
    monkeypatch.setattr(audit, "path", lambda: SimpleNamespace(read_text=lambda **_: reads.append(1) or '{"holds":{}}'))
    monkeypatch.setattr(sq, "_inputs", lambda *_: ((), None, None, None, ()))
    before = wr._sources(sport, 1000)[0]
    audit.holds_of(sport)
    assert wr._sources(sport, 1000)[0] == before and reads == [1]
    audit._STATE["gen"] += 1
    assert wr._sources(sport, 1000)[0] != before and reads == [1]
    monkeypatch.setenv("SCOUT_SELF_AUDIT", "0")
    audit._STATE["loaded"] = False
    assert wr._sources(sport, 1000)[0] != before and reads == [1]
