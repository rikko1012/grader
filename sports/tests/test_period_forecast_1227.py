"""The sports service sends what a period projection needs: the tested-player mark and the same games' full, half and quarter totals."""
import time

import pytest

from sports import board_view, listed_research as research, snapshots
from sports.tests.test_nfl_period_gaps_1220 import NOW, GOOD_61, ZERO, build, row
from types import SimpleNamespace

FLAG = "SPORTS_PROJ_PERIOD_1227"


def forecast(**kw):
    return dict(dict(model_version="sm-1", projection_mean=21.4, p_over=.5, p_under=.5, p_push=0., forecast_at="2026-12-27T10:00:00Z", research_only=True,
                     for_revision=False, line=20.5, league="nba", stat="points", scope="full_game", reason_codes=[]), **kw)


def mark(**kw):
    return snapshots.compact_forecasts({"f": forecast(**kw)}, [{"quotes": [{"forecast_id": "f"}], "kalshi_near": []}])["f"]


def test_mark(monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    assert mark()["tp"] == 1
    for kw in (dict(reason_codes=[board_view.OVP_CODE]), dict(stat="pra"), dict(scope="q1"), dict(model_version="mc-1"), dict(league="nfl")):
        assert "tp" not in mark(**kw)
    on = mark()
    monkeypatch.setenv(FLAG, "0")
    off = mark()
    assert "tp" not in off and off == {k: v for k, v in on.items() if k != "tp"}


def test_sums_are_the_same_games(monkeypatch):
    db, logs = build([GOOD_61, ZERO, GOOD_61, ZERO])
    monkeypatch.setattr(research, "store", SimpleNamespace(plays=lambda _r, _lg, eid: [dict(p) for p in logs[eid]]))
    rows = [row("first_half"), row("full_game")]
    plain = research.compute(db, "nfl", rows, NOW, time.monotonic() + 30)
    sums = {}
    assert research.compute(db, "nfl", rows, NOW, time.monotonic() + 30, sums=sums) == plain
    key = research.binding("nfl", rows[0])
    assert sums[key] == [122, 102, 80] and research.binding("nfl", rows[1]) not in sums
    assert sum(v for _, _, v in plain[key][1]) == sums[key][1]
