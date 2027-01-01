"""pb-2 (Codex decision 2026-12-03 A) on the hub / card / Auto-build / EV surfaces (top-level modules - this directory never
imports sports, sports/tests/test_sports_isolation). The quotes are sports/tests/fixtures/pb2_surface_grid.json, pinned to
board_view.quote_x by sports/tests/test_as_shown_1203.py::test_grid_fixture_is_what_quote_x_serves.

  - no surface prints a letter beside a displayed chance under 50%: the workspace record (hub), the card's grade inputs
    and its rendered panel (upgrade-cards.js), the offer facts
  - EV / payout / break-even code keeps the platform push rules: it reads the RAW scout.p_side / p_over / p_under /
    p_push, unchanged from main (gradecore/parity, workspace_ev + gradecore/ev_board, slip_quality legs, offer_sides
    payout cover, the hub's edge / break-even chips)
  - pb-1 / n4s-1 rows stay Lean / 0U and are never Auto-build legs"""
import json
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
GRID = json.loads((ROOT / "sports" / "tests" / "fixtures" / "pb2_surface_grid.json").read_text(encoding="utf-8"))
LETTERS = ("A", "B", "C", "Lean")
NOW = datetime(2026, 12, 3, 21, tzinfo=timezone.utc)


def _doc(c):
    fc = {"f1": {"po": c["po"], "pu": c["pu"], "pp": c["pp"], "mu": c["mu"], "m": "sm-1", "at": "2026-12-03T00:00:00Z"}}
    ev = {"ev1": {"start_utc": "2026-12-03T23:00:00Z", "home": {"abbr": "NYK", "team_id": "t1"},
                  "away": {"abbr": "BOS", "team_id": "t2"}}}
    m = {"e": "ev1", "k": f"{c['league']}:ev1|p1|{c['stat']}|full_game", "st": c["stat"], "pid": f"{c['league']}:player:espn:1",
         "n": "A Player", "tm": "NYK", "tid": "t1", "mk": {"l": c["line"], "c": c["mk"], "at": {}} if c["mk"] else None}
    q = {"r": "r1", "p": c["platform"], "l": c["line"], "o": [1, 1], "t": "2026-12-03T20:00:00Z", "f": "f1", "x": c["x"]}
    return {"fc": fc, "events": ev, "stats": {c["stat"]: c["stat"].title()}}, m, q


def _records(monkeypatch):
    import workspace_sports as ws
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")
    return [(c, ws.record_of(c["league"], *_doc(c), {})[0]) for c in GRID]


def _card(rec, c):
    import card_grade_inputs as gi
    return gi.sports({"fid": "f1", "st": c["stat"]}, rec, {}, c["league"])


def _displayed(s):
    sh = s.get("shown")
    return sh["p_side"] if sh else s.get("p_side")


def test_no_record_or_card_shows_a_letter_beside_a_chance_under_50(monkeypatch):
    seen = 0
    for c, rec in _records(monkeypatch):
        s = rec["scout"]
        if s.get("grade") in LETTERS and s.get("side"):
            seen += 1
            assert _displayed(s) >= 0.5, (c["name"], s)
            assert s["side"] == c["x"]["ln"]
        g = _card(rec, c)
        if g.get("letter") or g.get("lean"):
            assert g["chance"] >= 0.5, (c["name"], g)
        if c["x"].get("pbasis") == "excl_push" and c["x"].get("ln"):
            assert s["chance_basis"] == "excl_push" and s["shown"]["p_side"] == c["x"]["pd"], c["name"]
            assert g["chance"] == c["x"]["pd"] and g["chance_rule"].startswith("Chance excluding pushes (push "), c["name"]
        elif c["league"] == "nba" and s.get("p_side") is not None:
            assert s["chance_basis"] == "incl_push" and "shown" not in s, c["name"]
    assert seen >= 12


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_rendered_card_panels_never_print_the_raw_chance_beside_a_letter(monkeypatch, tmp_path):
    pairs, cases = [], []
    for c, rec in _records(monkeypatch):
        g = _card(rec, c)
        if not (g.get("letter") or g.get("lean")):
            continue
        pairs.append([rec, {"grade_inputs": g}])
        cases.append((c, rec, g))
    js = tmp_path / "render.mjs"
    js.write_text("""
import {readFileSync} from 'node:fs';
import {panels} from %s;
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const P = panels({esc, pct: v => (v * 100).toFixed(1) + '%%', when: x => x, sideWord: s => s === 'over' ? 'Over' : 'Under'});
console.log(JSON.stringify(JSON.parse(readFileSync(process.argv[2], 'utf8')).map(([r, doc]) => P.grade(r, doc, {}))));
""" % json.dumps((ROOT / "web" / "upgrade-cards.js").as_uri()), encoding="utf-8")
    data = tmp_path / "pairs.json"
    data.write_text(json.dumps(pairs), encoding="utf-8")
    out = subprocess.run(["node", str(js), str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    html = json.loads(out.stdout)
    assert len(html) == len(cases) >= 12
    for (c, rec, g), h in zip(cases, html):
        assert "%.1f%%" % (g["chance"] * 100) in h, c["name"]
        raw = rec["scout"]["p_side"]
        if c["x"].get("pbasis") == "excl_push":
            assert "Chance excluding pushes (push " in h, c["name"]
            if raw < 0.5:
                assert "%.1f%%" % (raw * 100) not in h, (c["name"], h)      # the raw P(win) under 50% is never printed


def test_ev_break_even_and_payout_code_reads_the_raw_chances(monkeypatch):
    """The platform push rule stays where it was: every EV / break-even reader gets the RAW unconditional chances (scout.p_side
    / p_over / p_under / p_push = the forecast's own, exactly main's fields), and conditions them itself where its rule says
    so (gradecore/parity.no_push, gradecore/ev_board.no_push); the printed chance is only scout.shown."""
    from gradecore import ev_board, parity
    for c, rec in _records(monkeypatch):
        s = rec["scout"]
        if s.get("p_over") is None:
            continue
        assert (s["p_over"], s["p_under"], s["p_push"]) == (c["po"], c["pu"], c["pp"]), c["name"]
        if s.get("side"):
            raw = c["po"] if s["side"] == "over" else c["pu"]
            assert s["p_side"] == raw, c["name"]
            if s.get("shown"):                                 # the readers' own no-push rule gives the printed chance
                assert abs(parity.no_push(s["p_side"], s["p_push"]) - s["shown"]["p_side"]) < 1e-4, c["name"]
                other = s["p_under"] if s["side"] == "over" else s["p_over"]
                assert abs(ev_board.no_push(s["p_side"], other) - s["shown"]["p_side"]) < 1e-4, c["name"]
    src = (ROOT / "gradecore" / "parity.py").read_text(encoding="utf-8")
    assert 'return row(s.get("p_side"), side, o.get("platform")' in src and 'p_push=s.get("p_push")' in src
    wev = (ROOT / "workspace_ev.py").read_text(encoding="utf-8")
    assert '"p_model": sc.get("p_" + side), "p_model_other": sc.get("p_" + other)' in wev
    sq = (ROOT / "slip_quality.py").read_text(encoding="utf-8")
    assert 'p = sc["p_over"] if side == "over" else sc["p_under"]' in sq and '"p_push": sc.get("p_push") or 0.0' in sq
    osd = (ROOT / "offer_sides.py").read_text(encoding="utf-8")
    assert 'p = sc.get("p_side")                                 # the RAW chance: a push is not a win' in osd
    hub = (ROOT / "web" / "upgrade-hub.js").read_text(encoding="utf-8")
    for pin in ("if(par)return (r.scout.p_side-par.be)*100;", "return (s.p_side-be)*100;", "return p&&s.p_side<p.be?"):
        assert pin in hub, pin


def test_offer_cover_text_never_prints_the_raw_chance_on_an_excl_row(monkeypatch):
    import offer_sides
    for c, rec in _records(monkeypatch):
        s = rec["scout"]
        if not s.get("shown") or not s.get("side"):
            continue
        r = dict(rec, offer=dict(rec["offer"], under=dict(rec["offer"].get("under") or {}, offered=False)))
        monkeypatch.setattr(offer_sides, "_break_even", lambda rec_, side: (0.99, "standard pick"))
        ok, text = offer_sides.payout_cover(r)
        assert not ok and "%.1f%%" % (s["p_side"] * 100) not in text, (c["name"], text)
        assert text == "No stake: counting a push as no win, the chance is under the 99.0% break-even of the standard pick"


def test_hub_prints_scout_chances_only_through_the_row_basis():
    """upgrade-hub.js is a DOM module (no render harness here): every percentage of a Grader chance goes through disp()
    (the row's printed basis); the only raw p_side prints are the else-branches of a basis check (incl_push rows)."""
    hub = (ROOT / "web" / "upgrade-hub.js").read_text(encoding="utf-8")
    raw = [(m.start(), m.group(0)) for m in re.finditer(r"pct\((?:r\.scout|s)\.p_(?:side|over|under)\)", hub)]
    assert [g for _, g in raw] == ["pct(s.p_side)", "pct(r.scout.p_side)"]
    for pos, g in raw:
        line = hub[hub.rfind("\n", 0, pos):pos]
        m = re.search(r"(d!==s|disp\(r\.scout\)!==r\.scout|ex)\?", line)
        assert m, g
        assert ":`Grader" in line[m.end():], g                            # the raw print is the incl_push branch
    assert "const disp=s=>s&&s.shown&&s.shown.basis==='excl_push'&&num(s.shown.p_push)?s.shown:s;" in hub
    assert "const sh=r.scout.shown,ex=!!(sh&&sh.basis==='excl_push'&&num(sh.p_push));" in hub          # belowChip: the same test
    assert hub.count("chanceSpan(s,disp(s).p_side,'span','','Grader chance (model estimate)')") == 1 and "chanceSpan(s,d.p_side,'b','h-ld-p')" in hub
    assert "if(k==='chance'){const d=disp(r.scout);return num(d.p_side)?d.p_side:null;}" in hub


def test_pb1_and_n4s1_rows_are_0u_leans_and_never_legs(monkeypatch):
    import slip_quality
    import units_all
    n = 0
    for c, rec in _records(monkeypatch):
        s, x = rec["scout"], c["x"]
        if not (x.get("pb") or x.get("pe") is False) or not x.get("ln"):
            continue
        n += 1
        assert s["grade"] == "Lean" and s["units"] == 0 and not units_all.staked(s), c["name"]
        assert s["no_stake"] == ("no_edge" if x.get("pe") is False else "push_basis"), c["name"]
        assert slip_quality.exclusion(rec, NOW, None, True) in ("grade", "no_stake"), c["name"]
    assert n >= 8          # pb-1 limit (2026-12-03): pb1_C / pb1_C_mkeven are Leans on both bases - main's stake, below


def test_pb1_limit_lean_on_both_bases_rows_keep_the_lean_stake(monkeypatch):
    """pb-1 limit (main-session decision 2026-12-03 under Codex A): a whole-line row whose raw chance is a Lean on the same
    side (pb1_C: 0.52 raw, 0.547 = C excluding pushes, shown as Lean) keeps main's Lean stake and stake text - no 0U."""
    import slip_quality
    import workspace_sports as ws
    seen = set()
    for c, rec in _records(monkeypatch):
        if c["name"] not in ("pb1_C", "pb1_C_mkeven"):
            continue
        seen.add(c["name"])
        s, x = rec["scout"], c["x"]
        assert x["gr0"] == "C" and "pb" not in x, c["name"]
        assert s["grade"] == "Lean" and s["units"] == 0.5 and s["stake_reason"] == ws.UA_REASON, c["name"]
        assert "no_stake" not in s and ws.PB_STAKE_TEXT not in json.dumps(rec), c["name"]
        assert slip_quality.exclusion(rec, NOW, None, True) != "no_stake", c["name"]
    assert seen == {"pb1_C", "pb1_C_mkeven"}


def test_hold_and_stake_wording_claims_nothing():
    """Codex decision C: the member wording of the 0U / hold reasons these rows show (hub record, card, Auto-build) never
    says the pick is bad or that accuracy improved, and no hedge / status word."""
    import workspace_sports as ws
    words = ("accura", "improv", "bad", "worse", "wrong", "lose", "losing", "proof", "proven", "trap", "avoid", "unsure",
             "stale")
    texts = [ws.N4_STAKE_TEXT, ws.PB_STAKE_TEXT, ws.HOLD_SHORT["cap"], ws.HOLD_SHORT["l10_contra"], ws.CHANCE_EXCL_LABEL]
    js = (ROOT / "web" / "sports" / "table.js").read_text(encoding="utf-8")
    texts += re.findall(r'NO_STAKE_TEXT = \{[^}]*\}', js)
    for t in texts:
        assert not any(w in t.lower() for w in words), t


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_hub_below_break_even_chip_on_an_excl_row_keeps_the_raw_maths_and_never_prints_it(tmp_path):
    """The hub's edge / below-break-even code runs on the raw P(win) (a push is not a win), as before; on an excl_push row
    its tooltip names the push instead of printing the raw chance beside the printed one."""
    js = tmp_path / "chip.js"
    js.write_text(r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8").replace(/\r\n/g, "\n");
function block(start, end) { const i = src.indexOf(start); const j = src.indexOf(end, i); return src.slice(i, j + end.length); }
const code = [block("  function edgeValue(r) {", "\n  }\n"), block("  const parOf = r =>", "return p;};"),
              block("  function belowBreakEven(r) {", "\n  }\n"), block("  function belowChip(r) {", "\n  }\n")].join("\n");
const make = new Function("P", "COLS", "num", "pct", "esc", code + "\nreturn {edgeValue, belowBreakEven, belowChip};");
const num = n => typeof n === "number" && Number.isFinite(n), pct = x => (x * 100).toFixed(1) + "%", esc = s => String(s);
const base = {offer: {platform: "prizepicks", over: {offered: true}, under: {offered: true}}, market: {line_type: "standard"},
              parity: {be: 0.5425, entry: "PrizePicks 2-pick Power Play"}};
const excl = Object.assign({}, base, {scout: {side: "over", p_side: 0.52, p_push: 0.05,
  shown: {basis: "excl_push", label: "Chance excluding pushes", p_side: 0.5474, p_over: 0.5474, p_under: 0.4526, p_push: 0.05}}});
const incl = Object.assign({}, base, {scout: {side: "over", p_side: 0.53}});
const H = make(() => false, undefined, num, pct, esc);
console.log(JSON.stringify({de: H.edgeValue(excl), ce: H.belowChip(excl), di: H.edgeValue(incl), ci: H.belowChip(incl)}));
""", encoding="utf-8")
    r = subprocess.run(["node", str(js), str(ROOT / "web" / "upgrade-hub.js")], capture_output=True, text=True,
                       encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    o = json.loads(r.stdout.strip().splitlines()[-1])
    assert abs(o["de"] - (0.52 - 0.5425) * 100) < 1e-9 and abs(o["di"] - (0.53 - 0.5425) * 100) < 1e-9   # raw maths
    assert "Counting a push (5.0%) as no win" in o["ce"] and "52.0%" not in o["ce"] and "54.7%" not in o["ce"]
    assert "Grader chance (model estimate) 53.0% is under the 54.3% break-even" in o["ci"]   # caption audit 2026-12-04


def test_no_stake_exclusion_holds_even_if_a_letter_reaches_a_0u_record(monkeypatch):
    """Review 2026-12-03 minor: slip_quality's no_stake exclusion was unreachable (every no_stake record is a Lean, so the
    grade check returns first) and a mutation removing it passed. Defence in depth: a 0U record that carried a letter is
    still never an Auto-build leg, and the hub names it with its own reason ("at 0U on the board")."""
    import slip_quality
    n = 0
    for c, rec in _records(monkeypatch):
        s = rec["scout"]
        if not s.get("no_stake"):
            continue
        n += 1
        rec = dict(rec, offer=dict(rec["offer"], seen_at=NOW.isoformat()))          # a price of now: an old one is refused first
        lettered = dict(rec, scout=dict(s, grade="B"))
        assert slip_quality.exclusion(lettered, NOW, None, True) == "no_stake", c["name"]
        assert slip_quality.exclusion(dict(rec, scout=dict(s, grade="B", no_stake=None)), NOW, None, True) is None, c["name"]
    assert n >= 8          # pb-1 limit: pb1_C / pb1_C_mkeven carry no no_stake (main's Lean stake)
    hub = (ROOT / "web" / "upgrade-hub.js").read_text(encoding="utf-8")
    assert "no_stake:'without a model stake'" in hub
