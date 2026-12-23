"""os-3 (owner 2026-12-01 item 4): an unavailable side is never actionable; a one-sided offer whose graded side the model expects
to lose reads as the model's estimate ("Model: Under 88.2% · only Over offered"), never "Lean Over" at 11.8%; no invented units and
no 50% cut - one-sided stakes follow the actual payout, settlement and break-even, SCOUT_ONESIDED_STAKE_RULE (default ON since 2026-12-20, =0 rollback).

Every player, team, line and number below is a LABELLED TEST FIXTURE."""
from datetime import datetime, timedelta, timezone

import pytest

import offer_sides as O
import slip_quality
import units_all
import workspace_expansion as wx
import workspace_genie

NOW = datetime(2099, 1, 1, tzinfo=timezone.utc)
GRADER_KEYS = ("side", "p_side", "p_over", "p_under", "p_push", "grade", "read_rev", "projection", "model_version", "forecast_at")


@pytest.fixture(autouse=True)
def defaults(monkeypatch):
    for k in ("SCOUT_SIDE_FACTS", "SCOUT_ONESIDED_STAKE_RULE", "SCOUT_UNITS_ALL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SCOUT_UNITS_ALL","1")  # Exercise the legacy floor against the stronger holds.
    return monkeypatch


def rec(sport="cs2", book="underdog", side="under", over=True, under=False, p_side=0.578, p_over=None, p_under=None, grade="B",
        units=0.0, line_type="standard", over_pay=1.0, under_pay=None, **extra):
    r = {"sport": sport, "event": {"status": "scheduled", "start_utc": "2099-01-02T00:00:00Z", "lock_utc": "2099-01-02T00:00:00Z",
                                    "id": "fixture-event", "teams": ["Fixture A", "Fixture B"]},
         "player": {"key": "fixture-player", "name": "Fixture Player", "team": "Fixture A"},
         "market": {"stat": "kills", "period": "maps12", "line_type": line_type},
         "offer": {"platform": book, "offer_id": "fx1", "revision": "d-fixture", "line": 18.5,
                   "over": {"offered": over, "payout": over_pay if over else None, "price": None},
                   "under": {"offered": under, "payout": under_pay if under else None, "price": None}},
         "scout": {"side": side, "read_rev": "r-fixture", "p_side": p_side, "p_over": p_over, "p_under": p_under, "p_push": 0.0,
                   "projection": 17.0, "grade": grade, "units": units, "stake_reason": None, "hold": None, "model_version": "MODEL",
                   "forecast_at": "2099-01-01T00:00:00Z", "validation": {"kind": "live"}},
         "state": {"kind": "ok", "reason": None}}
    if "units_model" in extra:
        r["scout"]["units_model"] = extra.pop("units_model")
    r.update(extra)
    return r


def grader(r):
    return {k: r["scout"].get(k) for k in GRADER_KEYS}, r["offer"]["revision"]


# ------------------------------------------------------------------------------------------------------- (a) side not offered
def test_side_not_offered_is_a_fact_with_no_units_and_grader_values_untouched():
    r = rec()                                                      # CS2 Underdog B Under on a higher-only line, units 0.0 today
    before = grader(r)
    O.apply(r)
    f = r["scout"]["offer_fact"]
    assert f == {"kind": "side_not_offered", "actionable": False, "text": "Under not offered", "model_side": "under", "model_p": 0.578}
    assert r["scout"]["units"] is None and r["scout"]["stake_reason"] is None       # never "0.0U" beside it
    assert grader(r) == before                                                       # side / chance / letter / revisions as logged


def test_side_not_offered_never_enters_the_slip_pool():
    r = O.apply(rec(units=0.5, units_model=0.5))
    assert r["scout"]["units_model"] == 0.0
    assert slip_quality.exclusion(r, NOW) == "side"


# ----------------------------------------------------------------------------- (b) one-sided, the model favours the missing side
def _tennis_lean_over(**kw):
    """An Underdog higher-only tennis line graded 'Lean' on the Over at 11.8% (sports/expansion_forecasts grades the best OFFERED
    side), the model's own Under at 88.2%. (A PrizePicks standard line offers both sides since main 5c5a9e4b.)"""
    return rec(sport="tennis", side="over", over=True, under=False, p_side=0.1183653, p_over=0.1183653, p_under=0.8816347,
               grade="Lean", units=None, slip_ok=True, **kw)


def test_one_sided_line_the_model_expects_to_lose_reads_as_the_model_estimate():
    r = _tennis_lean_over()
    before = grader(r)
    O.apply(r)
    f = r["scout"]["offer_fact"]
    assert f["kind"] == "model_side_not_offered" and f["actionable"] is False
    assert f["text"] == "Only Over offered" and f["model_side"] == "under"
    assert f["label"] == "Model: Under 88.2% · only Over offered"
    assert "Lean" not in f["label"] and "Lean" not in f["text"]
    assert r["scout"]["units"] is None and "units_model" not in r["scout"]
    assert grader(r) == before                                     # the logged grade (Lean Over 0.118) is unchanged
    assert slip_quality.exclusion(r, NOW) == "side"


def test_the_rule_is_the_models_own_two_chances_not_a_fixed_cut():
    # an Over-only line on the model's own side is a pick however close it is; the other way round it is not
    on = O.classify(rec(sport="soccer", side="over", p_side=0.501, p_over=0.501, p_under=0.499, grade="Lean"))
    off = O.classify(rec(sport="soccer", side="over", p_side=0.499, p_over=0.499, p_under=0.501, grade="Lean"))
    assert on["kind"] == "one_sided" and on["actionable"] is True
    assert off["kind"] == "model_side_not_offered"
    assert O.classify(rec(sport="soccer", side="over", p_side=0.5, p_over=0.5, p_under=0.5))["kind"] == "one_sided"   # a tie: no model side


def test_two_sided_rows_carry_no_fact():
    r = rec(side="over", over=True, under=True, under_pay=1.0, p_side=0.6, units=0.5)
    O.apply(r)
    assert "offer_fact" not in r["scout"] and r["scout"]["units"] == 0.5


def test_goblin_more_only_with_the_model_on_less_is_not_actionable():
    # PrizePicks goblin / demon lines take More only: Grader's Under there is a fact, never a pick
    r = O.apply(rec(book="prizepicks", line_type="goblin", side="under", p_side=0.61, grade="B", units=0.5, units_model=0.5))
    assert r["scout"]["offer_fact"]["text"] == "Under not offered" and r["scout"]["units"] is None
    assert slip_quality.exclusion(r, NOW) == "side"


@pytest.mark.parametrize("book", ["betrivers", "polymarket"])
def test_book_line_priced_on_one_side_with_no_grader_side_reads_the_model_estimate(book):
    # NBA / NFL research rows (no Grader side, e.g. "No edge over books") on a line the book prices Over only: the model's Under
    r = rec(sport="nba", book=book, side=None, p_side=None, p_over=0.24548, p_under=0.75452, grade=None, units=None)
    r["scout"]["hold"] = {"label": "Research estimate", "short": "No edge over books"}
    before = grader(r)
    O.apply(r)
    f = r["scout"]["offer_fact"]
    assert (f["kind"], f["actionable"], f["text"]) == ("model_side_not_offered", False, "Only Over offered")
    assert f["label"] == "Model: Under 75.5% · only Over offered" and r["scout"]["units"] is None
    assert grader(r) == before
    # the model on the offered side, a two-sided line, or no chances: nothing to add
    assert O.classify(rec(sport="nba", book=book, side=None, p_side=None, p_over=0.75, p_under=0.25)) is None
    assert O.classify(rec(sport="nba", book=book, side=None, p_side=None, p_over=0.25, p_under=0.75, under=True)) is None
    assert O.classify(rec(sport="nba", book=book, side=None, p_side=None)) is None


def test_genie_names_no_pick_for_a_non_actionable_line():
    r = O.apply(_tennis_lean_over())
    txt = workspace_genie._read(r, None, " on Underdog 8.5")
    assert txt == "Grader has no pick on Underdog 8.5: Model: Under 88.2% · only Over offered." and "Lean" not in txt


# --------------------------------------------------------------- (c) one-sided stakes follow the payout (default ON, unpark-1220)
def test_stake_rule_is_on_by_default_and_keeps_a_covered_stake():
    r = rec(side="over", p_side=0.62, grade="A-", units=1.5, units_model=0.0)        # Underdog higher-only at 1.0x, model's own side
    assert O.stake_rule_on()
    O.apply(r)
    assert r["scout"]["offer_fact"]["kind"] == "one_sided" and r["scout"]["units"] == 1.5       # 62% beats the 53.5% break-even
    assert O.key() == () and units_all.key() == ("ua", True)                                    # the defaults keep the base key


def test_stake_rule_on_by_default_removes_an_uncovered_stake_and_the_rollback_keeps_it(defaults):
    kw = dict(book="prizepicks", line_type="goblin", side="over", p_side=0.55, grade="B", units=0.5, units_model=0.5)
    r = O.apply(rec(**kw))                                                                         # default: rule on
    assert r["scout"]["units"] is None and r["scout"]["stake_reason"] == "No stake: PrizePicks does not publish the payout of a goblin pick"
    for off in ("0", "false", "off"):
        defaults.setenv("SCOUT_ONESIDED_STAKE_RULE", off)
        assert not O.stake_rule_on(), off
        r = O.apply(rec(**kw))
        assert r["scout"]["offer_fact"]["kind"] == "one_sided" and r["scout"]["units"] == 0.5, off
        assert units_all.key() == ("ua", True, ("sf", True), ("osr", False)), off              # the rollback joins every stake body's key


@pytest.mark.parametrize("case, want", [
    (dict(book="prizepicks", line_type="goblin"), "No stake: PrizePicks does not publish the payout of a goblin pick"),
    (dict(book="prizepicks", line_type="demon"), "No stake: PrizePicks does not publish the payout of a demon pick"),
    (dict(book="underdog", over_pay=2.48), "No stake: 2.48x payout line"),
    (dict(book="underdog", over_pay=1.0, p_side=0.52), "No stake: 52.0% is under the 53.5% break-even of the Underdog standard payout"),
    (dict(book="underdog", over_pay=1.0, slip_ok=False), "No stake: Grader does not settle this line"),
    (dict(book="betrivers", over_pay=1.8), "No stake: 55.0% is under the 55.6% break-even of the price 1.8"),
])
def test_stake_rule_on_removes_stakes_the_payout_does_not_cover(defaults, case, want):
    defaults.setenv("SCOUT_ONESIDED_STAKE_RULE", "1")
    kw = dict(side="over", p_side=0.55, grade="B", units=0.5, units_model=0.5)
    kw.update(case)
    r = rec(**kw)
    if r["offer"]["platform"] == "betrivers":
        r["offer"]["over"]["price"] = 1.8
    O.apply(r)
    assert r["scout"]["units"] is None and r["scout"]["units_model"] == 0.0 and r["scout"]["stake_reason"] == want
    assert r["scout"]["offer_fact"]["actionable"] is True                         # still a pick: only the stake follows the payout
    assert units_all.key() == ("ua", True)                                         # =1 is the default: the base cache key


def test_a_held_chance_never_prints_a_dash_in_the_stake_text():
    """unpark-1220: a one-sided row whose chance is held (p_side None) on a priced payout read 'No stake: — is under the 53.5%
    break-even'; it now says Grader shows no chance, the same words as the soccer / tennis withheld stake."""
    r = O.apply(rec(book="underdog", side="over", p_side=None, grade="B", units=0.5, over_pay=1.0))
    assert r["scout"]["units"] is None and r["scout"]["stake_reason"] == "No stake: Grader shows no chance on this line"
    assert "—" not in r["scout"]["stake_reason"]


def test_stake_rule_on_keeps_a_covered_payout(defaults):
    defaults.setenv("SCOUT_ONESIDED_STAKE_RULE", "1")
    r = O.apply(rec(book="underdog", side="over", p_side=0.6, grade="B+", units=1.0, over_pay=1.0))
    assert r["scout"]["units"] == 1.0
    ex = rec(book="polymarket", side="over", p_side=0.70, grade="A", units=1.0)
    ex["offer"]["over"]["ask"] = 0.62
    assert O.apply(ex)["scout"]["units"] == 1.0
    ex2 = rec(book="polymarket", side="over", p_side=0.658, grade="A", units=1.0)
    ex2["offer"]["over"]["ask"] = 0.68                                              # the live NFL case: an A under its own ask
    assert O.apply(ex2)["scout"]["units"] is None


def test_rollback_switch(defaults):
    defaults.setenv("SCOUT_SIDE_FACTS", "0")
    r = rec()
    O.apply(r)
    assert "offer_fact" not in r["scout"] and r["scout"]["units"] == 0.0
    assert units_all.key() == ("ua", True, ("sf", False), ("osr", True))


# ------------------------------------------------------------------------------------ the soccer / tennis builder (_record)
def _exp_record(p_over, p_under, grade="Lean", sides=("over",)):
    now = datetime.now(timezone.utc)
    o = {"sport": "tennis", "platform": "underdog", "offer_id": "fx-native", "revision": "rev1", "player": "Fixture Player",
         "team": "", "opponent": "Fixture Opponent", "match": "Fixture vs Opponent", "stat": "aces", "label": "Aces", "scope": "full_game",
         "variant": "standard", "line": 8.5, "start": (now + timedelta(hours=3)).isoformat(), "observed_at": now.isoformat(),
         "sides": {s: {"multiplier": None} for s in sides}}
    research = {"identity": {"event_id": "tennis:fx", "player_id": "tennis:fxp", "competition": "atp"}, "scope": "full_game",
                "games": [{"value": i % 12, "date": (now - timedelta(days=i + 1)).isoformat()} for i in range(10)], "context": {}}
    side = "over" if "over" in sides and (p_over >= p_under or "under" not in sides) else "under"
    f = {"id": "fx-forecast", "side": side, "p_side": p_over if side == "over" else p_under, "p_over": p_over, "p_under": p_under,
         "p_push": 0.0, "projection": 8.77, "range80": [1, 16], "grade": grade, "model_version": "fixture-model",
         "made_at": now.isoformat(), "sample": 10, "units": 0.0}
    return wx._record(o, research, f)


def test_expansion_record_reads_the_model_estimate_and_keeps_the_logged_grade():
    r = _exp_record(0.1183653, 0.8816347)
    s = r["scout"]
    assert (s["side"], round(s["p_side"], 4), s["grade"]) == ("over", 0.1184, "Lean")          # logged values untouched
    assert s["offer_fact"]["label"] == "Model: Under 88.2% · only Over offered"
    assert s["units"] is None and s["stake_reason"] is None
    assert s["validation"]["detail"].startswith("Model: Under 88.2% · only Over offered. Model estimate from 10")
    assert slip_quality.exclusion(r, datetime.now(timezone.utc)) == "side"


def test_expansion_one_sided_on_the_models_side_keeps_the_ua1_stake_with_the_rule_off(defaults):
    defaults.setenv("SCOUT_ONESIDED_STAKE_RULE", "0")
    r = _exp_record(0.6924, 0.3076)
    s = r["scout"]
    assert s["offer_fact"]["kind"] == "one_sided" and s["units"] == 0.5 and s["units_model"] == 0.0


def test_expansion_one_sided_with_no_confirmed_multiplier_has_no_stake_by_default():
    r = _exp_record(0.6924, 0.3076)                                    # Underdog Over-only, multiplier not confirmed by the feed
    s = r["scout"]
    assert s["offer_fact"]["kind"] == "one_sided" and s["units"] is None and s["units_model"] == 0.0
    assert s["stake_reason"] == "No stake: Underdog did not confirm the multiplier for this side"
    assert (s["side"], s["grade"]) == ("over", "Lean")                 # the grader's own values never move


def test_expansion_two_sided_line_unchanged():
    r = _exp_record(0.62, 0.38, grade="A-", sides=("over", "under"))
    assert "offer_fact" not in r["scout"] and r["scout"]["units"] == 1.5


def test_ev_legs_skip_a_line_with_no_pick(defaults):
    """EV (workspace_ev._legs): a line whose fact is not actionable gives no leg on either side; a two-sided line gives both."""
    import workspace_ev
    no_pick = O.apply(rec(side="under"))                                           # CS2 Underdog higher-only, Grader's Under
    two = rec(side="over", over=True, under=True, under_pay=1.0, p_side=0.6)
    two["offer"]["offer_id"] = "fx2"
    for r in (no_pick, two):
        r["event"]["start_utc"] = r["event"]["lock_utc"] = "2099-01-02T00:00:00Z"
    defaults.setattr(workspace_ev.wb, "records", lambda srv, sport: ([no_pick, two], {"body": b"x", "index": {}}) if sport == "cs2" else (None, None))
    defaults.setattr(workspace_ev, "_LEGS", {})
    _, legs = workspace_ev._legs(None)
    assert sorted((l["offer_id"], l["side"]) for l in legs) == [("fx2", "over"), ("fx2", "under")]
