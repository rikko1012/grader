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


def test_slip_leg_prints_the_board_basis_and_keeps_the_raw_chances():
    """Review 2026-12-03 minor: a classic slip / Auto-build leg on an NBA whole line printed the raw P(win) as "Grader
    chance" while the board row printed the same pick excluding pushes. leg_view now adds the printed chance (display only;
    p_win / p_loss / p_push stay raw for the joint / payout / EV code) and slips.js legRow prints it with its label."""
    from sports.slips import builder
    base = {"league": "nba", "p_win": 0.49, "p_loss": 0.46, "p_push": 0.05, "player": "P", "team": "LAC", "side": "over",
            "line": 20.0, "platform": "underdog", "stat": "points", "research_grade": "Lean"}
    v = builder.leg_view(base, tuple(base))
    assert (v["p_win"], v["p_loss"], v["p_push"]) == (0.49, 0.46, 0.05)
    assert v["chance_basis"] == "excl_push" and v["p_shown"] == round(0.49 / 0.95, 6)
    half = dict(base, line=20.5, p_win=0.56, p_loss=0.44, p_push=0.0)
    nfl = dict(base, league="nfl")
    for leg in (half, nfl):                                           # every other leg: main's view exactly
        assert builder.leg_view(leg, tuple(leg)) == {k: leg[k] for k in leg}
    js = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[1], "utf8").replace(/\r\n/g, "\n");
const i = src.indexOf("  function legRow(platform, l, extra) {"), j = src.indexOf("\n  }\n", i);
const stub = new Proxy({}, {has: (t, k) => !(k in globalThis), get: (t, k) => (k === Symbol.unscopables ? undefined : () => "")});
const E = new Proxy({esc: s => String(s ?? ""), pct: p => (p * 100).toFixed(1) + "%", L: {statOf: () => "Points", gradeHtml: g => "<i>" + g + "</i>"},
                     ctx: () => ({league: "nba"}), RESEARCH_TEXT: ""},
                    {has: (t, k) => k in t || !(k in globalThis), get: (t, k) => (k === Symbol.unscopables ? undefined : k in t ? t[k] : stub[k])});
const legRow = new Function("E", "with (E) {\n" + src.slice(i, j + 4) + "\nreturn legRow;\n}")(E);
console.log(JSON.stringify(JSON.parse(process.argv[2]).map(l => legRow(l.platform, l, ""))));
"""
    legs = [v, builder.leg_view(half, tuple(half))]
    res = subprocess.run(["node", "-e", js, str(ROOT / "web" / "sports" / "slips.js"), json.dumps(legs)], capture_output=True,
                         text=True, encoding="utf-8", timeout=60)
    assert res.returncode == 0, res.stderr
    ex, hl = json.loads(res.stdout)
    assert 'Chance excluding pushes <span class="ss-num">51.6%</span> (push 5.0%)' in ex and "49.0%" not in ex and "<i>Lean</i>" in ex
    assert 'Grader chance <span class="ss-num">56.0%</span>' in hl
