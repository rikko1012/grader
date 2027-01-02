"""Room for one assembly must not always go to the first name in SPORTS."""
import pytest

import workspace_ready as wr
from tests.test_board_proof_warm_1231 import fake_pass


@pytest.mark.parametrize("case,first", [
    ("aging", "nfl"), ("fresh", "nba"), ("both", "nfl"),
    ("withdrawn", "nba"), ("expired proof", "nba"), ("off", "nba"),
])
def test_urgency_then_closest_board_deadline(monkeypatch, case, first):
    wall, runs, _ = fake_pass(monkeypatch)
    now = wall[0]
    monkeypatch.setenv("SCOUT_MAJOR_FAIR_WARM_0102", "0" if case == "off" else "1")
    monkeypatch.setattr(wr, "_due", lambda *a: True)
    wr._ENDED.update(nba=now-25, nfl=now-25)
    wr._READY["nba"].update(snap_at=now - (122 if case == "both" else 40), until=now+100)
    wr._READY["nfl"].update(snap_at=now - (44 if case == "fresh" else 145), until=now+120, proof_until=None)
    if case == "withdrawn":
        wr._READY["nba"]["listing_basis"] = "withdrawn"
    if case == "expired proof":
        wr._READY["nba"].update(proof_until=now-3, until=now-3)
    monkeypatch.setattr(wr.membudget, "optional_room", lambda: not runs)
    assert wr.warm_once(None, None) == [first]
    assert runs == [first]


@pytest.mark.parametrize("room", [True, False])
def test_local_skip_only_stops_peers_when_capacity_is_gone(monkeypatch, room):
    wall, runs, run = fake_pass(monkeypatch)
    monkeypatch.setenv("SCOUT_MAJOR_FAIR_WARM_0102", "1")
    wr._READY["nfl"].update(proof_until=None)
    wr._ENDED["nfl"] = wall[0] - 30

    def attempt(srv, sport, make, token):
        run(srv, sport, make, token)
        return sport != "nba"

    monkeypatch.setattr(wr, "_run", attempt)
    monkeypatch.setattr(wr.membudget, "optional_room", lambda: room or not runs)
    assert wr.warm_once(None, None) == (["nfl"] if room else [])
    assert runs == (["nba", "nfl"] if room else ["nba"])
    assert not wr._RUNNING
