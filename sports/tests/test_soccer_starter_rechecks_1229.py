"""A later, identical ESPN final must not backdate first-half results or hide them."""
from copy import deepcopy
import pytest

from offer_contracts import expansion_context, soccer_first_half as log
from sports import soccer_starter_log as archive
from sports.contracts import parse_utc
from sports.tests.test_soccer_starter_archive_1226 import final  # noqa: F401
from sports.tests.test_expansion_exact_1226 import START, KNOWN, NOW


def group(final, player=1):
    folder, body, match, records = final
    archive.capture(folder, body, match, KNOWN, records)
    target = "soccer:espn:eng.1:99:99"
    o = dict(sport="soccer", platform="underdog", event_id="soccer:underdog:101",
             player_id="soccer:underdog:aa", player="Player", team="Home", opponent="Rival",
             role="Forward", match="Home vs Rival", start="2026-11-17T12:00:00Z", stat="goals",
             scope="first_half", line=.5, variant="balanced", sides={"over": {}, "under": {}})
    g = dict(event_id=match["event_id"], date=START, known_at="2026-11-16T14:00:00Z",
             source="espn", sources="espn:goals", opponent="Opponent", value=int(player in (1,3)))
    r = dict(identity=dict(competition="eng.1", player_id=f"soccer:player:espn:{player}", event_id=target),
             fixture_binding=expansion_context.binding(o), component_model="first_half_goals",
             scope="regulation", event=dict(event_id=target,start=o["start"],status="scheduled"),
             checked_at="2026-11-16T14:30:00Z", games=[], model_games=[g])
    return folder, o, r, g, {match["event_id"]:match}, parse_utc(NOW).timestamp()


def restore(data, existing=None):
    folder,o,r,g,catalog,now = data
    logs = {} if existing is None else existing
    before = deepcopy((r,o,catalog))
    archive.restore(folder.parent, {"p":o}, {"p":r}, {"p"}, {"eng.1":catalog}, logs, now)
    assert (r,o,catalog) == before
    doc = {}
    archive.append(doc,{"p":r},{"p":o},logs,now,128000)
    return doc.get("soccer_first_half",{}).get("p")


@pytest.mark.parametrize("player,expected",[(1,1),(2,0),(3,0),(13,0)])
@pytest.mark.parametrize("same",[True,False])
def test_late_final_resupplies_only_exact_starts_without_touching_forecast(final,player,expected,same):
    data=group(final,player)
    folder,o,r,g,catalog,now=data
    if same:
        r["checked_at"],g["known_at"]=NOW,KNOWN
    block=restore(data)
    result=log.games(o,r,block,now)
    assert len(result)==1 and result[0]["value"]==expected
    assert result[0]["known_at"] == KNOWN
    assert not log.games(o,r,block,parse_utc(KNOWN).timestamp()-1)
    assert g["value"]==int(player in (1,3))


@pytest.mark.parametrize("fault",["stale_catalog","changed_score","other_source","other_player","wrong_game","future",
    "too_early","order","newer_base","sub","lineup","synthetic","fixture","not_final","switch","disabled","started",
    "other_team","missing","underlying","wrong_scope","revoked","bad_catalog","competition","incomplete","error","rebound"])
def test_no_cross_fixture_or_invalid_history(final,monkeypatch,fault):
    data=group(final)
    folder,o,r,g,catalog,now=data
    m=catalog[g["event_id"]]
    if fault=="stale_catalog": m["summary_checked_at"]=NOW
    if fault=="changed_score": g["value"]=3
    if fault=="other_source": g["sources"]="fotmob:goals"
    if fault=="other_player": r["identity"]["player_id"]="soccer:player:espn:999"
    if fault=="wrong_game": m["event_id"]+="3"
    if fault=="future": data=(*data[:-1],parse_utc(KNOWN).timestamp()-1)
    if fault=="too_early": g["known_at"]=START
    if fault=="order": g["date"]=KNOWN
    if fault=="newer_base": g["known_at"]=NOW; r["checked_at"]=NOW
    if fault=="sub": m["summary_status"]="pending"
    if fault=="lineup": r["identity"]["competition"]="eng.2"
    if fault=="synthetic": g["zero_filled"]=True
    if fault=="fixture": o["opponent"]="Different"
    if fault=="not_final": m["status"]="postponed"
    if fault=="switch": monkeypatch.setenv("SCOUT_SOCCER_FIRST_HALF_LOG","0")
    if fault=="disabled": monkeypatch.setenv("SCOUT_SOCCER_STARTER_RECHECK","0")
    if fault=="started": r["event"]["status"]="live"
    if fault=="other_team": o["team"]="Different"
    if fault=="missing": catalog.clear()
    if fault=="underlying": r["model_games"]=[]
    if fault=="wrong_scope": g["scope"]="extra_time"
    if fault=="revoked": (folder/archive.FILE).unlink()
    if fault=="bad_catalog": m["summary_checked_at"]=False
    if fault=="competition": m["competition"]="ger.1"
    if fault=="incomplete": r["stats_complete"]=False
    if fault=="error": r["error"]="not_ready"
    if fault=="rebound": o["start"]="2026-11-17T12:01:00Z"
    assert not restore(data)


def test_old_proof_still_requires_exact_known_at_and_rechecks_bind_total(final):
    data=group(final)
    folder,o,r,g,catalog,now=data
    b=restore(data)
    assert log.games(o,r,b,now)
    g["value"]=2
    assert not log.games(o,r,b,now)
    g["value"]=1
    b["rows"][0][1]=KNOWN
    assert not log.games(o,r,b,now)
    assert not restore(data,{"p":{"rows":[]}})


@pytest.mark.parametrize("invalid", [None, [], {}, "", False, 9, [1], [1, 2, 3, 4]])
def test_malformed_row_fails_closed(final, invalid):
    data = group(final)
    _, o, r, _, _, now = data
    b = restore(data)
    b["rows"] = [invalid]
    assert log.games(o, r, b, now) == []


def test_import_revalidates_each_pass_even_without_catalog_in_memory(final):
    import json
    data = group(final)
    folder, o, r, _, catalog, now = data
    path = folder / "matches.json"
    path.write_text(json.dumps(catalog), encoding="utf-8")
    def rejoin():
        proofs = {}
        archive.restore(folder.parent, {"p": o}, {"p": r}, {"p"}, {}, proofs, now)
        return proofs
    assert "p" in rejoin()
    path.write_text("{}", encoding="utf-8")
    assert not rejoin()
    path.write_bytes(b"X" * 5_000_001)
    assert not rejoin()
    path.unlink()
    assert not rejoin()


@pytest.mark.parametrize("i", (0, 2))
def test_official_volley_in_either_half_reconciles(i):
    from sports.tests.test_soccer_period_results_1214 import final as timeline
    from sports.soccer_period_results import first_half
    body, match = timeline()
    prior = first_half(body, match)
    body["keyEvents"][i]["type"] = {"id": "173", "text": "Goal - Volley", "type": "goal---volley"}
    assert first_half(body, match) == prior


@pytest.mark.parametrize("change", [
    {"type": {"type": "goal---volley"}}, {"type": {"id": "137", "type": "goal---volley"}},
    {"type": {"id": "173", "type": "shot---volley"}}, {"type": {"id": "173", "type": "goal---volley-review"}},
    {"team": {"id":"2"}}, {"shootout": True}, {"period": {"number": 2}}, {"scoringPlay": False},
    {"participants": [{"athlete": {"id": "2"}}]},
])
def test_ambiguous_volley_is_rejected(change):
    from sports.tests.test_soccer_period_results_1214 import final as timeline
    from sports.soccer_period_results import first_half
    body, match = timeline()
    body["keyEvents"][0]["type"] = {"id": "173", "type": "goal---volley"}
    body["keyEvents"][0].update(change)
    with pytest.raises(ValueError):
        first_half(body, match)
