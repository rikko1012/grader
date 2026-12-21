"""Use the member adapter, including carried forecasts from before the release."""
import copy
import json
from datetime import datetime, timedelta, timezone

import pytest

import units_all
import workspace_alerts
import workspace_expansion as wx
from tests.test_expansion_main_board import expansion, forecast_fixture, forecast_key, source  # noqa: F401
from tests.test_upgrade_browser import DESK, PHONE, browser, ctx, env, no_h_scroll, open_page  # noqa: F401

MODEL = "expansion-count-predictive-v1.1"


def case(sport, doc, prob, *, side="over", push=0., single=False, app="underdog"):
    o = doc["offers"][0]
    facts = doc["research"][wx._key(o)]
    o.update(platform=app, line=1.5 if not push else 2.0)
    if single:
        o["sides"] = {side: {"multiplier": .82}}
    if sport == "tennis":
        o.update(stat="breakpoints_won", label="Break points won")
    doc["research"][wx._key(o)] = facts
    doc["offers"] = [o]
    f = forecast_fixture(o, facts)
    f.update(side=side, grade="A+", sample=8, projection=5.5625,
             p_side=prob, p_push=push, model_version=MODEL, calibrated=False)
    f["p_" + side] = prob * (1-push)
    f["p_" + ("under" if side == "over" else "over")] = (1-prob) * (1-push)
    doc["forecasts"] = {forecast_key(o): f}
    return o, facts, f


@pytest.mark.parametrize("sport,p,side,push,single", [
    ("tennis", .9656045903179706, "over", 0, False),
    ("soccer", .8773140477314536, "over", 0, True),
    ("soccer", .87, "under", .3, False),
    ("tennis", .85, "under", .25, False),
])
def test_carried_count_is_research_only(sport, p, side, push, single, monkeypatch):
    o, facts, f = case(sport, source(sport), p, side=side, push=push, single=single)
    frozen = copy.deepcopy(f)
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")
    rec = wx._record(o, facts, f)
    s = rec["scout"]
    assert s.get("chance_withheld") and s.get("hold")
    assert all(s[k] is None for k in ("p_over", "p_under", "p_push", "p_side"))
    assert s["grade"] == "Lean" and s["side"] == side and not s["units"]           # 0U, or no stake (E24 one-sided payout rule)
    assert s["projection"] == f["projection"] and s["read_rev"] == f["id"]
    assert not rec["slip_ok"] and not workspace_alerts.actionable(rec)
    assert "A+" not in json.dumps(s) and "%" not in json.dumps(s)
    assert f == frozen and rec["history"]["l10"]["n"] == 10
    import workspace_genie as genie
    for requested in ("over", "under"):
        assert "No pick" in genie._verdict(rec, requested)
        assert "no pick" in genie._read(rec, requested)


def test_missing_side_has_no_unavailable_percentage():
    o, facts, f = case("soccer", source("soccer"), .04, single=True)
    f["grade"] = "Lean"
    s = wx._record(o, facts, f)["scout"]
    fact = s["offer_fact"]
    assert fact["model_side"] == "under" and not fact["actionable"]
    assert "model_p" not in fact and "%" not in fact["label"]
    assert s["p_under"] is None and s["p_side"] == s["p_over"] == .04
    assert "96.0%" not in json.dumps(s)


@pytest.mark.parametrize("sport", ["tennis", "soccer"])
def test_card_siblings_and_stale_leg(expansion, sport):
    import server
    doc = expansion[sport]
    o, _, f = case(sport, doc, .96, app="prizepicks")
    wx.reset()
    snap = wx.snapshot(server, sport)
    r = json.loads(snap["body"])["records"][0]
    rid = r["offer"]["offer_id"]
    assert r["scout"].get("chance_withheld") and r["scout"]["read_rev"] == f["id"]
    status, card = wx.line_doc(server, sport, "prizepicks", rid)
    assert status == 200 and card["history"]["series"]
    assert card["forecast"]["grade"] == "Lean" and "p_side" not in card["forecast"]
    assert card["books"] and all(not b["p_side"] and b["grade"] == "Lean" for b in card["books"])
    leg = dict(book="prizepicks", row_id=rid, side="over", line=o["line"], rev=o["revision"],
               read_rev=f["id"], shown_p=.96)
    checked = wx.check_leg(server, leg, sport, datetime.now(timezone.utc))
    assert not checked["ok"] and checked["current"]["p_side"] is None
    assert "chance_withheld" in json.dumps(checked["problems"])


def test_below_band_other_models_and_rollback(monkeypatch):
    o, facts, f = case("tennis", source("tennis"), .649)
    f["grade"] = "B"
    assert wx._record(o, facts, f)["scout"]["p_side"] == .649
    g = {**f, "p_over": .96, "p_under": .04, "p_side": .96}
    assert wx._record(o, facts, dict(g, model_version="other-model"))["scout"]["p_side"] == .96
    assert wx._record(o, facts, dict(g, calibrated=True))["scout"]["p_side"] == .96
    k = units_all.key()
    monkeypatch.setenv("EXPANSION_RELIABILITY", "0")
    assert k != units_all.key()
    assert wx._record(o, facts, g)["scout"]["p_side"] == .96


def test_published_hold_is_bound_to_the_same_offer_and_original_history():
    from offer_contracts import expansion_reliability as rel
    doc = source("tennis")
    o, facts, f = case("tennis", doc, .96)
    frozen = copy.deepcopy(doc)
    public = rel.publication(doc)
    assert doc == frozen
    saved = public["forecasts"][forecast_key(o)]
    assert saved["grade"] == "Lean" and saved["units"] == 0. and saved.get("p_side") is None
    assert "A+" not in json.dumps(saved) and saved["id"] == f["id"]
    assert rel.publication(public) == public
    assert wx._forecast(o, facts, public["forecasts"]) == saved
    assert wx._record(o, facts, saved) == wx._record(o, facts, f)
    def read(changed):
        return wx._forecast(o, facts, {forecast_key(o): {**saved, **changed}})
    for wrong in (dict(grade="A+"), dict(units=1), dict(p_side=.99), dict(line=8.5), dict(identity={}),
                  dict(made_at=o["start"]), dict(offer_revision="stale"), dict(projection=float("inf"))):
        assert read(wrong) is None
    assert wx._forecast(o, facts, public["forecasts"],
                        (datetime.now(timezone.utc)-timedelta(days=2)).isoformat()) is None


@pytest.mark.parametrize("sport,app,stat,scope,held", [
    ("tennis", "underdog", "games_won", "set1", True),
    ("tennis", "underdog", "games_won", "full_game", False),
    ("tennis", "prizepicks", "games_won", "set1", False),
    ("tennis", "underdog", "breakpoints_won", "full_game", False),
    ("soccer", "prizepicks", "saves", "full_game", True),
    ("soccer", "underdog", "saves", "full_game", False),
    ("soccer", "prizepicks", "shots", "full_game", False),
])
def test_do_not_pool_other_prices_stats_or_periods(sport, app, stat, scope, held):
    from offer_contracts import expansion_reliability as rel
    f = dict(model_version=MODEL, sport=sport, platform=app, stat=stat, scope=scope, p_side=.65)
    assert rel.applies(f) is held
    assert not rel.applies(dict(f, p_side=.64999))
    assert not rel.applies(dict(f, model_version=rel.COMPONENTS))
    assert not rel.applies(dict(f, letter_basis="chance_payout_unknown"))
    assert rel.applies(dict(f, p_side=.91, model_version=rel.COMPONENTS))
    assert not rel.applies(dict(f, sport="nba", p_side=.98))


def test_frozen_pick_before_kickoff_is_held_but_settled_record_remains(monkeypatch):
    import potd
    now = datetime.now(timezone.utc)
    day = potd.ct_day(now)
    pick = dict(day=day, sport="soccer", stat="shots", period="full_game", line=1.5, side="over",
                p=.96, grade="A+", start_utc=(now+timedelta(hours=1)).isoformat(), model_version=MODEL)
    monkeypatch.setattr(potd, "picks", lambda _sport: [pick])
    monkeypatch.setattr(potd, "_observation", lambda *args: {})
    monkeypatch.setattr(potd, "next_pick_at", lambda *args: None)
    assert potd.sport_doc("soccer", False, now)["today"] is None
    assert pick["p"] == .96 and pick["grade"] == "A+"
    monkeypatch.setattr(potd, "card", lambda p, owner: p)
    pick["result"] = "win"
    assert potd.sport_doc("soccer", False, now)["today"] == pick


@pytest.mark.parametrize("sport,size", [("tennis", PHONE), ("soccer", DESK)])
def test_held_estimate_member_view(expansion, sport, size, ctx, env):
    from playwright.sync_api import expect
    from offer_contracts import expansion_reliability as rel
    doc = expansion[sport]
    case(sport, doc, .96560459, app="prizepicks")
    if sport == "soccer":
        doc.update(rel.publication(doc))
    p = open_page(ctx, env, "/#scout/board?sport=" + sport, size)
    board = p.locator("#hub-rows")
    expect(board).to_contain_text("Verified Player", timeout=30000)
    assert "96.6%" not in board.inner_text() and "A+" not in board.inner_text()
    board.locator(".h-player", has_text="Verified Player").first.click()
    card = p.locator("#hub-detail")
    expect(card).to_contain_text("Opponent 0", timeout=20000)
    expect(card).to_contain_text("No reliable percentage")
    assert "96.6%" not in card.inner_text() and "A+" not in card.inner_text()
    assert card.locator('[data-hub="detail-add"]:enabled').count() == 0
    assert card.locator(".v3p-scoutdot").count() == 0
    card.locator('[data-hub="history-side"][data-id="under"]').first.click()
    expect(card).not_to_contain_text("Grader side is")
    assert not p.errors
    no_h_scroll(p)


@pytest.mark.parametrize("side", ["over", "under"])
def test_single_sided_publication_keeps_offered_chance_only(side):
    from offer_contracts import expansion_reliability as rel
    doc = source("soccer")
    o, facts, f = case("soccer", doc, .04, side=side, single=True, push=.2)
    f["grade"] = "Lean"
    data = rel.publication(doc)["forecasts"]
    key = forecast_key(o)
    missing = "under" if side == "over" else "over"
    assert "p_" + missing not in data[key] and "p_" + missing in f
    member = wx._forecast(o, facts, data)
    assert member and wx._record(o, facts, member) == wx._record(o, facts, f)
    assert not wx._forecast(dict(o, sides={"over": {}, "under": {}}), facts, data)
    assert not wx._forecast(o, facts, {key: {**data[key], "p_side": .94}})


def test_doubles_do_not_bypass_extreme_guard():
    o, facts, f = case("tennis", source("tennis"), .96)
    f.update(model_version="doubles-1", sample=0, doubles_model={"tier": "passed"})
    assert wx._record(o, facts, f)["scout"]["chance_withheld"]


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
