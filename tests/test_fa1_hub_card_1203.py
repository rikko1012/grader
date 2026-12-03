"""fa-1 (Codex decision E, 2026-12-03) on the hub card: the classic card prints 'Projected <confirmed || first-made>' and, when
confirmed, 'First made <forecast_at>'; the hub card's 'Projected at' row must mean the same time (review 2026-12-03: it printed
the first-made time while the classic card printed the confirmed time). The player file's forecast view carries confirmed_at only
when a forward run re-confirmed it later than forecast_at (sports/snapshots.forecast_view); workspace_sports._fc passes it on and
keeps `at` = forecast_at (the tracked / saved records' time). This module may not import sports (test_sports_isolation). Every
name, id and time is a TEST FIXTURE."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

import workspace_sports as ws

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
FIRST, CONF = "2026-01-31T21:00:00Z", "2026-01-31T23:30:00Z"


def _view(**extra):
    return {"forecast_id": "f1", "model_version": "sm-1", "forecast_at": FIRST, "line": 19.5, "projection_mean": 21.2,
            "reason_codes": [], "contributions": [], "detail": {"interval": [15, 27], "median": 21}, **extra}


def test_fc_carries_the_confirmed_time_only_when_the_player_file_has_one():
    plain = ws._fc(_view())
    assert plain["at"] == FIRST and "confirmed_at" not in plain                       # unconfirmed: the payload of before
    conf = ws._fc(_view(confirmed_at=CONF, confirmed_rule="fa-1", source_as_of={"schedule": CONF}))
    assert conf["at"] == FIRST and conf["confirmed_at"] == CONF                        # first-made time kept as `at`
    assert {k: v for k, v in conf.items() if k != "confirmed_at"} == plain
    assert "source_as_of" not in conf and "confirmed_rule" not in conf


RENDER = """
import {readFileSync} from 'node:fs';
import {panels} from %s;
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const P = panels({esc, pct: v => (v * 100).toFixed(1) + '%%', when: x => 'T<' + x + '>', sideWord: s => s === 'over' ? 'Over' : 'Under'});
const inp = JSON.parse(readFileSync(process.argv[2], 'utf8'));
console.log(JSON.stringify(inp.map(([r, doc]) => P.factors(r, doc))));
"""


def _render(tmp_path, pairs):
    js = tmp_path / "render.mjs"
    js.write_text(RENDER % json.dumps((ROOT / "web" / "upgrade-cards.js").as_uri()), encoding="utf-8")
    data = tmp_path / "pairs.json"
    data.write_text(json.dumps(pairs), encoding="utf-8")
    out = subprocess.run([NODE, str(js), str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@pytest.mark.skipif(not NODE, reason="node is not installed")
def test_hub_card_projected_at_matches_the_classic_card(tmp_path):
    r = {"sport": "nba", "offer": {"line": 19.5, "platform": "prizepicks"}, "market": {"stat": "points", "stat_label": "Points"},
         "player": {"name": "Fixture Forward", "opponent": "OPP"}, "scout": {}}

    def doc(fc):
        return {"sports_card": {"part": None, "part_label": "Minutes", "games": [], "forecast": fc, "detail": None, "quotes": [],
                                "kalshi": [], "engine": None}}
    plain, conf = _render(tmp_path, [[r, doc(ws._fc(_view()))], [r, doc(ws._fc(_view(confirmed_at=CONF)))]])
    assert f"<dt>Projected at</dt><dd>T&lt;{FIRST}&gt;</dd>" in plain and "First made" not in plain
    assert f"<dt>Projected at</dt><dd>T&lt;{CONF}&gt;</dd>" in conf                 # = app.js 'Projected ' + (confirmed_at || forecast_at)
    assert f"<dt>First made</dt><dd>T&lt;{FIRST}&gt;</dd>" in conf                   # = app.js Details 'First made <forecast_at>.'
    for banned in ("stale", "unsure", "not confirmed", "outdated", "re-checked"):   # owner rule: plain facts only
        assert banned not in conf.lower(), banned
