"""Existing offer reads through to cache-backed player images with no external requests."""
import json
from pathlib import Path

import pytest

import img_cache as ic
import img_index as ix
from sports import expansion_images, expansion_offers
from sports.tests import test_expansion_offers as fixtures
from tests.test_img_cache import cache, png

UID = "f59c7877-3b8c-4f5c-8953-01eda822391a"


def _rec(s, pid, platform="underdog"):
    return {"sport": s, "player": {"id": pid, "name": "Player"}, "offer": {"platform": platform, "offer_id": "one"}}


@pytest.mark.parametrize("sport", ["tennis", "soccer"])
def test_underdog_portrait_belongs_only_to_exact_offer(sport, tmp_path, cache, monkeypatch):
    if sport == "tennis":
        body, parse = fixtures.ud_tennis(home_player_id=UID), expansion_offers.underdog
    else:
        body, parse = fixtures.ud_soccer(), expansion_offers.underdog_soccer
    body["appearances"][0]["player_id"] = UID
    name = body["players"][0]["sport_id"].lower()
    url = f"https://assets.underdogfantasy.com/player-images/{name}/20260123_01-{UID}.png"
    body["players"][0].update(id=UID, image_url=url)
    offers = parse(body, fixtures.NOW)
    assert len(offers) == 1
    expansion_images.remember(body, sport, tmp_path)
    data = expansion_images.for_board(tmp_path, offers)
    assert parse(body, fixtures.NOW) == offers
    pid = offers[0]["player_id"]
    assert data == {pid: url}
    item = {"offer": offers[0], "research": {"identity": {"player_id": pid}}}
    snap = {"images": data, "index": {("underdog", "one"): item}}
    rows = [_rec(sport, pid)]
    monkeypatch.setattr(ix, "_records", lambda *args: (b"fixture", rows, snap))
    assert not json.loads(ix.build(None, sport)[1])["p"]
    key = ("p", sport, "ud" + UID)
    assert ic._SRC[key] == (url,)
    assert ic.fetch_one(key, get=lambda _: png()) == "stored"
    local = json.loads(ix.build(None, sport)[1])["p"][pid][0]
    assert local.startswith(f"/img/p/{sport}/ud{UID}.webp?")
    assert ic.answer(local.split("?")[0])[0] == 200
    item["research"]["identity"]["player_id"] = sport + ":underdog:42"
    assert not json.loads(ix.build(None, sport)[1])["p"]
    body["players"].append(dict(body["players"][0], id="42"))
    expansion_images.remember(body, sport, tmp_path)
    assert expansion_images.for_board(tmp_path, offers) == {}


def test_tennis_feed_accepts_only_exact_player_asset_paths(cache, monkeypatch):
    import requests
    monkeypatch.setattr(requests, "get", lambda *a, **kw: pytest.fail("No remote requests"))
    raw = (Path(__file__).parents[1] / "sports/tests/fixtures/pp_tennis_2026-11-20_wager.json").read_bytes()
    results = expansion_images.from_body(json.loads(raw), "tennis")
    assert len(results) == 8  # all eight singles players, neither pair
    for player in ("211181", "203334"):
        pid = f"tennis:prizepicks:{player}"
        url = results[pid]
        assert ic.safe_url(url) == url
        for other in (url + "?player=99", url + "/other.png", url.replace("https://", "http://")):
            assert not ic.safe_url(other)
            with pytest.raises(ic.Refused):
                ic._http_get(other)
        assert not ic.register(("p", "nba", "13"), [url])
        assert not ic.register(("t", "tennis", "13"), [url])
        assert ic.register(("p", "tennis", "pp" + player), [url])


def test_combined_fallback_keeps_both_sources_and_retries_only_new_art(cache, monkeypatch):
    pid = "soccer:player:espn:57"
    pp, ud = "soccer:prizepicks:41", "soccer:underdog:" + UID
    pp_url = "https://static.prizepicks.com/images/players/soccer/one.png"
    ud_url = f"https://assets.underdogfantasy.com/player-images/fifa/20260123_01-{UID}.png"
    rows = [_rec("soccer", pid), _rec("soccer", pid, "prizepicks")]
    snap = {"images": {}, "index": {(platform, "one"): {"offer": {"player_id": source},
             "research": {"identity": {"player_id": pid}}} for platform, source in (("underdog", ud), ("prizepicks", pp))}}
    monkeypatch.setattr(ix, "_records", lambda *args: (b"fixture", rows, snap))
    key = ("p", "soccer", "e57")
    ix.build(None, "soccer")
    assert ic.fetch_one(key, get=lambda _: b"") == "miss"
    ix.build(None, "soccer")
    assert ic.missing(key)
    snap["images"] = {pp: pp_url, ud: ud_url}
    ix.build(None, "soccer")
    assert not ic.missing(key)
    assert ic._SRC[key] == (ic.espn_headshot("soccer", 57), pp_url, ud_url)
    assert ic.fetch_one(key, get=lambda url: png() if url == ud_url else b"") == "stored"
