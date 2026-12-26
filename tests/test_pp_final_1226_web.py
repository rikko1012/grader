"""Actual player-card, receipt and recheck paths for the expansion result contracts."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json

import pytest

import every_track as tracking
import history_point
from offer_contracts import cfb_pairs, new_sports_prices, pp_final as pp
import workspace_newsports as cards
import workspace_sports


NOW = datetime(2026,12,26,3,tzinfo=timezone.utc)
MARKETS = [("cbb",pp.HOOPS,"G",[10,6,3,0,0,6],15.7),
           ("wnba",pp.HOOPS,"F",[14,4,1,1,3,2],30.3),
           ("mlb",pp.BAT,"CF",[1,1,0,0,1,1,1,0,0],14),
           ("mlb",pp.ARM,"SP",[1,1,3,5,18],34),
           ("cfb",pp.ANY,"WR",[],1)]


def at(s):
    return (NOW+timedelta(seconds=s)).isoformat()


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr(cards.time,"time",lambda:NOW.timestamp())
    monkeypatch.setenv("SCOUT_RESEARCH_1220","1")


def base(sport,stat,role,label):
    offer = dict(sport=sport,platform=pp.PP,variant="standard",player="Alex One",team="AAA",opponent="BBB",
                 teams=["AAA","BBB"],role=role,match="AAA @ BBB",event_id=f"{sport}:prizepicks:102",
                 player_id=f"{sport}:prizepicks:87",start=at(2400),offer_id="551",stat=stat,scope="full_game",
                 label=label,line=.5,revision="a"*64,sides={"over":{"multiplier":None},"under":{"multiplier":None}},
                 observed_at=at(-7))
    return dict(offer=offer,row_id=new_sports_prices.rid(offer),no_forecast="stat_not_graded",
                quote=dict(evaluated_at=at(-3),expires_at=at(100),fresh=True))


def individual(sport,stat,role,parts,score):
    row = base(sport,stat,role,pp.TITLES[sport,stat])
    source = sport+":"+pp.SOURCES[sport]+":"
    row["link"] = dict(event_id=source+"123",player_id=source+"11")
    games = [[source+str(80-i),at(-86400*(i+1)),"BBB",score] for i in range(3)]
    log = row["research_log"] = dict(row["link"],games=games,stat=stat,scope="full_game")
    if stat == pp.ANY:
        log["verified_splits"] = True
    raw = [parts[:] for g in games] if parts else []
    log["pp_final"] = [pp.seal(row,log,raw),raw]
    log["point"] = history_point.estimate([(g[0],g[1],g[3]) for g in games],log["event_id"])
    return row


def double(common=True):
    stat = "combo_pass_yds"
    row = base("cfb",stat,"QB",cfb_pairs.LABELS[stat])
    row["offer"].update(player="Alex One + Tay Two",team="AAA/BBB",opponent="BBB/AAA",line=448.5,
                        pair=[["cfb:prizepicks:1","Alex One","QB","AAA","Aces","BBB","Bees"],
                              ["cfb:prizepicks:2","Tay Two","QB","BBB","Bees","AAA","Aces"]])
    event, key = "cfb:espn:123", "cfb:espn-pair:11-2+22-1"
    row["link"] = {"event_id":event}
    logs = [[["cfb:espn:99",at(-86400),at(-71000),"AAA","BBB",194]],
            [["cfb:espn:99" if common else "cfb:espn:98",at(-86400),at(-71000),"BBB","AAA",255]]]
    row["pair_log"] = [cfb_pairs.seal(row,event,key,logs),event,key,logs]
    return row


def card(row):
    sport = row["offer"]["sport"]
    rec = cards._record(row,sport)
    key = (pp.PP,row["row_id"])
    snap = {"index":{key:{"row":row,"rec":rec}}}
    status, doc = cards.line_doc(None,sport,*key,snap=snap)
    assert status == 200 and doc["forecast"] is None
    assert not rec["slip_ok"] and rec["research_only"]
    assert all(rec["scout"][k] is None for k in ("grade","side","units","p_over","p_under"))
    return doc


def track(row,rec):
    return tracking.settle_of(rec,{"x":{"row":row}},"over")


def recheck(monkeypatch,row,record,actual):
    tracked = track(row,record)
    assert tracked["kind"] == "box"
    ref, key = tracked["ref"],tracked["key"]
    watch = dict(ref=ref,settle_key=key,start_utc=record["event"]["start_utc"])
    receipt = dict(ref,settle_key=key)
    assert tracking.same_box(receipt,watch) and tracking._valid_box(ref)
    item = [pp.PP,ref["event"],ref["player"],record["market"]["stat"],"full_game",row["offer"]["start"]]
    def service(_srv,path,q):
        assert path == "/api/sports/results/values" and json.loads(q["items"]) == [item]
        return dict(sport=record["sport"],values=[dict(status="final",source=source,value=actual)]),None
    def result():
        return tracking.settle(None,record["sport"],[watch],now=NOW.timestamp()+30000)
    monkeypatch.setattr(workspace_sports,"call",service)
    source = item[:]
    assert result()[key]["result"] == "hit" and result()[key]["actual"] == actual
    for i in range(6):
        source = item[:]
        source[i] = "unrelated"
        assert not result()
    source = None
    assert not result()
    return ref


@pytest.mark.parametrize("sport,stat,role,parts,score",MARKETS)
def test_same_event_stat_and_components_from_pregame_card_to_final(monkeypatch,sport,stat,role,parts,score):
    row = individual(sport,stat,role,parts,score)
    doc = card(row)
    stats, rec = doc["history"],doc["record"]
    assert [g["value"] for g in stats["series"]] == [score]*3
    if parts:
        profile = stats["fantasy"]
        assert (profile["player_id"],profile["event_id"]) == (rec["player"]["id"],rec["event"]["id"])
        assert profile["n"] == 3 and profile["scope"] == "full_game" and profile["role"] == pp.ROLES[stat]
        assert stats["series"][0]["parts"] == parts and "fantasy" not in rec["history"]
        assert round(sum(c["points"] for c in profile["components"]),2) == profile["projection"] == score
    else:
        assert "fantasy" not in stats and "returns" in str(doc["context"])
    ref = recheck(monkeypatch,row,rec,score)
    assert not tracking._valid_box(dict(ref,platform="underdog"))
    assert not tracking._valid_box(dict(ref,sport="nhl"))
    for parent,key,wrong in (("market","period","first_half"),("player","role","WRONG"),
                             ("offer","revision","b"*64),("player","id","stale"),("event","id","wrong"),
                             ("player","team","BBB"),("player","name","Stale Name"),("player","opponent","AAA")):
        other = deepcopy(rec)
        other[parent][key] = wrong
        assert not track(row,other)["kind"], (parent,key)


@pytest.mark.parametrize("common",[True,False])
def test_pair_preserves_order_common_game_rule_and_both_result_targets(monkeypatch,common):
    row = double(common)
    doc = card(row)
    pair, rec = doc["pair_history"],doc["record"]
    assert [p["id"] for p in pair["players"]] == rec["pair_verified"] == ["cfb:espn:11","cfb:espn:22"]
    assert [p["games"][0]["value"] for p in pair["players"]] == [194,255]
    assert len(pair["common"]) == int(common) and pair["over"] == int(common) and not pair["under"]
    if common:
        assert pair["common"][0]["value"] == 449 and pair["common"][0]["parts"] == [194,255]
    assert not doc["history"]["series"]
    ref = recheck(monkeypatch,row,rec,449)
    assert ref["player"] == "cfb:espn-pair:11-2+22-1"
    assert not tracking._valid_box(dict(ref,sport="cbb"))
    for parent,key,bad in (("market","line_type","goblin"),("market","stat","combo_rec_yds"),
                           ("offer","line",449),("player","opponent","BBB"),("player","team","BBB/AAA"),
                           ("event","start_utc",at(3600)),("event","teams",["AAA","CCC"])):
        other = deepcopy(rec)
        other[parent][key] = bad
        assert not track(row,other)["kind"], (parent,key)
    rec["pair_verified"].reverse()
    assert not track(row,rec)["kind"]


@pytest.mark.parametrize("bad",["forecast","wrong_id","future","reordered"])
def test_old_or_wrong_provider_history_proof_is_not_a_result_binding(bad):
    row = individual(*MARKETS[0])
    rec = card(row)["record"]
    log = row["research_log"]
    if bad == "forecast":
        row["forecast"] = {}
    elif bad == "wrong_id":
        row["offer"]["player_id"] = "cbb:prizepicks:abc:87"
    elif bad == "future":
        row["quote"]["evaluated_at"] = at(-2*86400)
    else:
        log["games"].reverse()
    parts = log["pp_final"][1]
    log["pp_final"][0] = pp.seal(row,log,parts)
    assert not track(row,rec)["kind"] and not cards._past_games(row,"cbb")


def test_exact_research_alternate_preserves_earlier_analysis_cutoff_until_expiry():
    row = individual(*MARKETS[-1])
    row["price_ladder_only"] = True
    row["offer"]["variant"] = "demon"
    row["quote"]["evaluated_at"] = at(-70)
    log = row["research_log"]
    log["pp_final"][0] = pp.seal(row,log,[])
    assert len(cards._past_games(row,"cfb")) == 3
    row["quote"]["evaluated_at"] = at(-7-new_sports_prices.ANALYSIS_LIFE-1)
    assert not cards._past_games(row,"cfb")


def test_legacy_split_receipts_keep_their_book_and_reject_reordered_responses(monkeypatch):
    row = base("cfb","rec","WR","1Q Receptions")
    o = row["offer"]
    o.update(platform="underdog",scope="q1",event_id="cfb:underdog:102",player_id="cfb:underdog:87")
    row["row_id"] = new_sports_prices.rid(o)
    row["link"] = dict(event_id="cfb:espn:123",player_id="cfb:espn:11")
    row["research_log"] = dict(row["link"],stat="rec",scope="q1",verified_splits=True,
                               games=[["cfb:espn:99",at(-86400),"BBB",1]])
    rec = cards._bare_record(row,"cfb")
    saved = track(row,rec)
    assert saved["kind"] == "box"
    ref,key = saved["ref"],saved["key"]
    assert not tracking._valid_box(dict(ref,platform=pp.PP))
    rec["offer"]["platform"] = pp.PP
    assert not track(row,rec)["kind"]
    watch = dict(ref=ref,settle_key=key,start_utc=rec["event"]["start_utc"])
    answer = {"status":"final","value":1}
    monkeypatch.setattr(workspace_sports,"call",lambda *a: (dict(sport="cfb",values=[answer]),None))
    def result():
        return tracking.settle(None,"cfb",[watch],now=NOW.timestamp()+30000)
    # The existing server has no source field on older, ordinary splits.
    assert result()[key]["result"] == "hit"
    answer["source"] = ["underdog",ref["event"],ref["player"],"rec","first_half",ref["start"]]
    assert not result()
    answer["source"][4] = "q1"
    assert result()[key]["result"] == "hit"
