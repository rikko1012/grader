"""Only a confirmed withdrawal can cancel a queued full-board grade."""
from contextlib import contextmanager

import pytest

import board_handoff
import grade_every as grades
import member_coverage
import workspace_api as api
import workspace_listings as lists
import workspace_ready as ready
from tests.test_board_withdrawal_1229 import _case, _keys
from tests.test_primary_withdrawal_1229 import _merge


def _pull(p):
    latest = _merge(p, p.now - 58, p.rows)
    assert latest["omit"] == {p.key}


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_queued_grade_skips_obsolete_work_and_builds_only_the_replacement(monkeypatch, sport):
    p = _case(monkeypatch, sport)
    grades._OUT.clear()
    key = sport, None
    builds = []
    make = grades._make

    @contextmanager
    def queued():
        # Publish the removal at lock acquisition, after the initial check
        # but before the grader's in-lock still_current callback.
        grades._LOCKS.pop(key)
        _pull(p)
        yield

    def counted(k, body, *args):
        builds.append(body)
        return make(k, body, *args)

    monkeypatch.setattr(grades, "_LOCKS", {key: queued()})
    monkeypatch.setattr(grades, "_make", counted)
    got = ready._inline(p.srv, sport, p.make, "price or list ended")
    assert p.made == [sport, sport]
    assert builds == [lists.LIVE[sport]["body"]]
    assert _keys(got) == _keys(p.old) - {p.key}
    assert p.answer() is got


def test_stuck_listing_uses_only_two_attempts_and_cannot_abort_direct_callers(monkeypatch):
    p = _case(monkeypatch)
    _pull(p)
    monkeypatch.setattr(lists, "view", lambda *_: p.prev)
    with monkeypatch.context() as guarded:
        guarded.setattr(api, "_held_body", lambda *_: pytest.fail("processed an already withdrawn board"))
        with pytest.raises(board_handoff.NotYet):
            ready._inline(p.srv, p.lg, p.make, "offer withdrawn")
    assert p.made == [p.lg, p.lg]
    # every_track warms the grade directly. It has no supersession handler.
    body, snap, listing = api._league_board(p.srv, p.lg)
    assert body and snap is p.snap and listing is p.prev
    assert ready.keep(p.srv, p.lg, body, snap, listing, ready._sources(p.lg, p.now)) is None


def test_background_cancellation_does_not_count_as_a_provider_error(monkeypatch):
    p = _case(monkeypatch, "nba")
    _pull(p)
    monkeypatch.setattr(lists, "view", lambda *_: p.prev)
    monkeypatch.setattr(ready, "_FAILED", {})
    monkeypatch.setattr(ready, "_ENDED", {})
    before = ready.STATS.copy()
    assert ready.refresh(p.srv, p.lg, p.make) is None
    assert ready.STATS["superseded"] == before["superseded"] + 1
    assert ready.STATS["errors"] == before["errors"] and not ready._FAILED
    assert p.made == [p.lg] and ready._READY[p.lg] is p.old


@pytest.mark.parametrize("during", ["cache_hit", "comparison"])
def test_withdrawal_after_grading_stops_the_remaining_assembly(monkeypatch, during):
    p = _case(monkeypatch, "nba")
    monkeypatch.setattr(ready._BEHIND, "check_listing", True, raising=False)
    monkeypatch.setattr(member_coverage, "_PREPARING", {})
    monkeypatch.setenv("SCOUT_MEMBER_COVERAGE", "1")

    def cached(*args, **kwargs):
        if during == "cache_hit":
            _pull(p)
        return p.old["body"]  # A hit bypasses the in-lock callback.

    def attach(*args):
        assert during == "comparison"
        assert p.lg in member_coverage._PREPARING
        _pull(p)
        return p.old["body"] + b" comparison"

    monkeypatch.setattr(grades, "board_body", cached)
    monkeypatch.setattr(api, "_with_comparison", attach)
    monkeypatch.setattr(grades, "tail_body", lambda *a, **kw: pytest.fail("graded a superseded tail"))
    with pytest.raises(ready.Superseded):
        api._league_board(p.srv, p.lg)
    assert not member_coverage._PREPARING


def test_newer_incomplete_read_does_not_cancel_a_current_grade(monkeypatch):
    p = _case(monkeypatch)
    latest = _merge(p, p.now - 70, p.rows[:1])
    assert not latest["omit"]
    monkeypatch.setattr(lists, "view", lambda *_: p.prev)
    got = ready._inline(p.srv, p.lg, p.make, "price or list ended")
    assert p.made == [p.lg]
    assert got["body"] == p.old["body"]
