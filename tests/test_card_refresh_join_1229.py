"""Only already running shared publications may delay a member detail."""
import json
import threading
import time

import pytest

import board_handoff
import grade_every as grades
import self_audit
import smoke_ns
import workspace_api as api
import workspace_listings as listings
import workspace_sports as sports
from tests.test_current_player_grades_1229 import _expired, _get, _never_wait
from tests.test_listed_ud_renewal_1229 import _slate
from tests.test_member_inventory_1213 import Response
from tests.test_single_player_renewal_1229 import _single


def install(mp, p):
    p.srv._INFLIGHT = {}
    p.srv._RG = threading.Lock()
    mp.setenv("SCOUT_FOREGROUND_JOIN_1229", "1")
    mp.setattr(sports, "snapshot", lambda srv, lg: sports._SNAP[lg])
    mp.setattr(listings, "view", lambda srv, lg, snap: listings.LIVE[lg])
    mp.setattr(api, "std_ready", _never_wait)
    return p.srv._INFLIGHT


class Turn:
    def __init__(self, srv, publish):
        self.srv, self.publish, self.budgets = srv, publish, []

    def wait(self, timeout):
        assert not self.srv._RG.locked()
        assert 0 < timeout <= 2
        self.budgets.append(timeout)
        return self.publish()


def key(sport, gen, *suffix):
    return smoke_ns.shared_key(("ws_period_listings", sport, gen, *suffix))


@pytest.mark.parametrize("mode", ["listing", "primary", "both", "research", "revision",
                                  "withdrawn", "missing", "expired", "lock", "mismatched",
                                  "superseded", "timeout", "flag", "background", "already_gone"])
def test_verified_primary_ages_during_audit_grade(monkeypatch, mode):
    # A previously pinned tap can spend longer in the full audit-backed
    # grade than the remaining snapshot / listing TTL. shared() returns
    # the old result while refreshing it. Only a fresh pair can answer.
    p = _expired(monkeypatch, "nfl", "prizepicks")
    std_ready, make, read = api.std_ready, grades._make, api._line_for
    active = install(monkeypatch, p)
    monkeypatch.setattr(api, "std_ready", std_ready)
    monkeypatch.setattr(self_audit, "holds_of", lambda lg: {p.key: {"player": p.x["name"]}})
    monkeypatch.setattr(grades, "current_player_card", lambda *a: pytest.fail("bypassed audit"))
    if mode == "flag":
        monkeypatch.setenv("SCOUT_FOREGROUND_JOIN_1229", "0")
    if mode == "lock":
        rec = json.loads(p.x["rec"])
        rec["event"]["lock_utc"] = listings._iso(p.now + 6)
        p.x["rec"] = listings._dump(rec)
    if mode in ("primary", "both"):
        p.snap["at"] = p.now - sports.BOARD_TTL + 5
    if mode != "primary":
        p.view["at"] = p.now - listings.READ_TTL + 5
    assert sports.current_line(p.lg, *p.key)
    builds, reads = [], []

    def grade(*args):
        builds.append(1)
        answer = make(*args)
        monkeypatch.setattr(time, "time", lambda: p.now + 6)
        if mode == "already_gone":
            listings.LIVE[p.lg] = dict(p.view, omit={p.key})
        return answer

    def detail(*args):
        reads.append(args[-1])
        answer = read(*args)
        if mode == "superseded" and len(reads) == 2:
            listings.LIVE[p.lg] = dict(p.view, omit={p.key})
        return answer

    def primary():
        sports._SNAP[p.lg] = dict(p.snap, at=time.time())
        return True

    def listing():
        if mode == "timeout":
            return False
        fresh = dict(p.view, at=time.time())
        if mode == "withdrawn":
            fresh["omit"] = {p.key}
        if mode == "missing":
            fresh["missing"] = {p.key: time.time()}
        if mode == "expired":
            fresh["proof_until"] = time.time()
        if mode == "mismatched":
            fresh["gen"] += 1
        listings.LIVE[p.lg] = fresh
        return True

    monkeypatch.setattr(grades, "_make", grade)
    monkeypatch.setattr(api, "_line_for", detail)
    if mode in ("primary", "both"):
        active[board_handoff.primary_key(p.lg)] = Turn(p.srv, primary)
    if mode != "primary":
        active[key(p.lg, p.snap["gen"])] = Turn(p.srv, listing)
    if mode == "background":
        assert api._line_answer(p.srv, p.lg, *p.key) is None
    elif mode in ("research", "revision"):
        shared = p.srv.shared
        p.srv.shared = lambda key, fn, ttl, wait=None: shared(key, fn, ttl)
        q = dict(sport=p.lg, book=p.book, id=p.key[1], rev=p.x["rev"] if mode == "research" else "old")
        status, raw = api.get_player_research(Response(), p.srv, q, None, None, None)
        if mode == "research":
            assert status == 200 and json.loads(raw)["identity"]["revision"] == p.x["rev"]
        else:
            assert (status, raw) == (409, {"error": "offer_changed"})
    else:
        status, raw = _get(p)
        if mode in ("primary", "listing", "both"):
            assert status == 200
            shown = json.loads(raw)["record"]["scout"]
            assert shown["source_hold"] == "chance_withheld" and shown["units"] == 0
            assert reads[-1][0] is sports._SNAP[p.lg] and reads[-1][1] is listings.LIVE[p.lg]
        else:
            assert status == 404
    assert builds == [1]
    assert len(reads) == (2 if mode in ("primary", "listing", "both", "research", "revision", "superseded") else 1)
    assert all(len(event.budgets) == (0 if mode in ("flag", "background", "already_gone") else 1)
               for event in active.values())


@pytest.mark.parametrize("lg", ["nba", "nfl"])
@pytest.mark.parametrize("book", ["underdog", "prizepicks"])
@pytest.mark.parametrize("mode", ["listing", "primary", "expiry", "switch"])
def test_join_the_publication_already_being_made(monkeypatch, lg, book, mode):
    p = _expired(monkeypatch, lg, book)
    active = install(monkeypatch, p)
    expected = _get(p)
    assert expected[0] == 200
    if mode in ("primary", "switch"):
        sports._SNAP[lg] = dict(p.snap, at=p.now-sports.BOARD_TTL, gen=p.snap["gen"]-int(mode=="switch"))
        def primary():
            sports._SNAP[lg] = p.snap
            return True
        active[board_handoff.primary_key(lg)] = Turn(p.srv, primary)
    if mode != "primary":
        stale = dict(p.view, at=p.now-listings.READ_TTL, gen=sports._SNAP[lg]["gen"])
        listings.LIVE[lg] = stale
        suffix = ()
        if mode == "expiry":
            stale["stop"] = p.now
            suffix = (p.now,)
        def publish():
            listings.LIVE[lg] = p.view
            return True
        active[key(lg, p.snap["gen"], *suffix)] = Turn(p.srv, publish)
    assert _get(p) == expected
    assert all(len(t.budgets) == 1 for t in active.values())
    assert grades._OUT[lg, None] is p.old


@pytest.mark.parametrize("lg", ["nba", "nfl"])
def test_inventory_can_join_the_merged_listing(monkeypatch, lg):
    p = _slate(monkeypatch, lg)
    p.srv = type("Reader", (), {})()
    active = install(monkeypatch, p)
    expected = api._line_answer(p.srv, lg, *p.key, foreground=True)
    assert expected[0] == 200
    listings.LIVE[lg] = dict(p.view, at=p.view["at"]-listings.READ_TTL)
    def renew():
        listings.LIVE[lg] = p.view
        return True
    event = active[key(lg, p.snap["gen"])] = Turn(p.srv, renew)
    assert api._line_answer(p.srv, lg, *p.key, foreground=True) == expected
    assert len(event.budgets) == 1


@pytest.mark.parametrize("reason", ["flag", "another", "source", "wrong_gen", "timeout", "withdrawn", "expired", "hold", "idle"])
def test_an_event_is_never_proof(monkeypatch, reason):
    p = _expired(monkeypatch)
    active = install(monkeypatch, p)
    calls = []
    monkeypatch.setattr(api, "std_ready", lambda *a, **kw: calls.append(1) or False)
    listings.LIVE[p.lg] = dict(p.view, at=p.now-listings.READ_TTL)
    def publish():
        if reason == "timeout":
            return False
        if reason == "withdrawn":
            p.view["omit"].add(p.key)
        if reason == "expired":
            p.view["proof_until"] = p.now
        if reason == "hold":
            p.view["hold"] = p.now
        listings.LIVE[p.lg] = p.view
        return True
    event = Turn(p.srv, publish)
    if reason == "flag":
        monkeypatch.setenv("SCOUT_FOREGROUND_JOIN_1229", "0")
    if reason != "idle":
        active[key("nfl" if reason == "another" else p.lg, "source" if reason == "source" else p.snap["gen"] + int(reason == "wrong_gen"))] = event
    assert _get(p)[0] == 404
    assert len(event.budgets) == int(reason in ("timeout", "withdrawn", "expired", "hold"))
    assert len(calls) <= 1


def test_a_declined_single_does_not_hide_a_replacement_single(monkeypatch):
    import time
    p = _single(monkeypatch)
    monkeypatch.setattr(time, "time", lambda: p.now + 4)
    install(monkeypatch, p)
    original = grades.current_player_card
    calls = []
    def switch(*args):
        calls.append(listings.LIVE[p.lg])
        if len(calls) == 1:
            listings.LIVE[p.lg] = dict(p.view)
            return None
        return original(*args)
    monkeypatch.setattr(grades, "current_player_card", switch)
    assert _get(p)[0] == 200
    assert len(calls) == 2 and calls[0] is not calls[1]


def test_a_failed_single_is_not_retried_on_the_same_publication(monkeypatch):
    import time
    p = _single(monkeypatch)
    monkeypatch.setattr(time, "time", lambda: p.now + 4)
    install(monkeypatch, p)
    calls = []
    monkeypatch.setattr(grades, "current_player_card", lambda *args: calls.append(True))
    monkeypatch.setattr(api, "std_ready", lambda *a, **kw: False)
    assert _get(p)[0] == 404
    assert calls == [True]


def test_one_deadline_for_both_publications(monkeypatch):
    p = _expired(monkeypatch)
    active = install(monkeypatch, p)
    now = [12.0]
    monkeypatch.setattr(api.time, "monotonic", lambda: now[0])

    def primary():
        now[0] += 1.75
        return True

    first = active[board_handoff.primary_key(p.lg)] = Turn(p.srv, primary)
    second = active[key(p.lg, p.snap["gen"])] = Turn(p.srv, lambda: False)
    assert api._join_card_refresh(p.srv, p.lg)
    assert first.budgets == [2.0] and second.budgets == [.25]


@pytest.mark.parametrize("lg", ["nba", "nfl"])
def test_renewal_that_retires_inventory_cannot_return_the_old_card(monkeypatch, lg):
    p = _slate(monkeypatch, lg)
    p.srv = type("Reader", (), {})()
    active = install(monkeypatch, p)
    listings.LIVE[lg] = dict(p.view, at=p.view["at"]-listings.READ_TTL)
    def pull():
        listings.LIVE[lg] = dict(p.view, cards={}, omit={p.key})
        return True
    event = active[key(lg, p.snap["gen"])] = Turn(p.srv, pull)
    assert api._line_answer(p.srv, lg, *p.key, foreground=True) is None
    assert len(event.budgets) == 1


def test_new_single_arrives_during_the_last_detail_read(monkeypatch):
    import time
    p = _single(monkeypatch)
    monkeypatch.setattr(time, "time", lambda: p.now + 4)
    install(monkeypatch, p)
    initial = listings.LIVE[p.lg]
    original, detail = grades.current_player_card, api._line_for
    calls = []
    def build(*args):
        calls.append(listings.LIVE[p.lg])
        return None if calls[-1] is initial else original(*args)
    def publish(*args):
        got = detail(*args)
        if len(args) == 4:
            listings.LIVE[p.lg] = dict(initial)
        return got
    monkeypatch.setattr(grades, "current_player_card", build)
    monkeypatch.setattr(api, "_line_for", publish)
    assert _get(p)[0] == 200
    assert len(calls) == 2 and calls[0] is not calls[1]
