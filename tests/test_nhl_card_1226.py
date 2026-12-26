"""Research context and receipt identity for the newly supported NHL player markets."""
from datetime import datetime, timedelta, timezone
import hashlib
import json

import pytest

import every_track
import history_point
from offer_contracts import nhl_market as market
import workspace_newsports as cards
import workspace_sports


NOW = datetime(2026, 12, 26, 3, tzinfo=timezone.utc)
PARTS = [[0, 1, 1, 1, 5, 1], [1, 1, 1, 4, 3, 0], [0, 0, 0, 1, 2, 1]]


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr(cards.time, "time", lambda: NOW.timestamp())


def at(delta):
    return (NOW + timedelta(seconds=delta)).isoformat()


def current(stat=market.STAT, n=3):
    p1 = stat == "shots_on_goal"
    scope = "first_period" if p1 else "full_game"
    app = "underdog" if p1 else "prizepicks"
    label = "1st Period Shots on Goal" if p1 else market.TITLE if stat == market.STAT else "Power Play Points"
    offer = dict(sport="nhl", platform=app, variant="standard", player="Example Player",
                 team="AAA", opponent="BBB", teams=["AAA", "BBB"], role="D", match="AAA @ BBB",
                 event_id=f"nhl:{app}:102", player_id=f"nhl:{app}:87", start=at(2400), offer_id="551",
                 stat=stat, scope=scope, label=label, line=7.5 if stat == market.STAT else .5, revision="a"*64,
                 sides={"over": {"multiplier": 1}, "under": {"multiplier": 1}}, observed_at=at(-7))
    rid = "n-" + hashlib.sha256(f"nhl|{app}|551".encode()).hexdigest()[:24]
    link = dict(event_id="nhl:nhl:2026020666", player_id="nhl:nhl:8480000")
    games = [[f"nhl:nhl:{2026020660-i}", at(-86400*(i+1)), 8,
              market.score(v) if stat == market.STAT else v[2]] for i,v in enumerate(PARTS[:n])]
    log = dict(link, games=games, stat=stat, scope=scope, verified_splits=True)
    row = dict(row_id=rid, offer=offer, quote=dict(evaluated_at=at(-3), expires_at=at(100), fresh=True),
               no_forecast="line_not_graded" if p1 else "stat_not_graded", link=link, research_log=log)
    if stat == market.STAT:
        raw = [p[:] for p in PARTS[:n]]
        log["skater"] = [market.seal(row, log, raw), raw]
    point = history_point.estimate([(g[0],g[1],g[3]) for g in games], link["event_id"])
    if point:
        log["point"] = point
    return row


def card(row):
    rec = cards._record(row, "nhl")
    key = (row["offer"]["platform"], row["row_id"])
    snap = {"index": {key: {"row":row, "rec":rec}}}
    status, doc = cards.line_doc(None, "nhl", *key, snap=snap)
    assert status == 200
    return doc


@pytest.mark.parametrize("n", [1,2,3])
def test_history_explanation_matches_real_weighted_counts_and_preserves_holds(n):
    row = current(n=n)
    doc = card(row)
    rec, stats = doc["record"], doc["history"]
    assert "fantasy" not in rec["history"]
    assert not rec["slip_ok"] and rec["research_only"] and doc["forecast"] is None
    assert all(rec["scout"][k] is None for k in ("side", "units", "grade", "p_over", "p_under"))
    profile = stats["fantasy"]
    assert profile["player_id"] == rec["player"]["id"] and profile["event_id"] == rec["event"]["id"]
    assert profile["role"] == "skater" and profile["scope"] == "full_game" and profile["n"] == n
    weights = [c["weight"] for c in profile["components"]]
    assert weights == [6,4,.5,1,.5,1]
    assert [g["parts"] for g in stats["series"]] == PARTS[:n]
    for game in stats["series"]:
        assert game["value"] == sum(a*b for a,b in zip(weights,game["parts"]))
    if n == 3:
        estimate = round(sum(c["points"] for c in profile["components"]), 2)
        assert estimate == rec["point_estimate"]["projection"] == profile["projection"]
    else:
        assert "projection" not in profile and "point_estimate" not in rec
        assert all("points" not in c for c in profile["components"])


@pytest.mark.parametrize("fault", [
    "raw", "point", "score", "wrong_period", "provider", "duplicate", "link", "target", "role", "moved",
    "missing_split", "changed_app_name", "previous_game", "forecast",
])
def test_mismatched_scores_and_stale_profiles_cannot_create_a_receipt(fault):
    row = current()
    log = row["research_log"]
    before = cards._record(row, "nhl")
    if fault == "raw":
        log["skater"][1][0][0] += 1
    elif fault == "score":
        log["games"][0][3] += 1
    elif fault == "point":
        log["point"]["projection"] += 1
    elif fault == "wrong_period":
        row["offer"]["scope"] = "first_period"
    elif fault == "provider":
        row["offer"]["platform"] = "underdog"
    elif fault == "duplicate":
        log["games"][1][0] = log["games"][0][0]
    elif fault == "link":
        row["link"]["event_id"] = "nhl:nhl:999"
    elif fault == "target":
        log["games"][0][0] = log["event_id"]
    elif fault == "role":
        row["offer"]["role"] = "G"
    elif fault == "moved":
        row["offer"]["line"] = 8.5
    elif fault == "missing_split":
        log.pop("verified_splits")
    elif fault == "changed_app_name":
        row["offer"]["label"] = "Fantasy Points"
    elif fault == "previous_game":
        row["offer"]["start"] = at(2460)
    elif fault == "forecast":
        row["forecast"] = {"id":"unrelated"}
    assert every_track.settle_of(before, {"x":{"row":row}}, "over")["kind"] is None
    if fault != "forecast":
        assert not cards._past_games(row,"nhl")


def test_period_words_and_no_full_game_extrapolation():
    doc = card(current("shots_on_goal"))
    assert doc["record"]["market"]["period_label"] == "1st period"
    assert doc["history"]["scope"] == "first_period" and "fantasy" not in doc["history"]
    assert any("first-period ice time" in str(r["value"]) for r in doc["context"]["rows"])


@pytest.mark.parametrize("stat",[market.STAT,"shots_on_goal","power_play_points"])
def test_exact_receipt_rejects_changed_identity_or_late_evidence(stat):
    row = current(stat)
    rec = card(row)["record"]
    def allowed():
        return every_track.settle_of(rec,{"x":{"row":row}},"over")["kind"]
    assert allowed() == "box"
    for target,field,bad in [(rec["player"],"name","Different Player"),(rec["player"],"team","Other"),
                             (rec["market"],"line_type","demon"),(row["link"],"player_id","nhl:nhl:123"),
                             (row["quote"],"evaluated_at",at(-86401)),(row["quote"],"evaluated_at",at(2500))]:
        old, target[field] = target[field],bad
        assert not allowed()
        target[field] = old
    row["research_log"]["games"][0][0] = row["link"]["event_id"]
    assert not allowed()


def test_settlement_keeps_provider_player_period_and_game_in_the_answer(monkeypatch):
    refs = []
    for stat in (market.STAT, "power_play_points", "shots_on_goal"):
        row = current(stat)
        record = card(row)["record"]
        tracked = every_track.settle_of(record, {"x":{"row":row}}, "over")
        assert tracked["kind"] == "box"
        refs.append(dict(ref=tracked["ref"], settle_key=tracked["key"], start_utc=record["event"]["start_utc"]))
        record["player"]["id"] = "nhl:nhl:8199999"
        assert not every_track.settle_of(record, {"x":{"row":row}}, "over")["kind"]
    def service(_srv,path,q):
        assert path == "/api/sports/results/values"
        results=[]
        for item in json.loads(q["items"]):
            source = item[:]
            if change is not None:
                source[change] = "stale"
            if item[3] == "shots_on_goal":
                results.append(dict(status="void", source=source))
            else:
                results.append(dict(status="final", value=8 if item[3] == market.STAT else 0, source=source))
        return dict(sport="nhl",values=results),None
    monkeypatch.setattr(workspace_sports,"call",service)
    change = None
    result = every_track.settle(None,"nhl",refs,now=NOW.timestamp()+20_000)
    assert [result[r["settle_key"]]["result"] for r in refs] == ["hit","miss","void"]
    for change in range(6):
        assert not every_track.settle(None,"nhl",refs,now=NOW.timestamp()+20_000)
