"""Line comparison cannot add a side or infer terms an app did not publish."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest

import workspace_api as api
import workspace_market_edge as edge
from tests.test_dfs_platforms_1209 import _derive, rec


def cs2(book, over, under, line=13.5):
    return api.record_of(dict(nick="example", prop="kills", scope="1", line=line, side="More" if over else "Less",
                              p=.57, proj=14.5, grade="B-", book=book, odds_type="standard", id="1",
                              match_id="hltv:1", over_available=over, under_available=under, team_name="Team",
                              opp_name="Opponent", higher=1. if book == "underdog" and over else None,
                              lower=1. if book == "underdog" and under else None))


def best(monkeypatch, records):
    monkeypatch.setattr(edge, "_extra_records", lambda *_: [])
    return edge.best_lines(None, "cs2", records, {}, 10.)[edge.prop_key(records[0])]


@pytest.mark.parametrize("side", ["over", "under"])
def test_one_sided_line_keeps_threshold_but_not_unverified_pp_payout(monkeypatch, side):
    other = "under" if side == "over" else "over"
    row = cs2("prizepicks", side == "over", side == "under")
    assert row["market"]["line_type"] == "standard"
    out = best(monkeypatch, [row])
    assert other not in out and out[side]["line"] == 13.5 and out[side]["needs"] is None
    both = best(monkeypatch, [cs2("prizepicks", True, True)])
    assert both[side]["needs"] == pytest.approx(3 ** -.5, abs=1e-6)
    ud = best(monkeypatch, [cs2("underdog", True, True)])
    assert ud[side]["needs"] == pytest.approx(3.5 ** -.5, abs=1e-6)


def test_no_actionable_looking_chance_when_the_read_is_on_an_unoffered_side(monkeypatch):
    monkeypatch.delenv("SCOUT_OFFER_SIDES", raising=False)
    yes = {"offered": True, "payout": 1.8, "price": None}
    no = {"offered": False, "payout": None, "price": None}
    row = _derive(rec(side="under", p=.66, grade="B+"), 38.5, yes, no)
    fact = edge._fact(row)
    assert fact["h"] == "Under not offered" and not {"g", "p", "sd"}.intersection(fact)
    assert row["scout"]["p_side"] == .66
    ok = edge._fact(_derive(rec(side="over", p=.66, grade="B+"), 38.5, yes, no))
    assert ok["sd"] == "over" and ok["p"] == .66


@pytest.mark.skipif(not shutil.which("node"), reason="node required")
def test_real_gap_and_best_table_respect_actual_sides_and_terms(monkeypatch):
    current = cs2("underdog", True, True)
    b = best(monkeypatch, [current, cs2("prizepicks", True, False, 15.5)])
    one = best(monkeypatch, [cs2("prizepicks", True, False, 15.5)])
    both = best(monkeypatch, [cs2("prizepicks", True, True, 15.5)])
    js = (Path(__file__).parents[1] / "web" / "upgrade-hub.js").read_text(encoding="utf-8")
    gap = js[js.index("  function gapOf(r)"):js.index("  /* ui-1209: bump")]
    table = js[js.index("  function bestLinesHtml(r)"):js.index("  function statsTabHtml(r)")]
    cents = js[js.index("  const askCents = "):]
    cents = "const PICKEM = ['prizepicks', 'underdog'];" + cents[:cents.index("\n") + 1]
    data = json.dumps([current, b, one, both])
    program = """
const assert = require('node:assert/strict');
const [row, paired, single, ordinary] = """ + data + """;
let doc = paired;
const MX = {gap_min: 1}, bestOf = () => doc, mxDoc = () => doc, mxRow = () => null;
const mxWhy = () => '', gapChip = () => '', sportsbookId = () => false;
const sideWord = String, esc = String, pct = String, num = Number.isFinite;
""" + cents + gap + table + """
row.scout.side = 'over';
assert.equal(gapOf(row).line, 15.5);
row.scout.side = 'under';
assert.equal(gapOf(row), null);
doc = single;
assert(!bestLinesHtml(row).includes('Power 2-pick'));
doc = ordinary;
assert(bestLinesHtml(row).includes('Power 2-pick'));
"""
    subprocess.run(["node", "-e", program], check=True, timeout=15)
