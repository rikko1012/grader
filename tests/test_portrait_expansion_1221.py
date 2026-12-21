"""Existing offer reads through to cache-backed player images with no external requests."""
import json
from pathlib import Path

import pytest

import img_cache as ic
import img_index as ix
from sports import expansion_images, expansion_offers
from sports.tests import test_expansion_offers as fixtures
from tests.test_board_coverage_1212 import boards, _Srv, _offer  # noqa: F401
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


@pytest.mark.parametrize("restore", [False, True])
def test_replacement_source_after_miss_uses_only_the_same_players_new_url(cache, monkeypatch, restore):
    pid = "nfl:player:espn:57"
    key = ("p", "nfl", "57")
    old = "https://static.prizepicks.com/images/players/nfl/57.png"
    new = f"https://assets.underdogfantasy.com/player-images/nfl/20260123_01-{UID}.png"
    official = ic.espn_headshot("nfl", 57)
    rows, snap = [_rec("nfl", pid)], {"images": {pid: [old]}}
    monkeypatch.setattr(ix, "_records", lambda *args: (b"fixture", rows, snap))
    seen = []

    def get(url):
        seen.append(url)
        if url == new:
            return png(80, 80)
        raise ic.Refused("404")

    ix.build(None, "nfl")
    assert ic._next() == key and ic.fetch_one(key, get=get) == "miss"
    assert ic.missing(key) and seen == [official, old]
    # Losing an app or re-adding the same missed URL must not cause a second fetch.
    if restore:
        snap["images"] = {}
        ix.build(None, "nfl")
        assert ic._next() is None
        snap["images"] = {pid: [old]}
        ix.build(None, "nfl")
        assert ic._next() is None
    # A different verified app replaces the previous source at the next snapshot.
    snap["images"] = {pid: [new]}
    ix.build(None, "nfl")
    assert not ic.missing(key)
    assert ic._next() == key and ic.fetch_one(key, get=get) == "stored"
    assert seen == [official, old, new]
    assert json.loads(ix.build(None, "nfl")[1])["p"][pid][0].startswith("/img/p/nfl/57.webp?")


def test_fresh_exact_source_does_not_inherit_a_replaced_sources_miss(cache):
    key = ("p", "nhl", "nhl17")
    league = "https://assets.nhle.com/mugs/nhl/latest/17.png"
    roster = "https://assets.nhle.com/mugs/nhl/20262027/BOS/17.png"
    ic.register(key, [league])
    assert ic._next() == key
    assert ic.fetch_one(key, get=lambda url: b"") == "miss"
    ic.register(key, [roster, league])
    assert ic._next() == key
    calls = []
    assert ic.fetch_one(key, get=lambda url: calls.append(url) or b"") == "miss"
    assert calls == [roster]
    replacement = "https://assets.nhle.com/mugs/nhl/20262027/NYR/17.png"
    ic.register(key, [replacement, league])
    assert ic._next() == key
    assert not ic.missing(key)
    ic.register(key, [league, roster])
    assert ic.missing(key)
    assert ic._next() is None


def test_image_attempt_in_flight_cannot_hide_new_source(cache):
    key = ("p", "nfl", "57")
    first = ic.espn_headshot("nfl", 57)
    alternate = "https://static.prizepicks.com/images/players/nfl/57.png"
    ic.register(key, [first])
    assert ic._next() == key

    def change_candidates(url):
        assert url == first
        ic.register(key, [first, alternate])
        raise ic.Refused("404")

    assert ic.fetch_one(key, get=change_candidates) == "miss"
    assert ic._next() == key and not ic.missing(key)
    calls = []
    assert ic.fetch_one(key, get=lambda url: calls.append(url) or png(72, 72)) == "stored"
    assert calls == [alternate]


def test_mixed_failures_retry_only_the_due_source(cache, monkeypatch):
    from types import SimpleNamespace
    now = [1000]
    monkeypatch.setattr(ic, "time", SimpleNamespace(time=lambda: now[0]))
    key = ("p", "nfl", "57")
    first = ic.espn_headshot("nfl", 57)
    alternate = "https://static.prizepicks.com/images/players/nfl/57.png"
    ic.register(key, [first, alternate])
    assert ic._next() == key

    def fail(url):
        if url == first:
            raise ic.Refused("404")
        raise TimeoutError()

    assert ic.fetch_one(key, get=fail) == "fail"
    now[0] += ic.FAIL_S + 1
    ic.register(key, [alternate, first])
    assert ic._next() == key
    calls = []
    assert ic.fetch_one(key, get=lambda url: calls.append(url) or b"") == "miss"
    assert calls == [alternate]
    assert ic.missing(key)
    now[0] += ic.MISS_S + 1
    ic.register(key, [first, alternate])
    assert ic._next() == key
    assert ic.fetch_one(key, get=lambda url: calls.append(url) or png(72, 72)) == "stored"
    assert calls == [alternate, first]


def test_soccer_keeper_pair_exact_art_on_view_only_board(cache, monkeypatch, boards, tmp_path):
    import workspace_expansion as expansion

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
