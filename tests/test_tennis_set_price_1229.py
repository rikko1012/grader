"""One-line payouts must not be presented or transferred as impossible set scores."""
import copy
import json

import pytest

import grade_every as g
from tests.test_grade_every_1223 import NOW, row


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    for flag in ("SCOUT_GRADE_EVERY", "SCOUT_ONE_CHANCE", "SCOUT_ZERO_UNSUPPORTED_HISTORY"):
        monkeypatch.setenv(flag, "1")
    monkeypatch.setattr(g.time, "time", lambda: NOW)
    g.reset()
    yield
    g.reset()


def quote(**kw):
    params = dict(sport="tennis", line=5.5, stat="games_won", period="set1",
                  over=None, under=2., research_only=True, slip_ok=False, view_only=True,
                  history=dict(l5=None, l10=None, l20=None, avg=None, recent=None),
                  scout={"read_rev": "history-only", "forecast_at": None})
    raw = row(**dict(params, **kw))
    raw["offer"]["seen_at"] = NOW - 10
    return raw


@pytest.mark.parametrize("units", ["0", "1"])
@pytest.mark.parametrize("pay,under", [(1.55, .270968), (1.6, .2625), (2., .21)])
def test_one_way_set_keeps_offer_and_chance_without_an_impossible_point(monkeypatch, units, pay, under):
    monkeypatch.setenv("SCOUT_UNITS_ALL", units)
    r = quote(under=pay)
    source = copy.deepcopy(r)
    body = json.dumps(dict(sport="tennis", records=[r], feeds={}), separators=(",", ":")).encode()
    board, = json.loads(g.build("tennis", body, now=NOW)[0])["records"]
    card = json.loads(g._card("tennis", json.dumps(dict(record=r)).encode(), prepared={}))["record"]
    for actual in (board, card, g.view(r, now=NOW), g.view(board, now=NOW)):
        s = actual["scout"]
        assert actual["offer"] == source["offer"] and actual["slip_ok"] is False
        assert s["ap"] == "payout" and s["projection"] is None
        assert (s["side"], s["p_side"], s["p_over"]) == ("under", under, round(1-under, 6))
        assert s["grade"] == "D" and s["units"] == 0 and s["no_stake"] == "missing_history"
        assert s["donor_until"] == NOW + 290
    assert r == source


@pytest.mark.parametrize("old", [8.28, None])
def test_display_cannot_be_used_as_a_native_model_at_another_line(old):
    r = quote()
    visible = g.view(r, now=NOW)
    visible["scout"]["projection"] = old
    fresh = g.view(visible, now=NOW)
    assert fresh["scout"]["projection"] is None
    assert visible["scout"]["projection"] == old
    other = quote(n=2, app="prizepicks", line=4.5, over=1., under=1.)
    read = g.Read("tennis", "games_won")
    read.add(visible, NOW)
    read.add(other, NOW)
    assert not read.form and not read.model and not read.one
    assert g.view(other, read, NOW)["scout"]["p_over"] is None
    expired = g.view(visible, now=NOW + 290)["scout"]
    assert expired["units"] == 0 and expired["grade"] is expired["projection"] is expired["p_side"] is None
    assert "fresh source quote" in expired["validation"]["detail"]


@pytest.mark.parametrize("period,stat,line,over,under", [
    ("set1", "games_played", 7.5, 2., None),
    ("set1", "games_played", 9.5, None, 2.),
    ("set2", "games_played", 9.5, 2., None),
    ("set2", "games_played", 12.5, None, 2.),
    ("set1", "tie_breakers_played", .5, None, 2.),
])
def test_other_scoped_counts_do_not_use_an_out_of_range_inverse(period, stat, line, over, under):
    s = g.view(quote(period=period, stat=stat, line=line, over=over, under=under), now=NOW)["scout"]
    assert s["ap"] == "payout" and s["projection"] is None


def test_supported_points_preserved_including_boundary_values_and_original_source():
    def point(**kw):
        return g.view(quote(**kw), now=NOW)["scout"]["projection"]
    assert point(over=.76, under=1.14) == 6.1
    assert point(history={"avg": 6.25}) == 6.25
    assert point(point_estimate={"projection": 7., "n": 5}) == 7.
    assert point(stat="games_played", line=7.5, over=2., under=None, history={"avg": 6.}) == 6.
    assert point(stat="games_played", line=12.5, history={"avg": 13.}) == 13.
    assert point(period="full_game") == 8.28
    assert point(sport="soccer") == 8.28
    native = quote(over=1., under=1., scout=dict(grade="B", side="over", projection=6.35,
                   p_side=.6, p_over=.6, p_under=.4, units=0., hold=None, forecast_at=NOW-5))
    assert g.view(native, now=NOW)["scout"]["projection"] == 6.35
