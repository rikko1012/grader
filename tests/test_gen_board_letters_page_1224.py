"""gen-2 on the page: the functions of web/upgrade.js that decide whether a generated leg may stand on a slip, run in node."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

SRC = (Path(__file__).resolve().parents[1] / "web" / "upgrade.js").read_text(encoding="utf-8")
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")


def run(rows, **features):
    layer = next(x for x in SRC.splitlines() if x.startswith("  const layerLeg = "))
    make = SRC[SRC.index("  const gaGuards"):SRC.index("  const autoBlocked")] + next(x for x in SRC.splitlines() if x.startswith("  const autoBlocked")) + "\n"
    build = SRC[SRC.index("  const buildable = "):SRC.index("  function legWithheld")]
    code = ("const isNum=Number.isFinite,PLATFORMS={prizepicks:{slip:true},underdog:{slip:true}},slipOffer=r=>!!(PLATFORMS[r.offer.platform]||{}).slip;"
            "let R={me:{features:%s},boards:{}};\n%s\n%s\n%s\nconsole.log(JSON.stringify(%s.map(r=>[boardGen(r),autoBlocked(r),buildable(r)])))"
            % (json.dumps(dict({"ga_guards": True, "every_track": True, "gen_board": True}, **features)), layer, make, build, json.dumps(rows)))
    out = subprocess.run([shutil.which("node"), "-e", code], capture_output=True, text=True, timeout=30, encoding="utf-8")
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def row(sport="nba", scout=None, offer=None, **kw):
    s = dict({"side": "under", "grade": "A", "units": 1.0, "p_side": .58, "ga": "ga-1", "ap": "model", "hold": None}, **(scout or {}))
    o = dict({"platform": "underdog", "line": 7.5, "over": {"offered": True}, "under": {"offered": True}}, **(offer or {}))
    return dict({"sport": sport, "scout": s, "offer": o, "market": {"stat": "assists", "period": "full_game", "line_type": "standard"},
                 "state": {"kind": "ok"}, "slip_ok": False, "research_only": True}, **kw)


@pytest.mark.parametrize("sport", ["nba", "nfl", "cs2", "lol", "dota", "soccer", "tennis"])
def test_a_board_letter_stands_on_a_generated_slip(sport):
    rows = [row(sport), row(sport, scout={"ap": None})]
    assert run(rows) == [[True, False, True]] * 2
    assert run(rows, gen_board=False)[0][:2] == [False, True] and not run(rows, gen_board=False)[0][2]


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_research_anchor_requires_the_price_checked_native_letter(sport):
    s = {"grade": "B", "ga": None, "ap": None, "units": 0, "sizing": {"reason": "research"},
         "validation": {"kind": "research"}}
    choices = [row(sport, scout={**s, **override}, slip_ok=True, research_only=False)
               for override in ({}, {"no_stake": "role"}, {"ap": "form"}, {"sizing": None},
                                {"sizing": {"reason": "entry_price"}}, {"chance_withheld": True})]
    assert [p[2] for p in run(choices)] == [True, False, False, False, False, False]
    assert not run(choices, slip_rules={"skip": [[sport, "assists", "full_game"]]})[0][2]


@pytest.mark.parametrize("bad", [row(scout={"grade": "C"}), row(scout={"grade": "Lean"}), row(scout={"units": 0}), row(scout={"hold": {"label": "x"}}),
                                 row(scout={"std": {"line": 8.5}}), row(offer={"over": {"offered": False}}), row(offer={"platform": "fanduel"}),
                                 row(extra=True), row(state={"kind": "held"}), row("nhl"),
                                 row(market={"stat": "assists", "period": "full_game", "line_type": "demon"})])
def test_everything_else_stays_off(bad):
    (gen, blocked, build), = run([bad])
    assert not gen and blocked and not build


def test_a_line_only_the_newest_list_has_is_offered_where_the_server_takes_it():
    """The server reads its result from the box score (every_track.settle_of): without a game log or its game's own id the page offers no build."""
    kw = dict(inventory_only=True, view_only=False, event={"id": "nba:espn:401"}, history={"l10": {"n": 10}})
    good = row(**kw)
    assert run([good, row("nfl", **dict(kw, event={"id": "nfl:espn:401"}))]) == [[True, False, True]] * 2
    bad = [row(**dict(kw, **c)) for c in (dict(view_only=True), dict(history={"l10": None}), dict(event={"id": "nba:fixture:ab12"}), dict(event={"id": "nba:combo:ab12"}))]
    assert run(bad) == [[False, True, False]] * 4
    assert run([good], gen_board=False)[0] == [False, True, False]
