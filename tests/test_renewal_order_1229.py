"""Do necessary repairs before spending the same single turn on a usable board."""
import threading

import pytest

import board_handoff
import img_index
import league_ready as league
import workspace_newsports as wn
import workspace_ready as wr
import workspace_sports as ws
from tests.test_board_withdrawal_1229 import _case, _merge
from tests.test_league_ready_1223 import site  # noqa: F401


@pytest.mark.parametrize("state,expected", [
    ("withdrawn", ["nfl", "nba"]), ("prior_miss", ["nba", "nfl"]),
    ("cooldown", ["nba"]), ("quiet", ["nba"]), ("running", ["nba"]),
    ("pressure", []), ("failed", ["nba"]),
])
def test_withdrawn_line_before_routine_refresh(monkeypatch, state, expected):
    p = _case(monkeypatch, "nfl")
    for name in ("_FAILED", "_ENDED", "_RUNNING", "_CARD_READ"):
        monkeypatch.setattr(wr, name, {})
    monkeypatch.setattr(img_index, "index", lambda *a, **kw: None)
    monkeypatch.setattr(wr.membudget, "optional_room", lambda: state != "pressure")
    monkeypatch.setitem(ws._SNAP, "nba", dict(p.snap))
    wr._READY["nba"] = dict(p.old, listing_basis=None, at=p.now - 40, until=p.now+90)
    wr._ASKED.update(nba=p.now, nfl=p.now)
    p.old.update(at=p.now - 40, until=p.now+90)
    if state != "prior_miss":
        _merge(p, p.now - 58, p.rows)
        assert wr._why_not(p.srv, "nfl", p.old, p.now) == "offer withdrawn"
    if state == "cooldown":
        wr._ENDED["nfl"] = p.now - 1
    if state == "failed":
        wr._FAILED["nfl"] = p.now + 5
    if state == "quiet":
        wr._ASKED["nfl"] -= wr.ASKED_S + 1
    if state == "running":
        wr._RUNNING["nfl"] = threading.Event()
    turns = []

    def refresh(srv, sport, make, optional, token):
        assert optional and wr._RUNNING[sport] is token
        turns.append(sport)
        return True

    monkeypatch.setattr(wr, "refresh", refresh)
    assert wr.warm_once(p.srv, None, p.now) == expected
    assert turns == expected


def test_same_body_new_deadline_advances_next_refresh(site, monkeypatch):
    monkeypatch.setattr(board_handoff, "on", lambda: False)
    monkeypatch.setattr(league, "_first_page", lambda *a: None)
    now = site["now"]
    original = site["get"]("nhl")
    now[0] += league.FRESH_S
    # The new service proof has a shorter lifetime despite identical bytes.
    wn._SNAP["nhl"].update(at=now[0], price_due=now[0]+19)
    league._DUE.add("nhl")
    assert site["warm"](ready=lambda: False) == ["nhl"]
    assert league._READY["nhl"] is original
    assert original["hard"] == now[0]+19
    due = league._next("nhl", now[0])
    assert due == original["hard"] - wr.LEAD_S
    assert league._why_not("nhl", original, original["hard"]) == "document too old"


@pytest.mark.parametrize("due", ["1", "0"])
@pytest.mark.parametrize("time_left", [0, 5, 15])
def test_short_proof_goes_first_only_when_due(site, monkeypatch, time_left, due):
    monkeypatch.setenv("SCOUT_LEAGUE_DUE_0102", due)
    monkeypatch.setattr(board_handoff, "on", lambda: False)
    monkeypatch.setattr(league, "_first_page", lambda *a: None)
    now = site["now"]
    site["get"]("cfb")
    nhl = site["get"]("nhl")
    now[0] += league.WARM_S
    nhl["hard"] = now[0]+time_left
    # Same two jobs as before. Do not move the unopened CBB board ahead.
    result = site["warm"]()
    # On: among opened boards the first to run out goes first. Off: only one that is due passes the board made before it.
    assert result == (["nhl", "cfb", "cbb"] if due == "1" or time_left <= wr.LEAD_S else ["cfb", "nhl", "cbb"])
    assert site["most"] == 1
    assert len(set(result)) == len(result)
