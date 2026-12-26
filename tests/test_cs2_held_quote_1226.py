"""The line can share a forecast. A one-sided offer must still cover its own payout."""
from copy import deepcopy
from datetime import datetime, timezone
import json

import pytest

import grade_every as ge
import server
import slip_quality as sq
import workspace_api as api
from tests.workspace_fixture import default_rows


@pytest.mark.parametrize("ua", ["0", "1"])
@pytest.mark.parametrize("case", ["supported", "missing", "closed", "opposite", "below", "modified"])
def test_native_underdog_payout_after_chance_sharing(monkeypatch, ua, case):
    for flag in ("SCOUT_GRADE_EVERY", "SCOUT_ONE_CHANCE", "SCOUT_GEN_SOURCE_HOLDS", "SCOUT_ONESIDED_STAKE_RULE"):
        monkeypatch.setenv(flag, "1")
    monkeypatch.setenv("SCOUT_UNITS_ALL", ua)
    monkeypatch.setattr(api.lc, "contained", lambda *a: False)
    raw, peer = default_rows()[:2]
    if case in ("missing", "closed"):
        # Contradictory old display flags and a historical floor.
        raw.update(unavailable=True if case == "missing" else server.SIDE_NOT_OFFERED, units=.5, units_model=0.)
    else:
        raw.update(lower=None, under_available=False, price_lower=None)
        if case == "opposite":
            peer.update(side="Less", p=.64)
        elif case == "below":
            peer.update(p=.505, grade="Lean", model_grade="Lean")
        elif case == "modified":
            raw.update(higher=.80)
    live, lead = api.record_of(raw), api.record_of(peer)
    saved = deepcopy(live)
    ge.reset()
    body = json.dumps(dict(sport="cs2", records=[lead, live], feeds={})).encode()
    seen = json.loads(ge.board_body("cs2", body, wait=True))["records"][1]
    leg = ge.for_slips("cs2", [lead, live])[1]
    for current in (seen, ge.member_row("cs2", live), leg):
        s = current["scout"]
        if case == "supported":
            assert s["p_side"] == peer["p"] and s["units"] == .5
        else:
            assert not s.get("units") and not s.get("units_model") and s["no_stake"] == "model_zero"
            if case == "below":
                assert "break-even" in s["stake_reason"]
    assert (sq.exclusion(leg, datetime.now(timezone.utc), None, True) is None) == (case == "supported")
    assert live == saved
    ge.reset()
