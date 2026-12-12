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
