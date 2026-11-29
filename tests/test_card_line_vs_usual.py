"""lu-1 card (owner 2026-11-29: "if a line is higher than usual there must be a reason; we must figure out that reason whenever we
grade"): the member-facing "Line vs usual" item (card_grade_inputs.line_vs_usual) and its panel (web/upgrade-cards.js).
- present: a moved line's block becomes one item - headline + the definite reasons, each weight 0, every string hedge-free;
- absent / unmoved / a hedged headline: no item at all, and the CS2 / LoL / sports blocks are exactly what they were;
- a reason with a hedge word, an unregistered code or the wrong direction is dropped; its hedged source alone is dropped;
- no reason on file: the gap alone (never a made-up reason, never a "no reason" line);
- the panel prints it inside "Behind the grade", or on its own (soccer / tennis docs carry no grade_inputs; extra-book rows), only at
  the row's own line, escaped, with every class styled by the redesign's grade sheet."""
import copy
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import card_grade_inputs as gi
import line_usual as lu

ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN = re.compile(r"\b(unconfirmed|may|likely|pending|unknown|questionable|doubtful|probable|day[-_ ]to[-_ ]day|uncertain|not validated|no bet|not available|yet)\b", re.I)


def strings(o):
    if isinstance(o, str):
        yield o
    elif isinstance(o, dict):
        for v in o.values():
            yield from strings(v)
    elif isinstance(o, list):
        for v in o:
            yield from strings(v)


def prior(line=18.5, n=6):
    return [{"event": f"e{i}", "start": f"2026-11-{10 + i:02d}T18:00:00Z", "line": line, "seen": f"2026-11-{10 + i:02d}T17:55:00Z"} for i in range(n)]


FACTS = [
    {"code": "teammate_out", "text": "Teammate J. Doe is ruled out tonight; he played in 6 of those 6 games", "source": "NBA injury report", "as_of": "2026-11-29T17:00:00Z"},
    {"code": "minutes_up", "text": "Minutes last 3: 36.0 vs 30.5 in those games", "source": "Box scores", "as_of": "2026-11-28"},
    {"code": "role_up", "text": "He may start tonight", "source": "Team notes"},                     # hedge: dropped
    {"code": "form_down", "text": "Points last 5: 14.0", "source": "Box scores"},                    # points the other way: dropped by block()
]


def blk(line=21.5, facts=FACTS, unit="points"):
    b = lu.block(line, lu.usual(prior(), current_event="tonight", now="2026-11-29T00:00:00Z"), facts, basis="PrizePicks standard, full game")
    if b is not None:
        b["headline"] = lu.headline(b, unit)
    return b


def test_a_moved_line_becomes_one_weight_0_item_with_its_definite_reasons():
    it = gi.line_vs_usual(blk())
    assert it["dir"] == "above" and it["line"] == 21.5 and it["usual"] == 18.5 and it["n"] == 6 and it["gap"] == 3.0 and it["weight"] == 0
    assert it["headline"] == "Line 21.5 is 3 points above his usual 18.5 (avg closing line, last 6)"
    assert [r["code"] for r in it["reasons"]] == ["teammate_out", "minutes_up"]                   # CODES order; the hedged one and the wrong-way one are gone
    assert it["reasons"][0] == {"code": "teammate_out", "text": FACTS[0]["text"], "source": "NBA injury report", "as_of": "2026-11-29"}
    assert it["basis"] == "PrizePicks standard, full game"
    assert not [s for s in strings(it) if FORBIDDEN.search(s)]
    assert "used" not in json.dumps(it["reasons"])                                                # nothing claims to be used in the grade


def test_absent_unmoved_or_hedged_headline_means_no_item():
    assert gi.line_vs_usual(None) is None and gi.line_vs_usual({}) is None and gi.line_vs_usual("x") is None
    flat = blk(line=19.0)                                                                         # 0.5 above: not moved
    assert flat is not None and flat["dir"] is None and gi.line_vs_usual(flat) is None
    assert lu.block(21.5, lu.usual(prior(n=2))) is None                                           # fewer than 3 events: no usual line at all
    bad = blk()
    bad["headline"] = "Line 21.5 is likely above his usual"
    assert gi.line_vs_usual(bad) is None
    nan = blk()
    nan["usual"] = float("nan")
    assert gi.line_vs_usual(nan) is None


def test_no_reason_found_shows_the_gap_alone():
    it = gi.line_vs_usual(blk(facts=()))
    assert "reasons" not in it and it["headline"].startswith("Line 21.5 is 3 points above")
    below = gi.line_vs_usual(blk(line=15.5, facts=[{"code": "form_down", "text": "Points last 5: 14.0 vs 19.0 in those games", "source": "Box scores"}]))
    assert below["dir"] == "below" and [r["code"] for r in below["reasons"]] == ["form_down"] and "below his usual 18.5" in below["headline"]


def test_a_hand_built_block_is_checked_again():
    """a service that builds the block without the hedge filter, or adds a reason by hand: the card still drops what may not show."""
    b = blk(facts=())
    b["reasons"] = [{"code": "made_up", "text": "Something happened", "source": "x"},
                    {"code": "underdog_more", "text": "Team win chance 31% vs 48% median in those games", "source": "Markets"},   # wrong way for an above line
                    {"code": "usage_up", "text": "Usage is pending review", "source": "x"},
                    {"code": "favourite_more", "text": "Team win chance 71% vs 52% median in those games", "source": "Odds not available"},
                    {"code": "favourite_more", "text": "duplicate code", "source": "x"},
                    {"code": "slate_repriced", "text": "Most lines on this match moved the same way (6 other players, median +12% vs their usual)", "source": "board lines", "as_of": "soon"}]
    it = gi.line_vs_usual(b)
    assert [r["code"] for r in it["reasons"]] == ["favourite_more", "slate_repriced"]
    assert "source" not in it["reasons"][0] and "as_of" not in it["reasons"][1]                   # hedged source / undated as_of: dropped alone


def test_builders_are_unchanged_without_a_block_and_carry_it_with_one():
    rec = {"scout": {"side": "over", "p_side": 0.6, "projection": 22.0, "grade": "B", "units": 0.5, "model_version": "sm-1"},
           "offer": {"line": 21.5}, "player": {"opponent": "BOS"}, "event": {}, "market": {"stat": "points"}, "state": {"kind": "ok"}}
    p = {"forecasts": {"f": {"model": "sm-1", "inputs": [{"id": "a", "label": "Minutes", "value": 31.0}]}}}
    x = {"fid": "f", "st": "points"}
    base = gi.sports(x, copy.deepcopy(rec), p, "nba")
    assert gi.sports(x, copy.deepcopy(rec), p, "nba", lvu=None) == base and "line_vs_usual" not in base
    assert gi.sports(x, copy.deepcopy(rec), p, "nba", lvu=blk(line=19.0)) == base                 # unmoved: no row at all
    got = gi.sports(x, copy.deepcopy(rec), p, "nba", lvu=blk())
    assert {k: v for k, v in got.items() if k != "line_vs_usual"} == base and got["line_vs_usual"] == gi.line_vs_usual(blk())
    lrec = {"scout": {"side": "over", "p_side": 0.58, "projection": 6.1, "model_version": "lol-1f"}, "offer": {"line": 21.5}, "player": {}, "event": {}}
    lbase = gi.lol({"member": {}, "gi": {"player_rate": 2.1}}, copy.deepcopy(lrec))
    lgot = gi.lol({"member": {}, "gi": {"player_rate": 2.1}}, copy.deepcopy(lrec), lvu=blk(unit="kills"))
    assert "line_vs_usual" not in lbase and lgot["line_vs_usual"]["headline"].endswith("(avg closing line, last 6)") and {k: v for k, v in lgot.items() if k != "line_vs_usual"} == lbase
    crec = {"scout": {"side": "over", "p_side": 0.6, "projection": 22.0, "grade": "B", "units": 0.5}, "offer": {"line": 21.5},
            "player": {"opponent": "FaZe"}, "event": {"best_of": 3}, "market": {"stat": "kills", "period_label": "Maps 1-2"}, "state": {"kind": "ok"}}
    cbase = gi.cs2({}, copy.deepcopy(crec))
    cgot = gi.cs2({}, copy.deepcopy(crec), lvu=blk(unit="kills"))
    assert "line_vs_usual" not in cbase and {k: v for k, v in cgot.items() if k != "line_vs_usual"} == cbase and cgot["line_vs_usual"]["dir"] == "above"


def test_attach_scrubs_the_doc_block_and_copies_it_into_grade_inputs():
    doc = {"record": {}, "grade_inputs": {"v": 1, "sport": "nba", "chance": 0.6}, "line_vs_usual": blk()}
    gi.attach_line_vs_usual(doc)
    assert doc["line_vs_usual"] == gi.line_vs_usual(blk()) and doc["grade_inputs"]["line_vs_usual"] == doc["line_vs_usual"]
    assert gi.attach_line_vs_usual(copy.deepcopy(doc)) == doc                                     # idempotent
    flat = {"record": {}, "grade_inputs": {"v": 1}, "line_vs_usual": blk(line=19.0)}
    gi.attach_line_vs_usual(flat)
    assert "line_vs_usual" not in flat and "line_vs_usual" not in flat["grade_inputs"]
    exp = {"record": {}, "line_vs_usual": blk()}                                                  # soccer / tennis: no grade_inputs
    gi.attach_line_vs_usual(exp)
    assert "grade_inputs" not in exp and exp["line_vs_usual"]["weight"] == 0
    bare = {"record": {}, "grade_inputs": {"v": 1}, "line_vs_usual": blk(facts=())}               # the gap alone: one shape on both paths
    gi.attach_line_vs_usual(bare)
    assert "reasons" not in bare["line_vs_usual"]
    rec = {"scout": {"side": "over", "p_side": 0.6, "projection": 22.0}, "offer": {"line": 21.5}, "player": {}, "event": {}, "market": {}}
    assert gi.sports({}, rec, {}, "nba", lvu=blk(facts=()))["line_vs_usual"] == bare["line_vs_usual"]
    untouched = {"record": {}}
    assert gi.attach_line_vs_usual(untouched) == {"record": {}}


def test_extra_book_doc_never_borrows_the_board_lines_usual():
    """workspace_books.line_doc copies the board line's doc for an extra book's line: the usual line is that platform's, so it goes."""
    src = (ROOT / "workspace_books.py").read_text(encoding="utf-8")
    body = src[src.index("def line_doc("):]
    body = body[:body.index("\ndef ")]
    assert 'doc.pop("line_vs_usual", None)' in body and body.index('doc.pop("line_vs_usual", None)') < body.index("return 200, doc")


# ---------------------------------------------------------------------------------------------------------------- the panel

NODE = shutil.which("node")
RENDER = """
import {readFileSync} from 'node:fs';
import {panels} from %s;
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const P = panels({esc, pct: v => (v * 100).toFixed(1) + '%%', when: x => x, sideWord: s => s === 'over' ? 'Over' : 'Under'});
const inp = JSON.parse(readFileSync(process.argv[2], 'utf8'));
console.log(JSON.stringify(inp.map(([r, doc]) => [P.grade(r, doc, {}), P.lvu(r, doc)])));
"""


def render(tmp_path, pairs):
    js = tmp_path / "render.mjs"
    js.write_text(RENDER % json.dumps((ROOT / "web" / "upgrade-cards.js").as_uri()), encoding="utf-8")
    data = tmp_path / "pairs.json"
    data.write_text(json.dumps(pairs), encoding="utf-8")
    out = subprocess.run([NODE, str(js), str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@pytest.mark.skipif(not NODE, reason="node is not installed")
def test_panel_prints_line_vs_usual_at_the_rows_own_line(tmp_path):
    rec = {"sport": "nba", "scout": {"side": "over", "p_side": 0.6, "projection": 22.0, "grade": "B", "units": 0.5}, "offer": {"line": 21.5, "platform": "prizepicks"}}
    g = {"v": 1, "sport": "nba", "side": "over", "chance": 0.6, "projection": 22.0, "line": 21.5}
    item = gi.line_vs_usual(blk())
    raw = blk()                                                                                   # the service's block, not yet through attach
    raw["reasons"].append({"code": "usage_up", "text": "Usage may rise", "source": "x"})           # a hedge the JS guard drops too
    evil = copy.deepcopy(raw)
    evil["reasons"][0]["text"] = "<img src=x onerror=alert(1)>"
    pairs = [[rec, {"grade_inputs": dict(g, line_vs_usual=item)}],                               # 0 inside Behind the grade
             [rec, {"grade_inputs": g, "line_vs_usual": raw}],                                     # 1 the doc's own block
             [rec, {"line_vs_usual": raw}],                                                        # 2 soccer / tennis: no grade_inputs
             [dict(rec, extra={"base": {}}), {"grade_inputs": g, "line_vs_usual": raw}],           # 3 an extra book's row
             [dict(rec, offer={"line": 20.5, "platform": "prizepicks"}), {"grade_inputs": g, "line_vs_usual": raw}],   # 4 another line
             [rec, {"grade_inputs": g, "line_vs_usual": blk(line=19.0)}],                          # 5 unmoved
             [rec, {"grade_inputs": g}],                                                           # 6 absent
             [rec, {"line_vs_usual": evil}],                                                       # 7 escaped
             [rec, {"line_vs_usual": dict(raw, platform="underdog")}],                             # 8 another platform's block
             [rec, {"line_vs_usual": blk(facts=())}]]                                              # 9 the gap alone
    out = render(tmp_path, pairs)
    (inside, lv0), (own, lv1), (exp, _), (extra, _), (other, lv4), (flat, lv5), (absent, lv6), (xss, _), (plat, lv8), (gap, lv9) = out
    head = "Line 21.5 is 3 points above his usual 18.5 (avg closing line, last 6)"
    for html in (inside, own, exp, extra):
        assert head in html and html.count("Line vs usual") == 1 and FACTS[0]["text"] in html and "Minutes last 3" in html
        assert html.count("Weight 0</span>") == 3 and "NBA injury report" in html and "2026-11-29" in html
        assert "may" not in re.sub(r"<[^>]+>", " ", html).lower().split() and not FORBIDDEN.search(re.sub(r"<[^>]+>", " ", html))
    assert inside.startswith('<section class="h-gi"') and inside.index("The numbers behind this grade") < inside.index("Line vs usual") < inside.index("</section>")
    assert exp.startswith('<section class="h-gi h-gi-lvu-only"') and extra.startswith('<section class="h-gi h-gi-lvu-only"') and "Behind the grade" not in exp
    assert lv0["headline"] == head and lv1["reasons"] == lv0["reasons"] == [{"text": r["text"], "source": r["source"], "as_of": r["as_of"]} for r in item["reasons"]]
    for html, lv in ((other, lv4), (flat, lv5), (absent, lv6), (plat, lv8)):
        assert "Line vs usual" not in html and lv is None
    assert absent.startswith('<section class="h-gi"')                                             # the block without lu-1 is the panel of today
    assert "<img" not in xss and "&lt;img src=x" in xss
    assert lv9["reasons"] == [] and gap.count("Line vs usual") == 1 and gap.count("Weight 0</span>") == 1 and head in gap
    css = (ROOT / "web" / "upgrade-next-grade.css").read_text(encoding="utf-8")
    plus = (ROOT / "web" / "upgrade-hub-plus.css").read_text(encoding="utf-8")
    for cls in set(c for html in (inside, exp) for k in re.findall(r'class="([^"]+)"', html) for c in k.split()):
        assert cls in css and cls in plus, cls
