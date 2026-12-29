"""Two disjoint PrizePicks IDs can identify one athlete in one listed game."""
import json
from copy import deepcopy
from types import SimpleNamespace

import pytest

from offer_contracts import new_sports_prices as wire
from sports import pp_slate
from sports.new_sports import member, offers, player_images as images, pp_period_prices as tabs, quotes
from sports.tests.test_cfb_half_team_1228 import link
from sports.tests.test_new_sports_member_1211 import on
from sports.tests.test_pp_period_prices_1226 import AT, BEFORE, NOW, chunks, source, switches  # noqa: F401

PHOTO = "https://static.prizepicks.com/images/players/Example/Player.webp"
TEAMS = {"81": ["A", "East", "Stars"]}


def find(body, kind):
    return next(r for r in body["included"] if r["type"] == kind)


def pair(sport, *, standard=True):
    period = source(sport)
    lid, _, provider = tabs.TABS[sport][:3]
    find(period, "game")["relationships"] = dict(home_team_data=link("team", "72"), away_team_data=link("team", "71"))
    player = find(period, "new_player")
    player["attributes"].update(ppid=provider + "_player_exact", market="East", team_name="Stars",
                                name="Test Player 99000", image_url=PHOTO)
    player["relationships"] = dict(league=link("league", lid), team_data=link("team", "81"))
    primary = deepcopy(period)
    lid = str(offers.PP_LEAGUES[sport])
    full = find(primary, "new_player")
    full["attributes"].update(league_id=int(lid), league=sport.upper())
    full["relationships"] = dict(league=link("league", lid), team_data=link("team", "71"))
    prop = primary["data"][0]
    prop["id"] = "700000"
    prop["attributes"].update(event_type="team", description="B")
    if standard:
        prop["attributes"].update(odds_type="standard", allowed_wager_types="under_or_over")
    for kind, ident in (("new_player", "88"), ("league", lid), ("duration", "11")):
        find(primary, kind)["id"] = ident
        prop["relationships"][kind] = link(kind, ident)
    find(primary, "league")["attributes"]["name"] = sport.upper()
    find(primary, "duration")["attributes"]["name"] = "Full"
    primary["included"].append(dict(type="team", id="71", attributes=dict(abbreviation="A", market="East", name="Stars")))
    return primary, period


def published(tmp_path, monkeypatch, sport="nhl", standard=True, *, missing=False):
    full, period = pair(sport, standard=standard)
    if missing:
        del find(period, "new_player")["attributes"]["image_url"]
    complete = deepcopy(full)
    complete["meta"] = dict(current_page=1, total_pages=1)
    seen = {(r["type"], r["id"]) for r in complete["included"]}
    complete["included"].extend(i for i in period["included"] if (i["type"], i["id"]) not in seen)
    complete["included"].append(dict(type="team", id="81", attributes=dict(abbreviation="A", market="East", name="Stars")))
    complete["data"].extend(period["data"])
    reads = []

    def read(path):
        reads.append(path)
        pp_slate.save_stream(path, chunks(complete), NOW)

    monkeypatch.setattr(quotes, "record_quote_history", lambda *a, **kw: {"state": "ok"})
    monkeypatch.setattr(quotes, "ensure_quote_history", lambda *a, **kw: None)
    result = quotes.combined(tmp_path, reader=read, clock=lambda: NOW+1)
    assert len(reads) == 1 and result["sports"][sport]["period_prices"]["prices"] == 1
    assert "image" not in (tmp_path / sport / "offers.json").read_text()
    status, raw = member.board(tmp_path, sport, env=on(sport), now=BEFORE)
    assert status == 200
    return json.loads(raw)


@pytest.mark.parametrize("sport,standard,missing", [("nhl", True, True), ("nhl", False, False), ("cfb", True, False)])
def test_retained_fixture_reuses_primary_without_duplication(tmp_path, monkeypatch, sport, standard, missing):
    doc = published(tmp_path, monkeypatch, sport, standard, missing=missing)
    src, pid = f"{sport}:prizepicks:88", f"{sport}:prizepicks:99000"
    assert doc["period_photo_refs"] == {pid: src}
    assert doc["images"] == {src: PHOTO}
    assert len(doc["rows"]) == int(standard)
    images.remember(tmp_path / sport, sport, wire.PP, pair(sport)[0])
    refreshed = json.loads(member.board(tmp_path, sport, env=on(sport), now=BEFORE)[1])
    assert refreshed == {k: v for k, v in doc.items() if k != "period_photo_refs"}


@pytest.mark.parametrize("fault", [
    "role", "market", "name", "team_name", "display_name", "ppid", "jersey_number", "combo", "league",
    "other_club", "team_ref", "league_ref", "no_label", "other_game", "other_url", "duplicate_url",
    "duplicate_external", "bad_external", "rejected", "capacity", "broken_photos"])
def test_bad_evidence_never_changes_prices(monkeypatch, fault):
    main, second = pair("nhl")
    labels = deepcopy(TEAMS)
    a, b = find(main, "new_player"), find(second, "new_player")
    if fault in ("role", "market", "name", "team_name", "display_name", "ppid", "jersey_number", "combo", "league"):
        a["attributes"]["position" if fault == "role" else fault] = "Other"
    elif fault == "other_club":
        labels["81"][2] = "Other"
    elif fault == "team_ref":
        a["relationships"]["team_data"] = link("team", "72")
    elif fault == "league_ref":
        b["relationships"]["league"] = link("league", "8")
    elif fault == "no_label":
        labels.clear()
    elif fault == "other_game":
        find(main, "game")["attributes"]["metadata"]["late"] = True
    elif fault == "other_url":
        b["attributes"]["image_url"] = PHOTO.replace("Example", "Another")
    elif fault in ("duplicate_url", "duplicate_external"):
        extra = dict(b, id="89", attributes=dict(b["attributes"]))
        if fault == "duplicate_url":
            extra["attributes"].update(ppid="NHL_player_other", image_url=PHOTO + "?x=2")
        else:
            extra["attributes"].pop("image_url")
        second["included"].append(extra)
    elif fault == "bad_external":
        a["attributes"]["ppid"] = b["attributes"]["ppid"] = "OTHER_player_exact"
    elif fault == "rejected":
        second["data"][0]["attributes"]["is_promo"] = True
    elif fault == "capacity":
        monkeypatch.setattr(wire, "MAX_PERIOD_GROUPS", 0)
    elif fault == "broken_photos":
        monkeypatch.setattr(images, "period_photos", lambda *args: 1/0)
    snap = SimpleNamespace(header={"listed": {"227": ["NHL1P", 1]}, "counts": {"227": 1}}, observed=AT,
                           league=lambda lid: second, portrait_teams=lambda: labels)
    baseline = offers.prizepicks(main, "nhl", AT)
    actual, art = deepcopy(baseline), []
    result = tabs.merge(baseline, "nhl", snap, main, offers.prizepicks)
    assert tabs.merge(actual, "nhl", snap, main, offers.prizepicks, art=art) == result
    assert not art and actual == baseline


@pytest.mark.parametrize("fault", [
    "stale", "future", "different_feed", "bad_seal", "missing_group", "missing_full", "role", "fixture",
    "changed_photo", "corrupt_proof", "budget", "periods_off", "photos_off", "lost_team_budget"])
def test_revalidate_kept_groups_and_current_url(tmp_path, monkeypatch, fault):
    if fault == "lost_team_budget":
        monkeypatch.setattr(pp_slate, "MAX_PORTRAIT_TEAMS", 1)
    doc = published(tmp_path, monkeypatch)
    directory = tmp_path / "nhl"
    at = NOW + 1
    block = doc["research_prices"][wire.PP]
    group, = block["other"]
    full = doc["rows"][0]["offer"]
    if fault == "stale":
        at = NOW + wire.LIFE
    elif fault == "future":
        at = NOW - 1
    elif fault == "different_feed":
        doc["feeds"][wire.PP]["at"] = wire.iso(NOW - 1)
    elif fault == "bad_seal":
        group[1][0] = "invalid"
    elif fault == "missing_group":
        block["other"].clear()
    elif fault == "missing_full":
        doc["rows"].clear()
    elif fault == "role":
        full["role"] = "D"
    elif fault == "fixture":
        full["event_id"] = "nhl:prizepicks:10"
    elif fault == "changed_photo":
        images._path(directory, wire.PP).write_text(json.dumps({"88": PHOTO.replace("Player", "Updated")}))
    elif fault == "corrupt_proof":
        images._path(directory, images.PERIOD_FILE).write_text("{")
    elif fault == "budget":
        monkeypatch.setattr(images, "MAX_RESPONSE", len(full["player_id"]) + len(PHOTO) + 6)
    elif fault == "periods_off":
        monkeypatch.setenv("SCOUT_PP_PERIOD_PRICES", "0")
    elif fault == "photos_off":
        monkeypatch.setenv("SPORTS_PRICE_PORTRAITS_1228", "0")
    refs = {}
    original = deepcopy(doc)
    before = images.for_board(directory, "nhl", doc["rows"])
    assert images.for_board(directory, "nhl", doc["rows"], board=doc, at=at, period_refs=refs) == before
    assert not refs and doc == original
