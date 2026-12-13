"""Verify saved-mass replay, sample refusal and independent exposure controls."""

import json
import gzip
import sys
import pytest
from scripts import grading_sm_trials as sim
from tests.test_grading_history_1213 import row, SCHEMA


def sample():
    r = row()
    r.update(
        league="nfl",
        stat="rec_yds",
        pmf=[0.03, 0.97],
        lo=20,
        p_over=0.97,
        p_under=0.03,
        features={"l3_snap": 0.75, "l6_targets": 5.5},
    )
    for q in [r["offer"], *(src["quote"] for src in r["market"]["sources"])]:
        q.update(league="nfl", stat="rec_yds")
    return r


def one(r):
    counts, rows = sim.audit([r])
    assert counts["selected"] == 1
    return list(rows)[0]


def test_recorded_pmf_only():
    r = sample()
    d = one(r)
    assert d["control"] == 0.97 and d["display_p_over"] == 0.53
    assert d["repair"]["p_over"] <= 0.900000001
    assert d["repair"]["weight"] > 0 and d["raw_disagreement"]
    assert set(d["features"]) == {"opportunity_6", "snap_3"}
    assert d["verified_wind"] is None and d["entry_roi"] is None
    assert d["tests"]["snap_3"]["extra"] is None
    for patch, reason in [
        ({"lo": 19}, "mismatched_masses"),
        ({"pmf": None}, "pmf_unavailable"),
        ({"pmf": [True]}, "invalid_pmf"),
        ({"reason_codes": ["market_informed"]}, "control_not_raw"),
    ]:
        assert one(dict(r, **patch))["repair"]["status"] == reason
    assert not one(dict(r, reason_codes=["market_informed"]))["features"]


def test_paired_unchanged_and_boolean_rejected():
    d = one(dict(sample(), pmf=[0.13, 0.87], p_over=0.87, p_under=0.13, features={"l3_snap": True}))
    assert not d["features"] and d["repair"]["weight"] == 0
    nba = one(
        dict(
            row(),
            features={"absent_share": 0.2, "l5_fga_pm": 2.5, "rest_days": 1, "l10_min": 22, "l5_min": 21},
        )
    )
    assert nba["features"] == {"absent": 0.2, "absent_x_shots": 0.5, "minutes_5_vs_10": -1, "short_rest": 1}
    assert nba["repair"]["status"] == "outside_band"


def test_export_cannot_replace_prior_result(tmp_path, monkeypatch):
    p = tmp_path / "pages.jsonl"
    p.write_text(json.dumps(dict(league="nfl", band="all", schema=SCHEMA, rows=[sample()], next_before=None)))
    out = tmp_path / "audit.gz"
    monkeypatch.setattr(sys, "argv", ["grading_sm_trials.py", str(p), str(out)])
    sim.main()
    with gzip.open(out, "rt", encoding="utf8") as f:
        assert json.loads(next(f))["control"] == 0.97
    with pytest.raises(FileExistsError):
        sim.main()
