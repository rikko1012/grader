"""Proof that a busy NHL reprice still uses only the current skater's corrected log."""
from copy import deepcopy
import time

import pytest

from sports.new_sports import nhl_member_status, research
from sports.tests.test_nhl_member_status_1230 import _line
from sports.tests.test_nhl_pending_observed_1229 import ASOF, _queue, _reprice, _stage, at


@pytest.mark.parametrize("work", ["primary", "later"])
def test_repriced_history_does_not_calculate_unused_statistics(work, monkeypatch):
    offer, receipt, events, players, rows = _reprice(64)
    assert offer["stat"] == "shots_on_goal"
    pid = players[0]["id"]
    boxes = [dict(rows[0], event_id=f"nhl:nhl:{350000+i}", start=at(-86400*(i+1)),
                  known_at=at(-8000), stats={"shots_on_goal": i % 5}) for i in range(26)]
    # Remove one stat by correction. A post-cutoff update must not restore it.
    boxes += [dict(boxes[0], known_at=at(-100), stats={}),
              dict(boxes[0], known_at=at(5), stats={"shots_on_goal": 19}),
              dict(boxes[1], known_at=at(-400), stats={"shots_on_goal": 7}),
              dict(boxes[2], known_at=at(-500), context={"completed": False, "role": "skater"}),
              dict(boxes[3], known_at=at(-600), context={"completed": True, "role": "goalie"})]
    ref = research.card(boxes, "nhl", pid, offer["stat"], offer["line"], before=ASOF, known_by=ASOF,
                        context_filter={"completed": True, "role": "skater"}, game_limit=20)
    games = [[g["event_id"], g["start"], g["opponent"], g["value"]] for g in ref["games"]]
    assert len(games) == 20 and [g[3] for g in games[:2]] == [7, 4]
    original = deepcopy((boxes, offer))
    prefix = [_reprice(i)[:2] for i in range(64)] if work == "later" else []
    task = _queue(prefix)
    _stage(task, offer, receipt)
    assert len(task.wait) == (64 if prefix else 1)
    assert task.remaining <= .08

    def unnecessary(*a, **kw):
        pytest.fail("Unused summary statistics should not consume a repriced player's history turn")

    monkeypatch.setattr(research, "mean", unnecessary)
    task.observe(pid, boxes, events, players, ASOF, {}, time.monotonic() + 1)
    row, = task.done
    assert row["research_log"]["games"] == games and "forecast" not in row
    assert row["offer"]["revision"] == offer["revision"]
    assert row["offer"]["sides"] == offer["sides"]
    assert (boxes, offer) == original


def test_pending_visibility_allows_bounded_numbers_only(tmp_path):
    keys = ("nhl_pending_turn", "nhl_pending_logs", "nhl_pending_later_logs",
            "nhl_pending_later_bound", "nhl_position_forms", "nhl_peers")
    valid = dict.fromkeys(keys, 0)
    rows = [_line(0, counts={**valid, "nhl_pending_player": 8})]
    for n, bad in enumerate((True, -1, 0.5, "private", 100_000_001), 1):
        rows.append(_line(n, counts=dict.fromkeys(keys, bad)))
    (tmp_path / "member-runs.jsonl").write_bytes(b"".join(rows))
    assert [r["counts"] for r in nhl_member_status.recent(tmp_path)] == [{}] * 5 + [valid]
