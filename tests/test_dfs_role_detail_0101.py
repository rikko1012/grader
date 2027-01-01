"""Use the production renderer, scoring and solver. No remote salary reads."""
import subprocess

import pytest

from tests.test_desk_dfs_availability_0101 import NODE, ROOT, SETUP

pytestmark = pytest.mark.skipif(not NODE, reason="Node is required")

SINGLE = r"""
const singlePlayers=players.slice(0,7).map((p,i)=>({...p,
  game:games[0].id,team:i%2?'ATL':'BOS',opponent:i%2?'BOS':'ATL',
  captain_id:site==='draftkings'?'special-'+i:p.id,captain_salary:7800,average:60.25}));
const singleSlate={...slate,site,format:'showdown',games:[games[0]]};
const group=singlePlayers.flatMap((p,i)=>rows.filter(r=>r.player.name===p.name).map(r=>({
  ...r,player:{...r.player,team:p.team,opponent:p.opponent},
  event:{...r.event,id:p.game,teams:['ATL','BOS']},
  scout:{projection:r.market.stat==='points'?30.25-2*i:r.scout.projection}
})));
const settle=()=>new Promise(resolve=>setImmediate(resolve));
const card=ctrl=>ctrl.view().split('<aside class="pgd-card pgd-focus"')[1].split('</aside>')[0];
async function single(records=group){
  S.cfg.slates=true;
  sent=[];install(records);
  GraderBoard.deskGames=async()=>({available:true,now:clock,until:clock+60000,
    revision:'d'.repeat(32),slate:singleSlate,players:singlePlayers});
  const ctrl=PGDeskDFS({S,now:()=>clock,active:()=>true,draw(){},notify(){},next(){}});
  if(site==='fanduel')ctrl.act('site',site);
  else ctrl.activate();
  await settle();
  assert.ok(hook.current());
  return ctrl;
}
const role=site==='draftkings'?'CPT':'MVP',other=site==='draftkings'?'MVP':'CPT';
function hasRole(html,base,average=false){
  const {money,num,short}=PGDeskUI;
  assert.ok(html.includes('<span class="pgd-pill">'+money(7800)+'</span>'));
  assert.ok(html.includes('<strong>'+num(base*1.5,1)+'</strong><span>'+role+' points'));
  assert.ok(html.includes('<b>'+(average?'Approved CSV average':'Base points')+'</b> '+base+' × 1.5'));
  assert.ok(html.includes('<b>Base salary</b> $5,200 × 1.5 = $7,800'));
  assert.ok(!html.includes(other+' points'));
  assert.equal((html.match(/pgd-slot-math/g)||[]).length,1);
}
function ordinary(html){
  assert.ok(!html.includes('pgd-slot-math')&&!html.includes('MVP points')&&!html.includes('CPT points'));
}
"""


def execute(site, scenario):
    ui = SETUP.replace("require(root+'dfs-set.js');", "require(root+'desk-ui.js');require(root+'dfs-set.js');")
    js = ui + f"(async()=>{{\nconst site='{site}';\n" + SINGLE + scenario
    proc = subprocess.run([NODE, "-e", js + "\n})().catch(e=>{console.error(e);process.exitCode=1;});"],
                          cwd=ROOT, text=True, capture_output=True, timeout=15, encoding='utf-8')
    assert proc.returncode == 0, proc.stderr


@pytest.mark.parametrize("site", ["draftkings", "fanduel"])
def test_assigned_multiplier_in_breakdown_only_for_current_lineup_and_current_identity(site):
    execute(site, r"""
const ctrl=await single();
const [initial,second]=hook.items()[0].ids;
assert.equal(initial,first);
const firstPoints=hook.player(first).points;
ctrl.act('instant',first);
hasRole(card(ctrl),firstPoints);
assert.equal(hook.player(first).points,firstPoints);
ctrl.act('slot',second);
const flex=card(ctrl);
ordinary(flex);
assert.ok(flex.includes('<span class="pgd-pill">$5,200</span>'));
assert.ok(flex.includes('<strong>'+PGDeskUI.num(hook.player(second).points,1)+'</strong><span>Fantasy points'));
ctrl.act('captain',second);
ordinary(card(ctrl)); // tentative pin, before solving
ctrl.act('solve');
assert.equal(hook.items()[0].ids[0],second);
ctrl.act('slot',first);
ordinary(card(ctrl));
ctrl.act('instant',second);
hasRole(card(ctrl),hook.player(second).points);
S.loading=true;ordinary(card(ctrl));S.loading=false;
const p=hook.player(second),pid=p.pid;
p.pid='nba:player:espn:9999';ordinary(card(ctrl));p.pid=pid;
hasRole(card(ctrl),p.points);
clock+=60000;
ordinary(card(ctrl)); // before the automatic repaint/renewal
""")


@pytest.mark.parametrize("site", ["draftkings", "fanduel"])
@pytest.mark.parametrize("basis", ["partial", "average"])
def test_member_approved_average_replaces_entire_multiplier_basis(site,basis):
    execute(site, "const kind='"+basis+"';\n" + r"""
const ctrl=await single(group.filter(r=>r.player.name!==singlePlayers[0].name||
  (kind==='partial'&&['points','rebounds'].includes(r.market.stat))));
const p=hook.player(first);
assert.equal(p.basis,kind);
assert.ok(!hook.items()[0].ids.includes(first));
ctrl.act('slot',first);ordinary(card(ctrl));
ctrl.act('approve',first);ordinary(card(ctrl));
ctrl.act('solve');
assert.equal(hook.items()[0].ids[0],first);
ctrl.act('slot',first);
const html=card(ctrl);
hasRole(html,60.25,true);
assert.ok(!html.includes('<b>Base points</b>'));
assert.ok(html.includes('Lineup uses 60.25 CSV points'));
if(kind==='partial')assert.ok(html.includes('instead of the '+PGDeskUI.num(p.points,2)+' subtotal'));
ctrl.act('approve',first);
ordinary(card(ctrl));
""")


def test_withdrawal_and_classic_never_display_the_previous_assignment():
    execute("draftkings",r"""
const ctrl=await single();
ctrl.act('slot',first);
hasRole(card(ctrl),hook.player(first).points);
GraderBoard.deskGames=async()=>({available:false});
ctrl.reconcile(true);await settle();
assert.ok(!hook.current());
ordinary(card(ctrl));
ctrl.release(true);
S.cfg.slates=false;
const classic=await open();
legal();
classic.act('slot',first);
ordinary(card(classic));
""")


def test_changing_the_selected_lineup_uses_its_own_multiplier_and_exact_base():
    execute("draftkings",r"""
for(let i=0;i<5;i++){
  const id='extra-'+i,name='Reserve '+String.fromCharCode(65+i);
  singlePlayers.push({...singlePlayers[i],name,id,captain_id:'alt-'+id});
  group.push(...group.filter(r=>r.player.name===singlePlayers[i].name).map(r=>({
    ...r,player:{...r.player,id:'nba:player:espn:'+(900+i),name},
    offer:{...r.offer,offer_id:id+'-'+r.market.stat},
    scout:{projection:r.market.stat==='points'?10-i:r.scout.projection}
  })));
}
group[0].scout.projection=32.4321;
const ctrl=await single();
ctrl.field('set-count','2');ctrl.field('set-exposure','50');
ctrl.act('solve');
assert.equal(hook.items().length,2);
const [a,b]=hook.items().map(row=>row.ids[0]);
assert.equal(a,first);
assert.notEqual(a,b);
ctrl.act('instant',a);
assert.notEqual(hook.player(a).points.toFixed(4).slice(-1),'0');
hasRole(card(ctrl),hook.player(a).points);
ctrl.field('set-view','1');
ordinary(card(ctrl));
ctrl.act('instant',b);
hasRole(card(ctrl),hook.player(b).points);
ctrl.field('set-view','0');
ordinary(card(ctrl));
""")
