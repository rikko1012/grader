"""During a delayed final use only matched earlier series for later-map research."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest
from sports.new_sports import cod_active, facts, identity
from sports.tests.test_cod_late_roster_1213 import setup, apply, EARLY, AT, SEEN, LOCK


def fixture(folder, scope="map4", case=""):
    rows=setup(folder, "prizepicks", scope=scope)
    for row in rows:
        row["offer"].update(revision="r1",label="MAP "+scope[-1]+" Kills")
    root=folder/"upcoming"
    if scope=="map7":
        data=json.loads((root/"100.json").read_text())
        e, ppl=data["event"],data["players"]
        e["context"]["best_of"]=7
        for p in [e,*ppl]:
            p["observed_at"]=AT
        facts.cod_fixture(folder,e,ppl,AT)
        (root/"100.json").write_text(json.dumps(data))
    m=dict(id=100,event_id=300,status="live",datetime=EARLY,team_1_id=1,team_2_id=2,
           team1=dict(id=1,event_id=300,name="team1"),team2=dict(id=2,event_id=300,name="team2"),
           score=999,stat="never used")
    q={"queryKey":[["sport","fetchLiveMatches"]],"state":{"data":[m]}}
    twin=deepcopy(q)
    page={"trpcState":{"json":{"queries":[q,twin]}}}
    if case=="disagree":
        m["team1"]["name"]="other"
    live=cod_active.current(page)
    obj=dict(ids=[],pending_teams=[],observed_at=AT,current=live)
    if case=="wrong_team":
        live["100"]["teams"][1][1]="team3"
    if case=="wrong_tournament":
        live["100"]["tournament"]="301"
    if case=="double":
        live["101"]=live["100"]
    if case=="pending":
        obj["pending_teams"]=["100"]
    if case=="future":
        obj["observed_at"]=LOCK
    if case=="stale":
        obj["observed_at"]=EARLY
    if case=="missing":
        rows.pop()
    if case=="conflict":
        rows[0]["offer"]["team"]="team3"
    if case=="sub":
        rows[0]["offer"]["player"]="different"
        rows[0]["offer"]["name"]="different"
    if case=="roster":
        file=root/"100.json"
        data=json.loads(file.read_text())
        data["players"][0]["name"]="other"
        file.write_text(json.dumps(data))
    assert "999" not in json.dumps(obj) and "never used" not in json.dumps(obj)
    (root/"index.json").write_text(json.dumps(obj))
    return rows


def lookup(row,mp):
    import workspace_newsports as ww
    rec=ww._bare_record(row,"cod")
    mp.setattr(ww,"time",SimpleNamespace(time=lambda:identity.instant(AT).timestamp()))
    k=("prizepicks",row["row_id"])
    mp.setitem(ww._SNAP,"cod",{"index":{k:{"rec":rec,"row":row}}})
    code,doc=ww.line_doc(None,"cod",*k)
    assert code==200 and doc["forecast"] is None and not rec["slip_ok"]
    assert rec["scout"]["p_side"] is None and rec["scout"]["projection"] is None
    return doc


@pytest.mark.parametrize("case",["disagree","wrong_team","wrong_tournament","double","pending",
                                  "future","stale","missing","conflict","sub","roster","off"])
def test_no_ambiguous_active_join(tmp_path,monkeypatch,case):
    if case=="off":
        monkeypatch.setenv("SPORTS_COD_ACTIVE_HISTORY","0")
    rows=fixture(tmp_path,case=case)
    assert apply(tmp_path,rows)==0
    assert all("prior_modes" not in r and "research_log" not in r for r in rows)


def test_series_after_start_research_only(tmp_path,monkeypatch):
    rows=fixture(tmp_path)
    assert apply(tmp_path,rows)==8
    for row in rows:
        log=row["research_log"]
        assert log["late_roster_at"]==SEEN and log["history_before"]==EARLY
        assert log["active_series"] and "point" not in log and "forecast" not in row
        assert len(log["games"])==4 and all(g[3]==16 for g in log["games"])
    doc=lookup(rows[0],monkeypatch)
    assert len(doc["history"]["series"])==4


def test_first_map7_never_pools_titles_or_uses_map_results_as_map7(tmp_path,monkeypatch):
    rows=fixture(tmp_path,scope="map7")
    assert apply(tmp_path,rows)==0
    for row in rows:
        assert "research_log" not in row and "forecast" not in row
        assert row["prior_modes"]["by_mode"]==[["hardpoint",10,12.0]]
    doc=lookup(rows[0],monkeypatch)
    assert not doc["history"]["series"] and doc["history"]["scope"]=="map7"
    assert "12.0 kills per map" in str(doc["context"])
    rows[0]["prior_modes"]=rows[1]["prior_modes"]
    assert "12.0 kills per map" not in str(lookup(rows[0],monkeypatch)["context"])
    rows[0]["prior_modes"]["period"]="map5"
    assert "12.0 kills per map" not in str(lookup(rows[0],monkeypatch)["context"])
