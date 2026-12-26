"""Tennis can advance between quote jobs, without refreshing another book."""
from copy import deepcopy
from datetime import datetime, timezone
import json

import pytest

from sports import tennis_current as live, expansion_board as board, pp_slate as pp, expansion_ladder as ladder
from sports.tests.test_expansion_ladder_1226 import body, doc, AT


def stamp(delta):
    return datetime.fromtimestamp(AT + delta, timezone.utc)


def publish(file, delta=240, line=3.5, *, name="TENNIS", other=False):
    part = pp._Part()
    if line is not None:
        raw = body()
        row = raw["data"][0]
        row["relationships"]["league"] = {"data":{"type":"league","id":"5"}}
        second = deepcopy(row)
        second["id"] = "34"
        second["attributes"].update(odds_type="standard", line_score=line)
        for item in (row,second):
            part.add("data",item)
        for item in raw["included"]:
            part.add("included",item)
        part.add("included",{"type":"league","id":"5","attributes":{"name":name}})
    listed = {"5":[name,part.count]} if part.count else {"7":["NBA",1]}
    if other:
        listed["600"] = ["TENNIS",1]
    pp._publish(file, {"5":part}, AT+delta, part.count+10, listed)


@pytest.fixture
def disk(tmp_path, monkeypatch):
    for name in ("SCOUT_TENNIS_CURRENT_PP","SCOUT_PP_COMBINED","SCOUT_EXPANSION_PP_LADDER"):
        monkeypatch.setenv(name,"1")
    prices = tmp_path/"combined.zip"
    monkeypatch.setattr(pp, "location", lambda:prices)
    monkeypatch.setattr(live,"_LATEST",{})
    monkeypatch.setattr(board,"_PREPARED",{})
    monkeypatch.setattr(board,"_RESEARCH_BODIES",{})
    d = doc()
    d.update(game_odds=[], built_at=stamp(150).isoformat())
    d["sources"]["underdog"] = dict(ok=True, checked_at=stamp(130).isoformat(), offers=1)
    d["offers"].append(dict(d["offers"][0],platform="underdog",offer_id="U",
                            observed_at=stamp(130).isoformat()))
    path = tmp_path/"board.json"
    path.write_text(json.dumps(d), encoding="utf8")
    def get(delta=345):
        return board._prepared(path,path.stat(),stamp(delta),"tennis")
    return path,prices,get


def test_between_jobs_replaces_exact_terms_without_retiming(disk,monkeypatch):
    path, prices, get = disk
    before = path.read_bytes()
    first = get(345)
    assert [x["platform"] for x in first["offers"]] == ["underdog"]
    publish(prices,240,line=4.5)
    d = get(346)
    assert d is get(347)
    assert d["built_at"] == first["built_at"]
    assert d["sources"]["underdog"] == first["sources"]["underdog"]
    assert d["sources"]["prizepicks"]["checked_at"] == stamp(240).isoformat()
    assert d["sources"]["prizepicks"]["received"] == 2
    assert {r["offer_id"]: r["line"] for r in d["offers"]} == {"77":2.5,"34":4.5,"U":3.5}
    assert d["offers"][-1] == first["offers"][0]
    assert get(431)["offers"] and all(r["platform"]=="prizepicks" for r in get(431)["offers"])
    with pytest.raises(ValueError,match="prices_stale"):
        get(451)
    assert path.read_bytes() == before
    monkeypatch.setenv("SCOUT_TENNIS_CURRENT_PP","0")
    assert first == get(346)


def test_same_line_advances_its_own_clock_and_ladder_only(disk):
    path, prices, get = disk
    publish(prices,200)
    old = get(225)
    publish(prices,260)
    fresh = get(290)
    assert fresh["version"] == old["version"]
    assert fresh["sources"]["prizepicks"] != old["sources"]["prizepicks"]
    p = next(p for p in board._PREPARED.values() if p["data"] is fresh)
    doc = ladder.selection(path.parent, "tennis", fresh, AT+290, current=p["ladder"])
    assert doc["linked"][0][0] == "34"
    assert doc["linked"][0][2][0][:4] == ["goblin",2.5,1,"77"]
    assert "ladder" not in fresh


def test_no_resurrection_after_complete_removal_and_bad_read(disk):
    _, prices, get = disk
    publish(prices,35,4.5)
    assert len(get(155)["offers"]) == 3
    publish(prices,75,None)
    assert [r["offer_id"] for r in get(170)["offers"]] == ["U"]
    prices.write_bytes(b"not a valid zip")
    assert [r["offer_id"] for r in get(171)["offers"]] == ["U"]
    publish(prices,40,6.5)
    assert [r["offer_id"] for r in get(172)["offers"]] == ["U"]


@pytest.mark.parametrize("case", ["unrelated","new_id","stale","future","damaged","disabled","incomplete","other_feed","over_limit"])
def test_bad_or_unproven_source_never_retimes_original(disk,monkeypatch,case):
    path, prices, get = disk
    publish(prices,{"stale":10,"future":265}.get(case,200),line=4.5,
            name="SOCCER" if case=="unrelated" else "TENNIS",other=case=="new_id")
    if case=="damaged":
        prices.write_bytes(b"short")
    if case=="disabled":
        monkeypatch.setenv("SCOUT_PP_COMBINED","0")
    if case=="over_limit":
        monkeypatch.setattr(live,"MAX_BYTES",10)
    if case in ("incomplete","other_feed"):
        d = json.loads(path.read_bytes())
        d["sources"]["prizepicks"].update({"carried":2} if case=="incomplete" else {"combined":False})
        path.write_text(json.dumps(d), encoding="utf8")
    current = get(255)
    assert current["offers"] == json.loads(path.read_bytes())["offers"]
    assert "partition" not in current["sources"]["prizepicks"]
    assert not live.partition("soccer")
