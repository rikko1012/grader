"""Exercise the LIVE-path forecast handoff, which supplied test clocks bypass."""

from datetime import datetime, timedelta, timezone
import time

import pytest

from forecast_feedback import opportunity as op
from sports.new_sports import shadow, workload
from sports.tests.test_workload_1214 import data, STATS
from sports.tests import test_new_sports_shadow_1211 as sample


def test_queued_workload_matches_the_saved_forecast(tmp_path, monkeypatch):
    now = datetime.fromtimestamp(max(time.time(), op.ts("2026-12-15T03:30:00Z")), timezone.utc)

    class TestTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz)

    monkeypatch.setattr(shadow, "datetime", TestTime)
    monkeypatch.setattr(sample, "NOW", now)
    g = sample.game

    def game(*args, **kwargs):
        row = g(*args, **kwargs)
        row["context"]["starter"] = True
        return row

    monkeypatch.setattr(sample, "game", game)
    start = now + timedelta(hours=2)
    sample.build(tmp_path, [sample.offer(start=start)], at=now, start=start)
    observed = []

    def check(root, work, outcomes):
        observed.extend(work)
        return {}

    monkeypatch.setattr(workload, "submit", check)
    report = shadow.run(tmp_path, env=sample.ON, sports=["wnba"], rss=lambda: 40.0)
    assert len(observed) == 1, report
    f, title = observed[0]
    (full,) = sample.receipts(tmp_path)
    history = workload.store.history(
        tmp_path / "wnba" / "history.db", "wnba", f["player_id"], 500, as_of=f["forecast_at"]
    )
    original = workload.prediction(full, history, title)
    direct = workload.prediction(f, history, title)
    assert "raw_candidate_over" in original, original
    assert "inputs" not in f
    assert direct == original
    assert list(f["pmf"]) == full["pmf"]


@pytest.mark.parametrize("sport", list(STATS))
@pytest.mark.parametrize("whole", [False, True])
def test_memory_bound_and_direct_equivalence(sport, whole):
    f, rows = data(sport)
    mass = [1 / 81] * 81
    f.update(
        pmf=mass,
        inputs=["not retained"],
        line=10.0 if whole else 9.5,
        outcome_probs=dict(over=(70 if whole else 71) / 81, under=10 / 81, push=int(whole) / 81),
    )
    queue = []
    compact = {k: v for k, v in f.items() if k not in ("inputs", "pmf", "prior")}
    assert shadow._queue_workload(queue, compact, f, 3, len(mass) * 8 - 1) is None and not queue
    assert shadow._queue_workload(queue, compact, f, 3, len(mass) * 8) == 0
    assert "pmf" not in compact and "prior" not in compact
    direct = workload.prediction(queue[0][0], rows, 3)
    stored = workload.prediction(f, rows, 3)
    assert direct == stored
    assert 0 < direct["raw_candidate_over"] < 1
    assert (direct["raw_candidate_push"] > 0) == whole
    mass[0] = 0
    assert queue[0][0]["pmf"][0] == 1 / 81


def test_one_side_goes_through_one_side_reader_only():
    f, _ = data("nhl")
    queue = []
    f["quote"]["sides"] = ["over"]
    assert shadow._queue_workload(queue, {}, f, None, 10) == 10
    f["quote"]["sides"] = ["under", "over"]
    for m in (None, [], [False, True], [0.5, ".5"], [float("nan")], [1] * 4097):
        f["pmf"] = m
        assert shadow._queue_workload(queue, {}, f, None, shadow.WORKLOAD_MASS_BYTES) is None
    assert not queue
