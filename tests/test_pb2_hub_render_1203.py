"""pb-2 (Codex decision 2026-12-03 A) on the hub card, RENDERED (review 2026-12-03 blocker): the decision strip
(#hub-decision .h-dec-chance, which web/v3/player.js mirrors into the v3 pick), the "Why" scout fact and the slip tray
leg print the chance on the record's basis - excluding pushes on an excl_push record (NBA whole line) - never the raw
P(win) under 50% beside a letter. The blocks are cut out of web/upgrade-hub.js / web/upgrade.js and run in node with
the real print helpers (upgrade.js printedChanceOf / chanceNote) over the pb-2 grid records (workspace_sports.record_of).
chanceOf stays the RAW chance: makeLeg.shown_p is what the server's slip check compares with x.po / x.pu."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.test_pb2_surfaces_1203 import GRID, LETTERS, _records

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

HARNESS = r"""
const fs = require("fs");
const hub = fs.readFileSync(process.argv[2], "utf8").replace(/\r\n/g, "\n");
const up = fs.readFileSync(process.argv[3], "utf8").replace(/\r\n/g, "\n");
const recs = JSON.parse(fs.readFileSync(process.argv[4], "utf8"));
function block(src, start, end) { const i = src.indexOf(start); if (i < 0) throw new Error("no " + start); const j = src.indexOf(end, i); return src.slice(i, j + end.length); }
const pct = p => (typeof p !== "number" ? "--" : (p * 100).toFixed(1) + "%"), isNum = v => typeof v === "number" && Number.isFinite(v);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
// upgrade.js: the raw chance and the print helpers, as written
const helpers = [block(up, "  const chanceOf = (rec, side) =>", ";\n"), block(up, "  const shownBasis = (rec) =>", "};\n"),
                 block(up, "  const printedChanceOf = (rec, side) =>", "};\n"), block(up, "  const printedSide = (rec) =>", "};\n"),
                 block(up, "  const chanceNote = (rec) =>", "};\n"), block(up, "  function layerShown(l) {", "\n  }\n"), block(up, "  function legPrinted(l) {", "\n  }\n")].join("");
const U = new Function("pct", "isNum", "R", "offerKey", helpers + "\nreturn {chanceOf, printedChanceOf, chanceNote, legPrinted};");
// every other hub helper is a stub (returns ""): only the chance, the grade chip and the side words matter here
const stub = new Proxy({}, {has: (t, k) => !(k in globalThis), get: (t, k) => (k === Symbol.unscopables ? undefined : t[k] !== undefined ? t[k] : () => "")});
const env = (o) => new Proxy(o, {has: (t, k) => k in t || !(k in globalThis), get: (t, k) => (k === Symbol.unscopables ? undefined : k in t ? t[k] : stub[k])});
// The display now calls the real book ordering helper, which must return an array.
const code = block(hub, "  function visibleSiblings(r){", "\n  }\n") + block(hub, "  function myBooks(rows,r){", "}\n") + block(hub, "  function decisionHtml(r) {", "\n  }\n") + block(hub, "  function whyFacts(r) {", "\n  }\n");
const make = new Function("E", "with (E) {\n" + code + "\nreturn {decisionHtml, whyFacts};\n}");
const out = recs.map(r => {
  const boards = {nba: {recs: new Map([["k", r]])}, nfl: {recs: new Map([["k", r]])}};
  const Ux = U(pct, isNum, {boards}, () => "k");
  const C = {printedChanceOf: Ux.printedChanceOf, chanceNote: Ux.chanceNote, chanceOf: Ux.chanceOf, siblings: () => [r], onSlip: () => false,
             oneSided: () => null, started: () => false, lineLabel: () => "Standard", tallies: () => ({}), SPORTS: {}};
  const side = r.scout.side || "over";
  const E = env({SZ: {on: () => false, read: () => null, of: () => null, words: t => t}, H: {histSide: side, detailState: "ready", detailDoc: null}, C, pct, esc, num: isNum, R: {me: {features: {}}}, ctxRows: () => [], windowTally: () => null,
                 retiredContract: () => false, displayStake: s => s, sideWord: s => (s === "over" ? "Over" : "Under"), key: () => "k",
                 gradeChip: x => (x.scout.grade ? `<span class="h-grade">${x.scout.grade}</span>` : "")});
  const H = make(E);
  let why = null;
  try { const w = H.whyFacts(r); why = (w && w.scout || []).map(f => f.html); } catch (e) { why = "ERR " + e.message; }
  const leg = {sport: r.sport, book: r.offer.platform, row_id: r.offer.offer_id, event_id: r.event.id, side, shown_p: Ux.chanceOf(r, side)};
  return {dec: H.decisionHtml(r), why, tray: Ux.legPrinted(leg), raw: Ux.chanceOf(r, side),
          trayGone: U(pct, isNum, {boards: {}}, () => "k").legPrinted(Object.assign({}, leg, r.scout.shown ? {shown_d: Ux.printedChanceOf(r, side)} : {}))};
});
console.log(JSON.stringify(out));
"""


def _render(monkeypatch, tmp_path):
    pairs = _records(monkeypatch)
    data = tmp_path / "recs.json"
    data.write_text(json.dumps([rec for _, rec in pairs]), encoding="utf-8")
    js = tmp_path / "hub.js"
    js.write_text(HARNESS, encoding="utf-8")
    res = subprocess.run(["node", str(js), str(ROOT / "web" / "upgrade-hub.js"), str(ROOT / "web" / "upgrade.js"), str(data)],
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert res.returncode == 0, res.stderr
    return list(zip(pairs, json.loads(res.stdout)))


def _printed(s):
    sh = s.get("shown")
    return sh["p_side"] if sh else s["p_side"]


def test_decision_strip_prints_the_board_rows_chance_never_a_raw_sub_50_beside_a_letter(monkeypatch, tmp_path):
    seen = excl_sub50 = 0
    for (c, rec), o in _render(monkeypatch, tmp_path):
        s = rec["scout"]
        m = re.search(r'<div class="h-dec-chance"><b title="([^"]*)"([^>]*)>([^<]*)</b>(.*?)</div>', o["dec"], re.S)
        assert m, (c["name"], o["dec"])
        title, attrs, chance, rest = m.groups()
        if not (s.get("side") and s.get("grade") in LETTERS):
            continue
        seen += 1
        assert 'class="h-grade"' in rest, c["name"]                         # the letter IS beside this chance
        assert chance == "%.1f%%" % (_printed(s) * 100), (c["name"], chance, s)   # = the board row / card panel number
        assert float(chance.rstrip("%")) >= 50.0, (c["name"], chance)
        if s.get("shown"):
            assert title.startswith("Chance excluding pushes · push %.1f%%" % (s["shown"]["p_push"] * 100)), c["name"]
            assert 'data-basis="excl_push"' in attrs, c["name"]
            if s["p_side"] < 0.5:
                excl_sub50 += 1
                assert "%.1f%%" % (s["p_side"] * 100) not in o["dec"], (c["name"], o["dec"])
        else:
            assert title.startswith("Grader chance (model estimate) · "), c["name"]   # caption audit 2026-12-04
    assert seen >= 12 and excl_sub50 >= 4                                    # the reviewer's rows: raw < 50%, lettered


def test_why_fact_states_the_printed_chance_and_colours_by_it(monkeypatch, tmp_path):
    n = 0
    for (c, rec), o in _render(monkeypatch, tmp_path):
        s = rec["scout"]
        if not (s.get("side") and s.get("grade") in LETTERS):
            continue
        assert isinstance(o["why"], list), (c["name"], o["why"])
        lead = next((h for h in o["why"] if " chance " in h), None)
        if lead is None:
            continue
        n += 1
        pc = float(re.search(r"<b>(\d+\.\d)%</b> chance", lead).group(1))
        assert pc == round(_printed(s) * 100, 1) and pc >= 50.0, (c["name"], lead)
        assert ("excluding pushes" in lead) == bool(s.get("shown")), (c["name"], lead)
    assert n >= 12


def test_slip_tray_leg_prints_the_printed_chance_and_shown_p_stays_raw(monkeypatch, tmp_path):
    n = 0
    for (c, rec), o in _render(monkeypatch, tmp_path):
        s = rec["scout"]
        if not s.get("side") or s.get("p_side") is None:
            continue
        n += 1
        assert o["raw"] == s["p_side"], c["name"]                            # makeLeg.shown_p = the raw chance (server check)
        assert o["tray"] == _printed(s) and o["trayGone"] == _printed(s), c["name"]
        if s.get("grade") in LETTERS:
            assert o["tray"] >= 0.5, c["name"]
    assert n >= 12


def test_hub_and_research_drawer_print_only_through_the_print_helpers():
    """No print site in the hub reads the raw chance any more: C.chanceOf (raw) is left to makeLeg.shown_p."""
    hub = (ROOT / "web" / "upgrade-hub.js").read_text(encoding="utf-8")
    assert "C.chanceOf(" not in hub and hub.count("C.printedChanceOf(r,side)") == 3
    up = (ROOT / "web" / "upgrade.js").read_text(encoding="utf-8")
    body = "\n".join(ln for ln in up.replace("\r\n", "\n").split("\n")
                     if not ln.startswith(("  const chanceOf = ", "  const printedChanceOf = ")))
    body = re.sub(r"  function legPrinted\(l\) \{.*?\n  \}\n", "", body, flags=re.S)       # the helpers themselves
    assert len(re.findall(r"(?<![A-Za-z])chanceOf\(", body)) == 1             # every other read prints the printed chance
    assert "shown_p: chanceOf(r, side)," in up                              # the one raw use: the leg the server checks
    assert "sp = printedSide(o);" in up and "${pct(legPrinted(l))}" in up
    player = (ROOT / "web" / "v3" / "player.js").read_text(encoding="utf-8")
    assert "var ch = dec.querySelector('.h-dec-chance > b')" in player      # the v3 pick mirrors the strip above


def test_grid_still_has_the_reviewers_case():
    """Ausar Thompson-like rows: an NBA whole line, a side, a letter, raw P(win) under 50%."""
    assert sum(1 for c in GRID if c["league"] == "nba" and c["x"].get("pbasis") == "excl_push" and c["x"].get("ln")
               and c["x"].get("gr") in LETTERS and c["x"]["pl"] < 0.5) >= 4


FALLBACK = r"""
const fs = require("fs");
const hub = fs.readFileSync(process.argv[2], "utf8").replace(/\r\n/g, "\n");
const up = fs.readFileSync(process.argv[3], "utf8").replace(/\r\n/g, "\n");
const recs = JSON.parse(fs.readFileSync(process.argv[4], "utf8"));
function block(src, start, end) { const i = src.indexOf(start); if (i < 0) throw new Error("no " + start); const j = src.indexOf(end, i); return src.slice(i, j + end.length); }
const pct = p => (typeof p !== "number" ? "--" : (p * 100).toFixed(1) + "%"), isNum = v => typeof v === "number" && Number.isFinite(v);
const U = new Function("pct", "isNum", [block(up, "  const chanceOf = (rec, side) =>", ";\n"), block(up, "  const shownBasis = (rec) =>", "};\n"),
                 block(up, "  const printedChanceOf = (rec, side) =>", "};\n"), block(up, "  const chanceNote = (rec) =>", "};\n")].join("")
                 + "\nreturn {printedChanceOf, chanceNote};")(pct, isNum);
// the hub's own fallback (a pre-pb-2 upgrade.js passes neither helper to mount): C = {} -> the hub defines both
const H = new Function("C", "pct", "num", [block(hub, "  const disp=s=>", ";\n"), block(hub, "  const pushTip=s=>", "};\n"),
                 block(hub, "  if(typeof C.printedChanceOf!=='function')", ";};\n"), block(hub, "  if(typeof C.chanceNote!=='function')", ";\n")].join("")
                 + "\nreturn C;")({}, pct, isNum);
console.log(JSON.stringify(recs.map(r => ["over", "under"].map(sd => [H.printedChanceOf(r, sd), U.printedChanceOf(r, sd)]).concat([[H.chanceNote(r), U.chanceNote(r)]]))));
"""


def test_hub_fallback_print_helpers_match_upgrade_js(monkeypatch, tmp_path):
    """Deploy race: a page still running a pre-pb-2 upgrade.js imports the new hub.js and passes no C.printedChanceOf /
    C.chanceNote. The hub then defines them itself; they must print exactly what upgrade.js prints (the chance excluding
    pushes and its note on an excl_push record, the raw chance otherwise) - never fall back to the raw chance."""
    pairs = _records(monkeypatch)
    data = tmp_path / "recs.json"
    data.write_text(json.dumps([rec for _, rec in pairs]), encoding="utf-8")
    js = tmp_path / "fallback.js"
    js.write_text(FALLBACK, encoding="utf-8")
    res = subprocess.run(["node", str(js), str(ROOT / "web" / "upgrade-hub.js"), str(ROOT / "web" / "upgrade.js"), str(data)],
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert res.returncode == 0, res.stderr
    excl = 0
    for (c, rec), rows in zip(pairs, json.loads(res.stdout)):
        for hub_v, up_v in rows:
            assert hub_v == up_v, (c["name"], rows)
        if rec["scout"].get("shown"):
            excl += 1
            assert rows[2][0].startswith("Chance excluding pushes · push "), (c["name"], rows)
    assert excl >= 4
