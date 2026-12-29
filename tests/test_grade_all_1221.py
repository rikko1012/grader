"""ga-1 (owner 2026-12-21 "grade any sport, any prop"), web side. Release scope (Codex, 2026-12-21): LETTERS ONLY.

Every opened row (marked `ga` = "ga-1" by the sports service, the worker or this service) shows its letter and chance with 0 units
and is never slip_ok, an Auto-build / Slip Studio leg, POTD, a grade alert or a staked (ranked-first) row. A row lettered before
keeps exactly its stake. The rollback (GRADE_ALL_OPEN=0 or the gate's flag =0) gives the base output. No sports or lol import
here (test isolation); the sports-side rules are in sports/tests/test_grade_all_1221.py."""
import copy
from datetime import datetime, timedelta, timezone

import pytest

from gradecore import open_grades
from tests.test_workspace_all_sports import env  # noqa: F401 (fixture)
from tests.test_workspace_newsports_1211 import ns  # noqa: F401 (fixture)

NOW = datetime(2026, 12, 21, 18, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for k in ("GRADE_ALL_OPEN", *open_grades.SWITCHES, "CS2_SEL1", "SCOUT_UNITS_ALL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")          # the ua-1 display stakes on: an opened row must still read 0U


def _not_a_pick(rec, sport=None):
    """Units 0 and outside every pick surface (Auto-build / Studio pool, POTD, grade alerts, the stake approval)."""
    import potd
    import slip_quality
    import units_all
    import workspace_alerts
    sc = rec["scout"]
    assert sc["ga"] == open_grades.MARK
    assert sc.get("units") in (0, 0.0, None) and units_all.model_units(sc) in (0, 0.0, None)
    assert not units_all.approved(sc) and not units_all.staked(sc)
    assert rec.get("slip_ok") is not True
    assert slip_quality.exclusion(dict(rec, sport=sport or rec["sport"]), NOW, None, True) is not None
    assert potd.exclusion(sport or rec["sport"], rec, NOW, "2026-12-21") is not None
    assert not workspace_alerts.match(rec, {"minGrade": "B-"}, set(), [rec], NOW.timestamp())


# ---------------------------------------------------------------- NBA / NFL hub record (workspace_sports)

X_OPEN = {"ga": "ga-1", "ga0": {"b": "thin", "v": "sg-2"}, "gp": "sports-gp-1", "gr": "A", "ln": "over", "n": 0, "n4": "n4s-1",
          "pbasis": "incl_push", "pl": 0.66, "v": "cf-2"}          # = sports board_view.quote_x_base, thin gate opened


def _ws_doc(x):
    fc = {"f1": {"po": 0.66, "pu": 0.34, "pp": 0.0, "mu": 9.0, "m": "sm-1", "at": "2026-12-21T00:00:00Z"}}
    ev = {"ev1": {"start_utc": "2026-12-22T00:30:00Z", "home": {"abbr": "NYK", "team_id": "t1"},
                  "away": {"abbr": "BOS", "team_id": "t2"}}}
    m = {"e": "ev1", "k": "nba:ev1|p1|rebounds|full_game", "st": "rebounds", "pid": "nba:player:espn:1", "n": "A Player",
         "tm": "NYK", "tid": "t1", "mk": {"l": 7.5, "at": {}}}
    q = {"r": "r1", "p": "prizepicks", "l": 7.5, "o": [1, 1], "t": "2026-12-21T17:55:00Z", "f": "f1", "x": x}
    return {"fc": fc, "events": ev, "stats": {"rebounds": "Rebounds"}}, m, q


def test_nba_opened_letter_is_0u_and_never_a_pick():
    import workspace_sports as ws
    doc, m, q = _ws_doc(X_OPEN)
    rec, _ = ws.record_of("nba", doc, m, q, {})
    s = rec["scout"]
    assert (s["side"], s["grade"], s["p_side"]) == ("over", "A", 0.66)
    assert s["units"] == 0 and s["units_model"] == 0 and s["no_stake"] == "grade_only" and s["stake_reason"] == ws.GA_STAKE_TEXT
    _not_a_pick(rec, "nba")
    # the same letter lettered before (no ga marker): its ua-1 stake, exactly as on the base branch
    plain = {k: v for k, v in X_OPEN.items() if k not in ("ga", "ga0")}
    rec2, _ = ws.record_of("nba", *_ws_doc(plain), {})
    assert rec2["scout"]["units"] == 1.0 and "ga" not in rec2["scout"] and "no_stake" not in rec2["scout"]
    # the board's cap selection keeps the opened quote at the base quote's place (held -> no side)
    assert ws._sided_rank(doc, m, q) == 3 and ws._sided_rank(*_ws_doc(plain), ) == 0


def test_nba_no_stake_text_matches_the_board_script():
    import re
    from pathlib import Path
    import workspace_sports as ws
    js = (Path(__file__).resolve().parents[1] / "web" / "sports" / "table.js").read_text(encoding="utf-8")
    assert re.search(r'grade_only: "([^"]+)"', js).group(1) == ws.GA_STAKE_TEXT == ws.NO_STAKE_TEXT["grade_only"]


def test_research_form_point_is_never_graded():
    """A research-only form point (history-p1), including a value of 0, is never a projection or a letter."""
    import workspace_points
    for value in (0.0, 6.5):
        rec = {"sport": "nba", "scout": {"side": None, "grade": None}, "event": {"status": "scheduled"},
               "offer": {"over": {"offered": True}, "under": {"offered": True}}}
        workspace_points.attach(rec, {"model": workspace_points.VERSION, "projection": value, "n": 5})
        assert rec["scout"] == {"side": None, "grade": None}          # never a side, letter, chance or stake


# ---------------------------------------------------------------- CS2 kills sel-1 (letter_containment / workspace_api)

def _cs2_row(**kw):
    x = {"id": "k1", "prop": "kills", "side": "More", "p": 0.61, "grade": "B", "model_grade": "B", "units": 1.0, "units_model": 1.0,
         "book": "prizepicks", "line": 30.5, "scope": "12", "nick": "s1mple", "team": "NAVI", "opponent": "G2",
         "start": "2026-12-22T10:00:00Z", "matchup": "NAVI vs G2", "graded_model": "perf-cm2", "graded_at": "2026-12-21T10:00:00Z",
         "over_available": True, "under_available": True, "mod_higher": 1.0, "mod_lower": 1.0}
    x.update(kw)
    return x


@pytest.fixture
def cs2(monkeypatch, tmp_path):
    import letter_containment as lc
    monkeypatch.setenv("CS2_SEL1", "1")
    monkeypatch.delenv("SCOUT_LETTER_CONTAINMENT", raising=False)
    monkeypatch.delenv("SCOUT_CONTAIN_CS2", raising=False)
    monkeypatch.setattr(lc, "_calibration_held", lambda sport: False)
    lc.configure(tmp_path)
    return lc


def test_cs2_kills_opened_letter_is_0u_and_never_a_pick(cs2, monkeypatch):
    import workspace_api as wa
    rec = wa.record_of(_cs2_row())
    s = rec["scout"]
    assert (s["grade"], s["p_side"], s["units"], s["units_model"]) == ("B", 0.61, 0.0, 0.0) and "letter_held" not in s
    _not_a_pick(rec, "cs2")
    row = cs2.cs2_board({"rows": [_cs2_row(), _cs2_row(id="h1", prop="hs", grade="A-", model_grade="A-", units=1.5)]})["rows"]
    assert row[0]["grade"] == "B" and row[0]["units"] == 0.0 and row[0]["ga"] == "ga-1" and not row[0].get("letter_held")
    assert row[1] == _cs2_row(id="h1", prop="hs", grade="A-", model_grade="A-", units=1.5)      # headshots untouched
    card = cs2.cs2_card({"grade": {"prop": "kills", "grade": "B", "units": 1.0}, "verdict": _cs2_row()})
    assert card["verdict"]["grade"] == "B" and card["verdict"]["units"] == 0.0 and card["grade"]["units"] == 0.0
    for name in ("CS2_SEL1_OPEN", "GRADE_ALL_OPEN"):          # rollback: sel-1's Lean, exactly as before
        monkeypatch.setenv(name, "0")
        r0 = wa.record_of(_cs2_row())["scout"]
        assert r0["grade"] is None and r0["letter_held"] and "ga" not in r0
        b0 = cs2.cs2_board({"rows": [_cs2_row()]})["rows"][0]
        assert b0["grade"] == "LEAN" and b0["letter_held"] and "ga" not in b0
        monkeypatch.delenv(name)
    # the sport's own containment is never opened
    monkeypatch.setenv("SCOUT_CONTAIN_CS2", "1")
    monkeypatch.setenv("SCOUT_LETTER_CONTAINMENT", "1")
    assert not cs2.sel_opened("cs2", "kills", {"contained": True, "stats": []})


# ---------------------------------------------------------------- soccer / tennis (workspace_expansion, reliability)

def _exp_setup(sport="soccer", **f):
    from tests.test_expansion_elig_1204_web import setup
    return setup(sport, **f)


def _exp_rec(offer, research, forecast):
    import workspace_expansion as wx
    return wx._record(offer, copy.deepcopy(research), copy.deepcopy(forecast))


FAILED_TIER = dict(grade="A", sample=2, thin_model={"version": "thin-1", "games": 2, "tier": "failed"}, stake_tier="failed")


def test_expansion_worker_opened_letter_is_0u_and_never_slip_ok(monkeypatch):
    offer, research, f = _exp_setup(**dict(FAILED_TIER, tier=None), ga="ga-1", ga_hold="elig-1f")
    rec = _exp_rec(offer, research, f)
    assert rec["scout"]["grade"] == "A" and rec["scout"]["p_side"] == f["p_side"] and not rec["scout"].get("chance_withheld")
    assert rec["slip_ok"] is False
    _not_a_pick(rec)


def test_expansion_member_failed_tier_letter_opens_letter_only(monkeypatch):
    offer, research, f = _exp_setup(**FAILED_TIER)          # a carried letter on a failed 1-4-game tier (web elig-1f rule)
    rec = _exp_rec(offer, research, f)
    assert rec["scout"]["grade"] == "A" and rec["scout"]["units"] == 0.0 and rec["slip_ok"] is False
    _not_a_pick(rec)
    for name in ("EXPANSION_OPEN", "GRADE_ALL_OPEN"):        # rollback: the held Lean, 0U, no chance - as before
        monkeypatch.setenv(name, "0")
        r0 = _exp_rec(offer, research, f)
        assert r0["scout"]["grade"] == "Lean" and r0["scout"]["units"] == 0.0 and "ga" not in r0["scout"] and not r0["slip_ok"]
        monkeypatch.delenv(name)


def test_expansion_holds_that_stay_on_the_web(monkeypatch):
    from tests.test_expansion_elig_1204_web import BUREL, ZERO_SOCCER
    for kw in (BUREL, ZERO_SOCCER):                          # no player games: never lettered (role / population prior)
        rec = _exp_rec(*_exp_setup("tennis" if kw is BUREL else "soccer", **kw))
        assert rec["scout"]["grade"] == "Lean" and rec["scout"]["units"] == 0.0 and "ga" not in rec["scout"]
    ext = dict(FAILED_TIER, p_side=0.9, projection=9.0)      # >= 85% with the projection over twice the line: xrg-1 keeps it
    offer, research, f = _exp_setup(**ext)
    f["line"] = offer["line"]
    rec = _exp_rec(offer, research, f)
    assert "ga" not in rec["scout"]


def test_expansion_lettered_rows_keep_their_stake(monkeypatch):
    offer, research, f = _exp_setup(grade="A", sample=12, stake_tier="passed", component_model=None)
    opened = _exp_rec(offer, research, f)
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
    assert _exp_rec(offer, research, f) == opened and "ga" not in opened["scout"]


def test_reliability_failed_cohort_arm_opens_letter_only_extreme_arm_stays(monkeypatch):
    from offer_contracts import expansion_reliability as rel
    f = {"sport": "tennis", "model_version": rel.COUNT, "p_side": 0.70, "platform": "underdog", "stat": "games_played",
         "scope": "full_game", "grade": "A", "id": "x", "sample": 9, "projection": 22.0}
    assert rel.ga_opened(f) and not rel.applies(f) and rel.member_copy(f) is f
    tail = dict(f, p_side=0.9)
    assert not rel.ga_opened(tail) and rel.applies(tail) and rel.member_copy(tail)["reliability"] == rel.RULE
    import workspace_expansion as wx
    assert wx.ga_opened(f, f, None)
    for name in ("EXPANSION_OPEN", "GRADE_ALL_OPEN"):
        monkeypatch.setenv(name, "0")
        assert not rel.ga_opened(f) and rel.applies(f) and rel.member_copy(f)["reliability"] == rel.RULE
        monkeypatch.delenv(name)


# ---------------------------------------------------------------- new sports (workspace_newsports)

def _ns_row(policy):
    when = (NOW + timedelta(hours=14)).isoformat()
    return {"row_id": "n-ga1", "policy": policy,
            "forecast": {"id": "nsf-1", "version": "ns-base-3", "forecast_at": NOW.isoformat(), "p_over": 0.62, "p_under": 0.38,
                         "p_push": 0.0, "projection": 15.2, "sample": 8, "artifact_sha256": "a"},
            "identity": {"event_id": "wnba:espn:E-ga1", "player_id": "wnba:espn:P-ga1", "source": "espn"},
            "history": {"avg": 13.5, "games": [], "windows": {}},
            "offer": {"sport": "wnba", "platform": "prizepicks", "offer_id": "ga1", "event_id": "wnba:prizepicks:g-ga1",
                      "player": "Player ga1", "player_id": "wnba:prizepicks:p-ga1", "team": "AAA", "opponent": "BBB",
                      "teams": ["AAA", "BBB"], "match": "AAA @ BBB", "stat": "points", "label": "Points", "scope": "full_game",
                      "line": 14.5, "variant": "standard", "start": when, "observed_at": NOW.isoformat(), "revision": "r1",
                      "sides": {"over": {"multiplier": None}, "under": {"multiplier": None}}}}


OPENED_POLICY = {"policy": "ns-gp-1", "letters": True, "letter": "A-", "chosen_side": "over", "chosen_p": 0.62,
                 "stake_units": 0.0, "slip_ok": False, "ga": "ga-1", "label": "A- Over", "chances": {"over": 0.62, "under": 0.38}}


@pytest.mark.parametrize("bands", ["1", "0"])
def test_new_sports_opened_letter_is_0u_never_slip_ok_with_or_without_model_bands(bands, monkeypatch):
    import workspace_newsports as wn
    monkeypatch.setenv("SCOUT_MODEL_BANDS", bands)
    rec = wn._record(_ns_row(OPENED_POLICY), "wnba")
    s = rec["scout"]
    assert (s["grade"], s["side"], s["units"]) == ("A-", "over", 0.0) and s["p_side"] == pytest.approx(0.62)
    assert rec["slip_ok"] is False and "model_grade" not in s                  # one grade shown, never a band beside it
    _not_a_pick(rec, "nba")                                                     # the strictest pool branch
    released = dict(OPENED_POLICY, stake_units=1.5, slip_ok=True)
    released.pop("ga")
    r2 = wn._record(_ns_row(released), "wnba")
    assert r2["scout"]["units"] == 1.5 and r2["slip_ok"] is True and "ga" not in r2["scout"]   # a released row: unchanged
    forged = dict(OPENED_POLICY, stake_units=2.0)                               # an opened marker never carries a stake
    assert wn._record(_ns_row(forged), "wnba")["scout"]["grade"] is None


def test_new_sports_http_board_card_and_recheck_with_model_bands(ns, monkeypatch):
    """Codex #485 SCOUT_MODEL_BANDS=1 with ga-1 over the real member service: the opened WNBA row shows its letter at 0U (no band
    beside it), the card agrees, the slip check refuses it as a leg; GRADE_ALL_OPEN=0 gives the band row exactly."""
    from tests.test_workspace_newsports_1211 import _job, codes, fresh, offer, recheck, recs, wire
    from tests.test_workspace_all_sports import API
    from tests.test_workspace_api import call
    monkeypatch.setenv("SCOUT_MODEL_BANDS", "1")
    joined = offer("wnba", "joined")
    _job(ns, monkeypatch, "wnba", [joined], [(joined, .65)])
    rec = next(iter(recs(ns, "wnba").values()))
    sc = rec["scout"]
    assert sc["grade"] == "A-" and sc["units"] == 0.0 and sc["ga"] == "ga-1" and "model_grade" not in sc and not rec["slip_ok"]
    _not_a_pick(rec, "nba")
    rid = rec["offer"]["offer_id"]
    status, card = call(ns, "GET", API + f"line?sport=wnba&book=prizepicks&id={rid}")
    assert status == 200 and card["record"]["scout"]["grade"] == "A-" and card["record"]["scout"]["units"] == 0.0
    leg = wire(rec, "over")
    status, check = recheck(ns, [leg])
    assert status == 200 and codes(check, leg)                      # never accepted as a leg
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
    fresh()
    b = recs(ns, "wnba")[rid]["scout"]                             # read-time rollback, before any new snapshot
    assert b["model_grade"] == "A-" and b["grade"] is None and b["units"] is None and "ga" not in b
    from tests.test_workspace_newsports_1211 import member
    assert member.run(ns.root, sports=["wnba"])["sports"]["wnba"]["status"] == "ok"   # a snapshot built with the gate closed
    fresh()
    assert recs(ns, "wnba")[rid]["scout"] == b


# ---------------------------------------------------------------- Dota (gradecore/dota_policy, dota_estimates, workspace_dota)

def _dota(env):
    from gradecore import dota_policy
    return dota_policy.grade(0.66, 0.34, 0.0, ("over", "under"), "prizepicks", "dota-proj-x", artifact=None, env=env)


def test_dota_opened_letter_is_0u_and_never_slip_ok():
    g = _dota({})
    assert g["letters"] and g["letter"] and g["override"] == "ga-1" and g["ga"] == "ga-1"
    assert g["stake_units"] == 0.0 and g["slip_ok"] is False and g["chances"]["over"] == pytest.approx(0.66)
    for env in ({"SCOUT_DOTA_GRADES_OPEN": "0"}, {"GRADE_ALL_OPEN": "0"}):
        w = _dota(env)
        assert not w["letters"] and w["letter"] is None and w["stake_units"] == 0.0 and "ga" not in w


def test_dota_owner_override_unchanged():
    from gradecore import dota_policy
    owner = {dota_policy.OWNER_ENV: "dota-proj-x"}
    opened, closed = _dota(owner), _dota({**owner, "GRADE_ALL_OPEN": "0"})
    assert opened == closed and opened["override"] == "owner" and opened["slip_ok"] and "ga" not in opened


def test_dota_member_record_of_an_opened_letter():
    import workspace_dota as wd
    rec = {"sport": "dota", "offer": {"platform": "prizepicks", "over": {"offered": True}, "under": {"offered": True}},
           "scout": {}, "event": {}, "player": {}, "market": {}}
    est = {"letter": "B+", "chosen_side": "over", "chosen_p": 0.6, "decided": {"over": 0.6, "under": 0.4}, "stake_units": 0.0,
           "slip_ok": False, "override": "ga-1", "forecast_id": "d1", "model_version": "dota-proj-x", "made_at": NOW.isoformat()}
    wd._graded(rec, est)
    assert rec["scout"]["grade"] == "B+" and rec["scout"]["units"] == 0.0 and rec["scout"]["ga"] == "ga-1"
    assert rec["slip_ok"] is False


def test_dota_keep_guard():
    import dota_estimates as de
    assert de.ga_implausible(1.0, 20.5, (0.95, 0.05)) == "ratio_low"
    assert de.ga_implausible(90.0, 20.5, (0.9, 0.1)) == "ratio_high"
    assert de.ga_implausible(21.0, 20.5, (0.9995, 0.0005)) == "certain"
    assert de.ga_implausible(21.0, 20.5, (0.55, 0.45)) is None
    assert de.ga_implausible(1.6, 3.5, {"over": 0.12, "under": 0.88}) == "extreme"


# ---------------------------------------------------------------- cache key

def test_units_key_unchanged_at_default_and_follows_a_rollback(monkeypatch):
    import units_all
    base = units_all.key()
    assert not any(isinstance(x, tuple) and x and x[0] == "ga" for x in base)
    monkeypatch.setenv("SPORTS_THIN_OPEN", "0")
    assert units_all.key() != base


@pytest.mark.parametrize("side,chance,expected", [
    ("over", .62, True), ("over", .496, False), ("over", .95, False),
    ("over", 1.01, False), ("under", .38, False), ("under", .62, False),
])
def test_ga_letter_rechecks_the_decided_side_and_chance(side, chance, expected):
    import workspace_newsports as wn
    row = _ns_row(dict(OPENED_POLICY, chosen_side=side, chosen_p=chance))
    row["forecast"].update(p_over=.496, p_under=.304, p_push=.2)
    row["offer"]["line"] = 14
    card = wn._record(row, "wnba")
    assert bool(card["scout"]["grade"]) is expected
    assert not card["slip_ok"] and not card["scout"].get("units")


@pytest.mark.parametrize("legacy", ["0", "1"])
def test_cached_nfl_raw_letter_never_regains_stake(monkeypatch, legacy):
    from tests.test_cal_fit_provenance_stake_1203 import _rec, PLAIN_A, FB
    monkeypatch.setenv("SCOUT_UNITS_ALL", legacy)
    rec, row = _rec(PLAIN_A, ca=FB)
    assert rec["scout"]["grade"] == "A" and row["ga"] == open_grades.MARK
    _not_a_pick(rec, "nfl")


@pytest.mark.parametrize("switch", ["GRADE_ALL_OPEN", "EXPANSION_OPEN"])
def test_cached_soccer_grade_cannot_turn_into_pick_on_rollback(monkeypatch, switch):
    offer, research, forecast = _exp_setup(grade="A", sample=7, stake_tier="passed", ga="ga-1", ga_hold="hc-1")
    monkeypatch.setenv(switch, "0")
    rec = _exp_rec(offer, research, forecast)
    assert rec["scout"]["grade"] == "Lean" and not rec["slip_ok"]
    _not_a_pick(rec)


def test_personal_tracking_keeps_receipt_but_cannot_price_entry(cs2, monkeypatch):
    monkeypatch.setattr("time.time", NOW.timestamp)  # The live check returns at the same recorded instant.
    import json
    import types
    from unittest.mock import patch
    import workspace_api as api
    import workspace_sports as ws
    doc,m,q = _ws_doc(X_OPEN)
    q["g"] = 1
    nba,x = ws.record_of("nba",doc,m,q,{})
    x["rec"] = json.dumps(nba)
    leg = dict(book="prizepicks",side="over",row_id=x["rid"],rev=x["rev"],line=x["l"],read_rev=x["read_rev"],shown_p=.66)
    snap = {"index":{(leg["book"],leg["row_id"]):x},"at":NOW.timestamp(),"feeds":{leg["book"]:{"state":"ok"}}}
    with patch.object(ws,"snapshot",return_value=snap), patch.object(ws,"live_check",return_value={"ok":True}):
        res = ws.check_leg(None,leg,"nba",NOW)
        assert res["ok"] and res["_ev"]["p"] is None
        assert ws.payload(x, leg, res, {})["forecast_units"] == 0
        _not_a_pick(nba)
    x = _cs2_row(graded_line=30.5)
    cs = api.record_of(x)
    fc = dict(state="ok",pick_status="open",line=x["line"],pick=x["side"],model_version=x["graded_model"],logged_at=x["graded_at"],
              p_pick=x["p"],units=x["units"],grade=x["grade"])
    leg = dict(book=x["book"],side="over",row_id=x["id"],rev=api.offer_rev(x),line=x["line"],read_rev=api.read_rev(x),shown_p=.61)
    srv = types.SimpleNamespace(shared=lambda *a,**kw:(True,fc),slip_leg_check=lambda *a,**kw:None)
    snap = {"index":{(x["book"],x["id"]):x},"at":NOW.timestamp(),"feeds":{x["book"]:{"state":"ok"}}}
    res = api.check_leg(srv,leg,snap,{},NOW)
    assert res["ok"] and res["_ev"]["p"] is None
    assert api._payload(x, leg, res, {})["forecast_units"] == 0
    _not_a_pick(cs)
