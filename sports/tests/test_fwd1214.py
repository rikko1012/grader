"""nmr-1 (NBA minutes x rate, REGISTER A17), rvs-2 (NFL volume x share for rush_att / rec / rec_yds / pass_yds, A18) and
the fr-1 kickoff / settlement step (sports/model/fwdrec.py), protocol opportunity-1214-v1.

Fixtures only (the packaged ds-1 history + small pgn-1 / store fixtures built here). The fixture games are before the
Dec 14 registration, so the forward worlds run with a TEST registration time (stated where it is set); the real
constants and the pre-registration refusal are tested with the real values."""
import gzip
import json
import shutil
import sqlite3
import time
import tracemalloc
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from sports import config, identity, store
from sports.contracts import Event, Membership, OfferSnapshot, Player, SideQuote, StatObservation, Team
from sports.model import datasets, forward, fwd, fwdrec, nmr1, rvs1, rvs2
from sports.tests import test_rvs1 as R
from sports.tests.test_fwd import fworld, world  # noqa: F401 - the fwd.run fixture world (NBA, Jan 31 2026)

NP, RP = nmr1.load()["params"], rvs2.load()["params"]
TEST_REG = "2026-01-01T00:00:00Z"          # the fixture games (Mar 17 / Nov 2 2026) are before the real registration
SIDES = (SideQuote("over", True), SideQuote("under", True))


@pytest.fixture(scope="module")
def hist(tmp_path_factory):
    gz = forward.ART_DIR / "history_ds1_2026-10-23.db.gz"
    if not gz.exists():
        pytest.skip("packaged history not present")
    db = tmp_path_factory.mktemp("fwd1214_hist") / "h.db"
    with gzip.open(gz, "rb") as src, open(db, "wb") as dst:
        shutil.copyfileobj(src, dst)
    return db


def _ro(db):
    return sqlite3.connect(Path(db).resolve().as_uri() + "?mode=ro", uri=True)


def _news(path, league, rows, reads=()):
    import pregame_news as pgn
    con = pgn.connect(path)
    for eid, kind, scope, event, at, payload in rows:
        payload = dict(payload)
        con.execute("INSERT INTO news (sport, league, kind, scope, subject, event, observed_at, start_at, source, "
                    "content_hash, payload, version) VALUES ('sports',?,?,?,?,?,?,?,?,?,?,'pgn-1')",
                    (league, kind, scope, f"{league}:player:espn:{eid}", event, at, payload.pop("_start", None), "test",
                     "h", json.dumps(payload)))
    for at in reads:
        con.execute("INSERT OR REPLACE INTO current VALUES ('sports','injury',?,?, '', 'h', 0, ?, ?)",
                    (f"league:{league}", f"read:{at}", at, at))
    con.commit()
    con.close()
    return path


# ============================================================================================ constants / protocol
def test_protocol_constants_are_the_registered_values_and_rvs1_is_unchanged():
    for mod in (nmr1, rvs2):
        assert mod.PROTOCOL_ID == "opportunity-1214-v1"
        assert mod.PROTOCOL == "cec2c266cae174bf7f5f1890b27a013936c75f292201000190ed7a899691b65b"
        assert mod.REGISTRATION == "2026-12-14T15:09:52Z"
        for m in mod.Recorder.MARKETS:
            assert mod.Recorder.protocol(m) == (mod.PROTOCOL, mod.REGISTRATION)
            assert mod.Recorder.protocol_id(m) == "opportunity-1214-v1"
    assert (rvs1.PROTOCOL_ID, rvs1.REGISTRATION) == ("rvs-1-rush-att-dec14-v1", "2026-12-14T07:56:27Z")
    assert rvs1.PROTOCOL == "de3e0002424509c04b785eb114d613df4d3a142dd16985bef88d3ad79193f313"
    assert rvs1.VERSION == "rvs-1" and rvs2.VERSION == "rvs-2" and nmr1.VERSION == "nmr-1"
    assert rvs1.load()["sha"] == "8d9dbe8c8d8ae108" != rvs2.load()["sha"] != nmr1.load()["sha"]
    assert {nmr1.Recorder.PREFIX, rvs2.Recorder.PREFIX} == {"nmr1", "rvs2"}          # never the nrm-1 / rvs-1 tables
    assert nmr1.Recorder.ENV == "SPORTS_SHADOW_NMR1" and rvs2.Recorder.ENV == "SPORTS_SHADOW_RVS2"


def test_an_unregistered_market_records_locally_but_the_review_export_refuses(monkeypatch, tmp_path):
    monkeypatch.setattr(nmr1.Recorder, "PROTOCOLS", {"*": {"id": "x", "hash": None, "registration": None}})
    assert nmr1.Recorder.protocol("points") == (fwdrec.UNREGISTERED, None)
    with pytest.raises(fwdrec.ProtocolUnregistered, match="PROTOCOLS"):
        fwdrec.export("nmr1", "2026-01-01T00:00:00Z", path=tmp_path / "none.db", for_review=True)
    assert fwdrec.export("nmr1", "2026-01-01T00:00:00Z", path=tmp_path / "none.db")["batches"] == []


def test_artifacts_are_frozen_and_tamper_refuses(tmp_path):
    for mod in (nmr1, rvs2):
        a = mod.load()
        assert a["cutoff"] == "2026-10-23T00:00:00Z" and a["sha"] == fwdrec._sha(a["params"])[:16]
        bad = json.loads(mod.ARTIFACT.read_text(encoding="utf-8"))
        bad["params"]["tampered"] = 1
        p = tmp_path / f"{mod.VERSION}.json"
        p.write_text(json.dumps(bad), encoding="utf-8")
        assert mod.load(p) is None and mod.load(tmp_path / "missing.json") is None


# ========================================================================================================== nmr-1
def _rot():
    def p(q, pos, use, ast, pi=1.0):
        return {"q": q, "pi": pi, "use": use, "ast": ast, "pos": pos, "name": pos, "apps": 5}
    return {"pg": p(34, "G", 20, 9), "sg": p(30, "G", 14, 3), "sf": p(32, "F", 16, 3), "pf": p(28, "F", 10, 2),
            "c": p(30, "C", 12, 2), "g6": p(18, "G", 7, 2), "c7": p(14, "C", 4, 1, 0.6)}


def test_redistribution_conserves_minutes_and_respects_the_cap():
    rot = _rot()
    for outs in ({"pg"}, {"c"}, {"pg", "c", "c7"}, set()):
        rd = nmr1.redistribute(rot, outs, NP)
        vac = sum(rot[k]["pi"] * rot[k]["q"] for k in outs)
        assert rd["vacated"] == pytest.approx(vac)
        assert sum(rd["gain"].values()) + rd["unassigned"] == pytest.approx(vac)        # nothing invented or lost
        assert set(rd["gain"]) == set(rot) - outs and all(v >= 0 for v in rd["gain"].values())
        assert sum(rd["gain"].values()) <= NP["lambda"] * vac + 1e-9
    hot = nmr1.redistribute(rot, {"sg"}, {"lambda": 1.0, "kappa": 3.0}, {"pg": 41.5})
    assert hot["gain"]["pg"] == pytest.approx(0.5) and "pg" in hot["capped"]            # CAP minutes
    assert sum(hot["gain"].values()) + hot["unassigned"] == pytest.approx(30.0)


def test_stat_specific_effects_differ_by_who_is_out():
    rot = _rot()
    guard, center = nmr1.redistribute(rot, {"pg"}, NP), nmr1.redistribute(rot, {"c"}, NP)
    assert guard["x_ast"] > 3 * center["x_ast"] and guard["x_use"] > center["x_use"]    # the ball handler's assists
    assert guard["x_fc"] == 0.0 and center["x_fc"] > 0.25                               # frontcourt minutes: the center
    assert guard["gain"]["sg"] > guard["gain"]["sf"] and center["gain"]["c7"] / 14 > center["gain"]["sf"] / 32
    core = {"ok": True, "minutes": 30.0, "minutes_base": 30.0, "rates": {"pts": .6, "reb": .2, "ast": .15, "fg3m": .06},
            "components": {}, "flags": [], "box_known_at": "x", "availability_observed_at": None}
    g = {m: nmr1.stat_forecast(dict(core, x=guard), NP, m)["model_mean"] for m in nmr1.MARKETS}
    c = {m: nmr1.stat_forecast(dict(core, x=center), NP, m)["model_mean"] for m in nmr1.MARKETS}
    z = {m: nmr1.stat_forecast(dict(core, x={"x_use": 0, "x_ast": 0, "x_fc": 0}), NP, m)["model_mean"] for m in nmr1.MARKETS}
    assert g["assists"] > c["assists"] > z["assists"] and c["rebounds"] > g["rebounds"] == z["rebounds"]
    assert g["points"] > c["points"] > z["points"]
    assert nmr1.CHANNEL == {"points": "x_use", "threes": "x_use", "assists": "x_ast", "rebounds": "x_fc"}
    for m in nmr1.MARKETS:
        r = nmr1.stat_forecast(dict(core, x=guard), NP, m)
        assert abs(r["pmf"].sum() - 1) < 1e-9 and len(r["pmf"]) == len(nmr1.dists.grid(m)[1])
        cm = r["components"]["mean"]
        assert cm["value"] == pytest.approx(cm["before_teammates"] + cm["teammate_component"])


EVN, STARTN = "nba:espn:401810853", "2026-03-18T02:00:00Z"
ATN, ATN2, KN = "2026-03-17T20:00:00Z", "2026-03-17T20:45:00Z", "2026-03-01T00:00:00Z"
FOX, WEMBY, VASSELL, KORNET = "4066259", "5104157", "4395630", "3064560"
OUT = {"status": "Out", "fantasy_status": "OUT", "return_date": "2026-03-20", "espn_date": "2026-03-17T19:00Z"}
NBA_OFFERS = ((FOX, "De'Aaron Fox", "points", 22.5, "prizepicks"), (FOX, "De'Aaron Fox", "assists", 6.5, "prizepicks"),
              (WEMBY, "Victor Wembanyama", "points", 25.5, "underdog"),
              (WEMBY, "Victor Wembanyama", "rebounds", 11.5, "prizepicks"),
              (VASSELL, "Devin Vassell", "points", 15.5, "prizepicks"), (KORNET, "Luke Kornet", "rebounds", 5.5, "underdog"))


@pytest.fixture(scope="module")
def bxn(hist):
    con = _ro(hist)
    bx = nmr1.Boxes(con, "2025-11-01T00:00:00Z")
    con.close()
    return bx


@pytest.fixture(scope="module")
def news_nba(tmp_path_factory):
    act = {"status": "Active", "espn_date": "2026-03-17T20:20Z"}
    return _news(tmp_path_factory.mktemp("fwd1214_nn") / "pgn.db", "nba", [
        (VASSELL, "injury", "league:nba", "", "2026-03-17T19:30:00Z", OUT),
        (VASSELL, "injury", "league:nba", "", "2026-03-17T20:30:00Z", act)],     # observed AFTER the first forecast
        reads=("2026-03-17T19:00:00Z",))                                       # an unchanged report read at 19:00


def _nmr(bxn, news, who, at, market="points"):
    ncon = sqlite3.connect(news) if news else None
    try:
        fn = (lambda ids: fwdrec.read_availability(ncon, "nba", at, EVN, STARTN, ids)) if ncon is not None else None
        return nmr1.forecast(bxn, NP, {"team": "SA", "player_id": f"nba:player:espn:{who}", "start_utc": STARTN}, at,
                             market, fn)
    finally:
        if ncon is not None:
            ncon.close()


def test_nmr1_availability_is_by_observed_at(bxn, news_nba):
    before = _nmr(bxn, news_nba, FOX, "2026-03-17T19:29:59Z")            # one second before the Out was observed
    after = _nmr(bxn, news_nba, FOX, ATN)
    later = _nmr(bxn, news_nba, FOX, ATN2)                               # 20:30: listed Active again
    for r in (before, after, later):
        assert r["ok"] and r["components"]["teammates"]["availability"]["state"] == "known"
    assert before["components"]["teammates"]["teammates_out"] == []
    outs = after["components"]["teammates"]["teammates_out"]
    assert [o["name"] for o in outs] == ["Devin Vassell"] and outs[0]["observed_at"] == "2026-03-17T19:30:00Z"
    assert outs[0]["ruling"] == "av_out" and outs[0]["source"]["archive_row"] > 0
    rd = after["components"]["teammates"]["redistribution"]
    assert sum(rd["gains"].values()) + rd["unassigned_minutes"] == pytest.approx(rd["vacated_minutes"])
    m = after["components"]["minutes"]
    assert m["value"] == pytest.approx(m["base"] + rd["gain_minutes"]) and rd["gain_minutes"] > 0
    assert m["base"] == pytest.approx(before["components"]["minutes"]["value"])
    assert after["model_mean"] > before["model_mean"] == pytest.approx(later["model_mean"])
    assert later["components"]["teammates"]["teammates_out"] == []
    assert "lineup_missing" in after["flags"] and m["role"]["basis"] == "recent_starter_rate"
    assert _nmr(bxn, news_nba, VASSELL, ATN)["reason"] == "target_ruled_out"


def test_nmr1_unknown_report_is_never_healthy_and_a_questionable_is_not_out(bxn, tmp_path):
    none = _nmr(bxn, None, FOX, ATN)
    assert none["ok"] and "availability_unknown" in none["flags"]
    t = none["components"]["teammates"]
    assert t["basis"] == "no_absence_information" and t["redistribution"] is None and t["teammates_out"] == []
    assert none["components"]["minutes"]["value"] == pytest.approx(none["components"]["minutes"]["base"])
    stale = _news(tmp_path / "stale.db", "nba", [(VASSELL, "injury", "league:nba", "", "2026-03-16T12:00:00Z", OUT)])
    s = _nmr(bxn, stale, FOX, ATN)                                      # the only read is 32 h old
    assert "availability_unknown" in s["flags"] and s["components"]["teammates"]["availability"]["why"] == "report_stale"
    assert s["model_mean"] == pytest.approx(none["model_mean"])
    assert _nmr(bxn, stale, VASSELL, ATN)["ok"]                          # a stale Out never removes the target either
    q = dict(OUT, status="Day-To-Day", fantasy_status="GTD")
    quest = _news(tmp_path / "q.db", "nba", [(VASSELL, "injury", "league:nba", "", "2026-03-17T19:30:00Z", q)])
    r = _nmr(bxn, quest, FOX, ATN)
    assert "availability_unknown" not in r["flags"] and r["components"]["teammates"]["teammates_out"] == []
    lineup = _news(tmp_path / "lu.db", "nba", [
        (FOX, "lineup", "event:nba:401810853", "401810853", "2026-03-18T01:20:00Z", {"starter": True, "_start": STARTN})])
    lu = _nmr(bxn, lineup, FOX, "2026-03-18T01:30:00Z")
    assert lu["components"]["minutes"]["role"] == {"basis": "pregame_lineup", "starter": True,
                                                   "observed_at": "2026-03-18T01:20:00Z",
                                                   "archive_row": lu["components"]["minutes"]["role"]["archive_row"]}
    assert "lineup_missing" not in lu["flags"]
    assert "lineup_missing" in _nmr(bxn, lineup, FOX, "2026-03-18T01:19:59Z")["flags"]   # not yet observed


def test_nmr1_missing_inputs_abstain_with_a_reason(bxn):
    r = nmr1.forecast(bxn, NP, {"team": "SA", "player_id": "nba:player:espn:0", "start_utc": STARTN}, ATN, "points")
    assert not r["ok"] and r["reason"] == "player_history_short" and "mean" not in r
    r = nmr1.forecast(bxn, NP, {"team": "NOPE", "player_id": f"nba:player:espn:{FOX}", "start_utc": STARTN}, ATN,
                      "points")
    assert not r["ok"] and r["reason"] == "team_history_short"


# ========================================================================================================== rvs-2
EVF, GAMEF, STARTF = R.EV, R.GAME, R.START
ATF, ATF2, KF = R.AT, R.AT2, R.K
SWIFT, MONANGAI, WILLIAMS, BURDEN, ODUNZE = "4259545", "4608686", "4431611", "4685278", "4431299"
NFL_OFFERS = ((SWIFT, "D'Andre Swift", "rush_att", 15.5, "prizepicks"), (MONANGAI, "Kyle Monangai", "rush_att", 9.5, "prizepicks"),
              (WILLIAMS, "Caleb Williams", "rush_att", 4.5, "prizepicks"), (WILLIAMS, "Caleb Williams", "pass_yds", 225.5, "underdog"),
              (BURDEN, "Luther Burden III", "rec", 4.5, "prizepicks"), (ODUNZE, "Rome Odunze", "rec", 4.5, "underdog"),
              (ODUNZE, "Rome Odunze", "rec_yds", 55.5, "prizepicks"), (BURDEN, "Luther Burden III", "rush_att", 0.5, "underdog"))


@pytest.fixture(scope="module")
def bxf(hist):
    con = _ro(hist)
    bx = rvs2.Boxes(con, "2025-09-01T00:00:00Z")
    gsis = {str(e): g for g, e in con.execute("SELECT gsis_id, espn_id FROM nfl_ids WHERE espn_id IS NOT NULL")}
    con.close()
    return bx, gsis


def _out_f(at="2026-11-02T19:00Z"):
    return {"status": "Out", "fantasy_status": "OUT", "return_date": "2026-11-08", "espn_date": at}


@pytest.fixture(scope="module")
def news_nfl(tmp_path_factory):
    act = {"status": "Active", "espn_date": "2026-11-02T20:20Z"}
    return _news(tmp_path_factory.mktemp("fwd1214_nf") / "pgn.db", "nfl", [
        (SWIFT, "injury", "league:nfl", "", "2026-11-02T19:30:00Z", _out_f()),
        (ODUNZE, "injury", "league:nfl", "", "2026-11-02T19:30:00Z", _out_f()),
        (SWIFT, "injury", "league:nfl", "", "2026-11-02T20:30:00Z", act)], reads=("2026-11-02T19:00:00Z",))


def _rv(bxf, news, who, market, at=ATF, line=None):
    bx, gsis = bxf
    ncon = sqlite3.connect(news) if news else None
    try:
        fn = (lambda ids: fwdrec.read_availability(ncon, "nfl", at, EVF, STARTF, ids)) if ncon is not None else None
        return rvs2.forecast(bx, RP, {"team": "CHI", "opp": "SEA", "home": 0, "player_id": gsis[who],
                                      "start_utc": STARTF}, at, market, line, fn)
    finally:
        if ncon is not None:
            ncon.close()


def test_rvs2_volume_identities_and_game_script_only_from_a_game_line(bxf):
    a = _rv(bxf, None, MONANGAI, "rush_att")
    b = _rv(bxf, None, MONANGAI, "rush_att", line={"team_spread": -7.0, "implied_total": 27.0})
    c = _rv(bxf, None, MONANGAI, "rush_att", line={"team_spread": 7.0, "implied_total": 17.0})
    for r in (a, b, c):
        v = r["components"]["team_volume"]
        assert v["carries_nonqb"] == pytest.approx(v["plays"] * v["rate_c"])
        assert v["pass_att"] == pytest.approx(v["plays"] * v["rate_a"])
        assert v["targets"] == pytest.approx(v["pass_att"] * v["targets_per_att"]) and v["targets"] <= v["pass_att"]
        assert 0 < v["rate_c"] + v["rate_a"] < 1.05 and "QB carries" in v["qb_carries"]
    assert "line_missing" in a["flags"] and "line_missing" not in b["flags"]
    assert a["components"]["team_volume"]["without_game_script"]["carries_nonqb"] == pytest.approx(
        a["components"]["team_volume"]["carries_nonqb"])
    assert b["components"]["team_volume"]["carries_nonqb"] > c["components"]["team_volume"]["carries_nonqb"]  # favourite runs
    assert b["components"]["team_volume"]["without_game_script"]["carries_nonqb"] == pytest.approx(
        a["components"]["team_volume"]["carries_nonqb"])


def test_rvs2_redistribution_conserves_carries_and_targets_by_observed_at(bxf, news_nfl):
    for who, market, out_name in ((MONANGAI, "rush_att", "D'Andre Swift"), (BURDEN, "rec", "Rome Odunze"),
                                  (BURDEN, "rec_yds", "Rome Odunze")):
        before = _rv(bxf, news_nfl, who, market, "2026-11-02T19:29:59Z")
        after = _rv(bxf, news_nfl, who, market)
        sb, sa = before["components"]["share"], after["components"]["share"]
        assert sb["basis"] == sa["basis"] == "rotation_state_known" and sb["teammates_out"] == []
        assert out_name in [o["name"] for o in sa["teammates_out"]]
        assert all(o["observed_at"] == "2026-11-02T19:30:00Z" for o in sa["teammates_out"])
        rd = sa["redistribution"]
        assert sum(rd["remaining_after"].values()) + rd["unassigned"] == pytest.approx(rd["budget"])   # conserved
        assert rd["vacated"] > 0 and sa["after"] > sa["before"] and after["model_mean"] > before["model_mean"]
        tv_b, tv_a = before["components"]["team_volume"], after["components"]["team_volume"]
        assert tv_a["plays"] == pytest.approx(tv_b["plays"]) and tv_a["targets"] == pytest.approx(tv_b["targets"])
    assert _rv(bxf, news_nfl, SWIFT, "rush_att")["reason"] == "target_ruled_out"
    assert _rv(bxf, news_nfl, ODUNZE, "rec")["reason"] == "target_ruled_out"
    late = _rv(bxf, news_nfl, MONANGAI, "rush_att", ATF2)                # Swift listed Active at 20:30
    assert late["components"]["share"]["teammates_out"] == []


def test_yards_same_frozen_carries_on_packaged_nfl_history(hist, bxf):
    from contextlib import closing
    from sports.model import rush_efficiency
    with closing(_ro(hist)) as src:
        boxes = rvs2.Boxes(src, "2025-09-01T00:00:00Z")
        rush_efficiency.attach(boxes, src, "2025-09-01T00:00:00Z")
    pid = bxf[1][SWIFT]
    event = {"team": "CHI", "opp": "SEA", "home": 0, "player_id": pid, "start_utc": STARTF}
    carry = _rv(bxf, None, SWIFT, "rush_att")
    yards = rush_efficiency.with_yards(boxes, event, ATF, carry)
    assert yards["ok"], yards.get("reason")
    assert yards["components"]["carry_mean"] == carry["mean"]
    assert yards["components"]["attempts"] >= 8
    assert yards["point_only"] and "pmf" not in yards


def test_rvs2_unknown_report_and_coverage_reasons(bxf, tmp_path):
    none = _rv(bxf, None, BURDEN, "rec")
    assert none["ok"] and "availability_unknown" in none["flags"]
    sh = none["components"]["share"]
    assert sh["basis"] == "own_appearances_unconditional" and sh["before"] == sh["after"] and sh["redistribution"] is None
    stale = _news(tmp_path / "stale.db", "nfl", [(ODUNZE, "injury", "league:nfl", "", "2026-11-01T12:00:00Z", _out_f())])
    s = _rv(bxf, stale, BURDEN, "rec")
    assert "availability_unknown" in s["flags"] and s["model_mean"] == pytest.approx(none["model_mean"])
    assert _rv(bxf, None, BURDEN, "rush_att")["reason"] == "not_a_rusher"
    assert _rv(bxf, None, WILLIAMS, "rec")["reason"] == "not_a_receiver"
    assert _rv(bxf, None, BURDEN, "pass_yds")["reason"] == "not_a_quarterback"
    assert "rush_yds" not in rvs2.MARKETS and "rush_yds" in rvs2.NOT_COVERED
    bx, gsis = bxf
    r = rvs2.forecast(bx, RP, {"team": "CHI", "opp": "SEA", "home": 0, "player_id": "nobody", "start_utc": STARTF},
                      ATF, "rec")
    assert r["reason"] == "player_history_short"
    for m in ("rec", "rec_yds"):
        f = _rv(bxf, None, BURDEN, m)
        assert abs(f["pmf"].sum() - 1) < 1e-9 and len(f["pmf"]) == len(rvs2.dists.grid(m)[1])
        assert f["components"]["efficiency"]["expected_targets"] == pytest.approx(
            f["components"]["team_volume"]["targets"] * f["components"]["share"]["after"])


def test_rvs2_quarterback_needs_a_confirmed_starter(bxf, tmp_path):
    bx, gsis = bxf
    last = bx.prior("CHI", fwdrec._ts(STARTF), fwdrec._ts(ATF), 1, rvs2.WIN_DAYS)[0]
    qbs = sorted((p for p in bx.players[(last["game_id"], "CHI")] if p["pass_att"] >= 1), key=lambda p: -p["pass_att"])
    prim = qbs[0]
    others = sorted({p["player_id"]: p for g in bx.team["CHI"] for p in bx.players.get((g["game_id"], "CHI"), ())
                     if p["pos"] == "QB" and p["player_id"] != prim["player_id"] and p["pass_att"] > 0
                     and g["ts"] < fwdrec._ts(STARTF)}.values(), key=lambda p: p["player_id"])
    row = {"team": "CHI", "opp": "SEA", "home": 0, "start_utc": STARTF}
    inc = rvs2.forecast(bx, RP, dict(row, player_id=prim["player_id"]), ATF, "pass_yds")
    assert inc["ok"] and inc["components"]["qb_role"]["basis"] == "incumbent_primary_passer"
    assert "availability_unknown" in inc["flags"] and "qb_change" not in inc["flags"]
    e = inc["components"]["efficiency"]
    assert inc["model_mean"] == pytest.approx(e["team_pass_att"] * e["yards_per_attempt"] * RP["level"]["pass_yds"])
    assert rvs2.forecast(bx, RP, dict(row, player_id=prim["player_id"]), ATF, "rush_att")["ok"]
    if not others:
        pytest.skip("no second quarterback in the fixture")
    backup = others[0]
    no = rvs2.forecast(bx, RP, dict(row, player_id=backup["player_id"]), ATF, "pass_yds")
    assert not no["ok"] and no["reason"] == "qb_starter_unconfirmed"      # nothing says he starts: never assumed
    news = _news(tmp_path / "qb.db", "nfl", [(prim["espn_id"], "injury", "league:nfl", "", "2026-11-02T19:30:00Z",
                                              _out_f())])
    ncon = sqlite3.connect(news)
    fn = lambda ids: fwdrec.read_availability(ncon, "nfl", ATF, EVF, STARTF, ids)     # noqa: E731
    chg = rvs2.forecast(bx, RP, dict(row, player_id=backup["player_id"]), ATF, "pass_yds", None, fn)
    gone = rvs2.forecast(bx, RP, dict(row, player_id=prim["player_id"]), ATF, "pass_yds", None, fn)
    ncon.close()
    assert chg["ok"] and "qb_change" in chg["flags"] and chg["components"]["qb_role"]["basis"] == "qb_change"
    assert chg["components"]["qb_role"]["previous_starter"]["observed_at"] == "2026-11-02T19:30:00Z"
    assert chg["components"]["efficiency"]["pseudo_attempts"] == rvs2.K_YPA_CHANGE
    assert chg["components"]["efficiency"]["team_pass_att"] == pytest.approx(
        chg["components"]["team_volume"]["pass_att"] * RP["qb_change_att"])
    assert gone["reason"] == "target_ruled_out"


def test_share_allocation_conserves_for_both_quantities():
    rot = {"a": 0.5, "b": 0.3, "c": 0.15}
    for kind in ("carry", "target"):
        sp = RP["share"][kind]
        for out in ({"a"}, {"b", "c"}, set()):
            for wo in ((0, None), (3, 0.6)):
                tgt = next(k for k in rot if k not in out)
                al = rvs2.allocate(rot, 0.9, tgt, out, sp, wo)
                assert sum(al["after"].values()) + al["unassigned"] == pytest.approx(al["budget"])
                assert all(v <= sp["cap"] + 1e-12 for v in al["after"].values())


# ============================================================================================== forward job worlds
def _put_base(scon, league, teams, ev, start, k, home, away):
    for abbr, tid in teams:
        store.put(scon, Team(team_id=identity.team_id(league, tid), league=league, abbr=abbr, name=abbr, observed_at=k,
                             known_at=k))
    store.put(scon, Event(event_id=ev, league=league, season=2026, season_type="regular",
                          home_team_id=identity.team_id(league, home), away_team_id=identity.team_id(league, away),
                          start_utc=start, start_source="espn", status="scheduled", observed_at=k, known_at=k))


def _put_offers(scon, league, ev, start, k, offers, tid, seen, team):
    done = set()
    for i, (eid, name, stat, line, platform) in enumerate(offers):
        pid = identity.player_id(league, eid)
        if pid not in done:
            done.add(pid)
            store.put(scon, Player(player_id=pid, league=league, name=name, observed_at=k, known_at=k))
            store.put(scon, Membership(player_id=pid, team_id=identity.team_id(league, tid),
                                       valid_from="2025-09-01T00:00:00Z", observed_at=k, known_at=k))
        store.put(scon, OfferSnapshot(
            platform=platform, offer_id=f"{platform}:{i}", market_id=None, league=league, event_id=ev, event_ref="x",
            player_id=pid, player_name=name, player_key=name.lower(), team=team, stat=stat, source_stat=stat,
            scope="full_game", line=line, sides=SIDES, variant="standard", promotional=False, availability="open",
            rule_version="test", listed_start_utc=start, listed_time_kind="start", source_updated_at=None,
            observed_at=seen, source_time_unknown=True, known_at=seen))


LEAGUES = {
    "nba": dict(mod=nmr1, markets=["points", "assists", "rebounds"], runs=(ATN, ATN2), ev=EVN, start=STARTN, k=KN,
                teams=(("SA", "24"), ("SAC", "23")), home="23", away="24", tid="24", team="SA", offers=NBA_OFFERS,
                seen="2026-03-17T18:00:00Z", board_now="2026-03-17T21:00:00Z",
                clock=("2026-03-17T20:00:07Z", "2026-03-17T20:45:07Z")),
    "nfl": dict(mod=rvs2, markets=["rush_att", "rec", "rec_yds", "pass_yds"], runs=(ATF, ATF2), ev=EVF, start=STARTF,
                k=KF, teams=(("CHI", "3"), ("SEA", "26")), home="26", away="3", tid="3", team="CHI", offers=NFL_OFFERS,
                seen="2026-11-02T18:00:00Z", board_now="2026-11-02T21:00:00Z",
                clock=("2026-11-02T20:00:07Z", "2026-11-02T20:45:07Z")),
}


def _world(tmp, mp, hist, news, league, name, flag, *, boom=None, board=True, real_reg=False, rvs1_on=False, env=()):
    from sports import snapshots
    L = LEAGUES[league]
    mod = L["mod"]
    d = tmp / f"{league}_{name}"
    d.mkdir()
    logs, now = [], {"t": None}
    art = forward.load_artifact(league)
    sub = dict(art, markets={m: art["markets"][m] for m in L["markets"]})
    with mp.context() as m:
        m.setattr(config, "DATA_DIR", d)
        m.setattr(forward, "load_artifact", lambda sport: sub)
        m.setitem(forward.SPORT_MARKETS, league, list(L["markets"]))
        for k in ("SPORTS_SHADOW", "SPORTS_SHADOW_NRM1", "SPORTS_SHADOW_RO1", "SPORTS_SHADOW_SN1"):
            m.setenv(k, "0")
        m.setenv("SPORTS_SHADOW_RVS1", "1" if rvs1_on else "0")
        m.setenv(mod.Recorder.ENV, flag)
        for k, v in env:
            m.setenv(k, v)
        m.setenv("SPORTS_NEWS_DB", str(news))
        m.setattr(snapshots, "now_utc", lambda: L["board_now"])
        m.setattr(fwdrec, "_now", lambda: now["t"])
        m.setattr(rvs1, "_now", lambda: now["t"])
        if not real_reg:                                  # the fixture game is before Dec 14: a test registration time
            m.setattr(mod.Recorder, "PROTOCOLS", {"*": {"id": mod.PROTOCOL_ID, "hash": mod.PROTOCOL,
                                                        "registration": TEST_REG}})
        if boom:
            m.setattr(*boom)
        hcon = datasets.connect(hist)
        res, secs = [], []
        with store.opened(d / "canonical.db") as scon:
            _put_base(scon, league, L["teams"], L["ev"], L["start"], L["k"], L["home"], L["away"])
            _put_offers(scon, league, L["ev"], L["start"], L["k"], L["offers"], L["tid"], L["seen"], L["team"])
            for at, clock in zip(L["runs"], L["clock"]):
                now["t"] = clock
                t = time.time()
                res.append(forward.forecast_league(scon, hcon, league, at, log=logs.append))
                secs.append(time.time() - t)
            fcs = [tuple(r) for r in scon.execute("SELECT record_id, revision, content_hash, payload, known_at FROM "
                                                  "records WHERE kind = 'forecast' ORDER BY record_id")]
            summary = snapshots.build(scon, league, now=L["board_now"]) if board else None
        hcon.close()
    icon = sqlite3.connect(d / "model" / "forecasts.db")
    inputs = [tuple(r)[:-1] for r in icon.execute("SELECT * FROM inputs ORDER BY forecast_id")]
    icon.close()
    files = {}
    if board:
        files = {str(f.relative_to(d / "snapshots")).replace("\\", "/"): f.read_bytes()
                 for f in sorted((d / "snapshots").rglob("*")) if f.is_file()}
        man = json.loads(files.pop(f"{league}/manifest.json"))
        for k in ("build_s", "build_rss_mb", "build_stage_s"):
            man.pop(k, None)
        files["manifest (timing removed)"] = json.dumps(man, sort_keys=True).encode("utf-8")
        summary = {k: v for k, v in summary.items() if k not in ("build_s", "stage_s", "mem", "rss_mb", "peak_rss_mb")}
    return {"res": res, "fcs": fcs, "inputs": inputs, "files": files, "summary": summary, "logs": logs, "secs": secs,
            "shadow": d / "model" / "shadow.db", "dir": d, "key": "shadow_" + mod.Recorder.PREFIX}


@pytest.fixture(scope="module")
def worlds(tmp_path_factory, hist, news_nba, news_nfl):
    mp = pytest.MonkeyPatch()
    tmp = tmp_path_factory.mktemp("fwd1214_worlds")
    try:
        out = {}
        for lg, news, mod in (("nba", news_nba, nmr1), ("nfl", news_nfl, rvs2)):
            out[lg] = {"off": _world(tmp, mp, hist, news, lg, "off", "0"),
                       "on": _world(tmp, mp, hist, news, lg, "on", "1"),
                       "boom": _world(tmp, mp, hist, news, lg, "boom", "1",
                                      boom=(mod.Recorder, "_candidate", lambda *a, **k: 1 / 0)),
                       "boom2": _world(tmp, mp, hist, news, lg, "boom2", "1", boom=(mod, "Boxes", lambda *a, **k: 1 / 0)),
                       "real": _world(tmp, mp, hist, news, lg, "real", "1", real_reg=True, board=False)}
        out["nfl"]["r1"] = _world(tmp, mp, hist, news_nfl, "nfl", "r1", "0", rvs1_on=True, board=False)
        out["nfl"]["r1r2"] = _world(tmp, mp, hist, news_nfl, "nfl", "r1r2", "1", rvs1_on=True, board=False)
        yield out
    finally:
        mp.undo()


def _rows(db, p):
    con = sqlite3.connect(db)
    rows = [(json.loads(a), json.loads(b)) for a, b in con.execute(
        f"SELECT r.row_json, d.detail_json FROM {p}_rows r JOIN {p}_detail d ON d.detail_sha = r.detail_sha "
        "ORDER BY r.issued, r.batch_id, r.seq")]
    seals = con.execute(f"SELECT batch_id, digest, n, stat, protocol, registered FROM {p}_seals ORDER BY sealed, "
                        "batch_id").fetchall()
    con.close()
    return rows, seals


@pytest.mark.parametrize("lg", ["nba", "nfl"])
def test_flag_off_and_any_error_leave_sm1_forecasts_and_board_byte_identical(worlds, lg):
    w = worlds[lg]
    off, on, key = w["off"], w["on"], w["on"]["key"]
    n = len(LEAGUES[lg]["offers"])
    assert off["res"][0]["written"].get("sm-1") == n and key not in off["res"][0]
    assert not off["shadow"].exists() or not sqlite3.connect(off["shadow"]).execute(
        "SELECT 1 FROM sqlite_master WHERE name LIKE 'nmr1%' OR name LIKE 'rvs2%' OR name LIKE 'fwd_%'").fetchone()
    assert any(b"fc-" in v for v in off["files"].values())
    s = on["res"][0][key]
    assert s["written"] + sum(s["abstained"].values()) == n and s["written"] >= 3 and s["errors"] == 0, s
    for name in ("boom", "boom2"):
        b = w[name]["res"][0][key]
        assert b["errors"] >= 1 and b["written"] == 0, b
    assert w["boom"]["res"][0][key]["abstained"] == {"error:ZeroDivisionError": n}   # recorded as abstentions
    assert w["boom2"]["res"][0][key]["error"].startswith("ZeroDivisionError")
    for x in (on, w["boom"], w["boom2"], w["real"]):
        assert x["fcs"] == off["fcs"] and x["inputs"] == off["inputs"]          # ids, revisions, payloads, times
        for a, b in zip(x["res"], off["res"]):
            for k in ("written", "unchanged", "skipped", "no_forecast", "why_none"):
                assert a[k] == b[k], k
    for x in (on, w["boom"], w["boom2"]):
        assert x["files"] == off["files"] and x["summary"] == off["summary"]    # every served board file


@pytest.mark.parametrize("lg", ["nba", "nfl"])
def test_a_row_issued_before_the_registration_is_refused(worlds, lg):
    real = worlds[lg]["real"]                             # the real constants: this fixture's clock is before Dec 14
    s = real["res"][0][real["key"]]
    assert s["pre_registration"] == len(LEAGUES[lg]["offers"]) and s["written"] == 0 and s["sealed_batches"] == 0
    assert not s["abstained"] and _rows(real["shadow"], LEAGUES[lg]["mod"].Recorder.PREFIX) == ([], [])
    con = sqlite3.connect(real["shadow"])
    assert con.execute("SELECT COUNT(*) FROM fwd_pending").fetchone()[0] == 0
    con.close()


def _checks(r, b, mod, issued, start, fc_ids):
    R._contract_checks(r, TEST_REG, datetime.fromisoformat("2026-11-02T20:59:00+00:00") if r["sport"] == "nfl"
                       else datetime.fromisoformat("2026-03-17T20:59:00+00:00"))
    assert r["protocol"] == mod.PROTOCOL and r["protocol_id"] == "opportunity-1214-v1" and r["registration"] == TEST_REG
    assert r["candidate_version"] == f"{mod.VERSION}:{mod.load()['sha']}" and r["version"].startswith("sm-1:")
    assert r["baseline_forecast_id"] in fc_ids and r["issued"] in issued and r["issued"] <= b["sealed"] < r["start"]
    assert r["start"] == r["lock"] == start and r["input_cutoff"] == r["known"] <= r["issued"]
    assert r["timing_unresolved"] is True and r["actual_start"] is None
    assert r["display_at"] is None and r["display_receipt"] is None and "candidate_over" not in r
    assert 0 < r["raw_baseline_over"] < 1 and 0 <= r["raw_baseline_push"] <= 1 and "raw_pc1_over" in r and "cal_mi_on" in r
    # the registration's eligible list: exact quote, side availability, source revision, input cutoff, version, lock
    assert r["quote"]["line"] == r["line"] and [s["side"] for s in r["quote"]["sides"]] == ["over", "under"]
    assert r["sides_offered"] == ["over", "under"] and r["variant"] == "standard" and r["promotional"] is False
    assert r["revision"] == "1" and r["offer_record_id"].startswith("offer:")
    assert "nonstandard_offer" not in r["flags"] and "one_sided_offer" not in r["flags"]
    assert r["environment"] == "non_production" and "non_production" in r["flags"]      # a test is never production
    assert r["first_observation"] is (r["issued"] == issued[0])        # the second run re-observes the offers
    if r["candidate"] is not None:
        assert 0 < r["raw_candidate_over"] < 1 and 0 <= r["raw_candidate_push"] <= 1


def test_nba_rows_contract_fields_seals_and_point_in_time_availability(worlds, monkeypatch):
    on = worlds["nba"]["on"]
    rows, seals = _rows(on["shadow"], "nmr1")
    ex = json.loads(json.dumps(fwdrec.export("nmr1", "2026-03-01T00:00:00Z", path=on["shadow"]), sort_keys=True,
                               allow_nan=False))
    fc_ids = {f[0] for f in on["fcs"]}
    assert [b["stat"] for b in ex["batches"]][:3] == ["points", "assists", "rebounds"] or len(ex["batches"]) >= 3
    for b in ex["batches"]:
        assert fwdrec.digest({"registered": b["registered"], "sealed": b["sealed"], "forecasts": b["forecasts"]}) == b["digest"]
        assert b["count"] == len(b["forecasts"]) and {r["stat"] for r in b["forecasts"]} == {b["stat"]}
        assert b["protocol"] == nmr1.PROTOCOL and b["registered"] == TEST_REG
        for r in b["forecasts"]:
            _checks(r, b, nmr1, LEAGUES["nba"]["clock"], STARTN, fc_ids)
    b = ex["batches"][0]
    b["forecasts"][0]["line"] += 1                                         # any edit breaks the digest
    assert fwdrec.digest({"registered": b["registered"], "sealed": b["sealed"], "forecasts": b["forecasts"]}) != b["digest"]
    first = {(r["player"].rsplit(":", 1)[-1], r["stat"]): (r, d) for r, d in rows if r["forecast_at"] == ATN}
    assert set(first) == {(o[0], o[2]) for o in NBA_OFFERS}                # every offer with an sm-1 forecast has a row
    vas = first[(VASSELL, "points")][0]
    assert vas["candidate"] is None and vas["missing"] == "target_ruled_out" and vas["baseline"] > 0
    r, d = first[(FOX, "points")]
    t = d["components"]["teammates"]
    assert [o["name"] for o in t["teammates_out"]] == ["Devin Vassell"] and t["teammates_out"][0]["observed_at"] == "2026-03-17T19:30:00Z"
    assert r["candidate"] == pytest.approx(float(np.dot(d["pmf"], np.arange(len(d["pmf"])))), abs=1e-6)
    assert "lineup_missing" in r["flags"] and d["components"]["rate"]["channel"] == "x_use"
    assert first[(FOX, "assists")][1]["components"]["rate"]["channel"] == "x_ast"
    assert first[(WEMBY, "rebounds")][1]["components"]["rate"]["channel"] == "x_fc"
    assert first[(FOX, "assists")][1]["components"]["minutes"] == d["components"]["minutes"]   # one minutes core
    # second run 20:45: Vassell listed Active at 20:30 -> every row whose content changed is stored again, others not
    second = {(r["player"].rsplit(":", 1)[-1], r["stat"]): (r, d) for r, d in rows if r["forecast_at"] == ATN2}
    assert (VASSELL, "points") in second and second[(VASSELL, "points")][0]["candidate"] is not None
    assert second[(FOX, "points")][1]["components"]["teammates"]["teammates_out"] == []
    assert second[(FOX, "points")][0]["candidate"] < r["candidate"]
    assert second[(FOX, "points")][0]["baseline_forecast_id"] == r["baseline_forecast_id"]   # same live sm-1 revision
    s2 = on["res"][1]["shadow_nmr1"]
    assert s2["written"] == len(second) and s2["unchanged"] == len(NBA_OFFERS) - len(second)
    # for-review export: the registered protocol, only batches at / after the registration
    # with the REAL registration (Dec 14) these March rows are development rows: never in a review export
    assert fwdrec.export("nmr1", "2026-03-01T00:00:00Z", path=on["shadow"], for_review=True)["batches"] == []
    monkeypatch.setattr(nmr1.Recorder, "PROTOCOLS", {"*": {"id": nmr1.PROTOCOL_ID, "hash": nmr1.PROTOCOL,
                                                            "registration": TEST_REG}})
    assert len(fwdrec.export("nmr1", "2026-03-01T00:00:00Z", path=on["shadow"], for_review=True)["batches"]) == len(seals)
    assert fwdrec.export("nmr1", "2026-03-18T00:00:00Z", path=on["shadow"])["batches"] == []


def test_nfl_rows_contract_fields_and_coverage(worlds):
    on = worlds["nfl"]["on"]
    rows, seals = _rows(on["shadow"], "rvs2")
    ex = fwdrec.export("rvs2", "2026-11-01T00:00:00Z", path=on["shadow"])
    fc_ids = {f[0] for f in on["fcs"]}
    for b in ex["batches"]:
        assert fwdrec.digest({"registered": b["registered"], "sealed": b["sealed"], "forecasts": b["forecasts"]}) == b["digest"]
        for r in b["forecasts"]:
            _checks(r, b, rvs2, LEAGUES["nfl"]["clock"], STARTF, fc_ids)
    assert {s[3] for s in seals} == {"rush_att", "rec", "rec_yds", "pass_yds"}        # one seal per market and run
    first = {(r["player"].rsplit(":", 1)[-1], r["stat"]): (r, d) for r, d in rows if r["forecast_at"] == ATF}
    assert set(first) == {(o[0], o[2]) for o in NFL_OFFERS}
    assert first[(SWIFT, "rush_att")][0]["missing"] == "target_ruled_out"
    assert first[(BURDEN, "rush_att")][0]["missing"] == "not_a_rusher"
    assert first[(ODUNZE, "rec")][0]["missing"] == first[(ODUNZE, "rec_yds")][0]["missing"] == "target_ruled_out"
    mon, bur = first[(MONANGAI, "rush_att")], first[(BURDEN, "rec")]
    assert [o["name"] for o in mon[1]["components"]["share"]["teammates_out"]] == ["D'Andre Swift"]
    assert "Rome Odunze" in [o["name"] for o in bur[1]["components"]["share"]["teammates_out"]]
    assert mon[1]["components"]["team_volume"]["line_missing"] is False and mon[0]["known"] <= mon[0]["issued"]
    qb = first[(WILLIAMS, "pass_yds")][0]
    assert (qb["candidate"] is not None) or qb["missing"] in ("qb_starter_unconfirmed", "target_ruled_out")
    assert on["res"][1]["shadow_rvs2"]["unchanged"] >= 2


def test_rvs1_rows_and_seals_are_unchanged_by_rvs2(worlds):
    a, b = worlds["nfl"]["r1"], worlds["nfl"]["r1r2"]

    def dump(db):
        con = sqlite3.connect(db)
        out = [con.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in ("rvs1_rows", "rvs1_seals", "rvs1_last")]
        con.close()
        return out
    da, db_ = dump(a["shadow"]), dump(b["shadow"])
    assert da == db_ and len(da[0]) >= 4                                   # byte-identical rows, seals and dedupe state
    assert all(r[20].startswith("rvs-1:8d9dbe8c8d8ae108") for r in da[0])  # candidate_version column
    assert a["res"][0]["shadow_rvs1"]["written"] == b["res"][0]["shadow_rvs1"]["written"] > 0
    assert "shadow_rvs2" not in a["res"][0] and b["res"][0]["shadow_rvs2"]["written"] > 0
    rows2, _ = _rows(b["shadow"], "rvs2")
    assert {r["candidate_version"] for r, _ in rows2} == {f"rvs-2:{rvs2.load()['sha']}"}       # cohorts never merged
    assert {r["protocol"] for r, _ in rows2} == {rvs2.PROTOCOL} != {rvs1.PROTOCOL}
    con = sqlite3.connect(b["shadow"])
    names = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    con.close()
    assert {"rvs1_rows", "rvs2_rows", "rvs2_detail", "fwd_pending"} <= names and not any(n.startswith("nrm1") for n in names)


@pytest.mark.parametrize("lg", ["nba", "nfl"])
def test_rows_are_append_only_and_the_seal_log_has_no_player_info(worlds, lg):
    on = worlds[lg]["on"]
    p = LEAGUES[lg]["mod"].Recorder.PREFIX
    con = sqlite3.connect(on["shadow"])
    for sql in (f"UPDATE {p}_rows SET candidate = 1", f"DELETE FROM {p}_rows", f"UPDATE {p}_seals SET digest = 'x'",
                f"DELETE FROM {p}_seals", f"UPDATE {p}_detail SET detail_json = '{{}}'", f"DELETE FROM {p}_detail"):
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            con.execute(sql)
    seals = con.execute(f"SELECT batch_id, digest, n FROM {p}_seals ORDER BY sealed, batch_id").fetchall()
    con.close()
    lines = [x for x in on["logs"] if isinstance(x, dict) and f"{p}_seal" in x]
    assert sorted((x[f"{p}_seal"], x["digest"], x["rows"]) for x in lines) == sorted(seals)
    for x in lines:
        assert set(x) == {f"{p}_seal", "digest", "rows", "sealed", "stat", "protocol"}
        text = json.dumps(x)
        for eid, name, *_ in LEAGUES[lg]["offers"]:
            assert eid not in text and name.split()[-1] not in text and "player" not in text


# ================================================================================ direct recorder harness (no sm-1)
class _Guard:
    """An offer whose line / sides / price may not be touched while a candidate is being computed."""
    active = False

    def __init__(self, i, pid, platform="prizepicks", line=20.5, event=EVN):
        self.platform, self.event_id, self.player_id, self.offer_id = platform, event, pid, f"{platform}:{i}"
        self._line, self.variant, self.promotional = line, "standard", False
        self.source_stat, self.source_updated_at = "Points", None

    @property
    def line(self):
        assert not _Guard.active, "the prop line was read inside the candidate"
        return self._line

    @property
    def sides(self):
        assert not _Guard.active, "the quote was read inside the candidate"
        return SIDES


def _harness(tmp_path, monkeypatch, hist, news, n, market="points", clock="2026-03-17T20:00:07Z", lines=None):
    base = SimpleNamespace(projection_mean=20.0, forecast_at=ATN, forecast_id="fc-x", artifact_version="sm-1:test",
                           p_over=0.5, p_under=0.45, p_push=0.05)
    monkeypatch.setattr(store, "get", lambda scon, rid: base)
    monkeypatch.setattr(store, "row_meta", lambda scon, rid: {"revision": 1, "observed_at": "2026-03-17T18:00:00Z"})
    monkeypatch.setenv("SPORTS_NEWS_DB", str(news))
    monkeypatch.setattr(fwdrec, "_now", lambda: clock)
    monkeypatch.setattr(nmr1.Recorder, "PROTOCOLS", {"*": {"id": nmr1.PROTOCOL_ID, "hash": nmr1.PROTOCOL,
                                                            "registration": TEST_REG}})
    hcon = _ro(hist)
    ids = [r[0] for r in hcon.execute("SELECT player_id FROM nba_pg WHERE game_id = ? AND team = 'SA'", (EVN,))]
    logs = []
    rec = nmr1.Recorder(None, hcon, ATN, path=tmp_path / "shadow.db", art=nmr1.load(), log=logs.append)
    items = []
    for i in range(n):
        pid = ids[i % len(ids)]
        o = _Guard(i, pid, "prizepicks" if i % 2 else "underdog", (lines or {}).get(i, 10.5 + (i // len(ids)) * 0.5))
        items.append((f"offer:{i}", o, {"game_id": EVN, "player_id": pid, "team": "SA", "opp": "SAC", "home": 0}, "sm1",
                      None))
    return rec, items, {EVN: SimpleNamespace(start_utc=STARTN)}, hcon, logs


def test_no_market_input_is_reachable_by_a_candidate(tmp_path, monkeypatch, hist, news_nba):
    import inspect
    rec, items, events, hcon, _ = _harness(tmp_path, monkeypatch, hist, news_nba, 12)
    real = nmr1.Recorder._candidate

    def guarded(self, market, urow, start, event_id):
        _Guard.active = True
        try:
            assert not any(isinstance(x, _Guard) for x in (market, urow, start, event_id))
            return real(self, market, urow, start, event_id)
        finally:
            _Guard.active = False
    monkeypatch.setattr(nmr1.Recorder, "_candidate", guarded)
    assert rec.market("points", items, events) == 12 and rec.c["errors"] == 0, rec.close()
    out = rec.close()
    hcon.close()
    assert out["written"] + sum(out["abstained"].values()) == 12 and not any(k.startswith("error") for k in out["abstained"])
    # the candidate functions take no offer, line or quote; the modules never import the market / calibration layers
    for fn in (nmr1.core, nmr1.stat_forecast, nmr1.forecast, nmr1.Recorder._candidate, rvs2.forecast,
               rvs2.Recorder._candidate):
        assert not {"o", "offer", "quote", "quotes", "prop_line", "base"} & set(inspect.signature(fn).parameters)
    for mod in (nmr1, rvs2):
        src = inspect.getsource(mod)
        for bad in ("from . import market", "import cal", "chance_cal", "o.line", "quotes", "p_over", "nba8"):
            assert bad not in src, (mod.__name__, bad)
    assert "line" not in inspect.signature(nmr1.forecast).parameters      # NBA: not even the game line
    # and the guard really trips: reading the line inside a candidate turns every row into a counted error
    rec2, items2, events2, hcon2, _ = _harness(tmp_path / "trip", monkeypatch, hist, news_nba, 2)

    def peeks(self, market, urow, start, event_id):
        _Guard.active = True
        try:
            return {"ok": False, "reason": str(items2[0][1].line), "components": {}, "flags": []}
        finally:
            _Guard.active = False
    monkeypatch.setattr(nmr1.Recorder, "_candidate", peeks)
    rec2.market("points", items2, events2)
    out2 = rec2.close()
    hcon2.close()
    assert out2["errors"] == 2 and out2["abstained"] == {"error:AssertionError": 2}


def test_nonstandard_and_one_sided_offers_are_flagged(tmp_path, monkeypatch, hist, news_nba):
    rec, items, events, hcon, _ = _harness(tmp_path, monkeypatch, hist, news_nba, 3)
    items[0][1].variant = "demon"
    items[1][1].promotional = True
    monkeypatch.setattr(_Guard, "sides", property(lambda self: (SideQuote("over", True), SideQuote("under", self.offer_id.endswith(":0") or self.offer_id.endswith(":1")))))
    assert rec.market("points", items, events) == 3
    rec.close()
    hcon.close()
    rows, _ = _rows(tmp_path / "shadow.db", "nmr1")
    f = {r["offer"].rsplit(":", 1)[-1]: r for r, _ in rows}
    assert "nonstandard_offer" in f["0"]["flags"] and "nonstandard_offer" in f["1"]["flags"]
    assert "one_sided_offer" in f["2"]["flags"] and f["2"]["sides_offered"] == ["over"]
    assert "one_sided_offer" not in f["0"]["flags"] and f["0"]["variant"] == "demon"


def test_caps_are_enforced_and_a_locked_file_never_raises(tmp_path, monkeypatch, hist, news_nba):
    monkeypatch.setattr(fwdrec, "MAX_ROWS_PER_RUN", 10)
    rec, items, events, hcon, _ = _harness(tmp_path, monkeypatch, hist, news_nba, 25)
    got = rec.market("points", items, events)
    assert got == 10 and rec.c["run_capped"] == 15                            # rows per market call
    monkeypatch.setenv("SPORTS_NMR1_MAX_ROWS", "12")
    assert rec.market("assists", items, events) == 0 and rec.c["cap_skipped"] == 10        # total rows
    monkeypatch.setenv("SPORTS_NMR1_MAX_ROWS", "100000")
    monkeypatch.setenv("SPORTS_NMR1_MAX_MB", "0")
    assert rec.market("assists", items, events) == 0 and rec.c["cap_skipped"] == 20        # total bytes
    monkeypatch.delenv("SPORTS_NMR1_MAX_MB")
    assert rec.market("assists", items, events) == 10
    assert rec.market("assists", items, events) == 0 and rec.c["unchanged"] == 10          # nothing stored twice
    out = rec.close()
    assert out["sealed_batches"] == 2 and out["errors"] == 0
    con = sqlite3.connect(tmp_path / "shadow.db")
    assert con.execute("SELECT COUNT(*) FROM nmr1_rows").fetchone()[0] == 20
    assert con.execute("SELECT COUNT(*) FROM fwd_pending").fetchone()[0] == 20
    assert con.execute("SELECT v FROM nmr1_meta WHERE k = 'bytes'").fetchone()[0] > 10000
    con.close()
    monkeypatch.setattr(fwdrec, "db", lambda *a, **k: 1 / 0)
    dead = nmr1.Recorder(None, hcon, ATN, path=tmp_path / "x.db", art=nmr1.load())
    assert dead.market("points", items, events) == 0 and dead.close()["errors"] == 1
    hcon.close()


def test_a_row_at_or_after_the_scheduled_start_is_not_written(tmp_path, monkeypatch, hist, news_nba):
    rec, items, events, hcon, _ = _harness(tmp_path, monkeypatch, hist, news_nba, 6, clock=STARTN)
    assert rec.market("points", items, events) == 0
    out = rec.close()
    hcon.close()
    assert out["not_pregame"] == 6 and out["written"] == 0 and out["sealed_batches"] == 0
    assert _rows(tmp_path / "shadow.db", "nmr1") == ([], [])


def test_added_time_and_memory_are_small_bounded_and_stamped(tmp_path, monkeypatch, hist, news_nba, worlds):
    n = 3000                                              # one market call at the per-call cap: ~4 NBA markets a run
    rec, items, events, hcon, _ = _harness(tmp_path, monkeypatch, hist, news_nba, n)
    tracemalloc.start()
    t = time.time()
    wrote = sum(rec.market(m, items, events) for m in ("points", "assists", "rebounds", "threes"))
    secs = time.time() - t
    peak = tracemalloc.get_traced_memory()[1] / 1e6
    tracemalloc.stop()
    out = rec.close()
    hcon.close()
    size = (tmp_path / "shadow.db").stat().st_size / 1e6
    print(f"\nnmr-1 direct: {wrote} rows (4 markets x {n} offers) in {secs:.2f} s, python peak {peak:.1f} MB, "
          f"shadow.db {size:.1f} MB, steps {out['steps_s']}")
    assert wrote == 4 * n and secs < 60 and peak < 150 and set(out["steps_s"]) == {"prepare_s", "forecast_s", "read_s",
                                                                                 "write_s"}
    con = sqlite3.connect(tmp_path / "shadow.db")
    details = con.execute("SELECT COUNT(*) FROM nmr1_detail").fetchone()[0]
    con.close()
    assert details <= 4 * 40                              # components + PMF once per player-stat, not per offer
    for lg in ("nba", "nfl"):
        on, off = worlds[lg]["on"], worlds[lg]["off"]
        s = [r[on["key"]] for r in on["res"]]
        print(f"{lg} forward fixture: recorder seconds {[x['seconds'] for x in s]} steps {[x['steps_s'] for x in s]} | "
              f"forecast_league on {[round(x, 2) for x in on['secs']]} off {[round(x, 2) for x in off['secs']]}")
        assert all(0 < x["seconds"] < 10 for x in s)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    fwd._stamp_run(["nba", "nfl"], "t", True, {"nba": 1.0}, {"nba_nmr1": 1.234, "nfl_rvs2": 0.5, "fwd_settle": 0.01})
    assert fwd.league_stamps()["_run"]["shadow_s"] == {"nba_nmr1": 1.23, "nfl_rvs2": 0.5, "fwd_settle": 0.01}


# ============================================================================================ kickoff / settlement
def _settle_world(worlds, tmp_path, lg, name):
    src = worlds[lg]["on"]["dir"]
    d = tmp_path / name
    shutil.copytree(src, d, ignore=shutil.ignore_patterns("snapshots"))
    return d


def _event(scon, L, league, status, at):
    return store.put(scon, Event(event_id=L["ev"], league=league, season=2026, season_type="regular",
                                 home_team_id=identity.team_id(league, L["home"]),
                                 away_team_id=identity.team_id(league, L["away"]), start_utc=L["start"],
                                 start_source="espn", status=status, observed_at=at, known_at=at))


def _stat(scon, league, ev, eid, stat, value, at, part="played"):
    store.put(scon, StatObservation(event_id=ev, league=league, participant_id=identity.player_id(league, eid),
                                    participant_type="player", scope="full_game", includes_overtime="yes", stat=stat,
                                    unit="count", value=value, participation=part, source="espn",
                                    source_ref=f"espn:summary:{eid}", final=True, observed_at=at, known_at=at))


def test_late_final_is_separate_and_only_available_at_observation(worlds, tmp_path, monkeypatch):
    from gradecore import stat_revisions as settled_stats
    from forecast_feedback import workload_evidence
    L = LEAGUES["nba"]
    d = _settle_world(worlds, tmp_path, "nba", "later")
    db = d / "model" / "shadow.db"
    before = _rows(db, "nmr1")
    observed = "2026-03-19T17:01:00Z"
    monkeypatch.setattr(fwdrec, "_now", lambda: observed)
    monkeypatch.setenv("SCOUT_TRIAL_RESULT_RECHECK", "1")
    with store.opened(d / "canonical.db") as scon:
        _event(scon, L, "nba", "scheduled", "2026-03-18T01:55:00Z")
        _event(scon, L, "nba", "in_progress", "2026-03-18T02:06:00Z")
        _event(scon, L, "nba", "final", "2026-03-18T04:40:00Z")
        _stat(scon, "nba", EVN, FOX, "pts", 27.0, "2026-03-18T04:45:00Z")
        init = fwdrec.settle(scon, now="2026-03-18T05:00:00Z", path=db)
        assert init["played"] > 0
        _stat(scon, "nba", EVN, FOX, "pts", 26.0, "2026-03-19T16:59:00Z")
        monkeypatch.setenv("SCOUT_TRIAL_RESULT_RECHECK", "0")
        assert "recheck" not in fwdrec.settle(scon, now=observed, path=db)
        monkeypatch.setenv("SCOUT_TRIAL_RESULT_RECHECK", "1")
        update = fwdrec.settle(scon, now=observed, path=db)
        assert update["recheck"]["corrections"] == 1, update
        assert fwdrec.settle(scon, now=observed, path=db)["recheck"]["corrections"] == 0
    assert _rows(db, "nmr1") == before
    with sqlite3.connect(db) as con:
        raw, at = con.execute("SELECT result_json,settled_at FROM fwd_results WHERE cohort='nmr1' AND stat='points'").fetchone()
        r = json.loads(raw)
        assert r["actual"] == 27.
        for resolve in (settled_stats.review(con, before=observed), settled_stats.review(con, through=0)):
            assert resolve(r, at) == (r, at)
        v, stamp = settled_stats.review(con, before="2026-03-20T00:00:00Z")(r, at)
        assert v["actual"] == 26. and v["first_settled_at"] == at and stamp == observed
        for field, other in (("sport","nfl"), ("event","other"), ("player","other"), ("stat","threes")):
            assert settled_stats.review(con)(dict(r, **{field:other}), at)[0]["actual"] == 27.
        page, _ = workload_evidence._native_rows(con, "nba", None, "production")
        assert any(i["result"] and i["result"]["actual"] == 26 and i["settled_at"] == observed for i in page)
        for sql in ("UPDATE fwd_stat_observations SET stat='x'", "DELETE FROM fwd_stat_observations"):
            with pytest.raises(sqlite3.DatabaseError, match="append-only"):
                con.execute(sql)
    con.close()
    results = fwdrec.export_results("nmr1", "2026-03-17T00:00:00Z", path=db)
    assert any(i.get("actual") == 26 and i["available"] == observed for i in results["results"])


def test_settlement_records_a_verified_bracket_result_and_refuses_an_unverified_kickoff(worlds, tmp_path):
    L = LEAGUES["nba"]
    d = _settle_world(worlds, tmp_path, "nba", "ok")
    db = d / "model" / "shadow.db"
    before = _rows(db, "nmr1")
    with store.opened(d / "canonical.db") as scon:
        early = fwdrec.settle(scon, now="2026-03-18T01:00:00Z", path=db)
        assert early["events"] == 0 and early["played"] == 0                   # the scheduled start has not passed
        # the same scheduled record sighted again 01:55Z (after both seals), then live 02:06Z, final 04:40Z
        assert _event(scon, L, "nba", "scheduled", "2026-03-18T01:55:00Z")["status"] in ("duplicate", "revision")
        _event(scon, L, "nba", "in_progress", "2026-03-18T02:06:00Z")
        mid = fwdrec.settle(scon, now="2026-03-18T03:00:00Z", path=db)
        assert mid["waiting"] == {"event_not_final": len(before[0])} and mid["played"] == 0
        _event(scon, L, "nba", "final", "2026-03-18T04:40:00Z")
        for eid, stat, v in ((FOX, "pts", 27.0), (FOX, "ast", 8.0), (WEMBY, "pts", 31.0), (WEMBY, "reb", 13.0)):
            _stat(scon, "nba", EVN, eid, stat, v, "2026-03-18T04:45:00Z")
        _stat(scon, "nba", EVN, VASSELL, "pts", 0.0, "2026-03-18T04:45:00Z", part="did_not_play")
        out = fwdrec.settle(scon, now="2026-03-18T05:00:00Z", path=db)
        again = fwdrec.settle(scon, now="2026-03-18T05:10:00Z", path=db)
    assert out["played"] > 0 and out["void"] > 0 and out["timing_unresolved"] == 0 and out["errors"] == 0, out
    assert out["waiting"] == {"stat_missing": sum(1 for r, _ in before[0] if r["player"].endswith(KORNET))}
    assert again["played"] == again["void"] == 0                               # nothing settled twice
    assert _rows(db, "nmr1") == before                                         # forecast rows never rewritten
    con = sqlite3.connect(db)
    res = [json.loads(r[0]) for r in con.execute("SELECT result_json FROM fwd_results WHERE cohort = 'nmr1'")]
    for sql in ("UPDATE fwd_results SET status = 'x'", "DELETE FROM fwd_results"):
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            con.execute(sql)
    con.close()
    fox = next(r for r in res if r["player"].endswith(FOX) and r["stat"] == "points")
    assert fox["status"] == "played" and fox["actual"] == 27.0 and fox["available"] == "2026-03-18T04:45:00Z"
    assert fox["result_sources"][0]["record_id"].startswith("stat:espn:") and fox["timing_unresolved"] is False
    a = fox["actual_start"]
    assert a["value"] is None and "never the schedule" in a["value_why"]       # no kickoff is inferred
    assert a["not_started_seen_at"] == "2026-03-18T01:55:00Z" > fox["sealed"] >= fox["issued"]
    assert a["first_live_observed_at"] == "2026-03-18T02:06:00Z" and a["not_started_source"]["record_id"].startswith("event:")
    assert a["first_live_source"]["status"] == "in_progress" and fox["scheduled_start_changed"] is False
    vas = [r for r in res if r["player"].endswith(VASSELL)]
    assert vas and all(r["status"] == "void" and r["void_reason"] == "did_not_play" and r["actual"] is None for r in vas)
    ex = fwdrec.export_results("nmr1", "2026-03-18T00:00:00Z", path=db)
    assert ex["timing_unresolved"] == 0 and len(ex["results"]) == len(res)
    for r in ex["results"]:                                                    # the contract's result shape
        assert set(r) == set(fwdrec.IDENTITY) | {"line", "status", "available"} | ({"actual"} if r["status"] == "played" else set())
        assert r["status"] in ("played", "void") and r["available"] >= STARTN
    # --- the same game with NO not-started sighting after the seal: the kickoff is not verified
    d2 = _settle_world(worlds, tmp_path, "nba", "unverified")
    db2 = d2 / "model" / "shadow.db"
    with store.opened(d2 / "canonical.db") as scon:
        _event(scon, L, "nba", "final", "2026-03-18T04:40:00Z")                # scheduled last seen Mar 1 (before the seal)
        _stat(scon, "nba", EVN, FOX, "pts", 27.0, "2026-03-18T04:45:00Z")
        out2 = fwdrec.settle(scon, now="2026-03-18T05:00:00Z", path=db2)
    assert out2["played"] > 0 and out2["timing_unresolved"] == out2["played"]
    con = sqlite3.connect(db2)
    r2 = [json.loads(r[0]) for r in con.execute("SELECT result_json FROM fwd_results")]
    con.close()
    assert all(r["timing_unresolved"] and r["timing_reason"] == "not_started_sighting_before_seal" and
               r["actual_start"]["value"] is None for r in r2)
    ex2 = fwdrec.export_results("nmr1", "2026-03-18T00:00:00Z", path=db2)
    assert ex2["results"] == [] and ex2["timing_unresolved"] == len(r2)        # refused by default
    inc = fwdrec.export_results("nmr1", "2026-03-18T00:00:00Z", path=db2, include_unresolved=True)
    assert len(inc["results"]) == len(r2) and all(r["timing_unresolved"] for r in inc["results"])


def test_settlement_is_bounded_covers_rvs1_rows_and_handles_a_cancelled_game(worlds, tmp_path, monkeypatch):
    L = LEAGUES["nfl"]
    src = worlds["nfl"]["r1r2"]["dir"]
    d = tmp_path / "nfl"
    shutil.copytree(src, d)
    db = d / "model" / "shadow.db"
    con = sqlite3.connect(db)
    rvs1_before = con.execute("SELECT * FROM rvs1_rows ORDER BY 1").fetchall()
    n1, n2 = len(rvs1_before), con.execute("SELECT COUNT(*) FROM rvs2_rows").fetchone()[0]
    con.close()
    with store.opened(d / "canonical.db") as scon:
        _event(scon, L, "nfl", "scheduled", "2026-11-03T01:10:00Z")
        _event(scon, L, "nfl", "final", "2026-11-03T04:30:00Z")
        _stat(scon, "nfl", EVF, MONANGAI, "rush_att", 14.0, "2026-11-03T04:35:00Z")
        _stat(scon, "nfl", EVF, BURDEN, "rec", 6.0, "2026-11-03T04:35:00Z")
        zero = fwdrec.settle(scon, now="2026-11-03T05:00:00Z", path=db, max_rows=0)
        assert zero["played"] == 0 and zero["queued"] == n1                    # rvs-1 rows queued by rowid cursor
        one = fwdrec.settle(scon, now="2026-11-03T05:00:00Z", path=db, max_rows=3)
        assert one["played"] + one["void"] + sum(one["waiting"].values()) <= 3 and one["queued"] == 0
        slow = fwdrec.settle(scon, now="2026-11-03T05:00:00Z", path=db, budget_s=-1)
        assert slow.get("budget_stopped") and slow["played"] == 0
        out = fwdrec.settle(scon, now="2026-11-03T05:00:00Z", path=db)
        monkeypatch.setenv("SPORTS_FWD_SETTLE", "0")
        assert fwdrec.settle(scon, now="2026-11-03T06:00:00Z", path=db)["enabled"] is False
        monkeypatch.delenv("SPORTS_FWD_SETTLE")
        gone = fwdrec.settle(scon, now="2026-11-20T00:00:00Z", path=db)        # never resolved: leaves the queue
    assert out["errors"] == 0 and gone["gave_up"] > 0
    con = sqlite3.connect(db)
    by = dict(con.execute("SELECT cohort, COUNT(*) FROM fwd_results GROUP BY 1").fetchall())
    assert con.execute("SELECT * FROM rvs1_rows ORDER BY 1").fetchall() == rvs1_before          # rvs-1 untouched
    assert con.execute("SELECT COUNT(*) FROM rvs2_rows").fetchone()[0] == n2
    assert con.execute("SELECT COUNT(*) FROM fwd_pending").fetchone()[0] == 0
    con.close()
    assert by.get("rvs1", 0) >= 1 and by.get("rvs2", 0) >= 2
    r1 = fwdrec.export_results("rvs1", "2026-11-03T00:00:00Z", path=db)["results"]
    assert r1 and all(r["stat"] == "rush_att" and r["actual"] == 14.0 for r in r1)
    # a cancelled game voids every queued row
    d3 = tmp_path / "cancel"
    shutil.copytree(src, d3)
    with store.opened(d3 / "canonical.db") as scon:
        _event(scon, L, "nfl", "cancelled", "2026-11-03T00:30:00Z")
        c = fwdrec.settle(scon, now="2026-11-03T05:00:00Z", path=d3 / "model" / "shadow.db")
    assert c["void"] == n1 + n2 and c["played"] == 0
    with pytest.raises(ValueError):
        fwdrec.export_results("nrm1", "2026-11-03T00:00:00Z")                 # the NFL nrm-1 shadow is not a cohort here


def test_environment_is_production_only_on_the_deployed_service(monkeypatch):
    monkeypatch.delenv("RENDER_SERVICE_ID", raising=False)
    assert fwdrec.environment() == "non_production"
    monkeypatch.setenv("RENDER_SERVICE_ID", "srv-x")
    assert fwdrec.environment() == "production"


def test_the_forward_job_runs_the_recorder_and_the_settlement_step_and_stamps_them(fworld, monkeypatch):  # noqa: F811
    from sports.tests.test_fwd import AT
    out = fwd.run(["nba"], forecast_at=AT, log=lambda *x: None)
    assert out["leagues"]["nba"]["written"]["sm-1"] == 1
    rec = out["leagues"]["nba"]["shadow_nmr1"]              # default ON; this fixture game is long past: nothing stored
    assert rec["written"] == 0 and rec["sealed_batches"] == 0 and "error" not in rec
    s = out["fwd_settle"]
    assert "error" not in s and s["kit"] == "fr-1" and s["enabled"] is True and s["errors"] == 0
    stamp = fwd.league_stamps()["_run"]
    assert "fwd_settle" in stamp["shadow_s"] and "nba_nmr1" in stamp["shadow_s"] and "fwd_settle" in stamp["steps_s"]
    monkeypatch.setenv("SPORTS_SHADOW_NMR1", "0")
    monkeypatch.setenv("SPORTS_FWD_SETTLE", "0")
    off = fwd.run(["nba"], forecast_at="2026-01-31T21:30:00Z", log=lambda *x: None)
    assert "shadow_nmr1" not in off["leagues"]["nba"] and off["fwd_settle"]["enabled"] is False
