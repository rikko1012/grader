"""Only an offer's own source label, period and option may authorize its history."""
from copy import deepcopy
from datetime import datetime
import json
from types import SimpleNamespace

import pytest

from offer_contracts import physical_results
from sports import markets, results_values
from sports.new_sports import offers, splits, store, ud_periods, underdog
from sports.tests.test_new_sports_prices_1226 import source, AT
from sports.tests.test_verified_splits_1213 import _cfb, _nhl, ASOF, START


def linked(body, row, kind):
    ref = row["relationships"][kind]["data"]
    return next(x for x in body["included"] if (x["type"],x["id"]) == (ref["type"],ref["id"]))


@pytest.mark.parametrize("sport,other",[("nhl","Assists"),("cfb","Rush Yards"),("cbb","Points")])
@pytest.mark.parametrize("change",["title","kind","clock","external","duplicate","absent","live"])
def test_standard_pp_cannot_contradict_its_linked_stat_or_game(sport,other,change):
    body = source("pp_"+sport)
    prop = body["data"][0]
    stat, game = linked(body,prop,"stat_type"),linked(body,prop,"game")
    def observed():
        return [o for o in offers.prizepicks(body,sport,AT)["offers"] if o["offer_id"] == prop["id"]]
    assert observed() and other != prop["attributes"]["stat_type"]
    if change == "title":
        prop["attributes"]["stat_type"] = other
    elif change == "kind":
        prop["relationships"]["stat_type"]["data"]["type"] = "projection_type"
    elif change == "clock":
        game["attributes"]["start_time"] = "2026-12-30T00:00:00Z"
    elif change == "external":
        prop["attributes"]["game_id"] = "different"
    elif change == "duplicate":
        contradictory = deepcopy(stat)
        contradictory["attributes"]["name"] = other
        body["included"].insert(0,contradictory)
    elif change == "absent":
        body["included"].remove(stat)
    else:
        game["attributes"]["is_live"] = True
    assert not observed()


@pytest.mark.parametrize("change",["period","stat","option","appearance","game","player","sport"])
def test_active_ud_standard_prop_never_uses_another_period_or_source_link(change):
    body = source("ud_nhl")
    line = body["over_under_lines"][0]
    stat = line["over_under"]["appearance_stat"]
    def observed():
        return underdog.parse(body,"nhl",AT)["offers"]
    assert observed()
    if change == "period":
        stat["display_stat"] = "1st Period Shots on Goal"
    elif change == "stat":
        stat["display_stat"] = "Power Play Points"
    elif change == "option":
        line["options"][0]["over_under_line_id"] = "another"
    elif change == "sport":
        stat["sport_id"] = "CFB"
    else:
        field = change+"s"
        changed = deepcopy(body[field][0])
        changed[{"appearance":"team_id","game":"scheduled_at","player":"last_name"}[change]] = "different"
        body[field].insert(0,changed)
    assert not observed()


@pytest.mark.parametrize("token,label,expected",[
    ("period_1_2_receiving_yds","1H Receiving Yards","first_half"),
    ("period_1_passing_yds","1Q Pass Yards","q1"),
    ("rush_rec_tds","Anytime TD","full_game"),
    ("rushing_yds","1H Rush Yards",None),
    ("period_1_receiving_yds","1H Receiving Yards",None),
    ("period_1_receiving_yds","1Q Rush Yards",None),
    ("period_1_2_passing_yds","Pass Yards",None),
    ("period_first_touchdown_scored","Anytime TD",None),
    ("rush_rec_tds","First TD Scorer",None),
])
def test_cfb_distinguishes_displayed_full_half_quarter_and_scorer_terms(token,label,expected):
    body = source("ud_nhl")
    for r in body["players"]+body["games"]:
        r["sport_id"] = "CFB"
    stat = body["over_under_lines"][0]["over_under"]["appearance_stat"]
    stat.update(stat=token,display_stat=label)
    rows = underdog.parse(body,"cfb",AT)["offers"]
    assert [r["scope"] for r in rows] == ([expected] if expected else [])


def test_all_current_book_labels_and_periods_keep_their_correct_result_route():
    for sport in physical_results.SPORTS:
        for stat in offers.PP_MARKETS[sport].values():
            assert physical_results.allowed(sport,"prizepicks",stat,"full_game")
    for sport in ("cbb","wnba","cfb","nhl"):
        if sport in ("cbb","wnba"):
            raw = [(v,"full_game") for v in markets.UD["basketball"].values()]
        elif sport == "cfb":
            raw = [ud_periods.resolve(sport,k) for k in ud_periods.FOOTBALL]
            raw.extend(ud_periods.resolve(sport,p+k) for p in ("period_1_","period_1_2_") for k in ud_periods.SEGMENTS)
        else:
            raw = list(underdog.EXACT_MARKETS[sport].values())
            raw.extend(ud_periods.resolve(sport,k) for k in (*ud_periods.HOCKEY,"period_1_shots"))
        for stat,scope in raw:
            assert physical_results.allowed(sport,"underdog",stat,scope)
            assert not physical_results.allowed(sport,"unknown",stat,scope)


def test_results_keep_their_published_book_and_echo_every_split_identity(tmp_path,monkeypatch):
    a,b,cfb = _cfb()
    game,nhl = _nhl()
    asks = [
        ("cfb",cfb,splits.football(a,b,cfb,ASOF),"cfb:espn:3",[
            ("first_td_scorer","full_game",1),("rush_rec_td","full_game",1),
            ("rec_yds","first_half",13),("rec","q1",0)]),
        ("nhl",nhl,splits.hockey(game,nhl,ASOF),"nhl:nhl:4",[("first_goal_scorer","full_game",1)])]
    original=results_values.answers
    now=datetime.fromisoformat(ASOF).timestamp()
    monkeypatch.setattr(results_values,"answers",lambda s,items:original(s,items,root=tmp_path,now=now))
    for sport,boxes,detail,pid,terms in asks:
        store.append(tmp_path/sport/"history.db",boxes)
        store.append(tmp_path/sport/"splits"/"history.db",detail)
        items = [["underdog",boxes[0]["event_id"],pid,stat,scope,START] for stat,scope,_ in terms]
        st,body = results_values.values(SimpleNamespace(query=dict(sport=sport,items=json.dumps(items))))
        assert st == 200
        assert [v["source"] for v in body["values"]] == items
        assert [v["value"] for v in body["values"]] == [n for _,_,n in terms]
        for book in ("prizepicks","other"):
            wrong = [[book,*i[1:]] for i in items]
            assert results_values.answers(sport,wrong) == [results_values.OPEN]*len(wrong)
