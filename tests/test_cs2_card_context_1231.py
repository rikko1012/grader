"""The CS2 card distinguishes map samples and the saved win price from the newer team quote."""
import copy
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

import workspace_api as api
from tests.workspace_fixture import default_rows


def sample():
    return {"gi": {"p_team_market": .920114, "odds_provenance": {
        "selected": "thunderpick", "p_team": .9201143, "retrieved_at": "2026-12-31T07:33:00Z",
        "source": "private", "tp_last_quote": {"retrieved_at": "2026-12-30T01:00:00Z"}}}}


FC = {"logged_at": "2026-12-31T07:38:25+00:00", "id": 123, "state": "ok"}
CARD = {"p_win": .920, "source": "perf-3"}
GIN = {"factors": [{"id": "p_team_market", "live": False}]}


def test_quote_identity_and_source_clock():
    saved = sample()
    assert api._forecast_team_market(saved, FC, CARD, GIN) == {
        "card_matches": True, "source": "Thunderpick", "retrieved_at": "2026-12-31T07:33:00+00:00"}
    assert not api._forecast_team_market(saved, FC, {"p_win": .864}, GIN)["card_matches"]
    assert not api._forecast_team_market(saved, FC, CARD, {})
    assert not api._forecast_team_market({}, FC, CARD, GIN)
    assert not api._forecast_team_market(saved, None, CARD, GIN)
    live = {"factors": [{"id": "p_team_market", "live": True}]}
    saved["gi"]["perf"] = {"match_context": {"price": .920114, "source": "thunderpick"}}
    assert api._forecast_team_market(saved, FC, CARD, live)["source"] == "Thunderpick"
    saved["gi"]["perf"]["match_context"]["price"] = .864
    assert not api._forecast_team_market(saved, FC, CARD, live)


@pytest.mark.parametrize("change", [{"p_team": .864}, {"selected": "<img>"}, {"selected": []}, {"p_team": True}])
def test_never_publish_a_mismatched_source(change):
    saved = sample()
    saved["gi"]["odds_provenance"].update(change)
    assert api._forecast_team_market(saved, FC, CARD, GIN) == {"card_matches": True}


@pytest.mark.parametrize("at", ["invalid", None, "2027-01-01T00:00:00Z"])
def test_bad_quote_time_does_not_pick_up_the_skipped_quote(at):
    saved = sample()
    saved["gi"]["odds_provenance"].update(selected="polymarket", retrieved_at=at)
    assert api._forecast_team_market(saved, FC, CARD, GIN) == {"card_matches": True, "source": "Polymarket"}


def test_line_and_panel_keep_the_read_and_explain_both_samples(monkeypatch):
    x, saved, card = default_rows()[0], sample(), CARD.copy()
    original = copy.deepcopy((x, saved, card))
    maps = [{"date": "2026-12-03", "kills": 14, "rounds": 21, "won": True}] * 194
    stats = api._map_stats(maps)
    assert {r["group"] for r in stats} == {"Maps 1 and 2 · last 12 months (HLTV)"}
    assert stats[0]["value"] == 194
    monkeypatch.setattr(api, "forecast_for", lambda *_: FC)
    monkeypatch.setattr(api, "_saved", lambda *_: saved)
    monkeypatch.setattr(api, "_history", lambda *a, full=False: {"stats": stats} if full else None)
    monkeypatch.setattr(api, "_cs2_card", lambda *_: card)
    for method in ("_veto", "_map_chances", "_line_history", "_line_usual", "_closing"):
        monkeypatch.setattr(api, method, lambda *_: None)
    status, doc = api._line_body_timed(SimpleNamespace(), x, api._Steps(), {"props": {}})
    assert status == 200 and doc["record"] == api.record_of(x) and (x, saved, card) == original
    assert doc["forecast"]["team_market"]["source"] == "Thunderpick"
    assert "private" not in json.dumps(doc)
    assert next(f for f in doc["grade_inputs"]["factors"] if f["id"] == "p_team_market")["value"] == "92.0%"
    if not shutil.which("node"):
        pytest.skip("node is required for the panel rendering")
    root = Path(__file__).resolve().parents[1]
    js = """
import {panels} from './web/upgrade-cards.js';
import {readFileSync} from 'node:fs';
import assert from 'node:assert/strict';
const doc=JSON.parse(readFileSync(0,'utf8')), r=doc.record, num=Number.isFinite, esc=String;
const PX=()=>panels({esc,pct:v=>(v*100).toFixed(1)+'%',when:v=>'local '+v.slice(11,16),sideWord:String});
const hub=readFileSync('./web/upgrade-hub.js','utf8'), C={}, displayStake=s=>s;
const stats=eval(hub.slice(hub.indexOf('const factText ='),hub.indexOf('function drawChart()'))+';statsHtml');
const all=[{maps:['de_mirage','de_dust2'],values:[12,18]}];
assert.match(stats(r,doc,all),/Mirage .*Dust 2 /);
assert.match(stats({...r,sport:'lol'},doc,all),/de_mirage .*de_dust2 /);
for (const html of [PX().grade(r,doc,{}),PX().factors(r,doc)]) {
  assert.match(html,/Forecast local 07:38 · Thunderpick · read local 07:33/);
  assert.match(html,/92.0%/);
}
doc.forecast.team_market.card_matches=false;
assert.doesNotMatch(PX().factors(r,doc),/Thunderpick/);
assert.match(PX().grade(r,doc,{}),/Thunderpick/);
"""
    subprocess.run(["node", "--input-type=module", "-e", js], cwd=root, input=json.dumps(doc),
                   text=True, encoding="utf-8", check=True, timeout=20)
