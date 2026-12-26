"""Only an unsupported display stake changes. Original quotes and stored receipts stay intact."""
from copy import deepcopy
import json

import pytest

import grade_every as g
import every_track
import gen_sports
import units_all
from tests.test_grade_every_1223 import body, hist, read, row, NOW

FLAG = "SCOUT_ZERO_UNSUPPORTED_HISTORY"
EMPTY = {"l5": None, "l10": None, "l20": None, "avg": None, "recent": None}


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_GRADE_EVERY_WAIT", "1")
    monkeypatch.setenv("SCOUT_EVERY_TRACK", "1")
    monkeypatch.delenv(FLAG, raising=False)
    monkeypatch.setattr(g.time, "time", lambda: NOW)
    g.reset()
    yield
    g.reset()


def shown(r):
    return read(g.board_body(r["sport"], body(r)))[r["offer"]["offer_id"]]


@pytest.mark.parametrize("sport", ["nfl", "soccer", "tennis", "valorant", "cfb", "dota"])
def test_missing_projection_and_history_cannot_turn_into_a_half_unit(sport):
    rec = row(sport=sport, app="prizepicks", history=EMPTY)
    before = deepcopy(rec)
    result = shown(rec)
    s = result["scout"]
    assert s["ga"] == g.MARK and s["ap"] == "usual" and s["grade"] == "Lean"
    assert s["units"] == s["units_model"] == 0 and s["no_stake"] == "missing_history"
    assert s["p_side"] and "0U" in s["stake_reason"] and "0.5U" not in s["stake_reason"]
    assert result["slip_ok"] is False and result["research_only"] is True
    assert not result.get("parity", {}).get("sizes_pct") and not s.get("featured")
    assert not gen_sports.letter_ok(result)
    assert every_track.member_record(None, sport, rec, {}) is None
    assert rec == before


@pytest.mark.parametrize("history", [EMPTY, dict(EMPTY,l10={"n":0,"over":0,"under":0,"push":0})])
def test_explicit_empty_windows_do_not_support_a_population_stake(history):
    rec = row(sport="nfl", history=history)
    assert shown(rec)["scout"]["units"] == 0


@pytest.mark.parametrize("override", [
    {"history": {}}, {"history": {"l10": None}}, {"history": dict(EMPTY, l5={"n": 1, "over": 1, "under":0})},
    {"history": EMPTY, "scout": {"projection": 15.25}}, {"history": EMPTY, "under": None, "over": 2.0},
    {"history": EMPTY, "market": {"p_over": .6, "p_under": .4, "sources": 3}},
])
def test_omitted_windows_direct_projection_market_and_payout_keep_their_decision(override, monkeypatch):
    rec = row(sport="nfl", **override)
    guarded = shown(rec)
    monkeypatch.setenv(FLAG, "0")
    assert shown(rec) == guarded
    assert guarded["scout"]["units"] > 0


def test_original_personal_tracking_is_never_revoked_or_added_to_a_different_line():
    manual = row(sport="nfl", history=EMPTY, manual_track=True, slip_ok=False, research_only=True)
    before = deepcopy(manual)
    result = shown(manual)
    assert result["manual_track"] is True and result["scout"]["units"] == 0
    assert not gen_sports.letter_ok(result)
    assert manual == before
    ordinary = shown(row(2, sport="nfl", history=EMPTY))
    assert "manual_track" not in ordinary


@pytest.mark.parametrize("history", [hist(15,5,14.0), {"l5": {"n": 1, "over": 1, "under": 0}},
    {"l10": {"n": 3, "over": 1, "under": 1, "push": 1}, "avg": 11.2}])
def test_valid_results_keep_the_existing_decision(history, monkeypatch):
    rec = row(sport="nfl", history=history)
    guarded = shown(rec)
    monkeypatch.setenv(FLAG, "0")
    assert shown(rec) == guarded
    assert guarded["scout"]["units"] > 0


def test_native_positive_stakes_and_earlier_receipts_are_unchanged(monkeypatch):
    sc = {"side": "over", "grade": "A", "units": 1.0, "units_model": 1.0,
          "p_side": .64, "p_over": .64, "p_under": .36, "hold": None}
    rec = row(scout=sc)
    receipt = {"scout_side": "over", "on_side": True, "grade": "A", "units": 1.0, "units_model": 1.0}
    frozen = deepcopy(receipt)
    assert shown(rec)["scout"]["units"] == 1.0
    assert g.receipt("nba", receipt, rec) is receipt
    assert receipt == frozen
    assert units_all.model_units(shown(rec)["scout"]) == 1.0


def test_board_extra_tab_card_new_receipt_and_automated_pick_share_the_same_value():
    r = row(sport="nfl", app="prizepicks", history=EMPTY)
    out = shown(r)
    s = out["scout"]
    tab = read(g.board_body("nfl", body(r), book="prizepicks"))["o1"]
    card = json.loads(g.card_body("nfl", "prizepicks", "o1", json.dumps({"record": r}).encode()))
    for appearance in (out, card["record"], tab, g.member_row("nfl", r), g.member_rows("nfl",[r])[0],
                       g.for_slips("nfl", [out])[0]):
        assert appearance["scout"]["units"] == 0
        assert appearance["scout"]["grade"] == s["grade"]
        assert appearance["scout"]["p_side"] == s["p_side"]
    payload = {"on_side": True, "scout_side": s["side"], "units": 0, "units_model": 0, "grade": s["grade"]}
    saved = deepcopy(payload)
    assert g.receipt("nfl", payload, r)["units"] == 0
    assert g.receipt("nfl", payload, out)["units"] == 0
    assert payload == saved
    prior = dict(payload,units=.5,stake_reason="Previously recorded")
    assert g.receipt("nfl", prior, out) is prior
    offside = dict(payload,on_side=False)
    assert g.receipt("nfl", offside, r) is offside


def test_a_revisited_member_copy_cannot_regrow_a_stake_or_erase_positive_model_units():
    r = row(sport="nfl", app="prizepicks", history=EMPTY)
    original = shown(r)
    assert g.view(original)["scout"]["units"] == 0
    paid = dict(original,scout=dict(original["scout"],units=1.0,units_model=1.0,no_stake=None))
    assert g.view(paid)["scout"]["units"] == 1.0


def test_cache_cannot_reapply_a_pre_switch_stake(monkeypatch):
    rec = row(history=EMPTY)
    raw, detail = body(rec), json.dumps({"record": rec}).encode()
    for value, expected in [("0", .5), ("1", 0.), ("0", .5)]:
        monkeypatch.setenv(FLAG, value)
        got = read(g.board_body("nba", raw))["o1"]["scout"]
        assert got["units"] == expected
        assert json.loads(g.card_body("nba", "underdog", "o1", detail))["record"]["scout"]["units"] == expected
    monkeypatch.setenv(FLAG, "1")
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "0")
    assert g.board_body("nba", raw) is raw
    assert g.card_body("nba","underdog","o1",detail) is detail
    assert g.member_row("nba", rec) is rec
