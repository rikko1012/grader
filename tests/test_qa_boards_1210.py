"""qa-boards-1210 unit tests (display data only: no grade, chance, side, stake or selection change).

boards-3: /book-lines names a kept last good count (the feed is stale / failing now) so the hub never shows a count for a tab it cannot
fill; the count itself still stands (transient-failure rule)."""
import time

import pytest

import book_providers as bp
import workspace_books as wb
from tests.test_workspace_api import env, get  # noqa: F401


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    bp.reset()
    wb.reset()
    monkeypatch.setattr(bp, "start", lambda data_dir: False)
    yield
    bp.reset()


def test_book_lines_names_a_kept_count(env, monkeypatch):  # noqa: F811
    """The route: a stale feed's last good count still stands (transient-failure rule) and is named under 'kept'; a fresh read is not."""
    import server
    import workspace_api
    from tests.test_phase4_books import _sleeper_cs2
    monkeypatch.setenv("SCOUT_BOOK_SLEEPER", "1")
    workspace_api._BOOK_LINES_GOOD.clear()
    now = time.time()
    bp.state("sleeper").update(at=now, offers=_sleeper_cs2(now))
    st, doc = get(env, "book-lines")
    assert st == 200 and doc["books"] == {"sleeper": {"cs2": 1}} and "kept" not in doc, doc
    bp.state("sleeper")["at"] = now - 3600
    server._RESULTS.clear()
    st, doc = get(env, "book-lines")
    assert st == 200 and doc["books"] == {"sleeper": {"cs2": 1}} and doc["kept"] == {"sleeper": ["cs2"]}, doc


# ---------------------------------------------------------------------------------------------------------------- JS helpers (node)
import json  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
NODE = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
HARNESS = r"""
const fs = require("fs");
const hub = fs.readFileSync(process.argv[2], "utf8").replace(/\r\n/g, "\n");
function block(src, start, end) { const i = src.indexOf(start); if (i < 0) throw new Error("no " + start); const j = src.indexOf(end, i); return src.slice(i, j + end.length); }
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const num = v => typeof v === "number" && Number.isFinite(v);
const code = block(hub, "  const sideWord = sd =>", ";\n") + block(hub, "  const pct1 = v =>", ";\n") + block(hub, "  function gradeChip(r) {", "\n  }\n");
const stub = new Proxy({}, {has: (t, k) => !(k in globalThis), get: (t, k) => (k === Symbol.unscopables ? undefined : t[k] !== undefined ? t[k] : () => "")});
const env = (o) => new Proxy(o, {has: (t, k) => k in t || !(k in globalThis), get: (t, k) => (k === Symbol.unscopables ? undefined : k in t ? t[k] : stub[k])});
const make = new Function("E", "with (E) {\n" + code + "\nreturn {gradeChip, pct1};\n}");
const F = make(env({esc, num, C: {oneSided: () => null}, notOffered: () => false, holdChip: s => "HOLD"}));
const rec = (grade, side) => ({scout: {grade, side}});
console.log(JSON.stringify({lean: [F.gradeChip(rec("Lean", "over")), F.gradeChip(rec("lean", "under"))], letter: F.gradeChip(rec("B+", "over")),
  noside: F.gradeChip(rec("Lean", null)), pct: [F.pct1(86), F.pct1("39"), F.pct1(45.06), F.pct1(null)]}));
"""


@NODE
def test_lean_never_prints_bare_and_source_percents_print_to_a_tenth(tmp_path):
    """boards-21: a published 'Lean' on any row (Bovada and the other extra books included) reads 'Lean Over' / 'Lean Under', the
    same element web/v3/board.js writes on the PrizePicks / Underdog rows; a letter is unchanged. boards-17: HLTV's map chances and
    its veto share (whole points at the source) print to 0.1%."""
    js = tmp_path / "h.js"
    js.write_text(HARNESS, encoding="utf-8")
    res = subprocess.run(["node", str(js), str(ROOT / "web" / "upgrade-hub.js")], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    assert out["lean"] == ['<span class="h-grade h-grade-c sc-lean-word">Lean Over</span>', '<span class="h-grade h-grade-c sc-lean-word">Lean Under</span>']
    assert out["letter"].startswith('<span class="h-grade h-grade-b">B+</span>')
    assert "Lean" in out["noside"] and "Over" not in out["noside"]          # no side: the letter chip as before (nothing invented)
    assert out["pct"] == ["86.0", "39.0", "45.1", ""]


def test_cards_print_chances_to_a_tenth_and_never_say_hit_rate():
    """boards-17: the NBA / NFL matchup line read 'Over hit rate 50% (n = 2)': whole percent and the owner's banned 'hit rate'. The Maps
    tab's veto estimate and HLTV map chance print to 0.1% (the Evidence tab already said 45.1% for the same 45%)."""
    cards = (ROOT / "web" / "upgrade-cards.js").read_text(encoding="utf-8")
    assert "Over hit rate" not in cards and " · Over in ${pct(sm.over / dec)} of ${dec} decided" in cards
    player = (ROOT / "web" / "v3" / "player.js").read_text(encoding="utf-8")
    assert "'Veto estimate · ' + fx(m.inP, 1) + '% in '" in player and "'HLTV map chance · ' + fx(+m.chance, 1) + '%'" in player


def test_line_vs_usual_sentence_reads_one_decimal_and_adds_up():
    """boards-17: 'Line 23.5 is 5.71 above usual 17.79' -> 'Line 23.5 is 5.7 above usual 17.8'; the gap is taken from the printed
    usual (13.5 vs 12.25 reads 1.3 above 12.2, never 1.2); whole numbers stay whole; the sports / LoL copies are the same bytes."""
    import line_usual as lu
    assert lu.headline({"dir": "above", "line": 23.5, "usual": 17.79, "gap": 5.71, "n": 4}) == "Line 23.5 is 5.7 above usual 17.8 (avg closing line, last 4)"
    h = lu.headline({"dir": "above", "line": 13.5, "usual": 12.25, "gap": 1.25, "n": 4}, unit="headshots")
    u = float(h.split("usual ")[1].split(" ")[0]); g = float(h.split(" is ")[1].split(" ")[0])
    assert abs(13.5 - u - g) < 1e-9 and len(str(u).split(".")[1]) == 1, h
    assert lu.headline({"dir": "below", "line": 15.5, "usual": 18.5, "gap": -3, "n": 6}, unit="kills") == "Line 15.5 is 3 kills below usual 18.5 (avg closing line, last 6)"
    core = (ROOT / "line_usual.py").read_bytes()
    assert (ROOT / "sports" / "line_usual.py").read_bytes() == core and (ROOT / "lol" / "line_usual.py").read_bytes() == core


def test_tennis_lean_at_a_high_chance_says_why():
    """boards-6 (tennis): 87.5% Lean 0.5U beside 71.9% A 2U - the policy's Lean at that payout (no edge against break-even) now says
    so on the row. A capped Lean (lean_cap: its own reason) and a letter read exactly as before."""
    import workspace_expansion as we
    f = {"sport": "tennis", "grade": "Lean", "grade_reason": ["no edge against break-even"], "units": 0.0}
    assert we.member_stake_reason(f, 20, shown=0.5) == "Stake 0.5U · new model · Lean: no edge at this payout"
    assert we.member_stake_reason(dict(f, grade="A", grade_reason=[]), 20, shown=2) == "Stake 2U · new model"
    capped = dict(f, lean_cap={"version": "x", "model_letter": "A"})
    assert "no edge" not in we.member_stake_reason(capped, 20, shown=0.5)


def test_cf1_rows_sort_with_the_no_stake_rows():
    """boards-6 (NFL): a cf-1 row (scout.uncalibrated) sorts after every staked row in the Edge and Grader chance sorts."""
    hub = (ROOT / "web" / "upgrade-hub.js").read_text(encoding="utf-8")
    assert "const noStakeTier=r=>r.scout&&(r.scout.no_stake||r.scout.uncalibrated)?1:0;" in hub
    assert hub.count("(noStakeTier(a)-noStakeTier(b))") == 2
