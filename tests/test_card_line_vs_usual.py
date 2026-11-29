"""lu-1 card (owner 2026-11-29: "if a line is higher than usual there must be a reason; we must figure out that reason whenever we
grade"): the member-facing "Line vs usual" item (card_grade_inputs.line_vs_usual) and its panel (web/upgrade-cards.js).
- present: a moved line's block becomes one item - headline + the definite reasons, each weight 0, every string hedge-free;
- absent / unmoved / a hedged headline: no item at all, and the CS2 / LoL / sports blocks are exactly what they were;
- a reason with a hedge word, an unregistered code or the wrong direction is dropped; its hedged source alone is dropped;
- no reason on file: the gap alone (never a made-up reason, never a "no reason" line);
- the panel prints it inside "Behind the grade", or on its own (soccer / tennis docs carry no grade_inputs; extra-book rows), only at
  the row's own line, escaped, with every class styled by the redesign's grade sheet;
- lc-3 item 6: the block reads as context - "Context only—not used in your grade" on the block (and its Why line, browser test),
  one plain sentence saying what the comparison is; the technical "Weight 0" wording sits only inside its details element;
- lc-3 item 5: the item is the usual-line comparison only ("comparison": "usual_line"), dated "as of" the latest prior game in the
  mean (never a build time); the closing comparison (this pick's original line vs this event's closing line) never reaches it."""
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


LABEL = "Context only\u2014not used in your grade"
WHAT = "This line compared with the average closing line of the player\u2019s last {n} games."


def lvu_part(html):
    """the usual-line block's own markup (div.h-gi-lvu ... its details), split at the details element."""
    i = html.index('<div class="h-gi-lvu"')
    j = html.index("</details></div>", i)
    k = html.index('<details class="h-gi-lvu-more">', i)
    return html[i:k], html[k:j + len("</details>")]


def lvu_ok(html, n=6, as_of="2026-11-15"):
    """item 6 + 5 on one rendered block: the label once, the plain sentence, the as-of date on the headline, "Weight 0" only inside
    the details element (with the chronological-test note), nothing about the closing comparison."""
    head, details = lvu_part(html)
    assert html.count(LABEL) == 1 and head.count(LABEL) == 1, html
    assert WHAT.format(n=n) in head and "Weight 0" not in head and "weight 0" not in head.lower()
    assert details.startswith('<details class="h-gi-lvu-more"><summary>Details</summary>') and details.count("Weight 0") == 1
    assert "chronological test" in details and "chronological" not in head
    assert (f"as of {as_of}" in head) if as_of else ("as of" not in head)
    assert not re.search(r"original side|movement after|profit|\bedge\b|closing comparison", html, re.I)
    return True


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
    {"code": "teammate_out", "text": "Teammate J. Doe is ruled out for this match; the teammate played in 6 of those 6 games", "source": "NBA injury report", "as_of": "2026-11-29T17:00:00Z"},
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
    assert it["headline"] == "Line 21.5 is 3 points above usual 18.5 (avg closing line, last 6)"
    assert [r["code"] for r in it["reasons"]] == ["teammate_out", "minutes_up"]                   # CODES order; the hedged one and the wrong-way one are gone
    assert it["reasons"][0] == {"code": "teammate_out", "text": FACTS[0]["text"], "points": "up", "source": "NBA injury report", "as_of": "2026-11-29"}
    assert it["basis"] == "PrizePicks standard, full game"
    assert not [s for s in strings(it) if FORBIDDEN.search(s)]
    assert "used" not in json.dumps(it["reasons"]) and "explained" not in it                      # nothing claims to be used in the grade; no internal key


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
    assert below["dir"] == "below" and [r["code"] for r in below["reasons"]] == ["form_down"] and "below usual 18.5" in below["headline"]


def test_a_hand_built_block_is_checked_again():
    """a service that builds the block without the hedge filter, or adds a reason by hand: the card still drops what may not show."""
    b = blk(facts=())
    b["reasons"] = [{"code": "made_up", "text": "Something happened", "source": "x"},
                    {"code": "underdog_more", "text": "Team win chance 31% vs 48% median in those games", "source": "Markets"},   # wrong way for an above line
                    {"code": "usage_up", "text": "Usage is pending review", "source": "x"},
                    {"code": "favourite_more", "text": "Team win chance 71% vs 52% median in those games", "source": "Odds not available"},
                    {"code": "favourite_more", "text": "duplicate code", "source": "x"},
                    {"code": "slate_repriced", "text": "Most lines on this match moved the same way (6 other players, median +12% vs their usual)", "source": "board lines", "as_of": "soon", "points": "up"},
                    {"code": "team_changed", "text": "Plays for a new team", "source": "x"},                       # EITHER code with no direction: dropped
                    {"code": "rest_change", "text": "Rested 4 days vs 1 day in those games", "source": "x", "points": "down"},   # EITHER pointing the other way
                    {"code": "form_up", "text": "Points last 5: 24.0 vs 18.5 in those games", "source": "Box scores", "points": "down"}]   # one-way code claiming the other way
    it = gi.line_vs_usual(b)
    assert [r["code"] for r in it["reasons"]] == ["favourite_more", "slate_repriced"]
    assert "source" not in it["reasons"][0] and "as_of" not in it["reasons"][1]                   # hedged source / undated as_of: dropped alone
    assert [r["points"] for r in it["reasons"]] == ["up", "up"]


def test_a_reason_dated_after_the_event_start_is_not_a_pre_game_fact():
    b = blk()
    it = gi.line_vs_usual(b, start="2026-11-28T23:00:00Z")                                        # teammate_out is dated 2026-11-29
    assert [r["code"] for r in it["reasons"]] == ["minutes_up"]
    assert [r["code"] for r in gi.line_vs_usual(b, start="2026-11-29T23:00:00Z")["reasons"]] == ["teammate_out", "minutes_up"]


def test_a_closing_basis_usual_that_differs_from_the_avg_closing_line_tile_shows_nothing():
    """UI review blocking #1: the CS2 card's "Avg closing line" tile and the lu-1 headline never print two numbers under one label."""
    lh_same = {"avg_closing_l10": 18.5, "closing_n_l10": 6, "closing_marks": []}
    lh_other = {"avg_closing_l10": 19.25, "closing_n_l10": 6}
    lh_count = {"avg_closing_l10": 18.5, "closing_n_l10": 8}
    for basis in ("closing", "closing_tile", "PrizePicks standard closing lines", ""):
        b = blk()
        b["basis"] = basis
        assert gi.line_vs_usual(b, line_history=lh_same) is not None, basis
        assert gi.line_vs_usual(b, line_history=lh_other) is None, basis
        assert gi.line_vs_usual(b, line_history=lh_count) is None, basis
        assert gi.line_vs_usual(b, line_history={"avg_closing_l10": None}) is not None, basis    # no tile on the card
    pl = blk()
    pl["basis"], pl["headline"] = "pick_log", "Line 21.5 is 3 points above usual 18.5 (avg of the last 6 lines before start)"
    it = gi.line_vs_usual(pl, line_history=lh_other)                                              # not a closing average: no clash
    assert it is not None and it["basis"] == "Board lines before start"
    doc = {"record": {}, "grade_inputs": {"v": 1}, "history": {"line_history": lh_other}, "line_vs_usual": blk()}
    gi.attach_line_vs_usual(doc)
    assert "line_vs_usual" not in doc and "line_vs_usual" not in doc["grade_inputs"]
    assert gi.line_vs_usual(dict(blk(), basis="closing"))["basis"] == "Closing lines"             # producer tokens become words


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


def test_attach_keeps_one_scrubbed_copy():
    """one copy: in grade_inputs when the doc has it, else on the doc; internal keys and unmoved blocks never stay on the doc."""
    doc = {"record": {}, "grade_inputs": {"v": 1, "sport": "nba", "chance": 0.6}, "line_vs_usual": blk()}
    gi.attach_line_vs_usual(doc)
    assert "line_vs_usual" not in doc and doc["grade_inputs"]["line_vs_usual"] == gi.line_vs_usual(blk())
    assert gi.attach_line_vs_usual(copy.deepcopy(doc)) == doc                                     # idempotent (re-checks the kept copy)
    txt = json.dumps(doc)
    assert '"explained"' not in txt and '"used"' not in txt
    flat = {"record": {}, "grade_inputs": {"v": 1}, "line_vs_usual": blk(line=19.0)}
    gi.attach_line_vs_usual(flat)
    assert "line_vs_usual" not in flat and "line_vs_usual" not in flat["grade_inputs"]
    exp = {"record": {}, "line_vs_usual": blk()}                                                  # soccer / tennis: no grade_inputs
    gi.attach_line_vs_usual(exp)
    assert "grade_inputs" not in exp and exp["line_vs_usual"]["weight"] == 0 and "explained" not in exp["line_vs_usual"]
    assert gi.attach_line_vs_usual(copy.deepcopy(exp)) == exp
    bare = {"record": {}, "grade_inputs": {"v": 1}, "line_vs_usual": blk(facts=())}               # the gap alone: one shape on both paths
    gi.attach_line_vs_usual(bare)
    assert "reasons" not in bare["grade_inputs"]["line_vs_usual"] and "line_vs_usual" not in bare
    rec = {"scout": {"side": "over", "p_side": 0.6, "projection": 22.0}, "offer": {"line": 21.5}, "player": {}, "event": {}, "market": {}}
    assert gi.sports({}, rec, {}, "nba", lvu=blk(facts=()))["line_vs_usual"] == bare["grade_inputs"]["line_vs_usual"]
    built = {"record": {}, "grade_inputs": gi.sports({}, copy.deepcopy(rec), {}, "nba", lvu=blk())}   # builder copy, no raw key
    before = copy.deepcopy(built)
    assert gi.attach_line_vs_usual(built) == before
    untouched = {"record": {}, "grade_inputs": {"v": 1}}
    assert gi.attach_line_vs_usual(copy.deepcopy(untouched)) == untouched                         # flag off: the same doc
    assert gi.attach_line_vs_usual({"record": {}}) == {"record": {}}


def test_the_js_guard_lists_are_line_usual_codes():
    """lvuOf (web/upgrade-cards.js) mirrors the Python guard: the same registered codes, in order, and the same one-way sets."""
    js = (ROOT / "web" / "upgrade-cards.js").read_text(encoding="utf-8")

    def arr(name):
        m = re.search(r"const %s = \[([^\]]*)\];" % name, js)
        assert m, name
        return re.findall(r"'([a-z_]+)'", m.group(1))
    assert tuple(arr("LVU_CODES")) == lu.CODES
    assert set(arr("LVU_UP")) == lu.UP and set(arr("LVU_DOWN")) == lu.DOWN
    assert re.search(r"const LVU_HEDGE = /(.*)/i;", js).group(1) == gi.HEDGE.pattern
    body = js[js.index("const LVU_HEDGE"):js.index("function gradeHtml")]
    member = "\n".join(ln for ln in re.sub(r"/\*.*?\*/", "", body, flags=re.S).splitlines() if "const LVU_WORDS = " not in ln)
    assert not re.search(r"\b(his|her|he|she|him)\b", member), "gendered member text"   # the screen's own word list is excluded
    assert re.search(r"const LVU_WORDS = /\\b\(tonight\|he\|she\|his\|her\|hers\|him\)\\b/i;", js)   # the JS screen = gi.LVU_WORDS
    assert gi.LVU_WORDS.pattern == r"\b(tonight|he|she|his|her|hers|him)\b"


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
    head = "Line 21.5 is 3 points above usual 18.5 (avg closing line, last 6)"
    for html in (inside, own, exp, extra):
        assert head in html and html.count("Line vs usual") == 1 and FACTS[0]["text"] in html and "Minutes last 3" in html
        assert lvu_ok(html) and "NBA injury report" in html and "2026-11-29" in html
        assert "may" not in re.sub(r"<[^>]+>", " ", html).lower().split() and not FORBIDDEN.search(re.sub(r"<[^>]+>", " ", html))
    assert inside.startswith('<section class="h-gi"') and inside.index("The numbers behind this grade") < inside.index("Line vs usual") < inside.index("</section>")
    assert exp.startswith('<section class="h-gi h-gi-lvu-only"') and extra.startswith('<section class="h-gi h-gi-lvu-only"') and "Behind the grade" not in exp
    assert lv0["headline"] == head and lv1["reasons"] == lv0["reasons"] == [{"text": r["text"], "source": r["source"], "as_of": r["as_of"]} for r in item["reasons"]]
    for html, lv in ((other, lv4), (flat, lv5), (absent, lv6), (plat, lv8)):
        assert "Line vs usual" not in html and lv is None
    assert absent.startswith('<section class="h-gi"')                                             # the block without lu-1 is the panel of today
    assert "<img" not in xss and "&lt;img src=x" in xss
    assert lv9["reasons"] == [] and gap.count("Line vs usual") == 1 and lvu_ok(gap) and head in gap
    assert lv0["label"] == lv9["label"] == LABEL and lv0["comparison"] == "usual_line" and lv0["asOf"] == "2026-11-15"
    css = (ROOT / "web" / "upgrade-next-grade.css").read_text(encoding="utf-8")
    plus = (ROOT / "web" / "upgrade-hub-plus.css").read_text(encoding="utf-8")
    for cls in set(c for html in (inside, exp) for k in re.findall(r'class="([^"]+)"', html) for c in k.split()):
        assert cls in css and cls in plus, cls


def _sport_blk(basis, unit, line=21.5, who=""):
    """a producer's block as its service sets it: line_usual.block + headline (+ the extra first / last keys LoL / expansion add)."""
    u = lu.usual(prior(), current_event="tonight", now="2026-11-29T00:00:00Z")
    b = lu.block(line, u, FACTS[:2], basis=basis)
    b.update(headline=lu.headline(b, unit=unit, who=who), first=u["first"], last=u["last"])
    return b


@pytest.mark.skipif(not NODE, reason="node is not installed")
def test_panel_on_cs2_tennis_and_lol_doc_shapes(tmp_path):
    """the three doc shapes the services serve, each through attach_line_vs_usual (the card contract):
    CS2 (grade_inputs + the "Avg closing line" tile in history.line_history), tennis /line (workspace_expansion: no grade_inputs),
    LoL (grade_inputs from card_grade_inputs.lol). Plus: the tile with another number = no block anywhere on the card; an extra
    book's row never reads an inherited grade_inputs copy."""
    crec = {"scout": {"side": "over", "p_side": 0.6, "projection": 22.0, "grade": "B", "units": 0.5}, "offer": {"line": 21.5},
            "player": {"opponent": "FaZe"}, "event": {"best_of": 3}, "market": {"stat": "kills", "period_label": "Maps 1-2"}, "state": {"kind": "ok"}}
    tile = {"apps": [], "closing_marks": [{"date": "2026-11-15", "closing": 18.5}] * 6, "avg_closing_l10": 18.5, "closing_n_l10": 6, "closing_platform": "PrizePicks"}

    def cs2_doc(lh):
        d = {"record": crec, "history": {"series": [], "line_history": lh}, "grade_inputs": gi.cs2({}, copy.deepcopy(crec)),
             "line_vs_usual": _sport_blk("closing_tile", "kills")}
        return gi.attach_line_vs_usual(d)
    cs2 = cs2_doc(tile)
    clash = cs2_doc(dict(tile, avg_closing_l10=19.0))
    assert "line_vs_usual" not in cs2 and cs2["grade_inputs"]["line_vs_usual"]["basis"] == "Closing lines"
    assert "line_vs_usual" not in clash and "line_vs_usual" not in clash["grade_inputs"]
    raw_clash = {"record": crec, "history": {"line_history": dict(tile, avg_closing_l10=19.0)}, "grade_inputs": gi.cs2({}, copy.deepcopy(crec)),
                 "line_vs_usual": _sport_blk("closing_tile", "kills")}                                     # a producer that skipped attach
    tennis = gi.attach_line_vs_usual({"record": {}, "forecast": None, "history": {"series": [], "tally": None, "avg": None, "scope": "match"},
                                      "context": {"rows": []}, "books": [], "market_books": {"same": [], "other": []}, "h2h": None,
                                      "market": {"available": False}, "line_vs_usual": _sport_blk("prizepicks standard closing lines", "aces", who="the")})
    assert "grade_inputs" not in tennis and tennis["line_vs_usual"]["headline"] == "Line 21.5 is 3 aces above the usual 18.5 (avg closing line, last 6)"
    lrec = {"scout": {"side": "over", "p_side": 0.58, "projection": 22.6, "model_version": "lol-1f"}, "offer": {"line": 21.5}, "player": {}, "event": {}}
    lol = gi.attach_line_vs_usual({"record": lrec, "history": {"series": None}, "lol_card": {}, "grade_inputs": gi.lol({"member": {}, "gi": {"player_rate": 2.1}}, copy.deepcopy(lrec)),
                                   "line_vs_usual": _sport_blk("prizepicks standard closing lines, Maps 1-2", "kills")})
    assert "line_vs_usual" not in lol and lol["grade_inputs"]["line_vs_usual"]["dir"] == "above"
    for d in (cs2, tennis, lol):
        assert '"explained"' not in json.dumps(d) and '"used"' not in json.dumps(d) and '"first"' not in json.dumps(d.get("grade_inputs", d)["line_vs_usual"])
    row = lambda sport, g, extra=False: dict({"sport": sport, "scout": {"side": "over", "p_side": g["chance"], "projection": g["projection"], "grade": "B", "units": 0.5},
                                              "offer": {"line": 21.5, "platform": "prizepicks"}}, **({"extra": {"base": {}}} if extra else {}))
    trow = {"sport": "tennis", "scout": {"side": None}, "offer": {"line": 21.5, "platform": "prizepicks"}}
    inherited = copy.deepcopy(cs2)                                                                          # extra row + a doc still carrying grade_inputs
    out = render(tmp_path, [[row("cs2", cs2["grade_inputs"]), cs2], [row("cs2", clash["grade_inputs"]), clash], [row("cs2", raw_clash["grade_inputs"]), raw_clash],
                            [trow, tennis], [row("lol", lol["grade_inputs"]), lol], [row("cs2", cs2["grade_inputs"], extra=True), inherited]])
    (c_html, c_lv), (k_html, k_lv), (r_html, r_lv), (t_html, t_lv), (l_html, l_lv), (x_html, x_lv) = out
    assert c_html.startswith('<section class="h-gi"') and "Behind the grade" in c_html and c_html.count("Line vs usual") == 1
    assert "Line 21.5 is 3 kills above usual 18.5 (avg closing line, last 6)" in c_html and "Closing lines" in c_html and "closing_tile" not in c_html
    assert c_lv["reasons"] == [{"text": FACTS[0]["text"], "source": "NBA injury report", "as_of": "2026-11-29"}, {"text": FACTS[1]["text"], "source": "Box scores", "as_of": "2026-11-28"}]
    for html, lv in ((k_html, k_lv), (r_html, r_lv)):                                                       # never two numbers under one label
        assert "Line vs usual" not in html and lv is None
    assert t_html.startswith('<section class="h-gi h-gi-lvu-only"') and "above the usual 18.5" in t_html and "prizepicks standard closing lines" in t_html
    assert l_html.startswith('<section class="h-gi"') and "Line 21.5 is 3 kills above usual 18.5" in l_html and lvu_ok(l_html)
    assert lvu_ok(c_html) and lvu_ok(t_html) and c_lv["asOf"] == t_lv["asOf"] == l_lv["asOf"] == "2026-11-15"
    assert x_lv is None and "Line vs usual" not in x_html
    for html in (c_html, t_html, l_html):
        txt = re.sub(r"<[^>]+>", " ", html)
        assert not FORBIDDEN.search(txt) and not re.search(r"\b(his|her)\b", txt.replace(FACTS[0]["text"], ""))


# ---------------------------------------------------------------------------------------------------------------- lc-3 items 5 + 6

def test_item_is_the_usual_line_comparison_dated_as_of_the_latest_prior_game():
    it = gi.line_vs_usual(blk(), start="2026-11-29T20:00:00Z")
    assert it["comparison"] == gi.LVU_COMPARISON == "usual_line" and it["usual_as_of"] == "2026-11-15"   # prior() = Nov 10..15
    assert gi.line_vs_usual(it, start="2026-11-29T20:00:00Z") == it                                    # a second attach keeps the date
    assert "usual_as_of" not in gi.line_vs_usual(blk(), start="2026-11-14T20:00:00Z")                 # dated after the start: no date
    b = blk()
    b.pop("first"), b.pop("last")                                                                     # a block without the range (CS2 tile u)
    assert "usual_as_of" not in gi.line_vs_usual(b)                                                    # no date known: none invented
    lh = {"avg_closing_l10": 18.5, "closing_n_l10": 6, "as_of": "2026-11-29T19:00:00Z",                # the tile's build time is never used
          "closing_marks": [{"date": f"2026-11-{d:02d}", "closing": 18.5} for d in (21, 19, 18, 17, 16, 12, 2)]}
    tile = dict(b, basis="closing_tile")
    assert gi.line_vs_usual(tile, line_history=lh)["usual_as_of"] == "2026-11-21"                   # the newest of the tile's own 6 marks
    assert gi.lvu_usual_as_of(tile, dict(lh, closing_marks=lh["closing_marks"][1:])) == "2026-11-19"
    assert gi.lvu_usual_as_of(tile, dict(lh, closing_marks=[{"date": "soon"}])) is None
    assert gi.line_vs_usual(tile, line_history=dict(lh, avg_closing_l10=19.0)) is None                 # a clash: no item (and no date)
    assert gi.lvu_usual_as_of(dict(b, basis="pick_log", headline="Line 21.5 is 3 above usual 18.5"), lh) is None   # not a closing basis


def test_closing_comparison_never_reaches_the_item_or_the_card(tmp_path):
    """the closing comparison (this pick's original line vs this event's closing line, admin only) is a different record: a block
    or doc that carries its fields shows only the usual-line comparison."""
    import cs2_line_usual as clu
    close = {"label": clu.CLOSE_LABEL, "status": "available", "original_line": 20.5, "closing_line": 23.5, "moved_with_side": True,
             "graded_at": "2026-11-29T10:00:00Z", "lock_at": "2026-11-29T19:55:00Z"}
    b = dict(blk(), closing_comparison=close, close_line=23.5, original_line=20.5, graded_at="2026-11-29T10:00:00Z", at="2026-11-29T19:00:00Z")
    it = gi.line_vs_usual(b)
    assert set(it) == {"version", "comparison", "headline", "line", "usual", "n", "gap", "dir", "weight", "usual_as_of", "basis", "reasons"}
    assert clu.CLOSE_LABEL not in json.dumps(it) and "23.5" not in json.dumps(it) and it["usual_as_of"] == "2026-11-15"
    if NODE:
        rec = {"sport": "nba", "scout": {"side": "over"}, "offer": {"line": 21.5, "platform": "prizepicks"}}
        (html, lv), (html2, _) = render(tmp_path, [[rec, {"line_vs_usual": b, "closing_comparison": close}],
                                                   [rec, {"grade_inputs": {"line_vs_usual": it}, "closing_comparison": close}]])
        for h in (html, html2):
            assert lvu_ok(h) and clu.CLOSE_LABEL not in h and "23.5" not in h and "20.5" not in h
        assert lv["comparison"] == "usual_line" and lv["asOf"] == "2026-11-15"


def test_card_wording_matches_and_is_member_safe():
    js = (ROOT / "web" / "upgrade-cards.js").read_text(encoding="utf-8")
    hub = (ROOT / "web" / "upgrade-hub.js").read_text(encoding="utf-8")
    assert gi.LVU_LABEL == LABEL and f"const LVU_LABEL = '{LABEL}';" in js                            # exact text, U+2014, no spaces
    assert "ctx:lv.label" in hub and "h-why-lvu-ctx" in hub                                              # the Why line carries the same label
    new_copy = [LABEL, WHAT.format(n=6), "Details", "as of 2026-11-15",
                "Weight 0: this comparison and its reasons do not move this grade. A factor moves grades only after a chronological test."]
    for t in new_copy:
        assert t in js or t in (WHAT.format(n=6), "as of 2026-11-15")                                    # these two are built per card
        assert not FORBIDDEN.search(t) and not gi.LVU_WORDS.search(t) and not gi.HEDGE.search(t)
        assert not re.search(r"\b(edge|profit|accura|predict|beat)", t, re.I)
