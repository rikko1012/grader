"""Live-shaped PP/UD markets, primary inventory, and current quote rollovers."""
import copy
from datetime import datetime, timedelta
import json
from pathlib import Path

import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import current_quotes, member, offers, price_options, quotes, underdog
from sports.tests.test_new_sports_member_1211 import on


AT = "2026-12-10T03:00:00+00:00"
NOW = datetime.fromisoformat(AT)
CLOCK = NOW.timestamp()
PP = wire.PP


def source(name):
    return json.loads((Path(__file__).parent / "fixtures" / "new_sports_1210" / (name + ".json")).read_text("utf-8"))


@pytest.fixture(autouse=True)
def standalone(monkeypatch):
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    monkeypatch.setenv("SCOUT_PP_LADDERS", "1")
    for d in (member._BOARD, member._READ, current_quotes._CACHE):
        d.clear()
    yield
    for d in (member._BOARD, member._READ, current_quotes._CACHE):
        d.clear()


def capture(root, sport="nhl", body=None, secs=0):
    at = (NOW + timedelta(seconds=secs)).isoformat()
    parsed = offers.prizepicks(body if body is not None else source("pp_" + sport), sport, at)
    member.write(root / sport / "offers.json", quotes._inventory(sport, PP, at, parsed))
    return parsed


def current(root, sport="nhl", secs=1):
    status, data = member.board(root, sport, now=NOW + timedelta(seconds=secs), env=on(sport))
    assert status == 200
    return json.loads(data)


def test_cfb_real_ladder_has_only_verified_sides_and_expires(tmp_path, monkeypatch):
    parsed = capture(tmp_path, "cfb")
    assert len(parsed["offers"]) == 3 and parsed["excluded"] == {"alternate_line": 1}
    doc = current(tmp_path, "cfb")
    main = doc["research_prices"][PP]["main"]
    assert len(main) == 1 and len(doc["rows"]) == 3
    row, = [r for r in doc["rows"] if r["row_id"] in main]
    data = main[row["row_id"]]
    o = row["offer"]
    assert o["stat"] == "pass_yds" and o["line"] == 221.5
    item, = wire.public(data, o, CLOCK, CLOCK + 220)
    assert item == {"platform":PP,"line_type":"demon","line":374.5,"over":True,"under":False,
                    "seen_at":AT,"expires_at":wire.iso(CLOCK + 220)}
    assert wire.public(data, o, CLOCK + 300, CLOCK + 301) == []
    for key in ("player_id", "event_id", "stat", "scope", "revision", "team", "observed_at", "label"):
        assert not wire.public(data, dict(o, **{key:o[key]+"!"}), CLOCK, CLOCK+300)
    monkeypatch.setenv("SCOUT_PP_LADDERS", "0")
    assert not wire.public(data, o, CLOCK, CLOCK+300)
    assert "research_prices" not in offers.prizepicks(source("pp_cfb"), "cfb", AT)


@pytest.mark.parametrize("sport", ["cbb", "nhl"])
def test_alternate_only_is_not_a_standard_quote_or_a_leg(tmp_path, sport):
    parsed = capture(tmp_path, sport)
    doc = current(tmp_path, sport)
    item, = doc["research_prices"][PP]["other"]
    row, options = wire.extra(sport, AT, item, CLOCK+1)
    assert row["price_ladder_only"] and row["offer"]["variant"] == "demon"
    assert row["row_id"] not in {r["row_id"] for r in doc["rows"]}
    assert len(doc["rows"]) == len(parsed["offers"]) == 3
    assert not wire.extra(sport, AT, item, CLOCK+300)
    assert not wire.extra("cfb", AT, item, CLOCK+1)
    assert not wire.extra(sport, AT, [item[0], [options[0], [["demon", 999, 1]]], None], CLOCK+1)
    q = {"id":row["row_id"], "side":"over", "line":row["offer"]["line"], "rev":row["offer"]["revision"]}
    assert member.validate(tmp_path, sport, q, env=on(sport), now=NOW+timedelta(seconds=1))[1]["problems"] == ["gone"]
    capture(tmp_path, sport, {"data":[], "included":[]}, 5)
    assert "research_prices" not in current(tmp_path, sport, 6)


@pytest.mark.parametrize("key,value", [
    ("allowed_wager_types", ["under", "bad"]), ("game_id", "different"), ("odds_type", "other"),
    ("is_live", True), ("is_promo", True), ("group_key", "different"), ("start_time", "2026-12-12T10:00:00Z"),
    ("flash_sale_line_score", 100), ("description", "ZZZ")
])
def test_bad_pp_option_cannot_move_primary(key, value):
    body = source("pp_cfb")
    ordinary = offers.prizepicks(body, "cfb", AT)["offers"]
    body["data"][-1]["attributes"][key] = value
    parsed = offers.prizepicks(body, "cfb", AT)
    assert parsed["offers"] == ordinary and "research_prices" not in parsed


@pytest.mark.parametrize("sport", ["valorant", "cod"])
def test_esports_require_exact_named_title_and_map_range(sport):
    b = source("pp_" + sport)
    x = copy.deepcopy(b["data"][0])
    x["id"] = "additional"
    x["attributes"].update(odds_type="demon", line_score=43.5, allowed_wager_types="under_or_over")
    b["data"].append(x)
    d = offers.prizepicks(b, sport, AT)
    option, = d["research_prices"]["main"].values()
    assert option[1] == [["demon",43.5,3]]
    x["attributes"]["league_ppid"] = "OTHER"
    assert "research_prices" not in offers.prizepicks(b, sport, AT)
    x["attributes"]["league_ppid"] = b["data"][0]["attributes"]["league_ppid"]
    x["attributes"]["description"] = x["attributes"]["description"].replace("1-2", "1-3")
    assert "research_prices" not in offers.prizepicks(b, sport, AT)


@pytest.mark.parametrize("name,sport", [("ud_nhl","nhl"), ("ud_cbb","cbb"), ("ud_val","valorant")])
def test_alternate_multipliers_require_one_exact_balanced_market(name, sport):
    b = source(name)
    x = copy.deepcopy(b["over_under_lines"][0])
    x.update(id="additional", line_type="alternate", stat_value="7.5", expires_at=wire.iso(CLOCK+30))
    x["options"][0].update(payout_multiplier="2.65", over_under_line_id="additional")
    x["options"] = x["options"][:1]
    b["over_under_lines"].append(x)
    parsed = underdog.parse(b, sport, AT)
    o = parsed["offers"][0]
    opts = parsed["research_prices"]["main"][wire.rid(o)]
    item, = wire.public(opts, o, CLOCK+1, CLOCK+300)
    assert item["over_multiplier"] == 2.65 and not item["under"] and "under_multiplier" not in item
    assert not wire.public(opts, o, CLOCK+30, CLOCK+300)
    x["over_under"]["appearance_stat"]["stat"] = "different"
    assert "research_prices" not in underdog.parse(b, sport, AT)


def test_price_budget_and_verified_event_lock_survive_updated_quote(tmp_path):
    src = capture(tmp_path)["research_prices"]
    doc = member.build(tmp_path, "nhl", now=NOW, env=on("nhl"))
    group, = doc["research_prices"][PP]["other"]
    row, _ = wire.extra("nhl", AT, group, CLOCK)
    lock = wire.iso(CLOCK+25)
    log = dict(event_id="nhl:nhl:game", player_id="nhl:nhl:person", stat=row["offer"]["stat"], scope="full_game",
               games=[["nhl:nhl:before", wire.iso(CLOCK-3600), "AAA", 1.0]])
    group[2] = [wire.digest(["nhl", AT, group[0], AT, lock, log]), AT, lock, log]
    renewed = capture(tmp_path, secs=10)["research_prices"]
    def update(block, seconds):
        dst = dict(doc, feeds={PP:{"state":"ok","at":block["seen"]}})
        dst.pop("research_prices")
        price_options.attach(dst,{PP:block}, NOW + timedelta(seconds=seconds), member.MAX_BYTES, previous=doc)
        return dst.get("research_prices",{}).get(PP,{}).get("other",[])
    item, = update(renewed, 11)
    fresh, _ = wire.extra("nhl", renewed["seen"], item, CLOCK+11)
    assert fresh["research_log"] == log and fresh["quote"]["evaluated_at"] == AT
    assert fresh["source_lock"] == lock and fresh["quote"]["expires_at"] == lock
    body = source("pp_nhl")
    body["data"][-1]["attributes"]["line_score"] += 1
    changed = capture(tmp_path, body=body, secs=20)["research_prices"]
    item, = update(changed, 21)
    new, _ = wire.extra("nhl", changed["seen"], item, CLOCK+21)
    assert "research_log" not in new and new["source_lock"] == lock
    assert not update(changed, 25)
    doc.pop("research_prices")
    original = copy.deepcopy(doc)
    price_options.attach(doc, {PP:src}, NOW, len(member._canon(doc)))
    assert doc == original
