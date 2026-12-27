"""os-l1 in the page code, with node: the letter of a line sold only against the model is for reading. It never leads its prop's row, is no
lean of the market sheet, no pick of the bell and no line of "Find props"."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[1] / "web"
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")


def rec(app, side, grade, p, off, line=.5, **market):
    fact = {"kind": "model_side_not_offered", "actionable": False, "model_side": "under"} if off else None
    return {"sport": "nhl", "key": app, "event": {"id": "e", "start_utc": "2026-12-28T00:00:00Z"}, "player": {"key": "p", "id": "p", "name": "Trevor Zegras"},
            "market": {"stat": "points", "period": "full_game", "line_type": "standard", **market},
            "offer": {"platform": app, "offer_id": app, "line": line, "over": {"offered": True}, "under": {"offered": not off}},
            "scout": {"side": side, "grade": grade, "p_side": p, "p_" + side: p, "hold": None, "units": 0, "offer_fact": fact, "projection": .4}}


def node(code):
    r = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr[-1500:]
    return json.loads(r.stdout)


def test_the_real_pick_stays_the_row_of_its_prop():
    sold, pick = rec("underdog", "over", "D", .3, True), rec("prizepicks", "under", "A", .7, False)
    plain = rec("prizepicks", "under", None, .7, False)
    plain["scout"].update(ap="usual", grade="C")
    url = (WEB / "upgrade-lines.js").as_uri()
    got = node(f"import {{pickMain}} from {json.dumps(url)}; const [s,p,q]={json.dumps([sold, pick, plain])};"
               "console.log(JSON.stringify([[s,p],[p,s],[s,q],[q,s],[s]].map(a=>pickMain(a,false).key)))")
    assert got == ["prizepicks"] * 4 + ["underdog"]


def test_the_market_sheet_and_the_bell_read_no_lean_from_it():
    sheet, bell = ((WEB / "v3" / f).read_text(encoding="utf-8") for f in ("sheets-tool.js", "bell.js"))
    sold = re.search(r"const sold = s => .*?;\n", sheet.replace("\r\n", "\n")).group(0)
    assert "!sold(x.scout)" in sheet and "s.side && r.shown && !sold(s)" in sheet
    body = bell.replace("\r\n", "\n")
    code = body[body.index("  function chanceOf(r)"):body.index("  function tone(n)")]
    rows = [rec("underdog", "over", "D", .3, True), rec("prizepicks", "under", "A", .7, False), rec("prizepicks", "over", "D", .45, False)]
    got = node(sold + "const num=x=>typeof x==='number'&&isFinite(x),LETTERS={A:1,B:1,C:1,D:1},shareLink=()=>'',sideWord=s=>s;" + code
               + "const R=" + json.dumps(rows) + ";console.log(JSON.stringify([R.map(r=>sold(r.scout)),R.map(r=>{const n=numbers(r,null);return [n.side,n.grade,n.p]})]))")
    assert got == [[True, False, False], [[None, None, None], ["under", "A", .7], ["over", "D", .45]]]


def test_find_props_leaves_it_out():
    js = (WEB / "v3" / "slips.js").read_text(encoding="utf-8").replace("\r\n", "\n")
    m = re.search(r"var rows = keys\.map\(.*?\n      \}\);", js, re.S).group(0)
    rows = {"a": rec("underdog", "over", "D", .3, True), "b": rec("prizepicks", "under", "A", .7, False)}
    assert node(f"const recs={json.dumps(rows)},keys=Object.keys(recs);{m}console.log(JSON.stringify(rows.map(x=>x.k)))") == ["b"]
