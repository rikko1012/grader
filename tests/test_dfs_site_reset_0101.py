"""Offline route transitions through the real DFS controller and worker."""
import pytest

from tests.test_desk_dfs_availability_0101 import NODE, check

pytestmark = pytest.mark.skipif(not NODE, reason="Node is required")

SWITCH = r"""
const calls=[];
const poolPlayers=players.map((p,i)=>({...p,id:'college-'+i,positions:[i%2?'G':'F']}));
const roles=new Map(poolPlayers.map(p=>[p.name,p.positions[0]]));
const college=rows.map(r=>({...r,sport:'cbb',player:{...r.player,
  role:roles.get(r.player.name),
  id:r.player.id.replace('nba:player:', 'cbb:')}}));
const pool=(slate,players)=>({slate,players,available:true,now:clock,until:clock+50000,revision:'1'.repeat(32)});
GraderBoard.deskGames=async path=>{
  const args=new URL(path,'https://local.invalid').searchParams;
  const site=args.get('site'),sport=args.get('sport');
  calls.push([sport,site]);
  if(sport==='nba'&&site!=='draftkings')return pool(slate,players);
  if(sport==='cbb'&&site!=='fanduel')return pool({...slate,site:'draftkings',sport},poolPlayers);
  return {available:false};
};
const dfs=PGDeskDFS({S,now:()=>clock,active:()=>true,draw(){},notify(){},next(){}});
async function enter(sport,records=[],full=false){
  dfs.release(full);
  sent=[];calls.length=0;
  S.sport=sport;S.cfg={...cfg,sport,slates:true};
  S.data=D.build({records},S.cfg);
  dfs.reconcile(true);
  await new Promise(resolve=>setImmediate(resolve));
}
await enter('nba',rows);
assert.deepEqual(calls,[['nba','auto']]);
legal();
assert.equal(hook.site(),'fanduel');
"""


def test_auto_fanduel_does_not_hide_next_sports_draftkings_lineup():
    check(SWITCH + r"""
await enter('cbb',college);
assert.deepEqual(calls,[['cbb','draftkings']]);
assert.equal(hook.site(),'draftkings');
assert.equal(sent.length,1);
assert.ok(hook.current());
assert.equal(hook.items()[0].ids.length,8);
assert.ok(hook.items()[0].ids.every(id=>id.startsWith('college-')));
for(const sport of ['cfb','nhl']){
  await enter('nba',rows);legal();
  await enter(sport);
  assert.deepEqual(calls,[[sport,'draftkings']]);
  assert.equal(hook.site(),'draftkings');
  assert.equal(sent.length,0);
  assert.ok(!hook.current());
}
""")


def test_explicit_fanduel_choice_persists_until_full_release():
    check(SWITCH + r"""
dfs.act('site','fanduel');
await enter('cbb',college);
assert.deepEqual(calls,[['cbb','fanduel']]);
assert.equal(hook.site(),'fanduel');
assert.ok(!hook.current());
await enter('cbb',college,true);
assert.deepEqual(calls,[['cbb','draftkings']]);
assert.ok(hook.current());
""")


def test_import_on_automatically_selected_site_survives_normal_navigation():
    check(SWITCH + r"""
await dfs.field('file','',{files:[{name:'s.csv',size:500}]});
assert.equal(hook.site(),'fanduel');
await enter('nba',rows);
assert.deepEqual(calls,[]);
assert.equal(hook.site(),'fanduel');
legal();
""")
