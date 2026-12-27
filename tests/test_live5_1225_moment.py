"""One moment (Dec 25, 2026; written anew for main's code, live5-1227): the board's row of a line and the record its own card's document is made
for say the same numbers by the page's own comparison (web/upgrade.js sameShown), in every sport and also for a line the self-audit holds.
Two that differed for good would make every open card read its document again and never call it the row's."""
import json
import re
import shutil
import subprocess
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

import whop_auth
from tests.live5_harness import Sport, env, world  # noqa: F401
from tests.test_expansion_main_board import expansion  # noqa: F401

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")
UP = (Path(__file__).resolve().parent.parent / "web" / "upgrade.js").read_text(encoding="utf-8")
SPORTS = ["cs2", "nba", "nfl", "lol", "soccer", "tennis", "dota"]


def get(w, path):
    q = urllib.request.Request(f"{w.url}/api/upgrade/{path}", headers={"Cookie": f"{whop_auth.COOKIE}=good-truth"})
    with urllib.request.urlopen(q, timeout=20) as r:
        return json.loads(r.read())


def cards(world, sport, exp, monkeypatch, held=None):  # noqa: F811
    """[(the board's row, the record of its card's document)] of every row of the board"""
    if sport == "dota":
        from tests.test_dota_grades_on_browser import _board
        exp = _board(monkeypatch)
        world.again = lambda: __import__("server")._RESULTS.clear()
    sp = Sport(world, sport, exp)
    sp.put("A")
    sp.settle("A", None)
    if held:
        held(sp)
    return [(r, get(world, "line?" + urllib.parse.urlencode({"sport": sport, "book": r["offer"]["platform"], "id": r["offer"]["offer_id"]}))["record"]) for r in sp.all()]


def unlike(tmp_path, pairs):
    """the pairs the page would take for two moments, with the fields that differ"""
    i = UP.index("  const SHOWN = [")
    js = ("const pairs=JSON.parse(require('fs').readFileSync(process.argv[2]));\n" + UP[i:UP.index("\n", UP.index("  const sameShown = ", i))]
          + "\nconsole.log(JSON.stringify(pairs.filter(([a,b])=>!sameShown(a,b)).map(([a,b])=>[a.key,a.offer.line,b.offer.line,SHOWN.filter(f=>JSON.stringify(a.scout[f]??null)!==JSON.stringify(b.scout[f]??null)).map(f=>[f,a.scout[f],b.scout[f]])])));")
    (tmp_path / "f.js").write_text(js, encoding="utf-8")
    (tmp_path / "pairs.json").write_text(json.dumps(pairs), encoding="utf-8")
    out = subprocess.run([NODE, str(tmp_path / "f.js"), str(tmp_path / "pairs.json")], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_the_comparison_names_what_a_member_reads():
    names = set(re.findall(r'"(\w+)"', re.search(r"const SHOWN = \[(.*?)\];", UP, re.S).group(1)))
    assert {"side", "p_side", "p_over", "p_under", "projection", "grade", "units", "hold"} <= names, names


@pytest.mark.parametrize("sport", SPORTS)
def test_a_row_and_its_cards_record_are_of_one_moment_when_nothing_moves(world, expansion, sport, monkeypatch, tmp_path):  # noqa: F811
    got = cards(world, sport, expansion, monkeypatch)
    assert got and any(r["scout"]["projection"] is not None for r, _ in got)
    odd = unlike(tmp_path, got)
    assert not odd, odd[:6]


@pytest.mark.parametrize("sport", ["cs2", "nba", "lol", "soccer"])
def test_a_withheld_line_says_the_same_on_the_board_and_on_its_card(world, expansion, sport, monkeypatch, tmp_path):  # noqa: F811
    """the self-audit takes chance, letter and stake off a held line, on the board and on the card by two different ways through the code"""
    import self_audit
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "0")                     # with it on the held line is graded again, on both alike
    before = dict(self_audit._STATE)

    def held(sp):
        own = {(str(r["offer"]["platform"]), str(r["offer"]["offer_id"])): {"why": ["side"], "player": r["player"]["name"], "line": r["offer"]["line"]} for r in sp.all()}
        self_audit._STATE.update(loaded=True, holds={sport: own}, gen=before["gen"] + 1)
    try:
        got = cards(world, sport, expansion, monkeypatch, held)
    finally:
        self_audit._STATE.update(loaded=before["loaded"], holds=before["holds"], gen=before["gen"] + 2)
    assert got and all(r["scout"].get("chance_withheld") for r, _ in got)
    odd = unlike(tmp_path, got)
    assert not odd, odd[:6]
