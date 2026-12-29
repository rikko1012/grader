"""Auto-build and personal tracking apply different funding checks to the same offer."""
from pathlib import Path
import shutil
import subprocess

import pytest

from tests.test_workspace_api import API, call, env  # noqa: F401


def test_selection_follows_active_server_gate_even_without_display_sizing(env, monkeypatch):
    for select, display in (("0", "0"), ("1", "0"), ("0", "1"), ("0", "0")):
        monkeypatch.setenv("SCOUT_PRICE_GUARD", display)
        monkeypatch.setenv("SCOUT_SELECTION_PRICE", select)
        status, doc = call(env, "GET", API+"me")
        assert status == 200
        features = doc["features"]
        assert features.get("price_guard", False) is (display == "1")
        assert features.get("selection_price", False) is ("1" in (select, display))


CLIENT = r"""
const fs = require('node:fs'), assert = require('node:assert/strict');
const source = s => fs.readFileSync('web/'+s+'.js','utf8').replaceAll('\r\n','\n');
const up = source('upgrade'), hub = source('upgrade-hub'), tab = source('v3/research-build');
function part(src, first, last) {
  const a=src.indexOf(first), b=src.indexOf(last,a+1);
  assert(a>=0 && b>a, first);
  return src.slice(a,b);
}
const f={gen_all:true,gen_board:true,every_track:true,ga_guards:true,new_sports:{nhl:'NHL',cfb:'CFB'}};
const R={me:{features:f},boards:{}}, T={legs:[]}, MAX_LEGS=6;
const PLATFORMS={underdog:{slip:true},prizepicks:{slip:true}};
let now = Date.parse('2030-01-01T10:00:00Z');
const isNum=Number.isFinite,num=isNum,serverNow=()=>now,held=r=>!!r.scout.hold;
const eligible = eval('(()=>{'+
  part(up,'  const isObj =','\n')+
  part(up,'  const locks =','  const startWord =')+
  part(up,'  const slipOffer =','  const printedSide =')+
  part(up,'  const ONE_SIDED =','  const oneSidedNote =')+
  part(up,'  const layerLeg =','\n')+
  part(up,'  const gaGuards =','  /* Facts about one leg')+
  part(up,'  const buildable =','  function legWithheld')+
  part(up,'  function registerSports(me)', '  /* qol-1223:')+
  'const C={boardGen,layerLeg,autoBlocked,printedChanceOf};'+
  part(hub,'  const genAll=','\n')+
  part(hub,'  const slipLine=', '  /* how many matches')+
  part(tab,'    const newer=', '    const choice=')+
  'return {registerSports,read:r=>[buildable(r),!!slipLine(r,r.offer.platform),!blocked(r),!addRefusal(r,r.scout.side)]};})()');
"""


@pytest.mark.skipif(not shutil.which("node"), reason="Node is required")
def test_funded_manual_picks_are_filtered_only_from_automated_surfaces():
    checks = r"""
const later = now+7200000, iso = t=>new Date(t).toISOString();
const yes=[true,true,true,true], personal=[false,false,false,true];
for (const guarded of [false,true]) for (const sport of ['nhl','cfb','nba','nfl']) {
  f.ga_guards=guarded;
  const market={line_type:'standard',period:'full_game',stat:sport==='nhl'?'saves':'points'};
  const r={sport,market,player:{key:'single'},state:{kind:'ok'},research_only:true,slip_ok:false,
    manual_track:['nba','nfl'].includes(sport),
    scout:{grade:'A',ga:'ga-1',side:'over',p_over:.64,read_rev:'proof',units:1.5,units_model:0,
           stake_basis:'board',stake_until:later/1000},
    offer:{platform:'underdog',line:23.5,revision:'exact',over:{offered:true},under:{offered:true}},
    event:{start_utc:iso(later),status:'scheduled'}};
  const before=JSON.stringify(r);
  eligible.registerSports({features:{}});
  assert.deepEqual(eligible.read(r),yes,sport+' rollback');
  eligible.registerSports({features:{selection_price:true}});
  assert.deepEqual(eligible.read(r),personal,sport+' active');
  assert.equal(JSON.stringify(r),before);
  const own={...r,slip_ok:true,research_only:false,
     scout:{...r.scout,stake_basis:undefined,units_model:1.5,ga:undefined}};
  assert.deepEqual(eligible.read(own),yes,'native stake');
  if (sport==='nba'||sport==='nfl') {
    const research={...own,scout:{...own.scout,units:0,units_model:0,sizing:{reason:'research'},
                     validation:{kind:'research'}}};
    assert.deepEqual(eligible.read(research),yes,'permitted research anchor');
  }
  assert.equal(eligible.read({...r,scout:{...r.scout,no_stake:'model_zero'}})[0],false);
  eligible.registerSports({features:{selection_price:false}});
  assert.deepEqual(eligible.read(r),yes,'no flag leak');
}
"""
    result = subprocess.run([shutil.which("node"), "-e", CLIENT+checks], cwd=Path(__file__).resolve().parents[1],
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
