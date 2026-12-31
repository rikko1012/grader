"""A standard-line request and a ready-board repair share one NBA/NFL grader."""
from concurrent.futures import ThreadPoolExecutor
import json
import threading

import pytest

import grade_every as grades
import workspace_api as api
import workspace_listings as listings
import workspace_ready as ready
import workspace_sports as sports
from tests.test_board_withdrawal_1229 import _case, _keys
from tests.test_current_sports_card_1228 import _Srv
from tests.test_early_supersede_1229 import _pull
from tests.test_primary_withdrawal_1229 import _merge


def _card(monkeypatch, sport, pinned):
    p = _case(monkeypatch, sport)
    monkeypatch.setenv("SCOUT_GRADE_INTERRUPT_1229", "1")
    monkeypatch.setattr(grades, "_OUT", {})
    monkeypatch.setattr(grades, "_LOCKS", {})
    monkeypatch.setattr(grades, "STATS", grades.STATS.copy())
    monkeypatch.setattr(api, "_STD_FAILED", {})
    monkeypatch.setattr(api, "_STD_READY", {})
    p.kept = next(k for k in p.snap["index"] if k != p.key)
    assert sports.current_line(sport, *p.kept)
    if not pinned:
        p.prev["at"] = p.now - listings.READ_TTL - 1
    assert bool(sports.current_line(sport, *p.kept)) == pinned
    p.line = lambda key: api._line_answer(_Srv(), sport, *key, foreground=True)
    return p


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("pinned", [False, True])
@pytest.mark.parametrize("when", ["read", "grade", "encoded"])
def test_surviving_card_gets_current_standard_and_no_retired_input_is_committed(monkeypatch, sport, pinned, when):
    p = _card(monkeypatch, sport, pinned)
    data = json.loads(p.prev["body"])
    data["records"] *= 512
    p.prev["body"] = listings._dump(data)
    fn = {"read": "as_offered", "grade": "view", "encoded": "build"}[when]
    real, calls = getattr(grades, fn), []
    pin, pins = sports.current_line, []

    def observe(*args, **kwargs):
        result = real(*args, **kwargs)
        calls.append(1)
        if len(calls) == (1 if when == "encoded" else 32):
            _pull(p)
        return result

    def player(*args, **kwargs):
        pins.append(1)
        return pin(*args, **kwargs)

    monkeypatch.setattr(grades, fn, observe)
    monkeypatch.setattr(sports, "current_line", player)
    built = grades.STATS["built"]
    status, body = p.line(p.kept)
    assert status == 200 and grades.STATS["built"] == built + 1
    if when != "encoded":
        assert 32 <= len(calls) < len(data["records"])
    assert len(pins) < 16  # The row checkpoints never re-open a player.
    published = grades._OUT[sport, None]
    assert published["src"] is listings.LIVE[sport]["body"]
    assert _keys(published) == _keys(p.old) - {p.key}
    assert not api._STD_FAILED and grades.mark(sport) == published["id"]
    assert p.line(p.key) is None
    reopened = p.line(p.kept)
    first, latest = json.loads(body), json.loads(reopened[1])
    # An unpinned card keeps the observation of its own read. Its terms,
    # grade, stake, history and surviving companion lines are unchanged.
    for doc in (first, latest):
        assert doc["record"]["offer"]["offer_id"] == p.kept[1]
        assert p.key[1] not in json.dumps(doc)
    if not pinned:
        assert first["record"]["offer"].pop("seen_at") <= latest["record"]["offer"].pop("seen_at")
    assert first == latest
    assert grades._OUT[sport, None] is published
    got = ready._inline(p.srv, sport, p.make, "offer withdrawn")
    assert got["body"] is published["body"] and grades.STATS["built"] == built + 1


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("pinned", [False, True])
def test_repair_already_waiting_for_the_grade_shares_the_replacement(monkeypatch, sport, pinned):
    p = _card(monkeypatch, sport, pinned)
    real = grades.build
    contested, release = threading.Event(), threading.Event()
    calls = []

    def waiting(*args, **kwargs):
        calls.append(args[1])
        if len(calls) == 1:
            contested.set()
            assert release.wait(3)
        return real(*args, **kwargs)

    monkeypatch.setattr(grades, "build", waiting)
    with ThreadPoolExecutor(max_workers=2) as pool:
        card = pool.submit(p.line, p.kept)
        try:
            assert contested.wait(2)
            _pull(p)
            board = pool.submit(ready._inline, p.srv, sport, p.make, "offer withdrawn")
        finally:
            release.set()
        assert card.result(4)[0] == 200
        assert _keys(board.result(4)) == _keys(p.old) - {p.key}
    assert calls == [p.prev["body"], listings.LIVE[sport]["body"]]
    assert not api._STD_FAILED and grades._OUT[sport, None]["body"] is ready._READY[sport]["body"]


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("pinned", [False, True])
def test_ordinary_grading_and_incomplete_inventory_do_not_restart(monkeypatch, sport, pinned):
    p = _card(monkeypatch, sport, pinned)
    real, calls = grades.build, []

    def changed(*args, **kwargs):
        calls.append(1)
        report = real(*args, **kwargs)
        latest = _merge(p, p.now-70, p.rows[:1])
        assert not latest["omit"]
        return report

    monkeypatch.setattr(grades, "build", changed)
    assert api.std_ready(p.srv, sport, card=p.kept, published=(p.snap, p.prev) if pinned else None) is (True if pinned else None)
    assert len(calls) == 1 and grades._OUT[sport, None]["src"] is p.prev["body"]
    assert not api._STD_FAILED and _keys(grades._OUT[sport, None]) == _keys(p.old)


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("fault", ["snapshot", "same", "hold", "expired", "price", "exchange", "proof", "future"])
def test_unpinned_alternative_requires_a_live_replacement_without_extra_reads(monkeypatch, sport, fault):
    p = _card(monkeypatch, sport, False)
    real, calls = grades.build, []
    views = []

    def fetch(*args):
        views.append(1)
        return listings.LIVE[sport]

    def updated(*args, **kwargs):
        calls.append(args[1])
        result = real(*args, **kwargs)
        _pull(p)
        live = listings.LIVE[sport]
        if fault == "snapshot": sports._SNAP[sport] = dict(p.snap)
        if fault == "same": live["body"] = p.prev["body"]
        if fault == "hold": live["hold"] = p.now
        if fault == "expired": live["stop"] = p.now
        if fault == "price": p.snap["price_due"] = p.now
        if fault == "exchange": p.snap["exchange_due"] = p.now
        if fault == "proof": live["proof_until"] = p.now
        if fault == "future": live["at"] = p.now + 1
        return result

    monkeypatch.setattr(listings, "view", fetch)
    monkeypatch.setattr(grades, "build", updated)
    status, body = p.line(p.kept)
    assert status == 200 and json.loads(body)["record"]["offer"]["offer_id"] == p.kept[1]
    assert calls == [p.prev["body"]] and len(views) == 1  # the ordinary standard read
    assert not api._STD_FAILED
    # Expired or future removal metadata has no authority over an earlier grade.
    if fault in ("future", "expired"):
        assert grades._OUT[sport, None]["src"] is p.prev["body"]
    else:
        assert not grades._OUT
