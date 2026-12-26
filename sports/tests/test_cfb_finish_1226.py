"""Bounded CFB cold pass. No carry-forward of identity, history, or forecasts."""
from types import SimpleNamespace

import pytest

from sports.new_sports import cfb_window as cw, member_research as mr
from sports.tests.test_cfb_usage_1217 import build, stamp


@pytest.fixture(autouse=True)
def enabled(monkeypatch):
    for key in ("SCOUT_CFB_BOOK_CACHE", "SCOUT_CFB_FORM_WAIT", "SPORTS_CFB_GROUP_HISTORY_1217",
                "SPORTS_CFB_WINDOW_REUSE"):
        monkeypatch.setenv(key, "1")


def test_only_matched_cross_book_players_keep_slots(monkeypatch):
    players = [f"cfb:espn:{i}" for i in range(150)]
    rows = [dict(offer=dict(platform=book, pid=pid)) for book in ("prizepicks", "underdog")
            for pid in players]
    rows[150]["link"] = {"player_id": "cfb:espn:wrong"}
    rows[151]["forecast"] = {}
    rows[152]["offer"]["platform"] = "prizepicks"

    def resolve(o, *a, **kw):
        return dict(resolved=o["pid"] != players[3], player_id=o["pid"])

    monkeypatch.setattr(cw.identity, "resolve", resolve)
    monkeypatch.setattr(cw, "prime", lambda *a: 0)

    def prepare():
        return cw.prepare(rows, [], [], stamp(0), {}, "full", None, cw.time.monotonic() + 10, None)

    shared = prepare()
    assert shared == tuple(players[4:])
    calls = []

    def read(pid):
        calls.append(pid)
        return [pid, len(calls)]

    cache = cw.shared_reader(read, shared)
    first = [cache(pid) for pid in players]
    assert [cache(pid) for pid in players[4:92]] == first[4:92]
    assert cache(players[92]) != first[92]
    assert cw.shared_reader(read, shared)(players[4]) != first[4]
    monkeypatch.setenv("SCOUT_CFB_BOOK_CACHE", "0")
    assert not prepare()


@pytest.mark.parametrize("seconds,deadline,size,stop", [
    (60, 42, 1000, 27), (60, 29, 1643, 18), (20, 42, 1643, 20), (60, None, 1643, 0),
    (60, 42, 999, 0)])
def test_finish_budget_never_borrows_cpu_or_later_sport_reserve(monkeypatch, seconds, deadline, size, stop):
    assert cw.wait_limit(0, seconds, deadline, size) == stop
    monkeypatch.setenv("SCOUT_CFB_FORM_WAIT", "0")
    assert cw.wait_limit(0, seconds, deadline, size) == 0


@pytest.mark.parametrize("wall,cpu,when,deadline,seconds,on,finish", [
    (18, 4, 1071, 42, 60, "1", True),
    (18, 11, 1071, 42, 60, "1", False),
    (18, 4, 1071, 42, 60, "0", False),
    (18, 4, 1071, 29, 60, "1", False),
    (18, 4, 1071, 42, 18, "1", False),
    (27, 4, 1071, 42, 60, "1", False),
    (18, 4, 20, 42, 60, "1", False),
])
def test_only_remaining_current_logs_can_finish(tmp_path, monkeypatch, wall, cpu, when, deadline, seconds, on, finish):
    doc, _ = build(tmp_path, monkeypatch)
    offer = doc["rows"][0]["offer"]
    rows = [dict(offer=dict(offer, offer_id=str(i), line=100+i/10)) for i in range(1643)]
    rows[-1]["link"] = {"event_id": "cfb:espn:wrong"}
    rows.append(dict(offer=dict(offer), forecast={"kept": True}))
    original = mr.identity.resolve
    clock = [0, 0, 0]

    def verify(*args, **kw):
        proof = original(*args, **kw)
        clock[2] += 1
        if clock[2] == when:
            clock[:2] = [wall, cpu]
        return proof

    monkeypatch.setenv("SCOUT_CFB_FORM_WAIT", on)
    monkeypatch.setattr(cw, "prepare", lambda *args: None)
    monkeypatch.setattr(mr.identity, "resolve", verify)
    monkeypatch.setattr(mr, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(mr, "process_time", lambda: clock[1])
    metrics = {}
    got = mr.attach(tmp_path/"cfb", "cfb", rows, stamp(0), 4_000_000, seconds, metrics=metrics,
                    form_deadline=deadline)
    assert got == (1642 if finish else when)
    assert metrics.get("cfb_wait_rechecked", 0) == (572 if finish else 0)
    if not finish:
        reason = "cfb_cpu_deferred" if cpu >= 11 else "cfb_wall_deferred"
        assert metrics[reason] == metrics["history_time_deferred"] == 1643 - when
    assert metrics["meetings_deferred"] == 1
    assert rows[-1]["forecast"] == {"kept": True} and "research_log" not in rows[-2]
    assert [r["offer"]["offer_id"] for r in rows[:-1]] == [str(i) for i in range(1643)]
    assert all("research_log" in r and not r.keys() & {"forecast", "policy"} for r in rows[:got])
