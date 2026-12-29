"""College basketball can display two IDs from one app when only some markets have a forecast."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import time

import pytest

import img_index
import img_newsports as photos
import workspace_newsports as adapter
from tests.test_img_cache import cache, png  # noqa: F401


NOW = 1809000000
OFFICIAL, GAME = "cbb:espn:711", "cbb:espn:888"
APP_ID = "75242de7-a08d-4b1e-8369-40c1c711b27a"
APP_PHOTO = "https://assets.underdogfantasy.com/player-images/cbb/" + APP_ID + ".webp"


def stamp(delta):
    return datetime.fromtimestamp(NOW + delta, timezone.utc).isoformat()


def example(app="underdog"):
    provider = "cbb:" + app + ":" + (APP_ID if app == "underdog" else "271")
    photo = APP_PHOTO if app == "underdog" else "https://static.prizepicks.com/images/players/CBB/Player.webp"
    def offer(num, stat):
        return dict(sport="cbb", platform=app, offer_id=str(num), player_id=provider, player="One Player",
                    event_id="cbb:" + app + ":104", role="G", team="AAA", team_name="Aces",
                    opponent="BBB", opponent_name="Bears", teams=["AAA","BBB"], match="AAA @ BBB",
                    start=stamp(3600), observed_at=stamp(-30), stat=stat, scope="full_game", label=stat,
                    sides={"over":{"multiplier":None}}, line=14.5, revision="revision"+str(num), variant="standard")
    def row_id(num):
        return "n-" + hashlib.sha256(f"cbb|{app}|{num}".encode()).hexdigest()[:24]
    first, second = offer(1, "points"), offer(2, "rebounds")
    log = dict(player_id=OFFICIAL, event_id=GAME, stat="points", scope="full_game",
               games=[["cbb:espn:111",stamp(-86400),"Other",16]])
    row = dict(row_id=row_id(1), offer=first, no_forecast="no_forecast",
               quote=dict(fresh=True, observed_at=stamp(-30), evaluated_at=stamp(-20), expires_at=stamp(270)), research_log=log)
    identity = dict(player_id=OFFICIAL, event_id=GAME, source="espn", proof_sha256="a"*64)
    forecast = dict(id="nsf-"+"d"*32, version="model", artifact_sha256="b"*64, forecast_at=stamp(-50),
                    projection=10, p_push=0, p_over=.4, p_under=.6, sample=8)
    join = dict(offer_revision=second["revision"], forecast_receipt_id=forecast["id"], model_version="model",
                artifact_sha256=forecast["artifact_sha256"], quote_fresh=True, quote_observed_at=stamp(-30),
                forecast_confirmed_at=stamp(-30), source_checked_at=stamp(-30), expires_at=stamp(270))
    if app == "underdog":
        # The worker's direct binding for this synthetic offer and receipt.
        identity["cbb_binding"] = "direct:6b30a00055f27a986e993b153c3898faf7286d288769298aaf0806e648358b79"
    done = dict(row_id=row_id(2), offer=second, identity=identity, forecast=forecast, join=join, policy={},
                history={"windows":{"l10":{"n":8,"over":3,"under":5,"push":0}}})
    index = {i:dict(row=x,rec=adapter._record(x,"cbb")) for i,x in enumerate((row,done))}
    return provider, dict(index=index,images={OFFICIAL:photo,provider:photo})


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr(time, "time", lambda: NOW)


@pytest.mark.parametrize("app", ["underdog", "prizepicks"])
def test_only_the_apps_existing_art_is_available_on_its_research_record(cache, app):
    pid, snap = example(app)
    before = deepcopy(snap)
    assert photos.sources("cbb",snap)[pid] == [snap["images"][pid]]
    key = "p", "cbb", app + pid.split(":")[-1]
    img_index.ic._write(key, png())
    records = [v["rec"] for v in snap["index"].values()]
    body = json.dumps({"records":records}).encode()
    picture = json.loads(img_index.build(None,"cbb",snapshot=dict(snap,body=body))[1])["p"][pid][0]
    assert picture.startswith(img_index.ic.url_path(key)+"?v=")
    assert img_index.first(None,"cbb",[records[0]],snap)["p"][pid][0] == picture
    assert snap == before and not records[0]["slip_ok"]


@pytest.mark.parametrize("issue", ["fresh", "quote_revision", "forecast", "athlete", "fixture", "club", "role",
                                    "changed_quote", "expired", "link", "carry", "history", "source", "shared",
                                    "clock", "inferred", "identity", "digest", "binding", "jersey", "research",
                                    "other_history", "wrong_game", "missing_role", "platform"])
def test_inconsistent_or_noncurrent_records_never_supply_the_alias(issue):
    pid, snap = example()
    assert photos.sources("cbb",snap)[pid]
    snap["index"][2] = deepcopy(snap["index"][1])
    row, card = snap["index"][1]["row"], snap["index"][1]["rec"]
    log = snap["index"][0]["row"]["research_log"]
    if issue == "fresh":
        row["join"]["quote_fresh"] = False
    elif issue == "quote_revision":
        row["join"]["offer_revision"] = "other"
    elif issue == "forecast":
        row["join"]["forecast_receipt_id"] = "other"
    elif issue == "athlete":
        row["identity"]["player_id"] = "cbb:espn:666"
    elif issue == "fixture":
        row["identity"]["event_id"] = "cbb:espn:999"
    elif issue == "club":
        card["player"]["team"] = "BBB"
    elif issue == "role":
        card["player"]["role"] = "F"
    elif issue == "changed_quote":
        card["offer"]["line"] = 99
    elif issue == "expired":
        row["join"]["expires_at"] = stamp(0)
    elif issue == "link":
        row["link"] = dict(player_id=OFFICIAL,event_id=GAME)
    elif issue == "carry":
        log["history_at"] = stamp(-120)
    elif issue == "history":
        log["games"] = []
    elif issue == "source":
        snap["images"][pid] = "https://static.prizepicks.com/images/players/CBB/Player.webp"
    elif issue == "shared":
        snap["images"]["cbb:underdog:18"] = APP_PHOTO
    elif issue == "clock":
        row["join"]["quote_observed_at"] = stamp(-29)
    elif issue == "inferred":
        row["inferred_roster"] = True
    elif issue == "identity":
        row["identity"]["source"] = "other"
    elif issue == "digest":
        row["identity"]["proof_sha256"] = ""
    elif issue == "binding":
        row["identity"]["cbb_binding"] = "direct:"+"0"*64
    elif issue == "jersey":
        row["identity"]["cbb_binding"] = "jersey:"+"0"*64
    elif issue == "research":
        row["research_log"] = deepcopy(log)
    elif issue == "other_history":
        log["player_id"] = "cbb:espn:123"
    elif issue == "wrong_game":
        log["event_id"] = "cbb:espn:777"
    elif issue == "missing_role":
        row["offer"].pop("role")
    elif issue == "platform":
        row["offer"]["platform"] = "prizepicks"
    assert pid not in photos.sources("cbb",snap)


@pytest.mark.parametrize("app", ["prizepicks", "underdog"])
@pytest.mark.parametrize("issue", ["fixture", "time", "teams", "labels", "research_expired", "lock", "dual", "stale"])
def test_both_current_receipts_required_even_after_image_has_been_seen(app, issue, monkeypatch):
    pid, snap = example(app)
    assert pid in photos.sources("cbb", snap)
    row, card = snap["index"][0]["row"], snap["index"][0]["rec"]
    if issue == "fixture":
        row["offer"]["match"] = "BBB @ AAA"
    elif issue == "time":
        row["offer"]["observed_at"] = row["quote"]["observed_at"] = card["offer"]["seen_at"] = stamp(-60)
    elif issue == "teams":
        card["event"]["teams"] = ["AAA", "CCC"]
    elif issue == "labels":
        row["offer"]["opponent_name"] = "Other"
    elif issue == "research_expired":
        row["quote"]["expires_at"] = stamp(0)
    elif issue == "lock":
        row["source_lock"] = stamp(0)
    elif issue == "dual":
        snap["index"][1]["row"]["quote"] = deepcopy(row["quote"])
    elif issue == "stale":
        monkeypatch.setattr(time, "time", lambda: NOW + 270)
    assert pid not in photos.sources("cbb", snap)


def _stamp_cbb_offer(o):
    raw = {k: v for k, v in o.items() if k not in ("revision", "observed_at", "opponent_name")}
    raw.update(source_description=o["opponent"], identity_status="provider_only")
    o["revision"] = hashlib.sha256(json.dumps(raw, sort_keys=True).encode()).hexdigest()


def _pending_ladder_board(mp, *, renewal=False, canonical=False):
    """Rebuild a real compact alternate and a same-publication pending standard."""
    from offer_contracts import new_sports_prices as wire

    provider, sample = example("prizepicks")
    seen, built = stamp(-30), stamp(-30 if renewal else -20)
    checked = stamp(-45) if renewal else built
    row = sample["index"][0]["row"]
    primary, alternate = row["offer"], sample["index"][1]["row"]["offer"]
    primary["sides"]["under"] = {"multiplier": None}
    alternate["variant"] = "demon"
    for o in (primary, alternate):
        _stamp_cbb_offer(o)
    row["row_id"] = wire.rid(primary)
    row["quote"].update(missing_reason="refresh_pending", evaluated_at=stamp(-10))
    log = dict(row["research_log"], stat=alternate["stat"])
    row["research_log"]["history_at"] = checked
    compact = wire.pack(alternate)
    options = [[alternate["variant"], alternate["line"], wire.mask(alternate)]]
    sealed = wire.digest(["cbb", seen, compact, checked, None, log])
    group = [compact, [wire.seal(alternate, options), options], [sealed, checked, None, log]]
    block = dict(sport="cbb", platform=wire.PP, seen=seen, main={}, other=[group])
    doc = dict(schema=adapter.SCHEMA, sport="cbb", built_at=built, rows=[row], research_prices={wire.PP:block},
               feeds={wire.PP:dict(state="ok", at=seen)},
               images={provider:sample["images"][provider], OFFICIAL:photos._league_url("cbb", "711")})
    if renewal:
        doc["analysis_at"] = checked
    if canonical:
        doc["images"].pop(OFFICIAL)
    mp.setenv("SCOUT_CBB_RENEWED_PHOTO_1229", "1")
    mp.setenv("SCOUT_NEWSPORT_MEMBER_CBB", "1")
    mp.setenv("SCOUT_NS_CLOCK_1228", "1")
    mp.setenv("SCOUT_PP_LADDERS", "1")
    mp.setenv("SCOUT_RESEARCH_1220", "1")
    mp.setenv("SCOUT_CBB_PP_PHOTO_1229", "1")
    mp.setattr(adapter, "_SNAP", {})
    mp.setattr(adapter.remote, "call", lambda *a, **kw: (doc, None))
    assert adapter._build(None, "cbb")[0] == 200
    snap = adapter._SNAP["cbb"]
    target, anchor = snap["index"].values()
    assert target["rec"]["player"]["id"] == provider and anchor["rec"]["player"]["id"] == OFFICIAL
    return provider, snap, target, anchor


def test_pending_standard_can_reuse_only_one_already_available_espn_file(cache, monkeypatch):
    from tests.test_new_sports_images_1221 import _first_page_photo

    pid, snap, target, anchor = _pending_ladder_board(monkeypatch)
    before = deepcopy(snap)
    sources = photos.sources("cbb", snap)
    assert set(sources) == {OFFICIAL}
    assert photos.college_siblings("cbb", snap, sources) == {pid: OFFICIAL}
    assert not _first_page_photo(monkeypatch, "cbb", target["rec"], snap)
    assert not json.loads(img_index.build(None, "cbb", snapshot=snap)[1])["p"]
    key = "p", "cbb", "espn711"
    assert set(img_index.ic._SRC) == {key}
    assert img_index.ic.fetch_one(key, get=lambda _: png()) == "stored"
    first = _first_page_photo(monkeypatch, "cbb", target["rec"], snap)
    full = json.loads(img_index.build(None, "cbb", snapshot=snap)[1])
    preview = json.loads(img_index._picture_list("cbb", img_index._roster_records(snap), snap, memory=True))
    assert first == full["p"][pid][0] == full["p"][OFFICIAL][0] and first
    assert preview == full and not full["n"]
    assert set(img_index.ic._SRC) == {key} and snap == before
    for item in (target, anchor):
        assert item["rec"]["research_only"] and not item["rec"]["slip_ok"]
        assert item["rec"]["history"]["l10"]["n"] == 1
    assert not photos.college_siblings("cfb", snap, sources)
    monkeypatch.setenv("SCOUT_CBB_PP_PHOTO_1229", "0")
    assert not _first_page_photo(monkeypatch, "cbb", target["rec"], snap)
    assert pid not in json.loads(img_index.build(None, "cbb", snapshot=snap)[1])["p"]


@pytest.mark.parametrize("issue", [
    "built", "deadline", "clock", "life", "inactive", "feed", "other_feed", "stale", "lag", "future",
    "quote", "lock", "event", "team", "role", "opponent", "player", "missing_proof", "missing_target",
    "unverified", "scope", "bound", "forecast", "prior", "inferred", "tally", "seal", "revision", "wrong_line",
    "other_official", "ambiguous", "duplicate", "shared", "shared_official", "other_source", "no_file", "own",
])
def test_pending_standard_needs_the_current_sealed_alternate_and_no_conflict(monkeypatch, issue):
    pid, snap, target, anchor = _pending_ladder_board(monkeypatch)
    sources = photos.sources("cbb", snap)
    assert photos.college_siblings("cbb", snap, sources) == {pid: OFFICIAL}
    row, peer = target["row"], anchor["row"]
    log = peer["research_log"]
    if issue == "built":
        snap.pop("portrait_gen")
    elif issue == "deadline":
        snap["price_due"] = NOW
    elif issue == "clock":
        snap["built_at"] = NOW + 1
    elif issue == "life":
        # The underlying quote outlives the publication.
        monkeypatch.setattr(time, "time", lambda: NOW + 159)
        assert photos.college_siblings("cbb", snap, sources) == {pid: OFFICIAL}
        monkeypatch.setattr(time, "time", lambda: NOW + 160)
    elif issue == "inactive":
        monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    elif issue == "feed":
        snap["feeds"]["prizepicks"]["state"] = "stale"
    elif issue == "other_feed":
        snap["feeds"]["prizepicks"]["at"] = stamp(-29)
    elif issue == "stale":
        row["research_log"]["history_at"] = stamp(-21)
    elif issue == "lag":
        peer["quote"]["evaluated_at"] = stamp(-21)
    elif issue == "future":
        row["quote"]["evaluated_at"] = stamp(1)
    elif issue == "quote":
        peer["quote"]["fresh"] = False
    elif issue == "lock":
        row["source_lock"] = stamp(0)
    elif issue == "event":
        row["research_log"]["event_id"] = "cbb:espn:740"
    elif issue == "team":
        anchor["rec"]["player"]["team"] = "Other"
    elif issue == "role":
        row["offer"]["role"] = target["rec"]["player"]["role"] = "F"
    elif issue == "opponent":
        peer["offer"]["opponent_name"] = "Other"
    elif issue == "player":
        row["research_log"]["player_id"] = "cbb:espn:740"
    elif issue == "missing_proof":
        peer.pop("link")
    elif issue == "missing_target":
        row.pop("research_log")
    elif issue == "unverified":
        peer["quote"]["missing_reason"] = "identity_not_bound"
    elif issue == "scope":
        peer["offer"]["scope"] = "first_half"
    elif issue == "bound":
        row["link"] = deepcopy(peer["link"])
    elif issue == "forecast":
        peer["forecast"] = {}
    elif issue == "prior":
        log["prior_only"] = True
    elif issue == "inferred":
        log["inferred_roster"] = True
    elif issue == "tally":
        anchor["rec"]["history"]["l10"]["n"] = 0
    elif issue == "seal":
        anchor["price_data"][0] = "a" * 64
    elif issue == "revision":
        row["offer"]["revision"] = target["rec"]["offer"]["revision"] = "a" * 64
    elif issue == "wrong_line":
        anchor["rec"]["offer"]["line"] = 99.5
    elif issue == "other_official":
        anchor["rec"]["player"]["id"] = "cbb:espn:740"
    elif issue in ("ambiguous", "duplicate"):
        other = deepcopy(anchor)
        other["row"]["row_id"] = "n-" + "f" * 24
        if issue == "ambiguous":
            other["row"]["offer"]["player_id"] = "cbb:prizepicks:272"
        snap["index"]["prizepicks", other["row"]["row_id"]] = other
    elif issue in ("shared", "shared_official"):
        copy = pid if issue == "shared" else OFFICIAL
        snap["images"]["cbb:prizepicks:272"] = snap["images"][copy] + "?other"
    elif issue == "other_source":
        sources[OFFICIAL] = [snap["images"][pid]]
    elif issue == "no_file":
        snap["images"].pop(OFFICIAL)
    elif issue == "own":
        sources[pid] = [snap["images"][pid]]
    assert pid not in photos.college_siblings("cbb", snap, sources)


def test_current_fantasy_receipt_can_only_veto_a_sealed_alternate(monkeypatch):
    from offer_contracts import new_sports_prices as wire, pp_final

    pid, snap, target, anchor = _pending_ladder_board(monkeypatch)
    row = deepcopy(target["row"])
    o = row["offer"]
    o.update(stat=pp_final.HOOPS, label="Fantasy Score", offer_id="3")
    _stamp_cbb_offer(o)
    row.update(row_id=wire.rid(o), no_forecast="stat_not_graded", link=dict(anchor["row"]["link"]))
    row["quote"]["missing_reason"] = "forecast_not_ok"
    log = row["research_log"]
    log.pop("history_at")
    log["stat"] = o["stat"]
    parts = [[16, 0, 0, 0, 0, 0]]
    log["pp_final"] = [pp_final.seal(row, log, parts), parts]
    record = adapter._record(row, "cbb")
    assert pp_final.matches(row, record)
    snap["index"][wire.PP, row["row_id"]] = dict(row=row, offer=o, rec=record)
    adapter._clock_records(snap["index"], snap["built_at"])
    sources = photos.sources("cbb", snap)
    assert photos.college_siblings("cbb", snap, sources) == {pid: OFFICIAL}
    key = wire.PP, anchor["row"]["row_id"]
    snap["index"].pop(key)
    assert not photos.college_siblings("cbb", snap, sources)
    snap["index"][key] = anchor
    parts[0][0] += 1
    assert not photos.college_siblings("cbb", snap, sources)


@pytest.mark.parametrize("canonical", [True, False])
def test_renewed_portrait_uses_only_current_espn_file_until_original_deadline(cache, monkeypatch, canonical):
    from tests.test_new_sports_images_1221 import _first_page_photo

    key = "p", "cbb", "espn711"
    pid, snap, target, _ = _pending_ladder_board(monkeypatch, renewal=True, canonical=canonical)
    assert photos.cbb_renewals(snap) == ((pid, OFFICIAL),)
    assert not _first_page_photo(monkeypatch, "cbb", target["rec"], snap)
    assert not json.loads(img_index.index(None, "cbb", wait=True))["p"]
    assert set(img_index.ic._SRC) == {key}
    assert img_index.ic.fetch_one(key, get=lambda _: png()) == "stored"
    pid, snap, target, _ = _pending_ladder_board(monkeypatch, renewal=True, canonical=canonical)
    before = deepcopy(snap)
    address = img_index.ic.url_path(key, img_index.ic.ready(key)[0])
    # During generation turnover only the preview and first-page disk path exist.
    with img_index._SPORT_LOCKS["cbb"]:
        assert json.loads(img_index.member_index(None, "cbb"))["p"][pid][0] == address
        assert _first_page_photo(monkeypatch, "cbb", target["rec"], snap) == address
    full = json.loads(img_index.index(None, "cbb", wait=True))["p"]
    assert full[pid][0] == full[OFFICIAL][0] == address
    assert pid not in json.loads(img_index._MEMO["cbb"][3])["p"]
    assert pid not in json.loads(snap["portrait_preview"])["p"]
    assert set(img_index.ic._SRC) == {key} and snap == before
    assert not target["rec"]["slip_ok"] and target["rec"]["research_only"]
    with img_index._SPORT_LOCKS["cbb"]:
        for sec in (134.99, 135, 136):
            monkeypatch.setattr(time, "time", lambda: NOW + sec)
            assert photos.published("cbb") is snap
            listing = json.loads(img_index.member_index(None, "cbb"))["p"]
            assert listing[OFFICIAL] == full[OFFICIAL] and (pid in listing) == (sec < 135)
            assert _first_page_photo(monkeypatch, "cbb", target["rec"], snap) == (address if sec < 135 else "")


@pytest.mark.parametrize("change", [
    "publication", "seen", "anchor", "pending", "future", "stale", "other_file", "other_source",
    "no_app", "shared_app", "shared_espn", "absent", "seal", "replaced", "clock", "fallback_off", "off",
])
def test_renewed_portrait_rechecks_the_current_publication_only(monkeypatch, change):
    pid, snap, target, anchor = _pending_ladder_board(monkeypatch, renewal=True, canonical=True)
    assert photos.cbb_renewals(snap) == ((pid, OFFICIAL),)
    if change == "publication":
        snap["portrait_gen"] += 1
        assert not photos.cbb_renewals(snap)
        return
    if change == "seen":
        snap["feeds"]["prizepicks"]["at"] = stamp(-31)
    elif change == "anchor":
        anchor["row"]["quote"]["evaluated_at"] = stamp(-44)
    elif change == "pending":
        target["row"]["research_log"]["history_at"] = stamp(-44)
    elif change == "future":
        snap["coverage"]["history_at"] = stamp(1)
    elif change == "stale":
        monkeypatch.setattr(time, "time", lambda: NOW + 135)
    elif change == "other_file":
        snap["images"][OFFICIAL] = photos._league_url("cbb", "712")
    elif change == "other_source":
        snap["images"][OFFICIAL] = "https://static.prizepicks.com/images/players/CBB/Other.webp"
    elif change == "no_app":
        snap["images"].pop(pid)
    elif change == "shared_app":
        snap["images"]["cbb:prizepicks:272"] = snap["images"][pid]
    elif change == "shared_espn":
        snap["images"]["cbb:prizepicks:272"] = photos._league_url("cbb", "711") + "?copy"
    elif change == "absent":
        snap["coverage"].pop("history_at")
    elif change == "seal":
        anchor["price_data"][0] = "0" * 64
    elif change == "replaced":
        anchor["row"]["research_log"]["player_id"] = "cbb:espn:712"
    elif change == "clock":
        snap["price_due"] = NOW
    elif change == "fallback_off":
        monkeypatch.setenv("SCOUT_CBB_RENEWED_PHOTO_1229", "0")
    elif change == "off":
        monkeypatch.setenv("SCOUT_CBB_PP_PHOTO_1229", "0")
    photos.bind_cbb_renewals(snap)
    assert not photos.cbb_renewals(snap)
