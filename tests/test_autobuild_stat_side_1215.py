"""Check actual ranking, pricing and cache boundaries with frozen, matching cohorts."""

import copy
import json
from datetime import UTC, datetime, timedelta

import pytest

import auto_build_evidence as ev
import autobuild_log
import slip_quality as sq
import workspace_api as api
import workspace_price_slips as price
import workspace_sports as ws
from tests.test_audit1128_autobuild import _nba_snap, _SharedSrv, rec

ART = "sm-1:5ec8adf73a6dad18"
CAL = "cal-1:0.98,0.98"
MOD = "cal-mi-1:624212f1c8bab7e9"
V = (ART, CAL, MOD)
PP = ("prizepicks", "standard", "1x/1x", None)
UD = ("underdog", "balanced", "1x/1x", None)


def when(seconds=0):
    return (datetime.now(UTC) + timedelta(seconds=seconds)).isoformat()


def cohort(**kwargs):
    c = {
        "model": "sm-1",
        "stat": "points",
        "side": "under",
        "period": "full_game",
        "band": "60-65%",
        "artifact": ART,
        "calibration": CAL,
        "display_cal": MOD,
        "shown_basis": "incl_push",
        "uncalibrated": False,
        "platform": "prizepicks",
        "variant": "standard",
        "payout_terms": "1x/1x",
        "sm3": None,
        "n": 40,
        "matches": 20,
        "wins": 12,
        "losses": 28,
        "pushes": 0,
        "printed": 0.62,
        "observed": 0.30,
        "through": when(-500),
    }
    c.update(kwargs)
    return c


def results(cells=None, **kwargs):
    d = {
        "basis": "as_shown_decided",
        "version": ev.VERSION,
        "sport": "nba",
        "as_of": when(-60),
        "cells": cells if cells is not None else [cohort()],
    }
    d.update(kwargs)
    return d


def load(cells=None, **kwargs):
    d = results(cells, **kwargs)
    sport = d["sport"]
    return {"matched": {sport: ev.index(d, sport, sq.SPORT_BANDS)}}


def record(**changes):
    r = rec(now=datetime.now(UTC), **changes)
    r["scout"].update(model_version="sm-1", chance_basis="incl_push")
    r["_ab_profile"] = V + (PP if r["offer"]["platform"] == "prizepicks" else UD)
    return r


def test_exact_quotes_only_and_calibration_must_match():
    fc = {"ab": [ART, CAL, "r1"], "m": "sm-1", "ln": 21.5}
    x = {"fid": "f1", "scope": "full_game", "model": "sm-1"}
    q = {
        "f": "f1",
        "g": 1,
        "l": 21.5,
        "o": [1, 1],
        "m": [1., 1.],
        "p": "underdog",
        "v": "balanced",
        "r": "r1",
        "ca": {"f": "f1", "v": MOD, "po": 0.38, "pu": 0.62},
        "x": {"v": "cf-2", "gp": "sports-gp-1"},
    }
    assert ev.profile(q, fc, x) == V + UD
    assert ev.profile(dict(q, ca=None), fc, x) == (ART, CAL, None) + UD
    assert ev.profile(dict(q, ca=dict(q["ca"], sm3="sm3-2")), fc, x) == V + (*UD[:3], "sm3-2")
    pp = dict(q, p="prizepicks", v="standard")
    assert ev.profile(pp, fc, x) == V + PP
    pp.pop("m")
    assert ev.profile(pp, fc, x) == V + ("prizepicks", "standard", "no_modifier", None)
    assert ev.profile(dict(pp, m=[None, 1]), fc, x) is None
    assert ev.profile(dict(pp, m=[.99, 1]), fc, x) is None
    for bad in (
        {"r": "r2"},
        {"g": 0},
        {"g": True},
        {"f": None},
        {"o": [1, 0]},
        {"v": "demon"},
        {"p": "fanduel"},
        {"m": None},
        {"m": [None, None]},
        {"m": [1, None]},
        {"m": [.95, 1.04]},
        {"m": [True, 1]},
        {"m": ["1", 1]},
        {"m": [1, 1.000001]},
        {"m": [1, float("nan")]},
        {"d": [1.95, 1.95]},
        {"k": [.48, .52]},
        {"promotional": True},
        {"shadow": True},
        {"ca": dict(q["ca"], sm3="shadow")},
        {"ca": dict(q["ca"], mode="shadow")},
        {"x": dict(q["x"], b="hold")},
        {"x": dict(q["x"], gp="sports-gp-2")},
        {"ca": dict(q["ca"], f="other")},
        {"ca": dict(q["ca"], calfb=True)},
        {"ca": dict(q["ca"], po=None)},
        {"ca": dict(q["ca"], v=None)},
    ):
        assert ev.profile(dict(q, **bad), fc, x) is None
    assert ev.profile(q, dict(fc, rv="old"), x) is None
    assert ev.profile(q, dict(fc, ln=22.5), x) is None
    assert ev.profile(q, fc, dict(x, fid=None)) is None


@pytest.mark.parametrize(
    "change",
    [
        {"period": "quarter1"},
        {"side": "over"},
        {"band": "55-60%"},
        {"stat": "assists"},
        {"model": "sm-0"},
        {"artifact": "sm-1:cc56aeb8b88c31d8"},
        {"calibration": "cal-1:1,1"},
        {"display_cal": None},
        {"uncalibrated": True},
        {"platform": "underdog"},
        {"variant": "balanced"},
        {"payout_terms": "no_modifier"},
        {"sm3": "sm3-2"},
        {"shadow": True},
        {"shown_basis": "excl_push"},
        {"wins": 42},
        {"matches": 0},
        {"matches": 41},
        {"observed": float("nan")},
        {"printed": None},
        {"observed": 1.1},
        {"through": "never"},
        {"relative_end": 120},
        {"relative_end": -50 * 86400},
        {"relative_end": -30},
        {"n": True},
        {"side": []},
        {"display_cal": {"v": "bad"}},
    ],
)
def test_bad_or_mismatched_proof_never_changes_leg(change):
    # Collection can precede execution by half an hour in the full suite.
    if "relative_end" in change:
        change = {"through": when(change["relative_end"])}
    r = record()
    assert sq.make_leg(r, load([cohort(**change)])) == sq.make_leg(r, None)


@pytest.mark.parametrize("reverse", [False, True])
def test_pricing_cells_are_distinct_and_keep_the_original_slip_math(reverse):
    cells = [cohort(observed=.25), cohort(platform="underdog", variant="balanced", observed=.73),
             cohort(platform="underdog", variant="standard", observed=.41),
             cohort(payout_terms="no_modifier", observed=.66), cohort(sm3="sm3-2", observed=.54)]
    table = load(list(reversed(cells)) if reverse else cells)
    assert len(table["matched"]["nba"]["cells"]) == len(cells)
    for c in cells:
        r = record(book=c["platform"])
        r["_ab_profile"] = V + (c["platform"], c["variant"], c["payout_terms"], c["sm3"])
        if c["payout_terms"] == "no_modifier":
            for side in ("over", "under"):
                r["offer"][side]["payout"] = None
        original = copy.deepcopy(r)
        fallback, selected = sq.make_leg(r, None), sq.make_leg(r, table)
        assert {k: selected[k] for k in fallback} == fallback and r == original
        assert sq.all_hit([selected]) == sq.all_hit([fallback])
        proof = selected["selection_evidence"]
        for k in ("observed", "platform", "variant", "payout_terms", "sm3"):
            assert proof[k] == c[k]
        assert proof["versions"] == list(V)
        assert "selection_score" not in sq.make_leg(r, load([other for other in cells if other != c]))


def test_old_pooled_results_and_partial_proofs_are_not_candidates():
    assert not ev.index(results(version="ab-results-1"), "nba", sq.SPORT_BANDS)
    for field in ("platform", "variant", "payout_terms", "sm3"):
        cell = cohort()
        del cell[field]
        assert not ev.index(results([cell]), "nba", sq.SPORT_BANDS)
    invalid = [cohort(platform="underdog", payout_terms="no_modifier"), cohort(sm3="shadow"),
               cohort(platform="prizepicks", variant="demon"), cohort(payout_terms=[1, 1])]
    assert not ev.index(results(invalid), "nba", sq.SPORT_BANDS)
    r = record()
    r["_ab_profile"] = V
    assert sq.make_leg(r, load()) == sq.make_leg(r, None)


@pytest.mark.parametrize("book", ["prizepicks", "underdog"])
def test_current_terms_rechecked_after_native_index_and_cross_app_reread(book):
    r = record(book=book)
    table = load([cohort(platform=book, variant=r["_ab_profile"][4])])
    assert "selection_score" in sq.make_leg(r, table)
    for path, change in (
        (("offer", "over"), {"payout": .99}),
        (("offer", "under"), {"payout": None}),
        (("offer", "over"), {"payout": True}),
        (("offer", "under"), {"price": 1.91}),
        (("offer", "over"), {"ask": .46}),
        (("offer", "over"), {"offered": False}),
        (("offer",), {"promotional": True}),
        (("offer",), {"platform": "underdog" if book == "prizepicks" else "prizepicks"}),
        (("market",), {"promo": True}),
        (("scout",), {"shadow": True}),
        (("scout",), {"donor_until": datetime.now(UTC).timestamp()+400}),
        ((), {"payout": {"assumed": True}}),
        ((), {"payout": {"adjusted": True}}),
    ):
        changed = copy.deepcopy(r)
        into = changed
        for key in path:
            into = into[key]
        into.update(change)
        assert sq.make_leg(changed, table) == sq.make_leg(changed, None), change


def test_clocks_duplicates_and_rollbacks(monkeypatch):
    r = record()
    baseline = sq.make_leg(r, None)
    for tab in (
        load([]),
        load([cohort(), cohort()]),
        load(as_of=when(10)),
        load(as_of=when(-90000)),
        load(basis="as_predicted"),
        load(version="old"),
        load(sport="nfl"),
    ):
        assert sq.make_leg(r, tab) == baseline
    curr = results()
    assert ev.index(curr, "nba", sq.SPORT_BANDS)
    assert not ev.index(curr, "mlb", sq.SPORT_BANDS)
    assert not ev.index(curr, "nfl", sq.SPORT_BANDS)
    until = results(as_of=when(-86400 + 10), cells=[cohort(through=when(-86500))])
    assert ev.index(until, "nba", sq.SPORT_BANDS)
    assert not ev.index(until, "nba", sq.SPORT_BANDS, horizon=api.CAL_TTL + api.GEN_TTL)
    assert not ev.same_clock(curr, when(-200))
    old = record()
    old["event"]["lock_utc"] = when(-600)
    assert "selection_score" not in sq.make_leg(old, load())
    monkeypatch.setenv("AUTOBUILD_MATCHED_1215", "0")
    assert sq.make_leg(r, load()) == baseline


@pytest.mark.parametrize("issue", ["moved", "locked", "bad_clock", "terms"])
def test_matched_ranking_drops_changed_deadlines_and_conflicting_entry_prices(issue):
    r = record()
    assert "selection_score" in sq.make_leg(r, load())
    if issue == "moved":
        r["event"].update(start_utc=when(-5), lock_utc=when(300))
    if issue == "locked":
        r["event"].update(start_utc=when(300), lock_utc=when(-5))
    if issue == "bad_clock":
        r["event"].update(start_utc="undated", lock_utc=when(300))
    if issue == "terms":
        r["payout"] = {"basis":"pp_power2","break_even":{"under":.7,"over":.7}}
    assert "selection_score" not in sq.make_leg(r, load())


def test_equal_game_weight_shrinks_to_current_order_and_keeps_current_odds_and_receipt(monkeypatch):
    r = record()
    old = sq.make_leg(r, None)
    new = sq.make_leg(r, load())
    assert {k: new[k] for k in old} == old
    assert new["selection_score"] == pytest.approx((old["rank_p"] * 150 + 0.30 * 20) / 170)
    assert sq.all_hit([new]) == sq.all_hit([old])
    old, new = api._ranked([old])[0], api._ranked([new])[0]
    words = sq.band_text(new["selection_evidence"], new["sport"], new["line_type"])     # the admin's slip audit
    assert "equal weight per game" in words and "band" not in sq._brief(new)
    assert "40 settled across 20 games" in words
    assert old["band"] is None
    assert autobuild_log._leg(new)["selection_evidence"]["versions"] == list(V)
    assert "selection_score" not in autobuild_log._leg(old)
    assert autobuild_log._line_sig({"legs": [new]}) != autobuild_log._line_sig({"legs": [old]})
    again = copy.deepcopy(new)
    again["selection_evidence"].update(as_of=when(), label="Points")
    assert autobuild_log._line_sig({"legs": [new]}) == autobuild_log._line_sig({"legs": [again]})
    again["selection_evidence"]["observed"] = .51
    assert autobuild_log._line_sig({"legs": [new]}) != autobuild_log._line_sig({"legs": [again]})
    assert "selection_evidence" not in r


@pytest.mark.parametrize("sport,basis", [("nba", "excl_push"), ("nfl", "incl_push")])
def test_push_is_applied_only_once(sport, basis):
    r = record(sport=sport, p=0.558, p_push=0.10, line=21)
    r["scout"]["chance_basis"] = basis
    a = sq.make_leg(r, None)
    b = sq.make_leg(r, load([cohort(shown_basis=basis)], sport=sport))
    assert b["selection_score"] == pytest.approx((a["rank_p"] * 150 + 0.3 * 0.9 * 20) / 170)
    assert b["p"] == a["p"] and b["rank_p"] == a["rank_p"]


def test_generation_uses_stat_and_side_while_ev_order_stays_price_only(monkeypatch):
    rows = [
        record(p=0.62),
        record(p=0.61, stat="assists", rid="r2", event="e2", player="p2", team="T2"),
        record(p=0.638, stat="rebounds", rid="r3", event="e3", player="p3", team="T3"),
    ]
    pool, _ = sq.pool(rows, research_ok=True, table=load())
    ranked = api._ranked(pool)
    assert [l["stat"] for l in ranked] == ["rebounds", "assists", "points"]
    draft = sq.build(ranked, {"platform": "prizepicks", "size": 2, "entry_type": "power", "count": 1})[
        "slips"
    ][0]
    assert {l["stat"] for l in draft["legs"]} == {"rebounds", "assists"}
    assert "stat and side" in draft["why"] and "Best all-hit" not in draft["why"]
    prices = [
        {
            "key": f"nba|prizepicks|{l['row_id']}",
            "side": l["side"],
            "basis": "market",
            "ev": 0.1,
            "p_market": 0.65 if l["stat"] == "points" else 0.6,
            "line": l["line"],
            "sources": [{"kind": "sportsbook", "age_s": 30}],
        }
        for l in ranked
    ]
    old = copy.deepcopy(ranked)
    priced = api._ranked(price.positive_pool(ranked, {"rows": prices, "as_of": when(-1)}))
    assert ranked == old
    assert priced[0]["stat"] == "points" and priced[0]["rank_p"] == 0.65
    assert all("selection_score" not in l and "selection_evidence" not in l for l in priced)


def test_reuse_invalidates_stale_hidden_metadata_and_no_public_proof(monkeypatch):
    monkeypatch.setattr(api, "_SLIP_POOL", {})
    r = record()
    r.pop("_ab_profile")
    table = load()
    first = _nba_snap([(r, "f1", True)])
    key = ("prizepicks", "r1")
    first["index"][key]["ab_profile"] = V + PP
    leg = api._slip_pool_of(first, "nba", table)[0][0]
    assert leg["selection_score"] < leg["rank_p"]
    assert "_ab_profile" not in json.loads(first["index"][key]["rec"])
    second = _nba_snap([(r, "f1", True)])
    second["body"] = first["body"]
    assert "selection_score" not in api._slip_pool_of(second, "nba", table)[0][0]


def test_proof_not_copied_when_results_fail(monkeypatch):
    src = results()
    raw = {
        "as_of": src["as_of"],
        "leagues": {
            "nba": {
                "auto_build": src,
                "bands": [{"stated": 0.62, "name": "60-65%", "n": 10, "wins": 6, "losses": 4}],
            }
        },
    }
    monkeypatch.setattr(ws, "_public", lambda _: (200, raw))
    assert ws.auto_build_history(None, "nba") == src
    raw["as_of"] = when(-500)
    assert ws.auto_build_history(None, "nba") is None
    raw["as_of"] = src["as_of"]
    monkeypatch.setattr(api, "_lol_settled", lambda srv: [])
    monkeypatch.setattr(api, "_adapter", lambda lg: ws)
    monkeypatch.setattr(api, "_LAST_BANDS", {})
    monkeypatch.setattr(
        ws,
        "results",
        lambda *a: {"groups": {"chance": [{"name": "60-65%", "wins": 6, "losses": 4, "printed": 0.62}]}},
    )
    assert api._slip_table_compute(_SharedSrv())[1]["matched"]["nba"]
    monkeypatch.setattr(ws, "results", lambda *a: (_ for _ in ()).throw(RuntimeError("offline")))
    assert not api._slip_table_compute(_SharedSrv())[1].get("matched")
