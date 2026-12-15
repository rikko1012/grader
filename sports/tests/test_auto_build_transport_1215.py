"""Compact forecast proof is present only for a native full-game leg."""

import pytest

from sports import snapshots, store
from sports.tests.test_auto_build_results_1215 import _seed


@pytest.mark.parametrize("lg", ["nba", "nfl"])
def test_exact_pair_for_stat_results(lg):
    with store.opened() as con:
        fc, _, row, _ = _seed(con, lg=lg)
        rid = row["record_id"]
        view = snapshots.forecast_view(fc, rid)

        def compact(f):
            return snapshots.compact_forecasts(
                {fc.forecast_id: f}, [{"quotes": [{"forecast_id": fc.forecast_id}], "kalshi_near": []}]
            )[fc.forecast_id]

        assert compact(view)["ab"] == [fc.artifact_version, fc.calibration_version, rid]
        for changes in (
            {"scope": "half1"},
            {"for_revision": rid},
            {"offer_record_id": "different"},
            {"input_snapshot_ids": []},
            {"grade_policy_version": "test"},
            {"model_version": "mkt-1"},
            {"calibration_version": None},
        ):
            assert "ab" not in compact(dict(view, **changes))
