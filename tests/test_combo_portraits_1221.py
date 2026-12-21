"""Exact two-player artwork stays separate from all single-player athlete IDs."""
import io
import json
import time
from copy import deepcopy

import pytest
from PIL import Image

import img_cache as ic
import img_index as ix
import workspace_listings as wl
from sports import board_images
from sports.tests.conftest import fixture
from tests.test_board_coverage_1212 import boards, _Srv, _offer  # noqa: F401
from tests.test_img_cache import cache, png
from tests.test_paired_board_1214 import source


def pair():
    return next(p for p in fixture("pp_nba.json")["included"]
                if p["type"] == "new_player" and p["attributes"].get("combo"))


def test_soccer_keeper_pair_exact_art_on_view_only_board(cache, monkeypatch, boards, tmp_path):
    import workspace_expansion as expansion
    from sports import expansion_images

    name = "Alfa + Beta"
    group = "CMBO_group_123456789abcdefgh"
    url = f"https://static.prizepicks.com/images/players/{group}.webp"
    attrs = dict(league_id=14, combo=True, display_name=name, ppid=group, image_url=url)
    player = dict(type="new_player", id="374983", attributes=attrs)
    body = {"included": [player]}
    pid = "soccer:prizepicks:374983"
    for invalid in (dict(ppid=group + "x"), dict(league_id=5), dict(combo=False),
                    dict(display_name="Alfa"), dict(image_url=url.replace("CMBO_group", "NFL_player"))):
        assert not expansion_images.from_body({"included": [dict(player, attributes=dict(attrs, **invalid))]}, "soccer")
    assert not expansion_images.from_body({"included": [player, dict(player, id="374984")]}, "soccer")
    assert expansion_images.remember(body, "soccer", tmp_path) == 1
    offer = _offer("soccer", "pair", player_id=pid, player=name, stat="goalie_saves_combo",
                   label="Goalie Saves (Combo)", sides={"over": {"multiplier": None}})
    doc = boards["soccer"]
    doc.update(offers=[offer], images=expansion_images.for_board(tmp_path, [offer]), research={})
    snap = expansion.snapshot(_Srv(), "soccer")
    assert b"static.prizepicks" not in snap["body"]
    records = json.loads(snap["body"])["records"]
    row, = records
    assert row["view_only"] and not row["slip_ok"] and row["player"]["id"] == pid
    monkeypatch.setattr(ix, "_records", lambda *a: (snap["body"], records, snap))
    ix.build(None, "soccer")
    key, = ic._SRC
    assert key[:2] == ("p", "soccer") and key[2].startswith("duo") and ic._SRC[key] == (url,)
    assert ic.fetch_one(key, get=lambda _: png()) == "stored"
    assert json.loads(ix.build(None, "soccer")[1])["p"][pid][0].startswith("/img/p/soccer/duo")
    row["market"]["stat"] = "saves"
    assert not json.loads(ix.build(None, "soccer")[1])["p"]
    row["market"]["stat"] = "goalie_saves_combo"
    snap["images"][pid] = "https://static.prizepicks.com/images/players/Alfa.png"
    assert not json.loads(ix.build(None, "soccer")[1])["p"]


def test_feed_pair_through_overlay_and_cache_with_both_faces(cache, monkeypatch):
    player = pair()
    data = source(time.time())
    entry = data["books"][0]
    row = entry["rows"][0]
    attributes = player["attributes"]
    row[3:6] = [player["id"], attributes["display_name"], attributes["team"]]
    row[6] = "MEM @ GSW"
    source_id = "nba:prizepicks:" + player["id"]
    pictures = board_images.Inventory("prizepicks")
    pictures.accept(player)
    before = wl.build("nba", None, data, time.time())
    entry["images"] = pictures.images("nba", [row])
    after = wl.build("nba", None, data, time.time())
    assert before["body"] == after["body"] and b"https://" not in after["body"]
    assert after["images"] == {source_id: [attributes["image_url"]]}
    records = json.loads(after["body"])["records"]
    monkeypatch.setattr(ix, "_records", lambda *a: (after["body"], records, after))
    ix.build(None, "nba")
    key, = ic._SRC
    assert key[:2] == ("p", "nba") and key[2].startswith("duo")
    assert ic._SRC[key] == (attributes["image_url"],)
    im = Image.new("RGB", (400, 200), "black")
    im.paste("red", (0, 0, 70, 200))
    im.paste("blue", (330, 0, 400, 200))
    raw = io.BytesIO()
    im.save(raw, "PNG")
    assert ic.fetch_one(key, get=lambda _: raw.getvalue()) == "stored"
    local = json.loads(ix.build(None, "nba")[1])["p"][source_id][0]
    assert local.startswith("/img/p/nba/duo")
    thumb = Image.open(ic.path_of(key)).convert("RGB")
    assert thumb.getpixel((15, 80))[0] > 210 and thumb.getpixel((145, 80))[2] > 210
    records[0]["player"]["name"] = "A single player"
    assert not json.loads(ix.build(None, "nba")[1])["p"]
    records[0]["player"]["name"] = attributes["display_name"]
    after["images"][source_id] = ["https://static.prizepicks.com/images/players/NBA/Unrelated.png"]
    assert not json.loads(ix.build(None, "nba")[1])["p"]


@pytest.mark.parametrize("change", [{"combo": False}, {"ppid": "CMBO_group_abcdefghijkl"},
                                    {"image_url": "https://static.prizepicks.com/images/players/NBA/Somebody.png"},
                                    {"display_name": "Single Player"}])
def test_pair_does_not_bind_unrelated_ids_shared_art_or_singles(change):
    player = pair()
    inv = board_images.Inventory("prizepicks")
    row = source(time.time())["books"][0]["rows"][0]
    row[3] = player["id"]
    bad = deepcopy(player)
    bad["attributes"].update(change)
    inv.accept(bad)
    assert not inv.images("nba", [row])
    inv = board_images.Inventory("prizepicks")
    inv.accept(player)
    assert not inv.images("nfl", [row])
    assert not inv.images("nba", [row[:14] + [0]])
    inv.accept(dict(player, id="777888"))
    assert not inv.images("nba", [row])
