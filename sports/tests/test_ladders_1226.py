"""Inventory for alternate PP prices, including players without a regular offer."""
from copy import deepcopy
import json
import pytest
from history_point import ladders
from sports import listed, listed_research as research, pp_slate as pp
from sports.tests.test_period_inventory_1213 import NOW, chunks, ppdoc
from sports.tests.test_listing_continuity_1213 import base, line, send, run, PP, UD  # noqa: F401


def slate():
    doc = ppdoc()
    source = doc["data"][-1]
    for rid, kind, stat, cut, side in (
        ("p1", "goblin", "Points", 4.5, "over"),
        ("p2", "demon", "Points", 8.5, "under_or_over"),
        ("r1", "goblin", "Rebounds", 2, "over"),
        ("r2", "demon", "Rebounds", 5, "under"),
        ("bad", "demon", "Assists", 4, "over_or_draw"),
    ):
        alt = deepcopy(source)
        alt["id"] = rid
        alt["attributes"].update(odds_type=kind, stat_type="1Q " + stat, line_score=cut, allowed_wager_types=side)
        doc["data"].append(alt)
    doc["meta"]["total_count"] = len(doc["data"])
    return doc


def read_doc(root):
    return json.loads(listed._path(root, "nba", PP).read_bytes())


def test_same_response_standard_unchanged_and_alt_only_research(tmp_path):
    pp.save_stream(tmp_path/pp.FILE, chunks(slate()), NOW)
    doc = read_doc(tmp_path)
    assert len(doc["rows"]) == 1 and doc["rows"][0][0] == "new-id"
    groups = dict(ladders.unpack(doc, NOW))
    assert len(groups) == 2
    assert {r[0]: (kind, *map(bool,r[12:14])) for group in groups.values() for kind,r in group} == {
        "p1": ("goblin",True,False), "p2": ("demon",True,True),
        "r1": ("goblin",True,False), "r2": ("demon",False,True)}
    assert [r[0] for r in ladders.additional(doc, NOW)] == ["r1"]
    assert list(ladders.unpack(doc, NOW + 3600)) == []
    assert list(ladders.unpack(doc, NOW - 1)) == []
    assert list(ladders.unpack(dict(doc,book=UD), NOW)) == []


@pytest.mark.parametrize("attr", [
    {"is_live":True}, {"in_game":True}, {"status":"closed"}, {"is_promo":True},
    {"flash_sale_line_score":1.5}, {"odds_type":"mystery"}, {"allowed_wager_types":["under","bad"]},
    {"allowed_wager_types":None}, {"stat_type":"2Q Steals"}, {"start_time":listed.iso(NOW+1800)}])
def test_suspended_historical_wrong_period_and_promo_never_admitted(tmp_path,attr):
    doc = slate()
    doc["data"][-5]["attributes"].update(attr)
    pp.save_stream(tmp_path/pp.FILE,chunks(doc),NOW)
    result = read_doc(tmp_path)
    assert len(result["rows"]) == 1
    assert {r[0] for _,values in ladders.unpack(result,NOW) for _,r in values} == {"p2","r1","r2"}


def test_missing_wager_field_cannot_invent_an_over(tmp_path):
    doc = slate()
    for row in doc["data"][-5:-3]:
        del row["attributes"]["allowed_wager_types"]
    pp.save_stream(tmp_path/pp.FILE, chunks(doc), NOW)
    saved = read_doc(tmp_path)
    assert [r[0] for r in saved["rows"]] == ["new-id"]
    assert {r[0] for _,v in ladders.unpack(saved,NOW) for _,r in v} == {"r1","r2"}


def test_duplicates_and_unprovable_sides_are_not_repaired_by_order(tmp_path):
    pp.save_stream(tmp_path/pp.FILE, chunks(slate()), NOW)
    doc = read_doc(tmp_path)
    quotes = doc["ladders"][0][1]
    quotes.extend([["new-id","goblin",3.5,1], ["x","goblin",1,0], ["y","demon",7,True],
                   ["z","demon",False,1],["new-number","goblin",4.5,2]])
    assert {r[0] for _,values in ladders.unpack(doc,NOW) for _,r in values} == {"p2","r1","r2"}


def test_only_special_prices_never_fail_or_evict_regular_lists(tmp_path,monkeypatch):
    original = slate()
    monkeypatch.setattr(ladders,"LIMIT",1)
    pp.save_stream(tmp_path/pp.FILE, chunks(original), NOW)
    doc = read_doc(tmp_path)
    assert "ladders" not in doc and doc["rows"][0][0]=="new-id"
    assert doc["skipped"]["ladder_capacity"] > 0
    monkeypatch.setenv("SCOUT_PP_LADDERS","0")
    pp.save_stream(tmp_path/pp.FILE,chunks(original),NOW+1)
    assert "ladders" not in read_doc(tmp_path) and doc["rows"] == read_doc(tmp_path)["rows"]


def test_one_stat_query_regardless_of_lines_and_no_price_carried(base,monkeypatch):
    root, _ = base
    special = []
    for i in range(30):
        r = line("points")
        r[0],r[11:14] = str(i), [i + 0.5, True, None]
        special.append(("demon", r))
    doc = dict(v=1,book=PP,league="nba",rows=[],at=NOW,ladders=ladders.pack(special, []))
    listed.write(root,"nba",PP,doc)
    send(root,UD,NOW,[line("rebounds")])
    stats = {"inputs":{}}
    plan = research._prepare(root,"nba", NOW,stats,root/"unused",{})
    assert len(plan[0]) == 2 and stats["ladder_requests"] == 1
    first = run(root, NOW)
    assert first["research"]["series"][research.binding("nba",special[0][1])][0] == "77"
    send(root,PP,NOW+30,[])
    after = run(root, NOW+31)
    assert not any(b.get("ladders") for b in after["books"])
    assert b'"demon"' not in (root/"listed-nba-keys.v1").read_bytes()
