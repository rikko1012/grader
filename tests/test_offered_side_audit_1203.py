"""Codex decision 4 (2026-12-03): every place that picks a side by the higher chance applies the offered-sides filter
BEFORE that selection, so an unavailable side is never recommended, graded, staked, shown as the pick or put in a slip.
Audit: C:/Users/tikic/cs2_scout_ops/logs/codex_1203d/side-audit/AUDIT.md. Every record, player and number here is a TEST
FIXTURE. Each test failed on origin/main 2149d04f and passes with the fix beside it (the JS ones read the shipped source)."""
import copy
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import workspace_alerts as alerts

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


def rec(sport="nba", side="under", over=True, under=False, grade="A", fact=None, hold=None):
    """A board record (workspace_sports.record_of / workspace_api.record_of shape) - TEST FIXTURE."""
    sc = {"side": side, "grade": grade, "p_side": 0.62, "hold": hold}
    if fact:
        sc["offer_fact"] = fact
    return {"sport": sport, "extra": False,
            "event": {"id": "e1", "start_utc": "2099-01-01T00:00:00Z", "label": "Fixture A vs Fixture B"},
            "offer": {"platform": "polymarket", "offer_id": "o1", "revision": "r1", "line": 9.5,
                      "over": {"offered": over}, "under": {"offered": under}},
            "player": {"key": "fixture", "name": "Fixture Player"}, "market": {"stat": "points", "stat_label": "Points"},
            "scout": sc, "state": {"kind": "ok"}}


NOT_OFFERED = {"kind": "side_not_offered", "actionable": False, "text": "Under not offered", "model_side": "under", "model_p": 0.62}
MODEL_SIDE = {"kind": "model_side_not_offered", "actionable": False, "text": "Only Over offered", "model_side": "under",
              "model_p": 0.882, "label": "Model: Under 88.2% · only Over offered"}


# ---------------------------------------------------------------- alerts (workspace_alerts.match)
def test_alert_grade_filter_never_matches_a_side_the_app_does_not_offer():
    r = rec(fact=NOT_OFFERED)                                    # NBA Under 'A' on a Polymarket line that lists only Over
    assert not alerts.match(r, {"minGrade": "B"}, [], [r], 1000)
    assert not alerts.match(r, {"side": "under"}, [], [r], 1000)
    bare = rec()                                                  # no os-3 fact (SCOUT_SIDE_FACTS=0): the offer itself decides
    assert not alerts.match(bare, {"minGrade": "B"}, [], [bare], 1000)


def test_alert_side_filter_never_matches_the_offered_side_of_a_no_pick_line():
    r = rec(sport="tennis", side="over", grade="Lean", fact=MODEL_SIDE)   # Lean Over 11.8%, the model's Under not offered
    assert not alerts.match(r, {"side": "over"}, [], [r], 1000)


def test_alert_controls_offered_side_and_plain_watch_rules_still_match():
    ok = rec(over=True, under=True)
    assert alerts.match(ok, {"minGrade": "B"}, [], [ok], 1000) and alerts.match(ok, {"side": "under"}, [], [ok], 1000)
    nf = rec(fact=NOT_OFFERED)                                   # a rule with no grade / side filter is a watch, not a pick
    assert alerts.match(nf, {}, [], [nf], 1000) and alerts.match(nf, {"minGrade": "all", "side": "all"}, [], [nf], 1000)
    legacy = rec()
    legacy["offer"].pop("under")                                 # a record without per-side offer facts keeps today's rule
    assert alerts.match(legacy, {"minGrade": "B"}, [], [legacy], 1000)


# ---------------------------------------------------------------- JS: the functions as shipped, run in node
def _js_fn(path, pattern):
    src = (ROOT / path).read_text(encoding="utf-8")
    m = re.search(pattern, src, re.S)
    assert m, f"{path}: {pattern} not found"
    return m.group(0)


def _node(script):
    if not NODE:
        pytest.skip("node not installed")
    out = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_hub_minimum_grade_filter_never_lists_a_side_the_app_does_not_offer():
    order = _js_fn("web/upgrade-hub.js", r"const gradeOrder = \[[^\]]*\];")
    all_grades = _js_fn("web/upgrade-hub.js", r"const gradeAll = \[[^\]]*\];")
    fn = _js_fn("web/upgrade-hub.js", r"const gradeMatches = [^\n]*\n")
    gr = _js_fn("web/upgrade-hub.js", r"const graded=[^\n]*\n")
    src = (ROOT / "web/upgrade-hub.js").read_text(encoding="utf-8")
    pick = _js_fn("web/upgrade-hub.js", r"const pickOn=[^\n]*\n") if "const pickOn=" in src else ""   # absent before the fix
    rows = {"nf": rec(fact=NOT_OFFERED), "bare": rec(), "model": rec(sport="soccer", side="over", grade="B", fact=MODEL_SIDE),
            "ok": rec(over=True, under=True), "legacy": {**rec(), "offer": {"platform": "underdog"}}}
    got = _node(order + all_grades + pick + fn + gr + f"const R={json.dumps(rows)};const o={{}};for(const k in R)o[k]=[gradeMatches(R[k],'B'),graded(R[k]),gradeMatches(R[k],'all')];"
                "console.log(JSON.stringify(o));")
    assert got["nf"] == [False, False, True] and got["bare"] == [False, False, True] and got["model"] == [False, False, True], got
    assert got["ok"] == [True, True, True] and got["legacy"] == [True, True, True], got


@pytest.mark.parametrize("path", ["web/v3/board.js", "web/v3/player.js"])
def test_v3_lean_only_never_names_a_lean_on_a_side_the_app_does_not_offer(path):
    fn = _js_fn(path, r"function leanOnly\(r\) \{.*?\n  \}")
    nograde = {"short": "No grade yet", "label": "No grade yet", "reason": "A published grade is not available for this forecast yet."}
    rows = {"nf": rec(grade=None, hold=nograde, fact=NOT_OFFERED), "bare": rec(grade=None, hold=nograde),
            "ok": rec(grade=None, hold=nograde, over=True, under=True)}
    got = _node(fn + f"const R={json.dumps(rows)};const o={{}};for(const k in R)o[k]=leanOnly(R[k]);console.log(JSON.stringify(o));")
    assert got == {"nf": False, "bare": False, "ok": True}, got


def test_sports_page_table_and_compare_show_no_letter_on_a_side_the_book_does_not_offer():
    badge = _js_fn("web/sports/table.js", r"function leanBadge\(r\) \{.*?\n  \}")
    # the real no-stake helpers leanBadge calls since #110 (main), so the shipped function runs as on the page
    badge = (_js_fn("web/sports/table.js", r"var NO_STAKE_TEXT = \{.*?\};") +
             _js_fn("web/sports/table.js", r"function noStakeKind\(r\) \{[^\n]*\}") +
             _js_fn("web/sports/table.js", r"function noStakeNote\(r\) \{.*?\n  \}") + badge)
    lean = _js_fn("web/sports/compare.js", r"function leanHtml\(r\) \{.*?\n  \}")
    labels = (ROOT / "web" / "sports" / "labels.js").as_posix()
    stubs = ("const root={SportsLabels:require(%s)};const esc=s=>String(s);const edgeText=e=>String(e);"
             "const side=s=>s==='over'?'Over':'Under';" % json.dumps(labels))
    r = {"lean": "under", "grade": "A", "leanOffered": False, "scout": {}, "notValidated": None, "gradeWhy": None}
    got = _node(stubs + badge + lean + f"const r={json.dumps(r)};const ok=Object.assign({{}},r,{{leanOffered:true}});"
                "console.log(JSON.stringify({tNf:leanBadge(r),tOk:leanBadge(ok),cNf:leanHtml(r),cOk:leanHtml(ok)}));")
    assert "data-grade" not in got["tNf"] and "not offered here" in got["tNf"] and "Under" in got["tNf"], got["tNf"]
    assert "data-grade" not in got["cNf"] and "Under" in got["cNf"], got["cNf"]
    assert 'data-grade="A"' in got["tOk"] and 'data-grade="A"' in got["cOk"], got      # control: an offered lean keeps its letter


# ---------------------------------------------------------------- CS2 card: a More the feed states is not offered
def test_cs2_card_marks_a_more_the_feed_does_not_offer_and_shows_no_stake(monkeypatch):
    """grader.py / pick_verdict.py are frozen (tests/test_offer_sides_1201.test_frozen_files_untouched): the grade reads only the
    Under's availability, so on a line whose feed lists 'under' only a model Over keeps its logged letter and stake. The board
    already labels that row (server.side_unavailable reads over_available); the card did so for Less only."""
    import server
    from tests.test_offered_side_e2e_cs2 import DEMON, _body, _rows
    r = _rows(_body(**{DEMON: "under"}))[f"pp:{DEMON}"]                  # a demon whose feed lists 'under' only (TEST FIXTURE edit)
    assert r["over_available"] is False and r["under_available"] is True
    monkeypatch.setattr(server.prizepicks, "board", lambda: {"rows": [r]})
    args = (r["player"], r["prop"], r["scope"], r["line"], "demon", "prizepicks", None)
    assert server.feed_less_available(*args) is True                                   # Under: as before
    assert server.feed_less_available(*args, side="over") is False                     # More: the feed's own statement
    assert server.card_side_unavailable("More", True, False) and server.card_side_unavailable("Less", False, True)
    assert not server.card_side_unavailable("More", True, None) and not server.card_side_unavailable("Less", None, False)
    assert server.side_unavailable({"side": "More", "over_available": False, "graded_sides": {"over": False}}) == server.SIDE_NOT_OFFERED
    import inspect
    src = inspect.getsource(server.Handler)
    assert 'more_av = feed_less_available(name, prop, scope, line, lt, book, mstart, side="over")' in src
    assert "card_side_unavailable(vv.get(\"side\"), less_av, more_av)" in src and "side_unavailable=SIDE_NOT_OFFERED, units=0.0" in src
