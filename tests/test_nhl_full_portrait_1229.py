"""A full-game PrizePicks quote and a separately graded stat can use one NHL file."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

import img_cache as cache
import img_index
import img_newsports as photos
import workspace_newsports as adapter
from offer_contracts import new_sports_prices as wire
from sports.new_sports import member, offers
from sports.tests import test_period_portraits_1228 as periods
from sports.tests.test_period_portraits_1228 import BEFORE, NOW, switches  # noqa: F401
from tests.test_new_sports_images_1221 import _first_page_photo, isolated, png  # noqa: F401
from tests.test_period_portraits_1228_web import snapshot


def pair(tmp_path, mp, *, ladder=True, app=wire.PP):
    snap = snapshot(tmp_path, mp, joined=True)
    main, _ = snap["index"].values()
    if app == wire.UD:
        # Retain an independently joined primary, on an Underdog fixture.
        # Clear PP-only rows. The chip still points to the verified NHL ID.
        snap["feeds"][app] = snap["feeds"].pop(wire.PP)
        snap["index"].clear()
        o = main["row"]["offer"]
        o.update(platform=app, player_id="nhl:underdog:10000000-0000-4321-8abc-123456789abc",
                 event_id="nhl:underdog:201762")
        main["offer"] = o
        main["row"]["row_id"] = wire.rid(o)
        main["rec"]["offer"].update(platform=app, offer_id=wire.rid(o))
        snap["index"][app, wire.rid(o)] = main
    offer = dict(main["offer"], offer_id="90300", stat="points", label="Points")
    row = member._bare_row("nhl", wire.rid(offer), offer, BEFORE)
    if ladder:
        row.update(price_ladder_only=True, no_forecast="stat_not_graded")
    else:
        row["quote"]["missing_reason"] = "refresh_pending"
    sibling = dict(row=row, offer=row["offer"], rec=adapter._bare_record(row, "nhl"))
    snap["index"][app, row["row_id"]] = sibling
    return snap, main, sibling


@pytest.mark.parametrize("app,ladder", [(wire.PP, True), (wire.PP, False), (wire.UD, False)])
def test_current_nhl_sibling_uses_one_ready_file(tmp_path, monkeypatch, app, ladder):
    snap, main, target = pair(tmp_path, monkeypatch, ladder=ladder, app=app)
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
    snap["feeds"][app]["at"] = wire.iso(NOW - wire.LIFE)
    assert pp not in json.loads(img_index.build(None, "nhl")[1])["p"]


@pytest.mark.parametrize("issue", [
    "game", "name", "club", "opponent", "role", "team_list", "start", "scope",
    "receipt", "observed", "fresh", "revision", "expires", "line", "lock", "id",
    "stat", "platform", "source", "digest", "inferred", "art", "official", "event",
    "withdrawn", "conflict", "wrong_photo", "missing_forecast", "bad_quote", "different_app_id",
])
@pytest.mark.parametrize("app", [wire.PP, wire.UD])
def test_weak_or_inconsistent_proof_keeps_initials(tmp_path, monkeypatch, issue, app):
    snap, main, target = pair(tmp_path, monkeypatch, app=app, ladder=app == wire.PP)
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
        r["offer"]["platform"] = wire.UD if app == wire.PP else wire.PP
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
        snap["feeds"][app]["state"] = "stale"
    elif issue == "conflict":
        other = deepcopy(main)
        other["row"]["identity"]["player_id"] = other["rec"]["player"]["id"] = "nhl:nhl:716"
        snap["index"][app, "other"] = other
    elif issue == "wrong_photo":
        snap["images"][who] = "https://assets.nhle.com/mugs/nhl/20262027/ANA/553.png"
    elif issue == "missing_forecast":
        del row["forecast"]
    elif issue == "bad_quote":
        target["row"]["quote"]["fresh"] = False
    elif issue == "different_app_id":
        o["player_id"] = r["player"]["id"] = "nhl:prizepicks:489"
    assert not photos.nhl_siblings(snap, extra)


def test_underdog_full_portrait_independent_switch_and_feed(tmp_path, monkeypatch):
    snap, main, target = pair(tmp_path, monkeypatch, app=wire.UD, ladder=False)
    snap["feeds"][wire.PP] = {"state": "stale", "at": None}
    src = photos.sources("nhl", snap)
    assert photos.nhl_siblings(snap, src)
    monkeypatch.setenv("SCOUT_NHL_UD_PHOTO_1229", "0")
    assert not photos.nhl_siblings(snap, src)
    monkeypatch.delenv("SCOUT_NHL_UD_PHOTO_1229")
    target["row"]["price_ladder_only"] = True
    assert not photos.nhl_siblings(snap, src)


def _ungraded_board(mp, stat="Time On Ice"):
    """Retain a real parsed standard and independently sealed alternative on one NHL game."""
    when = wire.iso(NOW)
    primary, _ = periods.pair("nhl")
    primary["data"][0]["id"] = "870012"
    primary["data"][0]["attributes"]["stat_type"] = stat
    periods.find(primary, "stat_type")["attributes"]["name"] = stat
    offer, = offers.prizepicks(primary, "nhl", when)["offers"]
    row = member._bare_row("nhl", wire.rid(offer), offer, BEFORE)
    row["link"] = {"event_id": "nhl:nhl:902"}
    alternative, _ = periods.pair("nhl", standard=False)
    block = offers.prizepicks(alternative, "nhl", when)["research_prices"]
    item, = block["other"]
    compact = item[0]
    log = dict(scope="full_game", stat="shots_on_goal", event_id="nhl:nhl:902", player_id="nhl:nhl:125",
               games=[["nhl:nhl:890", wire.iso(NOW - 86400), 12, 3]])
    stamp = wire.digest(["nhl", when, compact, when, None, log])
    item[2] = [stamp, when, None, log]
    doc = dict(schema=adapter.SCHEMA, sport="nhl", built_at=when, rows=[row], research_prices={wire.PP: block},
               feeds={wire.PP: dict(state="ok", at=when)}, images={log["player_id"]: photos._league_url("nhl", "125"),
               offer["player_id"]: periods.PHOTO})
    clock = SimpleNamespace(time=lambda: NOW + 1)
    mp.setenv("SCOUT_NEWSPORT_MEMBER_NHL", "1")
    mp.setattr(photos, "time", clock)
    mp.setattr(adapter, "time", clock)
    mp.setattr(adapter.remote, "call", lambda *a, **kw: (doc, None))
    assert adapter._build(None, "nhl")[0] == 200
    snap = adapter._SNAP["nhl"]
    target, anchor = snap["index"].values()
    assert not target["rec"]["history"]["l10"] and anchor["rec"]["history"]["l10"]["n"] == 1
    return snap, target, anchor


@pytest.mark.parametrize("stat", ["Time On Ice", "Faceoffs Won"])
def test_ungraded_event_only_row_can_read_one_verified_local_nhl_file(monkeypatch, stat):
    snap, target, anchor = _ungraded_board(monkeypatch, stat)
    pp, nhl = target["rec"]["player"]["id"], anchor["rec"]["player"]["id"]
    before = deepcopy(snap)
    sources = photos.sources("nhl", snap)
    assert pp not in sources and photos.nhl_siblings(snap, sources) == {pp: nhl}
    assert not _first_page_photo(monkeypatch, "nhl", target["rec"], snap)
    assert not json.loads(img_index.build(None, "nhl", snapshot=snap)[1])["p"]
    key = "p", "nhl", "nhl125"
    assert set(cache._SRC) == {key}
    assert cache.fetch_one(key, get=lambda _: png()) == "stored"
    first = _first_page_photo(monkeypatch, "nhl", target["rec"], snap)
    full = json.loads(img_index.build(None, "nhl", snapshot=snap)[1])["p"]
    assert first == full[pp][0] == full[nhl][0] and first
    assert set(cache._SRC) == {key} and snap == before
    assert not target["rec"]["slip_ok"] and not target["rec"]["history"]["l10"]
    monkeypatch.setenv("SCOUT_NHL_PP_PHOTO_1229", "0")
    assert not photos.nhl_siblings(snap, sources)
    assert pp not in json.loads(img_index.build(None, "nhl", snapshot=snap)[1])["p"]


@pytest.mark.parametrize("issue", [
    "feed", "scope", "alternate", "other_app", "platform_id", "missing_event", "other_event", "wrong_actor",
    "prior", "inferred", "unbound", "late", "clock", "future", "quote", "expired", "lock", "labels",
    "revision", "seal", "stale_line", "tally", "cross_stat", "conflict", "own", "shared", "foreign", "wrong_file",
    "other_build", "retired", "shown_expiry", "provider_conflict",
])
def test_ungraded_photo_requires_matching_current_proof_on_every_row(monkeypatch, issue):
    snap, target, anchor = _ungraded_board(monkeypatch)
    pp, nhl = target["rec"]["player"]["id"], anchor["rec"]["player"]["id"]
    sources = photos.sources("nhl", snap)
    assert photos.nhl_siblings(snap, sources) == {pp: nhl}
    row, rec, source = target["row"], target["rec"], anchor["row"]
    if issue == "feed":
        snap["feeds"][wire.PP]["state"] = "stale"
    elif issue == "scope":
        row["offer"]["scope"] = rec["market"]["period"] = "first_period"
    elif issue == "alternate":
        row["price_ladder_only"] = True
    elif issue == "other_app":
        row["offer"]["platform"] = rec["offer"]["platform"] = wire.UD
    elif issue == "platform_id":
        row["offer"]["player_id"] = rec["player"]["id"] = "nhl:prizepicks:99"
    elif issue == "missing_event":
        row.pop("link")
        rec["event"]["id"] = row["offer"]["event_id"]
    elif issue == "other_event":
        row["link"]["event_id"] = rec["event"]["id"] = "nhl:nhl:901"
    elif issue == "wrong_actor":
        source["research_log"]["player_id"] = "nhl:nhl:126"
    elif issue == "prior":
        source["research_log"]["prior_only"] = True
    elif issue == "inferred":
        row["inferred_roster"] = True
    elif issue == "unbound":
        row["quote"]["missing_reason"] = "identity_not_bound"
    elif issue == "late":
        source["research_log"]["late_roster_at"] = wire.iso(NOW - 1)
    elif issue == "clock":
        monkeypatch.setattr(photos.time, "time", lambda: NOW + wire.ANALYSIS_LIFE)
    elif issue == "future":
        row["quote"]["evaluated_at"] = wire.iso(NOW + 2)
    elif issue == "other_build":
        source["quote"]["evaluated_at"] = wire.iso(NOW + 1)
    elif issue == "retired":
        snap["built_at"] = NOW - 90
    elif issue == "shown_expiry":
        rec["offer"]["expires_at"] = wire.iso(NOW + 1)
    elif issue == "provider_conflict":
        target["offer"] = dict(row["offer"], player_id="nhl:prizepicks:99")
    elif issue == "quote":
        row["quote"]["fresh"] = False
    elif issue == "expired":
        source["quote"]["expires_at"] = wire.iso(NOW + 1)
    elif issue == "lock":
        rec["event"]["lock_utc"] = wire.iso(NOW + 1)
    elif issue == "labels":
        row["offer"]["opponent_name"] = "Different team"
    elif issue == "revision":
        row["offer"]["revision"] = rec["offer"]["revision"] = "a" * 64
    elif issue == "seal":
        anchor["price_data"][0] = "0" * 32
    elif issue == "stale_line":
        row["offer"]["line"] = rec["offer"]["line"] = 7.5
    elif issue == "tally":
        anchor["rec"]["history"]["l10"] = None
    elif issue == "cross_stat":
        source["research_log"]["stat"] = row["offer"]["stat"]
    elif issue == "conflict":
        sibling = deepcopy(anchor)
        sibling["row"]["link"]["event_id"] = "nhl:nhl:999"
        snap["index"][wire.PP, "conflict"] = sibling
    elif issue == "own":
        sources[pp] = [periods.PHOTO]
    elif issue == "shared":
        snap["images"]["nhl:prizepicks:888"] = snap["images"][nhl] + "?duplicate=1"
    elif issue == "foreign":
        snap["images"][nhl] = periods.PHOTO
        sources[nhl] = [periods.PHOTO]
    elif issue == "wrong_file":
        snap["images"][nhl] = photos._league_url("nhl", "126")
        sources[nhl] = [snap["images"][nhl]]
    assert not photos.nhl_siblings(snap, sources)
