"""Player-specific offer artwork survives a verified singles resolution. No upstream calls."""
from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path

import pytest

import img_cache as ic
import img_index as ix
import workspace_expansion as view
from offer_contracts import expansion_context as context
from sports import expansion_history as history, expansion_images as images, expansion_offers as offers
from tests.test_board_coverage_1212 import _Srv, boards  # noqa: F401
from tests.test_img_cache import cache, png  # noqa: F401

SEEN = "2026-11-20T01:00:00Z"
PID = "atp:player:espn:3782"
SOURCE = "tennis:prizepicks:201284"
KEY = ("p", "tennis", "pp201284")


def entry(native, identity):
    facts = dict(identity=identity, fixture_binding=context.binding(native), checked_at=SEEN,
                 event=dict(event_id=identity["event_id"], start=native["start"], status="scheduled"),
                 scope=native["scope"], games=[])
    return dict(offer=native, research=facts, rec=view._record(native, facts))


def snapshot(pictures, *items):
    index = {(it["offer"]["platform"], it["rec"]["offer"]["offer_id"]): it for it in items}
    body = json.dumps(dict(records=[it["rec"] for it in items])).encode()
    return dict(index=index, images=pictures, body=body)


@pytest.fixture
def sample(cache, monkeypatch):
    monkeypatch.setattr(ix.time, "time", lambda: datetime.fromisoformat(SEEN).timestamp())
    path = Path(__file__).parents[1] / "sports/tests/fixtures/pp_tennis_2026-11-20_wager.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    native = next(o for o in offers.prizepicks(doc, "tennis", SEEN) if o["offer_id"] == "17181654")
    # Same reviewed PP 205143 / ESPN 187510 join as tennis_player_log.
    match = dict(competition="atp", event_id="atp:espn:atp:339-2026:187510", start=native["start"],
                 status="scheduled", participants=[dict(id=PID, name="Carlos Alcaraz"), dict(name="Flavio Cobolli")])
    identity = history.resolve(native, [match])
    assert identity["player_id"] == PID and native["player_id"] == SOURCE
    assert history.resolve(native, [match, dict(match, event_id="atp:espn:atp:339-2026:187511")]) is None
    return images.from_body(doc, "tennis"), entry(native, identity)


@pytest.mark.parametrize("official", ["13:00:00", "12:30:00", "13:30:00"])
def test_exact_canonical_player_uses_the_registered_app_key(sample, boards, official):
    pictures, item = sample
    o = item["offer"]
    fixture = item["research"]["event"]
    fixture["start"] = "2026-11-20T" + official + "Z"
    boards["tennis"].update(offers=[o], built_at=SEEN, research_at=SEEN, research={view._key(o): item["research"]},
                            sources={"prizepicks": dict(ok=True, checked_at=SEEN)}, images=pictures)
    snap = view.snapshot(_Srv(), "tennis")
    rec, = json.loads(snap["body"])["records"]
    assert rec["player"]["id"] == PID and rec["scout"]["grade"] is None
    assert rec["event"]["start_utc"] == fixture["start"]
    assert rec["event"]["lock_utc"] == min(o["start"], fixture["start"])
    original = deepcopy(snap)
    assert not json.loads(ix.build(None, "tennis", snapshot=snap)[1])["p"]
    assert ic._SRC == {KEY: ("https://static.prizepicks.com/images/manual/Carlos%20Alcaraz3.png",)}
    assert ic.fetch_one(KEY, get=lambda _: png()) == "stored"
    ready = json.loads(ix.build(None, "tennis", snapshot=snap)[1])
    assert set(ready["p"]) == {PID} and ready["n"] == {"Carlos Alcaraz": PID}
    assert ready["p"][PID][0].startswith("/img/p/tennis/pp201284.webp?")
    assert ix._first_disk("tennis", [rec], snap)["p"] == ready["p"]
    assert snap == original and b"https://" not in snap["body"]


@pytest.mark.parametrize("bad", ["wrong_player", "wrong_event", "foreign", "cross_tour", "bad_competition",
                                 "role", "revision", "unbound", "wrong_player_name", "native_event",
                                 "doubles", "withdrawn", "locked", "stale", "unverified", "other_athlete",
                                 "stale_proof", "future_proof", "other_opponent", "other_start",
                                 "wrong_feed_name", "wrong_display_name", "withdrawn_match", "native_doubles",
                                 "different_level", "wrong_line", "wrong_scope", "role_display"])
def test_no_cross_fixture_or_unverified_mapping(sample, bad):
    pictures, item = sample
    o, facts, card = item["offer"], item["research"], item["rec"]
    if bad == "wrong_player":
        facts["identity"]["player_id"] = "atp:player:espn:123"
    if bad == "wrong_event":
        facts["event"]["event_id"] = "atp:espn:atp:339-2026:187511"
    if bad == "foreign":
        o["player_id"] = "soccer:prizepicks:201284"
    if bad == "cross_tour":
        card["player"]["id"] = facts["identity"]["player_id"] = "wta:player:espn:3782"
    if bad == "bad_competition":
        facts["identity"]["competition"] = "atp_challenger"
    if bad == "role":
        o["role"] = "Team"
    if bad == "revision":
        card["offer"]["revision"] = "changed"
    if bad == "unbound":
        facts.pop("fixture_binding")
    if bad == "wrong_player_name":
        card["player"]["name"] = o["opponent"]
    if bad == "native_event":
        o["event_id"] = "tennis:prizepicks:205144"
    if bad == "doubles":
        facts["doubles"] = True
    if bad == "withdrawn":
        facts["draw_withdrawn"] = True
    if bad == "locked":
        card["event"]["lock_utc"] = SEEN
    if bad == "stale":
        card["offer"]["seen_at"] = o["observed_at"] = "2026-11-20T00:50:00Z"
    if bad == "unverified":
        facts.pop("identity")
    if bad == "other_athlete":
        o["player_id"] = "tennis:prizepicks:202528"
    if bad == "stale_proof":
        facts["checked_at"] = "2026-11-20T00:40:00Z"
    if bad == "future_proof":
        facts["checked_at"] = "2026-11-20T01:00:01Z"
    if bad == "other_opponent":
        card["player"]["opponent"] = "Someone Else"
    if bad == "other_start":
        facts["event"]["start"] = "2026-11-20T15:00:01Z"
    if bad == "wrong_feed_name":
        card["player"]["feed_name"] = o["opponent"]
    if bad == "wrong_display_name":
        card["player"].update(feed_name=o["player"], name=o["opponent"])
    if bad == "withdrawn_match":
        facts["event"]["withdrawn"] = True
    if bad == "native_doubles":
        o["is_double"] = True
    if bad == "different_level":
        o["competition"] = "ITF (M)"
        facts["fixture_binding"] = context.binding(o)
    if bad == "wrong_line":
        card["offer"]["line"] += 1
    if bad == "wrong_scope":
        card["market"]["period"] = "full_game"
    if bad == "role_display":
        card["player"]["role"] = "Team"
    assert not ix._expansion_extra(snapshot(pictures, item), [card])


@pytest.mark.parametrize("url", [
    "http://static.prizepicks.com/images/manual/Carlos.png",
    "https://static.prizepicks.com/images/players/default.png",
    "https://static.prizepicks.com/images/players/silhouette.png",
    "https://static.prizepicks.com/images/manual/Player_Avatar.png",
    "https://static.prizepicks.com/images/manual/Carlos.svg",
    "https://static.prizepicks.com/images/manual/Carlos.svgz",
    "https://static.prizepicks.com/images/manual/Carlos%2esvg",
    "https://static.prizepicks.com/images/manual/Carlos.png?player=55",
    "https://static.prizepicks.com/images/teams/one.png",
    "https://www.atptour.com/-/media/alias/player-headshot/DB63?other=1",
    "https://www.atptour.com.evil.example/-/media/alias/player-headshot/DB63",
])
def test_no_unsafe_or_placeholder_art(sample, url):
    _, item = sample
    assert not ix._expansion_extra(snapshot({SOURCE: url}, item), [item["rec"]])


@pytest.mark.parametrize("conflict", ["namesake", "shared", "same_provider"])
def test_shared_names_never_choose_a_headshot(sample, conflict):
    pictures, item = sample
    other = "wta:player:espn:3782"
    source = SOURCE if conflict == "same_provider" else "tennis:prizepicks:90001"
    native = dict(item["offer"], player_id=source, offer_id="40000", event_id="tennis:prizepicks:40001")
    second = entry(native, dict(player_id=other, event_id="wta:espn:wta:25-2026:123", competition="wta"))
    if source != SOURCE:
        pictures[source] = pictures[SOURCE] if conflict == "shared" else "https://static.prizepicks.com/images/manual/Test.png"
    snap = snapshot(pictures, item, second)
    ix.build(None, "tennis", snapshot=snap)
    if conflict != "namesake":
        assert not ic._SRC
        return
    assert set(ic._SRC) == {KEY, ("p", "tennis", "pp90001")}
    assert ic.fetch_one(KEY, get=lambda _: png()) == "stored"
    ready = json.loads(ix.build(None, "tennis", snapshot=snap)[1])
    assert not ready["n"] and set(ready["p"]) == {PID}


def test_one_tour_id_with_two_feed_names_cannot_select_a_portrait(sample, monkeypatch):
    pictures, item = sample
    native = dict(item["offer"], offer_id="40001", player_id="tennis:prizepicks:90001", player="Someone Else",
                  team="Someone Else", teams=["Someone Else", item["offer"]["opponent"]])
    other = entry(native, item["research"]["identity"])
    snap = snapshot(pictures, item, other)  # Only the original listing has a picture.
    ix.build(None, "tennis", snapshot=snap)
    assert not ic._SRC
    previous = snapshot(pictures, item)
    ix.build(None, "tennis", snapshot=previous)
    assert ic.fetch_one(KEY, get=lambda _: png()) == "stored"
    body, faces = ix.build(None, "tennis", snapshot=previous)
    monkeypatch.setitem(ix._MEMO, "tennis", (id(body), (), ix.time.time(), faces))
    assert PID in ix.first(None, "tennis", [item["rec"]], previous)["p"]
    assert not ix.first(None, "tennis", [item["rec"]], snap)


@pytest.mark.parametrize("tour,level", [("atp", "atp_challenger"), ("wta", "wta125")])
def test_underdog_tour_needs_the_exact_provider_image_and_level(sample, tour, level):
    from sports.tests.test_expansion_offers import ud_tennis

    uid = "01bd4360-2bff-4dfb-984a-60215df92365"
    url = f"https://assets.underdogfantasy.com/player-images/tennis/20260123_01-{uid}.png"
    group = "ATP Challenger Test" if tour == "atp" else "WTA 125K Test"
    body = ud_tennis(home_player_id=uid, id=178, sport_group_name=group, scheduled_at="2026-11-20T15:00:00Z",
                     title="First vs Second", home_player_name="Alex First", away_player_name="Jamie Second")
    body["appearances"][0].update(player_id=uid, match_id=178)
    body["players"][0].update(id=uid, image_url=url, first_name="Alex", last_name="First")
    native, = offers.underdog(body, SEEN)
    match = dict(competition=level, event_id=f"{tour}:365scores:{level}:202:400", start=native["start"],
                 status="scheduled", participants=[dict(id=f"{tour}:player:365scores:42", name=native["player"]),
                                                    dict(name=native["opponent"])])
    item = entry(native, history.resolve(native, [match]))
    sources = images.from_body(body, "tennis")
    snap = snapshot(sources, item)
    face = ix._expansion_extra(snap, [item["rec"]])
    assert ix._candidates("tennis", item["rec"], face)[0] == (("p", "tennis", "ud" + uid), [url])
    for wrong in (url.replace(uid, "999"), url.replace("tennis/", "fifa/"),
                  url.replace(uid, "Player_Avatar"), url.replace(".png", ".svg")):
        sources[native["player_id"]] = wrong
        assert not ix._expansion_extra(snap, [item["rec"]])
    sources[native["player_id"]] = url
    native.update(tour=None, competition="ITF (M)")
    item["research"]["fixture_binding"] = context.binding(native)
    assert not ix._expansion_extra(snap, [item["rec"]])
