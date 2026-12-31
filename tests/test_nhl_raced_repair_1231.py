"""A shared refresh can replace a stale NHL snapshot during a short demanded repair."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from types import SimpleNamespace
import threading

import pytest

import board_handoff as bh
import grade_every as ge
import league_ready as lr
import member_coverage
import server
import workspace_api as api
import workspace_newsports as wn
from tests.test_league_ready_1223 import site  # noqa: F401


@pytest.fixture
def race(site, monkeypatch):
    monkeypatch.setenv("SCOUT_LEAGUES_READY", "1")
    monkeypatch.setattr(lr, "_RUNS", {})
    monkeypatch.setattr(lr, "_first_page", lambda *args: None)
    monkeypatch.setattr(bh, "FIRST_WAIT_S", 2.)
    monkeypatch.setattr(bh, "first", lambda *_: None)
    st = site
    clock = st["now"]
    prior = st["get"]("nhl")
    clock[0] += 2
    stale = st["put"]("nhl", 2)
    key = bh.primary_key("nhl")
    first = wn._SNAP["nhl"]
    first.update(hold_rev=2, price_due=clock[0]+150, history_until=clock[0]+140, price_flags=wn._price_flags("nhl"))
    assert lr._why_not("nhl", prior, clock[0]) == "switch or hold changed"
    hit = (clock[0], 200, stale, clock[0]+80)
    clock[0] += 25
    st["inputs"] = ((), (("dabble", 1, (1,)),), None, None, ())
    monkeypatch.setattr(server, "_RESULTS", {key: hit})
    monkeypatch.setattr(server, "_INFLIGHT", {})
    monkeypatch.setattr(server, "_RES_BYTES", [0., 0.])
    monkeypatch.setattr(server, "_build_shared", lambda key, compute, **kwargs: compute())
    monkeypatch.setattr(wn, "enabled", lambda: {"nhl"})
    monkeypatch.setattr(bh, "_RETRIES", {})
    monkeypatch.setattr(bh, "_WAITING_FOR", {})
    monkeypatch.setattr(api, "_sport_q", lambda *_: "nhl")
    monkeypatch.setattr(api, "_v3_request", lambda *_: True)
    monkeypatch.setattr(member_coverage, "preparing", lambda *args: nullcontext())
    monkeypatch.setenv("SCOUT_BOARD_STALE_S", "60")
    ready, release = threading.Event(), threading.Event()
    case = SimpleNamespace(clock=clock, first=first, latest=None, reads=[], builds=[], grades=[], waits=[],
                           before=lambda: None, during=lambda: None, when="grades", state=st)
    snapshot, compress, wait = wn.snapshot, server.compress_br, bh.wait_first

    def read(*args):
        case.reads.append(1)
        return snapshot(*args)

    def refresh(srv, sport):
        case.builds.append(sport)
        assert release.wait(3)
        clock[0] += .035
        body = st["put"]("nhl", 3)
        case.latest = wn._SNAP["nhl"]
        case.latest.update(hold_rev=3, price_flags=wn._price_flags("nhl"),
                           price_due=clock[0]+91, history_until=clock[0]+79)
        ready.set()
        return 200, body

    def publish():
        release.set()
        assert ready.wait(2)
        case.before()

    def grade(sport, body, *, wait):
        assert wait and sport == "nhl"
        case.grades.append(body)
        if body is stale and case.when == "grades":
            publish()
        return body[:-1] + b',"graded":true}'

    def packed(*args):
        result = compress(*args)
        if len(case.grades) == 1 and case.when == "compression":
            publish()
        elif len(case.grades) == 2:
            case.during()
        return result

    def waiting(ev):
        case.waits.append(ev)
        wait(ev)

    monkeypatch.setattr(bh, "wait_first", waiting)
    monkeypatch.setattr(wn, "snapshot", read)
    monkeypatch.setattr(wn, "_build", refresh)
    monkeypatch.setattr(ge, "board_body", grade)
    monkeypatch.setattr(ge, "tail_body", lambda sport, body, attached, **kw: attached)
    monkeypatch.setattr(api, "_with_comparison", lambda sport, snap, body, *a: body)
    monkeypatch.setattr(server, "compress_br", packed)
    yield case
    release.set()
    for event in list(server._INFLIGHT.values()) + list(lr._RUNS.values()):
        assert event.wait(3)
    assert case.reads == [1] and case.builds == ["nhl"]


def demand():
    handler = SimpleNamespace(headers={}, _br_body=lambda: False, send=lambda status, body, *a, **kw: (status, body))
    return api.get_board(handler, server, {}, None, None, "board")


STARTING = (503, {"error": "board_starting"})


@pytest.mark.parametrize("when", ["grades", "compression"])
def test_an_already_published_replacement_reaches_the_same_request(race, when):
    race.when = when
    got = demand()
    new = race.latest
    assert got == (200, new["body"][:-1] + b',"graded":true}')
    assert race.grades == [race.first["body"], new["body"]]
    e = lr._READY["nhl"]
    assert e["hold_rev"] == 3 and e["snap_at"] == new["at"] and e["hard"] == new["history_until"]
    assert demand() == got and len(race.waits) == 1 and not lr._RUNS and not bh._RETRIES


def test_one_repair_worker_and_one_wait_per_caller(race, monkeypatch):
    together = threading.Barrier(5)
    wait = bh.wait_first

    def join(event):
        together.wait(2)
        wait(event)

    monkeypatch.setattr(bh, "wait_first", join)
    race.before = lambda: together.wait(2)
    with ThreadPoolExecutor(max_workers=4) as pool:
        replies = list(pool.map(lambda _: demand(), range(4)))
    assert replies == [(200, race.latest["body"][:-1] + b',"graded":true}')] * 4
    assert len(race.waits) == 4 and len(set(race.waits)) == 1
    assert len(race.grades) == 2 and not lr._RUNS


@pytest.mark.parametrize("reason", ["replay", "old_document", "no_revision", "clock", "off", "flags", "price",
                                    "history", "policy", "withdrawal", "deadline"])
def test_no_second_assembly_without_proof_of_a_new_usable_publication(race, monkeypatch, reason):
    ticks = [200.]
    monkeypatch.setattr(lr, "time", SimpleNamespace(time=lambda: race.clock[0], monotonic=lambda: ticks[0]))

    def invalidate():
        current = race.latest
        if reason == "replay": current["body"] = race.first["body"]
        if reason == "old_document": current["built_at"] = race.first["built_at"]
        if reason == "no_revision": current["hold_rev"] = 1
        if reason == "clock": current["at"] = race.clock[0]+1
        if reason == "off": monkeypatch.setattr(wn, "enabled", lambda: set())
        if reason == "flags": current["price_flags"] = ("old",)
        if reason == "price": current["price_due"] = race.clock[0]
        if reason == "history": current["history_until"] = race.clock[0]
        if reason == "policy": monkeypatch.setenv("SCOUT_PRICE_COMPARISON", "changed")
        if reason == "withdrawal": race.state["inputs"] = ((), (), None, None, ())
        if reason == "deadline": ticks[0] += bh.FIRST_WAIT_S

    race.before = invalidate
    assert demand() == STARTING
    assert race.grades == [race.first["body"]] and len(race.waits) == 1
    assert not lr._RUNS and bh._RETRIES == {"nhl": {"switch or hold changed": 1}}


@pytest.mark.parametrize("reason", ["body", "replace", "next_document", "hold", "price", "history", "policy", "withdrawal",
                                    "new_prices", "flags", "clock"])
def test_last_check_rejects_a_second_change_during_compression(race, monkeypatch, reason):
    def invalidate():
        current = race.latest
        if reason == "body": current["body"] = race.first["body"]
        if reason == "replace": wn._SNAP["nhl"] = dict(current)
        if reason == "next_document":
            race.clock[0] += .1
            wn._SNAP["nhl"] = dict(current, body=b'{"sport":"nhl","records":[4]}',
                                   hold_rev=4, at=race.clock[0], built_at=race.clock[0])
        if reason == "hold": current["hold_rev"] += 1
        if reason == "price": current["price_due"] = race.clock[0]
        if reason == "history": race.clock[0] = current["history_until"]
        if reason == "policy": monkeypatch.setenv("SCOUT_PRICE_COMPARISON", "changed")
        if reason == "withdrawal": race.state["inputs"] = ((), (), None, None, ())
        if reason == "new_prices": race.state["inputs"] = ((), (("dabble", 3, (2,)),), None, None, ())
        if reason == "flags": current["price_flags"] = ("other",)
        if reason == "clock": race.clock[0] -= 1

    race.during = invalidate
    assert demand() == STARTING
    assert len(race.grades) == 2 and len(race.waits) == 1 and not lr._RUNS
    assert lr._why_not("nhl", lr._READY["nhl"], race.clock[0])


@pytest.mark.parametrize("reason", ["rollback", "assembly_failed", "replacement_lost"])
def test_an_abandoned_second_assembly_cannot_revive_retired_bytes(race, reason):
    def abandon():
        if reason == "rollback":
            wn._SNAP["nhl"] = race.first
        elif reason == "assembly_failed":
            raise ValueError("failed to pack the new publication")
        else:
            wn._SNAP.pop("nhl")

    race.during = abandon
    assert demand() == STARTING
    assert len(race.waits) == 1 and len(race.grades) == 2 and not lr._RUNS and not lr._FAILED
    assert lr._why_not("nhl", lr._READY["nhl"], race.clock[0])


def test_second_assembly_does_not_grant_another_wait(race, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    monkeypatch.setattr(bh, "FIRST_WAIT_S", .15)

    def hold():
        entered.set()
        assert release.wait(2)

    race.during = hold
    try:
        assert demand() == STARTING and entered.is_set()
        assert len(race.waits) == 1 and not race.waits[0].is_set()
    finally:
        release.set()
    assert race.waits[0].wait(2)
    assert demand()[0] == 200 and len(race.waits) == 1 and len(race.grades) == 2


@pytest.mark.parametrize("reason", ["clock", "hold", "history", "proof", "expiry", "off", "flags", "withdrawal", "policy"])
def test_final_reader_check_after_the_price_observation(race, monkeypatch, reason):
    sources = lr._sources
    changed = []

    def read(sport, now):
        out = sources(sport, now)
        if not changed and lr._READY["nhl"]["hold_rev"] == 3:
            changed.append(True)
            if reason == "clock": race.clock[0] -= 1
            if reason == "hold": race.latest["hold_rev"] += 1
            if reason == "history": race.latest["history_until"] = now
            if reason == "proof": lr._READY["nhl"]["proof_until"] = now
            if reason == "expiry": race.clock[0] = race.latest["price_due"]
            if reason == "off": monkeypatch.setattr(wn, "enabled", lambda: set())
            if reason == "flags": race.latest["price_flags"] = ("changed",)
            if reason == "withdrawal": race.state["inputs"] = ((), (), None, None, ())
            if reason == "policy": monkeypatch.setenv("SCOUT_PRICE_COMPARISON", "changed")
        return out

    monkeypatch.setattr(lr, "_sources", read)
    assert demand() == STARTING
    assert changed and len(race.grades) == 2 and len(race.waits) == 1 and not lr._RUNS
    # The very next member cannot pick up the rejected answer in soft grace.
    rejected = lr._READY["nhl"]
    why = lr._why_not("nhl", rejected, race.clock[0])
    assert why and not lr._late_ok("nhl", rejected, why, race.clock[0])


def test_ending_comparison_still_leaves_only_the_verified_new_board(race, monkeypatch):
    import supplemental_quotes as sq
    for name in ("SCOUT_BOARD_GRACE", "SCOUT_LEAGUES_READY_WARM", "SCOUT_PRICE_ROWS_KEEP"):
        monkeypatch.setenv(name, "1")
    monkeypatch.setattr(lr.membudget, "optional_turn", lambda mb: nullcontext(True))

    def attach(sport, snap, body, *args):
        if snap is race.first:
            return body
        now = race.clock[0]
        extra = sq._tail([dict(sport=sport, comparison_only=True, slip_ok=False, scout={"units": 0},
                               offer=dict(platform="splash", offer_id="1",
                                          seen_at=sq._iso(now-2), expires_at=sq._iso(now+1)))])
        full = body[:-1] + extra + b"}"
        sq._keep(sport, body, None, None, now, now+1, full, now+1, extra, extra)
        return full

    def after(srv, sport, body, snap, *args):
        if snap is race.latest:
            race.clock[0] += 1

    monkeypatch.setattr(api, "_with_comparison", attach)
    monkeypatch.setattr(lr, "_first_page", after)
    got = demand()
    assert got == (200, race.latest["body"][:-1] + b',"graded":true}')
    assert len(race.grades) == 2 and lr._READY["nhl"]["hard"] == race.clock[0]


def test_new_offer_uses_real_grader_and_existing_audit_hold(site, monkeypatch):
    import json
    import socket
    import self_audit
    from tests.test_board_first_1222 import line, board_of

    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_NS_RESEARCH_SYNC_1228", "1")
    monkeypatch.setenv(wn.switch_name("nhl"), "1")
    monkeypatch.setattr(self_audit, "enabled", lambda: True)
    key = ("underdog", "u7")
    monkeypatch.setattr(self_audit, "_STATE", dict(self_audit._STATE, loaded=True, holds={"nhl": {key: {}}}))
    monkeypatch.setattr(self_audit, "_CACHE", {})
    monkeypatch.setattr(ge, "_OUT", {})
    monkeypatch.setattr(lr, "_first_page", lambda *a: None)
    monkeypatch.setattr(bh, "first", lambda *a: None)
    monkeypatch.setattr(socket.socket, "connect", lambda *args: pytest.fail("unexpected network request"))
    site["get"]("nhl")
    calls = []

    def publish(value):
        now = site["now"][0]
        record = line(7, now, sport="nhl", stat="shots_on_goal", period="full_game", ln=value)
        snap = dict(body=board_of([record], "nhl"), at=now, built_at=now, index={key: {"rec": record}},
                    price_due=now+101, history_until=now+90, price_flags=wn._price_flags("nhl"))
        wn._bind_research(wn._SNAP["nhl"], snap)
        wn._SNAP["nhl"] = snap
        return snap

    def read(srv, sport):
        calls.append(sport)
        return wn._SNAP[sport]

    compress = server.compress_br

    def renewal(*args):
        got = compress(*args)
        if wn._SNAP["nhl"] is first:
            site["now"][0] += .035
            publish(3.5)
        return got

    first = publish(2.5)
    site["now"][0] += 25
    monkeypatch.setattr(api, "_league_snapshot", read)
    monkeypatch.setattr(server, "compress_br", renewal)
    answer = lr.answer(server, "nhl", api._ready_board)
    new = wn._SNAP["nhl"]
    assert calls == ["nhl"] and first["hold_rev"] < answer["hold_rev"] == new["hold_rev"]
    graded = ge._OUT[("nhl", None)]
    assert not graded.get("failures") and graded["src"] is not new["body"]
    assert json.loads(graded["src"])["records"][0]["scout"]["chance_withheld"] is True
    rec, = json.loads(lr._text(server, answer))["records"]
    assert rec["offer"]["line"] == 3.5 and rec["scout"]["hold"]
    assert rec["scout"]["source_hold"] == "chance_withheld" and rec["scout"]["units"] == 0
    assert all(rec["scout"][key] is None for key in ("grade", "side", "p_side", "p_over", "p_under"))
