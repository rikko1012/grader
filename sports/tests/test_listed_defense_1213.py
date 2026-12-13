"""A team, exact name and confirmed active role can disambiguate two NFL ids."""
from contextlib import closing
import json
import sqlite3
import time
import zlib

import pytest

from sports import listed, listed_research as lr, worker
from sports.tests.test_period_inventory_1213 import NOW, game_db


def offer():
    return listed.make_row("book",NOW+5000,"eid","book-pid","Byron Murphy","SEA","NYG","NT",
                           "sacks","Sacks","full_game",.5,True,True)


def same_name(db):
    db.execute("UPDATE sports_game_games SET league='nfl',home_abbr='DAL',away_abbr='SEA'")
    db.execute("UPDATE sports_game_players SET league='nfl',player_key='byron murphy',player='Byron Murphy II',"
               "athlete_id='4570040',stats=?", (json.dumps({"sacks":1}),))
    db.execute("UPDATE sports_game_games SET away_abbr='MIN' WHERE event_id='2'")
    db.execute("UPDATE sports_game_players SET player='Byron Murphy Jr.',athlete_id='4038999',"
               "stats=? WHERE event_id='2'", (json.dumps({"sacks":9}),))
    db.commit()


def test_active_matching_role_on_same_team_breaks_tie_for_logs_only(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORTS_NFL_DEFENSE_ID_1213", "1")
    with closing(game_db(tmp_path/"games.db")) as db:
        same_name(db)
        row = offer()
        proof = (("SEA","byron murphy ii","line","4570040"),)
        def check(rr, roster=proof):
            return lr.identities(db,"nfl",[rr],NOW,rosters=roster)[1].get(lr.binding("nfl",rr))
        assert check(row, ()) is None
        assert check(row) == "4570040"
        assert check(row, (("SEA","byron murphy ii","line","4038999"),)) is None
        assert check(row, (("MIN","byron murphy ii","line","4570040"),)) is None
        for idx, v in ((4,"Byron Murphy Jr."),(5,"CHI"),(7,"OLB"),(7,""),(9,"Anytime TD"),
                       (10,"first_half"),(8,"solo_tackles"),(14,True)):
            bad = list(row)
            bad[idx] = v
            assert check(bad) is None
        monkeypatch.setenv("SPORTS_NFL_DEFENSE_ID_1213", "0")
        assert check(row) is None
        monkeypatch.setenv("SPORTS_NFL_DEFENSE_ID_1213", "1")
        db.execute("UPDATE sports_game_games SET away_abbr='SEA'")
        assert check(row) is None


def roster(club="SEA", team="26", ident="4570040", name="Byron Murphy II", pos="DT"):
    person = dict(displayName=name,id=ident,position=dict(abbreviation=pos))
    return dict(team=dict(abbreviation=club,id=team),athletes=[
        dict(position="defense", items=[person]),dict(position="injuredReserveOrOut", items=[])])


@pytest.mark.parametrize("mode",["ok","aged","future","clash","transfer","injured","unrelated",
                                 "inactive_same","duplicate","swapped","trailing","damaged","empty","two"])
def test_nfl_receipt_check(tmp_path,mode):
    from sports import listed_defense as d
    p=tmp_path/"a # roster.db"
    body=roster()
    at=NOW
    if mode=="aged": at-=43200-lr.CACHE_AGE+1
    if mode=="future": at+=1
    if mode=="unrelated": body=roster(pos="CB")
    if mode=="inactive_same": body["athletes"][1]["items"].append(roster(ident="8")["athletes"][0]["items"][0])
    if mode=="swapped": body=roster(team="8")
    if mode=="empty": body["athletes"]=[]
    if mode=="injured": body["athletes"][1]["items"].append(body["athletes"][0]["items"].pop())
    if mode=="duplicate": body["athletes"].append(body["athletes"][0])
    def pack(obj):return zlib.compress(json.dumps(obj).encode())
    blob=pack(body)
    if mode=="trailing":blob+=b"x"
    if mode=="damaged":blob=blob[:-1]
    with closing(sqlite3.connect(p)) as db, db:
        db.execute("CREATE TABLE kv(bucket,name,at,data)")
        db.execute("INSERT INTO kv VALUES ('espn:roster','nfl:26',?,?)",(at,blob))
        if mode in {"clash","two","transfer"}:
            other=roster("MIN" if mode!="clash" else "SEA","16","4038999" if mode!="transfer" else "4570040",
                         "Byron Murphy Jr.","CB")
            db.execute("INSERT INTO kv VALUES ('espn:roster','nfl:16',?,?)",(at,pack(other)))
    result=d.read(p,NOW,publish_ttl=lr.CACHE_AGE)
    if mode in {"ok","two"}:
        assert result==(("SEA","byron murphy ii","line","4570040"),)
    else: assert not result


def test_refresh_before_the_publication_dead_zone_without_extending_source_age(monkeypatch):
    lg=dict(key="nba",espn=("basketball","nba"))
    durations = []
    def run(*a):
        durations.append(a[2])
        raise worker.net.HttpError(503, "https://example.com")
    monkeypatch.setenv("SPORTS_ROSTER_EARLY_1213","1")
    monkeypatch.setattr(worker.cache, "fetch", run)
    prior = {"team":{"id":"24"}}
    monkeypatch.setattr(worker.cache, "get", lambda b,n,t: prior if (b,n,t)==("espn:roster","nba:24",43200) else None)
    assert worker._espn_roster(lg, "24") == prior
    assert durations == [36000]
    with pytest.raises(worker.net.HttpError):
        worker._espn_roster(lg,"18")
    monkeypatch.setenv("SPORTS_ROSTER_EARLY_1213","0")
    with pytest.raises(worker.net.HttpError):
        worker._espn_roster(lg,"24")
    assert durations[-1] == 43200


def test_expired_roster_cannot_keep_a_derived_stat_via_the_reuse_token(tmp_path, monkeypatch):
    for flag in ("SCOUT_PERIOD_LISTINGS", "SCOUT_PP_COMBINED", "SCOUT_UD_COMBINED",
                 "SPORTS_NFL_DEFENSE_ID_1213"):
        monkeypatch.setenv(flag, "1")
    with closing(game_db(tmp_path/"games.db")) as db, db:
        same_name(db)
        db.execute("UPDATE sports_game_players SET stats=?", (json.dumps({"defensive.sacks":1}),))
        db.execute("UPDATE sports_game_players SET stats=? WHERE event_id='2'", (json.dumps({"defensive.sacks":9}),))
        db.execute("CREATE TABLE sports_game_teams(league,event_id,team_id,opp_id,stats)")
    with closing(sqlite3.connect(tmp_path/"cache.db")) as db, db:
        db.execute("CREATE TABLE kv(bucket,name,at,data)")
        db.execute("INSERT INTO kv VALUES('espn:roster','nfl:26',?,?)",
                   (NOW-43200+lr.CACHE_AGE+10, zlib.compress(json.dumps(roster()).encode())))
    root = tmp_path/"new_sports"
    root.mkdir()
    row = offer()
    listed.write(root,"nfl","underdog",dict(v=1,league="nfl",book="underdog",at=NOW,rows=[row]))
    assert lr.run(root,NOW) == {"nfl":1}
    key = lr.binding("nfl",row)
    report = json.loads((root/"listed-nfl-stats.json").read_text())
    pid, games, _ = report["series"][key]
    assert pid=="4570040" and games and {g[2] for g in games} == {1}
    assert lr.run(root,NOW+2) == {"nfl":"current"}
    assert lr.run(root,NOW+11) == {"nfl":0}
    assert key not in json.loads((root/"listed-nfl-stats.json").read_text())["series"]


def test_roster_failed_early_refresh_never_restamps_or_invents_a_result(tmp_path, monkeypatch):
    from sports import cache
    clock=[float(NOW)]
    from types import SimpleNamespace
    monkeypatch.setattr(cache,"time",SimpleNamespace(time=lambda:clock[0]))
    monkeypatch.setattr(cache.config,"CACHE_DB",tmp_path/"cache.db")
    monkeypatch.setenv("SPORTS_ROSTER_EARLY_1213","1")
    league = {"key":"nba","espn":("basketball","nba")}
    key = "nba:24"
    cache.put("espn:roster",key,{"id":"24"})
    trials=[]
    def fail(*a, **kw):
        trials.append(clock[0])
        raise worker.net.HttpError(503,"https://example.com")
    monkeypatch.setattr(worker.net,"get_json",fail)
    try:
        clock[0]=NOW+35999
        assert worker._espn_roster(league,"24")=={"id":"24"}
        assert not trials
        clock[0]=NOW+36001
        assert worker._espn_roster(league,"24")=={"id":"24"}
        assert trials == [clock[0]]
        clock[0]=NOW+43201
        with pytest.raises(worker.net.HttpError):
            worker._espn_roster(league,"24")
        assert cache.get("espn:roster",key,43200) is None
    finally:
        cache._local.con.close()
        del cache._local.con
