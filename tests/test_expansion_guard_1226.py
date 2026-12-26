"""Expansion holds and calibrated displays through the all-prop member adapters."""

import copy
from datetime import datetime, timedelta, timezone
import hashlib
import json

import pytest

import grade_every as ge
from offer_contracts import expansion_reliability as rel
import workspace_expansion as wx


@pytest.fixture(autouse=True)
def member(monkeypatch):
    for flag in ("SCOUT_GRADE_EVERY", "SCOUT_PRICE_GUARD", "SCOUT_STD_LINE", "SCOUT_ONE_CHANCE",
                 "SCOUT_SOCCER_ENABLED", "SCOUT_TENNIS_ENABLED", "SCOUT_UNITS_ALL", "GRADE_ALL_OPEN",
                 "EXPANSION_OPEN", "EXPANSION_RELIABILITY", "EXPANSION_PX1", "EXPANSION_PX2", "CAL_TIER_1220"):
        monkeypatch.setenv(flag, "1")
    ge.reset()
    yield
    ge.reset()


def fixture(sport, p=.96, app="prizepicks", *, one=False, model=rel.COUNT, stat=None, published=True, grade=None):
    # Leave the strict issued <= reader clock guard intact. A rounded
    # Windows datetime can otherwise exceed the next time.time() by < 1 µs.
    now = datetime.now(timezone.utc) - timedelta(seconds=2)
    soccer = sport == "soccer"
    stat = stat or ("saves" if soccer else "sets_won")
    start = (now + timedelta(hours=3)).isoformat()
    identity = dict(event_id=sport + ":event:9", player_id=sport + ":player:7",
                    competition="eng.1" if soccer else "atp")
    sides = {"over": {"multiplier": .82}} if one else {"over": {}, "under": {}}
    facts = dict(identity=identity, scope="regulation" if soccer else "full_game",
                 games=[dict(event_id=str(i), date=(now - timedelta(days=i+1)).isoformat(),
                             opponent="Earlier opponent", source="espn", value=i % 4) for i in range(10)])
    offer = dict(platform=app, sport=sport, offer_id="game-" + app, revision="fresh",
                 role="Goalkeeper" if soccer and stat == "saves" else "", stat=stat, label=stat,
                 scope="full_game", player="First Player", opponent="Other Player", match="Example match",
                 team="Example FC" if soccer else "", line=1.5, start=start, observed_at=now.isoformat(),
                 variant="standard", sides=sides)
    forecast = dict(identity=identity, sport=sport, platform=app, stat=stat, scope="full_game",
                    offer_id=offer["offer_id"], offer_revision=offer["revision"], id="saved-" + app,
                    model_version=model, start=start, made_at=(now - timedelta(seconds=1)).isoformat(),
                    sample=10, grade=grade or ("Lean" if p < .5 else "A+"), line=offer["line"], projection=1.9,
                    p_over=p, p_under=1-p, p_push=0, p_side=p, range80=[0, 4], side="over", grade_reason=[],
                    stake_reason="No stake assigned.", calibrated=False)
    key = hashlib.sha256(json.dumps([sport, app, offer["offer_id"], offer["revision"]],
                                    separators=(",", ":")).encode()).hexdigest()
    data = {"forecasts": {key: forecast}}
    original = copy.deepcopy(forecast)
    packet = rel.publication(data) if published else data
    result = wx._forecast(offer, facts, packet["forecasts"], now.isoformat())
    assert result and original == forecast
    return wx._record(offer, facts, result), result


def encode(obj):
    return json.dumps(obj, separators=(",", ":"), allow_nan=False).encode()


def adapters(record, other):
    sport, offer = record["sport"], record["offer"]
    body = encode(dict(sport=sport, records=[other, record]))
    doc = encode(dict(record=record, forecast={"grade": record["scout"]["grade"]},
                      books=[dict(platform=offer["platform"], row_id=offer["offer_id"],
                                  grade=record["scout"]["grade"], p_side=record["scout"]["p_side"])]))
    read = ge.Read(sport, record["market"]["stat"])
    read.lead(other)
    assert read.one
    yield ge.as_one(record, read.one[offer["line"]])
    yield ge.view(record)
    yield ge.view(record, read)
    yield ge.member_row(sport, record)
    for _ in range(2):
        board = json.loads(ge.board_body(sport, body, wait=True))
        yield board["records"][1]
        yield ge.member_row(sport, record)
        yield ge.member_rows(sport, [record])[0]
        card = json.loads(ge.card_body(sport, offer["platform"], offer["offer_id"], doc))
        assert card["books"][0]["p_side"] == card["record"]["scout"]["p_side"]
        yield card["record"]


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
@pytest.mark.parametrize("published", [False, True])
@pytest.mark.parametrize("sizing", ["0", "1"])
def test_reliability_hold_retains_a_distinct_research_grade(monkeypatch, sport, published, sizing):
    monkeypatch.setenv("SCOUT_PRICE_GUARD", sizing)
    r, _ = fixture(sport, published=published)
    other, _ = fixture(sport, .60, "underdog")
    assert r["scout"]["chance_withheld"] and r["scout"]["reliability"] == rel.RULE
    original = copy.deepcopy(r)
    for idx, row in enumerate(adapters(r, other)):
        s = row["scout"]
        if not idx:  # as_one cannot copy the other app's grade over a withheld probability
            assert row == original
            continue
        assert s["source_hold"] == rel.RULE and s["ap"] and s["ga"]
        assert s["grade"] and s["p_side"] != .96 and not row["slip_ok"]
        assert s["validation"]["label"] == "Research grade"
        assert row["research_only"] and s["units_model"] == 0
        if sizing == "1":
            assert s["units"] == 0 and s["no_stake"]
    assert r == original
    assert all(r["scout"][k] is None for k in rel.PROBS)
    # The slip adapter now stamps a binding zero even on a row which
    # arrived with no units. It must not change the withheld forecast.
    slip = ge.for_slips(sport, [r])[0]
    assert not slip["slip_ok"] and slip["scout"]["units"] == 0
    assert slip == dict(original, scout=dict(
        original["scout"], no_stake="model_zero", units_model=0,
        stake_reason="The sport model withheld this estimate. Research only. Stake 0U."))
    assert r == original


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
def test_a_missing_inverse_is_not_another_apps_percentage(sport):
    r, _ = fixture(sport, .04, "underdog", one=True)
    sibling, _ = fixture(sport, .60)
    assert r["scout"]["offer_fact"]["chance_withheld"]
    for idx, row in enumerate(adapters(r, sibling)):
        s = row["scout"]
        assert s["p_under"] is None and not s.get("units")
        if not idx:
            assert s["offer_fact"]["chance_withheld"] and not s["offer_fact"]["actionable"]
            continue
        assert s["side"] == "over" and s["p_side"] == s["p_over"]
        assert s["source_hold"] and s["ap"] and s["ga"] and not row["slip_ok"]
    assert not ge.for_slips(sport, [r])[0]["slip_ok"]


@pytest.mark.parametrize("sport,stat,model,tag", [
    ("soccer", "saves", rel.COUNT, "px-1"),
    ("tennis", "sets_won", rel.COUNT, "px-1"),
    ("soccer", "shots_assisted", rel.COMPONENTS, "px-2"),
    ("soccer", "fantasy_outfield", rel.COMPONENTS, "px-2"),
])
def test_corrections_survive_current_and_cached_member_layers(sport, stat, model, tag):
    r, f = fixture(sport, .63, stat=stat, model=model)
    assert f["px"] == tag and .5 < f["p_side"] < .63
    for row in adapters(r, r):
        assert row["scout"]["p_side"] == f["p_side"]
        assert row["scout"]["projection"] == f["projection"]
        assert row["scout"]["grade"] == r["scout"]["grade"]
        assert not row["scout"].get("ap")


@pytest.mark.parametrize("sport,app", [("soccer", "prizepicks"), ("tennis", "underdog")])
@pytest.mark.parametrize("p", [.65, .84])
@pytest.mark.parametrize("published", [False, True])
def test_compressed_reliability_band_never_becomes_a_pick(sport, app, p, published):
    record, shown = fixture(sport, p, app, published=published)
    assert shown["px"] == "px-1" and .5 < shown["p_side"] < .65
    assert record["scout"].get("ga") == "ga-1" and record["scout"]["units"] == 0
    for row in adapters(record, record):
        s = row["scout"]
        assert s["ga"] == "ga-1" and s["units"] == 0 and row["slip_ok"] is False
        assert s["p_side"] == shown["p_side"] and s["grade"] == shown["grade"]


def test_lowered_chance_cannot_upgrade_a_stored_letter():
    record, shown = fixture("tennis", .84, "underdog", grade="B")
    assert shown["grade"] == record["scout"]["grade"] == "B"


@pytest.mark.parametrize("switch", ["GRADE_ALL_OPEN", "EXPANSION_OPEN"])
def test_failed_cohort_remains_withheld_when_letter_exemption_is_off(switch, monkeypatch):
    monkeypatch.setenv(switch, "0")
    record, shown = fixture("soccer", .84)
    assert rel.protected(shown)
    assert record["scout"].get("chance_withheld") and not record["slip_ok"]
