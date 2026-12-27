"""PrizePicks team tag and opponent description are distinct display fields."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import time

import pytest

import dota_capture as capture
import dota_estimates as est
import dota_forecast_worker as worker
import dota_identity as ident
import workspace_dota as app
from tests.test_dota_identity import fixture
from tests.test_workspace_dota import feed


def slate():
    now = datetime.now(timezone.utc)
    match = fixture(start=now + timedelta(hours=3), names=("Yellow Submarine", "RISE"), tags=("YeS", None))
    data = feed()
    template, = data["data"]
    data["data"] = []
    data["included"] = data["included"][1:]
    data["included"][0]["attributes"]["name"] = "MAPS 1-2"
    for player in match["players"]:
        tag, opp = ("YeS", "Rise") if player["team_id"] == 10 else ("RISE", "YeS")
        pid = str(player["player_id"] + 1000)
        data["included"].append(dict(type="new_player", id=pid,
                                     attributes=dict(name=player["nickname"], team=tag)))
        item = deepcopy(template)
        item["id"] = "slot-" + pid
        item["relationships"]["new_player"]["data"]["id"] = pid
        item["attributes"].update(description=opp + " MAPS 1-2", start_time=match["started_at"])
        data["data"].append(item)
    return now, match, data, capture.extract_pp(data, now.timestamp())


def test_same_casefold_across_teams_keeps_offer_receipts_through_cards(monkeypatch):
    now, match, data, states = slate()
    rows = app.normalize(data, now.timestamp())
    assert len(rows) == len(states) == 10
    assert {tuple(s["teams"]) for s in states} == {("YeS", "Rise"), ("RISE", "YeS")}
    before = deepcopy(states)
    resolved = ident.resolve(states, [match])
    assert before == states
    assert all(x["status"] == "matched" for x in resolved.values())
    index = {}
    for row, state, player in zip(rows, states, match["players"]):
        result = resolved[state["offer_id"]]
        assert result["dltv_player_id"] == player["player_id"]
        assert result["dltv_team_id"] == player["team_id"]
        record = worker.to_record(state, result)
        assert record["event"]["teams"] == row["event"]["teams"]
        assert record["player"]["team"] == row["player"]["team"]
        assert record["offer"]["revision"] == row["offer"]["revision"]
        row["player"]["source_id"] = record["player"]["source_id"]
        # Only the numerical prediction is synthetic. Exercise both receipt codecs.
        pred = dict(facts=dict(values={}), made_at=now.isoformat(), projection=15.0,
                    p_over=.49, p_under=.51, p_push=0)
        body = worker.compact(pred, state, result, match, {},
                              dict(model_version="test", artifact=dict(id="fixture", keys=[])), slim=True)
        decision = dict(chances=body["side_chance"], label="test", explanation="")
        index["prizepicks", state["offer_key"], state["revision"]] = est._view(body, {}, {}, decision, [])
    monkeypatch.setenv("SCOUT_DOTA_FORECAST_SHOW", "1")
    monkeypatch.delenv("DOTA_CANDIDATE_JOURNAL", raising=False)
    for name in ("psrc", "pest", "trace_conflicts", "cold"):
        monkeypatch.setattr(app._TL, name, {}, raising=False)
    monkeypatch.setattr(est, "current", lambda: (index, False))
    monkeypatch.setattr(est, "platform_fresh", lambda _: True)
    app._apply_estimates(rows)
    snap = dict(at=time.time(), index={("prizepicks", r["offer"]["offer_id"]): r for r in rows},
                estimates=app._pest())
    for r in rows:
        code, doc = app.line_doc(None, "dota", "prizepicks", r["offer"]["offer_id"], snap=snap)
        assert code == 200 and doc["dota"]["estimate"]["projection"] == 15.0
        assert r["player"]["team"] in r["event"]["teams"] and r["player"]["opponent"] in r["event"]["teams"]
        assert not r["slip_ok"] and r["scout"]["grade"] is None
        changed = dict(r, offer=dict(r["offer"], revision="changed"))
        assert est.estimate_for(changed, index) is None


@pytest.mark.parametrize("fault, reason", [
    ("third_name", "teams_unknown"), ("same_side", "teams_unknown"),
    ("two_team_ids", "platform_ids_inconsistent"), ("split_start", "event_start_inconsistent"),
])
def test_case_variants_do_not_conceal_other_contradictions(fault, reason):
    now, match, _, states = slate()
    if fault == "third_name":
        states[0]["opponent"] = "Ri-se"
    elif fault == "same_side":
        states[-1]["opponent"] = "Rise"
    elif fault == "two_team_ids":
        for i, state in enumerate(states):
            state.update(platform="underdog", event_id="ud-2")
            state["ids"] = dict(ud_player_id=str(i), ud_match_id="2", ud_team_id="A" if i < 5 else "B")
        states[-1]["team"] = "Rise"
        states[-1]["ids"]["ud_team_id"] = "C"
    elif fault == "split_start":
        states[-1]["start_utc"] = (now + timedelta(hours=3, seconds=1)).isoformat()
    assert {r["reason"] for r in ident.resolve(states, [match]).values()} == {reason}
