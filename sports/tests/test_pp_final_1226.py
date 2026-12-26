"""PrizePicks expansion source contracts on recorded final boxes and explicit ledgers."""
import copy
from datetime import datetime
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from offer_contracts import pp_final as pp
from sports import results_values as rv
from sports.new_sports import discover, final_values as values, history, member, member_research
from sports.new_sports import offers, period_model, splits, store
from sports.tests.test_verified_splits_1213 import _cfb, _role, _base


FIX = Path(__file__).parent / "fixtures" / "new_sports_1210"
AT = "2026-12-25T19:00:00+00:00"
ASOF = "2026-12-26T01:00:00+00:00"
START = "2026-12-27T02:00:00+00:00"
NOW = datetime.fromisoformat(ASOF)
SAMPLES = [("cbb",pp.HOOPS,19,11), ("wnba",pp.HOOPS,20,4), ("mlb",pp.BAT,18,3), ("mlb",pp.ARM,11,0)]


def boxes(sport):
    payload = json.loads((FIX / (sport + ".json")).read_text("utf8"))
    if sport == "mlb":
        return history.mlb_box(payload, "849844", "2026-10-02T00:00:00Z", AT, completed=True)
    return history.espn_box(payload, sport, AT)


def bound(sport, stat, game):
    source = pp.SOURCES[sport]
    role = game["context"].get("position") or "WR"
    name = game.get("name") or "Test Receiver"
    event = dict(sport=sport, source=source, id=f"{sport}:{source}:9001", observed_at=ASOF,
                 status="scheduled", start=START, teams=[dict(id="1", aliases=["AAA"]),dict(id="2", aliases=["BBB"])])
    person = dict(id=game["player_id"], sport=sport, name=name, role=role, team_id="1", observed_at=ASOF)
    o = dict(sport=sport,platform=pp.PP,stat=stat,label=pp.TITLES[sport,stat],scope="full_game",player=name,
             event_id=f"{sport}:prizepicks:901",player_id=f"{sport}:prizepicks:{game['player_id'].split(':')[-1]}",offer_id="test-"+stat,
             role=role,team="AAA",opponent="BBB",teams=["AAA","BBB"],match="AAA @ BBB",start=START,
             revision="f"*64,sides={"over":{"multiplier":None},"under":{"multiplier":None}},
             observed_at=ASOF,line=.5,variant="standard")
    return member._bare_row(sport,member.row_id(sport,pp.PP,o["offer_id"]),o,NOW),event,person


@pytest.mark.parametrize("sport,stat,played,voided", SAMPLES)
def test_recorded_finals_history_equals_settlement(tmp_path, monkeypatch, sport, stat, played, voided):
    rows = boxes(sport)
    store.append(tmp_path / sport / "history.db", rows)
    label = pp.TITLES[sport,stat]
    assert offers.period(sport,label,"Full") == (stat,"full_game")
    assert offers.period(sport,label,"1H") == (None,None)
    assert member.coverage(sport,stat,"full_game") == "stat_not_graded"
    items = [[pp.PP,r["event_id"],r["player_id"],stat,"full_game",r["start"]] for r in rows]
    answers = rv.answers(sport,items,root=tmp_path,now=NOW.timestamp())
    assert sum(a["status"]=="final" for a in answers) == played
    assert sum(a["status"]=="void" for a in answers) == voided
    for r,a in zip(rows,answers):
        if a["status"]=="final":
            v = values.value(r,stat)
            assert v["value"] == a["value"] == pp.score(stat,v["parts"]) and a["at"] == AT
        assert "parts" not in a
    best = max((i for i,a in enumerate(answers) if a.get("status")=="final"),key=lambda i:answers[i]["value"])
    r, item = rows[best], items[best]
    row,event,person = bound(sport,stat,r)
    monkeypatch.setattr(discover,"load",lambda *args:([event],[person]))
    assert member_research.attach(tmp_path/sport,sport,[row],ASOF,50_000,3) == 1
    assert pp.checked(row) == [values.value(r,stat)["parts"]]
    assert row["research_log"]["games"][0][3] == answers[best]["value"]
    assert "point" not in row["research_log"] and "forecast" not in row
    for key,bad in (("platform","underdog"),("label","Fantasy Points"),("scope","q1"),("role","OTHER"),
                    ("event_id","different:prizepicks:1"),("player_id","wrong:espn:9"),("revision","z"*64)):
        assert pp.checked(dict(row,offer=dict(row["offer"],**{key:bad}))) is None
    other = copy.deepcopy(row)
    other["research_log"]["pp_final"][1][0][0] += 1
    assert pp.checked(other) is None
    bad = []
    for n,v in [(0,"underdog"), (1,"cfb:espn:123"), (2,"mlb:other:123"), (4,"first_half"), (5,START)]:
        changed=item[:]
        changed[n]=v
        bad.append(changed)
    assert rv.answers(sport,bad,root=tmp_path,now=NOW.timestamp()) == [rv.OPEN]*len(bad)
    original = rv.answers
    monkeypatch.setattr(rv,"answers",lambda s,items:original(s,items,root=tmp_path,now=NOW.timestamp()))
    status, doc=rv.values(SimpleNamespace(query={"sport":sport,"items":json.dumps([item])}))
    assert status == 200 and doc["values"] == [dict(answers[best],source=item)]


def test_basketball_needs_seconds_and_all_six_components():
    r = next(r for r in boxes("cbb") if r["stats"])
    assert values.value(r, pp.HOOPS)["parts"] == [10,6,3,0,0,6]
    assert values.value(r, pp.HOOPS)["value"] == 15.7
    for k in ("pts","reb","ast","stl","blk","tov","min"):
        s = r["stats"].copy()
        s.pop(k)
        assert values.value(dict(r,stats=s),pp.HOOPS) is None
    for k,v in (("min",0),("min",.01),("tov",1.5),("reb",11),("pts",17),("blk",True)):
        assert values.value(dict(r,stats=dict(r["stats"],**{k:v})),pp.HOOPS) is None


def test_mlb_unreconciled_bases_or_missing_components_never_score():
    r = next(r for r in boxes("mlb") if (values.value(r,pp.BAT) or {}).get("status")=="final")
    for k in ("hits","total_bases","doubles","triples","hit_by_pitch","plate_appearances"):
        s = r["stats"].copy()
        s.pop(k)
        assert values.value(dict(r,stats=s),pp.BAT) is None
    assert not values.value(dict(r,stats=dict(r["stats"],total_bases=999)),pp.BAT)
    assert not values.value(dict(r,context=dict(r["context"],batting_order=None)),pp.BAT)
    assert values.value(dict(r,context=dict(r["context"],batting_order="101")),pp.BAT)["status"]=="void"


def test_quality_start_requires_start_six_innings_and_at_most_three_earned_runs():
    row=next(r for r in boxes("mlb") if r["context"].get("pitcher_started"))
    def result(outs=18,runs=3,started=True,pitches=86):
        r=dict(row,stats=dict(row["stats"],pitcher_strikeouts=5, pitcher_outs=outs, earned_runs=runs, wins=1,
                             pitch_count=pitches),context=dict(row["context"],pitcher_started=started))
        return values.value(r,pp.ARM)
    assert result()["value"] == 34 and result()["parts"] == [1,1,3,5,18]
    assert result(17)["value"] == 29 and result(18,4)["value"] == 27
    assert result(started=False)["value"] == 30
    assert not result(started=None) and not result(pitches=0)


def test_passing_touchdown_is_never_a_quarterback_score_and_return_counts(tmp_path,monkeypatch):
    summary,page,boxes = _cfb()
    # Second TD in the same final is a punt return with no offensive snap.
    boxes.append(_base("cfb","6",dict(punt_returns=1,punt_return_td=1)))
    p = page["items"][5]
    p.update(scoringPlay=True,scoreValue=6,participants=[_role("scorer","6")],type={"text":"Punt Return Touchdown"})
    for q in page["items"][5:]:
        q.update(homeScore=14)
    summary["header"]["competitions"][0]["competitors"][0]["score"]="14"
    summary["scoringPlays"].append(dict(summary["scoringPlays"][0],id=p["id"],period=p["period"],homeScore=14))
    details = splits.football(summary,page,boxes,AT)
    assert [r["stats"][splits.ANYTIME] for r in details] == [0,1,1]
    assert "full_game:rush_rec_td" not in details[-1]["stats"]
    assert not period_model.supported("cfb",pp.ANY,"full_game")
    assert not splits.supported("cfb",dict(platform="underdog",scope="full_game",stat=pp.ANY))
    store.append(tmp_path/"cfb"/"history.db",boxes)
    store.append(tmp_path/"cfb"/"splits"/"history.db",details)
    asks=[[pp.PP,r["event_id"],r["player_id"],pp.ANY,"full_game",r["start"]] for r in boxes]
    values_now=rv.answers("cfb",asks,root=tmp_path,now=NOW.timestamp())
    assert [r["value"] for r in values_now] == [0,1,1] and all(r["at"]==AT for r in values_now)
    assert rv.answers("cfb",asks,root=tmp_path,now=datetime.fromisoformat(AT).timestamp()-1)==[rv.OPEN]*3
    row,event,person=bound("cfb",pp.ANY,boxes[1])
    monkeypatch.setattr(discover,"load",lambda *args:([event],[person]))
    assert member_research.attach(tmp_path/"cfb","cfb",[row],ASOF,50000,3) == 1
    assert pp.checked(row)==[] and row["research_log"]["games"][0][3]==1
    page["items"][5]["participants"]=[]
    assert splits.football(summary,page,boxes,AT)==[]


def test_old_split_or_wrong_play_cannot_settle_as_anytime():
    summary,page,boxes=_cfb()
    rows=splits.football(summary,page,boxes,AT)
    x=rows[1]
    assert splits.anytime_packet(x)
    x["context"].pop("pp_td_proof")
    assert not splits.anytime_packet(x)
    page["items"][3]["participants"][-1]=_role("scorer","4")
    assert not any(splits.ANYTIME in r["stats"] for r in splits.football(summary,page,boxes,AT))
