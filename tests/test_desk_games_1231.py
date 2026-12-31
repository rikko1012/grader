"""Exercise desk paths and exact quote cutoffs against existing frozen feed shapes."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "data" / "v3_moneylines"
NOW = datetime(2026, 11, 12, 23, tzinfo=timezone.utc)


def ms(t):
    return round(t.timestamp() * 1000)


def at(offset):
    return (NOW + timedelta(seconds=offset)).isoformat()


def read(name):
    return json.loads((FIX / (name + ".json")).read_text(encoding="utf8"))


def run(*requests):
    node = shutil.which("node")
    if not node:
        pytest.skip("Requires Node")
    proc = subprocess.run([node, "-e", """
        const assert = require('node:assert/strict');
        const api = require('./web/v3/desk-games.js');
        assert.equal(api, globalThis.PGDeskGames);
        const inputs = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
        const before = JSON.stringify(inputs);
        const results = inputs.map(args => args.length === 1 ? api.path(...args) : api.data(...args).games);
        assert.equal(JSON.stringify(inputs), before);
        console.log(JSON.stringify(results));
    """], cwd=ROOT, text=True, encoding="utf8", input=json.dumps(requests), capture_output=True, timeout=15)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def test_members_only_paths_are_bounded_to_supported_sports():
    paths = run(*[(s,) for s in ("nba", "nfl", "soccer", "tennis", "lol", "cs2", "nhl", "__proto__", "nba&test")])
    assert paths == ["/api/upgrade/game-books?league=nba", "/api/upgrade/game-books?league=nfl",
                     "/api/moneyline-games?league=soccer", "/api/moneyline-games?league=tennis",
                     "/api/moneyline-games?league=lol", "/api/moneylines",
                     "/api/upgrade/research-games?sport=nhl", None, None]


def books():
    from sports.game_books import parse_summary
    fixture = ROOT / "sports" / "tests" / "fixtures" / "game_books" / "nfl.json"
    row = parse_summary(json.loads(fixture.read_text(encoding="utf8")))
    row["seen_at"] = at(-60)
    return dict(league="nfl", source="ESPN", observed_at=at(-5), events=[row])


@pytest.mark.parametrize("sport", ["nfl", "nba"])
def test_moneyline_spread_and_total_have_their_own_opposing_sides(sport):
    d = books()
    d["league"] = d["events"][0]["league"] = sport
    d["events"].append(deepcopy(d["events"][0]))
    result, = run((sport, d, ms(NOW)))
    assert len(result) == 1 and result[0]["label"] == "Washington Commanders @ New York Giants"
    money, spread, total = result[0]["markets"]
    assert [m["label"] for m in (money, spread, total)] == ["Moneyline", "Spread", "Game total"]
    assert money["quotes"][0]["over"] == pytest.approx(2.20)
    assert money["quotes"][0]["under"] == pytest.approx(1 + 100 / 142)
    assert spread["left"].endswith(" +2.5") and spread["right"].endswith(" -2.5")
    assert spread["quotes"][0]["over"] == pytest.approx(1 + 100 / 115)
    assert total["left"] == "Over 40.5" and total["right"] == "Under 40.5"
    assert total["quotes"][0]["under"] == pytest.approx(1 + 100 / 102)
    assert all(len(m["quotes"]) == 1 and m["quotes"][0]["until"] == ms(NOW) + 1795000
               for m in result[0]["markets"])


def test_missing_conflicting_prices_and_statuses_cannot_supply_a_side():
    d = books()
    row = d["events"][0]
    book = row["books"]["draftkings"]
    m = book["markets"]
    m["spread"]["awaySpread"] = -2.5
    m["totals"]["overOdds"] = True
    m["money-line"]["homeOdds"] = 0
    row["reference_props"] = [dict(price=-120)]
    requests = [("nfl", d, ms(NOW))]
    for change in ({"stale": True}, {"pending": True}, {"league": "nba"}, {"source": "other"},
                   {"observed_at": at(-1800)}, {"observed_at": at(1)}):
        requests.append(("nfl", dict(books(), **change), ms(NOW)))
    for change in ({"started": True}, {"status": "post"}, {"active": False}, {"cancelled": True},
                   {"start_utc": at(0)}, {"start_utc": at(100)[:-6]}, {"lock_utc": at(-1)},
                   {"league": "nba"}, {"seen_at": at(-4500)}, {"seen_at": "unknown"},
                   {"start_utc":"2027-02-30T00:00:00Z"}, {"start_utc":"2027-02-12T24:00:00Z"}):
        bad = books()
        bad["events"][0].update(change)
        requests.append(("nfl", bad, ms(NOW)))
    for change in ({"label": "unknown"}, {"id": "other"}, {"suspended": True}, {"expires_at": at(-1)}):
        bad = books()
        bad["events"][0]["books"]["draftkings"].update(change)
        requests.append(("nfl", bad, ms(NOW)))
    assert not any(run(*requests))


def test_duplicate_offer_that_went_dark_cannot_be_reshown_from_a_sibling():
    d = books()
    d["events"].append(dict(d["events"][0], closed=True))
    q = dict(source="DraftKings", kind="american", prices=[-133,125])
    other = dict(q, source="BetRivers", prices=[-134,117])
    g = dict(id="one", teams=["A","B"], seen_at=at(-5), start=at(120), quotes=[q,other,dict(q,suspended=True)])
    tennis = dict(league="tennis", observed_at=at(-4), games=[g])
    gone, left = run(("nfl", d, ms(NOW)), ("tennis", tennis, ms(NOW)))
    assert not gone and [q["book"] for q in left[0]["markets"][0]["quotes"]] == ["betrivers"]


def test_earliest_expiry_and_near_vs_far_collector_age():
    d = books()
    e = d["events"][0]
    e["seen_at"] = at(-4499)
    e["books"]["draftkings"]["markets"]["spread"]["lock_utc"] = at(.4)
    far = deepcopy(d)
    far["events"][0]["start_utc"] = at(37*3600)
    current, next_tick, expired, distant = run(("nfl", d, ms(NOW)), ("nfl", d, ms(NOW) + 400),
                                               ("nfl", d, ms(NOW) + 1000), ("nfl", far, ms(NOW)))
    assert [m["quotes"][0]["until"] - ms(NOW) for m in current[0]["markets"]] == [1000, 400, 1000]
    assert [m["label"] for m in next_tick[0]["markets"]] == ["Moneyline", "Game total"]
    assert not expired and not distant


@pytest.mark.parametrize("sport", ["tennis", "soccer"])
def test_real_expansion_order_and_book_labels(sport):
    import workspace_game_books
    doc = read("exp_" + sport)
    now = datetime.fromisoformat(doc["built_at"].replace("Z", "+00:00")) + timedelta(seconds=1)
    feed = workspace_game_books.expansion_games(doc, sport, now.timestamp(),
                                                {"draftkings": "DraftKings", "betrivers": "BetRivers"})
    got, expired = run((sport, feed, ms(now)), (sport, feed, ms(now)+300000))
    assert got and len(got) == len(feed["games"]) and not expired
    by_id = {g["id"]: g for g in feed["games"]}
    for game in got:
        actual = game["markets"][0]
        source = by_id[game["id"]]
        assert actual["left"] == source["teams"][0] and actual["right"] == source["teams"][-1]
        assert len(actual["quotes"]) == len(source["quotes"])
        for q in actual["quotes"]:
            odds = next(r["prices"] for r in source["quotes"] if q["label"] == r["source"])
            conv = [1 + (x/100 if x > 0 else 100/-x) for x in odds]
            assert (q["over"],q["under"]) == pytest.approx((conv[0],conv[-1]))
            if sport == "soccer":
                assert actual["draw"] == "Draw" and q["draw"] == pytest.approx(conv[1])
            else:
                assert "draw" not in actual and "draw" not in q


def test_three_way_never_turns_into_two_way_or_duplicates_a_book():
    q = dict(source="DraftKings", kind="american", prices=[200, 150, 215])
    g = dict(id="a", teams=["A","Draw","B"], home="A", away="B", seen_at=at(-4), start=at(20), quotes=[q,q])
    d = dict(league="soccer", observed_at=at(-2), games=[g])
    requests = [("soccer", d, ms(NOW))]
    for change in ({"teams":["A","B","Draw"]}, {"home":"B"}, {"quotes":[dict(q, prices=[105,None,130])]},
                   {"quotes":[dict(q, source="Other")]}, {"quotes":[q,dict(q, prices=[110,120,130])]}):
        requests.append(("soccer", dict(d,games=[dict(g, **change)]), ms(NOW)))
    good, *rejected = run(*requests)
    assert len(good[0]["markets"][0]["quotes"]) == 1 and not any(rejected)


def test_cs2_frozen_production_series_keep_exchange_prices_apart():
    d = read("moneylines")
    now = ms(datetime.fromisoformat(d["at"].replace("Z", "+00:00")))
    got, older = run(("cs2", d, now), ("cs2", d, now + 4500000))
    assert got and not older
    quotes = [q for g in got for m in g["markets"] for q in m["quotes"]]
    assert {q["book"] for q in quotes} == {"thunderpick","polymarket","kalshi"}
    for q in quotes:
        if q["book"] == "thunderpick":
            assert q["kind"] == "odds" and q["over"] > 1 and q["under"] > 1
        else:
            assert q["kind"] == "midpoint" and q["over"] is None and q["under"] is None
            assert q["until"] <= now + 180000


def test_exchange_contracts_must_be_individually_usable_and_oriented():
    q = dict(usable=True, team_a_name="B", team_b_name="A", prob_a=.67, prob_b_yes=.34, prob_b_usable=True)
    m = dict(match_id="hltv:12", link_status="linked", teams=dict(a="A", b="B"), scope="series", start=at(600),
             platforms=dict(kalshi=q))
    d = dict(matches=[m], at=at(-2), scope="series", sources=dict(kalshi=dict(ok=True,age_s=10)))
    tests = [("cs2", d, ms(NOW))]
    for change in ({"tie_possible":True}, {"bo":2}, {"link_status":"unlinked"},
                   {"platforms":dict(kalshi=dict(q,prob_b_usable=False))},
                   {"platforms":dict(kalshi=dict(q,team_b_name="C"))}):
        tests.append(("cs2", dict(d, matches=[dict(m, **change)]), ms(NOW)))
    good, *bad = run(*tests)
    selected = good[0]["markets"][0]["quotes"][0]
    assert selected["leftProbability"] == .34 and selected["rightProbability"] == .67 and not any(bad)


def test_lol_midpoints_must_be_fresh_matched_references():
    q = dict(source="Polymarket",kind="midpoint",prices=[.6,.4])
    g = dict(id="fixture",teams=["A","B"],start=at(1200),seen_at=at(-45),quotes=[q])
    d = dict(league="lol",observed_at=at(-30),games=[g])
    good, old, mismatch = run(("lol",d,ms(NOW)), ("lol",d,ms(NOW)+555000),
                              ("lol",dict(d,games=[dict(g,quotes=[dict(q,prices=[.9,.4])])]),ms(NOW)))
    price = good[0]["markets"][0]["quotes"][0]
    assert price["leftProbability"] == .6 and price["rightProbability"] == .4 and price["over"] is None
    assert not old and not mismatch


@pytest.mark.parametrize("sport", ["nhl","dota","cod","valorant","mlb","wnba","cfb","cbb"])
def test_passive_feeds_need_same_teams_event_sport_start_and_live_cut(sport):
    eid = "ud-42" if sport == "dota" else sport+":42"
    q = dict(teams=["A","B"], source="Polymarket",kind="chance",prices=[.6,.4],seen_at=at(-20),expires_at=at(300))
    d = dict(sport=sport, events={eid:q})
    event = dict(id=eid,teams=["B","A"],status="scheduled",start_utc=at(180))
    row = dict(sport=sport,event=event)
    different = dict(row,event=dict(event,start_utc=at(240)))
    duplicate = dict(d,events={eid:q, sport+":99":dict(q,teams=["B","A"],prices=[.4,.6],start=at(180))})
    good, twice, *bad = run((sport,d,ms(NOW),[row]), (sport,duplicate,ms(NOW),[row]),
                            (sport,d,ms(NOW)), (sport,d,ms(NOW),[different,row]), (sport,d,ms(NOW)+180000,[row]),
                            (sport,d,ms(NOW),[dict(row,sport="other")]),
                            (sport,d,ms(NOW),[dict(row,event=dict(event,teams=["A","C"]))]),
                            (sport,d,ms(NOW),[dict(row,event=dict(event,status="ended"))]))
    assert len(good) == len(twice) == 1 and not any(bad)
    price = good[0]["markets"][0]["quotes"][0]
    assert price["until"] == ms(NOW)+180000 and price["kind"] == "midpoint" and price["under"] is None


@pytest.fixture(scope="module")
def navigation():
    """Exercise the actual games and board adapters together, including the ESPN NFL fixture."""
    node = shutil.which("node")
    if not node:
        pytest.skip("Requires Node")
    proc = subprocess.run([node, "-e", """
    const assert=require('node:assert/strict'), games=require('./web/v3/desk-games.js'), desk=require('./web/v3/desk-data.js');
    const [doc,t0]=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
    const now=t0+.123, time=x=>new Date(x).toISOString(), result={};
    const raw=doc.events[0], start=Date.parse(raw.start_utc);
    const build=(sport,records)=>desk.build({records},{sport,now,maxAgeMs:1800000});
    const row=(sport,id,teams,ms=start,k='canonical')=>({
      sport,event:{id,id_kind:k,teams,label:teams.join(' @ '),status:'scheduled',start_utc:time(ms),lock_utc:time(ms)},
      player:{name:'Test Player',id:'p123',key:'player123',team:teams[0],opponent:teams[1]},
      market:{stat:'points',period:'full_game'}, state:{kind:'ok'},
      offer:{offer_id:'offer1',platform:'prizepicks',line:20.5,seen_at:time(now-600),over:{offered:true},under:{offered:true}}
    });
    const game=games.data('nfl',doc,now).games[0], id='nfl:'+game.id;
    const a=row('nfl',id,['WSH','NYG']),b=structuredClone(a),c=structuredClone(a);
    b.market.stat='assists';b.offer.offer_id='offer2';
    c.player={...a.player,id:'player2',key:'player2',name:'Second Player'};c.offer.offer_id='offer3';
    const board=build('nfl',[a,b,c,a,row('nfl','nfl:espn:555',['PHI','DET'])]);
    const before=JSON.stringify([board,game]);
    const link=games.links(board,[game],now).get(game.id);
    assert.ok(link,'exact ESPN fixture');
    result.link=link;
    const query=new URLSearchParams(link.href.split('?')[1]);
    result.opened=games.target(board,query.get('event'),query.get('start'),now+1);
    result.repeated=games.links(board,[game,game],now+1).size;
    assert.equal(JSON.stringify([board,game]),before);
    result.stale=[
      games.links(board,[game],now-1).size,
      games.links(board,[game],now+1800000).size,
      games.links(board,[game],start).size,
      games.links(board,[{...game,markets:[]}],now).size,
      games.links(board,[{...game,teams:['BAL','CIN']}],now).size,
      games.links(board,[{...game,sport:'nba'}],now).size,
      games.links(board,[{...game,id:'espn:5555'}],now).size,
      games.links(board,[{...game,start:game.start+1}],now).size,
      games.links(board,[game,{...game,closed:true}],now).size,
      games.links(board,[{...game,stale:true}],now).size
    ];
    result.badTargets=[games.target(board,'nba:'+game.id,start,now),games.target(board,id,start,now-1),
      games.target(board,id,start,now+1800000),games.target(board,id,start+1,now),games.target(board,id,start,start),
      games.target(board,id,String(start)+'x',now),games.target(board,id,'0'+start,now),
      games.target(board,id+'&other',start,now),games.target(board,id,start,NaN),games.target(null,id,start,now)];
    const conflict=row('nfl',id,['WSH','NYG'],start+1000);
    const moved=build('nfl',[a,conflict]);
    result.conflict=[games.links(moved,[game],now).size,games.target(moved,id,start,now)];
    const short=structuredClone(a);short.offer.expires_at=time(now+1000);
    const brief=build('nfl',[short]);
    result.early=[games.links(brief,[game],now).size,games.links(brief,[game],now+1000).size,
                  games.target(brief,id,start,now+1000)];
    const pending=build('nfl',[a]);
    pending.groups[0].quotes[0].unconfirmed=true;
    result.pending=games.links(pending,[game],now).size;
    const noPrice=structuredClone(game);
    for(const m of noPrice.markets)for(const q of m.quotes)q.until=now+1;
    result.oddsGone=[games.links(board,[noPrice],now+1).size,games.target(board,id,start,now+1).count];

    // The soccer quote contains Draw in the middle. Match only the two
    // teams and the kickoff, never a short label or a neighboring game.
    const soccerId='soccer:espn:fra.1:501:501';
    const h='Club North', v='Club East';
    const quote={source:'DraftKings',kind:'american',prices:[130,260,230],seen_at:time(now-2000)};
    const soccer={league:'soccer',observed_at:time(now-1200),games:[{id:'fixture:independent',teams:[h,'Draw',v],
      home:h,away:v,start:time(start),quotes:[quote]}]};
    const soccerGame=games.data('soccer',soccer,now).games;
    const one=row('soccer',soccerId,[v,h]),other=row('soccer','soccer:other',[v,h]);
    const invalid=row('soccer','soccer:other&panel=dfs',[v,h]);
    result.soccer=games.links(build('soccer',[one]),soccerGame,now).get('fixture:independent');
    result.rejected=[
      games.links(build('soccer',[one,other]),soccerGame,now).size,
      games.links(build('soccer',[row('soccer',soccerId,[v,h+' FC'])]),soccerGame,now).size,
      games.links(build('soccer',[row('soccer',soccerId,[v,h],start+1000)]),soccerGame,now).size,
      games.links(build('soccer',[invalid]),soccerGame,now).size,
      games.links(build('soccer',[row('soccer','soccer:combo:test',[v,h])]),soccerGame,now).size,
      games.links(build('soccer',[one]),soccerGame,now+300000).size
    ];
    const same=row('soccer',soccerId,[v,h+' FC']);same.market.stat='clearances';
    result.alias=games.links(build('soccer',[one,same]),soccerGame,now).size;
    const pendingEvent=row('soccer',soccerId,[v,h]);
    pendingEvent.event.lock_utc=time(now+100);
    result.lock=games.target(build('soccer',[pendingEvent]),soccerId,start,now+101);

    const nhlId='nhl:prizepicks:123';
    const record=row('nhl',nhlId,['PHI','CHI'],start,'provider');
    const ref={sport:'nhl',events:{[nhlId]:{source:'Polymarket',kind:'chance',teams:['CHI','PHI'],
      prices:[.58,.42],seen_at:time(now-500),expires_at:time(now+5000)}}};
    const nhlGame=games.data('nhl',ref,now,[record]).games;
    result.nhl=games.links(build('nhl',[record]),nhlGame,now).get(nhlId);
    result.identity=games.links(build('nhl',[row('nhl','nhl:other',['PHI','CHI'])]),nhlGame,now).size;
    console.log(JSON.stringify(result));
    """], cwd=ROOT, text=True, encoding="utf8", input=json.dumps([books(), ms(NOW)]),
        capture_output=True, timeout=25)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def test_game_deep_link_round_trip_fractional_clock(navigation):
    link = navigation["link"]
    assert navigation["opened"] == link
    assert link["event"] == "nfl:espn:401873052"
    assert (link["count"], link["players"], navigation["repeated"]) == (3, 2, 1)
    assert link["href"] == "/#/tools?v3=markets&panel=odds&lg=nfl&event=nfl%3Aespn%3A401873052&start=" + str(link["start"])


def test_game_links_require_real_current_event_and_prices(navigation):
    assert not any(navigation["stale"])
    assert not any(navigation["badTargets"])
    assert navigation["conflict"] == [0, None]
    assert navigation["pending"] == 0
    assert navigation["early"] == [1, 0, None]
    assert navigation["oddsGone"] == [0, 3]


def test_game_links_exact_fixture_and_unique_participants(navigation):
    assert navigation["soccer"]["event"] == "soccer:espn:fra.1:501:501"
    assert navigation["soccer"]["count"] == 1
    assert not any(navigation["rejected"])
    assert navigation["alias"] == 0 and navigation["lock"] is None


def test_cached_game_prices_need_exact_board_id(navigation):
    assert navigation["nhl"]["event"] == "nhl:prizepicks:123"
    assert navigation["identity"] == 0
