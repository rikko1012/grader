"""First-half results on the research card must never act as the regulation forecast sample."""
from datetime import datetime, timedelta, timezone
import json

import pytest

from offer_contracts import expansion_context, soccer_first_half as log
import workspace_expansion as view


@pytest.fixture
def facts(monkeypatch):
    for flag in ("SCOUT_SOCCER_FIRST_HALF_LOG", "SCOUT_SOCCER_ENABLED", "EXPANSION_OPEN", "EXPANSION_VIEW_ONLY"):
        monkeypatch.setenv(flag, "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    for attr in ("_LINKED", "_SNAP", "_WATCH", "_TAG"):
        monkeypatch.setattr(view, attr, {})
    now = datetime.now(timezone.utc)

    def at(n):
        return (now + timedelta(seconds=n)).isoformat()

    o = dict(sport="soccer", platform="underdog", event_id="soccer:underdog:101", player_id="soccer:underdog:aa",
             player="Player", offer_id="listed", revision="r1", stat="goals", label="1H Goals", scope="first_half",
             line=0.5, start=at(1800), observed_at=at(-5), opponent="Rival", match="Home vs Rival",
             team="Home", role="Forward", variant="balanced", sides={"over": {}, "under": {}})
    binding = expansion_context.binding(o)
    identity = dict(competition="eng.1", player_id="soccer:player:espn:1", event_id="soccer:espn:eng.1:99:99")
    prior = [dict(event_id=f"soccer:espn:eng.1:{i}:{i}", date=at(-86400*i), known_at=at(-86400*i+8100),
                  value=2, source="espn", sources="espn:goals", opponent="Other") for i in (1,2,3)]
    research = dict(identity=identity, fixture_binding=binding, component_model="first_half_goals", scope="regulation",
                   event=dict(event_id=identity["event_id"], start=o["start"], status="scheduled"),
                   checked_at=at(-8), games=[], model_games=prior)
    block = dict(binding=binding, identity=dict(identity), at=research["checked_at"], source="espn", stat=log.STAT,
                 scope="first_half", rows=[[g["event_id"], g["known_at"], i] for i,g in enumerate(prior[:2])])
    data = dict(sport="soccer", offers=[o], research={view._key(o):research}, research_at=at(-4),
                forecasts={}, forecasts_at=at(-3), built_at=at(-2), sources={"underdog":dict(ok=True,checked_at=at(-5))})
    monkeypatch.setattr(view, "_current_document", lambda *a, **k: (data,False))
    return o, research, block, data, now.timestamp()


def test_same_board_and_limited_card_scope(facts, monkeypatch):
    o, q, b, doc, now = facts
    assert [r["value"] for r in log.games(o,q,b,now)] == [0,1]
    old = view._build(None, "soccer")[1]
    doc["soccer_first_half"] = {view._key(o):b}
    after = json.loads(view._build(None, "soccer")[1])
    proof = after["records"][0].pop("research_sample")
    assert proof["avg10"] == 0.5
    assert proof["kind"] == "first_half_starts" and proof["l10"] == dict(n=2,over=1,under=1,push=0)
    assert json.loads(old) == after
    monkeypatch.setenv("SCOUT_RESEARCH_SAMPLES_1226", "0")
    assert view._build(None, "soccer")[1] == old
    monkeypatch.delenv("SCOUT_RESEARCH_SAMPLES_1226")
    (r,) = json.loads(old)["records"]
    rid = r["offer"]["offer_id"]
    assert "first_half_log" in view._SNAP["soccer"]["index"]["underdog",rid]
    status, card = view.line_doc(None,"soccer","underdog",rid)
    assert status == 200 and card["forecast"] is None
    assert card["history"]["scope"] == "first_half"
    assert [g["value"] for g in card["history"]["series"]] == [0, 1]
    assert card["history"]["tally"] == dict(n=2,over=1,under=1,push=0)
    assert card["context"]["rows"][0]["value"] == "First half"
    assert not card["record"]["slip_ok"] and q["games"] == []
    assert "verified starts" in card["history"]["research_note"]
    monkeypatch.setenv("SCOUT_SOCCER_FIRST_HALF_LOG","0")
    assert not view.line_doc(None,"soccer","underdog",rid)[1]["history"]["series"]


@pytest.mark.parametrize("fault", ["fixture","source","identity","key","mixed","label","future","order","dup",
                                   "known","period","zero","fraction","too_many","bool","unverified","opponent","kick"])
def test_changed_or_ineligible_proof_is_ignored(facts, fault):
    o, q, b, _, now = facts
    first = q["model_games"][0]
    if fault == "fixture": o["team"] = "Other"
    if fault == "source": b["source"] = "fotmob"
    if fault == "identity": b["identity"]["player_id"] += "0"
    if fault == "key": b["binding"] = None
    if fault == "mixed": q["games"] = q["model_games"]
    if fault == "label": b["stat"] = "goals"
    if fault == "future": first["date"] = o["start"]
    if fault == "order": b["rows"].reverse()
    if fault == "dup": b["rows"].append(b["rows"][0])
    if fault == "known": b["rows"][0][1] = o["start"]
    if fault == "period": b["scope"] = "regulation"
    if fault == "zero": first["zero_filled"] = True
    if fault == "fraction": b["rows"][0][2] = 0.5
    if fault == "too_many": b["rows"][0][2] = 3
    if fault == "bool": b["rows"][0][2] = False
    if fault == "unverified": first["source"] = "unverified"
    if fault == "opponent": first["opponent"] = ""
    if fault == "kick": now += 3600
    assert log.games(o,q,b,now) == []
