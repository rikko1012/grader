"""Synthetic only. The verifier must neither publish nor retain a quote or name."""
from copy import deepcopy
import json

import pytest

from scripts import novig_coverage as nv

NOW = "2026-12-21T01:55:20Z"
START = "2026-12-21T04:00:00Z"
START_MS = int(nv.timestamp(START).timestamp() * 1000)
OLD = "2026-12-21T01:50:19Z"
FUTURE = "2026-12-21T01:55:21Z"
NAME = "Synthetic Fixture"
CLOCKS = dict(markets_at="2026-12-21T01:54:01Z", events_at="2026-12-21T01:54:59Z", board_at=NOW, as_of=NOW)


def case(sport="nba"):
    if sport == "nba":
        kind, key, label, teams, desc = "POINTS", "points", "Points", ["BOS", "NYK"], "Boston Celtics @ New York Knicks"
    else:
        kind, key, label, teams, desc = "RECEPTIONS", "rec", "Receptions", ["BUF", "KC"], "Buffalo Bills @ Kansas City Chiefs"
    event = dict(eventId="event1", description=desc, sport=nv.SPORTS[sport], league=sport.upper(),
                 status="OPEN_PREGAME", startsTs=START_MS)
    market = dict(marketId="market1", eventId="event1", description=f"{NAME} 5.5 {kind}", marketType=kind,
                  strike="5.5", status="OPEN", voids="FMV", startsTs=START_MS, outcomes=[
                      dict(name="Under 5.5", side="UNDER", outcomeId="under1", status="TBD",
                           bid=dict(price="0.4187", qty=100)),
                      dict(name="Over 5.5", side="OVER", outcomeId="over1", status="TBD",
                           bid=dict(price="0.5701", qty=200))])
    row = dict(sport=sport, state={"kind": "ok"},
               event=dict(id=sport+":espn:11", id_kind="canonical", competition=sport.upper(), status="scheduled",
                          label=" at ".join(teams), teams=teams, start_utc=START, lock_utc=START),
               player=dict(id=sport+":player:espn:21", key=sport+"playerespn21", name=NAME,
                           team=teams[0], team_abbr=teams[0], opponent=teams[1]),
               market=dict(stat=key, stat_label=label, period="full_game", period_label="Full game", line_type="standard"),
               offer=dict(platform="underdog", offer_id="test1", revision="rev1", seen_at="2026-12-21T01:54:01Z",
                          line=5.5, over=dict(offered=True), under=dict(offered=True)))
    return dict(sport=sport, events={"items": [event]}, markets={"items": [market]},
                board=dict(sport=sport, board_at="2026-12-21T01:53:14Z", records=[row]), **CLOCKS)


def check(data):
    result = nv.analyze(**data)
    markets, board = result["markets"], result["board"]
    assert markets["rows"] == markets["observed_two_sided"] + sum(markets["rejected"].values())
    assert board["rows"] == board["accepted"] + sum(board["rejected"].values())
    assert markets["same_strike"] + markets["other_strike"] == markets["observed_two_sided"]
    assert markets["provider_time_verified"] == 0
    assert markets["without_provider_bid_times"] == markets["observed_two_sided"]
    return result


@pytest.mark.parametrize("sport", ["nba","nfl"])
def test_exact_and_other_strikes_are_distinct(sport):
    data = case(sport)
    m = data["markets"]["items"][0]
    other = deepcopy(m)
    other.update(marketId="market2", strike="6.5", description=m["description"].replace("5.5", "6.5"))
    for out in other["outcomes"]:
        out.update(name=out["name"].replace("5.5","6.5"),outcomeId=out["outcomeId"]+"2")
    data["markets"]["items"].append(other)
    row = deepcopy(data["board"]["records"][0])
    row["offer"].update(platform="prizepicks")
    data["board"]["records"].append(row)
    counts = check(data)["markets"]
    assert counts["same_strike"] == counts["other_strike"] == 1
    assert counts["unique_props"] == counts["unique_player_games"] == counts["unique_games"] == 1
    assert counts["rejected"] == {}


def modify(data,path,value):
    target=data
    parts=path.split(".")
    for token in parts[:-1]:
        target=target[int(token)] if isinstance(target,list) else target[token]
    if value is None:
        target.pop(parts[-1],None)
    else:
        target[parts[-1]]=value


@pytest.mark.parametrize("field,value", [
    ("marketId",None), ("eventId","unmatched"), ("startsTs",START_MS-1), ("startsTs","not a time"),
    ("status","SUSPENDED"), ("voids","REPRICE"), ("marketType","POINTS_PROTECTED"), ("protected",True),
    ("terms",{"protected":True}), ("updatedTs",START_MS), ("outcomes.0.status","SUSPENDED"),
    ("marketType","POINTS_1H"), ("period","first_half"), ("variant","protected"), ("unit","fantasy"),
    ("description",f"{NAME} 6.5 POINTS"), ("description",f"{NAME} Jr. 5.5 POINTS"),
    ("description",f"{NAME} 5.5 REBOUNDS"), ("strike","5.5001"), ("strike","NaN"),
    ("outcomes.1.name","Under 5.5"), ("outcomes.1.name","Over 4.5"), ("outcomes.1.side","UNDER"),
    ("outcomes.1.status","SETTLED"), ("outcomes.1.outcomeId","under1"), ("outcomes.1.subjectId","other"),
    ("outcomes.0.bid", None), ("outcomes.1.bid",None), ("outcomes.0.bid.price","0"),
    ("outcomes.1.bid.price","1"), ("outcomes.0.bid.price",True), ("outcomes.1.bid.price","0.5813"),
    ("outcomes.1.bid.price","0.581300001"), ("outcomes.1.bid.qty",99), ("outcomes.0.bid.qty",0),
    ("outcomes.1.bid.qty",-1), ("outcomes.1.bid.qty",True), ("outcomes.1.bid.qty",None),
    ("outcomes.1.bid.qty",100.1), ("outcomes.1.bid.updatedTs",START_MS),
])
def test_reject_market_mismatch_or_bad_bid(field,value):
    data=case()
    data["markets"]["items"][0]["outcomes"][0]["last"]="0.4187"  # not a bid
    modify(data["markets"]["items"][0],field,value)
    assert not check(data)["markets"]["observed_two_sided"]


@pytest.mark.parametrize("field,value", [
    ("player.name","S. Fixture"),("player.id","nba:player:espn:20"),("player.key","another"),
    ("player.team","NYK"),("player.team_abbr","NYK"),("player.opponent","BOS"),
    ("event.id_kind","provider"),("event.status","started"),("event.competition","NFL"),
    ("event.lock_utc",NOW),("event.teams",["NYK","BOS"]),("event.start_utc","2026-12-21T04:05:01Z"),
    ("market.stat","rebounds"),("market.stat_label","Fantasy points"),("market.period","first_half"),
    ("market.period_label","First half"),("market.unit","threes"),("market.line_type","protected"),
    ("offer.seen_at",OLD),("offer.seen_at",FUTURE),("offer.expires_at",NOW),
    ("offer.over.offered",False),("offer.under.offered",False),("offer.revision",None),
    ("offer.over.suspended",True),("offer.status","STALE"),("market.metric_subtype","first_score"),
    ("offer.platform","novig"),("inventory_only",True),("state.kind","held"),
])
def test_incompatible_board_is_not_an_anchor(field,value):
    data=case()
    modify(data["board"]["records"][0],field,value)
    assert not check(data)["markets"]["observed_two_sided"]


@pytest.mark.parametrize("field,value", [
    ("sport","FOOTBALL"),("league","NFL"),("status","IN_PROGRESS"),
    ("scope","first_half"), ("fixtureUpdatedTs",START_MS),
    ("description","New York Knicks @ Boston Celtics"),("description","Unknown @ New York Knicks"),
    ("eventId",None),("startsTs",START_MS//1000),("startsTs",START_MS + 1),
    ("startsTs",int(nv.timestamp(NOW).timestamp()*1000)),
])
def test_unverified_fixture(field,value):
    data=case()
    modify(data["events"]["items"][0],field,value)
    assert not check(data)["markets"]["observed_two_sided"]


def test_explicit_clock_and_five_minute_boundary():
    data=case()
    data["board"]["records"][0]["offer"]["seen_at"]="2026-12-21T01:50:20Z"
    for which in ("markets","events"):
        data[which]["items"][0]["startsTs"]+=300_000
    assert check(data)["markets"]["same_strike"] == 1
    assert not check(dict(data,start_skew_s=299))["markets"]["observed_two_sided"]
    assert not check(dict(data,max_age_s=299))["markets"]["observed_two_sided"]


@pytest.mark.parametrize("change", [{"start_skew_s":301}, {"start_skew_s":-1}, {"max_age_s":301}, {"max_age_s":0}])
def test_no_lax_window(change):
    with pytest.raises(nv.Reject, match="invalid_limits"):
        check(dict(case(), **change))


def test_no_inference_of_an_observation_before_capture():
    data=case()
    data["board_at"]="2026-12-21T01:53:30Z"
    assert not check(data)["markets"]["observed_two_sided"]
    data["board_at"]="2026-12-21T01:52:00Z"
    with pytest.raises(nv.Reject,match="board_clock_conflict"):
        check(data)
    data=case()
    data["events"]["nextCursor"]="other"
    with pytest.raises(nv.Reject,match="invalid_or_partial_input"):
        check(data)


@pytest.mark.parametrize("field", ["markets_at","events_at","board_at","board.board_at"])
@pytest.mark.parametrize("value", [OLD,FUTURE,"bad-time","2026-12-21T01:55:18"])
def test_reject_unknown_or_out_of_window_time(field,value):
    data=case()
    modify(data,field,value)
    with pytest.raises(nv.Reject):
        check(data)


@pytest.mark.parametrize("which", ["market","strike","fixture","rematch","player_id","player_name","event","offer"])
def test_conflicts_are_remove_only(which):
    data=case()
    if which in ("market","strike"):
        rows=data["markets"]["items"]
        q=deepcopy(rows[0])
        if which=="strike":
            q["marketId"]="second"
            for o in q["outcomes"]:
                o["outcomeId"]+="b"
        rows.append(q)
    elif which in ("fixture","rematch"):
        rows=data["events"]["items"]
        q=deepcopy(rows[0])
        if which=="rematch":
            q["eventId"]="rematch"
        rows.append(q)
    else:
        rows=data["board"]["records"]
        q=deepcopy(rows[0])
        if which!="offer":
            q["offer"]["offer_id"]="other"
        if which=="player_id":
            q["player"].update(id="nba:player:espn:22",key="nbaplayerespn22")
        if which=="player_name":
            q["player"]["name"]="Another Person"
        if which=="event":
            q["event"]["id"]="nba:espn:12"
        rows.append(q)
    assert not check(data)["markets"]["observed_two_sided"]


def test_cli_counts_only_and_no_writes(tmp_path,capsys):
    data=case()
    args=["--sport","nba"]
    for key in ("markets","events","board"):
        path=tmp_path/(key+".json")
        path.write_text(json.dumps(data[key]), encoding="utf8")
        args.extend(["--"+key,str(path)])
    for key,value in CLOCKS.items():
        args.extend(["--"+key.replace("_","-"),value])
    before={p.name:p.read_bytes() for p in tmp_path.iterdir()}
    assert nv.main(args)==0
    out=capsys.readouterr()
    assert not out.err
    assert json.loads(out.out)==check(data)
    for term in (str(tmp_path),NAME,"market1","event1","0.4187","0.5701","5.5","Boston Celtics"):
        assert term not in out.out
    assert before=={p.name:p.read_bytes() for p in tmp_path.iterdir()}
    assert nv.main(args+["--board",str(tmp_path/NAME)])==2
    out=capsys.readouterr()
    assert not out.err and json.loads(out.out)=={"error":"invalid_file"}


def test_reject_malformed_files_and_urls(tmp_path):
    path=tmp_path/"bad.json"
    for bad in ['{"items":[],"items":[]}', '{"items":[NaN]}']:
        path.write_text(bad,encoding="utf-8")
        with pytest.raises(nv.Reject):
            nv.read_file(str(path))
    for path in ("https://example.invalid/input","//host/input",r"\\host\file"):
        with pytest.raises(nv.Reject, match="local_file_required"):
            nv.read_file(path)
