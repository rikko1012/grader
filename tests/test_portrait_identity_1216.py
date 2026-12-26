"""Small offline checks for same-origin card portraits. No warmer or network."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

import img_index as ix

PID = "soccer:player:espn:44"
PP = "soccer:prizepicks:77"
URL = "https://static.prizepicks.com/images/players/soccer/77.webp"


def rec(plat, oid="same", pid=PID):
    return {
        "sport": "soccer",
        "player": {"id": pid, "name": "Player", "team": "City"},
        "offer": {"platform": plat, "offer_id": oid},
    }


def item(source, pid=PID, team="359"):
    return {
        "offer": {"player_id": source},
        "research": {"identity": {"player_id": pid, "team_id": "soccer:team:espn:" + team}},
    }


def build(monkeypatch, rows, index, available=None):
    snap = {"images": {PP: URL}, "index": index}
    urls = {}
    monkeypatch.setattr(ix, "_records", lambda *_: (b"fixture", rows, snap))
    monkeypatch.setattr(ix.ic, "register", lambda key, values: urls.update({key: list(values)}))
    monkeypatch.setattr(
        ix.ic, "ready", lambda key: ("etag",) if available is None or key in available else None
    )
    return json.loads(ix.build(None, "soccer")[1]), urls


def test_only_the_exact_platform_can_provide_a_portrait(monkeypatch):
    idx = {
        ("prizepicks", "same"): item(PP),
        ("underdog", "same"): item("soccer:underdog:3", "soccer:player:espn:99", "99"),
    }
    rows = [rec("prizepicks")]
    _, urls = build(monkeypatch, rows, idx)
    assert urls["p", "soccer", "e44"] == [ix.ic.espn_headshot("soccer", "44"), URL]
    assert ("t", "soccer", "359") in urls and ("t", "soccer", "99") not in urls


@pytest.mark.parametrize("platform", ["missing", "unknown"])
def test_ambiguous_missing_or_unknown_platform_never_borrows_a_picture(monkeypatch, platform):
    r = rec(platform)
    if platform == "missing":
        del r["offer"]["platform"]
    idx = {("underdog", "same"): item("soccer:underdog:3"), ("prizepicks", "same"): item(PP)}
    _, urls = build(monkeypatch, [r], idx)
    assert urls["p", "soccer", "e44"] == [ix.ic.espn_headshot("soccer", "44")]


def test_wrong_canonical_player_cannot_borrow_picture_or_team(monkeypatch):
    _, urls = build(
        monkeypatch, [rec("prizepicks")], {("prizepicks", "same"): item(PP, "soccer:player:espn:99")}
    )
    assert urls == {("p", "soccer", "e44"): [ix.ic.espn_headshot("soccer", "44")]}


def test_other_sport_rows_ignored(monkeypatch):
    row = rec("prizepicks")
    row["sport"] = "tennis"
    body, urls = build(monkeypatch, [row], {("prizepicks", "same"): item(PP)})
    assert not urls and not body["p"] and not body["tn"] and not body["n"]


@pytest.mark.parametrize("reverse", [False, True])
def test_later_offer_does_not_remove_source_or_badge(monkeypatch, reverse):
    rows = [rec("prizepicks"), rec("underdog", "two")]
    idx = {
        ("prizepicks", "same"): item(PP),
        ("underdog", "two"): {"offer": {"player_id": "soccer:underdog:3"}},
    }
    body, urls = build(monkeypatch, rows[::-1] if reverse else rows, idx)
    assert urls["p", "soccer", "e44"] == [ix.ic.espn_headshot("soccer", "44"), URL]
    assert body["p"][PID][0].startswith("/img/p/soccer/e44.webp")
    assert body["p"][PID][1].startswith("/img/t/soccer/359.webp")


def test_legacy_unambiguous_offer_and_no_cross_sport_fallback(monkeypatch):
    r = rec("prizepicks")
    del r["offer"]["platform"]
    _, urls = build(monkeypatch, [r], {("prizepicks", "same"): item(PP)})
    assert URL in urls["p", "soccer", "e44"]
    r = rec("prizepicks")
    _, urls = build(monkeypatch, [r], {("prizepicks", "same"): item("tennis:prizepicks:77")})
    assert not r.get("_pp_id")


@pytest.mark.skipif(not shutil.which("node"), reason="node unavailable")
def test_exact_league_hotlink_and_local_image_swap():
    # Extract only the pure helpers, with a tiny fake image node. Never run the page or access a URL.
    root = Path(__file__).resolve().parents[1] / "web"
    base = (root / "upgrade.js").read_text(encoding="utf8")
    faces = (root / "v3" / "faces.js").read_text(encoding="utf8")
    code = base[base.index("const FACE_LG =") : base.index("const headshotUrl =")]
    code += "const root={dataset:{}},setTimeout=()=>{},schedule=()=>{};\n"
    code += faces[faces.index("  var CREST =") : faces.index("  window.ScoutV3.pictureTries =")]
    code += faces[faces.index("  function loaded(") : faces.index("  function newBox(")]
    code += faces[faces.index("  function boardRows(") : faces.index("  function playerCard(")]
    code += r"""
const assert = require('node:assert/strict');
const FIRST = false;
const D = {createElement() {return {events:{},getAttribute(k){return this[k];},classList:{add(){},contains(){return true;}},setAttribute(){},
  addEventListener(k,f){this.events[k]=f;},remove(){this.parentNode=null;}};}};
const native = {present:true,remove(){this.present=false;}};
const box = {classList:{add(){},remove(){},contains(){return true;}},getAttribute(){return '';},setAttribute(){},
  querySelectorAll(s){return s.includes('img.u-face-shot') ? [native] : [];},
  appendChild(n){this.local=n; n.parentNode=this;}};
paint(box,{i:'/img/p/nba/1.webp',t:''});
assert.equal(native.present,true,'do not remove a working picture while replacement loads');
box.local.events.error();
assert.equal(native.present,true,'failed local image must retain original');
const missed=box.local;
assert.equal(resting('/img/p/nba/1.webp'), true);
paint(box,{i:'/img/p/nba/1.webp',t:''});
assert.equal(box.local,missed,'a repaint cannot bypass the retry delay');
CRASH['/img/p/nba/1.webp'].at = 0;
paint(box,{i:'/img/p/nba/1.webp',t:''});
box.local.events.load();
assert.equal(native.present,false,'successful local copy takes over');
assert.equal(espnIdOf('nba','nba:player:espn:42'),'42');
assert.equal(espnIdOf('nfl','','nflplayerespn42'),'42');
assert.equal(espnIdOf('nba','nfl:player:espn:42','nbaplayerespn42'),null);
assert.equal(espnIdOf('nba','','nflplayerespn42'),null);
assert.equal(espnIdOf('nba','nba:team:espn:42'),null);
assert.equal(espnIdOf('lol','','nbaplayerespn42'),null);
const SPORT_OF={NBA:'nba'}, WITH={nba:1};
const seen=[];
function face(sport, name, pid){ seen.push([sport,name,pid]);return null; }
const avatar={textContent:'AL',getAttribute(){return 'nba:player:espn:42';},hasAttribute(){return false;}};
const header={querySelector(s){
 if (s===':scope > b') return {textContent:'Athlete'};
 if (s===':scope > span:not(.u-face)') return {textContent:'NY vs BOS · NBA'};
 return avatar;
}};
boardRows({querySelectorAll(s){return s.endsWith('.h-player-head')?[header]:[];}});
assert.deepEqual(seen,[['nba','Athlete','nba:player:espn:42']]);
"""
    subprocess.run(["node", "-"], input=code, text=True, check=True, timeout=5)
