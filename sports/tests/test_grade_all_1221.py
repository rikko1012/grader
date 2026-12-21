"""ga-1 (owner 2026-12-21: "grade any sport, any prop ... no minimum games, sample-size requirements, data thresholds").
Release scope (Codex, 2026-12-21): LETTERS ONLY.

For every opened gate:
  - a row lettered only because the gate is open shows the letter and chance, carries the `ga` marker, 0 units and is never a
    slip leg / tracked letter (the stake and eligibility paths read the base decision);
  - a row lettered before is byte-identical with the gate open or closed (same letter, stake, marks, sanity code);
  - the rollback (the gate's own flag =0, or GRADE_ALL_OPEN=0) gives the 2026-12-20 output exactly.
The keep-guards (ratio / floor / certain / role, price, one-sided, elig-1 0-game, hc-1 B3, xrg-1) fire with every gate open.
Web-side surfaces (workspace_*, slip_quality, potd, units_all): tests/test_grade_all_1221.py (no sports import there)."""
import json
from types import SimpleNamespace

import pytest

from gradecore import open_grades
from sports import board_view as bv
from sports import containment, grade_rules


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for k in ("GRADE_ALL_OPEN", *open_grades.SWITCHES, "NBA_STATS8", "SPORTS_SEL1_OPEN"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SPORTS_SEL1", "1")


def _modes(monkeypatch, flag):
    """open (default), then each rollback: the gate's own flag, and the master switch."""
    yield "open"
    for name in (flag, "GRADE_ALL_OPEN"):
        monkeypatch.setenv(name, "0")
        yield name
        monkeypatch.delenv(name)


def _base(fn, *a, **kw):
    with open_grades.base():
        return fn(*a, **kw)


# ---------------------------------------------------------------- the switch module

def test_switches_letters_only_and_master_closes_all(monkeypatch):
    assert all(open_grades.state().values())
    # no switch opens a stake or an eligibility rule (Codex review 2026-12-21)
    for gone in ("SPORTS_STAKE_OPEN", "LOL_STAKE_OPEN", "EXPANSION_STAKE_OPEN", "SPORTS_VALIDATION_OPEN", "SPORTS_NBA8_OPEN"):
        assert gone not in open_grades.SWITCHES
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
    assert not any(open_grades.state().values()) and not open_grades.any_open()
    monkeypatch.delenv("GRADE_ALL_OPEN")
    with open_grades.base():
        assert not open_grades.any_open() and not open_grades.is_open("SPORTS_THIN_OPEN")
    assert open_grades.is_open("SPORTS_THIN_OPEN")
    monkeypatch.setenv("SPORTS_THIN_OPEN", "off")
    assert not open_grades.is_open("SPORTS_THIN_OPEN") and open_grades.is_open("SPORTS_L10_OPEN")
    assert open_grades.is_open("X", {"X": "1"}) and not open_grades.is_open("X", {"GRADE_ALL_OPEN": "0"})


# ---------------------------------------------------------------- NBA / NFL quotes (quote_x_base differential)

LINE, MU = 7.5, 9.0
CASES = {   # flag -> (quote_x_base kwargs, expected base hold code / mark)
    "SPORTS_THIN_OPEN": dict(view={"played": 1}),
    "SPORTS_L10_OPEN": dict(l10=[2, 8, 0, 10]),
    "SPORTS_CAP3_NOPRICE_OPEN": dict(platform="fanduel"),
    "SPORTS_CALFB_OPEN": dict(calfb="identity-prior"),
}


def _q(**kw):
    return bv.quote_x_base("nba", "rebounds", 0.66, 0.34, MU, LINE, None, kw.pop("l10", None), **kw)


@pytest.mark.parametrize("flag", sorted(CASES))
def test_opened_quote_gets_the_letter_marked_and_the_base_code(flag, monkeypatch):
    kw = CASES[flag]
    base_x, base_code = _base(_q, **kw)
    assert base_x.get("b") or base_x.get("gr") == "Lean"           # the 2026-12-20 hold / demotion
    for mode in _modes(monkeypatch, flag):
        x, code = _q(**kw)
        if mode == "open":
            assert x["gr"] == "A" and x["ln"] == "over" and x["pl"] == 0.66 and not x.get("b")   # chance never raised
            assert x["ga"] == open_grades.MARK and x["ga0"] == {k: base_x[k] for k in bv.GA_MARK_KEYS if k in base_x}
            assert code == base_code                                # sanity.json / picks / pool read the base hold
            assert not ({"e", "s", "g"} & set(x)) or {"e", "s", "g"} <= set(base_x)   # no edge / rank added
        else:
            assert (x, code) == (base_x, base_code)                 # rollback: byte-identical


def test_lettered_quotes_are_identical_open_or_closed(monkeypatch):
    for kw in (dict(view={"played": 20}), dict(view={"played": 20}, platform="prizepicks"),
               dict(l10=[7, 3, 0, 10]), dict(view={"played": 20}, platform="fanduel", own_po=0.55)):
        base = _base(_q, **kw)
        assert base[0].get("gr") in ("A", "B", "C")
        assert _q(**kw) == base


def test_plausibility_guards_hold_an_opened_quote():
    # ratio / floor / certain / role (rg-1203) are not grade-all gates: held with every gate open, thin or not
    for mu, line, ch in ((0.5, 11.5, (0.2, 0.8)), (60.0, 11.5, (0.9, 0.1)), (0.04, 0.5, (0.1, 0.9)), (1.0, 0.5, (0.9995, 0.0005))):
        x, code = bv.quote_x_base("nba", "rebounds", ch[0], ch[1], mu, line, None, view={"played": 1})
        assert x.get("b") and code and code != "thin" and "ga" not in x


def test_extreme_check_rule_keeps_an_opened_quote_held():
    # extreme_check's ratio flag (>= 85%, projection under half / over twice the line, line >= 1) = rg-1203, not a ga-1 gate
    x, code = bv.quote_x_base("nba", "rebounds", 0.1, 0.9, 4.0, 9.5, None, view={"played": 1})
    assert x.get("b") == "role_low" and "ga" not in x and code == "role_low"
    y, _ = bv.quote_x_base("nba", "rebounds", 0.2, 0.8, 7.0, 9.5, None, view={"played": 1})   # 80%: opened as usual
    assert y.get("ga") == "ga-1" and y["ln"] == "under"


def test_sel1_opened_letter_marks_the_base_lean(monkeypatch):
    for mode in _modes(monkeypatch, "SPORTS_SEL1_OPEN"):
        x = {"ln": "over", "gr": "A", "pl": 0.62, "v": "cf-2"}
        demoted = grade_rules.mark_sel("nba", {"stat": "points"}, x)
        if mode == "open":
            assert not demoted and x["gr"] == "A" and x["ga"] == open_grades.MARK
            assert x["ga0"] == {"ln": "over", "v": "cf-2", "gr": "Lean", "mr": "sel-1"}
        else:
            assert demoted and x == {"ln": "over", "gr": "Lean", "gr0": "A", "pl": 0.62, "v": "cf-2", "mr": "sel-1",
                                     "mw": grade_rules.SEL_WHY}
    y = {"ln": "over", "gr": "A"}
    assert not grade_rules.mark_sel("nba", {"stat": "rebounds"}, y) and y == {"ln": "over", "gr": "A"}   # not a sel stat


def test_marks_and_letter_for_give_the_base_decision(monkeypatch):
    held_x, _ = _q(**CASES["SPORTS_THIN_OPEN"])
    sel_x = {"ln": "over", "gr": "A", "pl": 0.62}
    grade_rules.mark_sel("nba", {"stat": "points"}, sel_x)
    marks = grade_rules.marks_of([{"quotes": [{"record_id": "r1", "x": held_x}, {"record_id": "r2", "x": sel_x}]}])
    assert marks["r1"] == {"b": "thin", "ga": "ga-1"} and marks["r2"]["gr"] == "Lean" and marks["r2"]["mr"] == "sel-1"
    monkeypatch.setattr(grade_rules, "marks", lambda league: marks)
    assert grade_rules.letter_for("nba", "r1", "over", "A") is None          # held before: no letter for a leg / track
    assert grade_rules.letter_for("nba", "r2", "over", "A") == "Lean"        # sel-1 Lean before: Lean, 0U
    assert grade_rules.feature_best("nba", [{"quotes": [{"record_id": "r2", "platform": "prizepicks", "x": dict(sel_x, pl=0.7)}]}]) == 0


def test_slip_pool_and_tracked_picks_run_on_the_base_rules(monkeypatch):
    from sports import picks
    from sports.slips import pool
    seen = []
    real = bv.sanity_check

    def spy(*a, **kw):
        seen.append(open_grades.any_open())
        return real(*a, **kw)
    monkeypatch.setattr(bv, "sanity_check", spy)
    f = SimpleNamespace(model_version=bv.scout_models()[0], stat="rebounds", chosen_side="over", projection_mean=9.0, line=7.5,
                        p_over=0.66, p_under=0.34, p_push=0.0, forecast_id="f", reason_codes=())
    pool.guard_reason(f, "nba", "r1", {("r1", "f"): "thin"})
    picks.research_grade(f, "over", "nba")
    assert seen and not any(seen)                                            # every gate closed inside both


def test_containment_verdict_opens_for_letters_owner_switch_kept(monkeypatch):
    monkeypatch.setattr(containment, "pc_held", lambda lg: True)
    assert bv.contain_reason("wnba", "points") is not None
    assert bv.contain_reason("wnba", "points", display=True) is None
    assert containment.contained("wnba", "points") is False
    assert _base(containment.contained, "wnba", "points") is True
    monkeypatch.setenv("SPORTS_CONTAIN_NBA", "1")                            # the owner's kill switch always contains
    assert containment.contained("nba", "points") is True


def test_nba8_and_validation_are_not_opened():
    from sports import capabilities
    assert capabilities.nba_stats8_markets() == frozenset()                  # NBA_STATS8 unset: as on 2026-12-20
    assert bv.gate_reason("nfl", "rec_yds") == bv.GATE_TEXT.format(LG="NFL")  # edge / rank strip unchanged


# ---------------------------------------------------------------- new sports (WNBA, CBB, CFB, MLB, NHL, Valorant, CoD)

def _ns_grade(env, sport="nhl"):
    from gradecore import new_sports_policy as nsp
    return nsp.grade(sport, 0.70, 0.30, 0.0, ("over", "under"), "prizepicks", "ns-base-3", env=env,
                     stat="shots_on_goal", scope="full_game", model_artifact_sha256="x")


@pytest.mark.parametrize("sport", ["wnba", "cbb", "cfb", "mlb", "nhl", "valorant", "cod"])
def test_new_sports_opened_letter_is_0u_and_never_slip_ok(sport):
    g = _ns_grade({}, sport)
    assert g["letters"] and g["letter"] not in (None, "Lean") and g["chosen_side"] == "over"
    assert g["stake_units"] == 0.0 and g["slip_ok"] is False and g["ga"] == "ga-1"
    assert g["chances"]["over"] == pytest.approx(0.70)                        # the model's chance, never raised
    for env in ({"SCOUT_NEWSPORTS_OPEN": "0"}, {"GRADE_ALL_OPEN": "0"}):
        w = _ns_grade(env, sport)
        assert not w["letters"] and w["letter"] is None and w["stake_units"] == 0 and not w["slip_ok"] and "ga" not in w


def test_new_sports_released_cohort_is_unchanged(monkeypatch):
    from gradecore import new_sports_policy as nsp
    monkeypatch.setattr(nsp, "_base_status", lambda *a, **k: {"policy": nsp.POLICY, "letters": True, "reasons": []})
    opened, closed = _ns_grade({}), _ns_grade({"GRADE_ALL_OPEN": "0"})
    assert opened == closed and opened["slip_ok"] and opened["stake_units"] > 0 and "ga" not in opened


def test_new_sports_keep_guard_only_on_opened_rows(monkeypatch):
    from sports.new_sports import member
    assert member.implausible(0.5, 11.5, (0.2, 0.8)) == "ratio_low"
    assert member.implausible(3.0, 2.5, (0.9995, 0.0005)) == "certain"
    assert member.implausible(0.04, 0.5, (0.1, 0.9)) == "floor"
    assert member.implausible(2.8, 2.5, (0.6, 0.4)) is None
    assert member.implausible(5.4, 2.5, (0.9, 0.1)) == "role_high"          # extreme_check's rule (= rg-1203): >= 85%, over 2x
    assert member.implausible(0.5, 11.5, (0.2, 0.8), {"SCOUT_NEWSPORTS_OPEN": "0"}) is None
    from sports.new_sports import physical_release
    env = member._release_env(None, "nhl", {"platform": "prizepicks"}, {physical_release.SWITCH["nhl"]: "0"})
    assert env["SCOUT_NEWSPORTS_OPEN"] == "0"                                # the sport's own letter switch keeps it closed


def _ns_board(tmp_path, sport, stat, scope, p_over, oid="ga"):
    from sports.new_sports import member
    from sports.tests import test_new_sports_member_1211 as M
    M.clock()
    env = M.on(sport)
    o = M.offer(sport, oid, stat=stat, scope=scope)
    M.offers_file(tmp_path, sport, [o])
    M.put(tmp_path, M.receipt(o, p_over=p_over))
    member.run(tmp_path, env=env, sports=[sport])

    def row(config):
        status, body = member.board(tmp_path, sport, env=config)
        assert status == 200
        return M.joined(json.loads(body))[0]
    return env, row


@pytest.mark.parametrize("sport,stat,scope,switch", [
    ("wnba", "points", "full_game", "SCOUT_NEW_SPORTS_PRIZEPICKS"),
    ("cbb", "points", "full_game", "SCOUT_NEW_SPORTS_SHADOW"),
    ("valorant", "kills", "maps1_2", "SCOUT_VALCOD_PP_RULES"),
    ("cod", "kills", "map1", "SCOUT_NEW_SPORTS_PRIZEPICKS"),
])
def test_new_sports_board_letter_only_and_pause_rollback_withdraw(tmp_path, sport, stat, scope, switch):
    env, row = _ns_board(tmp_path, sport, stat, scope, .60)
    pol = row(env)["policy"]
    assert pol["letters"] and pol["letter"] not in (None, "Lean") and pol["chosen_side"] == "over"
    assert pol["stake_units"] == 0.0 and pol["slip_ok"] is False and pol["ga"] == "ga-1"
    for off in ({switch: "0"}, {"SCOUT_NEWSPORTS_OPEN": "0"}, {"GRADE_ALL_OPEN": "0"}):
        w = row({**env, **off})["policy"]
        assert not w["letters"] and w["letter"] is None and w["stake_units"] == 0 and not w["slip_ok"] and "ga" not in w


def test_new_sports_board_holds_an_implausible_opened_row(tmp_path):
    env, row = _ns_board(tmp_path, "wnba", "points", "full_game", .9996, "ga-x")
    pol = row(env)["policy"]
    assert not pol["letters"] and pol["letter"] is None and pol.get("hold") == "certain" and "ga" not in pol


def test_new_sports_bands_and_open_letters_never_both(tmp_path):
    """Codex #485 SCOUT_MODEL_BANDS with ga-1: an opened row shows its policy letter and no model_grade; the rollback gives
    the band path exactly as on the base branch."""
    env, row = _ns_board(tmp_path, "wnba", "points", "full_game", .60, "band")
    on = row({**env, "SCOUT_MODEL_BANDS": "1"})
    assert on["policy"]["letters"] and "model_grade" not in on
    off = row({**env, "SCOUT_MODEL_BANDS": "1", "GRADE_ALL_OPEN": "0"})
    assert not off["policy"]["letters"] and off["policy"]["letter"] is None


def test_new_sports_opened_cohort_is_the_model_band_cohort():
    """An opened letter needs the model's own minimum sample (no role / population prior), a standard PrizePicks / Underdog line
    and no hold-type field - the rows Codex's model band describes."""
    from sports.new_sports import member
    from sports.tests import test_new_sports_member_1211 as M
    M.clock()
    env = M.on("wnba")

    def pol(o, **r_over):
        r = M.receipt(o, p_over=.62)
        r.update(r_over)
        return member._policy("wnba", o, r, env)
    o = M.offer("wnba", "c1")
    assert pol(o)["letter"] == "A-" and pol(o)["ga"] == "ga-1" and pol(o)["stake_units"] == 0.0
    r = M.receipt(o, p_over=.62)
    assert not pol(o, inputs=r["inputs"][:4])["letters"]                       # 4 games < MIN_GAMES 5
    assert not pol(o, inputs=[])["letters"]                                     # no player game: never lettered
    assert not pol(dict(o, variant="goblin"))["letters"]
    assert not pol(o, chance_withheld=True)["letters"]
    released = {**env, "GRADE_ALL_OPEN": "0"}
    assert not member._policy("wnba", o, M.receipt(o, p_over=.62), released)["letters"]


def test_regate_turns_a_lost_release_into_a_letter_only_row(monkeypatch):
    from gradecore import new_sports_policy as nsp
    from sports.new_sports import member
    monkeypatch.setattr(nsp, "status", lambda *a, **k: {"policy": nsp.POLICY, "letters": True, "reasons": [], "open": "ga-1"})
    pol = {"policy": nsp.POLICY, "letters": True, "letter": "A", "stake_units": 1.5, "slip_ok": True, "chosen_side": "over",
           "chosen_p": 0.62, "label": "A Over", "chances": {"over": 0.62}}
    row = {"offer": {"platform": "prizepicks", "variant": "standard", "stat": "points", "scope": "full_game", "line": 14.5},
           "forecast": {"version": "v", "artifact_sha256": "s", "projection": 15.6, "p_over": 0.62, "p_under": 0.38, "sample": 8},
           "policy": pol}
    out = member.regate({"sport": "wnba", "rows": [row]}, {})["rows"][0]["policy"]
    assert out["letter"] == "A" and out["stake_units"] == 0.0 and out["slip_ok"] is False and out["ga"] == "ga-1"
    implausible = dict(row, forecast=dict(row["forecast"], projection=1.0))
    gone = member.regate({"sport": "wnba", "rows": [implausible]}, {})["rows"][0]["policy"]
    assert not gone["letters"] and gone["stake_units"] == 0.0
    thin = dict(row, forecast=dict(row["forecast"], sample=2))                 # under the model's minimum: no opened letter
    assert not member.regate({"sport": "wnba", "rows": [thin]}, {})["rows"][0]["policy"]["letters"]


# ---------------------------------------------------------------- soccer / tennis worker (sports/expansion_elig)

def _exp(**kw):
    r = {"grade": "A-", "sport": "soccer", "stat": "shots", "platform": "prizepicks", "p_side": 0.64, "side": "over",
         "projection": 2.1, "line": 1.5, "units": 0.5, "grade_reason": []}
    r.update(kw)
    return r


def _fit(games, tier="passed"):
    return {"thin_model": {"games": games, "tier": tier, "version": "thin-1"}, "sample": games}


B2_FACTS = {"identity": {"competition": "EPL"}, "stats": [{"stat": "shots", "games": 8}], "games": []}
B2_INPUTS = frozenset({("EPL", "espn", "shots")})


@pytest.mark.parametrize("name,fitted,facts,inputs,hold", [
    ("elig-1f", _fit(2, "failed"), {}, frozenset(), "elig-1f"),
    ("hc-1 B2", _fit(2, "passed"), B2_FACTS, B2_INPUTS, "hc-1"),
])
def test_expansion_opened_letter_is_0u_and_marked(name, fitted, facts, inputs, hold, monkeypatch):
    from sports import expansion_elig as ee
    base = _base(ee.apply, _exp(), fitted, facts, inputs, 5)
    assert base["grade"] == "Lean" and base["lean_cap"]["version"] == hold and base["units"] == 0.0
    for mode in _modes(monkeypatch, "EXPANSION_OPEN"):
        out = ee.apply(_exp(), fitted, facts, inputs, 5)
        if mode == "open":
            assert out["grade"] == "A-" and out["units"] == 0.0 and out["ga"] == "ga-1" and out["ga_hold"] == hold
            assert out["p_side"] == 0.64 and "lean_cap" not in out
        else:
            assert out == base


def test_expansion_holds_that_stay(monkeypatch):
    from sports import expansion_elig as ee
    # elig-1: no player game (a role / population prior) is never lettered; thin-3's 0-game Lean cap is untouched
    zero = ee.apply(_exp(), _fit(0, "failed"), {}, frozenset(), 5)
    assert zero["grade"] == "Lean" and zero["lean_cap"]["version"] == "elig-1" and "ga" not in zero
    capped = _exp(grade="Lean", units=0.0, lean_cap={"version": "thin-3-lean-cap", "model_letter": "A-"},
                  grade_reason=["Lean: no past games at this stat."])
    assert ee.apply(capped, _fit(0), {}, frozenset(), 5) is capped
    # hc-1 B3: an incomplete facts read is held
    inc = ee.apply(_exp(), _fit(2), {"stats_complete": False}, frozenset(), 5)
    assert inc["lean_cap"].get("facts") == "incomplete" and "ga" not in inc
    # xrg-1 on an opened letter: >= 85% with the projection over twice the line stays held
    ext = ee.apply(_exp(p_side=0.9, projection=4.0), _fit(2, "failed"), {}, frozenset(), 5)
    assert ext["grade"] == "Lean" and "ga" not in ext
    # a row lettered before is the same object (bytes, id and stake unchanged)
    ok = _exp()
    assert ee.apply(ok, _fit(8, "passed"), {}, frozenset(), 5) is ok


def test_expansion_carry_follows_the_base_rules():
    from sports import expansion_elig as ee
    held = _base(ee.apply, _exp(), _fit(2, "failed"), {}, frozenset(), 5)
    assert ee.carry_ok(held, None, frozenset(), 5) is False                 # re-made with its opened letter
    opened = ee.apply(_exp(), _fit(2, "failed"), {}, frozenset(), 5)
    assert ee.carry_ok(dict(opened, **_fit(2, "failed")), None, frozenset(), 5) is False
    assert ee.carry_ok(dict(_exp(), **_fit(8, "passed")), None, frozenset(), 5) is True


@pytest.mark.parametrize("view", [{"played": 0}, {"played": 20, "to10": "2024-01-01T00:00:00Z"}])
def test_empty_and_expired_stat_samples_stay_held(view):
    x, _ = _q(view=view, now="2026-12-21T00:00:00Z")
    assert x.get("b") in ("thin", "stale") and not x.get("ga") and not x.get("gr")


@pytest.mark.parametrize("pu,pp", [(-.01, 0), (float("nan"), 0), (.25, -.01), (.75, 0), (.05, 0)])
def test_invalid_mass_never_opens_a_letter(pu, pp):
    x, _ = bv.quote_x_base("nba", "assists", .75, pu, 9., 5.5, None, view={"played": 1}, model_pp=pp)
    assert x.get("gr") in (None, "Lean") and not x.get("ga")


@pytest.mark.parametrize("po,push", [(.9, .0998), (.0002, .0998)])
def test_ga_conditional_certainty_withholds_fresh_and_cached_letters(po, push):
    from sports.new_sports import member
    from sports.tests import test_new_sports_member_1211 as ns
    o = ns.offer("wnba", "ga-whole", line=14)
    env = ns.on("wnba")
    r = ns.receipt(o, p_over=po, p_push=push)
    assert not member._policy("wnba", o, r, env)["letters"]
    old = member._policy("wnba", o, ns.receipt(o, p_over=.63), env)
    assert old["letters"] and old["ga"]
    f = dict(version=r["version"], artifact_sha256=r["artifact_sha256"], projection=15.2, sample=8,
             p_over=po, p_under=1-po-push, p_push=push)
    doc = dict(sport="wnba", rows=[dict(offer=o, forecast=f, policy=old)])
    assert not member.regate(doc, env)["rows"][0]["policy"]["letters"]
