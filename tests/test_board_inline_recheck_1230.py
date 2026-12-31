"""A demanded replacement can encounter a new price panel or a hard hold mid-build."""
import json
import time

import pytest

import board_handoff
import grade_every
import nfl_listing_prices as prices
import self_audit
import supplemental_quotes
import workspace_ready as ready
import workspace_sports
from tests.test_board_withdrawal_1229 import _case, _keys, _merge


@pytest.fixture(params=["nba", "nfl"])
def expired(monkeypatch, request):
    sources, holds = ready._sources, self_audit.holds_of
    p = _case(monkeypatch, request.param)
    monkeypatch.setattr(ready, "_RUNNING", {})
    monkeypatch.setattr(ready, "_CARD_READ", {})
    monkeypatch.setattr(ready, "_sources", sources)
    monkeypatch.setattr(self_audit, "_STATE", {"loaded": True, "gen": 10, "holds": {}})
    monkeypatch.setattr(self_audit, "_CACHE", {})
    monkeypatch.setattr(self_audit, "enabled", lambda: True)
    monkeypatch.setattr(self_audit, "holds_of", holds)
    monkeypatch.setattr(supplemental_quotes, "_inputs", lambda *_: ((), (), None, None, ()))
    p.token = "before"
    monkeypatch.setattr(prices, "panel", lambda now, sport: (now + 300, (), (p.token,)))
    p.old["same"], p.old["have"], p.old["prices"] = sources(p.lg, p.now)
    p.old["until"] = p.old["proof_until"] = p.now - 1
    assert ready._why_not(p.srv, p.lg, p.old, p.now) == "price or list ended"
    return p


@pytest.mark.parametrize("proof", ["0", "1"])
def test_new_panel_before_grading_finishes_on_one_demanded_read(monkeypatch, expired, proof):
    p = expired
    monkeypatch.setenv("SCOUT_BOARD_PANEL_PROOF_1231", proof)

    def snapshot(*_):
        p.token = "after"
        return p.snap

    monkeypatch.setattr(workspace_sports, "snapshot", snapshot)
    before = grade_every.STATS["built"]
    got = p.answer()
    assert p.answer() is got and ready._READY[p.lg] is got
    assert p.made == [p.lg] * (1 if proof == "1" else 2)
    assert grade_every.STATS["built"] == before + 1
    assert got["same"][2][-1] == grade_every._OUT[p.lg, None]["listing_panel"] == ("after",)
    assert ready._why_not(p.srv, p.lg, got, time.time()) is None


def test_hold_after_grading_requires_new_redacted_body(expired):
    p, bodies = expired, []
    make = p.make

    def hold_after_grade(*args):
        result = make(*args)
        bodies.append(result[0])
        if len(bodies) == 1:
            self_audit._STATE.update(gen=11, holds={p.lg: {p.key: {}}})
        return result

    p.make = hold_after_grade
    got = p.answer()
    assert len(bodies) == 2 and bodies[0] != got["body"] == bodies[1]
    assert got["same"][-1] == 11
    row = next(r for r in json.loads(got["body"])["records"] if self_audit.rkey(r) == p.key)
    scout = row["scout"]
    assert not scout.get("units") and not scout.get("units_model")
    if scout.get("chance_withheld"):
        assert all(not scout.get(k) for k in ("grade", "side", "p_side", "p_over", "p_under"))
    else:
        # The independent NFL research grade still carries the source hold.
        assert scout["source_hold"] == "chance_withheld" and scout["no_stake"] == "model_zero"


def test_ordinary_newer_prices_do_not_spend_a_second_attempt(monkeypatch, expired):
    p, revisions = expired, [1]
    make = p.make
    monkeypatch.setattr(supplemental_quotes, "_inputs", lambda *_: ((), (("dabble", revisions[0], ()),), None, None, ()))

    def newer_prices(*args):
        result = make(*args)
        revisions[0] += 1
        return result

    p.make = newer_prices
    got = p.answer()
    assert p.made == [p.lg] and got["prices"] != ready._sources(p.lg, time.time())[2]
    assert ready._why_not(p.srv, p.lg, got, time.time()) is None


def test_pull_during_source_recheck_still_gets_the_last_word(monkeypatch, expired):
    p, sources = expired, ready._sources

    def changed(*args):
        if len(p.made) == 1 and ready._READY[p.lg] is not p.old:
            _merge(p, p.now - 58, p.rows)
        return sources(*args)

    monkeypatch.setattr(ready, "_sources", changed)
    got = ready._inline(p.srv, p.lg, p.make, "price or list ended")
    assert p.made == [p.lg, p.lg] and _keys(got) == _keys(p.old) - {p.key}


@pytest.mark.parametrize("first", ["new_panel", "withdrawal"])
def test_repeated_changes_keep_the_same_two_attempt_limit(expired, first):
    p = expired
    make = p.make

    def changing(*args):
        result = make(*args)
        if first == "withdrawal" and len(p.made) == 1:
            raise ready.Superseded()
        p.token += "x"
        return result

    p.make = changing
    with pytest.raises(board_handoff.NotYet):
        p.answer()
    assert p.made == [p.lg, p.lg]
    assert ready._why_not(p.srv, p.lg, ready._READY[p.lg], time.time()) == "switch or hold changed"
    assert p.lg not in ready._RUNNING
