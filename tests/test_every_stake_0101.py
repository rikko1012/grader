"""everystake-0101 (owner, Jan 1, 2027: "we shouldnt have any 0U props ever", "everything needs a unit and grade").
The page prints a unit and a grade on every line a member can take. The record, and every rule that picks, keep the model's stake."""
import json
import os
import re
import shutil
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = open(os.path.join(ROOT, "web", "upgrade.js"), encoding="utf-8").read()
NODE = shutil.which("node")
BLOCK = SRC[SRC.index("  const SIZES = {"):SRC.index("  window.scoutSize = {")]


def run(rows, on=True, words=()):
    js = """
const isNum=v=>typeof v==='number'&&Number.isFinite(v), cap=s=>s[0].toUpperCase()+s.slice(1), serverNow=()=>1000000;
const R={me:{features:{every_stake:%s}}}, oneSided=r=>r.one||null, personalSide=()=>false, offeredRead=r=>r.read||null;
%s
console.log(JSON.stringify({rows:%s.map(r=>sizeRead(r)),words:%s.map(sizeWords)}));
""" % (json.dumps(on), BLOCK, json.dumps(rows), json.dumps(list(words)))
    out = subprocess.run([NODE, "-"], input=js, capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def row(sport="nba", p=.6, grade="B", units=0, line="standard", plat="prizepicks", over=None, **scout):
    return {"sport": sport, "market": {"line_type": line}, "offer": {"platform": plat, "over": over or {"offered": True}, "under": {"offered": True}},
            "scout": {"side": "over", "p_side": p, "grade": grade, "units": units, "units_model": units, **scout}}


def spare(line=18.5, games=None, over=True, under=True, plat="prizepicks", **scout):
    """A line without a model pick."""
    return {"sport": "nba", "market": {"line_type": "standard"}, "history": {"l20": games} if games else {},
            "offer": {"platform": plat, "line": line, "over": {"offered": over}, "under": {"offered": under}}, "scout": {"side": None, "units": 0, **scout}}


needs_node = pytest.mark.skipif(not NODE, reason="node is not installed")


@needs_node
def test_every_line_with_a_side_has_a_grade_and_a_unit():
    got = run([row(), row(grade="A"), row("soccer", grade="A"), row("soccer", grade="A+"), row(grade="Lean"), row(grade=None),
               row(grade=None, std={"line": 6.5, "grade": "A"}, hold={"short": "Graded at 6.5 · A"}), row(grade="A", line="demon"),
               row(p=.4, grade=None), row(p=.4, grade="D"), row("cfb", grade="A"), row("soccer", grade="A", no_stake="no_edge")])["rows"]
    assert [(x["letter"], x["units"]) for x in got] == [
        ("B", .5), ("A", 1), ("A", 2), ("A+", 3), ("Lean", .5), ("Lean", .5), ("Lean", .5), ("Lean", .5), ("D", .1), ("D", .1), ("A", .5), ("A", .5)]


@needs_node
def test_the_models_own_stake_stands_and_a_long_payout_is_small():
    got = run([row(units=1.5), row(units=1, stake_until=2000), row(units=1, stake_until=1), row(plat="underdog", over={"offered": True, "payout": 1.6}),
               row(plat="underdog", over={"offered": True, "payout": 3.2}), row(plat="bovada", over={"offered": True, "price": 6.0})])["rows"]
    assert [x["units"] for x in got] == [1.5, 1, None, .25, .1, .1]


@needs_node
def test_no_data_ruled_out_or_switched_off_prints_nothing():
    bare, out, closed = spare(), spare(projection=20.1, hold={"short": "Ruled out"}), spare(projection=20.1)
    closed["offer"].update(over={"offered": False}, under={"offered": False})
    assert run([bare, out, closed])["rows"] == [None] * 3
    assert run([row()], on=False)["rows"] == [None]


@needs_node
def test_a_line_with_only_the_weaker_side_reads_d():
    r = row(p=.26, grade=None, offer_fact={"actionable": False})
    r["read"] = {"side": "over", "p": .26}
    assert run([r])["rows"] == [{"side": "over", "letter": "D", "units": .1}]


@needs_node
def test_a_line_without_a_pick_reads_its_own_numbers_and_never_a_letter():
    games = {"n": 20, "over": 6, "under": 13}
    got = run([spare(p_over=.47, p_under=.53), spare(projection=20.1), spare(projection=17.0), spare(games=games), spare(projection=18.5, games=games),
               spare(projection=17.0, under=False), spare(p_over=.6, p_under=.4, chance_withheld=True, projection=17.0),
               spare(games={"n": 4, "over": 4, "under": 0}), spare(games={"n": 20, "over": 10, "under": 10})])["rows"]
    assert [x and (x["letter"], x["side"], x["units"], x["basis"]) for x in got] == [
        ("Lean", "under", .5, "chance"), ("Lean", "over", .5, "projection"), ("Lean", "under", .5, "projection"), ("Lean", "under", .5, "games"),
        ("Lean", "under", .5, "games"), ("D", "over", .1, "projection"), ("Lean", "under", .5, "projection"), None, None]


@needs_node
def test_the_zero_sentences_are_gone():
    texts = ["Research only. Stake 0U.", "The model allocated 0U to this line.", "Board stake 1U. The sport model assigned 0U.",
             "This soccer line is shown without a stake.", "No stake: the market prices this side at least as high.", "View only. No stake or Auto-build.",
             "The probability clears the reference. The model assigned no stake. Stake 0U."]
    got = [t.strip() for t in run([], words=texts)["words"]]
    assert got == ["", "", "Board stake 1U.", "", "The market prices this side at least as high.", "View only. Not in Auto-build.", "The probability clears the reference."]
    import grade_every
    for t in run([], words=list(grade_every._OFFER_ZERO.values()))["words"]:
        assert "0U" not in t
    assert run([], on=False, words=texts)["words"] == texts


def test_the_page_never_writes_the_size_into_a_record():
    """Auto-build, alerts and tracking read scout.units: it stays the model's number."""
    for name in ("upgrade.js", "upgrade-hub.js", "v3/board.js", "v3/cs2-tools.js"):
        text = open(os.path.join(ROOT, "web", *name.split("/")), encoding="utf-8").read()
        assert not re.search(r"(?:scout|\bs)\.units\s*=[^=]", text), name
    hub = open(os.path.join(ROOT, "web", "upgrade-hub.js"), encoding="utf-8").read()
    assert "funded:r.scout.units>0" in hub


def test_the_switch():
    api = open(os.path.join(ROOT, "workspace_api.py"), encoding="utf-8").read()
    assert '"every_stake": True' in api and "units_all.every_stake_on()" in api


def test_the_assistant_names_the_size_the_card_prints(monkeypatch):
    import units_all
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.delenv("SCOUT_EVERY_STAKE_0101", raising=False)
    rec = row("soccer", grade="A", no_stake="model_zero", stake_reason="The model allocated 0U to this line.")
    new = units_all.as_printed(rec)["scout"]
    assert (new["units"], new["stake_reason"], new.get("no_stake")) == (2.0, None, None)
    assert rec["scout"]["units"] == 0 and rec["scout"]["no_stake"] == "model_zero"          # the row itself stays
    low = units_all.as_printed(row("soccer", p=.3, grade="D", no_stake="model_zero"))["scout"]
    assert low["units"] == .1 and low["no_stake"] == "model_zero"                             # under 50%: still a pass
    monkeypatch.setenv("SCOUT_EVERY_STAKE_0101", "0")
    assert units_all.as_printed(rec) is rec


def test_the_switch_in_words(monkeypatch):
    import units_all
    monkeypatch.delenv("SCOUT_EVERY_STAKE_0101", raising=False)
    assert units_all.every_stake_on()
    monkeypatch.setenv("SCOUT_EVERY_STAKE_0101", "0")
    assert not units_all.every_stake_on()


@needs_node
def test_the_assistant_reads_a_line_without_a_pick_like_the_card(monkeypatch):
    import units_all
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.delenv("SCOUT_EVERY_STAKE_0101", raising=False)
    games = {"n": 20, "over": 6, "under": 13}
    rows = [spare(p_over=.47, p_under=.53), spare(projection=20.1), spare(games=games), spare(projection=17.0, under=False), spare(),
            spare(projection=20.1, hold={"short": "Ruled out"}), spare(games={"n": 4, "over": 4, "under": 0}), spare(p_over=.6, p_under=.4, chance_withheld=True, projection=17.0)]
    for rec, page in zip(rows, run(rows)["rows"]):
        s = units_all.as_printed(rec)["scout"]
        assert (s["side"], s["units"]) == ((page["side"], page["units"]) if page else (None, 0))
        assert rec["scout"]["side"] is None and rec["scout"]["units"] == 0
