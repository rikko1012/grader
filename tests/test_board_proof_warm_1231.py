"""A grade proof can expire a second after publication. Do not renew its clock."""
import contextlib
from types import SimpleNamespace

import pytest

import workspace_ready as wr
from tests.test_board_withdrawal_1229 import _case, _keys


def setup_pass(monkeypatch, now):
    import img_index
    for attr in ("_FAILED", "_RUNNING", "_ENDED"):
        monkeypatch.setattr(wr, attr, {})
    monkeypatch.setattr(wr, "_ASKED", dict.fromkeys(wr.SPORTS, now))
    monkeypatch.setattr(wr.membudget, "optional_room", lambda: True)
    monkeypatch.setattr(wr.membudget, "optional_turn", lambda: contextlib.nullcontext(True))
    monkeypatch.setattr(wr.background_turn, "turn", lambda *a, **kw: contextlib.nullcontext())
    monkeypatch.setattr(img_index, "index", lambda *a, **kw: None)
    monkeypatch.setattr(wr, "_cards", lambda *a, **kw: None)


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_hard_proof_gets_one_early_replacement_with_actual_current_board(sport, monkeypatch):
    p = _case(monkeypatch, sport)
    setup_pass(monkeypatch, p.now)
    wr._ASKED.pop(next(s for s in wr.SPORTS if s != sport))
    old = p.old
    old.update(at=p.now - 14, until=p.now - 13, proof_until=p.now - 13)
    assert wr._why_not(p.srv, sport, old, p.now) == "price or list ended"
    assert not wr._late_ok(old, "price or list ended", p.now)
    wr._ENDED[sport] = p.now - 14
    assert wr.warm_once(p.srv, p.make, p.now) == [sport]
    assert wr._READY[sport] is not old
    assert _keys(wr._READY[sport]) == _keys(old)
    assert old["proof_until"] == old["until"] == p.now - 13
    assert wr.warm_once(p.srv, p.make, p.now) == []
    assert p.made == [sport]


def fake_pass(monkeypatch):
    wall = [1000.]
    setup_pass(monkeypatch, wall[0])
    monkeypatch.setattr(wr, "time", SimpleNamespace(time=lambda: wall[0]))
    monkeypatch.setattr(wr, "withdrawn", lambda s, basis, now: basis == "withdrawn")
    monkeypatch.setattr(wr, "_why_not", lambda srv, sport, e, now: (
        "offer withdrawn" if e.get("listing_basis") == "withdrawn" else
        "price or list ended" if e["until"] <= now else None))
    monkeypatch.setattr(wr, "_due", lambda *a: False)
    monkeypatch.setattr(wr, "_READY", {
        "nba": dict(until=990., proof_until=None),
        "nfl": dict(until=991., proof_until=991.),
    })
    wr._ENDED.update(nba=970., nfl=990.)
    runs = []
    def run(srv, sport, make, token):
        runs.append(sport)
        wr._ENDED[sport] = wall[0]
        wr._RUNNING.pop(sport)
        return True
    monkeypatch.setattr(wr, "_run", run)
    return wall, runs, run


def test_once_per_hard_expiry_then_fall_back_to_ordinary_retry(monkeypatch):
    wall, runs, _ = fake_pass(monkeypatch)
    assert wr.warm_once(None, None) == ["nfl", "nba"]
    wall[0] += wr.LEAST_S
    assert wr.warm_once(None, None) == []
    wall[0] += wr.AGAIN_S - wr.LEAST_S
    assert wr.warm_once(None, None) == ["nba", "nfl"]
    assert runs == ["nfl", "nba", "nba", "nfl"]


@pytest.mark.parametrize("reason", ["too_soon", "soft", "future", "failed", "not_requested", "pressure", "active"])
def test_no_rush_through_other_gates(monkeypatch, reason):
    wall, runs, _ = fake_pass(monkeypatch)
    wr._ASKED.pop("nba")
    if reason == "too_soon":
        wr._ENDED["nfl"] = wall[0] - wr.LEAST_S + .1
        wr._READY["nfl"].update(until=999., proof_until=999.)
    elif reason == "soft":
        wr._READY["nfl"].pop("proof_until")
    elif reason == "future":
        wr._READY["nfl"]["proof_until"] = 1001.
    elif reason == "failed":
        wr._FAILED["nfl"] = 1001.
    elif reason == "not_requested":
        wr._ASKED["nfl"] -= wr.ASKED_S
    elif reason == "pressure":
        monkeypatch.setattr(wr.membudget, "optional_room", lambda: False)
    elif reason == "active":
        wr._RUNNING["nfl"] = object()
    assert wr.warm_once(None, None) == []
    assert not runs


def test_recheck_current_time_after_slow_withdrawal_not_at_loop_start(monkeypatch):
    wall, runs, run = fake_pass(monkeypatch)
    wr._READY["nba"]["listing_basis"] = "withdrawn"
    wr._READY["nfl"].update(until=1001., proof_until=1001.)
    wr._ENDED["nfl"] = 999.
    def slower(srv, sport, make, token):
        if sport == "nba":
            wall[0] += 10.
        return run(srv, sport, make, token)
    monkeypatch.setattr(wr, "_run", slower)
    assert wr.warm_once(None, None) == ["nba", "nfl"]
    assert runs == ["nba", "nfl"]


def test_a_confirmed_withdrawal_still_comes_first(monkeypatch):
    wall, runs, _ = fake_pass(monkeypatch)
    wr._READY["nba"]["listing_basis"] = "withdrawn"
    assert wr.warm_once(None, None) == ["nba", "nfl"]


@pytest.mark.parametrize("seconds,first", [(7, "nfl"), (90, "nba")])
def test_imminent_proof_uses_a_due_turn_before_routine_work(monkeypatch, seconds, first):
    # A busy interval leaves only one spare slot. Both background refreshes
    # are already due, but only NFL may lose a hard clock during the pass.
    wall, runs, _ = fake_pass(monkeypatch)
    wr._READY["nba"].update(until=1100.)
    wr._READY["nfl"].update(until=wall[0]+seconds, proof_until=wall[0]+seconds)
    monkeypatch.setattr(wr, "_due", lambda *a: True)
    monkeypatch.setattr(wr.membudget, "optional_room", lambda: not runs)
    assert wr.warm_once(None, None) == [first]
    assert wr._READY["nfl"]["proof_until"] == 1000.+seconds


def test_imminent_proof_does_not_add_an_extra_poll(monkeypatch):
    wall, runs, _ = fake_pass(monkeypatch)
    wr._READY["nba"].update(until=1100.)
    wr._READY["nfl"].update(until=1002., proof_until=1002.)
    assert wr.warm_once(None, None) == []
    assert runs == []
