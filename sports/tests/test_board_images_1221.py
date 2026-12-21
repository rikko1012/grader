"""NBA/NFL photos stay separate from offers, price history, grade inputs and canonical identity resolution."""
import json
from contextlib import closing
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace

import pytest

from sports import adapters, api_board, board_images, cache, config, listed, pp_slate, snapshots, store, ud_slate, worker
from sports.tests import helpers as h
from sports.tests.conftest import fixture
from sports.tests.test_period_inventory_1213 import NOW, chunks, dogdoc, ppdoc, read


PID = "nba:player:espn:3134907"
UD = "https://assets.underdogfantasy.com/player-images/nfl/20261117_08-5c4a6cf6-9f61-40af-af93-425253eb0194.png"
PP = "https://static.prizepicks.com/images/players/NFL/Test_Receiver_NFL_player_e845.webp"


def test_same_ingest_publishes_two_ordered_images_without_extra_reads(monkeypatch):
    raw = {platform: fixture(name) for platform, name in [("pp", "pp_nba.json"), ("ud", "ud_nba.json")]}
    calls = []

    def feed(app):
        calls.append(app)
        return raw[app]

    monkeypatch.setattr(worker, "build_resolver", lambda *a: h.resolver())
    monkeypatch.setattr(worker, "_check_budget", lambda: None)
    monkeypatch.setattr(worker, "now_utc", lambda: h.T0)
    monkeypatch.setattr(worker.lines, "_fetch_pp", lambda lg: feed("pp"))
    monkeypatch.setattr(worker.lines, "_fetch_ud", lambda lg: feed("ud"))
    with closing(store.connect()) as con:
        store.put(con, h.event())
        worker.ingest_league(con, "nba", sources=("pp", "ud"))
        assert calls == ["pp", "ud"]
        assert all("image_url" not in json.dumps(o.to_dict()) for _, o in store.offers(con, league="nba"))
        snapshots.build(con, "nba", now="2026-10-23T21:00:00Z", history=False, results=False)
    expected_pp = next(x["attributes"]["image_url"] for x in raw["pp"]["included"] if x["type"] == "new_player")
    expected_ud = raw["ud"]["players"][0]["image_url"]
    monkeypatch.setattr(cache, "get", lambda *a, **kw: pytest.fail("member read must not access ingest cache"))
    doc = json.loads(api_board.board(SimpleNamespace(query={"league": "nba", "part": "primary"}))[1])
    assert doc["images"] == {PID: [expected_ud, expected_pp]}
    assert "image" not in json.dumps(doc["markets"])
    assert "image" not in json.dumps(doc["fc"])
    assert calls == ["pp", "ud"]


def test_conflicting_and_unresolved_offer_ids_never_supply_canonical_pictures():
    body = fixture("pp_nba.json")
    batch = adapters.pp_offers(body, config.league("nba"), h.T0, h.resolver())
    rows = [{"player_id": PID}]
    board_images.remember("nba", "prizepicks", body, batch)
    assert PID in board_images.for_board("nba", rows)
    assert board_images.for_board("nba", [{"player_id": "nba:player:espn:98"}]) == {}
    assert board_images.for_board("nfl", rows) == {}
    first = batch.records[0]
    other = replace(first, player_id="nba:player:espn:98")
    for records in ([first, other], [replace(first, offer_id="pp:other")], [replace(first, player_id=None)]):
        board_images.remember("nba", "prizepicks", body, adapters.Batch(records=records))
        assert board_images.for_board("nba", rows) == {}


@pytest.mark.parametrize("book", ["prizepicks", "underdog"])
def test_shared_art_excluded_even_for_unlisted_second_player(book):
    body = fixture("pp_nba.json" if book == "prizepicks" else "ud_nba.json")
    if book == "prizepicks":
        items = body["included"]
        first = next(x for x in items if x["type"] == "new_player")
        adapter = adapters.pp_offers
    else:
        items = body["players"]
        first = items[0]
        adapter = adapters.ud_offers
    items.append(dict(deepcopy(first), id="other"))
    batch = adapter(body, config.league("nba"), h.T0, h.resolver())
    board_images.remember("nba", book, body, batch)
    assert board_images.for_board("nba", [{"player_id": PID}]) == {}


def _pp_nfl():
    body = ppdoc()
    for item in body["included"]:
        if item["id"] == "9091":
            item["attributes"]["name"] = "NFL1Q"
        if item["id"] == "new-1":
            item["attributes"].update(name="Test Receiver", image_url=PP, league="NFL1Q")
    return body


def test_provider_only_nfl_images_are_app_scoped_and_rows_do_not_change(tmp_path):
    pp, ud = _pp_nfl(), dogdoc()
    pp_slate.save_stream(tmp_path / pp_slate.FILE, chunks(pp), NOW)
    ud["players"][0]["image_url"] = UD
    ud_slate.save_stream(tmp_path / ud_slate.FILE, chunks(ud), NOW)
    books = read(tmp_path, "nfl")["books"]
    assert books[0].pop("images") == {"nfl:prizepicks:new-1": [PP]}
    assert books[1].pop("images") == {"nfl:underdog:p": [UD]}
    assert not any(b.get("images") for b in read(tmp_path, "nba")["books"])
    for item in pp["included"]:
        item["attributes"].pop("image_url", None)
    ud["players"][0].pop("image_url")
    pp_slate.save_stream(tmp_path / pp_slate.FILE, chunks(pp), NOW)
    ud_slate.save_stream(tmp_path / ud_slate.FILE, chunks(ud), NOW)
    assert read(tmp_path, "nfl")["books"] == books


@pytest.mark.parametrize("url", [
    "https://static.prizepicks.com/images/players/placeholder.png",
    "https://static.prizepicks.com/images/teams/nfl.png",
    "https://static.prizepicks.com/images/players/NBA/Other_Player.webp",
    "https://static.prizepicks.com/images/manual/Some_Team.webp",
    "https://static.prizepicks.com/images/players/nfl/Jersey-19.webp",
    "https://static.prizepicks.com@other.example/images/players/portrait.png",
    "https://static.prizepicks.com/images/players/../teams/72.webp",
    "http://static.prizepicks.com/images/players/nfl/Player.png",
])
def test_bad_provider_photo_does_not_withhold_a_line(tmp_path, url):
    body = _pp_nfl()
    next(x for x in body["included"] if x["id"] == "new-1")["attributes"]["image_url"] = url
    pp_slate.save_stream(tmp_path / pp_slate.FILE, chunks(body), NOW)
    book = read(tmp_path, "nfl")["books"][0]
    assert len(book["rows"]) == 1 and "images" not in book


def test_nba_inventory_keeps_exact_id_and_excludes_combos(tmp_path):
    body = ppdoc()
    player = next(x for x in body["included"] if x["id"] == "new-1")["attributes"]
    url = PP.replace("NFL", "NBA")
    player.update(league="NBA1Q", image_url=url)
    pp_slate.save_stream(tmp_path / pp_slate.FILE, chunks(body), NOW)
    assert read(tmp_path, "nba")["books"][0]["images"] == {"nba:prizepicks:new-1": [url]}
    player["combo"] = True
    pp_slate.save_stream(tmp_path / pp_slate.FILE, chunks(body), NOW)
    assert "images" not in read(tmp_path, "nba")["books"][0]


def test_inventory_limit_drops_art_before_any_row(tmp_path, monkeypatch):
    doc = {"league": "nfl", "book": "prizepicks", "v": 1, "at": NOW, "rows": [[1]]}
    monkeypatch.setattr(listed, "MAX_BYTES", len(json.dumps(doc)))
    listed.write(tmp_path, "nfl", "prizepicks", dict(doc, images={"nfl:prizepicks:8": [PP]}))
    assert read(tmp_path, "nfl")["books"] == [doc]


def test_malformed_unrelated_photo_cannot_drop_valid_player_images():
    body = fixture("pp_nba.json")
    batch = adapters.pp_offers(body, config.league("nba"), h.T0, h.resolver())
    body["included"].append({"type": "new_player", "id": "extra", "attributes": {"image_url": {}}})
    board_images.remember("nba", "prizepicks", body, batch)
    assert PID in board_images.for_board("nba", [{"player_id": PID}])


@pytest.mark.parametrize("book", ["underdog", "prizepicks"])
def test_espn_for_ungraded_rows_requires_identical_league_provider_player_and_game(book):
    if book == "underdog":
        body = fixture("ud_nba.json")
        first = body["players"][0]
        first.pop("image_url", None)
        game = body["appearances"][0]["match_id"]
        adapter = adapters.ud_offers
    else:
        body = fixture("pp_nba.json")
        first = next(p for p in body["included"] if p["type"] == "new_player")
        first["attributes"].pop("image_url", None)
        game = body["data"][0]["relationships"]["game"]["data"]["id"]
        adapter = adapters.pp_offers
    batch = adapter(body, config.league("nba"), h.T0, h.resolver())
    board_images.remember("nba", book, body, batch)
    inv = board_images.Inventory(book)
    inv.accept(first)
    row = [None, None, str(game), first["id"]] + [None] * 10 + [0]
    expected = {f"nba:{book}:{first['id']}": ["https://a.espncdn.com/i/headshots/nba/players/full/3134907.png"]}
    assert inv.images("nba", [row]) == expected
    assert inv.images("nfl", [row]) == {}
    assert inv.images("nba", [row[:14] + [1]]) == {}
    assert inv.images("nba", [row[:2] + ["other"] + row[3:]]) == {}
    assert inv.images("nba", [row[:3] + ["other"] + row[4:]]) == {}
    assert inv.images("nba", [row, row[:2] + ["other"] + row[3:]]) == {}
    inv.accept(first)
    assert inv.images("nba", [row]) == {}


def test_manual_name_with_spaces_can_supply_exact_fallback_only():
    url = "https://static.prizepicks.com/images/manual/Test Receiver2.png"
    assert board_images._portrait("nfl", "prizepicks", {"image_url": url, "name": "Test Receiver"}) == url
    assert not board_images._portrait("nfl", "prizepicks", {"image_url": url, "name": "Test Receiver Jr"})


def test_manual_name_retains_the_letter_under_a_diacritic():
    url = "https://static.prizepicks.com/images/manual/Nikola_Vucevic.png"
    assert board_images._portrait("nba", "prizepicks", {"image_url": url, "name": "Nikola Vučević"}) == url
    assert not board_images._portrait("nba", "prizepicks", {"image_url": url, "name": "Nikola Vuevi"})
    inv = board_images.Inventory("prizepicks")
    for pid, name in (("355177", "Nikola Vučević"), ("355178", "Another Player")):
        inv.accept({"id": pid, "attributes": {"league": "NBA", "name": name, "image_url": url}})
    assert inv.owner[url] is None
