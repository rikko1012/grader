"""A listing can finish renewing in std_ready, after the foreground join."""
import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

import grade_every as grades
import self_audit
import workspace_api as api
import workspace_listings as listings
import workspace_sports as sports
from tests.test_card_refresh_join_1229 import Turn, key
from tests.test_current_player_grades_1229 import _expired, _get
from tests.test_member_inventory_1213 import Response


def _renewing(mp, readers=1):
    p = _expired(mp, "nba", "prizepicks")
    p.srv._RG = threading.Lock()
    p.flight = Turn(p.srv, lambda: False)
    p.srv._INFLIGHT = {key(p.lg, p.snap["gen"]): p.flight}
    mp.setenv("SCOUT_FOREGROUND_JOIN_1229", "1")
    mp.setattr(api, "_STD_READY", {})
    mp.setattr(sports, "snapshot", lambda *_: sports._SNAP[p.lg])
    listings.LIVE[p.lg] = dict(p.view, at=p.now - listings.READ_TTL)
    p.full, p.merges = [], []
    board = grades.board_body

    def full(*args, **kw):
        p.full.append(True)
        return board(*args, **kw)

    def view(*args):
        p.merges.append(True)
        if len(p.merges) == readers + 1:
            listings.LIVE[p.lg] = p.view
        return listings.LIVE[p.lg]

    mp.setattr(grades, "board_body", full)
    mp.setattr(listings, "view", view)
    return p


def test_reacquire_after_the_required_view_before_a_full_league_grade(monkeypatch):
    p = _renewing(monkeypatch)
    calls = []
    line = api._line_for

    def detail(*args):
        lock = api._STD_READY.get(p.lg)
        assert not lock or not lock.locked()
        calls.append(len(args) == 5)
        return line(*args)

    monkeypatch.setattr(api, "_line_for", detail)
    status, body = _get(p)
    assert status == 200 and not p.full and grades._OUT[p.lg, None] is p.old
    assert calls == [False, True] and len(p.flight.budgets) == 1 and len(p.merges) == 2
    assert p.srv.built == 1 and not api._STD_FAILED
    raw = line(p.srv, p.lg, *p.key, (p.snap, p.view))[1]
    grades.board_body(p.lg, p.view["body"], wait=True)
    assert body == grades.card_body(p.lg, *p.key, raw)
    assert json.loads(body)["record"]["scout"]["units"] == 0


@pytest.mark.parametrize("reason", ["expiry", "omitted", "missing", "moved", "stale", "audit", "history", "startup"])
def test_incomplete_receipts_still_use_full_checks(monkeypatch, reason):
    p = _renewing(monkeypatch)
    if reason == "expiry":
        p.view["stop"] = p.now
    if reason in ("moved", "missing"):
        p.view[reason][p.key] = True
    if reason == "omitted":
        p.view["omit"].add(p.key)
    if reason == "stale":
        p.snap["at"] = p.now - sports.BOARD_TTL
    if reason == "audit":
        monkeypatch.setattr(self_audit, "board_body", lambda sport, body, snap: bytes(bytearray(body)))
    if reason == "history":
        p.view["proof_until"] = p.now
    if reason == "startup":
        grades._OUT.clear()
    status, _ = _get(p)
    if reason == "omitted":
        assert status == 404 and not p.full
    else:
        assert len(p.full) == 1
    assert len(p.flight.budgets) <= 1


def test_same_card_and_research_use_a_single_shared_detail(monkeypatch):
    p = _renewing(monkeypatch, readers=2)
    shared, std = p.srv.shared, api.std_ready
    together = threading.Barrier(2)
    guard = threading.Lock()

    def read(key, compute, **kw):
        with guard:
            return shared(key, compute)

    def waiting(*a, **kw):
        # Both requests tried the existing join before a fresh view landed.
        together.wait(timeout=3)
        return std(*a, **kw)

    monkeypatch.setattr(api, "std_ready", waiting)
    monkeypatch.setattr(p.srv, "shared", read)
    query = dict(sport=p.lg, book=p.book, id=p.key[1], rev=p.x["rev"])
    with ThreadPoolExecutor(max_workers=2) as pool:
        card = pool.submit(_get, p)
        research = pool.submit(api.get_player_research, Response(), p.srv, query, None, None, None)
        status, line = card.result(5)
        companion, raw = research.result(5)
    assert status == companion == 200
    assert json.loads(raw)["identity"]["revision"] == json.loads(line)["record"]["offer"]["revision"]
    assert not p.full and grades._OUT[p.lg, None] is p.old
    assert len(p.merges) == 3 and len(p.flight.budgets) == 2
    assert p.srv.built == 2  # One raw player card and its companion.


@pytest.mark.parametrize("when", ["before_read", "during_grade"])
def test_withdrawal_after_the_signal_never_leaks_the_previous_card(monkeypatch, when):
    p = _renewing(monkeypatch)
    std, grade = api.std_ready, grades.current_player_card
    renewed = []

    def after(*a, **kw):
        result = std(*a, **kw)
        if result is api._CARD_RENEWED:
            renewed.append(True)
            if when == "before_read":
                listings.LIVE[p.lg] = dict(p.view, omit={p.key})
        return result

    def withdraw(*a, **kw):
        result = grade(*a, **kw)
        listings.LIVE[p.lg] = dict(p.view, omit={p.key})
        return result

    monkeypatch.setattr(api, "std_ready", after)
    monkeypatch.setattr(grades, "current_player_card", withdraw)
    assert _get(p)[0] == 404 and renewed == [True]
    assert len(p.flight.budgets) == 1
