"""CBB binary PP offers are comparison prices, never standards, results or picks."""
import copy
import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import member, member_research, offers, price_options, quotes

AT = "2026-12-10T23:00:00+00:00"
NOW = datetime.fromisoformat(AT)
CLOCK = NOW.timestamp()
PP = wire.PP


@pytest.fixture(autouse=True)
def enable(monkeypatch):
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    monkeypatch.setenv("SCOUT_PP_LADDERS", "1")
    monkeypatch.setenv("SPORTS_CBB_PP_DOUBLES_1229", "1")


def slate(label="Double-Double", sid="155", variant="demon"):
    data = Path(__file__).parent / "fixtures" / "new_sports_1210" / "pp_cbb.json"
    b = json.loads(data.read_text(encoding="utf8"))
    b["included"].extend([
        dict(type="team", id="1877", attributes=dict(abbreviation="GC", name="Lopes", ppid="NCAAMB_team_away")),
        dict(type="team", id="1666", attributes=dict(abbreviation="MEM", name="Tigers", ppid="NCAAMB_team_home")),
        dict(type="stat_type", id=sid, attributes=dict(name=label)),
    ])
    p = copy.deepcopy(b["data"][0])
    p["id"] = "18581249"
    a = p["attributes"]
    a.update(stat_type=label, stat_display_name=label, odds_type=variant, allowed_wager_types="over",
             group_key=f"282718-{sid}-{a['game_id']}-11-false", line_score=.5)
    p["relationships"]["stat_type"]["data"]["id"] = sid
    # First in the feed must still mean last for every cap.
    b["data"].insert(0, p)
    return b


def parsed(body):
    return offers.prizepicks(body, "cbb", AT)


def compared(doc):
    return [item for item in doc.get("research_prices", {}).get("other", [])
            if item[0][wire.OFFER.index("stat")] in offers.CBB_PRICE_ONLY]


@pytest.mark.parametrize("label,sid,variant,stat", [
    ("Double-Double", "155", "demon", "double_double"),
    ("Double-Double", "155", "goblin", "double_double"),
    ("Triple-Double", "156", "demon", "triple_double"),
])
def test_comparison_only_same_primary_and_exact_current_quote(tmp_path, label, sid, variant, stat):
    b = slate(label, sid, variant)
    got = parsed(b)
    old = parsed(dict(b, data=b["data"][1:]))
    assert got["offers"] == old["offers"]
    assert got["research_prices"]["other"][:-1] == old["research_prices"]["other"]
    assert got["research_prices"]["main"] == old["research_prices"]["main"]
    assert got["excluded"] == {"alternate_line": 2}
    assert got["market_audit"]["price_ids_checked"]
    assert all(got["market_audit"][k] == 0 for k in ("price_ids_missing", "price_ids_extra", "unaccounted", "overcounted"))
    assert offers.period("cbb", label, "Full")[0] is None
    assert member.coverage("cbb", stat, "full_game") == "stat_not_graded"
    item, = compared(got)
    row, opts = wire.extra("cbb", AT, item, CLOCK+1)
    o = row["offer"]
    assert (o["stat"], o["label"], o["scope"], o["line"]) == (stat, label, "full_game", .5)
    assert (o["player_id"], o["event_id"]) == ("cbb:prizepicks:282718", "cbb:prizepicks:203827")
    assert opts[1] == [[variant, .5, 1]] and row["price_ladder_only"] and set(o["sides"]) == {"over"}
    assert row["no_forecast"] == "stat_not_graded" and not ({"forecast", "research_log", "policy", "link"} & row.keys())
    assert not wire.extra("cbb", AT, item, CLOCK+300) and not wire.extra("wnba", AT, item, CLOCK+1)
    changed = copy.deepcopy(item)
    changed[0][wire.OFFER.index("player_id")] = "cbb:prizepicks:99"
    assert not wire.extra("cbb", AT, changed, CLOCK+1)

    path = tmp_path / "cbb" / "offers.json"
    env = {member.SNAPSHOT_ENV: "1", member.switch_name("cbb"): "1"}
    member.write(path, quotes._inventory("cbb", PP, AT, got))
    now = NOW+timedelta(seconds=1)
    result = json.loads(member.board(tmp_path, "cbb", env=env, now=now)[1])
    assert item in result["research_prices"][PP]["other"]
    assert row["row_id"] not in {r["row_id"] for r in result["rows"]}
    q = dict(id=row["row_id"], side="over", line=.5, rev=o["revision"])
    assert member.validate(tmp_path, "cbb", q, env=env, now=now)[1]["problems"] == ["gone"]
    # The other primary offers and alternate prices remain. This line is withdrawn.
    at = wire.iso(CLOCK+2)
    replacement = offers.prizepicks(dict(b, data=b["data"][1:]), "cbb", at)
    member.write(path, quotes._inventory("cbb", PP, at, replacement))
    result = json.loads(member.board(tmp_path, "cbb", env=env, now=NOW+timedelta(seconds=3))[1])
    assert result["research_prices"][PP]["other"] == replacement["research_prices"]["other"]


@pytest.mark.parametrize("key,value", [
    ("odds_type", "standard"), ("allowed_wager_types", "under_or_over"), ("allowed_wager_types", None),
    ("line_score", 1.5), ("line_score", "0.5"), ("description", "ZZ"), ("projection_type", "Fantasy Score"),
    ("is_promo", True), ("in_game", True), ("is_live", True), ("status", "closed"), ("flash_sale_line_score", .5),
    ("stat_display_name", "Triple-Double"), ("league_ppid", "NBA"), ("game_id", "NCAAMB_game_other"),
    ("start_time", "2026-12-12T00:00:00Z"), ("group_key", "different"), ("event_type", "individual"),
])
def test_reject_wrong_quote_without_touching_other_prices(key, value):
    b = slate()
    b["data"][0]["attributes"][key] = value
    got = parsed(b)
    old = parsed(dict(b, data=b["data"][1:]))
    assert got["offers"] == old["offers"] and got["research_prices"] == old["research_prices"]


@pytest.mark.parametrize("field", ["stat_type", "duration", "game", "league", "projection_type", "new_player"])
def test_only_typed_links(field):
    b = slate()
    b["data"][0]["relationships"][field]["data"]["type"] = "other"
    assert not compared(parsed(b))


@pytest.mark.parametrize("kind,field,value", [
    ("new_player", "combo", True), ("new_player", "display_name", "Other Athlete"),
    ("new_player", "position", "QB"), ("new_player", "ppid", "NCAAFB_player_wrong"),
    ("game", "is_live", True), ("game", "status", "created"),
    ("team", "abbreviation", "OTHER"), ("team", "ppid", "NCAAMB_team_home"),
    ("league", "name", "WNBA"), ("projection_type", "name", "Combo"), ("duration", "name", "1H"),
])
def test_mismatched_resources(kind, field, value):
    b = slate()
    next(x for x in b["included"] if x["type"] == kind)["attributes"][field] = value
    assert not compared(parsed(b))


def test_exact_market_person_fixture_and_unique_quote_required(monkeypatch):
    assert not compared(parsed(slate("Double-Double", "156")))
    b = slate()
    assert not compared(parsed(dict(b, data=[b["data"][0], b["data"][-1]])))
    assert not compared(parsed(dict(b, data=b["data"]+[dict(b["data"][0], id="92")])))
    assert not compared(parsed(dict(b, included=b["included"] + [b["included"][-1]])))
    wrong = dict(b["included"][-1], attributes={"name":"Triple-Double"})
    assert not compared(parsed(dict(b, included=b["included"] + [wrong])))
    player = next(x for x in b["included"] if x["type"] == "new_player")
    player["relationships"]["team_data"]["data"]["id"] = "1666"
    assert not compared(parsed(b))
    monkeypatch.setenv("SCOUT_PP_LADDERS", "0")
    assert "research_prices" not in parsed(slate())


def test_opt_out_at_input_current_and_previous_capture(monkeypatch):
    b = slate()
    got = parsed(b)
    block = got["research_prices"]
    rows = [dict(offer=o, row_id=wire.rid(o)) for o in got["offers"]]
    doc = dict(sport="cbb", rows=rows, feeds={PP:dict(state="ok", at=AT)})
    price_options.attach(doc, {PP:block}, NOW, 100000)
    assert doc["research_prices"][PP]["other"] == block["other"]
    monkeypatch.setenv("SPORTS_CBB_PP_DOUBLES_1229", "0")
    off = parsed(b)
    assert off["excluded"]["unsupported_market_period"] == 1
    assert off["offers"] == got["offers"] and off["research_prices"]["other"] == block["other"][:-1]
    for sources in ({PP:block}, {}):
        new = dict(sport="cbb", rows=rows, feeds=doc["feeds"])
        price_options.attach(new, sources, NOW+timedelta(seconds=1), 100000, previous=doc)
        assert new["research_prices"][PP] == off["research_prices"]


@pytest.mark.parametrize("limit", ["LIMIT", "MAX_GROUPS", "MAX_WIRE"])
def test_no_displacement_when_ladder_caps_bind(monkeypatch, limit):
    b = slate()
    original = parsed(dict(b, data=b["data"][1:]))["research_prices"]
    if limit == "MAX_WIRE":
        monkeypatch.setattr(wire, limit, len(price_options._encode(original)))
    else:
        monkeypatch.setattr(wire.ladders if limit == "LIMIT" else wire, limit, 1)
    got = parsed(b)
    assert got["research_prices"] == original
    assert got["price_capacity"] == 1


def test_earlier_lock_retained_and_no_binary_history_reads(tmp_path, monkeypatch):
    got = parsed(slate())
    block = got["research_prices"]
    rows = [dict(offer=o, row_id=wire.rid(o)) for o in got["offers"]]
    rows[0]["source_lock"] = wire.iso(CLOCK+22)
    doc = dict(sport="cbb", rows=rows, feeds={PP:dict(state="ok", at=AT)})
    calls = []

    def histories(directory, sport, candidates, *args, **kwargs):
        calls.extend(r["offer"]["stat"] for r in candidates)

    monkeypatch.setattr(member_research, "attach", histories)
    price_options.attach(doc, {PP:block}, NOW, 100000, directory=tmp_path, seconds=2)
    assert calls == ["pra"]
    item = doc["research_prices"][PP]["other"][-1]
    row = wire.extra("cbb", AT, item, CLOCK+21)[0]
    assert row["offer"]["stat"] == "double_double" and row["source_lock"] == rows[0]["source_lock"]
    assert not wire.extra("cbb", AT, item, CLOCK+22)
    current = dict(sport="cbb", rows=rows, feeds=doc["feeds"])
    price_options.attach(current, {PP:block}, NOW+timedelta(seconds=22), 100000, previous=doc)
    assert "research_prices" not in current


def test_comparison_bytes_cannot_evict_existing_alternate_proof(tmp_path, monkeypatch):
    got = parsed(slate())
    block = got["research_prices"]
    rows = [dict(offer=o, row_id=wire.rid(o)) for o in got["offers"]]
    doc = dict(sport="cbb", rows=rows)
    first, second = block["other"]
    room = len(price_options._encode(first)) + 2 + max(400, len(price_options._encode(second))+2)

    def histories(directory, sport, candidates, *args, **kwargs):
        only, = candidates
        only["research_log"] = dict(stat="pra", scope="full_game", games=[
            ["cbb:espn:1", wire.iso(CLOCK-86400), "MEM", 12]])

    monkeypatch.setattr(member_research, "attach", histories)
    result = price_options._extras(doc, block, room, NOW, None, tmp_path, float("inf"), 7000, None)
    kept, = result
    assert kept[:2] == first[:2] and kept[2][3]["stat"] == "pra"


def test_new_sibling_lock_and_missing_current_primary_fail_closed(tmp_path, monkeypatch):
    got = parsed(slate())
    rows = [dict(offer=o, row_id=wire.rid(o)) for o in got["offers"]]
    doc = dict(sport="cbb", rows=rows, feeds={PP:dict(state="ok", at=AT)})
    block = got["research_prices"]
    rows[0]["source_lock"] = wire.iso(CLOCK+45)

    def earlier(directory, sport, candidates, *args, **kwargs):
        only, = candidates
        only["source_lock"] = wire.iso(CLOCK+12)

    monkeypatch.setattr(member_research, "attach", earlier)
    price_options.attach(doc, {PP:block}, NOW, 100000, directory=tmp_path, seconds=2)
    kept, = doc["research_prices"][PP]["other"]
    assert kept[2][2] == wire.iso(CLOCK+12)
    doc = dict(sport="cbb", rows=[], feeds=doc["feeds"])
    price_options.attach(doc, {PP:block}, NOW, 100000)
    assert doc["research_prices"][PP]["other"] == block["other"][:-1]
