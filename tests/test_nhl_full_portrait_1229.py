"""A full-game PrizePicks quote and a separately graded stat can use one NHL file."""
from copy import deepcopy
import json

import pytest

import img_cache as cache
import img_index
import img_newsports as photos
import workspace_newsports as adapter
from offer_contracts import new_sports_prices as wire
from sports.new_sports import member
from sports.tests.test_period_portraits_1228 import BEFORE, NOW, switches  # noqa: F401
from tests.test_new_sports_images_1221 import _first_page_photo, isolated, png  # noqa: F401
from tests.test_period_portraits_1228_web import snapshot


def pair(tmp_path, mp, *, ladder=True):
    snap = snapshot(tmp_path, mp, joined=True)
    main, _ = snap["index"].values()
    offer = dict(main["offer"], offer_id="90300", stat="points", label="Points")
    row = member._bare_row("nhl", wire.rid(offer), offer, BEFORE)
    if ladder:
        row.update(price_ladder_only=True, no_forecast="stat_not_graded")
    else:
        row["quote"]["missing_reason"] = "refresh_pending"
    sibling = dict(row=row, offer=row["offer"], rec=adapter._bare_record(row, "nhl"))
    snap["index"][wire.PP, row["row_id"]] = sibling
    return snap, main, sibling


@pytest.mark.parametrize("ladder", [True, False])
def test_current_nhl_sibling_uses_one_ready_file(tmp_path, monkeypatch, ladder):
    snap, main, target = pair(tmp_path, monkeypatch, ladder=ladder)
    records = [item["rec"] for item in snap["index"].values()]
    who = main["rec"]["player"]["id"]
    pp = target["rec"]["player"]["id"]
    assert pp != who
    before = deepcopy(snap)
    monkeypatch.setattr(img_index, "_records", lambda *_: (b"same", records, snap))
    assert photos.nhl_siblings(snap, photos.sources("nhl", snap)) == {pp: who}
    assert not _first_page_photo(monkeypatch, "nhl", target["rec"], snap)
    assert not json.loads(img_index.build(None, "nhl")[1])["p"]
    key = ("p", "nhl", "nhl125")
    assert set(cache._SRC) == {key}
    assert cache.fetch_one(key, get=lambda _: png()) == "stored"
    found = json.loads(img_index.build(None, "nhl")[1])["p"]
    assert found[pp][0] == found[who][0] == _first_page_photo(monkeypatch, "nhl", target["rec"], snap)
    assert snap == before and set(cache._SRC) == {key}
    assert not target["rec"]["slip_ok"]
    snap["feeds"][wire.PP]["at"] = wire.iso(NOW - wire.LIFE)
    assert pp not in json.loads(img_index.build(None, "nhl")[1])["p"]


@pytest.mark.parametrize("issue", [
    "game", "name", "club", "opponent", "role", "team_list", "start", "scope",
    "receipt", "observed", "fresh", "revision", "expires", "line", "lock", "id",
    "stat", "platform", "source", "digest", "inferred", "art", "official", "event",
    "withdrawn", "conflict", "wrong_photo", "missing_forecast", "bad_quote", "different_app_id",
])
def test_weak_or_inconsistent_proof_keeps_initials(tmp_path, monkeypatch, issue):
    snap, main, target = pair(tmp_path, monkeypatch)
    o, row, r = target["offer"], main["row"], target["rec"]
    who = main["rec"]["player"]["id"]
    extra = photos.sources("nhl", snap)
    assert photos.nhl_siblings(snap, extra)
    if issue == "game":
        o["event_id"] = r["event"]["id"] = "nhl:prizepicks:441"
    elif issue == "name":
        o["player"] = r["player"]["name"] = "Other Skater"
    elif issue == "club":
        o["team"] = r["player"]["team"] = "Other"
    elif issue == "opponent":
        r["player"]["opponent"] = "Other"
    elif issue == "role":
        o["role"] = r["player"]["role"] = "Other"
    elif issue == "team_list":
        o["teams"] = []
    elif issue == "start":
        o["start"] = r["event"]["start_utc"] = wire.iso(NOW + 641)
    elif issue == "scope":
        o["scope"] = r["market"]["period"] = "first_period"
    elif issue == "receipt":
        row["join"]["forecast_receipt_id"] = "wrong"
    elif issue == "observed":
        row["join"]["quote_observed_at"] = wire.iso(NOW - 35)
    elif issue == "fresh":
        row["join"]["quote_fresh"] = False
    elif issue == "revision":
        r["offer"]["revision"] = "other"
    elif issue == "expires":
        row["join"]["expires_at"] = wire.iso(NOW)
    elif issue == "line":
        r["offer"]["line"] = 81.5
    elif issue == "lock":
        r["event"]["lock_utc"] = wire.iso(NOW)
    elif issue == "id":
        r["offer"]["offer_id"] = "new"
    elif issue == "stat":
        r["market"]["stat"] = "other"
    elif issue == "platform":
        r["offer"]["platform"] = "underdog"
    elif issue == "source":
        row["identity"]["source"] = "espn"
    elif issue == "digest":
        row["identity"]["proof_sha256"] = ""
    elif issue == "inferred":
        row["inferred_roster"] = True
    elif issue == "art":
        snap["images"][who] = "https://static.prizepicks.com/images/players/NHL/A.webp"
    elif issue == "official":
        target["row"]["research_log"] = dict(player_id="nhl:nhl:84")
    elif issue == "event":
        target["row"]["research_log"] = dict(event_id="nhl:nhl:84")
    elif issue == "withdrawn":
        snap["feeds"][wire.PP]["state"] = "stale"
    elif issue == "conflict":
        other = deepcopy(main)
        other["row"]["identity"]["player_id"] = other["rec"]["player"]["id"] = "nhl:nhl:716"
        snap["index"][wire.PP, "other"] = other
    elif issue == "wrong_photo":
        snap["images"][who] = "https://assets.nhle.com/mugs/nhl/20262027/ANA/553.png"
    elif issue == "missing_forecast":
        del row["forecast"]
    elif issue == "bad_quote":
        target["row"]["quote"]["fresh"] = False
    elif issue == "different_app_id":
        o["player_id"] = r["player"]["id"] = "nhl:prizepicks:489"
    assert not photos.nhl_siblings(snap, extra)
