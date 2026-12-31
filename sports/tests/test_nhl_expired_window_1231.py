"""An NHL turn can start after the cross-sport wait window has closed."""
import pytest

from sports.new_sports import member_research as mr
from sports.tests.test_nhl_ud_primed_1230 import stalled  # noqa: F401
from sports.tests.test_nhl_middle_pages_1230 import board  # noqa: F401


@pytest.mark.parametrize("linked,expected", [(False,394), (True,320)])
def test_large_slate_uses_verified_pages_inside_the_base_clock(stalled, monkeypatch, linked, expected):
    run, reference, players = stalled
    attach = mr.attach

    def late_worker(*args, **kwargs):
        # A live slate with full-game siblings can have no period-only
        # identities to pre-resolve. Both kinds of roster get the same test.
        if linked:
            rows = args[2]
            for i, row in enumerate(rows[378:452], 121):
                row["link"] = {"event_id": rows[0]["link"]["event_id"], "player_id": players[i]["id"]}
        kwargs["form_deadline"] = mr.time.monotonic() - 1
        return attach(*args, **kwargs)

    monkeypatch.setattr(mr, "attach", late_worker)
    switch = "SPORTS_NHL_UD_BASE_1231"
    monkeypatch.setenv(switch, "0")
    before, old, prior, calls, wall = run(stall_at=44)
    monkeypatch.setenv(switch, "1")
    after, rows, metrics, reads, elapsed = run(stall_at=44)
    assert (before, after) == (194, expected) and metrics["nhl_primed_reordered"] > 0
    assert prior["nhl_wait_limit_ms"] == metrics["nhl_wait_limit_ms"] == 11_000
    assert "nhl_finish_limit_ms" not in metrics and "history_wait_rechecked" not in metrics
    assert calls == reads and wall == elapsed
    assert all(a == b or "research_log" not in a and b == c
               for a, b, c in zip(old, rows, reference, strict=True))
    if linked:
        assert not metrics.get("nhl_period_hints")
    else:
        assert rows[378:452] == reference[378:452]
    assert sum(a != b and b["offer"]["stat"] == "first_goal_scorer"
               for a, b in zip(old, rows, strict=True)) == 53


def test_only_bounded_numeric_scheduling_diagnostics(tmp_path):
    from sports.new_sports import nhl_member_status as status
    from sports.tests.test_nhl_member_status_1230 import _line
    counts = {"nhl_wait_limit_ms": 11000, "nhl_wall_deferred": 286,
              "nhl_prepare_ms": 839, "nhl_primed_reordered": 200}
    record = _line(1, counts=dict(counts, nhl_cpu_deferred=True, nhl_finish_limit_ms=-1, nhl_period_hints="unknown"))
    (tmp_path / "member-runs.jsonl").write_bytes(record)
    assert status.recent(tmp_path)[0]["counts"] == counts
