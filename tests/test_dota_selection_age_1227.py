"""Use the Dota preflight's own age limit in Auto-build, including cached results."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import dota_estimates
import workspace_api as api
import workspace_dota as dota
from tests.test_audit1128_autobuild import rec


@pytest.mark.parametrize("book", ["prizepicks", "underdog"])
def test_dota_pool_and_receipts_agree_with_check_leg(monkeypatch, book):
    start = datetime(2026, 12, 27, 4, 54, 57, 94029, tzinfo=timezone.utc)
    row = rec("dota", book=book, stat="MAPS 1-2 Kills", period="Maps 1-2", now=start)
    row["slip_ok"] = True
    row["scout"].update(read_rev="forecast", units=1.0)
    key = (book, row["offer"]["offer_id"])
    snap = dict(at=start.timestamp(), body=b"board", index={key: row},
                feeds={book: {"state": "ok"}}, estimates={key: {"letter": "A-"}})
    srv = SimpleNamespace(shared=lambda *args, **kw: None)
    monkeypatch.setattr(dota, "_SNAP", snap)
    monkeypatch.setattr(dota_estimates, "forecasts_fresh", lambda *args: True)
    monkeypatch.setattr(dota_estimates, "platform_fresh", lambda *args: True)
    monkeypatch.setattr(api, "_SLIP_POOL", {})
    monkeypatch.setattr(api, "_SLIP_RESERVE", {})
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "0")
    monkeypatch.delenv("AUTOBUILD_POOL_AGE_MORE", raising=False)
    now = start
    monkeypatch.setattr(api.time, "time", lambda: now.timestamp())

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now

    monkeypatch.setattr(api, "datetime", Clock)
    monkeypatch.setattr(api.sq, "datetime", Clock)
    legs, _ = api._slip_pool(srv, "dota", None)
    assert len(legs) == 1
    wire = dict(legs[0], rev=row["offer"]["revision"], read_rev="forecast", shown_p=row["scout"]["p_under"])

    def batch():
        return api._gen_batch({"slips": [{"legs": legs}]}, ("dota",), {"dota": dict(snap)})

    first = batch()
    assert first
    for delta in (-.001, 0, .001):
        now = start + timedelta(seconds=dota.SNAP_MAX_AGE_S + delta)
        read = dota.check_leg(srv, wire, "dota", now)
        fresh = delta <= 0
        assert read["ok"] is fresh
        assert api._gen_current(first, ("dota",)) is fresh
        assert bool(batch()) is fresh
        current, why = api._slip_pool(srv, "dota", None)
        assert bool(current) is fresh
    assert why["stale"] == 1 and read["problems"][0]["code"] == "board_failed"
    assert len(legs) == 1  # the cached pool was never mutated
    monkeypatch.setenv("AUTOBUILD_POOL_AGE_MORE", "0")
    assert api._slip_pool(srv, "dota", None)[0] == legs and batch()
    monkeypatch.delenv("AUTOBUILD_POOL_AGE_MORE")
    snap["at"] = now.timestamp()
    assert api._slip_pool(srv, "dota", None)[0] == legs and batch()
