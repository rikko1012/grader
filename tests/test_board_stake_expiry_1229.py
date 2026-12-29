"""Replay the browser's Auto-build and Genie filters against the service clock."""
import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(not shutil.which("node"), reason="Node is required")
def test_build_filters_use_the_earliest_verified_deadline():
    script = r"""
const fs = require("node:fs"), assert = require("node:assert/strict");
const src = name => fs.readFileSync("web/"+name+".js","utf8").replaceAll("\r\n","\n");
const up = src("upgrade"), hub = src("upgrade-hub");
function part(file, first, last) {
  const a = file.indexOf(first), b = file.indexOf(last, a+1);
  assert(a >= 0 && b > a, first);
  return file.slice(a,b);
}
const f = {ga_guards:true, gen_board:true, every_track:true, gen_all:true, new_sports:{cfb:"CFB"}};
const R = {me:{features:f}}, isNum = Number.isFinite, num = isNum;
const PLATFORMS = {prizepicks:{slip:true}};
const due = Date.parse("2030-03-14T19:00:00Z"), iso = t=>new Date(t).toISOString();
let now = due-1;
const serverNow = ()=>now;
const read = eval("(()=>{" +
  part(up, "  const locks =", "  const startWord =") +
  part(up, "  const slipOffer =", "  const printedSide =") +
  part(up, "  const layerLeg =", "\n") +
  part(up, "  const gaGuards =", "  function addRefusal") +
  part(up, "  const buildable =", "  function legWithheld") +
  part(hub, "  const genAll=", "\n") +
  "const C={layerLeg,boardGen,autoBlocked,printedChanceOf};" +
  part(hub, "  const slipLine=", "  /* how many matches") +
  "return r=>[buildable(r),slipLine(r,r.offer.platform),r.sport==='cfb'?layerLeg(r):boardGen(r)];})()");
for (const guarded of [true, false]) for (const sport of ["nfl","cfb"]) {
  f.ga_guards = guarded;
  const later = due + 7200000;
  const r = {sport, state:{kind:"ok"}, market:{line_type:"standard"}, research_only:true, slip_ok:false,
    scout:{ga:"ga-1",grade:"B",side:"over",p_over:.62,units:.5,units_model:0,read_rev:"one",
           stake_basis:"board",stake_until:later/1000},
    event:{start_utc:iso(later),lock_utc:iso(later),status:"scheduled"},
    offer:{platform:"prizepicks",line:3.5,revision:"first",over:{offered:true},under:{offered:true}}};
  const yes = [true,true,true], no = [false,false,false];
  for (const [obj,key,value] of [[r.scout,"stake_until",due/1000], [r.event,"lock_utc",iso(due)],
                                 [r.event,"start_utc",iso(due)], [r.offer,"expires_at",iso(due)]]) {
    const previous = obj[key];
    obj[key] = value;
    now = due-1;
    assert.deepEqual(read(r),yes,key);
    now = due;
    assert.deepEqual(read(r),no,key);
    now = due+1;
    assert.deepEqual(read(r),no,key);
    obj[key] = previous;
    assert.deepEqual(read(r),yes,"fresh proof");
  }
  for (const value of [undefined, null, "late", NaN, Infinity]) {
    assert.deepEqual(read({...r,scout:{...r.scout,stake_until:value}}),no);
  }
  for (const change of [{locked:true},{suspended:true},{closed:true},{expires_at:"bad"}]) {
    assert.deepEqual(read({...r,offer:{...r.offer,...change}}),no);
  }
  assert.deepEqual(read({...r,scout:{...r.scout,no_stake:"model_hold"}}),no);
}
"""
    result = subprocess.run([shutil.which("node"), "-e", script], cwd=Path(__file__).resolve().parents[1],
                            capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stderr
