"""A confirmed period sibling reads the same local photo, without registering a second key."""
import json
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace

import pytest

import img_cache as cache
import img_index
import img_newsports as photos
import workspace_newsports as adapter
from offer_contracts import new_sports_prices as wire
from sports.new_sports import member, player_images
from sports.tests import test_new_sports_member_1211 as fixtures
from sports.tests.test_period_portraits_1228 import BEFORE, NOW, PHOTO, published, switches  # noqa: F401
from tests.test_new_sports_images_1221 import _first_page_photo, isolated, png  # noqa: F401


def snapshot(tmp_path, monkeypatch, sport="nhl", standard=True, *, joined=False):
    doc = published(tmp_path, monkeypatch, sport, standard)
    if joined:
        monkeypatch.setattr(fixtures, "NOW", BEFORE)
        source = photos.SPORTS[sport]
        offer = doc["rows"][0]["offer"]
        identity = dict(fixtures.proof(offer), source=source, player_id=f"{sport}:{source}:125",
                        event_id=f"{sport}:{source}:902")
        fixtures.put(tmp_path, fixtures.receipt(offer, ident=identity))
        fixtures.source_ok(tmp_path, sport, BEFORE - timedelta(minutes=2))
        root = tmp_path / sport
        roster = (dict(forwards=[dict(id="125", headshot="https://assets.nhle.com/mugs/nhl/20262027/ANA/125.png")])
                  if sport == "nhl" else
                  dict(athletes=[dict(id="125", headshot=dict(href=cache.espn_headshot("college-football", "125")))]))
        player_images.remember(root, sport, "roster", roster)
        env = fixtures.on(sport)
        member.write(root / member.SNAPSHOT_NAME, member.build(tmp_path, sport, env=env, now=BEFORE))
        doc = json.loads(member.board(tmp_path, sport, env=env, now=BEFORE)[1])
        assert doc["rows"][0]["join"]["quote_fresh"] and "quote" not in doc["rows"][0]
    clock = SimpleNamespace(time=lambda: NOW + 1)
    monkeypatch.setattr(adapter, "time", clock)
    monkeypatch.setattr(photos, "time", clock)
    monkeypatch.setattr(adapter.remote, "call", lambda *args, **kwargs: (doc, None))
    status, body = adapter._build(None, sport)
    assert status == 200 and b"period_photo_refs" not in body and b"static.prizepicks.com" not in body
    snap = adapter._SNAP[sport]
    assert len(snap["index"]) == 2
    return snap


@pytest.mark.parametrize("sport", ["nhl", "cfb"])
def test_joined_primary_and_unlinked_price_share_one_ready_official_key(tmp_path, monkeypatch, sport):
    snap = snapshot(tmp_path, monkeypatch, sport, joined=True)
    (pid, src), = snap["period_photo_refs"].items()
    main, period = snap["index"].values()
    athlete = main["rec"]["player"]["id"]
    assert athlete != src and period["rec"]["player"]["id"] == pid
    assert photos.period_siblings(sport, snap, photos.sources(sport, snap)) == {pid: athlete}
    # A second full-game market uses the provider ID. Its app photo cannot
    # become a new source under either of the two display IDs.
    o = dict(main["offer"], offer_id="90288", stat="other")
    row = member._bare_row(sport, wire.rid(o), o, BEFORE)
    other = dict(row=row, offer=o, rec=adapter._bare_record(row, sport))
    snap["index"][wire.PP, row["row_id"]] = other
    records = [i["rec"] for i in snap["index"].values()]
    monkeypatch.setattr(img_index, "_records", lambda *_: (b"same", records, snap))
    assert photos.sources(sport, snap) == {athlete: [snap["images"][athlete]]}
    before = deepcopy(snap)
    assert not _first_page_photo(monkeypatch, sport, period["rec"], snap)
    assert not json.loads(img_index.build(None, sport)[1])["p"]
    key = ("p", sport, photos.SPORTS[sport] + "125")
    assert set(cache._SRC) == {key}
    assert cache.fetch_one(key, get=lambda _: png()) == "stored"
    found = json.loads(img_index.build(None, sport)[1])["p"]
    assert found[pid][0] == found[athlete][0] == _first_page_photo(monkeypatch, sport, period["rec"], snap)
    assert set(cache._SRC) == {key} and snap == before
    # Neither another app's picture nor an unrelated official key is a substitute.
    for url in (f"https://assets.underdogfantasy.com/player-images/{sport}/other.png",
                photos._league_url(sport, "126")):
        snap["images"][athlete] = url
        assert not photos.period_siblings(sport, snap, photos.sources(sport, snap))


def test_bad_join_cannot_borrow_an_official_portrait(tmp_path, monkeypatch):
    snap = snapshot(tmp_path, monkeypatch, joined=True)
    main, period = snap["index"].values()
    row = main["row"]
    sources = photos.sources("nhl", snap)
    assert photos.period_siblings("nhl", snap, sources)
    for block, name, replacement in [
        ("join", "quote_observed_at", wire.iso(NOW-1)), ("join", "quote_fresh", False),
        ("join", "expires_at", wire.iso(NOW)), ("join", "forecast_receipt_id", "unrelated"),
        ("join", "offer_revision", "unrelated"), ("identity", "proof_sha256", ""),
    ]:
        with monkeypatch.context() as patch:
            patch.setitem(row[block], name, replacement)
            assert not photos.period_siblings("nhl", snap, sources), name


@pytest.mark.parametrize("sport", ["nhl", "cfb"])
def test_event_only_link_and_conflicts_are_scoped_to_one_player(tmp_path, monkeypatch, sport):
    snap = snapshot(tmp_path, monkeypatch, sport)
    (pid, src), = snap["period_photo_refs"].items()
    main, period = snap["index"].values()
    other, target = f"{sport}:prizepicks:89", f"{sport}:prizepicks:99001"
    snap["period_photo_refs"][target] = other
    snap["images"][other] = PHOTO.replace("Player", "Second")
    for item, player in ((main, other), (period, target)):
        clone = deepcopy(item)
        clone["row"]["offer"].update(player_id=player, player="Other player")
        clone["rec"]["player"].update(id=player, key=player, name="Other player")
        snap["index"][player] = clone
    event = f"{sport}:{photos.SPORTS[sport]}:902"
    main["row"]["link"] = {"event_id": event}
    main["rec"] = adapter._bare_record(main["row"], sport)
    sources = photos.sources(sport, snap)
    assert photos.period_siblings(sport, snap, sources) == {pid: src, target: other}
    for value in (event + "1", "other:sport:123", None):
        period["row"]["link"] = {"event_id": value}
        period["rec"]["event"]["id"] = value
        assert photos.period_siblings(sport, snap, sources) == {target: other}
    period["row"]["link"] = {"player_id": f"{sport}:{photos.SPORTS[sport]}:125"}
    period["rec"] = adapter._bare_record(period["row"], sport)
    assert photos.period_siblings(sport, snap, sources) == {target: other}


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
