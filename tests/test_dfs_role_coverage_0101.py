"""A captain and utility slot require different eligible player identities."""
from pathlib import Path
import shutil
import subprocess

import pytest


def test_assignment_and_slot_shortfalls():
    if not shutil.which("node"):
        pytest.skip("Node not installed")
    code = r"""
const A=require('node:assert/strict'),V=require('./web/v3/dfs-instant.js').vacancies;
const player=(id,...positions)=>({id:String(id),positions});
const slots=(...choices)=>choices.map((x,i)=>({name:String(i),positions:x?x.split('/'):[]}));
const six=slots(...Array(6).fill('G/F'));
const pool=Array.from({length:5},(_,i)=>player(i,i<3?'G':'F'));
A.equal(V(pool,six),1); // Five utilities cannot also fill captain.
A.equal(V([...pool,pool[1]],six),1);
A.equal(V([...pool,player(6,'F')],six),0);
A.equal(V([...pool,player(6,'C')],six),1);
A.equal(V([player(0,'G','F'),player(1,'G')],slots('G','F')),0);
A.equal(V([player(0,'G','F'),player(1,'C')],slots('G','F')),1);
A.equal(V([player(0,'G','F'),player(1,'C')],slots('','G')),0);
A.equal(V([],slots('G','F')),2);
// Exhaust every possible set of four three-position players. Independent
// enumeration allows skipping a slot and reserves each ID at most once.
const choices=['G','F','C'],open=slots('G/F','F','C','G');
function trial(players,i=0){
  if(i===open.length)return 0;
  let best=trial(players,i+1);
  for(const p of players)if(p.positions.some(t=>open[i].positions.includes(t))){
    best=Math.max(best,1+trial(players.filter(r=>r.id!==p.id),i+1));
  }
  return best;
}
for(let n=0;n<4096;n++){
  const seats=Array.from({length:4},(_,i)=>player(i,...choices.filter((_,k)=>(n>>(3*i+k))&1)));
  const prior=JSON.stringify([seats,open]);
  A.equal(V(seats,open),4-trial(seats));
  A.equal(JSON.stringify([seats,open]),prior);
}
"""
    subprocess.run(["node","-e",code],cwd=Path(__file__).resolve().parents[1],check=True,timeout=20)
