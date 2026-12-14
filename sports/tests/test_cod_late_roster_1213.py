"""Late proof supplies only old game logs, never a pre-game forecast."""
import json

import pytest

from sports.new_sports import cod_delayed, cod_pregame, facts, history, identity, member, period_model
from sports.tests.test_cod_pregame_1213 import fixture, prior, AT, LOCK, PRE, SEEN
from sports.tests.test_cod_paired_1213 import EARLY


def setup(folder, book="underdog", case="", *, scope="map2", stat="kills"):
    doc,(events,roster)=fixture()
    e=events[0]
    for p in [e,*roster]:
        p["observed_at"]=SEEN
    mid="100"
    facts.cod_fixture(folder,e,roster,SEEN)
    root=folder/"upcoming"
    root.mkdir()
    index=dict(ids=[mid],observed_at=SEEN)
    item=dict(event=e,players=roster,unplayed=dict(match=mid,unplayed_as_of=SEEN))
    if case=="removed":
        index["ids"]=[]
    if case=="pending":
        index["pending_teams"]=[mid]
    if case=="substitution":
        roster[0]["name"]="replaced"
    if case=="conflict":
        facts.append(folder,"cod","event",e["id"],dict(e,status="live"),AT)
    if case=="stale":
        index["observed_at"]=EARLY
    if case=="future":
        item["unplayed"]["unplayed_as_of"]=LOCK
    if case=="partial":
        item.pop("unplayed")
    if case=="conflicting_index":
        index["ids"]=[mid,mid]
    (root/"index.json").write_text(json.dumps(index))
    (root/"100.json").write_text(json.dumps(item))
    rows=[]
    for idx,r in enumerate(doc["rows"]):
        o=dict(r["offer"],scope=scope,stat=stat,offer_id=str(idx),platform=book,
               observed_at=SEEN,start=LOCK,revision=1,sides={"over":{},"under":{}})
        for k in ("event_id","player_id"):
            o[k]=o[k].replace(":prizepicks:",":"+book+":")
        rows.append(member._bare_row("cod",member.row_id("cod",book,str(idx)),o,identity.instant(AT)))
    return rows


def apply(folder,rows):
    def fetch(path,sport,pid,n,as_of):
        assert identity.instant(as_of)==identity.instant(EARLY)
        return prior(path,sport,pid,n,PRE)
    return cod_pregame.attach(folder,rows,AT,1000000,3,history=fetch)


@pytest.mark.parametrize("book",["prizepicks","underdog"])
@pytest.mark.parametrize("scope,stat,val",[("map1","kills",4),("maps1_2","kills",12),
                                          ("map2","kills",8),("map3","kd_ratio",6)])
def test_late_identity_has_no_model_path(tmp_path,book,scope,stat,val):
    rows=setup(tmp_path,book,scope=scope,stat=stat)
    assert apply(tmp_path,rows)==8
    for row in rows:
        log=row["research_log"]
        assert log["late_roster_at"]==SEEN and log["history_before"]==EARLY
        assert not ({"point","pregame_at"} & set(log))
        assert not ({"forecast","policy","map_mix","link","join"} & set(row))
        assert len(log["games"])==4 and {g[3] for g in log["games"]}=={val}
        assert "withheld" in member._validate_bare(row,{"line":12.5,"rev":1},"over",identity.instant(AT))["problems"]
        with pytest.raises(period_model.Skip):
            period_model.eligible("cod",row,AT,identity.instant(AT))


@pytest.mark.parametrize("case",["removed","pending","conflict","conflicting_index","stale","substitution",
                                 "future","partial","disabled","missing_offer","wrong_player"])
def test_late_history_rejects_stale_index_or_bad_witness(tmp_path,case,monkeypatch):
    rows=setup(tmp_path,case=case)
    if case=="disabled":
        monkeypatch.setenv("SPORTS_COD_DELAY_HISTORY","0")
    if case=="missing_offer":
        rows.pop()
    if case=="wrong_player":
        rows[-1]["offer"]["player"]="different"
    assert not apply(tmp_path,rows)


def test_complete_series_kd_only_with_score_already_known(tmp_path):
    rows=setup(tmp_path,scope="series",stat="kd_ratio")
    assert not apply(tmp_path,rows)
    scores={"cod:breakingpoint:"+str(500+j):dict(n=n,best_of=5,teams=[1,2],
            start=f"2026-12-{13-j:02}T12:00:00Z",checked=at)
            for j,(n,at) in enumerate([(5,PRE),(4,PRE),(5,SEEN),(5,PRE)],1)}
    (tmp_path/"series-scores.json").write_text(json.dumps(scores))
    assert apply(tmp_path,rows)==8
    for row in rows:
        games=row["research_log"]["games"]
        assert [r[0]for r in games]==["cod:breakingpoint:501","cod:breakingpoint:504"]
        assert [r[3]for r in games]==[6,6]


def test_no_ambiguous_start_or_live_game_receipt(monkeypatch):
    m=dict(id=100,status="upcoming",team_1_score=None,team_2_score=None,games=[])
    monkeypatch.setattr(history,"cod_page", lambda raw: {"initialMatchState":raw})
    assert cod_delayed.evidence(m,"100",SEEN)==dict(match="100",unplayed_as_of=SEEN)
    for change in (dict(status="live"),dict(games=[{}]),dict(games=None),dict(started_at=SEEN),
                   dict(team_2_score=1),dict(team_1_score=0),dict(id=200),dict(winner_id=2)):
        assert not cod_delayed.evidence({**m,**change},"100",SEEN)
    m.pop("games")
    assert not cod_delayed.evidence(m,"100",SEEN)
