"""A price change may remove one ID and post another while a pass is running."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import time

import pytest

import cs2_line_watch
import feedgate
import prizepicks
import server
import underdog as ud
from tests.test_cs2_balanced_1226 import feed

HOST = "api.underdogfantasy.com"


@pytest.fixture
def active(monkeypatch):
    now = [time.time()]
    budget = dict(held_until=None, last_status=200, gap_s=1, sent_last_hour=100, budget=240)
    state = {"enabled": True, "hosts": {HOST: budget}}
    monkeypatch.setenv("FEEDGATE", "1")
    monkeypatch.setenv("SCOUT_CS2_UD_ACTIVE", "1")
    monkeypatch.setenv("SCOUT_CS2_UD_BALANCED", "1")
    monkeypatch.setattr(ud, "_BOARD", dict(at=0., rows=[], error=None))
    monkeypatch.setattr(ud, "_BUSY", [False])
    monkeypatch.setattr(ud, "_IDS", {})
    monkeypatch.setattr(ud, "_log_moves", lambda rows: None)
    monkeypatch.setattr(ud, "_opening", lambda rows: None)
    monkeypatch.setattr(cs2_line_watch, "observe", lambda *a: None)
    monkeypatch.setattr(ud, "time", SimpleNamespace(time=lambda: now[0]))
    calls = []
    g = SimpleNamespace(status=lambda: state, before=lambda *a, **kw: calls.append(now[0]), after=lambda *a: None)
    monkeypatch.setattr(feedgate, "gate", lambda service: g)
    body = feed()
    monkeypatch.setattr(ud, "_http_get", lambda *a, **k: SimpleNamespace(
        status_code=200, headers={}, raise_for_status=lambda: None, json=lambda: body))
    return SimpleNamespace(now=now, budget=budget, state=state, body=body, gate=g, calls=calls)


@pytest.mark.parametrize("why", ["empty", "alt", "closed", "past", "unknown", "disabled", "gateoff", "held",
                                 "over", "tight", "refused", "error", "broken", "unmetered", "slow"])
def test_never_spend_extra_on_a_quiet_slate_or_pressured_service(active, why, monkeypatch):
    r, = ud.parse(active.body)
    rows = [r]
    assert ud._active_refresh(rows, active.now[0])
    if why == "empty":
        rows.clear()
    if why == "alt":
        r["alt"] = True
    if why == "closed":
        r.update(over_available=False, under_available=False)
    if why == "past":
        r["start"] = ud.stamp(active.now[0] - 1)
    if why == "unknown":
        r["start"] = "pending"
    if why == "disabled":
        monkeypatch.setenv("SCOUT_CS2_UD_ACTIVE", "0")
    if why == "gateoff":
        monkeypatch.setenv("FEEDGATE", "0")
    if why == "held":
        active.budget["held_until"] = active.now[0] + 800
    if why == "over":
        active.budget["sent_last_hour"] = 133
    if why == "tight":
        active.budget.update(budget=120, sent_last_hour=60)
    if why == "slow":
        active.budget["gap_s"] = 61
    if why == "refused":
        active.budget["last_status"] = 429
    if why == "error":
        active.state["error"] = "timeout"
    if why == "broken":
        active.state.clear()
    if why == "unmetered":
        active.budget["sent_last_hour"] = 0
    assert not ud._active_refresh(rows, active.now[0])
    assert not active.calls


def test_replaced_offer_one_read_per_minute_for_700_callers_and_outages_return_to_normal(active, monkeypatch):
    first = ud.board(wait=True)
    assert first["rows"][0]["line"] == 14.5 and ud.next_wait() == 60
    active.body.update(feed(oid="replacement", line=15.5))
    active.now[0] += 59
    assert ud.board(wait=True) == first
    active.now[0] += 1
    with ThreadPoolExecutor(max_workers=30) as ex:
        reads = list(ex.map(lambda _: ud.board(wait=True), range(700)))
    assert len(active.calls) == 2
    assert all((len(b["rows"]) == 1 and b["rows"][0]["line"] in (14.5, 15.5)) for b in reads)
    second = ud.board(wait=True)
    assert second["rows"][0]["line"] == 15.5 and second["at"] == first["at"] + 60
    assert second["rows"][0]["id"] == "replacement"
    def down(*a, **k):
        raise OSError("no response")
    monkeypatch.setattr(ud, "_http_get", down)
    active.now[0] += 60
    failed = ud.board(wait=True)
    assert failed["at"] == second["at"] and failed["rows"] == second["rows"] and failed["error"]
    assert ud.next_wait() == ud.REFRESH == 300
    active.now[0] += 299
    assert ud.board(wait=True) == failed and len(active.calls) == 3
    ud._BOARD.update(fails=100000, at=first["at"] - 2000)
    assert ud.next_wait() == 600


def test_spare_capacity_loss_does_not_erase_or_accelerate_the_last_feeds(active):
    assert ud.board(wait=True)["rows"]
    active.now[0] += 60
    active.budget.update(sent_last_hour=140)
    assert ud.board(wait=True)["rows"] and ud.next_wait() == ud.REFRESH
    active.now[0] += 60
    ud.board(wait=True)
    assert len(active.calls) == 2


def test_failed_thread_creation_leaves_board_readable_and_retryable(active, monkeypatch):
    old = ud.board(wait=True)
    active.now[0] += 60
    def no_thread(*a, **k):
        raise RuntimeError("cannot start")
    monkeypatch.setattr(ud, "threading", SimpleNamespace(Thread=no_thread))
    assert ud.board() == old and not ud._BUSY[0]
    assert ud.board(wait=True)["at"] == active.now[0]


def test_line_lock_and_freshness_use_actual_times_not_text_or_older_pass():
    clock = datetime.now(timezone.utc)
    now = clock.timestamp()
    # Starts ten minutes later, written as an earlier time in another offset.
    start = (clock + timedelta(minutes=10)).astimezone(timezone(timedelta(hours=-6)))
    r = {"start": start.isoformat(), "alt": False, "_board_at": ud.stamp(now)}
    allowed = server.board_gradable({"underdog": {"at": now - server.FEED_GRADE_MAX_S - 1}}, now)
    assert allowed(r, clock.isoformat())
    r["start"] = (clock - timedelta(minutes=1)).astimezone(timezone(timedelta(hours=2))).isoformat()
    assert not allowed(r, clock.isoformat())
    r["start"] = start.isoformat()
    r["_board_at"] = ud.stamp(now - server.FEED_GRADE_MAX_S - 10)
    assert not server.board_gradable({"underdog": {"at": now}}, now)(r, clock.isoformat())


@pytest.mark.parametrize("bad", ["error", "no_rows", "failed"])
def test_prune_uses_current_read_and_does_not_drop_a_different_failed_feed(monkeypatch, bad):
    def pp():
        if bad == "error":
            raise RuntimeError("warming")
        if bad == "no_rows":
            return {"state": "ok"}
        return {"state": "failed", "rows": []}
    monkeypatch.setattr(prizepicks, "board", pp)
    monkeypatch.setattr(ud, "board", lambda: {"at": time.time(), "rows": [{"id": "new"}]})
    monkeypatch.setattr(server, "BOARD", {k: {} for k in ("old", "new", "pp:other")})
    assert server.prune_board(server._current_cs2_feeds()) == 1
    assert set(server.BOARD) == {"new", "pp:other"}
