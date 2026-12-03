"""pb-2 (Codex decision 2026-12-03 A) on the classic sheets, Compare and My picks surfaces, RENDERED in node over the pb-2
grid (sports/tests/fixtures/pb2_surface_grid.json = board_view.quote_x): review 2026-12-03 found that reverting the print
code of web/sports/sheets.js (cells and Over / Under sort), compare.js (card and side-by-side) and picks.js (the tracked
chance's basis label) left every test green. Each surface now prints through one exported helper, checked here:

  - a row with a letter never prints its lean side under 50%; an excl_push row prints the chance excluding pushes with
    "Chance excluding pushes" and the push chance, never the raw P(win) when that is under 50%
  - sheets' Over / Under sort reads the printed chance (= the cell)
  - Compare's side-by-side keeps the projection (r.scout.mu) beside the printed chances"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GRID_FIX = Path(__file__).resolve().parent / "fixtures" / "pb2_surface_grid.json"
LETTERS = ("A", "B", "C", "Lean")
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

JS = r"""
const path = require("path");
const web = process.argv[1];
const R = require(path.join(web, "table.js")), SH = require(path.join(web, "sheets.js")), CM = require(path.join(web, "compare.js"));
const G = JSON.parse(require("fs").readFileSync(process.argv[2], "utf8"));
const T = "2026-12-03T20:59:00Z", NOW = Date.parse("2026-12-03T21:00:00Z");
console.log(JSON.stringify(G.map(c => {
  const fc = {f1: {id: "f1", m: "sm-1", mu: c.mu, po: c.po, pu: c.pu, pp: c.pp, at: T}};
  const m = {k: "k1", pid: "p1", n: "P", tm: "LAC", st: c.stat, e: c.league + ":espn:1",
             ev: {start_utc: "2026-12-03T23:00:00Z", status: "scheduled"},
             mk: c.mk ? {l: c.line, c: c.mk, at: {}} : null, q: [{r: "r1", p: c.platform, l: c.line, o: [1, 1], t: T, f: "f1", x: c.x}], kn: []};
  const r = R.propRow(m, m.q[0], {fc: fc, view: {}, now: NOW});
  return {name: c.name, lean: r.lean, grade: r.grade || null, mu: r.scout ? r.scout.mu : null,
          over: SH.chanceCell(r, "over"), under: SH.chanceCell(r, "under"), kOver: SH.keys.over(r), kUnder: SH.keys.under(r),
          cmp: CM.printed(r), side: CM.sideBySide([r])[0]};
})));
"""


def _run():
    res = subprocess.run(["node", "-e", JS, str(ROOT / "web" / "sports"), str(GRID_FIX)], capture_output=True, text=True,
                         encoding="utf-8", timeout=60)
    assert res.returncode == 0, res.stderr
    grid = {c["name"]: c for c in json.loads(GRID_FIX.read_text(encoding="utf-8"))}
    return [(grid[o["name"]], o) for o in json.loads(res.stdout)]


def _shown(c, side):
    p = c["po"] if side == "over" else c["pu"]
    return p / (1 - c["pp"]) if c["x"].get("pbasis") == "excl_push" else p


def test_sheets_cells_and_sort_print_the_row_basis_never_a_sub_50_lean_beside_a_letter():
    lettered = excl = 0
    for c, o in _run():
        x = c["x"]
        for side in ("over", "under"):
            cell = o[side]
            assert abs(cell["p"] - _shown(c, side)) < 1e-9, (c["name"], side, cell)
            assert abs(float(cell["txt"].rstrip("%")) - _shown(c, side) * 100) <= 0.05 + 1e-9, (c["name"], cell)
            assert o["k" + side.title()] == cell["p"], c["name"]              # the Over / Under sort = the printed cell
            if x.get("pbasis") == "excl_push":
                t = cell["title"]
                assert t.startswith("Chance excluding pushes · push ") and abs(float(t[31:].rstrip("%")) - c["pp"] * 100) <= 0.05 + 1e-9, t
            else:
                assert cell["title"] == "", c["name"]
        if o["grade"] in LETTERS and o["lean"]:
            lettered += 1
            assert o[o["lean"]]["p"] >= 0.5, (c["name"], o)
            if x.get("pbasis") == "excl_push" and x["pl"] < 0.5:
                excl += 1
                assert float(o[o["lean"]]["txt"].rstrip("%")) >= 50.0, c["name"]     # never the raw P(win) under 50%
    assert lettered >= 12 and excl >= 4


def test_compare_prints_the_row_basis_and_keeps_the_projection():
    lettered = 0
    for c, o in _run():
        p, sb = o["cmp"], o["side"]
        assert abs(p["po"] - _shown(c, "over")) < 1e-9 and abs(p["pu"] - _shown(c, "under")) < 1e-9, c["name"]
        assert p["ex"] == (c["x"].get("pbasis") == "excl_push"), c["name"]
        assert (sb["po"], sb["pu"]) == (p["po"], p["pu"]), c["name"]
        assert sb["mu"] == o["mu"] == c["mu"], (c["name"], sb)                # the projection column is the scout's
        if o["grade"] in LETTERS and o["lean"]:
            lettered += 1
            assert p["po" if o["lean"] == "over" else "pu"] >= 0.5, (c["name"], p)
    assert lettered >= 12


def test_compare_card_and_sheet_rows_print_through_the_helpers():
    """The DOM code (no node render: it needs the shell) prints the helpers' values only."""
    sh = (ROOT / "web" / "sports" / "sheets.js").read_text(encoding="utf-8")
    assert sh.count('(overShown(r) ? cell("over") : ') == 1 and sh.count('(underShown(r) ? cell("under") : ') == 1
    assert "var c = chanceCell(r, s);" in sh and not re.search(r"pctTxt\((?:sc|sh)(?: && sc)?\.p[ou]\)", sh)
    cm = (ROOT / "web" / "sports" / "compare.js").read_text(encoding="utf-8")
    assert "var sh = printed(r) || {}, ex = sh.ex;" in cm and "r.shown || sc" not in cm


def test_my_picks_chance_text_states_the_basis_of_a_tracked_excl_pick():
    picks_js = ROOT / "web" / "sports" / "picks.js"
    views = [{"p_side": 0.5474, "chance_basis": "excl_push", "p_push": 0.05, "model_version": "sm-1", "forecast_id": "f1"},
             {"p_side": 0.58, "chance_basis": "incl_push", "model_version": "sm-1", "forecast_id": "f2"},
             {"p_side": 0.58, "model_version": "sm-1"}]
    js = "const P = require(process.argv[1]); console.log(JSON.stringify(JSON.parse(process.argv[2]).map(P.chanceText)));"
    res = subprocess.run(["node", "-e", js, str(picks_js), json.dumps(views)], capture_output=True, text=True,
                         encoding="utf-8", timeout=60)
    assert res.returncode == 0, res.stderr
    ex, inc, old = json.loads(res.stdout)
    assert ex["chance"] == "54.7% · Chance excluding pushes · push 5.0%"
    assert inc["chance"] == "58.0%" and old["chance"] == "58.0%"
