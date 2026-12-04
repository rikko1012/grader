"""R1 2026-12-04: the hub card's "Every factor" table (web/upgrade-cards.js) never prints a status hedge, in a value OR a
label. A player file built before the engine relabel still carries "Teammates Out / Doubtful": that row is left out,
while the definite "Teammates out" row is shown."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
RENDER = """
import {readFileSync} from 'node:fs';
import {panels} from %s;
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const P = panels({esc, pct: v => (v * 100).toFixed(1) + '%%', when: x => x, sideWord: s => s === 'over' ? 'Over' : 'Under'});
const [r, doc] = JSON.parse(readFileSync(process.argv[2], 'utf8'));
console.log(JSON.stringify(P.factors(r, doc)));
"""


@pytest.mark.skipif(not NODE, reason="node is not installed")
def test_engine_rows_with_a_hedge_label_are_left_out(tmp_path):
    r = {"sport": "nba", "offer": {"line": 5.5}, "market": {"stat_label": "Rebounds"}, "player": {"opponent": "BKN"}}
    doc = {"sports_card": {"games": [], "engine": {"rows": [
        {"key": "teammates_out", "label": "Teammates Out / Doubtful", "value": "Old Name"},   # pre-relabel file
        {"key": "teammates_out", "label": "Teammates out", "value": "Damian Lillard"},
        {"key": "vacated_min", "label": "Minutes per game of teammates out", "value": 31.4},
        {"key": "status", "label": "Status", "value": "Questionable"},                       # hedge value (as before)
    ]}}}
    js = tmp_path / "render.mjs"
    js.write_text(RENDER % json.dumps((ROOT / "web" / "upgrade-cards.js").as_uri()), encoding="utf-8")
    data = tmp_path / "in.json"
    data.write_text(json.dumps([r, doc]), encoding="utf-8")
    out = subprocess.run([NODE, str(js), str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    html = json.loads(out.stdout)
    assert "Teammates out" in html and "Damian Lillard" in html and "31.4" in html
    assert "Doubtful" not in html and "Old Name" not in html and "Questionable" not in html


def test_hub_context_drops_engine_rows_with_a_hedge_label():
    """workspace_sports.context_of (the hub line doc's context rows) reads engine rows from the stored player file: one
    built before the relabel still says "Teammates Out / Doubtful" - that row is left out, the definite rows stay."""
    import workspace_sports
    x = {"rec": json.dumps({"player": {"opponent": "BKN"}})}
    player = {"engine": {"rows": [
        {"key": "teammates_out", "label": "Teammates Out / Doubtful", "value": "Old Name"},
        {"key": "teammates_out", "label": "Teammates out", "value": "Damian Lillard"},
        {"key": "vacated_min", "label": "Minutes per game of teammates out", "value": 31.4},
    ]}}
    rows = workspace_sports.context_of(x, player, "nba")["rows"]
    eng = [(r["label"], r["value"]) for r in rows if r["group"] == workspace_sports.ENGINE_GROUP]
    assert eng == [("Teammates out", "Damian Lillard"), ("Minutes per game of teammates out", 31.4)]
    assert "Doubtful" not in json.dumps(rows)
