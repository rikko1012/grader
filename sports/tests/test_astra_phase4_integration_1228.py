"""Bounded offline Phase 4 interfaces used by the worker and by replay."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from sports.model import edge_signals as edge, universal_projector as projector

NOW = datetime(2026,12,22,12,5,tzinfo=timezone.utc)


def at(minutes):
    return (NOW + timedelta(minutes=minutes)).isoformat()


@pytest.fixture
def active(monkeypatch):
    for name in ("SPORTS_UNIVERSAL_PROJECTOR","SPORTS_EDGE_SIGNALS","SPORTS_GAMEDAY_DISPERSION",
                 "SPORTS_CORRELATION_ENGINE"):
        monkeypatch.setenv(name, "1")


@pytest.fixture
def player(active):
    target = dict(sport="nba",stat="points",player_id="nba:player:espn:10",team_id="nba:team:espn:5",
                  line=20.5, start_utc=at(60), period="full_game",event_id="nba:espn:40")
    observations=[]
    for i in range(12):
        m = -(i+1)*1440
        actor = dict(player_id=target["player_id"],team_id=target["team_id"],played=True,
                     stats=dict(points=13 + i%9,assists=4+i%4,rebounds=5+(i*i)%5))
        observations.append(dict(event_id=f"nba:espn:{10+i}",sport="nba",period="full_game",status="final",
                                 source="espn",start_utc=at(m),final_at=at(m+150),
                                 observed_at=at(m+160),players=[actor]))
    return dict(target=target, observations=observations, as_of=at(0))


def test_real_player_inputs_and_no_anchor_substitution(player):
    import history_point
    target = player["target"]
    a = projector.project_prop("nba","points",20.5,context=player)
    assert a["projected"] and a["point"]["n"] == 12
    assert a["projection_mean"] == round(history_point.weighted([13+i%9 for i in range(12)]),2)
    target["line"] = 9.5
    b = projector.project_prop("nba","points",9.5,context=player)
    assert a["point"] == b["point"] and b["scenario"]["p_over"] > a["scenario"]["p_over"]
    for out in (a,b):
        assert not out["autobuild_eligible"] and not out["stake_allowed"] and not out["display_gradable"]
        assert out["best_side"] is None and out["recommended_tier"] is None
        assert sum(out["scenario"].values()) == pytest.approx(1.,abs=.00001)
    player["observations"] = player["observations"][:3]
    for g in player["observations"]:
        g["players"][0]["stats"]["points"]=0
    c = projector.project_prop("nba","points",9.5,context=player)
    assert c["projection_mean"] == 0 and not c.get("scenario")


def test_joint_inputs_require_every_component(player):
    player["target"]["stat"] = "pra"
    primary = projector.project_prop("nba","pra",20.5,context=player)
    assert primary["projected"] and primary["distribution"] == "historical_covariance"
    assert sum(primary["scenario"].values()) == pytest.approx(1.)
    assert not projector.project_prop("nba","pra",20.5,component_means={"points":10},context=player)["projected"]
    del player["observations"][2]["players"][0]["stats"]["assists"]
    assert not projector.project_prop("nba","pra",20.5,context=player)["projected"]


@pytest.mark.parametrize("case", ["absent","duplicate","same_game","period","after_cutoff","future_result",
                                   "player","team","dnp","target_locked","invalid_mean","after_start","recipient"])
def test_no_bad_observations(player,case):
    rows, target = player["observations"], player["target"]
    row = rows[0]
    if case == "absent": rows.clear()
    if case == "duplicate": rows.append(row)
    if case == "same_game": row["event_id"] = target["event_id"]
    if case == "period": row["period"]="first_half"
    if case == "after_cutoff": row["observed_at"]=at(1)
    if case == "future_result": row["known_at"]=at(1)
    if case == "player": row["players"][0]["player_id"]="other"
    if case == "team": row["players"][0]["team_id"]="other"
    if case == "dnp": row["players"][0]["played"]=False
    if case == "target_locked": target["lock_utc"]=at(0)
    if case == "after_start": target["start_utc"]=at(-5)
    if case == "recipient": target["stat"]="steals"
    out = projector.project_prop("nba","points",20.5,base_mean=9 if case=="invalid_mean" else None,context=player)
    assert not out["projected"] and out["reason"]


@pytest.fixture
def market(player):
    from sports import board_view, snapshots
    from sports.tests import slip_world as world
    q = snapshots.offer_view("offer:1",world.offer(10,"H1",40,observed_at=at(-7),start=at(60)),{"revision":1})
    row = dict(key="r", player_id=player["target"]["player_id"],team_id=player["target"]["team_id"],
               event_id=player["target"]["event_id"],scope="full_game",stat="points",quotes=[q])
    games = [dict(event_id=g["event_id"],start_utc=g["start_utc"],participation="played",
                  values=g["players"][0]["stats"]) for g in player["observations"]]
    summary = board_view.player_rows([row],games)["r"]
    script = dict(event_id=row["event_id"],team=row["team_id"],player_id=row["player_id"],source="espn",
                  observed_at=at(-4),known_at=at(-3),spread=-12.,last_start_utc=at(-1440),
                  league_avg_pace=100,expected_pace=104.)
    injury = dict(event_id=row["event_id"],team=row["team_id"],player_id="nba:player:espn:11",
                  source="espn",observed_at=at(-2),known_at=at(-1),confirmed=True,status="out")
    return row,q,summary,dict(script=script,injuries=[injury],p_over=.48,p_under=.47,p_push=.05)


def signal(row,q,c):
    return projector.snapshot_signals("nba",row,q,NOW,start_utc=at(60),context=c)


def test_worker_point_and_context(market):
    row,q,summary,c = market
    before = deepcopy(market)
    out = signal(row,q,c)
    assert out["coin_flip"] and set(out["edge_tags"]) == {"blowout","pace","back_to_back","injury_cascade"}
    assert out["components"]["confirmed_out"] == 1 and out["components"]["script"]["spread"] == -12.
    out = projector.for_snapshot("nba",row,q,summary,NOW,start_utc=at(60),context=c)
    assert out["point"] == summary["point"] and out["projection_mean"] == summary["point"]["projection"]
    assert not out["stake_allowed"] and not out["autobuild_eligible"] and out["p_over"] is None
    assert "pace" in out["why"] and before == market
    c["injuries"].append(dict(c["injuries"][0],status="active",observed_at=at(-1)))
    assert signal(row,q,c)["components"]["confirmed_out"] == 0
    q["forecast_id"]="existing"
    assert not projector.for_snapshot("nba",row,q,summary,NOW,start_utc=at(60))["projected"]


@pytest.mark.parametrize("kind", ["wrong_team","bad_actor","other_event","absent_name","reversed","late",
                                   "leak","stale","flag_string","no_role","deny","expired","self","promo"])
def test_malformed_context_abstains(market,kind):
    row,q,_,c=market
    if kind=="wrong_team": c["script"]["team"]="other"
    if kind=="bad_actor": c["script"]["player_id"]="other"
    if kind=="other_event": c["injuries"][0]["event_id"]="other"
    if kind=="absent_name": c["script"]["source"]=None
    if kind=="reversed": c["script"]["known_at"]=at(-5)
    if kind=="late": c["script"]["observed_at"]=at(1)
    if kind=="leak": c["script"]["actual_minutes"]=31
    if kind=="stale": q["last_seen_at"]=at(-10)
    if kind=="flag_string": c["injuries"][0]["confirmed"]="false"
    if kind=="no_role": c["injuries"][0]["team"]=None
    if kind=="deny": q["x"]={"wh":"hold"}
    if kind=="expired": q["expires_at"]=at(0)
    if kind=="self": c["injuries"][0]["player_id"]=row["player_id"]
    if kind=="promo": q["promotional"]=True
    assert not signal(row,q,c)["available"]


@pytest.mark.parametrize("spread,tag", [(-10,"run_script"),(8,"pass_script")])
def test_football_script_requires_actor_and_clock(market,spread,tag):
    row,q,_,c=market
    row.update(stat="rush_att",player_id="nfl:player:espn:9",team_id="nfl:team:espn:8",event_id="nfl:espn:7")
    script=dict(source="espn",observed_at=at(-4),event_id=row["event_id"],team=row["team_id"],
                player_id=row["player_id"],spread=spread)
    out = projector.snapshot_signals("nfl",row,q,NOW,start_utc=at(60),context={"script":script})
    assert out["edge_tags"] == [tag] and out["adjusted_mean"] is None


def test_two_family_movement_at_unchanged_record(market):
    row,q,_,c = market
    for platform in ("fanduel","betrivers"):
        row["quotes"].append(dict(q,platform=platform,variant="main",record_id=platform,offer_id=platform+"id",
                               sides=[dict(side=side,offered=True,price_format="decimal",price=1.91) for side in ("over","under")]))
    first = projector.snapshot_signals("nba",row,q,at(-6),start_utc=at(60))
    for b in row["quotes"][1:]:
        b.update(observed_at=at(-1),last_seen_at=at(-1))
        b["sides"][0]["price"],b["sides"][1]["price"]=1.60,2.30
    c.update(p_over=.63,p_under=.37,p_push=0.,prior_pair=first["current_pair"])
    out = signal(row,q,c)
    assert out["steam"]["side"]=="over" and "stale_steam" in out["edge_tags"]
    c.update(p_over=.37,p_under=.63)
    assert "stale_steam" not in signal(row,q,c)["edge_tags"]
    q["record_id"]="new"
    assert not signal(row,q,c)["available"]

@pytest.mark.parametrize("sport,stat,values,role", [
    ("nhl","plus_minus",dict(plus_minus=-2.),"skater"),
    ("nhl","minutes",dict(minutes=12.5),"skater"),
    ("nhl","minutes",dict(minutes=59.1),"goalie"),
    ("nhl","saves",dict(saves=30.,minutes=60.),"goalie"),
    ("nhl","power_play_points",dict(power_play_points=1.),"skater"),
    ("soccer","saves",dict(saves=2.),"Goalkeeper"),
    ("soccer","goals_assists",dict(goals=1,assists=1),"forward"),
    ("nfl","passer_rating",dict(passer_rating=114.2,pass_att=32),None),
    ("nfl","completion_pct",dict(pass_cmp=6,pass_att=9,completion_pct=66.67),None),
    ("nfl","yards_per_carry",dict(rush_att=3,rush_yds=-1,yards_per_carry=-.33),None),
    ("nfl","sacks",dict(sacks=.5),None),
])
def test_exact_units_and_roles(player,sport,stat,values,role):
    target = player["target"]
    target.update(sport=sport,stat=stat,role=role)
    for field in ("event_id","player_id","team_id"):
        target[field] = target[field].replace("nba:",sport+":")
    for g in player["observations"]:
        g["sport"]=sport
        g["event_id"]=g["event_id"].replace("nba:",sport+":")
        meta = dict(role=role)
        if sport == "nhl" and role == "goalie":
            meta.update(goalie_started=True,goalie_started_source="NHL boxscore.starter")
        g["players"][0].update(stats=values,context=meta,player_id=target["player_id"],team_id=target["team_id"])
    def projection():
        return projector.project_prop(sport,stat,20.5,context=player)
    result=projection()
    assert result["projected"] and result["projection_mean"] == values.get(stat,2)
    assert not result["stake_allowed"]
    if stat in ("sacks","passer_rating","completion_pct","yards_per_carry","plus_minus","minutes"):
        assert not result.get("scenario")
    if sport == "nhl" or stat == "saves":
        del player["observations"][0]["players"][0]["context"]
    elif stat=="completion_pct":
        values["pass_cmp"]=5
    elif stat=="yards_per_carry":
        values["rush_att"]=0
    elif stat=="passer_rating":
        values["passer_rating"]=199
    elif stat=="sacks":
        values["sacks"]=.6
    elif stat=="goals_assists":
        values["goals_assists"]=3
    assert not projection()["projected"]


@pytest.mark.parametrize("stat", ["double_double","triple_double","pp_fantasy","first_td_scorer","ud_7540d786231be34e"])
def test_no_generic_market_bypass(player,stat):
    player["target"]["stat"]=stat
    for row in player["observations"]:
        row["players"][0]["stats"][stat]=1
    assert not projector.project_prop("nba",stat,20.5,context=player)["projected"]


def test_dated_steam_and_opposition(active):
    market = dict(sport="nba", stat="points", event_id="nba:espn:10", player_id="nba:player:espn:4",
                  scope="full_game", line=20.5, start_utc=at(60))
    key = dict(market, platform="prizepicks", variant="standard", offer_id="102", revision="r1")
    terms = dict(availability="open", status="scheduled", sides=["over", "under"], promotional=False,
                 lock_utc=at(40), expires_at=at(2))
    forecast = dict(key, model_version="sm-1", forecast_id="f", input_asof=at(-9),
                    forecast_at=at(-6), captured_at=at(-5), projection_mean=17.,
                    p_over=.35, p_under=.65, p_push=0.)
    books = [dict(market, **terms, platform=book, variant="main", offer_id=book+"123", revision="new",
                  observed_at=at(-1), over_odds=130, under_odds=-165) for book in ("fanduel","betrivers")]
    previous=[dict(r,over_odds=-110,under_odds=-110,revision="old",observed_at=at(-3)) for r in books]
    context = dict(as_of=at(0), target=dict(key, **terms, observed_at=at(-7)),
                   forecast=forecast, references=books,previous_references=previous)
    def detect():
        return edge.evaluate_edge("nba","points",20.5,context=context)
    result=detect()
    assert result["edge_tags"] == ["stale_steam"] and "Under" in result["why"]
    forecast.update(p_over=.65,p_under=.35)
    assert not detect()["edge_tags"]
    books[0]["revision"]="old"
    assert not detect()["available"]
    books[0]["features"]={"actual_minutes":22}
    with pytest.raises(edge.EdgeLeakError):
        detect()


@pytest.mark.parametrize("extra", [dict(availability="withdrawn"),dict(observed_at=at(1)),
                                   dict(known_at=at(-1)),dict(promotional=True),dict(scope="q1")])
def test_late_or_ineligible_target(player,extra):
    player["target"].update(extra)
    assert not projector.project_prop("nba","points",20.5,context=player)["projected"]


def test_bad_actor_or_postgame_fields_cannot_enter_snapshot(market):
    row,q,summary,c = market
    c["script"]["box_score"] = {}
    assert not projector.for_snapshot("nba",row,q,summary,NOW,start_utc=at(60),context=c)["projected"]
    q["player_id"] = "nba:player:espn:999"
    assert not projector.for_snapshot("nba",row,q,summary,NOW,start_utc=at(60))["projected"]
