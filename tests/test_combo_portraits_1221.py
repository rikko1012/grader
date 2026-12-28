"""Exact two-player artwork stays separate from all single-player athlete IDs."""
import json
import time
from copy import deepcopy

import pytest
import pyvips as vips

import img_cache as ic
import img_index as ix
import workspace_listings as wl
from sports import board_images
from sports.tests.conftest import fixture
from tests.image_samples import solid
from tests.test_img_cache import cache, png
from tests.test_paired_board_1214 import source


def pair():
    return next(p for p in fixture("pp_nba.json")["included"]
                if p["type"] == "new_player" and p["attributes"].get("combo"))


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
    im = solid(400, 200, (0, 0, 0)).draw_rect([255, 0, 0], 0, 0, 70, 200, fill=True)
    im = im.draw_rect([0, 0, 255], 330, 0, 70, 200, fill=True)
    raw = im.pngsave_buffer()
    assert ic.fetch_one(key, get=lambda _: raw) == "stored"
    local = json.loads(ix.build(None, "nba")[1])["p"][source_id][0]
    assert local.startswith("/img/p/nba/duo")
    thumb = vips.Image.webpload_buffer(ic.path_of(key).read_bytes())
    assert thumb(15, 80)[0] > 210 and thumb(145, 80)[2] > 210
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
