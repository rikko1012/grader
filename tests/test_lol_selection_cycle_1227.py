"""A recent LoL quote can outlive the worker's last successful forecast cycle."""
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace

import pytest

import esports_stale
import workspace_api as api
import workspace_lol as lol
from tests.test_audit1128_autobuild import rec


@pytest.fixture
def sample(monkeypatch):
    class Clock(datetime):
        at = datetime(2026, 12, 27, 4, 58, 28, 965748, tzinfo=timezone.utc)

        @classmethod
        def now(cls, tz=None):
            return cls.at

    monkeypatch.setattr(api, "datetime", Clock)
    monkeypatch.setattr(api.time, "time", lambda: Clock.at.timestamp())
    monkeypatch.setattr(esports_stale, "clock", lambda: Clock.at.timestamp())
    monkeypatch.delenv("AUTOBUILD_POOL_AGE_LOL", raising=False)
    r = rec("lol", now=Clock.at, grade="A", stat="kills", period="maps1_2")
    r["scout"].update(read_rev="rev", units=1)
    leg = dict(api.sq.make_leg(r, None), rev="rv", shown_p=.62, read_rev="rev")
    forecast = (Clock.at - timedelta(seconds=esports_stale.LOL_FORECAST_MAX_AGE_S - 1)).isoformat()
    row = dict(rec=json.dumps(r).encode(), checked=Clock.at.isoformat(), fresh_board={"forecasts_at": forecast},
               start=leg["start"], rev="rv", line=20.5, over=True, under=True, fid=1, side="under",
               pu=.62, po=.38, read_rev="rev", model="m", at=forecast, team="T1", name="P1",
               pkey="p1", stat="kills", period="maps1_2", eid="e1", lt="standard", platform=leg["book"],
               market_key="market", sid="sid", pid="pid", scope_digits="12", raw_pid="pid")
    proof = dict(state="ok", platform=leg["book"], market_key="market", pid="pid", sid="sid", scope=12,
                 stat="kills", line=20.5, forecast_at=forecast, series_start=leg["start"])
    monkeypatch.setattr(lol, "forecast_row", lambda *args: proof)
    snap = dict(at=Clock.at.timestamp(), feeds={leg["book"]: {"state": "ok"}}, body=b"board",
                index={(leg["book"], leg["row_id"]): row}, ua=lol._ua_key())
    monkeypatch.setattr(lol, "_SNAP", snap)
    srv = SimpleNamespace(shared=lambda *args, **kw: None)

    def batch():
        return api._gen_batch({"slips": [{"legs": [leg]}]}, ("lol",), {"lol": dict(snap)})

    def preflight():
        return lol.check_leg(srv, leg, Clock.at)

    return Clock, row, batch, preflight


def test_forecast_limit_is_inclusive_for_new_and_cached_answers(sample):
    clock, row, batch, preflight = sample
    first = batch()
    assert first
    end = clock.at + timedelta(seconds=1)
    for dt in (-1000, 0, 1, 1000):
        clock.at = end + timedelta(microseconds=dt)
        assert preflight()["ok"] is (dt <= 0)
        assert bool(batch()) is (dt <= 0)
        assert api._gen_current(first, ("lol",)) is (dt <= 0)
    assert preflight()["problems"][0]["code"] == "forecast_old"
    row["fresh_board"]["forecasts_at"] = clock.at.isoformat()
    assert preflight()["ok"] and batch() and not api._gen_current(first, ("lol",))


@pytest.mark.parametrize("board,ok", [(None, True), ({}, True), ({"forecasts_at": None}, False),
                                      ({"forecasts_at": "unreadable"}, False)])
def test_legacy_board_and_explicit_missing_cycle_match_preflight(sample, board, ok):
    clock, row, batch, preflight = sample
    if board is None:
        row.pop("fresh_board")
    else:
        row["fresh_board"] = board
    assert preflight()["ok"] is ok
    assert bool(batch()) is ok
    if ok:
        assert batch().receipt[1] == clock.at.timestamp() + lol.QUOTE_MAX_AGE_S
