"""A probability from another read must not erase the player's own form."""
import json
import re
import shutil
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import grade_every
import workspace_listings as listings
from tests import test_fantasy_parts_view_1226 as sample
from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_board_first_1222 import board_of, stamp
from tests.test_market_ladders_1226 import slate
from tests.test_ui_v3_board_browser import ROW


def _row(monkeypatch, now):
    monkeypatch.setattr(sample, "NOW", now)
    view = listings.build("nba", None, slate(standard=False), now)
    row, = json.loads(view["body"])["records"]
    cut = row["offer"]["line"]
    read = SimpleNamespace(lines=None, one={cut: 1}, model={cut: (.08,)})
    held = grade_every._special_view(row, read, now)
    assert held["scout"]["side"] == "over" and held["scout"]["units"] == 0
    assert held["scout"]["grade"] is None and held["scout"]["projection"] is None
    assert held["point_estimate"] == row["point_estimate"]
    return held


@pytest.mark.parametrize("width", [320, 390, 1280])
def test_official_hold_keeps_independent_form_on_board(phone, monkeypatch, width):
    now = int(time.time())
    rec = _row(monkeypatch, now)
    body = board_of([rec], sport="nba", board_at=stamp(now))

    def setup(p):
        def board(route):
            if "sport=nba" not in route.request.url:
                return route.fallback()
            return route.fulfill(status=200, body=body, content_type="application/json")
        p.route(re.compile(r"/api/upgrade/board[?]"), board)

    p = phone(w=width, h=790, theme="light" if width == 320 else "dark",
              path="/#/board?sport=nba", setup=setup, wait='#hub-empty [data-hub="include-alts"]')
    assert not p.locator(ROW).count()
    p.locator('#hub-empty [data-hub="include-alts"]').tap()
    row = p.locator(ROW).first
    form = row.locator(".pc-n,.h-history-projection").filter(has_text="Form")
    form.wait_for(state="visible")
    assert f'{rec["point_estimate"]["projection"]:.1f}' in form.inner_text()
    assert "No grade" in form.get_attribute("title")
    text = row.inner_text()
    assert "52.0%" in text and "Alternate line" in text and "0U" in text
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth") and not p.errors


def test_board_form_cannot_grant_a_decision_or_outlast_evidence(monkeypatch):
    if not shutil.which("node"):
        pytest.skip("node required for board renderer")
    now = int(time.time())
    rec = _row(monkeypatch, now)
    src = (Path(__file__).resolve().parents[1] / "web/upgrade-hub.js").read_text("utf8")
    logic = src[src.index("  function pairedForm("):src.index("  function scoutCell(")]
    script = """
const assert=require('node:assert/strict'), window={}, esc=String, num=Number.isFinite;
const now=""" + str(now) + """, C={serverNow:()=>now*1000};
const r=""" + json.dumps(rec) + """;
""" + logic + """
const initial=JSON.stringify(r);
for(const basis of ['books','model']){
  let row=structuredClone(r);
  row.scout.ap=basis;
  assert.equal(historyProjection(row),''); // Do not take over the decision box or the standard-line note.
  assert(historyProjection(row,true).includes('Form'));
}
for(const change of [
  x=>x.inventory_until=now, x=>x.history_until=now, x=>x.price_pending=true,
  x=>x.stale=true,x=>x.state.kind='closed',x=>x.event.status='cancelled',
  x=>x.event.start_utc=new Date(now*1000).toISOString(),
  x=>x.event.lock_utc=new Date(now*1000).toISOString(),
  x=>x.offer.over.offered=false,x=>x.slip_ok=true,x=>x.scout.chance_withheld=true,
  x=>x.scout.grade='B',x=>x.scout.projection=17, x=>x.scout.units=.5,x=>x.scout.units_model=.5,
  x=>x.scout.hold=null, x=>x.scout.ap='form', x=>x.market.line_type='standard',
  x=>x.offer.platform='underdog', x=>x.point_estimate.n=2,x=>x.point_estimate.model='other',
  x=>x.point_estimate.projection=Infinity,x=>x.point_estimate=null,x=>x.view_only=false,
  x=>x.price_ladder_only=false, x=>x.research_only=false
]){
  const row=structuredClone(r);change(row);
  assert.equal(historyProjection(row,true),'',String(change));
}
assert.equal(JSON.stringify(r),initial);
"""
    subprocess.run(["node", "-"], input=script, text=True, encoding="utf8", check=True, timeout=15)
