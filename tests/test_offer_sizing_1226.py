"""An offer has one price decision even if another app supplied its grade."""
import copy
from datetime import datetime, timezone

import pytest

import grade_every
import offer_sizing
import slip_quality as sq
import board_first
from tests.test_grade_every_1223 import row, NOW, hist


@pytest.fixture(autouse=True)
def on(monkeypatch):
    for k in ("SCOUT_GRADE_EVERY", "SCOUT_PRICE_GUARD", "SCOUT_PARITY_EDGE"):
        monkeypatch.setenv(k, "1")


def pick(app="prizepicks", p=.56, units=.5, **extra):
    sc = dict(grade="B", side="over", p_side=p, p_over=p, p_under=1-p, p_push=0.,
              projection=11., hold=None, units=units, forecast_at="2026-12-23T10:00:00Z",
              validation={"kind": "live"})
    sc.update(extra)
    return row(app=app, scout=sc)


@pytest.mark.parametrize("side", ["over", "under"])
def test_single_side_cs2_live_card_is_already_conditional(side):
    r = pick(p=.65, side=side, p_over=.65 if side == "over" else None,
             p_under=.65 if side == "under" else None, p_push=.10)
    r["sport"] = "cs2"
    assert offer_sizing.own_chance(r["scout"], sport="cs2") == .65
    assert offer_sizing.apply(r)["scout"]["units"] == .5
    assert offer_sizing.own_chance(r["scout"], sport="lol") is None
    for bad in ({"p_push": 1}, {"p_push": True}, {"p_push": -.1}, {"p_side": .70},
                {"validation": {"kind": "research"}}, {"chance_basis": "raw"}):
        assert offer_sizing.apply(dict(r, scout={**r["scout"], **bad}))["scout"]["units"] == 0


def test_same_player_and_chance_different_costs():
    a, b = pick(), pick("underdog")
    old = copy.deepcopy([a, b])
    left, right = [grade_every.view(r, now=NOW) for r in (a, b)]
    assert old == [a, b]
    assert left["scout"]["p_side"] == right["scout"]["p_side"] == .56
    assert left["scout"]["grade"] == right["scout"]["grade"] == "B"
    assert left["scout"]["units"] == 0 and left["scout"]["sizing"]["reason"] == "entry_price"
    assert right["scout"]["units"] == .5
    assert offer_sizing.apply(left) is left
    assert [q["scout"]["units"] for q in grade_every.for_slips("nba", [a, b])] == [0, .5]


@pytest.mark.parametrize("display", ["0", "1"])
def test_reviewing_a_held_row_twice_never_clears_the_warning_or_makes_a_leg(monkeypatch, display):
    import gen_sports
    monkeypatch.setenv("SCOUT_PRICE_GUARD", display)
    monkeypatch.setenv("SCOUT_ONE_CHANCE", "1")
    primary = pick(p=.69)
    rec = pick("underdog", p=.96, reliability="role-review", chance_withheld=True)
    rec["market_chance"] = {"p_over": .72, "p_under": .28, "sources": 3}
    read = grade_every.Read("nba", "points")
    read.add(rec, NOW)
    first = grade_every.view(rec, read, NOW)
    assert first["scout"]["source_hold"] == "role-review"
    assert first["scout"]["validation"]["label"] == "Research grade"
    read.add(primary, NOW)
    again = grade_every.view(first, read, NOW)
    assert again == first and not grade_every.graded(again)
    assert not gen_sports.letter_ok(again)
    converted = dict(again, gen_board=True, pick_ok=True, result_ok=True)
    assert sq.exclusion(converted, datetime.fromtimestamp(NOW, timezone.utc), None, True) == "held"


@pytest.mark.parametrize("sport", ["nba","nfl","cs2","lol","dota","soccer","tennis","cbb","cfb","cod","nhl","mlb","wnba","valorant"])
def test_no_ranked_or_reserve_leg_on_a_known_price_miss(sport):
    r = dict(pick(), sport=sport, gen_board=True, pick_ok=True, result_ok=True)
    v = offer_sizing.apply(r)
    now = datetime.fromtimestamp(NOW, timezone.utc)
    assert v["scout"]["units"] == 0
    assert sq.exclusion(v, now, research_ok=True) == "no_stake"
    assert sq.exclusion(v, now, research_ok=True, relaxed=True) == "no_stake"


@pytest.mark.parametrize("attr,value", [("units_model",0),("uncalibrated",True),("letter_held",True),("no_stake","no_edge"),("chance_withheld",True)])
def test_price_cannot_reverse_an_original_veto(attr,value):
    r = pick(p=.75, **{attr:value})
    s = grade_every.view(r, now=NOW)["scout"]
    assert s["units"] == 0 and s["no_stake"]


def test_strict_offer_binding_and_no_stale_sizing():
    r = pick("underdog", .69)
    r["parity"] = {"sizes_pct":[.1]}
    for val in (.9,1.1,0,None,True,float("nan")):
        r["offer"]["over"]["payout"] = val
        result = offer_sizing.apply(r)
        assert result["scout"]["no_stake"] == "price_pending"
        assert "sizes_pct" not in result["parity"]
    r["offer"]["over"]["payout"] = 1.
    assert offer_sizing.apply(r) is r
    r["offer"]["under"]["offered"] = False
    assert offer_sizing.apply(r)["scout"]["units"] == 0


def test_do_not_repeat_a_stale_break_even_on_a_new_offer():
    shown = offer_sizing.apply(pick())
    assert offer_sizing.apply(shown) is shown
    assert shown["scout"]["sizing"]["be"] == pytest.approx(3**-.5,abs=1e-6)
    switched = dict(shown,offer=pick("underdog")["offer"])
    current = offer_sizing.apply(switched)["scout"]
    assert current["units"] == 0 and "PrizePicks" not in current["stake_reason"]
    assert current["sizing"]["be"] != shown["scout"]["sizing"]["be"]
    withdrawn = copy.deepcopy(shown)
    withdrawn["offer"]["over"]["offered"]=False
    closed = offer_sizing.apply(withdrawn)["scout"]
    assert closed["units"] == 0 and "be" not in closed["sizing"]


def test_decided_basis_once_and_only_once():
    s = pick(p=.54, p_over=.54, p_under=.36, p_push=.1)["scout"]
    assert offer_sizing.own_chance(s) == pytest.approx(.6)
    s.update(p_side=.60)
    assert offer_sizing.own_chance(s) == pytest.approx(.6)
    s.update(p_over=.60, p_under=.40)
    assert offer_sizing.own_chance(s) == pytest.approx(.6)
    s.update(p_over=.75)
    assert offer_sizing.own_chance(s) is None


def test_real_sportsbook_price_and_actual_side_required():
    r = pick("fanduel", .55)
    r["offer"]["over"]["price"] = 1.82
    r["payout"] = {"basis":"price", "break_even":{"over":.54945}}
    assert offer_sizing.apply(r) is r
    r["offer"]["over"]["price"] = 1.65
    assert offer_sizing.apply(r)["scout"]["no_stake"] == "price_pending"
    r["payout"]["break_even"]["over"] = .60606
    assert offer_sizing.apply(r)["scout"]["no_stake"] == "entry_price"
    r["offer"]["over"]["ask"] = .51
    assert offer_sizing.reference(r, "over") is None


def test_receipt_and_research_use_no_fabricated_stake():
    r = pick()
    payload = {"units":.5,"on_side":True,"scout_side":"over","forecast_p":.56,"grade":"B"}
    fixed = grade_every.receipt("nba", payload, r)
    assert fixed["units"] == 0 and fixed["grade"] == "B" and fixed["forecast_p"] == .56
    assert payload["units"] == .5
    approved_research = pick(p=.61, units=0, validation={"kind":"research"})
    displayed = grade_every.view(approved_research, now=NOW)["scout"]
    assert displayed["units"] == 0 and displayed["sizing"]["reason"] == "research"
    assert not displayed.get("no_stake")
    no_mean = row(app="prizepicks", history=hist(4, 6, 9.5))
    s = grade_every.view(no_mean, now=NOW)["scout"]
    assert s["grade"] and s["units"] == 0


def test_rollback_is_exact(monkeypatch):
    before = pick()
    monkeypatch.setenv("SCOUT_PRICE_GUARD", "0")
    assert offer_sizing.apply(before) is before
    assert grade_every.view(before, now=NOW)["scout"]["units"] == .5


def test_compare_without_promoting_or_hiding_non_native_lines():
    research = pick(p=.67, ap="form", ga=grade_every.MARK, units_model=0)
    source = copy.deepcopy(research)
    source["scout"].update(hold={"short":"Stat not graded"}, units=None)
    s = offer_sizing.apply(research, source)["scout"]
    assert s["sizing"]["reason"] == s["no_stake"] == "comparison"
    assert s["units"] == 0 and "manual" not in s["sizing"]
    assert board_first._edge_tier({}, 1) < board_first._edge_tier(s, 1) < board_first._edge_tier({}, -1)
    for k in ("uncalibrated", "no_stake", "letter_held", "chance_withheld", "shadow"):
        raw = dict(source, scout=dict(source["scout"], **{k:True}))
        held = offer_sizing.apply(research, raw)["scout"]
        assert board_first._edge_tier(held, 1) == 4


def test_newest_listing_must_have_a_result_binding_before_manual_tracking():
    from history_point.offer_stats import PP_NBA
    r = pick(p=.53, ap="form", ga=grade_every.MARK, units_model=0)
    r.update(inventory_only=True, view_only=False, history={"l10":{"over":8,"under":2,"n":10}})
    r["market"].update(stat=PP_NBA, stat_label="Fantasy Score", period="full_game")
    r["event"]["id"]="nba:espn:401234567"
    r["player"]["id"]="nba:player:espn:12345"
    r["offer"]["revision"]="rev-1"
    s=offer_sizing.apply(r)["scout"]
    assert s["units"] == 0 and s["sizing"]["manual"] and s["no_stake"] == "entry_price"
    for obj, attr in [("offer","revision"),("player","id"),("event","id"),("history","l10"),("market","stat_label")]:
        bad=copy.deepcopy(r)
        bad[obj].pop(attr)
        assert not offer_sizing.apply(bad)["scout"]["sizing"].get("manual")
    for other in [dict(r,view_only=True),dict(r,scout=dict(r["scout"],chance_withheld=True)),
                  dict(r,offer=dict(r["offer"], platform="underdog"))]:
        assert not offer_sizing.apply(other)["scout"]["sizing"].get("manual")


def test_single_side_forecast_price_and_missing_model_stake():
    r = pick(p=.62, p_under=None)
    assert offer_sizing.own_chance(r["scout"]) == .62
    assert offer_sizing.own_chance(dict(r["scout"],side="under")) is None
    assert offer_sizing.own_chance(dict(r["scout"],p_over=.63)) is None
    assert offer_sizing.own_chance(dict(r["scout"],p_under=.49)) is None
    assert offer_sizing.apply(dict(r,scout=dict(r["scout"],units=None)))["scout"]["units"] == 0
    for invalid in [True, [], "unexpected", 10**1000, float("nan")]:
        assert offer_sizing.apply(dict(r,scout=dict(r["scout"],units_model=invalid)))["scout"]["units"] == 0
    assert offer_sizing.apply(r, dict(r,scout=dict(r["scout"],units=.1)))["scout"]["units"] == .1
    unknown={"on_side":True,"scout_side":"over","grade":"B"}
    assert grade_every.receipt("nba",unknown)["units"] == 0
    assert grade_every.receipt("nba",dict(unknown,units_model=.25,units=.5))["units"] == .25
    assert grade_every.receipt("nba",dict(unknown,units=.5),pick())["units_model"] == .5


def test_missing_payout_and_malformed_quotes_cannot_allocate():
    r = pick("underdog",p=.75)
    r["offer"]["over"].pop("payout")
    assert grade_every.ratio(r,"over") is None
    for malformed in ([], "bad", 12):
        for broken in (dict(r,offer=malformed), dict(r,offer=dict(r["offer"], over=malformed))):
            assert offer_sizing.apply(broken)["scout"]["no_stake"] == "price_pending"
