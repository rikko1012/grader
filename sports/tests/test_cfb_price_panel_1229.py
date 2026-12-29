"""Full CFB Fantasy Score comparison stays separate from every existing offer."""
from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path

import pytest

from offer_contracts import cfb_fantasy_prices as panel, new_sports_prices as wire
from sports.new_sports import cfb_price_panel, member, offers, price_options, quotes, source_counts

AT = "2026-12-11T03:00:00+00:00"
NOW = datetime.fromisoformat(AT)
CLOCK = NOW.timestamp()
PP, FIELD = wire.PP, panel.FIELD


@pytest.fixture(autouse=True)
def enabled(monkeypatch):
    for switch in ("SPORTS_CFB_PP_FANTASY_1229", "SCOUT_RESEARCH_1220", "SCOUT_PP_LADDERS"):
        monkeypatch.setenv(switch, "1")


def sample():
    b = json.loads((Path(__file__).parent / "fixtures/new_sports_1210/pp_cfb.json").read_text("utf8"))
    b["included"].extend([
        dict(type="team", id="34223", attributes=dict(abbreviation="MER", market="Mercer", name="Bears", ppid="NCAAFB_team_away")),
        dict(type="team", id="46691", attributes=dict(abbreviation="MTST", market="Montana State", name="Bobcats", ppid="NCAAFB_team_home")),
        dict(type="projection_type", id="1", attributes=dict(name=panel.TITLE)),
        dict(type="stat_type", id="14", attributes=dict(name=panel.TITLE)),
    ])
    for i, (kind, line) in enumerate((("standard", 28.5), ("goblin", 23), ("demon", 34))):
        p = deepcopy(b["data"][0])
        p["id"] = str(190001+i)
        a = p["attributes"]
        a.update(stat_type=panel.TITLE, stat_display_name=panel.TITLE, projection_type=panel.TITLE,
                 adjusted_odds=i > 0, odds_type=kind, line_score=line, group_key=f"281396-14-{a['game_id']}-11-false")
        if i:
            a["allowed_wager_types"] = "over"
        else:
            a.pop("allowed_wager_types")
        p["relationships"]["stat_type"]["data"]["id"] = "14"
        p["relationships"]["projection_type"]["data"]["id"] = "1"
        b["data"].append(p)
    return b


def capture(b):
    parsed = offers.prizepicks(b, "cfb", AT)
    audit = parsed.pop("market_audit")
    cfb_price_panel.capture(parsed, audit, b, AT)
    return parsed, audit


def current(parsed, previous=None, seconds=0):
    doc = dict(sport="cfb", rows=[dict(offer=o, row_id=wire.rid(o)) for o in parsed["offers"]],
               feeds={PP:dict(state="ok", at=AT)})
    price_options.attach(doc, {PP:parsed.get("research_prices")}, datetime.fromisoformat(wire.iso(CLOCK+seconds)),
                         100000, previous=previous)
    return doc.get("research_prices", {}).get(PP, {})


@pytest.mark.parametrize("standard", [None, "over"])
def test_capture_then_actual_member_has_zero_additional_entry_ids(tmp_path, standard):
    b = sample()
    if standard:
        b["data"][-3]["attributes"]["allowed_wager_types"] = standard
    before = offers.prizepicks(b, "cfb", AT)
    parsed, audit = capture(b)
    assert parsed["offers"] == before["offers"] and parsed["excluded"] == {"alternate_line":1,"comparison_only":3}
    assert source_counts.status(dict(audit, observed_at=AT, checked_at=CLOCK, received=7,
                                     offers=3, excluded=parsed["excluded"]))["accounted"]
    block = parsed["research_prices"]
    assert {k:v for k,v in block.items() if k != FIELD} == before["research_prices"]
    item, = block[FIELD]
    assert item[2] == [["190001","standard",28.5,standard],["190002","goblin",23,"over"],["190003","demon",34,"over"]]
    env = {member.SNAPSHOT_ENV:"1", member.switch_name("cfb"):"1"}
    member.write(tmp_path/"cfb"/"offers.json", quotes._inventory("cfb", PP, AT, parsed))
    status, content = member.board(tmp_path,"cfb",env=env,now=NOW)
    assert status == 200
    doc = json.loads(content)
    assert doc["research_prices"][PP][FIELD] == [item]
    assert len(doc["rows"]) == 3 and all(row["offer"]["label"] != panel.TITLE for row in doc["rows"])
    assert not wire.extra("cfb", AT, item, CLOCK)
    for oid, _, line, _ in item[2]:
        q = dict(id=member.row_id("cfb", PP, oid), rev="0"*64, side="over", line=line)
        assert member.validate(tmp_path,"cfb",q,env=env,now=NOW)[1]["problems"] == ["gone"]


@pytest.mark.parametrize("key,value", [
    ("stat_display_name", "Pass Yards"), ("stat_type", "Fan Points"), ("allowed_wager_types", "under_or_over"),
    ("line_score", "28.5"), ("line_score", 34), ("line_score", False), ("odds_type", "demon"),
    ("adjusted_odds", True), ("group_key", "unrelated"), ("league_ppid", "NFL"), ("in_game", True),
    ("event_type", "combo"), ("status", "live"), ("is_promo", True), ("is_live", True),
    ("description", "MTST"), ("game_id", "NCAAFB_game_2"), ("discount", True), ("flash_sale_line_score", 10),
    ("start_time", "2026-12-11T12:00:00Z"),
])
def test_bad_standard_removes_group_without_dropping_regular_prices(key, value):
    b = sample()
    b["data"][-3]["attributes"][key] = value
    got = capture(b)[0]
    assert FIELD not in got["research_prices"]
    assert got["research_prices"]["main"] and len(got["offers"]) == 3


@pytest.mark.parametrize("kind", ["new_player", "game", "league", "duration", "stat_type", "projection_type"])
def test_typed_links_required_even_on_an_alternate(kind):
    b = sample()
    b["data"][-1]["relationships"][kind]["data"]["type"] = "changed"
    assert FIELD not in capture(b)[0].get("research_prices", {})


def test_missing_anchor_duplicate_resource_bad_role_or_typed_team_rejected():
    b = sample()
    assert FIELD not in capture(dict(b, data=b["data"][1:]))[0].get("research_prices", {})
    duplicate = dict(b, included=b["included"]+[dict(b["included"][-1], attributes={"name":"NFL"})])
    assert FIELD not in capture(duplicate)[0].get("research_prices", {})
    assert FIELD not in capture(dict(b, data=b["data"]+[b["data"][-2]]))[0]["research_prices"]
    b["data"][-1]["attributes"]["allowed_wager_types"] = None
    assert FIELD not in capture(b)[0]["research_prices"]
    b = sample()
    player = next(v for v in b["included"] if v["id"]=="281396")
    for name, value in (("combo",True),("position","K"),("ppid","NFL_player_2"),("name","Other Player")):
        original = player["attributes"][name]
        player["attributes"][name] = value
        assert FIELD not in capture(b)[0].get("research_prices", {})
        player["attributes"][name] = original
    player["relationships"]["team_data"]["data"]["id"] = "34223"
    assert FIELD not in capture(b)[0]["research_prices"]


def test_standard_only_retains_earlier_lock_and_expires():
    b = sample()
    parsed, _ = capture(dict(b, data=b["data"][:-2]))
    item, = parsed["research_prices"][FIELD]
    assert item[2] == [["190001","standard",28.5,None]]
    base = dict(sport="cfb", rows=[dict(offer=parsed["offers"][0], source_lock=wire.iso(CLOCK+19))])
    assert current(parsed,base,18)[FIELD][0][0] == wire.iso(CLOCK+19)
    assert FIELD not in current(parsed,base,19)
    assert FIELD not in current(parsed,seconds=300)
    parsed["offers"][0]["revision"] = "4"*64
    assert FIELD not in current(parsed)


@pytest.mark.parametrize("switch", ["SPORTS_CFB_PP_FANTASY_1229","SCOUT_PP_LADDERS","SCOUT_RESEARCH_1220"])
def test_rollback_removes_saved_and_new_panels(monkeypatch,switch):
    parsed,_ = capture(sample())
    assert FIELD in current(parsed)
    monkeypatch.setenv(switch,"0")
    assert FIELD not in current(parsed) and FIELD not in capture(sample())[0].get("research_prices",{})


def test_non_displacement_at_capture_and_delivery_caps(monkeypatch):
    b = sample()
    parsed,_ = capture(b)
    kept = current(parsed)
    kept.pop(FIELD)
    monkeypatch.setattr(wire,"MAX_WIRE",max(300, len(price_options._encode(kept))+110))
    assert current(parsed) == kept
    assert capture(b)[0]["research_prices"] == kept
