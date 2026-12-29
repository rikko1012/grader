"""A quote refresh can move one athlete from an app ID to a roster ID."""
from copy import deepcopy
from types import SimpleNamespace
import hashlib
import json
import threading

import pytest

import img_cache as cache
import img_index
import img_newsports as photos
import workspace_newsports as board
from tests.test_cbb_joined_portraits_1229 import NOW, stamp
from tests.test_new_sports_images_1221 import isolated, png  # noqa: F401


@pytest.fixture
def slate(monkeypatch, isolated):
    clock = SimpleNamespace(now=NOW)
    clock.time = lambda: clock.now
    monkeypatch.setattr(board, "time", clock)
    monkeypatch.setattr(photos, "time", clock)
    monkeypatch.setattr(img_index, "time", clock)
    for sport in board.NEW_SPORTS:
        monkeypatch.setenv(board.switch_name(sport), "1")
    return clock


def offer(sport, num, *, linked=False, expires=150):
    row_id = "n-" + hashlib.sha256(f"{sport}|prizepicks|{num}".encode()).hexdigest()[:24]
    o = dict(sport=sport, platform="prizepicks", offer_id=str(num), player_id=f"{sport}:prizepicks:{num}",
             player="Player " + str(num), event_id=f"{sport}:prizepicks:140", role="C", team="AAA", team_name="Aces",
             opponent="BBB", opponent_name="Bears", teams=["AAA","BBB"], match="AAA @ BBB",
             start=stamp(3600), observed_at=stamp(-20), stat="points", scope="full_game", label="Points",
             sides={"over":{"multiplier":None}}, line=1.5, revision="q"+str(num), variant="standard")
    r = dict(row_id=row_id, offer=o, no_forecast="no_forecast",
             quote=dict(fresh=True, observed_at=stamp(-20), evaluated_at=stamp(-10), expires_at=stamp(expires)))
    if linked:
        prefix = sport + ":" + photos.SPORTS[sport] + ":"
        r["link"] = dict(player_id=prefix + str(num + 500), event_id=prefix + "207")
    return r


def publish(monkeypatch, sport, rows, *, pictures=True):
    images = {v["offer"]["player_id"]: "https://static.prizepicks.com/images/players/Test/p" +
              v["offer"]["offer_id"] + ".webp" for v in rows} if pictures else {}
    doc = dict(sport=sport, schema=board.SCHEMA, built_at=stamp(-5), rows=rows,
               feeds={"prizepicks":{"state":"ok", "at":stamp(-20)}}, images=images)
    monkeypatch.setattr(board.remote, "call", lambda *a, **kw: (doc, None))
    status, body = board._build(None, sport)
    assert status == 200 and b"portrait_" not in body and b"static.prizepicks.com" not in body
    return board._SNAP[sport]


def add(sport, pid):
    key = "p", sport, "".join(pid.split(":")[1:])
    assert cache._write(key, png())
    return cache.url_path(key, cache.ready(key)[0])


def pictures(sport, *, wait=False):
    return json.loads(img_index.index(None, sport, wait=wait))["p"]


@pytest.mark.parametrize("sport", board.NEW_SPORTS)
def test_first_and_full_image_list_follow_the_published_board_inside_cache_window(monkeypatch, slate, sport):
    old = publish(monkeypatch, sport, [offer(sport, 1), offer(sport, 2)])
    original, gone = (i["rec"] for i in old["index"].values())
    first, removed = (r["player"]["id"] for r in (original, gone))
    add(sport, first)
    add(sport, removed)
    assert set(pictures(sport, wait=True)) == {first, removed}
    linked = offer(sport, 1, linked=True)
    current = linked["link"]["player_id"]
    local = add(sport, current)
    def forbidden(*args, **kwargs):
        pytest.fail("No downloads, disk discovery, profile lookups or remote board reads during publication")
    with img_index._SPORT_LOCKS[sport], monkeypatch.context() as guarded:
        for obj, attr in [(cache, "ready"), (cache, "register"), (photos.img_profiles, "lookup"),
                          (img_index, "_snap"), (img_index, "_snapshot_records")]:
            guarded.setattr(obj, attr, forbidden)
        fresh = publish(guarded, sport, [linked])
        assert pictures(sport) == {current:[local, "", "AAA"]}
        assert not img_index.first(None, sport, [original, gone], fresh)
        assert not img_index.first(None, sport, [original], old)
    current_row = next(iter(fresh["index"].values()))["rec"]
    assert img_index.first(None, sport, [current_row], fresh)["p"][current][0] == local
    assert pictures(sport, wait=True) == {current:[local, "", "AAA"]}
    assert not {first, removed} & pictures(sport).keys()


def test_identical_public_bytes_cannot_preserve_a_withdrawn_private_image(monkeypatch, slate):
    sport = "nhl"
    first = publish(monkeypatch, sport, [offer(sport, 1)])
    rec = next(iter(first["index"].values()))["rec"]
    pid = rec["player"]["id"]
    add(sport, pid)
    assert pid in pictures(sport, wait=True)
    second = publish(monkeypatch, sport, [offer(sport, 1)], pictures=False)
    assert second["body"] is first["body"]
    with img_index._SPORT_LOCKS[sport]:
        assert pictures(sport) == {}
    assert not img_index.first(None, sport, [rec], second)
    assert pictures(sport, wait=True) == {}


@pytest.mark.parametrize("change", ["price", "lock", "snapshot", "disable", "empty", "retire", "withdraw", "switch"])
def test_a_late_list_never_keeps_removed_keys(monkeypatch, slate, change):
    sport = "nhl"
    left, right = offer(sport, 1, expires=30), offer(sport, 2)
    if change == "lock":
        left["source_lock"] = stamp(15)
    snap = publish(monkeypatch, sport, [left, right])
    r, s = (i["rec"] for i in snap["index"].values())
    a, b = (q["player"]["id"] for q in (r, s))
    add(sport, a)
    add(sport, b)
    assert set(pictures(sport, wait=True)) == {a, b}
    with img_index._SPORT_LOCKS[sport]:
        if change == "price":
            slate.now += 30
        elif change == "lock":
            slate.now += 15
        elif change == "snapshot":
            slate.now += board.SNAPSHOT_MAX_AGE_S
        elif change == "disable":
            monkeypatch.delenv(board.switch_name(sport))
        elif change == "empty":
            publish(monkeypatch, sport, [])
        elif change == "retire":
            slate.now += 30
            fresh = board._retire_quotes(None, sport)
            assert fresh["portrait_gen"] != snap["portrait_gen"]
            assert set(pictures(sport)) == {b}
        elif change == "withdraw":
            board.reset()
        elif change == "switch":
            monkeypatch.setattr(board.prices, "periods_on", lambda: not snap["price_flags"][-1])
        assert a not in pictures(sport)
        assert not img_index.first(None, sport, [r], snap)


@pytest.mark.parametrize("field", ["name", "id", "team", "role", "opponent"])
def test_a_page_must_be_part_of_this_snapshot(slate, monkeypatch, field):
    snap = publish(monkeypatch, "nhl", [offer("nhl", 1)])
    rec = deepcopy(next(iter(snap["index"].values()))["rec"])
    add("nhl", rec["player"]["id"])
    assert pictures("nhl", wait=True)
    rec["player"][field] = "another"
    assert not img_index.first(None, "nhl", [rec], snap)


@pytest.mark.parametrize("failed", [False, True])
def test_an_older_build_cannot_publish_after_a_newer_roster(monkeypatch, slate, failed):
    sport = "nhl"
    current = publish(monkeypatch, sport, [offer(sport, 1)])
    a = next(iter(current["index"].values()))["rec"]["player"]["id"]
    b = offer(sport, 2)["offer"]["player_id"]
    add(sport, a)
    add(sport, b)
    building, finish = threading.Event(), threading.Event()
    real = img_index.build
    def delayed(*args, **kw):
        building.set()
        assert finish.wait(5)
        if failed:
            raise OSError("late read failed")
        return real(*args, **kw)
    monkeypatch.setattr(img_index, "build", delayed)
    outcome = []
    worker = threading.Thread(target=lambda: outcome.append(pictures(sport, wait=True)))
    worker.start()
    try:
        assert building.wait(5)
        publish(monkeypatch, sport, [offer(sport, 2)])
        assert set(pictures(sport)) == {b}
    finally:
        finish.set()
        worker.join(5)
    assert set(outcome[0]) == {b} and sport not in img_index._MEMO
    monkeypatch.setattr(img_index, "build", real)
    assert set(pictures(sport, wait=True)) == {b}


def test_retired_period_evidence_drops_the_alias_even_when_the_offer_remains_open(monkeypatch, slate):
    sport = "nhl"
    row = offer(sport, 1, linked=True)
    original = row["offer"]["player_id"]
    official = row["link"]["player_id"]
    add(sport, official)
    add(sport, original)
    snap = publish(monkeypatch, sport, [row])
    assert set(pictures(sport, wait=True)) == {official}
    evidence = next(iter(snap["index"].values()))
    snap["history_until"] = evidence["row"]["period_until"] = NOW + 10
    slate.now += 10
    assert not pictures(sport)
    fresh = board._retire_periods(None)
    assert fresh["portrait_gen"] != snap["portrait_gen"] and fresh["rows"] == 1
    with img_index._SPORT_LOCKS[sport]:
        assert set(pictures(sport)) == {original}
    assert set(pictures(sport, wait=True)) == {original}


def test_duplicate_offers_use_the_same_public_source_without_reparsing_the_board(monkeypatch, slate):
    sport = "nhl"
    first, other = offer(sport, 1, linked=True), offer(sport, 2, linked=True)
    other["offer"].update(player_id=first["offer"]["player_id"], player=first["offer"]["player"], stat="assists")
    other["link"] = deepcopy(first["link"])
    pid = first["link"]["player_id"]
    add(sport, pid)
    snap = publish(monkeypatch, sport, [first, other])
    assert len(snap["index"]) == 2 and len(img_index._roster_records(snap)) == 1
    before = deepcopy(snap)
    with monkeypatch.context() as guarded:
        guarded.setattr(img_index.json, "loads", lambda *a, **kw: pytest.fail("Reparsed the member board"))
        body = img_index.index(None, sport, wait=True)
    assert body == snap["portrait_preview"] and pid in json.loads(body)["p"]
    assert snap == before
