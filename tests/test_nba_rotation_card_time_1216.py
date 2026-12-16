"""A cached NBA minutes estimate refers to the lineup at projection time."""
from pathlib import Path
import shutil
import subprocess

import pytest


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_cached_starter_label_uses_the_selected_projection_time():
    hub = (Path(__file__).resolve().parents[1] / "web/upgrade-hub.js").read_text(encoding="utf8")
    start = hub.index("  function rotationHtml(r)")
    fn = hub[start:hub.index("  function decisionHtml(r)", start)]
    # The held Dec 15 full-game rebound line was still served with this earlier estimate.
    js = """
const assert = require('node:assert/strict');
const num=Number.isFinite, esc=String, when=t=>t.slice(11,16);
const r={sport:'nba', offer:{line:3.5}, scout:{projection:3.832692, side:null, grade:null, units:null,
    forecast_at:'2026-12-16T02:17:29Z', confirmed_at:'2026-12-16T03:01:13Z',
    projection_at:'2026-12-16T03:43:10Z', chance_withheld:true,
    rotation:{minutes:28.34, games:20, role:'starter', out:0}}};
const before=JSON.stringify(r);
const text=rotationHtml(r);
assert.ok(text.includes('Starter in 03:43 estimate') && !text.includes('Confirmed starter'));
assert.ok(text.includes('28.3 min projected'));
assert.equal(JSON.stringify(r),before);
r.scout.projection_at='bad clock';
assert.ok(rotationHtml(r).includes('Starter when projected'));
r.scout.rotation.role='bench';
assert.ok(rotationHtml(r).includes('Confirmed bench'));
r.scout.rotation.role='recent';
assert.ok(rotationHtml(r).includes('Recent rotation'));
r.scout.rotation.role='starter';
r.sport='cbb';
assert.ok(rotationHtml(r).includes('Recent rotation'));
r.sport='nba';
r.scout.projection=null;
assert.equal(rotationHtml(r),'');
"""
    subprocess.run(["node", "-e", fn + js], check=True, timeout=10)
