"""A productive hockey pass can have no unlinked period-only player hints."""
import pytest

from sports.new_sports import member_research as mr
from sports.tests.test_nhl_middle_pages_1230 import board  # noqa: F401
from sports.tests.test_nhl_ud_primed_1230 import stalled  # noqa: F401


@pytest.mark.parametrize("stall,limit,expected,scorers", [
    (44, 12.5, (196, 196), 0),  # less than half attached
    (72, 12.5, (280, 325), 25),
    (85, 14.4, (322, 341), 12),
    (79, 20.6, (313, 344), 18),
])
def test_linked_scorers_use_the_same_productive_window(stalled, monkeypatch, stall, limit, expected, scorers):
    run, reference, players = stalled
    attach = mr.attach

    def linked(*args, **kwargs):
        rows = args[2]
        for i, row in enumerate(rows[378:452], 121):
            row["link"] = {"event_id": rows[0]["link"]["event_id"], "player_id": players[i]["id"]}
        kwargs["form_deadline"] = mr.time.monotonic() + limit
        return attach(*args, **kwargs)

    monkeypatch.setattr(mr, "attach", linked)
    switch = "SPORTS_NHL_UD_PRODUCTIVE_1231"
    monkeypatch.setenv(switch, "0")
    before, old, prior, calls, wall = run(stall_at=stall)
    monkeypatch.setenv(switch, "1")
    after, rows, metrics, reads, elapsed = run(stall_at=stall)
    assert (before, after) == expected and not metrics.get("nhl_period_hints")
    assert bool(metrics.get("nhl_primed_reordered")) == bool(scorers)
    assert prior["nhl_wait_limit_ms"] == metrics["nhl_wait_limit_ms"] == min(17_000, round(limit * 1000))
    finish = round(limit * 1000) if limit > 17 else None
    assert prior.get("nhl_finish_limit_ms") == metrics.get("nhl_finish_limit_ms") == finish
    assert reads == calls and elapsed == wall
    assert all(a == b or "research_log" not in a and b == c
               for a, b, c in zip(old, rows, reference, strict=True))
    assert sum(a != b and b["offer"]["stat"] == "first_goal_scorer"
               for a, b in zip(old, rows, strict=True)) == scorers
