from contextlib import closing
from types import SimpleNamespace
from datetime import date
import sqlite3
import pytest

from forecast_feedback import opportunity as op
from lol.center import role_pressure as rp

AT = "2026-12-17T10:00:00Z"
KICK = "2026-12-17T12:00:00Z"
END = "2026-12-17T16:00:00Z"


def fixture(stat="kills"):
    f = dict(sid="next", pid="p", tid="a", opp_tid="b", role="Top", market_key="mk",
             season=2026, stat=stat, scope="12", series_start=KICK, best_of=3, market_type="single",
             platform="prizepicks", odds_type="standard", line=7.5, sides=dict(higher={"offered": True},
             lower={"offered": True}), fit_sha="x", model_version="m", quote_event_id=1,
             quote_observed_at=AT, inputs=dict(league="regional", team_win=dict(elo=.5)),
             **{"lambda": 7.0})
    games = [dict(_day=date(2026, 12, d).toordinal(), match_key=f"m{d}", game_key=f"g{d}",
                  played_at=f"2026-12-{d:02}T12:00:00", team_id="a", player_id="p", league="regional",
                  team_kills=12+d, opp_kills=20-d, champion="ChampionA" if d < 10 else "ChampionB",
                  role="Top", kills=d, deaths=3, assists=5, win=d > 6)
             for d in range(1, 15)]
    return f, SimpleNamespace(by_player={"p": games}, by_team={"a": games, "b": [dict(g, team_id="b")
                                                                               for g in games]})


@pytest.mark.parametrize("stat", ["kills", "kills_assists", "deaths", "assists"])
def test_role_volume_and_opposing_rate(stat):
    f, h = fixture(stat)
    b = rp.prediction(f, h, AT, AT)
    assert b["candidate"] > 0 and b["evidence"]["champions"] == 2
    for g in h.by_team["b"]:
        g["team_kills" if stat == "deaths" else "opp_kills"] += 5
    assert rp.prediction(f, h, AT, AT)["candidate"] > b["candidate"]
    assert rp.prediction(dict(f, role="Mid"), h, AT, AT)["missing"] == "short_role_history"
    assert rp.prediction(dict(f, sides={"higher": {"offered": True}}), h, AT, AT) is None
    assert rp.prediction(dict(f, odds_type="demon"), h, AT, AT) is None
    for v in ("lpf-1", "lpf-2", "lpf-3"):
        assert rp.prediction(dict(f, model_version=v), h, AT, AT) is None


def test_no_draft_or_future_inference_and_scope_mixture():
    f, h = fixture("deaths")
    f["scope"] = "123"
    base = rp.prediction(f, h, AT, AT)
    assert base["evidence"]["games"] == 2.5
    q = h.by_player["p"]
    q.extend([dict(q[-1], game_key="extra", match_key="next", kills=80),
              dict(q[-1], game_key="future", _day=date(2026,12,18).toordinal())])
    assert rp.prediction(f, h, AT, AT) == base
    m = dict(found=True, source="polymarket", p=.92, market_id="1", retrieved_at=AT, liquidity=500)
    f["inputs"]["team_win"]["market"] = m
    assert rp.prediction(f, h, AT, AT)["evidence"]["games"] < 2.5
    m["retrieved_at"] = "2026-12-17T04:00:00Z"
    assert rp.prediction(f, h, AT, AT)["candidate"] == base["candidate"]


def test_native_ingest_and_revisions(tmp_path):
    f, h = fixture()
    with closing(sqlite3.connect(tmp_path/"lol.db")) as db:
        db.executescript("""
         CREATE TABLE market_state(platform,market_key,last_event_id,open,last_seen);
         CREATE TABLE lol_settlements(id INTEGER PRIMARY KEY,unit_key,sid,pid,stat,scope,status,actual,settled_at);
        """)
        db.execute("INSERT INTO market_state VALUES('prizepicks','mk',1,1,?)", (AT,))
        assert rp.observe(db,h,[(AT,f)],clock=lambda:op.ts(AT)+1)["forecast"] == 1
        for i, (status, actual) in enumerate([("graded",8),("rule_unverified",7),("graded",7),("void",None)]):
            db.execute("""INSERT INTO lol_settlements VALUES(?,'prizepicks|mk|7.5','next','p','kills',
                'maps_1_2',?,?,?)""", (i+1, status, actual, op.iso(op.ts(END)+i)))
        read = rp.observe(db,h,[],clock=lambda:op.ts(END)+5)
        assert read.get("settled") == 1 and read.get("corrected") == 3
        assert rp.observe(db,h,[],clock=lambda:op.ts(END)+9) == {}
        with closing(op.reader(tmp_path)) as src:
            assert [r[0] for r in src.execute("SELECT status FROM results ORDER BY id")] == [
                "played","pending","played","void"]

@pytest.mark.parametrize("stat", ["kills", "assists", "kills_assists", "deaths"])
def test_lol_private_probabilities_use_same_player_and_bo3(stat):
    f, h = fixture(stat)
    f.update(scope="123", line=8, p_over=.6, p_under=.2, p_push=.2)
    from forecast_feedback import tail_probability as tail
    row = rp.prediction(f, h, AT, AT)
    assert row["raw_baseline_over"] == pytest.approx(.75)
    assert row["raw_baseline_push"] == .2 and 0 < row["raw_candidate_push"] < 1
    assert row["evidence"]["games"] == 2.5 and row["tail_method"] == "role_map_mixture"
    params = {}
    rp.candidate(f,h,AT,distribution=params)
    p,u,tie = tail.league(**params,target=row["candidate"],line=8)
    assert row["raw_candidate_over"] == pytest.approx(p/(p+u))
    assert row["raw_candidate_push"] == pytest.approx(tie)
