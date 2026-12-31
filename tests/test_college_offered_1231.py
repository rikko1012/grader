"""The offered side's own estimate on college lines survives the board's end-of-offer stamp, and ends with it."""
import json
from copy import deepcopy

import pytest
import grade_every as g
from tests.test_offered_probability_1228 import NOW, stamp
from tests import test_offered_probability_1228 as base
from tests.test_grade_every_1223 import on  # noqa: F401


@pytest.mark.parametrize("sport", ["cfb", "cbb"])
def test_the_stamp_neither_hides_nor_extends_the_estimate(monkeypatch, sport):
    got = []
    monkeypatch.setattr(base, "check_views", lambda rec, *a, **k: got.append(deepcopy(rec)) or g.view(rec, now=NOW))
    try:
        base.test_worker_policy_chance_must_agree_with_joined_forecast(monkeypatch, sport)
    except (AssertionError, KeyError, IndexError):
        pass                                                 # only the built row is needed here
    rec = got[0]
    assert rec["offer"]["expires_at"] and rec["offered_proof"]
    assert g.view(rec, now=NOW)["scout"]["offered_estimate"]["p"] == .37
    early = deepcopy(rec)
    early["offer"]["expires_at"] = stamp(NOW - 1)            # the offer itself ended: nothing to estimate
    assert not g.view(early, now=NOW)["scout"].get("offered_estimate")
    late = deepcopy(rec)
    late["offer"]["expires_at"] = stamp(NOW + 5000)          # a later stamp never carries it past its proof
    until = late["offered_proof"][2]
    assert not g.view(late, now=until)["scout"].get("offered_estimate")
    moved = deepcopy(rec)
    moved["offer"]["line"] += 1
    assert not g.view(moved, now=NOW)["scout"].get("offered_estimate")


@pytest.mark.parametrize("sport", ["cfb", "cbb"])
def test_a_kept_board_ends_the_estimate_with_an_offer_shorter_than_its_proof(monkeypatch, sport):
    got = []
    monkeypatch.setattr(base, "check_views", lambda rec, *a, **k: got.append(deepcopy(rec)) or g.view(rec, now=NOW))
    try:
        base.test_worker_policy_chance_must_agree_with_joined_forecast(monkeypatch, sport)
    except (AssertionError, KeyError, IndexError):
        pass
    rec, clock = got[0], [NOW]
    proof = rec["offered_proof"][2]
    assert proof > NOW + 3
    rec["offer"]["expires_at"] = stamp(NOW + 3)
    monkeypatch.setattr(g.time, "time", lambda: clock[0])
    raw = base.body(rec, sport=sport)                        # the same bytes every time: the kept answer is asked again

    def shown():
        return json.loads(g.board_body(sport, raw))["records"][0]["scout"]
    first = shown()
    assert first["offered_estimate"]["until"] == first["alternate_until"] == NOW + 3
    clock[0] = NOW + 2.9
    assert shown()["offered_estimate"]["p"] == .37
    for clock[0] in (NOW + 3, NOW + 3.1, proof - .1, proof):
        assert not shown().get("offered_estimate")
