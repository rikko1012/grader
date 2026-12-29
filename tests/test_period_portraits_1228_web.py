"""A confirmed period sibling reads the same local photo, without registering a second key."""
import json
from copy import deepcopy
from types import SimpleNamespace

import pytest

import img_cache as cache
import img_index
import img_newsports as photos
import workspace_newsports as adapter
from offer_contracts import new_sports_prices as wire
from sports.tests.test_period_portraits_1228 import NOW, PHOTO, published, switches  # noqa: F401
from tests.test_new_sports_images_1221 import _first_page_photo, isolated, png  # noqa: F401


def snapshot(tmp_path, monkeypatch, sport="nhl", standard=True):
    doc = published(tmp_path, monkeypatch, sport, standard)
    clock = SimpleNamespace(time=lambda: NOW + 1)
    monkeypatch.setattr(adapter, "time", clock)
    monkeypatch.setattr(photos, "time", clock)
    monkeypatch.setattr(adapter.remote, "call", lambda *args, **kwargs: (doc, None))
    status, body = adapter._build(None, sport)
    assert status == 200 and b"period_photo_refs" not in body and b"static.prizepicks.com" not in body
    snap = adapter._SNAP[sport]
    assert len(snap["index"]) == 2
    return snap


@pytest.mark.parametrize("sport,standard,official", [
    ("nhl", True, False), ("cfb", True, False), ("nhl", False, False), ("cfb", True, True)])
def test_period_reuses_only_one_ready_full_game_picture(tmp_path, monkeypatch, sport, standard, official):
    snap = snapshot(tmp_path, monkeypatch, sport, standard)
    (pid, src), = snap["period_photo_refs"].items()
    main, period = list(snap["index"].values())
    assert period["rec"]["price_ladder_only"] and not period["rec"]["slip_ok"]
    if official:
        src = "cfb:espn:125"
        main["row"]["link"] = dict(player_id=src, event_id="cfb:espn:902")
        main["rec"] = adapter._bare_record(main["row"], sport)
        snap["images"][src] = cache.espn_headshot("college-football", "125")
    records = [i["rec"] for i in snap["index"].values()]
    monkeypatch.setattr(img_index, "_records", lambda *_: (b"same", records, snap))
    before = deepcopy(snap)
    assert _first_page_photo(monkeypatch, sport, period["rec"], snap) == ""
    assert not json.loads(img_index.build(None, sport)[1])["p"]
    key = ("p", sport, "".join(src.split(":")[1:]))
    assert set(cache._SRC) == {key}
    assert cache.fetch_one(key, get=lambda _: png()) == "stored"
    found = json.loads(img_index.build(None, sport)[1])["p"]
    assert set(found) == {src, pid}
    assert found[pid][0] == found[src][0] == _first_page_photo(monkeypatch, sport, period["rec"], snap)
    assert found[src][0].startswith(cache.url_path(key) + "?v=")
    assert set(cache._SRC) == {key} and snap == before


@pytest.mark.parametrize("fault", [
    "stale", "expired", "other_team", "opponent", "event_id", "role", "team_name", "player", "start",
    "scope", "link", "foreign", "shared", "removed", "inferred", "invalid", "third_owner", "disabled"])
def test_visible_player_and_fixture_must_still_agree(tmp_path, monkeypatch, fault):
    snap = snapshot(tmp_path, monkeypatch)
    (pid, src), = snap["period_photo_refs"].items()
    main, period = list(snap["index"].values())
    before = photos.sources("nhl", snap)
    assert photos.period_siblings("nhl", snap, before) == {pid: src}
    # A second agreeing offer cannot neutralize a conflict.
    snap["index"]["more"] = deepcopy(period)
    if fault == "stale":
        snap["feeds"][wire.PP]["at"] = wire.iso(NOW - wire.LIFE)
    elif fault == "expired":
        period["row"]["quote"]["expires_at"] = wire.iso(NOW)
    elif fault == "other_team":
        period["rec"]["player"]["team"] = "C"
    elif fault == "link":
        main["row"]["link"] = dict(player_id="nhl:nhl:4", event_id="nhl:nhl:70")
    elif fault == "foreign":
        snap["period_photo_refs"][pid] = "cfb:prizepicks:88"
    elif fault == "shared":
        snap["period_photo_refs"]["nhl:prizepicks:123"] = src
    elif fault == "removed":
        snap["index"] = {"period": period}
    elif fault == "inferred":
        main["row"]["inferred_roster"] = True
    elif fault == "invalid":
        snap["period_photo_refs"][pid] = []
    elif fault == "third_owner":
        snap["images"]["nhl:prizepicks:123"] = PHOTO + "?a=1"
    elif fault == "disabled":
        monkeypatch.setenv("SCOUT_PP_PERIOD_PRICES", "0")
    else:
        period["row"]["offer"][fault] = "different"
    assert not photos.period_siblings("nhl", snap, before)


def test_private_revocation_rebuilds_unchanged_public_board(tmp_path, monkeypatch):
    snap = snapshot(tmp_path, monkeypatch)
    (pid, src), = snap["period_photo_refs"].items()
    monkeypatch.setattr(img_index, "_snap", lambda *_: snap)
    monkeypatch.setattr(img_index, "MIN_REBUILD_S", 0)

    def ready():
        return json.loads(img_index.index(None, "nhl", wait=True))["p"]

    assert not ready()
    assert cache.fetch_one(("p", "nhl", "prizepicks88"), get=lambda _: png()) == "stored"
    assert set(ready()) == {src, pid}
    snap["period_photo_refs"] = {}
    period = list(snap["index"].values())[1]["rec"]
    assert _first_page_photo(monkeypatch, "nhl", period, snap) == ""
    assert set(ready()) == {src}
