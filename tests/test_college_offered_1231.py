"""The offered side's own estimate on college lines survives the board's end-of-offer stamp, and ends with it."""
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
