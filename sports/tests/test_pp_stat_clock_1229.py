"""Provider fixture evidence carries the earlier lock, never another player's terms."""
from copy import deepcopy

import pytest

from history_point import ladders
from sports import listed
from sports.tests.test_pp_fixture_locks_1229 import slate, TIP, publish
from sports.tests.test_pp_period_evidence_1226 import switches  # noqa: F401

OREB = "Offensive Rebounds"


def sheet(stat=OREB, mode="single"):
    doc, game = slate()
    game["status"] = game["metadata"]["status"] = "scheduled"
    original = doc["data"][-3]
    support = doc["data"][:-3]
    doc["data"] = []
    person = doc["included"].pop(-3)
    target, proof = {}, {}
    for n, team in enumerate(("GSW","SAS","GSW")):
        last = n == 2
        p = deepcopy(person)
        p["id"] = str(701+n)
        name = ("First Guard","Second Center","Third Forward")[n]
        special = last and mode == "flagged"
        p["attributes"].update(combo=special,ppid="NBA_player_abcdef"+str(n),name=name,
                               display_name=name, team=team)
        doc["included"].append(p)
        markets = ["Points",stat] if not last or mode == "alternate" else (
            ["Points","Assists",stat] if special else [stat])
        for j, market in enumerate(markets):
            item = deepcopy(original)
            item["id"] = str(9100+n*10+j)
            item["relationships"]["new_player"]["data"]["id"] = p["id"]
            future = market == stat
            a = item["attributes"]
            a.update(description="SAS" if team=="GSW" else "GSW",event_type="combo" if special else "team",
                     start_time=listed.iso(TIP+600 if future else TIP), stat_type=market, stat_display_name=market,
                     allowed_wager_types=None, line_score=1.5+n)
            doc["data"].append(item)
            if not last and n == 0 and future:
                proof.update(player=p["attributes"],quote=a)
            if last and future:
                target.update(key=item["id"],quote=a,player=p["attributes"],game=game)
                if mode == "alternate":
                    a.update(odds_type="demon",allowed_wager_types="over")
    doc["data"].extend(support)
    doc["meta"]["total_count"] = len(doc["data"])
    return doc, target, proof


@pytest.mark.parametrize("stat",[OREB,"Defensive Rebounds","Dunks"])
@pytest.mark.parametrize("mode",["single","flagged"])
@pytest.mark.parametrize("reverse",[False,True])
def test_scheduled_clock_keeps_exact_offer_and_early_lock(tmp_path,stat,mode,reverse):
    doc,t,_ = sheet(stat,mode)
    if reverse:
        doc["data"].reverse()
    audit, table = publish(tmp_path,doc,TIP-30)
    assert audit["expected"] == audit["same"] == (7 if mode=="flagged" else 5) and not audit["missing"]
    r, = [r for r in table["rows"] if r[0] == t["key"]]
    assert r[:8] == [t["key"],TIP,"207497","703","Third Forward","GSW","SAS","G"]
    assert r[9:] == [stat,"full_game",3.5,True,True,0]
    for at in [TIP,TIP+200]:
        report, closed = publish(tmp_path,doc,at)
        assert not closed["rows"] and not closed.get("ladders")
        assert report["locked_fixture"] and not report["expected"] and not report["unexpected"]


def test_same_player_alt_stays_a_single_side_alt(tmp_path):
    doc,t,_ = sheet(mode="alternate")
    audit, table = publish(tmp_path,doc,TIP-60)
    assert audit["same"] == audit["expected"] == 6
    assert not any(r[0] == t["key"] for r in table["rows"])
    packed, = list(ladders.unpack(table,TIP-1))
    kind, r = packed[1][0]
    assert r[0] == t["key"] and r[1] == TIP and r[3] == "703" and r[11:] == [3.5,True,None,0]
    assert kind == "demon" and not list(ladders.unpack(table,TIP))


@pytest.mark.parametrize("where,field,value",[
    ("quote","description","GSW"), ("quote","game_id","NBA_game_another0000"),
    ("quote","line_score",-1), ("quote","stat_display_name","Points"),
    ("quote","league_ppid","NBA1H"), ("quote","projection_type","Promo"),
    ("quote","is_live",True), ("quote","is_promo",True), ("quote","in_game",None),
    ("quote","start_time",listed.iso(TIP+599)), ("quote","start_time",listed.iso(TIP+601)),
    ("quote","start_time","2026-12-29T01:10:00.001Z"),
    ("quote","allowed_wager_types","over_unknown"), ("quote","event_type","combo"),
    ("player","ppid","NBA_player_abcdef0"), ("player","ppid","NFL_player_abcdef0"),
    ("player","name","Somebody Else"), ("player","team","POR"),
    ("player","position",""), ("player","display_name","Two + Players"),
    ("game","external_game_id","NBA_game_other"), ("game","is_live",True),
])
def test_no_approximate_or_crossed_links(tmp_path,where,field,value):
    doc,t,_ = sheet()
    t[where][field] = value
    _,table = publish(tmp_path,doc,TIP-5)
    assert all(r[0]!=t["key"] for r in table["rows"])


@pytest.mark.parametrize("case",["off","single_off","missing_team","unanchored","wrong_stat","duplicate",
                                "opponent","unconfirmed_flag","player_pair","alt_no_own","repeated_native"])
def test_needs_same_response_independent_timing(tmp_path,monkeypatch,case):
    mode = "flagged" if case in ("unconfirmed_flag","player_pair") else (
        "alternate" if case == "alt_no_own" else "single")
    doc,t,w = sheet(mode=mode)
    if case in ("off","single_off"):
        monkeypatch.setenv("SPORTS_PP_NBA_STAT_CLOCK_1229" if case=="off" else "SPORTS_PP_NBA_SINGLE_TIP","0")
    if case == "missing_team":
        doc["data"].pop(3)
    if case == "unanchored":
        doc["data"].pop(0)
    if case == "wrong_stat":
        t["quote"].update(stat_type="Dunks",stat_display_name="Dunks")
    if case == "duplicate":
        doc["data"].append(deepcopy(doc["data"][1]))
    if case == "opponent":
        w["quote"]["description"]="GSW"
    if case in ("unconfirmed_flag","alt_no_own"):
        doc["data"].pop(4)
    if case == "player_pair":
        t["player"].update(name="Third Forward + First Guard",display_name="Third Forward + First Guard")
    if case == "repeated_native":
        w["player"]["ppid"]="NBA_player_abcdef1"
    doc["meta"]["total_count"] = len(doc["data"])
    audit,table=publish(tmp_path,doc,TIP-5)
    assert all(r[0]!=t["key"] for r in table["rows"])
    assert not list(ladders.unpack(table,TIP-1))
    assert audit["missing"] or audit["duplicate"]
