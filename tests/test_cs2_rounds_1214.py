import copy
import json
import sqlite3
from contextlib import closing
import pytest
from forecast_feedback import cs2_rounds as m

T = "2026-12-17T05:00:00Z"
LOCK = "2026-12-17T06:00:00Z"


def sample(stat="kills"):
    stats = {"de_mirage": dict(kpr=.93, maps_played=30, hs_pct=40),
             "de_nuke": dict(kpr=.7, maps_played=25, hs_pct=45)}
    gi = dict(prop=stat, line=27.5, scope="12", kpr=.75, hs_pct=45, sniping=100, p_team_market=.5,
              map_probs=[{"de_mirage": 1}, {"de_nuke": 1}], map_stats=stats,
              perf=dict(version="perf-cm2", hs_per_kill=.4, cm2_live=dict(
                  artifact_sha="a", tables_sha="b", inputs=dict(elo_own=1600, elo_opp=1600))))
    return dict(grader_inputs=gi, grade=dict(prop=stat, line=27.5, line_type="standard", lambda_final=29.4),
                player_block={"player": {"id": 7654}}, next_match=dict(bo=3, start=LOCK, hltv_match=123),
                book=dict(book="prizepicks", market_id="pp:6", start=LOCK, quote=dict(
                    feed_odds_type="standard", board_at=T, over_available=True, under_available=True)),
                odds=dict(provenance=dict(selected="thunderpick", retrieved_at=T)))


def p(r):
    return m.prediction(r, {"state": "GRADE"}, "model", T, "hltv:123")


def test_exact_round_expectations():
    q, rounds, overtime = m._map(.5)
    assert q == pytest.approx(.5)
    assert 21 < rounds < 24
    assert overtime == pytest.approx(2704156 / 2**24)
    assert m._map(0.) == (0., 13., 0.)
    assert m._map(1.) == (1., 13., 0.)
    for market in [.05, .25, .42]:
        assert m.round_expectation(market) == pytest.approx(m.round_expectation(1-market))
        assert m.round_expectation(market)[0] < rounds
    assert m.round_expectation(.1)[0] < m.round_expectation(.35)[0]


def test_actual_influence_and_no_own_quote_feedback():
    r = sample()
    original = copy.deepcopy(r)
    first = p(r)
    assert r == original and first["candidate"] > first["baseline"]
    r["grader_inputs"]["perf"]["version"] = "perf-cm3"                  # the same projection with cm-3's chance step
    assert p(r)["candidate"] == first["candidate"]
    r["grader_inputs"]["perf"]["version"] = "perf-cm2"
    r["grader_inputs"]["line"] = r["grade"]["line"] = 48.5
    assert p(r)["candidate"] == first["candidate"]
    r["grader_inputs"]["p_team_market"] = .96
    assert p(r)["candidate"] < first["candidate"]
    r["odds"]["provenance"]["retrieved_at"] = "2026-12-17T02:00:00Z"
    assert p(r)["candidate"] == pytest.approx(first["candidate"], abs=.0001)
    assert p(r)["evidence"]["market"] is None
    del r["grader_inputs"]["map_probs"]
    assert p(r)["missing"] == "no_matchup_inputs"
    r["book"]["quote"]["under_available"] = False
    assert p(r) is None


def test_headshots_do_not_mix_with_kills_or_propagate_model_changes():
    r = sample("hs")
    awp = p(r)
    assert awp["evidence"]["hs_role"] == "awp"
    r["grader_inputs"]["sniping"] = 0
    rifle = p(r)
    assert rifle["candidate"] != awp["candidate"] and rifle["baseline"] == awp["baseline"]
    r["grader_inputs"]["scope"] = "1"
    assert p(r) is None
    r = sample()
    r["next_match"]["bo"] = 5
    assert p(r) is None
    r["next_match"]["bo"] = 3
    r["book"]["quote"]["feed_odds_type"] = "demon"
    assert p(r) is None


def test_exact_native_hltv_resolution(tmp_path):
    locator = p(sample("hs"))["locator"]
    with closing(sqlite3.connect(tmp_path/"picks.db")) as db:
        db.execute("""CREATE TABLE picks(match_slug,book,market_id,player_id INTEGER,prop,line,scope,line_type,test,
         status,actual,result,settled_at,match_start,actual_maps)""")
        detail = dict(identity="canonical match", source="hltv", hltv_match=123,
                      maps_used=[1, 2], per_map=[[20,10],[24,16],[11,10]])
        db.execute("INSERT INTO picks VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (*locator[:6], "12", "standard", 2, "settled", 26, json.dumps(detail),
                    "2026-12-17T10:00:00Z", LOCK, '["de_nuke","de_mirage"]'))
        assert m._resolve(db, locator)[2] == 26
        for bad in ({"identity": "date window"}, {"hltv_match": 124}, {"maps_used": [1, 3]},
                    {"rule_pending": True}, {"per_map": [[20,10], [24,15]]}):
            db.execute("UPDATE picks SET result=?", (json.dumps({**detail, **bad}),))
            assert m._resolve(db, locator) is None
        schedule = dict(source="HLTV schedule time of match 123", rule_verified=True,
                        decision="grade", start_lo=LOCK, start_hi=LOCK)
        db.execute("UPDATE picks SET result=?", (json.dumps({"schedule": schedule}),))
        assert m._resolve(db, locator)[2] == 26
        for bad in ({"source": "other"}, {"decision": "pending"}, {"start_lo": T}, {"rule_verified": False}):
            db.execute("UPDATE picks SET result=?", (json.dumps({"schedule": {**schedule, **bad}}),))
            assert m._resolve(db, locator) is None
        db.execute("UPDATE picks SET result=?,actual_maps=?", (json.dumps({"schedule": schedule}), '["Nuke"]'))
        assert m._resolve(db, locator) is None

def test_private_cap_and_real_headshot_distribution(monkeypatch):
    r = sample()
    r["grade"].update(probs_raw=dict(over=.94, under=.06, push=0), dist=dict(kind="normal", sd=1))
    pristine = copy.deepcopy(r)
    row = p(r)
    assert r == pristine
    assert row["raw_baseline_over"] == .78
    assert row["uncapped_baseline_over"] == .94
    assert row["raw_candidate_over"] == .78
    assert row["uncapped_candidate_over"] > .9 and row["raw_candidate_push"] == 0
    hs = sample("hs")
    hs["grader_inputs"]["line"] = 12
    hs["grade"].update(line=12, lambda_final=12.4, probs_raw=dict(over=.45, under=.45, push=.1),
                       dist=dict(kind="hs_bb", scope="12", lam_kills=31, c=1.1))
    row = p(hs)
    assert row["raw_baseline_over"] == .5
    assert 0 < row["raw_candidate_push"] < 1 and 0 < row["raw_candidate_over"] < 1
    assert "uncapped_candidate_over" not in row
    monkeypatch.setenv("SCOUT_OPPORTUNITY_PROBABILITIES", "0")
    assert "tail_method" not in p(hs) and p(hs)["candidate"] == row["candidate"]
