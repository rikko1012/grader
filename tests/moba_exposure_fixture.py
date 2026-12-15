"""Shared local test assertions for separately sealed map exposure comparisons."""

import pytest

from forecast_feedback import moba_exposure as m
from forecast_feedback import opportunity as op
from forecast_feedback import workload_evidence

T = op.ts("2026-12-17T10:00:00Z")
MADE = op.iso(T)
START = op.iso(T + 7200)
END = op.iso(T + 24000)
SNAP = op.iso(T - 3600)


@pytest.fixture(autouse=True)
def enabled(monkeypatch):
    monkeypatch.setenv("RENDER_SERVICE_ID", "fixture")
    monkeypatch.setenv("SCOUT_LINE_FEEDBACK", "0")
    for key in (
        "SCOUT_OPPORTUNITY_TRIALS",
        "SCOUT_SETTLED_FEEDBACK",
        "SCOUT_MOBA_EXPOSURE",
        "SCOUT_MOBA_EXPOSURE_DOTA",
        "SCOUT_MOBA_EXPOSURE_LOL",
        "SCOUT_OPPORTUNITY_PROBABILITIES",
    ):
        monkeypatch.setenv(key, "1")


def read(folder, sport):
    status, page = workload_evidence.response(folder, sport, {})
    assert status == 200
    return page


def check_pair(page, version):
    assert len(page["rows"]) == 2
    old, new = page["rows"]
    a, b = old["row"], new["row"]
    assert b["candidate_version"].startswith(version + "+" + a["candidate_version"] + "+")
    assert b["exposure_parent"] == old["digest"] and b["exposure_protocol"] == m.PROTOCOL
    assert b["exposure_duration"] == m.DURATION_PROTOCOL
    for key in op.IDENTITY + (
        "protocol",
        "line",
        "start",
        "ref",
        "version",
        "baseline",
        "baseline_at",
        "quote_at",
        "raw_baseline_over",
        "raw_baseline_push",
    ):
        assert b[key] == a[key]
    assert op.identity(a) != op.identity(b)
    assert "exposure_parent" not in a
    assert op.ts(new["sealed"]) >= op.ts(old["sealed"])
    return b
