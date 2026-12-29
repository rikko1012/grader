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
