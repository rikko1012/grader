"""A handoff and a second budgeted cut are still subject to the same public quote clock."""
import time
from types import SimpleNamespace

import pytest

import server
import workspace_api as api
import workspace_books as wb
import workspace_markets as wm
from gradecore import market_tools as mt
from tests.test_market_first_cut_1226 import reader  # noqa: F401


@pytest.fixture
def market(reader, monkeypatch):
    fx = SimpleNamespace(at=1_800_000_000., delay=0, section="ev", revised=False)
    base = wm.build
    fx.row = {"kind": "sportsbook", "book": "fanduel", "book_label": "FanDuel",
              "seen_at": wb._iso(fx.at), "lock_utc": wb._iso(fx.at + 1)}

    def priced(srv):
        doc = base(srv)
        doc["sports"]["nba"][fx.section] = [fx.row]
        fx.at += fx.delay
        if fx.revised:
            reader.source += 1
        return doc

    monkeypatch.setattr(time, "time", lambda: fx.at)
    monkeypatch.setattr(wm, "build", priced)
    return fx


@pytest.mark.parametrize("kind", ["lock", "changed", "consensus", "pair"])
def test_quote_expiring_during_raw_build_never_goes_to_the_first_reader(market, reader, kind):
    market.delay = 1
    if kind == "changed":
        market.revised = True
    if kind == "consensus":
        market.row["consensus_until"] = market.row.pop("lock_utc")
    if kind == "pair":
        market.section = "arbitrage"
        market.row = {"legs": [{"seen_at": wb._iso(market.at - mt.ARB_MAX_AGE_S + 1)},
                               {"seen_at": wb._iso(market.at)}]}
    assert reader.read() == (503, {"error": "market_tools_unavailable"})
    assert ("ws_market_sheet", 1) not in server._RESULTS
    assert not wm._CUT and wm._CUT_LOADING is None


@pytest.mark.parametrize("prepared", [False, True])
def test_permission_check_cannot_outlive_quote_even_with_previous_cut(market, reader, monkeypatch, prepared):
    if prepared:
        assert reader.read()[0] == 200
    else:
        assert wm.shared(server)[0] == 200  # a slip built the raw sheet
    access = api.access

    def slow(*args):
        market.at += 1
        return access(*args)

    monkeypatch.setattr(api, "access", slow)
    assert reader.read() == (503, {"error": "market_tools_unavailable"})
    monkeypatch.setattr(api, "access", access)
    market.row["lock_utc"] = wb._iso(market.at + 30)
    assert reader.read()[0] == 200 and reader.builds == 2


def test_uncached_member_cut_locking_during_serialization_is_not_delivered(market, reader, monkeypatch):
    assert wm.shared(server)[0] == 200
    encode = wm.for_member

    def slow(*args):
        doc = encode(*args)
        market.at += 1
        return doc

    monkeypatch.setattr(wm, "for_member", slow)
    assert reader.read() == (503, {"error": "market_tools_unavailable"})
    assert not wm._CUT and wm._CUT_LOADING is None


def test_old_reference_rows_and_checkout_at_normal_speed_stay_available(market, reader):
    market.section = "closest"
    market.delay = 3
    assert reader.read()[0] == 200 and reader.read()[0] == 200
    assert reader.builds == 1
