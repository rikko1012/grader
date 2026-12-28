"""Only a verified Underdog three-map fantasy market uses this scoring table."""
from pathlib import Path
import shutil
import subprocess

import pytest

import genie_scoring
from tests.test_genie_dialog import ask, fantasy_doc, line  # noqa: F401


def fantasy(line, **overrides):
    terms = dict(sport="dota", book="underdog", stat="MAPS 1-3 Fantasy Points",
                 label="Fantasy Points", period="Maps 1-3", role="")
    return fantasy_doc(line, **{**terms, **overrides})


def test_three_map_fantasy_formula_and_followup(line):
    doc = fantasy(line)
    # A formula does not imply a prediction or a counted game.
    doc["history"]["series"] = []
    info = ask(doc, "How is this fantasy score calculated?")
    assert info["topics"] == ["scoring"]
    assert "Underdog Fantasy Points (Maps 1-3)" in info["said"]
    assert "3 per kill, 2 per assist, minus 1 per death, 0.02 per last hit" in info["said"]
    follow = ask(doc, "How many fantasy points per last hit?", info)
    assert "0.02 points per last hit" in follow["said"]


@pytest.mark.parametrize("change", [
    {"stat": "MAPS 1-2 Fantasy Points"}, {"period": "Maps 1-2"}, {"period": "Map 3"},
    {"book": "prizepicks"}, {"stat": "MAPS 1-3 Kills"}, {"sport": "lol"},
    {"label": "Fantasy Score"},
])
def test_three_map_formula_never_crosses_terms(line, change):
    assert genie_scoring.explain(fantasy(line, **change)["record"]) == ([], ())


def test_incomplete_three_map_game_log_uses_the_offer_period():
    node = shutil.which("node")
    if not node:
        pytest.skip("requires node")
    hub = (Path(__file__).resolve().parents[1] / "web/upgrade-hub.js").read_text(encoding="utf8")
    helpers = hub[hub.index("  const dotaFP="):hub.index("  function dotaAvg(")]
    player = (Path(__file__).resolve().parents[1] / "web/v3/player.js").read_text(encoding="utf8")
    helpers += player[player.index("  function dotaThreeMapScoring("):player.index("  function chart2Html(")]
    code = """
const assert = require('node:assert/strict');
const esc = String, num = Number.isFinite;
""" + helpers + """
const scope={stat:'fantasy_points',maps:[1,2,3],stat_supported:true};
const doc={record:{sport:'dota',offer:{platform:'underdog'},market:{
  stat:'MAPS 1-3 Fantasy Points',period:'Maps 1-3'}},
  player_data:{scope,games:[{map:1},{map:2}],window:{span:'12 months'}},history:{series:[]}};
assert.equal(dotaNoSeries(doc),'No series with complete fantasy stats for Maps 1-3 in the last 12 months.');
const formula=dotaThreeMapScoring(doc.record,doc);
assert.ok(formula.includes('How Underdog scores Maps 1-3'));
for (const weight of ['+3','+2','−1','+0.02']) assert.ok(formula.includes('>'+weight+'</td>'));
for (const [obj,key,val] of [[doc.record.offer,'platform','prizepicks'],[doc.record.market,'stat','MAPS 1-3 Kills'],
    [doc.record.market,'period','Maps 1-2'],[scope,'maps',[1,2]],[scope,'stat_supported',false],[scope,'stat','kills']]) {
    const old=obj[key];obj[key]=val;
    assert.equal(dotaThreeMapScoring(doc.record,doc),'');
    obj[key]=old;
}
doc.history.series=[{value:145}];
assert.equal(dotaNoSeries(doc),'');
assert.equal(dotaThreeMapScoring(doc.record,doc),formula);
doc.history.series=[];
scope.stat_supported=false;
assert.equal(dotaNoSeries(doc),'');
scope.stat_supported=true;
scope.maps=[1,2];
doc.record.market.stat='MAPS 1-2 Fantasy Points';
doc.record.market.period='Maps 1-2';
assert.equal(dotaNoSeries(doc),'No Maps 1-2 series with both maps and every stat recorded in the last 12 months.');
assert.equal(dotaFP2(75.02),'75.02');
assert.equal(dotaFP2(null),'—');
"""
    subprocess.run([node, "-"], input=code, encoding="utf8", check=True, timeout=10)
