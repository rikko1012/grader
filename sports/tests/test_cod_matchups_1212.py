from sports.new_sports import identity, settle, cod_maps

NOW = "2026-12-12T23:10:00Z"
START = "2026-12-12T23:30:00Z"


def fixture():
    e = dict(sport="cod", source="breakingpoint", id="cod:breakingpoint:42", start=START,
             observed_at=NOW, status="scheduled", context=dict(title_id=15, best_of=5),
             teams=[dict(id=1, aliases=["M80"]), dict(id=2, aliases=["M8"])])
    ps = [dict(sport="cod", team_id=i//4+1, name="Player"+str(i), event_id=e["id"],
               id="cod:breakingpoint:"+str(i), observed_at=NOW) for i in range(8)]
    o = dict(sport="cod", platform="prizepicks", player="Player0", team="M80", opponent="M8",
             teams=["M80","M8"], start="2026-12-13T00:00:00Z", event_id="cod:prizepicks:12",
             player_id="cod:prizepicks:34")
    return o,e,ps


def test_delay_requires_full_fresh_rosters_and_locks_early():
    o,e,ps = fixture()
    proof = identity.resolve(o,[e],ps,now=NOW)
    assert proof["resolved"]
    assert settle.identity_problem(o,proof,at=NOW) is None
    assert settle.identity_problem(o,proof,at=START)
    assert settle.identity_problem(dict(o,team="BAD"),proof,at=NOW)
    for offer in (dict(o,platform="underdog"),dict(o,opponent="ZZ"),dict(o,start="2026-12-13T00:00:01Z")):
        assert not identity.resolve(offer,[e],ps,now=NOW)["resolved"]
    assert not identity.resolve(o,[e],ps[:-1],now=NOW)["resolved"]
    assert not identity.resolve(o,[e],ps,now=START)["resolved"]
    other = dict(e,id="cod:breakingpoint:43")
    assert not identity.resolve(o,[e,other],ps+[dict(p,event_id=other["id"]) for p in ps],now=NOW)["resolved"]


def test_map_share_is_per_team_per_series_before_lock():
    _,e,ps = fixture()
    def game(p,g,name,**extra):
        return dict(dict(sport="cod",player_id=p["id"],team=p["team_id"],event_id=g,
                         start="2026-12-01T12:00:00Z",known_at=NOW,stats={"kills":20},
                         context=dict(title_id=15,best_of=5,completed=True,map_position=1,
                                      map_name=name,mode="HP")),**extra)
    def prior(pid):
        p = next(p for p in ps if p["id"]==pid)
        if p["team_id"]==2:
            return [game(p,"b","B")]
        return [game(p,"a","A"),game(p,"a2","A"),game(p,"late","C",known_at=START),
                game(p,e["id"],"C"),game(p,"bad","C"),game(p,"bad","X")]
    mix = cod_maps.predict(e,ps,prior,NOW)
    assert len(mix)==1 and mix[0]["samples"]==[2,1]
    assert [c["weight"] for c in mix[0]["choices"]]==[.5,.5]
    assert not cod_maps.predict(dict(e,context=dict(title_id=16,best_of=5)),ps,prior,NOW)
    rows = [game(ps[0],str(i),"A") for i in range(5)]
    assert cod_maps.player_mix(mix,rows,"kills",15,e["id"],NOW)[0]["choices"][0]["mean"]==20


def test_veto_bound_to_actual_series_and_known_time():
    m = dict(id=42, event_id=8, best_of=5, team_1_id=1,team_2_id=2,status="upcoming",datetime=START)
    def q(k,args,data):
        return dict(queryKey=[k,dict(input=args)],state=dict(data=data))
    pick = dict(match_id=42, map_number=1, action="Pick", team_id=1, created_at=NOW, map_id=3, mode_id=4)
    picks = [pick, dict(pick,action="Ban"),dict(pick,map_number=2,created_at=START),
             dict(pick,map_number=3,match_id=99)]
    page = dict(trpcState=dict(json=dict(queries=[
        q(["cached","maps","fetchMapsForEvent"],dict(eventId=8),[dict(id=3,title_id=15,name="Lake")]),
        q(["cached","modes","fetchModes"],dict(slug="cod"),dict(data=[dict(id=4,name="HP")])),
        q(["mapPicks","fetchMapPicksAndVetoes"],dict(matchId=42),picks)])))
    result = cod_maps.draft(page,m,15,NOW)
    assert result==[dict(name="Lake",mode="HP",action="Pick",position=1)]
    assert not cod_maps.draft(page,m,15,START)
    picks.append(pick)
    assert not cod_maps.draft(page,m,15,NOW)
    _,e,ps=fixture()
    e["context"]["draft"]=result
    assert cod_maps.predict(e,ps,lambda pid:[],NOW)[0]["confirmed"]


def test_empty_roster_requires_four_matching_players_and_remains_research(monkeypatch):
    from sports.new_sports import member
    o,e,ps=fixture()
    e["start"]="2026-12-13T01:00:00Z"
    e["context"]["draft"]=[dict(name="Lake",mode="HP",position=1)]
    prior=[dict(team=1,player_id=p["id"],name=p["name"],start="2026-12-12T01:00:00Z",
                event_id="cod:breakingpoint:40",context=dict(title_id=15)) for p in ps[:4]]
    monkeypatch.setattr(cod_maps,"recent_lineups",lambda *a:prior)
    offers=[dict(o,player=p["name"],player_id="cod:prizepicks:"+str(i),observed_at=NOW) for i,p in enumerate(ps[:4])]
    assert len(cod_maps.supplement(None,[e],ps[4:],offers[:-1],NOW))==4
    players=cod_maps.supplement(None,[e],ps[4:],offers,NOW)
    proof=identity.resolve(offers[0],[e],players,now=NOW)
    assert proof["resolved"] and proof["proof"]["roster_basis"]
    assert settle.identity_problem(offers[0],proof,at=NOW) is None
    assert not identity.resolve(dict(offers[0],event_id="cod:prizepicks:22"),[e],players,now=NOW)["resolved"]
    from gradecore import new_sports_policy
    monkeypatch.setattr(new_sports_policy,"grade",lambda *a,**kw:dict(policy="a",letters=True,letter="A",
                        stake_units=1,slip_ok=True,chosen_side="over",chosen_p=.6,label="A",chances={}))
    offer=dict(offers[0],sides={"over":{}},variant="standard",stat="kills",scope="map1")
    receipt=dict(identity=proof,outcome_probs=dict(over=.6,under=.4,push=0),version="v",artifact_sha256="a")
    pol=member._policy("cod",offer,receipt,{})
    assert not pol["slip_ok"] and not pol["letter"] and pol["stake_units"]==0
