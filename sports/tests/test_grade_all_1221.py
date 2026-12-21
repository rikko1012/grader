"""ga-1 (owner 2026-12-21: "grade any sport, any prop ... no minimum games, sample-size requirements, data thresholds").

Each opened gate: with its flag at the default the row keeps / gets its letter (or stake); with the rollback (the gate's own
flag =0, or GRADE_ALL_OPEN=0) it is held exactly as before. The keep-guards (ratio / floor / certain / role, price age,
one-sided) still fire with every gate open."""
import pytest

from gradecore import open_grades
from sports import board_view as bv
from sports import capabilities, containment, grade_rules


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv("GRADE_ALL_OPEN", raising=False)
    for k in open_grades.SWITCHES:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.delenv("NBA_STATS8", raising=False)
    monkeypatch.setenv("SPORTS_SEL1", "1")


def _rollback(monkeypatch, flag):
    """Both rollbacks restore the gate: its own flag, and the master switch."""
    for name in (flag, "GRADE_ALL_OPEN"):
        monkeypatch.setenv(name, "0")
        yield name
        monkeypatch.delenv(name)


# ---------------------------------------------------------------- the switch module

def test_every_switch_defaults_open_and_master_closes_all(monkeypatch):
    assert all(open_grades.state().values())
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
    assert not any(open_grades.state().values())
    monkeypatch.setenv("GRADE_ALL_OPEN", "")
    assert all(open_grades.state().values())          # empty keeps the default
    monkeypatch.setenv("SPORTS_SEL1_OPEN", "off")
    assert open_grades.state()["SPORTS_SEL1_OPEN"] is False and open_grades.is_open("SPORTS_THIN_OPEN")
    assert open_grades.key() != open_grades.key({"SPORTS_SEL1_OPEN": "1"})    # the key follows the switches
    assert open_grades.is_open("SPORTS_SEL1_OPEN", {"SPORTS_SEL1_OPEN": "1"})          # a mapping that names it wins
    assert not open_grades.is_open("SPORTS_SEL1_OPEN", {})                             # else the process env (off here)
    assert not open_grades.is_open("X", {"GRADE_ALL_OPEN": "0"})


# ---------------------------------------------------------------- sel-1 (#1)

@pytest.mark.parametrize("league,stat", [("nba", "points"), ("nfl", "rec_yds"), ("nfl", "rush_att"), ("nfl", "rush_yds")])
def test_sel1_open_keeps_letters_rollback_restores(league, stat, monkeypatch):
    x = {"ln": "over", "gr": "A", "pl": 0.62}
    assert not grade_rules.mark_sel(league, {"stat": stat}, x) and x["gr"] == "A"
    for _ in _rollback(monkeypatch, "SPORTS_SEL1_OPEN"):
        y = {"ln": "over", "gr": "A", "pl": 0.62}
        assert grade_rules.mark_sel(league, {"stat": stat}, y) and y["gr"] == "Lean" and y["mr"] == "sel-1"


# ---------------------------------------------------------------- sg-2 thin / stale, l10_contra (#2-4)

def test_thin_open_and_rollback(monkeypatch):
    assert bv.sanity_check(8.0, 7.5, "over", played=1) is None
    for _ in _rollback(monkeypatch, "SPORTS_THIN_OPEN"):
        assert bv.sanity_check(8.0, 7.5, "over", played=1) == "thin"


def test_stale_open_and_rollback(monkeypatch):
    kw = dict(last_at="2024-01-01T00:00:00Z", now="2026-12-21T00:00:00Z", played=10)
    assert bv.sanity_check(8.0, 7.5, "over", **kw) is None
    for _ in _rollback(monkeypatch, "SPORTS_STALE_OPEN"):
        assert bv.sanity_check(8.0, 7.5, "over", **kw) == "stale"


def test_l10_contra_open_and_rollback(monkeypatch):
    l10 = [2, 8, 0, 10]                                   # lean Over, 8 of 10 Unders
    assert bv.sanity_check(8.0, 7.5, "over", l10=l10) is None
    for _ in _rollback(monkeypatch, "SPORTS_L10_OPEN"):
        assert bv.sanity_check(8.0, 7.5, "over", l10=l10) == "l10_contra"


def test_plausibility_guards_still_fire_with_everything_open():
    assert bv.sanity_check(0.5, 11.5, "under") == "ratio_low"
    assert bv.sanity_check(60.0, 11.5, "over") == "ratio_high"
    assert bv.sanity_check(0.05, 0.5, "under") == "floor"
    assert bv.sanity_check(1.0, 0.5, "over", chances=(0.9995, 0.0005)) == "certain"
    assert bv.sanity_check(0.6, 1.5, "under", l10=[0, 10, 0, 10]) is None   # small_low needs Overs: none here
    assert bv.sanity_check(0.2, 1.5, "under", l10=[8, 2, 0, 10]) == "small_low"


# ---------------------------------------------------------------- cap-3 no-price arm (#10) vs priced-long arm (#9 KEEP)

def test_cap3_no_price_open_and_rollback(monkeypatch):
    assert bv.price_cap("fanduel", "over") is None
    for _ in _rollback(monkeypatch, "SPORTS_CAP3_NOPRICE_OPEN"):
        assert bv.price_cap("fanduel", "over")["b"] == "cap"


def test_cap3_priced_long_arm_still_holds():
    assert bv.price_cap("fanduel", "over", own_po=0.80)["b"] == "cap"
    assert bv.price_cap("fanduel", "over", own_po=0.55) is None
    assert bv.price_cap("prizepicks", "over") is None


# ---------------------------------------------------------------- vg-1 validation (#11), containment (#12), cf-1 (#13)

def test_validation_gate_open_and_rollback(monkeypatch):
    assert bv.gate_reason("nfl", "rec_yds") is None
    for _ in _rollback(monkeypatch, "SPORTS_VALIDATION_OPEN"):
        assert bv.gate_reason("nfl", "rec_yds") == bv.GATE_TEXT.format(LG="NFL")


def test_containment_verdicts_open_owner_switch_kept(monkeypatch):
    monkeypatch.setattr(containment, "pc_held", lambda lg: True)
    assert containment.contained("wnba", "points") is False
    for _ in _rollback(monkeypatch, "SPORTS_CONTAIN_OPEN"):
        assert containment.contained("wnba", "points") is True
    monkeypatch.setenv("SPORTS_CONTAIN_NBA", "1")                 # the owner's kill switch always contains
    assert containment.contained("nba", "points") is True


def test_cf1_open_keeps_letter_rollback_demotes(monkeypatch):
    x = {"ln": "over", "gr": "A"}
    assert not bv.mark_cal_unfitted(x, "identity-prior") and x == {"ln": "over", "gr": "A"}
    for _ in _rollback(monkeypatch, "SPORTS_CALFB_OPEN"):
        y = {"ln": "over", "gr": "A"}
        assert bv.mark_cal_unfitted(y, "identity-prior") and y["gr"] == "Lean" and y["cr"] == "cf-1"


# ---------------------------------------------------------------- nba8 (#15)

def test_nba8_all_stats_every_platform_open_and_rollback(monkeypatch):
    assert capabilities.nba_stats8_markets() == frozenset(capabilities.NBA_STATS8_ALL)
    assert capabilities.classify("nba", "pra").gradable and capabilities.classify("nba", "turnovers").gradable
    offer = {"platform": "fanduel", "variant": "standard", "scope": "full_game", "promotional": False, "event_id": "e",
             "sides": [{"side": "over", "offered": True}, {"side": "under", "offered": True}]}
    assert capabilities.nba8_tested(offer)
    one = dict(offer, sides=[{"side": "over", "offered": True}])
    assert not capabilities.nba8_tested(one)                       # one-sided rule kept
    for _ in _rollback(monkeypatch, "SPORTS_NBA8_OPEN"):
        assert capabilities.nba_stats8_markets() == frozenset()
        assert not capabilities.classify("nba", "pra").gradable and not capabilities.nba8_tested(offer)


# ---------------------------------------------------------------- slip pool (#25) follows vg-1

def test_slip_guard_follows_validation_switch(monkeypatch):
    from types import SimpleNamespace
    from sports.slips import pool
    monkeypatch.setattr(containment, "released", lambda lg: False)
    f = SimpleNamespace(model_version=bv.scout_models()[0], stat="rec_yds", chosen_side="over", projection_mean=60.0,
                        line=55.5, p_over=0.6, p_under=0.4, forecast_id="f", reason_codes=())
    assert pool.guard_reason(f, "nfl") is None
    for _ in _rollback(monkeypatch, "SPORTS_VALIDATION_OPEN"):
        assert pool.guard_reason(f, "nfl") == "model not validated for this market: projection only"


# ---------------------------------------------------------------- new sports policy (#26-28) + keep-guard

def _ns_grade(env):
    from gradecore import new_sports_policy as nsp
    return nsp.grade("nhl", 0.70, 0.30, 0.0, ("over", "under"), "prizepicks", "ns-base-3", env=env,
                     stat="shots", scope="full_game", model_artifact_sha256="x")


def test_new_sports_letters_open_and_rollback():
    g = _ns_grade({})
    assert g["letters"] and g["letter"] not in (None, "Lean") and g["chosen_side"] == "over" and g["slip_ok"]
    assert g["chances"]["over"] == pytest.approx(0.70)              # the model's chance, never raised
    for env in ({"SCOUT_NEWSPORTS_OPEN": "0"}, {"GRADE_ALL_OPEN": "0"}):
        w = _ns_grade(env)
        assert not w["letters"] and w["letter"] is None and w["stake_units"] == 0 and not w["slip_ok"]


def test_new_sports_keep_guard_and_owner_switch(monkeypatch):
    from sports.new_sports import member
    assert member.implausible(0.5, 11.5, (0.2, 0.8)) == "ratio_low"
    assert member.implausible(3.0, 2.5, (0.9995, 0.0005)) == "certain"
    assert member.implausible(0.04, 0.5, (0.1, 0.9)) == "floor"
    assert member.implausible(2.8, 2.5, (0.6, 0.4)) is None
    assert member.implausible(0.5, 11.5, (0.2, 0.8), {"SCOUT_NEWSPORTS_OPEN": "0"}) is None   # rollback = policy as before
    from sports.new_sports import physical_release
    env = member._release_env(None, "nhl", {"platform": "prizepicks"}, {physical_release.SWITCH["nhl"]: "0"})
    assert env["SCOUT_NEWSPORTS_OPEN"] == "0"                     # the sport's own letter switch keeps it closed


# ---------------------------------------------------------------- expansion (#37-47)

def _exp_result(**kw):
    r = {"grade": "Lean", "sport": "soccer", "stat": "shots", "platform": "prizepicks", "p_side": 0.64, "side": "over",
         "projection": 2.1, "line": 1.5, "units": 0.0, "stake_reason": "0U", "grade_reason": ["Lean: no past games at this stat."],
         "lean_cap": {"version": "thin-3-lean-cap", "model_letter": "A-"}}
    r.update(kw)
    return r


def _fitted(games=0, tier="failed"):
    return {"thin_model": {"games": games, "tier": tier, "version": "thin-1"}, "sample": games}


def test_expansion_uncaps_and_stakes_open(monkeypatch):
    from sports import expansion_elig as ee
    out = ee.apply(_exp_result(), _fitted(0), {}, frozenset(), 5)
    assert out["grade"] == "A-" and "lean_cap" not in out and out["units"] > 0 and out["ga_stake"] == "ga-1"
    assert out["p_side"] == 0.64                                       # chance unchanged


def test_expansion_rollback_restores_holds(monkeypatch):
    from sports import expansion_elig as ee
    for name in ("EXPANSION_OPEN", "GRADE_ALL_OPEN"):
        monkeypatch.setenv(name, "0")
        r = _exp_result()
        assert ee.apply(r, _fitted(0), {}, frozenset(), 5) is r       # thin-3 cap kept, no hold added on a Lean
        lettered = _exp_result(grade="A-", lean_cap=None, grade_reason=[])
        held = ee.apply(lettered, _fitted(0), {}, frozenset(), 5)
        assert held["grade"] == "Lean" and held["lean_cap"]["version"] == "elig-1" and held["units"] == 0.0
        failed = ee.apply(lettered, _fitted(2), {}, frozenset(), 5)
        assert failed["grade"] == "Lean" and failed["lean_cap"]["version"] == "elig-1f"
        monkeypatch.delenv(name)


def test_expansion_keep_guards(monkeypatch):
    from sports import expansion_elig as ee
    extreme = _exp_result(grade="A+", lean_cap=None, p_side=0.9, projection=4.0, line=1.5, grade_reason=[])
    held = ee.apply(extreme, _fitted(8, "passed"), {}, frozenset(), 5)
    assert held["grade"] == "Lean" and held["lean_cap"]["version"] == "xrg-1"      # xrg-1 ON under ga-1
    inc = ee.apply(_exp_result(grade="A-", lean_cap=None, grade_reason=[]), _fitted(2, "passed"),
                   {"stats_complete": False}, frozenset(), 5)
    assert inc["grade"] == "Lean" and inc["lean_cap"].get("facts") == "incomplete"  # hc-1 B3 (a failed read) kept
    unknown = ee.apply(_exp_result(grade="A-", lean_cap=None, letter_basis="chance_payout_unknown"),
                       _fitted(8, "passed"), {}, frozenset(), 5)
    assert unknown["units"] == 0.0                                                   # payout unknown stays 0U



# ---------------------------------------------------------------- new sports end to end (member.run -> member.board)

@pytest.mark.parametrize("sport,stat,scope,switch", [
    ("wnba", "points", "full_game", "SCOUT_NEW_SPORTS_PRIZEPICKS"),
    ("cbb", "points", "full_game", "SCOUT_NEW_SPORTS_SHADOW"),
    ("valorant", "kills", "maps1_2", "SCOUT_VALCOD_PP_RULES"),
    ("cod", "kills", "map1", "SCOUT_NEW_SPORTS_PRIZEPICKS"),
])
def test_new_sports_board_letters_at_default_and_a_pause_withdraws_them(tmp_path, sport, stat, scope, switch):
    import json
    from sports.new_sports import member
    from sports.tests import test_new_sports_member_1211 as M
    M.clock()
    env = M.on(sport)
    o = M.offer(sport, "ga", stat=stat, scope=scope)
    M.offers_file(tmp_path, sport, [o])
    M.put(tmp_path, M.receipt(o, p_over=.60))
    member.run(tmp_path, env=env, sports=[sport])

    def row(config):
        status, body = member.board(tmp_path, sport, env=config)
        assert status == 200
        return M.joined(json.loads(body))[0]

    active = row(env)
    pol = active["policy"]
    assert pol["letters"] and pol["letter"] not in (None, "Lean") and pol["chosen_side"] == "over" and pol["slip_ok"]
    paused = row({**env, switch: "0"})["policy"]                  # a paused platform / collector / rule: no letter
    assert not paused["letters"] and paused["letter"] is None and paused["stake_units"] == 0 and not paused["slip_ok"]
    rolled = row({**env, "SCOUT_NEWSPORTS_OPEN": "0"})["policy"]
    assert not rolled["letters"] and rolled["letter"] is None
    assert row(env)["policy"]["letters"]


def test_new_sports_board_holds_an_implausible_row(tmp_path):
    import json
    from sports.new_sports import member
    from sports.tests import test_new_sports_member_1211 as M
    M.clock()
    env = M.on("wnba")
    o = M.offer("wnba", "ga-x", stat="points", scope="full_game")
    M.offers_file(tmp_path, "wnba", [o])
    r = M.receipt(o, p_over=.9996)
    M.put(tmp_path, r)
    member.run(tmp_path, env=env, sports=["wnba"])
    status, body = member.board(tmp_path, "wnba", env=env)
    pol = M.joined(json.loads(body))[0]["policy"]
    assert not pol["letters"] and pol["letter"] is None and pol.get("hold") == "certain"
