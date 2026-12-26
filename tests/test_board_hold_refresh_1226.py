"""A new safety veto preempts old member copies, without suppressing normal warm sharing."""
from contextlib import contextmanager
import json
import threading
import time
from types import SimpleNamespace

import pytest

import background_turn
import board_first
import grade_every as ge
import league_ready
import publication_watch
import server
import workspace_api as api
import workspace_expansion
import workspace_ready
from tests.test_slip_expansion_1126 import exp  # noqa: F401
from tests.test_workspace_all_sports import env, fresh  # noqa: F401
from tests.test_member_hold_1226 import offer, packet


@pytest.mark.parametrize("sport", ["cs2", "soccer", "tennis"])
def test_new_hold_preempts_member_and_compressed_caches(monkeypatch, sport):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.delenv("SCOUT_GRADE_EVERY_WAIT", raising=False)
    monkeypatch.setenv("SCOUT_GEN_SOURCE_HOLDS", "1")
    monkeypatch.setenv("SCOUT_PUBLICATION_WATCH", "0")
    ge.reset()
    # An idle turn is unavailable on this simulated busy host. The deferred
    # work is run synchronously for deterministic counts, without a sleep.
    calls = []
    @contextmanager
    def deny(*args, **kw):
        calls.append(kw)
        yield False
    monkeypatch.setattr(background_turn, "allocation", deny)
    monkeypatch.setattr(ge, "threading", SimpleNamespace(Lock=threading.Lock,
                                                         Thread=lambda **kw: SimpleNamespace(start=kw["target"])))
    clear, held = offer(sport, "withheld"), offer(sport, "withheld")
    s = clear["scout"]
    s.update(p_side=.64, p_over=.64, p_under=.36, grade="B+", units=1.)
    s.pop("chance_withheld")
    if sport == "cs2":
        held["scout"] = dict(s, units=0., units_model=0., no_stake="model_zero", stake_reason="Exposure limit")
    def publish(previous, rec, note):
        index = {"o1": ({"exposure_hold": "Exposure limit"} if rec is held else {}) if sport == "cs2" else {"rec": rec}}
        body = packet(sport, dict(rec, note=note))
        rev = publication_watch.hold_revision(previous, index, body, cs2=sport == "cs2")
        return dict(index=index, body=body, hold_rev=rev, at=time.time())
    def member(snap):
        body = api._member_body(sport, snap["body"], snap)
        return json.loads(body)["records"][0]["scout"]["units"]

    a = publish(None, clear, "open")
    b = publish(a, clear, "ordinary refresh")
    c = publish(b, held, "new veto")
    d = publish(c, held, "same veto")
    e = publish(d, clear, "released")
    assert a["hold_rev"] == b["hold_rev"] < c["hold_rev"] == d["hold_rev"] == e["hold_rev"]
    initial = ge.STATS["built"]
    assert member(a) == 1 and all(member(b) == 1 for _ in range(4))
    assert len(calls) == 1 and ge.STATS["built"] == initial + 1
    assert all(member(c) == 0 for _ in range(4)) and len(calls) == 1
    assert ge.STATS["built"] == initial + 2
    assert member(d) == 0 and len(calls) == 2
    assert ge.STATS["built"] == initial + 2

    sources = ("same", set(), ())
    monkeypatch.setattr(league_ready, "_sources", lambda *args: sources)
    monkeypatch.setattr(workspace_ready, "_sources", lambda *args: sources)
    monkeypatch.setattr(league_ready, "_slot", lambda sport: c)
    monkeypatch.setattr(board_first, "_board_now", lambda sport: c)
    now = time.time()
    old = dict(at=now, snap_at=a["at"], same=sources[0], have=set(), prices=(), until=now+60,
               hard=now+60, hold_rev=a["hold_rev"])
    why = league_ready._why_not(sport, old, now)
    assert why == "switch or hold changed" and not league_ready._late_ok(sport, old, why, now)
    assert not board_first._usable(server, sport, old, now)
    new = dict(old, hold_rev=c["hold_rev"])
    assert not league_ready._why_not(sport, new, now) and board_first._usable(server, sport, new, now)
    ge.reset()


def test_cs2_lower_limit_expires_an_earlier_copy():
    def change(old, new):
        return publication_watch.hold_revision(dict(hold_rev=5, index={1: old}, body=b"initial"),
                                               {1: new}, b"changed", cs2=True)
    normal = dict(units=1.)
    capped = dict(units=.5, units_full=1., cap_n=7)
    floor = dict(capped, units_model=0.)
    assert change(normal, capped) == change(capped, floor) == 6
    assert change(floor, capped) == change(capped, normal) == change(floor, floor) == 5
    for reason in (dict(available=False), dict(side_unavailable=True), dict(unavailable=True), dict(hltv_retry=True)):
        assert change(normal, reason) == 6


@pytest.mark.parametrize("sport", ["cs2", "soccer", "tennis"])
def test_published_snapshot_advances_once_for_a_new_hold(exp, sport, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    def build():
        fresh()
        if sport == "cs2":
            server._GB.clear()
            api._build(server)
            return api._SNAP["hold_rev"]
        workspace_expansion._build(server, sport)
        return workspace_expansion._SNAP[sport]["hold_rev"]
    initial = build()
    if sport == "cs2":
        exp.rows[0]["hltv_retry"] = True
    else:
        f = next(iter(exp.exp["docs"][sport]["forecasts"].values()))
        f.update(sample=0, lean_cap={"version": workspace_expansion.ELIG_HOLD_VERSIONS[0]})
    assert build() == build() == initial + 1
