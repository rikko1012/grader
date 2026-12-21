"""A first-half listing without a form sample keeps its own line and can use the same game's verified portrait."""
import hashlib
import json

import pytest
import img_index as ix
import workspace_listings as lists
from tests.test_member_inventory_1213 import FIXTURE, document, rows


def board(monkeypatch, sport="nba", provider="prizepicks", mutation=None):
    r = rows()[0]
    if sport == "nfl":
        r[4:9] = ["One Player", "BUF", "MIA", "QB", "pass_yds"]
    view_id = f"{sport}:{provider}:{r[3]}"
    official = sport + ":player:espn:77"
    start = lists._iso(r[1])
    tokens = [sport, provider, *r[:9], r[10]]
    token = hashlib.sha256(json.dumps(tokens, separators=(",", ":")).encode()).hexdigest()[:24]
    ev = {"id":sport + ":espn:1", "status":"scheduled", "teams":r[5:7], "start_utc":start,"lock_utc":start}
    team = lists._team(sport, r[5])
    primary = {"event":ev, "sport":sport,
               "player":{"id":official,"name":r[4],"team_abbr":team,"team":team,"role":r[7]}}
    snap = {"gen":7, "index":{("underdog","other"):{"e":ev["id"],"start":start,"rec":json.dumps(primary).encode()}}}
    src = document(rr=[r],book=provider)
    src["books"][0]["league"] = sport
    before = lists.build(sport, snap, src, FIXTURE)
    src["research"] = dict(v=1, at=FIXTURE, league=sport, series={}, photo_ids={token:"77"})
    if mutation:
        mutation(src, primary)
    got = lists.build(sport, snap, src, FIXTURE)
    assert got["body"] == before["body"] and got["cards"] == before["cards"]
    body = json.loads(got["body"])
    assert body["records"][0]["player"]["id"] == view_id
    body["records"].append(primary)
    monkeypatch.setattr(ix,"_snap",lambda *_:dict(got,body=json.dumps(body).encode()))
    keys = []
    monkeypatch.setattr(ix.ic,"register",lambda key,urls:keys.append(key))
    monkeypatch.setattr(ix.ic,"ready",lambda key: ("ab",) if key==("p",sport,"77") else None)
    monkeypatch.setattr(ix.ic,"url_path",lambda *a:"/img/p/verified.webp")
    result = json.loads(ix.build(None,sport)[1])["p"]
    assert [k for k in keys if k[0]=="p"] == [("p",sport,"77")]
    return result.get(view_id, [""])[0]


@pytest.mark.parametrize("sport", ["nba","nfl"])
@pytest.mark.parametrize("provider", ["prizepicks","underdog"])
def test_only_the_already_loaded_photo_is_reused(monkeypatch,sport,provider):
    assert board(monkeypatch,sport,provider)=="/img/p/verified.webp"


@pytest.mark.parametrize("issue",["expired","changed-app","missing","wrong-fixture","wrong-role","wrong-team",
                                   "wrong-player","wrong-id","off","conflicting"])
def test_a_photo_candidate_cannot_bridge_a_different_identity_or_stale_history(monkeypatch,issue):
    def mutation(source, primary):
        if issue=="off":
            monkeypatch.setenv("SCOUT_PERIOD_PORTRAITS","0")
        if issue=="expired":
            source["research"]["at"]-=2400
        if issue=="changed-app":
            source["research"]["photo_ids"]={"invalid-app":"77"}
        if issue=="missing":
            source["research"].pop("photo_ids")
        if issue=="wrong-id":
            source["research"]["photo_ids"]=dict.fromkeys(source["research"]["photo_ids"],"78")
        if issue=="wrong-fixture":
            primary["event"]["id"]="nba:espn:2"
        if issue=="wrong-role":
            primary["player"]["role"]="C"
        if issue=="wrong-team":
            primary["player"]["team_abbr"]="DAL"
        if issue=="wrong-player":
            primary["player"]["name"]="Somebody else"
    if issue=="conflicting":
        # A conflict has an extra listing by construction. Exercise the exact reducer.
        ids = {}
        row = rows()[0]
        rec = {"player":{"id":"nba:prizepicks:p"},"event":{"id":"nba:espn:1"}}
        for key, code in (("a","77"),("b","78"),("c","77")):
            row[0]=key
            stamp = hashlib.sha256(lists._dump(["nba","prizepicks",*row[:9],row[10]])).hexdigest()[:24]
            lists._period_portrait(ids,"nba","prizepicks",row,rec,{stamp:code})
        assert ids == {"nba:prizepicks:p":None}
        return
    assert not board(monkeypatch,mutation=mutation)
