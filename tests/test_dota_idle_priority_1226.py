"""A confirmed empty slate still runs, without interrupting a learning cycle."""
from datetime import datetime, timezone
from types import SimpleNamespace
import time

import pytest

import dota_capture as cap
import dota_forecast_worker as worker
import dota_underdog as ud
import learning
import membudget as mb


@pytest.fixture
def state(tmp_path, monkeypatch):
    s = SimpleNamespace(now=1_798_319_604., offers=[], pp=True, ud=True, started=[], held=3000.)
    monkeypatch.setenv("SCOUT_DOTA_FORECAST_JOB", "1")
    monkeypatch.setenv("SCOUT_ANON_ADMISSION", "1")
    monkeypatch.setenv("SCOUT_ONE_JOB", "1")
    monkeypatch.setattr(cap, "journal_dir", lambda: tmp_path)
    monkeypatch.setattr(worker, "_c2_enabled", lambda: False)
    monkeypatch.setattr(time, "time", lambda: s.now)
    monkeypatch.setattr(worker, "status_doc", lambda capture, worker: dict(worker))
    monkeypatch.setattr(mb, "process_memory", lambda: {"container_mb": 4200, "container_anon_mb": s.held,
                                                      "container_limit_mb": 4295})
    monkeypatch.setattr(learning, "STATE", {})
    monkeypatch.setattr(worker.Capture, "pp_board", lambda _: ({}, ud.stamp(s.now)) if s.pp else None)
    monkeypatch.setattr(cap, "extract_pp", lambda *_: s.offers)
    monkeypatch.setattr(ud, "enabled", lambda: s.ud)
    monkeypatch.setattr(ud, "_fetch", lambda: {})
    monkeypatch.setattr(ud, "remember", lambda *_: None)
    monkeypatch.setattr(cap, "extract_ud", lambda *_: [])
    return s


@pytest.mark.parametrize("next_tick", ["idle", "new", "error", "missing"])
def test_ten_minute_conflict_and_next_capture_wake(state, monkeypatch, next_tick):
    start = state.now
    held = mb.take_turn("learning", 578)
    assert held is not None
    observed = []

    def check(seconds):
        elapsed = state.now - start
        if elapsed >= 600:
            observed.append(learning._child_stop())
        if elapsed == 600:
            if next_tick == "new":
                state.offers.append(dict(platform="prizepicks", variant="ordinary", offer_id="x", revision="a",
                                         event_id="m", player_id="p", stat="kills", scope="series", line=5,
                                         start_utc=ud.stamp(start + 20_000)))
            elif next_tick == "error":
                monkeypatch.setattr(cap, "extract_pp", lambda *_: 1/0)
            elif next_tick == "missing":
                state.pp = False
        if elapsed == 660:
            held.release()
        state.now += seconds

    def start_pass():
        state.started.append(state.now - start)
        return SimpleNamespace(poll=lambda: 0, returncode=0)

    try:
        result = worker.main(sleep=check, loops=13, clock=time.time, spawn=start_pass, getppid=lambda: 1)
    finally:
        if not state.started:
            held.release()
    assert observed[:2] == [None, None if next_tick == "idle" else "dota-pass waits"]
    assert result["passes"] == 1 and state.started == [720]
    assert result["pass_waited"] == 12 and result["pass_refused"] == 0


@pytest.mark.parametrize("kind", ["ok", "suspect", "failed", "stale", "future", "unknown", "naive", "positive",
                                  "digest", "unchanged", "underdog"])
def test_positive_proof_required_from_each_latest_read(state, kind):
    journal = cap.lines_db()
    try:
        at = ud.stamp(state.now)
        for provider in ("prizepicks", "underdog"):
            cap.record_read(journal, provider, at, [])
        moment = {"stale": ud.stamp(state.now - worker.LISTED_MAX_AGE - 1), "future": ud.stamp(state.now + 10),
                  "unknown": "bad", "naive": datetime.fromtimestamp(state.now, timezone.utc).replace(tzinfo=None).isoformat()}
        platform = "underdog" if kind == "underdog" else "prizepicks"
        status = kind if kind in ("failed", "suspect") else "ok"
        n = 1 if kind in ("positive", "underdog") else 0
        digest = cap.digest(["x"]) if kind == "digest" else cap.digest([])
        with journal:
            journal.execute("""INSERT INTO reads(platform,observed_at,captured_at,state,n,set_digest,listed)
                               VALUES(?,?,?,?,?,?,?)""", (platform, moment.get(kind, at), at, status, n,
                                                        digest, None if kind == "unchanged" else "[]"))
        assert worker._empty_capture(journal, state.now) is (kind in ("ok", "unchanged"))
    finally:
        journal.close()


def test_no_sources_or_pressure_never_grant_a_free_pass(state):
    state.held = 4100.
    assert learning._child_stop() == "memory"
    out = worker.main(sleep=lambda _: None, loops=1, clock=time.time, spawn=pytest.fail, getppid=lambda: 1)
    assert out["passes"] == 0 and out["pass_refused"] == 1
