"""One app player can have a provider-only standard and a linked alternate."""
from copy import deepcopy
import json

import pytest

import img_cache as cache
import img_dota
import img_esports
import img_index
import img_newsports as photos
import workspace_newsports as adapter
from offer_contracts import research_portraits
from tests.test_new_sports_images_1221 import PP, _first_page_photo, _research_item, isolated, png


def mixed(sport="cfb", platform="prizepicks"):
    standard = _research_item(sport, platform)
    row = standard["row"]
    pid = row["offer"]["player_id"]
    row["offer"]["event_id"] = f"{sport}:{platform}:104"
    standard["rec"] = adapter._bare_record(row, sport)
    alt = deepcopy(row)
    alt["link"] = {k: alt["research_log"][k] for k in ("player_id", "event_id")}
    alt["offer"].update(variant="goblin", offer_id="alt", line=7.5)
    alt["price_ladder_only"] = True
    sibling = {"row": alt, "rec": adapter._bare_record(alt, sport)}
    url = PP if platform == "prizepicks" else f"https://assets.underdogfantasy.com/player-images/{sport}/headshot.png"
    return pid, {"index": {1: standard, 2: sibling}, "images": {pid: url}}


@pytest.mark.parametrize("sport,platform", [("cfb", "prizepicks"), ("cbb", "prizepicks"), ("nhl", "underdog")])
def test_keep_exact_provider_photo_on_first_and_full_index(monkeypatch, sport, platform):
    pid, snap = mixed(sport, platform)
    url = snap["images"][pid]
    records = [i["rec"] for i in snap["index"].values()]
    official = records[1]["player"]["id"]
    # An alias under the official key must not make this a second owner.
    snap["images"][official] = url
    assert research_portraits.roster_id(sport, snap["index"][2]["row"]) is None
    before = deepcopy(snap)
    monkeypatch.setattr(img_index, "_records", lambda *_: (b"same", records, snap))
    assert _first_page_photo(monkeypatch, sport, records[0], snap) == ""
    assert not json.loads(img_index.build(None, sport)[1])["p"]
    key = ("p", sport, platform + pid.split(":")[-1])
    assert cache._SRC[key] == (url,)
    assert cache.fetch_one(key, get=lambda _: png()) == "stored"
    result = json.loads(img_index.build(None, sport)[1])
    assert set(result["p"]) == {pid}
    full = result["p"][pid][0]
    assert full.startswith(cache.url_path(key) + "?v=")
    assert _first_page_photo(monkeypatch, sport, records[0], snap) == full
    assert snap == before


@pytest.mark.parametrize("issue", [
    "team", "opponent", "start", "player", "role", "event_id", "platform", "fresh", "carried", "missing",
    "player_id", "fixture", "linked", "late", "shared", "other_app", "wrong_sport", "unowned", "conflict",
    "public_team", "public_event", "inferred", "empty", "placeholder",
])
def test_mixed_identity_requires_every_sibling_to_agree(issue):
    pid, snap = mixed()
    alt = snap["index"][2]
    row, rec = alt["row"], alt["rec"]
    # Include one good alternate in addition to the contradictory row.
    # The entire set must agree, regardless of iteration order.
    snap["index"][3] = deepcopy(alt)
    if issue in ("team", "opponent", "start", "player", "role", "event_id", "platform"):
        row["offer"][issue] = "different"
    elif issue == "fresh":
        row["quote"]["fresh"] = False
    elif issue == "carried":
        row["research_log"]["history_at"] = row["quote"]["observed_at"]
    elif issue == "missing":
        del row["research_log"]
    elif issue == "player_id":
        row["research_log"]["player_id"] = "cfb:espn:712"
    elif issue == "fixture":
        rec["event"]["id"] = row["link"]["event_id"] = row["research_log"]["event_id"] = "cfb:espn:999"
    elif issue == "linked":
        row["link"]["event_id"] = "cfb:espn:123"
    elif issue == "late":
        row["research_log"]["late_roster_at"] = row["quote"]["observed_at"]
    elif issue == "shared":
        snap["images"]["cfb:prizepicks:272"] = PP + "?v=2"
    elif issue == "other_app":
        snap["images"][pid] = "https://assets.underdogfantasy.com/player-images/cfb/headshot.png"
    elif issue == "wrong_sport":
        row["offer"]["sport"] = "cbb"
    elif issue == "unowned":
        snap["images"] = {"cfb:espn:711": PP}
    elif issue == "conflict":
        other = deepcopy(alt)
        other["row"]["research_log"]["player_id"] = other["row"]["link"]["player_id"] = "cfb:espn:712"
        other["rec"]["player"]["id"] = "cfb:espn:712"
        snap["index"][3] = other
    elif issue == "public_team":
        rec["player"]["team"] = "other"
    elif issue == "public_event":
        rec["event"]["id"] = "cfb:espn:123"
    elif issue == "inferred":
        row["inferred_roster"] = True
    elif issue == "empty":
        rec["history"]["l10"]["n"] = 0
    elif issue == "placeholder":
        snap["images"][pid] = PP.replace("First.webp", "placeholder.png")
    assert pid not in photos.sources("cfb", snap)


def _dota_board():
    from dota_player_data import PLAYER_ID, TEAM
    history = [123] + [None] * PLAYER_ID
    history[TEAM], history[PLAYER_ID] = 29, 7
    entry = {"id": 7, "team_id": 29, "rows": [history]}
    sources = {"verified": {"pp-1": "7"}, "pp": [("1", PP, True)]}
    snap = {"index": {}, "player_src": {}, "portrait_sources": sources}
    for number in ("map4", "map5"):
        rid = ("prizepicks", number)
        snap["index"][rid] = {
            "sport": "dota", "offer": {"platform": rid[0], "offer_id": number},
            "player": {"id": "pp-1", "source_id": "7", "team": "One", "name": "Player"},
        }
        snap["player_src"][rid] = {"@prizepicks:1": entry}
    snap["body"] = json.dumps({"records": list(snap["index"].values())}).encode()
    return snap


def test_dota_failed_provider_rechecks_verified_archive_on_unchanged_board(monkeypatch):
    from tests.test_dota_portrait_archive_1221 import page, owner, URL
    snap, reads = _dota_board(), []
    before = deepcopy(snap)
    monkeypatch.setattr(img_index, "_snap", lambda *_: snap)
    monkeypatch.setattr(img_index, "MIN_REBUILD_S", 0)
    monkeypatch.setattr(img_dota, "_read_archive", lambda sid: reads.append(sid) or page(owner()))
    def index():
        return json.loads(img_index.index(None, "dota", wait=True))["p"]
    assert index() == {} and not img_dota._WANT
    pp = ("p", "dota", "pp1")
    assert cache.fetch_one(pp, get=lambda _: b"") == "miss"
    assert index() == {} and list(img_dota._WANT) == [123]
    assert not reads
    img_dota.run_due()
    key = cache.dltv_key("7", URL)
    assert reads == [123] and cache._SRC[key] == (URL,)
    assert cache.fetch_one(key, get=lambda _: png()) == "stored"
    assert index()["pp-1"][0].startswith(cache.url_path(key) + "?v=")
    assert before == snap


@pytest.mark.parametrize("issue", ["old_team", "other_player", "no_team", "revoked", "conflicting_map", "stale_index"])
def test_dota_failed_provider_does_not_relax_ownership(issue):
    from dota_player_data import PLAYER_ID, TEAM
    snap = _dota_board()
    rows = json.loads(snap["body"])["records"]
    entry = snap["player_src"]["prizepicks", "map4"]["@prizepicks:1"]
    first = entry["rows"][0]
    snap["portrait_sources"]["pp"] = []
    if issue == "old_team":
        first[TEAM] = 30
    elif issue == "other_player":
        first[PLAYER_ID] = 8
    elif issue == "no_team":
        entry["team_id"] = None
    elif issue == "revoked":
        snap["portrait_sources"]["verified"] = {}
    elif issue == "conflicting_map":
        rows[1]["player"]["team"] = snap["index"]["prizepicks", "map5"]["player"]["team"] = "Two"
    elif issue == "stale_index":
        snap["index"]["prizepicks", "map5"]["player"]["team"] = "Two"
    assert img_esports.candidates("dota", snap, rows) == {}
    assert not img_dota._WANT


@pytest.mark.parametrize("sport", ["soccer", "tennis", "cfb"])
def test_image_only_refresh_uses_one_snapshot_without_regrading(monkeypatch, sport):
    if sport == "cfb":
        pid, snap = mixed()
        rows = [i["rec"] for i in snap["index"].values()]
        key, provider = ("p", sport, "prizepicks271"), pid
    else:
        pid, provider = f"{sport}:player:espn:77", f"{sport}:prizepicks:21"
        key = ("p", sport, "e77")
        rows = [{"sport": sport, "offer": {"platform": "prizepicks", "offer_id": "o"},
                 "player": {"id": pid, "name": "One", "team": "Example"}}]
        item = {"offer": {"player_id": provider, "team": "Example"},
                "research": {"identity": {"player_id": pid}}}
        snap = {"index": {("prizepicks", "o"): item}}
    body = json.dumps({"records": rows}).encode()
    snap.update(body=body, images={})
    reads, parses = [], []
    parse = img_index._snapshot_records
    monkeypatch.setattr(img_index, "_snap", lambda *_: reads.append(1) or snap)
    monkeypatch.setattr(img_index, "_snapshot_records", lambda doc: parses.append(1) or parse(doc))
    monkeypatch.setattr(img_index, "MIN_REBUILD_S", 0)
    def index():
        return json.loads(img_index.index(None, sport, wait=True))["p"]
    assert not index()
    if sport != "cfb":
        assert cache.fetch_one(key, get=lambda _: b"") == "miss"
    old_version = cache.version()
    url = PP.replace("Test", sport)
    snap["images"][provider] = url
    assert not index() and url in cache._SRC[key] and not cache.missing(key)
    snap["images"] = dict(snap["images"])
    assert not index() and len(reads) == 3 and len(parses) == 2
    assert snap["body"] is body and cache.version() == old_version
    assert cache.fetch_one(key, get=lambda src: png() if src == url else b"") == "stored"
    assert index()[pid][0].startswith(cache.url_path(key) + "?v=")
    assert len(reads) == 4 and len(parses) == 3
