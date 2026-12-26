"""combined-1204 review fixes (2026-12-04): Auto-build legs held since generation print no chance (hub card, EV card,
batch status), sided withheld rows print no chance element (scoutCell / ladderScout), and the preview workspace's draft leg
reads the live hold. Node renders use the real functions cut from web/*.js (the pb-2 harness pattern)."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NODE = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

BATCH_JS = r"""
const fs = require("fs");
const up = fs.readFileSync(process.argv[2], "utf8").replace(/\r\n/g, "\n");
function block(src, start, end) { const i = src.indexOf(start); if (i < 0) throw new Error("no " + start); const j = src.indexOf(end, i); return src.slice(i, j + end.length); }
const code = block(up, "  const CURRENT_MS = 10 * 60000;", "\n  }\n") + block(up, "  function legWithheld(l) {", "\n  }\n");
const cap = s => s ? s[0].toUpperCase() + s.slice(1) : s;
const make = new Function("R", "offerKey", "serverNow", "cap", code + "\nreturn {batchStatus, legWithheld};");
const now = Date.parse("2099-01-01T00:00:00Z");
const leg = {id: "L1", sport: "nfl", book: "prizepicks", row_id: "r1", event_id: "ev", side: "under", line: 3.5, rev: 7,
             start_utc: "2099-01-01T05:00:00Z", shown_p: 0.86};
const batch = {built_at: new Date(now - 60000).toISOString(), slips: [{legs: [leg], all_hit: 0.86}]};
const row = (held) => ({event: {id: "ev", start_utc: "2099-01-01T05:00:00Z", status: "scheduled"},
  offer: {line: 3.5, revision: 7, under: {offered: true}, over: {offered: true}},
  scout: held ? {p_over: null, p_under: null, chance_withheld: true, hold: {short: "Under 5 player games", reason: "Held: the model rates this player outside the range it was tested on"}}
              : {p_over: 0.14, p_under: 0.86}});
const run = (r) => { const B = make({boards: {nfl: {recs: new Map([["k", r]])}}}, () => "k", () => now, cap);
  const st = B.batchStatus(batch, now, null); return {state: st.state, slip: st.slips[0].state, leg: st.legs.L1, wh: B.legWithheld(leg)}; };
console.log(JSON.stringify({held: run(row(true)), live: run(row(false))}));
"""


@NODE
def test_a_batch_leg_held_since_generation_is_refused_and_the_slip_needs_recheck(tmp_path):
    """A batch built 1 minute before its leg's line became held: within CURRENT_MS the leg used to read 'unchanged' and the
    slip 'current'. Now the leg is refused with the hold reason and the slip / batch need a recheck; an unheld row keeps
    today's reading."""
    js = tmp_path / "batch.js"
    js.write_text(BATCH_JS, encoding="utf-8")
    res = subprocess.run(["node", str(js), str(ROOT / "web" / "upgrade.js")], capture_output=True, text=True,
                         encoding="utf-8", timeout=60)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    assert out["live"]["state"] == "current" and out["live"]["slip"] == "current" and out["live"]["wh"] is False
    assert out["live"]["leg"]["state"] == "unchanged"
    h = out["held"]
    assert h["state"] == "needs_recheck" and h["slip"] == "needs_recheck" and h["wh"] is True
    assert h["leg"]["state"] == "refused"
    assert h["leg"]["text"] == "Held: the model rates this player outside the range it was tested on"
    assert "%" not in json.dumps(h)


def test_generated_cards_print_no_chance_for_a_withheld_leg_and_no_slip_chance():
    """Hub generated card: the leg's <b>NN%</b> (and its 'at generation' tag) is left out for a withheld leg, and the slip's
    all-hit chance / expected return (which multiply that chance in) are not shown; the exposure range skips such slips.
    EV generated card: no 'Grader NN% at generation' line for a withheld leg. legWithheld is exported to the modules."""
    up = (ROOT / "web" / "upgrade.js").read_text(encoding="utf-8")
    hub = (ROOT / "web" / "upgrade-hub.js").read_text(encoding="utf-8")
    ev = (ROOT / "web" / "upgrade-ev.js").read_text(encoding="utf-8")
    assert "generateBatch, entryIssue, trackedProps, batchStatus, legWithheld, serverNow" in up
    assert "const legWh=l=>refused.has(l.id)||!!(C.legWithheld&&C.legWithheld(l));" in hub
    assert "${legWh(l)?'':`<b>${pct(l.shown_p)}</b>" in hub and "</div><b>${pct(l.shown_p)}</b>" not in hub
    assert "const metrics=[anyWh?'':num(s.all_hit)?" in hub and "!anyWh&&s.ev&&num(s.ev.ev)?" in hub
    assert "exposureHtml(b,legWh)" in hub
    assert "slips.filter(s=>!s.legs.some(withheld||C.legWithheld||(()=>false))).map(s=>s.all_hit)" in hub
    assert "${C.legWithheld&&C.legWithheld(l)?'':`<small>Grader ${pct(l.shown_p)} at generation</small>`}" in ev
    assert ev.count("pct(l.shown_p)") == 1
    # the EV module only sees what the hub's paint context hands it: without this the EV guard above is a no-op
    assert "useGenerated:C.useGenerated,legWithheld:C.legWithheld,addLeg" in hub


CELL_JS = r"""
const fs = require("fs");
const hub = fs.readFileSync(process.argv[2], "utf8").replace(/\r\n/g, "\n");
function block(src, start, end) { const i = src.indexOf(start); if (i < 0) throw new Error("no " + start); const j = src.indexOf(end, i); return src.slice(i, j + end.length); }
const pct = p => (typeof p !== "number" ? "--" : (p * 100).toFixed(1) + "%"), num = v => typeof v === "number" && Number.isFinite(v);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const code = block(hub, "  const disp=s=>", ";\n") + block(hub, "  const pushTip=s=>", "};\n") + block(hub, "  const chanceSpan=", "};\n")
  + block(hub, "  function scoutCell(r) {", "\n  }\n") + block(hub, "  function ladderScout(q) {", "\n  }\n");
const stub = new Proxy({}, {has: (t, k) => !(k in globalThis), get: (t, k) => (k === Symbol.unscopables ? undefined : t[k] !== undefined ? t[k] : () => "")});
const env = (o) => new Proxy(o, {has: (t, k) => k in t || !(k in globalThis), get: (t, k) => (k === Symbol.unscopables ? undefined : k in t ? t[k] : stub[k])});
const make = new Function("E", "with (E) {\n" + code + "\nreturn {scoutCell, ladderScout};\n}");
const E = env({pct, esc, num, C: {oneSided: () => null}, H: {showEdge: false}, NEXT: false, offFact: () => null, notOffered: () => false,
               P: () => false, sideWord: s => (s === "over" ? "Over" : "Under"),
               gradeChip: x => (x.scout.grade ? `<span class="h-grade">${x.scout.grade}</span>` : "Lean"), belowChip: () => "", bandChip: () => ""});
const F = make(E);
const rec = (wh) => ({sport: "tennis", offer: {platform: "prizepicks", over: {offered: true}, under: {offered: true}},
  scout: wh ? {side: "under", grade: "Lean", p_side: null, p_over: null, p_under: null, chance_withheld: true, hold: {short: "No player matches", reason: "x"}}
            : {side: "under", grade: "A", p_side: 0.71, p_over: 0.29, p_under: 0.71}});
console.log(JSON.stringify({held: [F.scoutCell(rec(true)), F.ladderScout(rec(true))], live: [F.scoutCell(rec(false)), F.ladderScout(rec(false))]}));
"""


@NODE
def test_sided_withheld_expansion_row_prints_no_chance_element(tmp_path):
    """An ecw-1 held soccer / tennis Lean keeps scout.side: the board cell and the card ladder print no chance element (no
    '--' placeholder, no 'Grader chance' aria label); an unheld sided row keeps its chance."""
    js = tmp_path / "cell.js"
    js.write_text(CELL_JS, encoding="utf-8")
    res = subprocess.run(["node", str(js), str(ROOT / "web" / "upgrade-hub.js")], capture_output=True, text=True,
                         encoding="utf-8", timeout=60)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    for html in out["held"]:
        assert "--" not in html and "Grader chance" not in html and "%" not in html, html
        assert "Under" in html
    assert "71.0%" in out["live"][0] and "Grader chance (model estimate) 71.0%" in out["live"][0]
    assert "71.0%" in out["live"][1]


def test_preview_workspace_draft_leg_reads_the_live_hold():
    """/preview/workspace: a draft leg whose live record withholds its chance prints the side and hold, never the saved %."""
    src = (ROOT / "web" / "workspace.js").read_text(encoding="utf-8")
    assert ("const live = findOffer(l.book, l.row_id), held = !!(live && live.event.id === l.event_id && live.scout && "
            "live.scout.chance_withheld);") in src
    assert 'const read = held ? esc(cap(l.side) + (live.scout.hold && live.scout.hold.short ? " · " + live.scout.hold.short : ""))' in src
