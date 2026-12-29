"""A verified same-price tap advances the board and its first pages, never the reverse."""
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

import board_first as first
import board_handoff as handoff
import workspace_api as api
import workspace_listings as wl
import workspace_ready as wr
import workspace_sports as ws
from tests.test_board_withdrawal_1229 import _case
from tests.test_current_sports_card_1228 import publish


@pytest.fixture(autouse=True)
def local(monkeypatch):
    monkeypatch.setattr(wr, "_CARD_READ", {})
    monkeypatch.setattr(wr, "_RUNNING", {})


def roll(p, age=4, advance=1):
    view = wl.LIVE[p.lg]
    p.snap = dict(p.snap, gen=p.snap["gen"] + advance, as_of=wl._iso(p.now - age))
    ws._SNAP[p.lg] = p.snap
    wl.LIVE[p.lg] = p.view = dict(view, gen=p.snap["gen"], at=p.now - 1)
    return p.snap, p.view


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("inventory", [True, False])
def test_member_tap_marks_only_the_successful_current_pair(monkeypatch, sport, inventory):
    p = publish(monkeypatch, sport)
    key = next(iter(p.view["cards"])) if inventory else p.key
    monkeypatch.setattr(api, "_line_once", lambda *a, **kw: (200, b"ok"))
    assert api._line_answer(p.srv, sport, *key) == (200, b"ok")
    assert not wr._CARD_READ
    assert api._line_answer(p.srv, sport, *key, foreground=True) == (200, b"ok")
    assert wr._CARD_READ == {sport: (p.snap["gen"], p.now - 35)}


@pytest.mark.parametrize("bad", [None, (404, b"gone"), (503, b"try later")])
def test_no_new_authority_from_a_failed_or_retired_read(monkeypatch, bad):
    p = publish(monkeypatch)
    monkeypatch.setattr(api, "_line_once", lambda *a, **kw: bad)
    assert api._line_answer(p.srv, p.lg, *p.key, foreground=True) == bad
    assert not wr._CARD_READ
    old = p.snap, p.view
    roll(p)
    wr.opened(p.lg, old)
    assert not wr._CARD_READ


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_replaced_forecast_closes_grace_preview_and_restart_even_at_equal_line(monkeypatch, sport):
    p = _case(monkeypatch, sport)
    first._one(sport, *first._PENDING.pop(sport))
    before, missing = first.get_all(p.srv, [sport])
    assert not missing and sport in dict(handoff._answers(p.srv, p.now))
    pin = roll(p)
    assert p.answer() is p.old
    wr.opened(sport, pin)
    assert wr._why_not(p.srv, sport, p.old, p.now) == "forecast replaced"
    assert first.get_all(p.srv, [sport]) == (None, [sport])
    assert sport not in dict(handoff._answers(p.srv, p.now))
    p.old["until"] = p.now - 1
    got = p.answer()
    assert got is not p.old and got["gen"] == p.snap["gen"] and p.made == [sport]
    assert got["body"] == api._league_board(p.srv, sport)[0]
    assert p.answer() is got
    first._one(sport, *first._PENDING.pop(sport))
    after, missing = first.get_all(p.srv, [sport])
    assert not missing and after is not before
    assert not wr._why_not(p.srv, sport, got, p.now)


@pytest.mark.parametrize("scenario", ["same", "older", "missing", "unconfirmed", "future", "reset", "wrong_pair", "other_league"])
def test_ordinary_polls_and_untrusted_inputs_do_not_block_the_warm_board(monkeypatch, scenario):
    p = _case(monkeypatch)
    pin = roll(p, {"same":35, "older":80, "future":-20}.get(scenario, 3))
    if scenario == "missing":
        p.snap.pop("as_of")
    elif scenario == "wrong_pair":
        p.view["gen"] -= 1
    if scenario != "unconfirmed":
        wr.opened("nba" if scenario == "other_league" else p.lg, pin)
    if scenario == "reset":
        roll(p, advance=-3)
        assert not wr._earlier(p.lg, p.old["listing_basis"], p.now)
        return
    assert p.answer() is p.old and not p.made


def test_an_older_pass_and_a_wave_of_readers_cannot_republish_previous_grade(monkeypatch):
    p = _case(monkeypatch, "nba")
    earlier = api._league_board(p.srv, p.lg)
    wr.opened(p.lg, roll(p))
    assert wr.keep(p.srv, p.lg, *earlier, wr._sources(p.lg, p.now)) is None
    active = threading.Event()
    release = threading.Event()
    make = p.make

    def slow(*args):
        active.set()
        assert release.wait(3)
        return make(*args)

    p.make = slow
    with ThreadPoolExecutor(max_workers=12) as pool:
        readers = [pool.submit(p.answer) for _ in range(12)]
        try:
            assert active.wait(2)
        finally:
            release.set()
        got = [f.result(timeout=3) for f in readers]
    assert len(p.made) == 1 and all(x is wr._READY[p.lg] and x is not p.old for x in got)
