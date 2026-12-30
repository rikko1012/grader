"""The deployed phone queue, with a held line, tab changes and a controlled clock."""
import pytest

from tests.test_team_retry_1226 import ENGINE, NODE, PLAYER, QUEUE, RESEARCH, cut, run

pytestmark = pytest.mark.skipif(NODE is None, reason="node is needed")


def test_held_lines_do_not_trigger_extra_price_reads_until_a_card_is_open(tmp_path):
    run(ENGINE + """
const nativeFetch=async()=>({ok:false}), cardsOn=()=>true, hmUrlOf=()=>null;
const fromHeld=url=>url.includes('id=held')?Promise.resolve({ok:false}):null;
""" + cut(PLAYER, "  if (typeof nativeFetch === 'function') {", "  /* ---------------------------------------------------------------- HLTV per-map") + """
(async()=>{
  opened='';reply=s=>Promise.resolve(answer(s));
  const line=(sp,id='held')=>window.fetch('/api/upgrade/line?sport='+sp+'&book=b&id='+id);
  for(const sport of ['nhl','cfb','cbb','nba'])await line(sport);
  await flush();assert.deepEqual(calls,[]);
  opened='nhl';await line('nhl');await line('nhl');await flush();
  assert.deepEqual(calls.map(x=>x[0]),['nhl']);
  await line('cfb','fresh');await flush();
  assert.deepEqual(calls.map(x=>x[0]),['nhl','cfb']);
})();
""", tmp_path)


PHONE = ENGINE + QUEUE + """
const CARD_ODDS_MS=240000,CARD_INDEX_MS=1800000,cardSports=new Set(),R={};
const trend=()=>({}),archiveFor=()=>null,M={win:()=>null},team=()=>null,placeOf=()=>null;
""" + cut(RESEARCH, "   function card(r)", "   function formView()") + """
opened='';
const path=oddsPath('nba');
// A different league's read is already running. The phone row requests its
// index and the league's odds, which have to wait for that one read.
cache.set('research-index?sport=nba',{retry:now+100000});
let release;
reply=s=>s==='cs2'?new Promise(resolve=>release=resolve):Promise.resolve(answer(s));
"""


def test_switched_board_drops_its_queued_odds_without_starting_an_error_cooldown(tmp_path):
    run(PHONE + """
(async()=>{
  toLoad('cs2'); card(row);assert.ok(pending.has(path));
  H.sport='nfl';release(answer('cs2'));await flush();
  assert.deepEqual(calls.map(x=>x[0]),['cs2']);
  assert.equal(pending.size,0);assert.equal(cache.has(path),false);
  H.sport='nba';card(row);await flush();
  assert.deepEqual(calls.map(x=>x[0]),['cs2','nba']);assert.ok(teamOdds(row));
})();
""", tmp_path)


def test_open_card_keeps_its_join_even_if_the_board_has_switched(tmp_path):
    run(PHONE + """
(async()=>{
  toLoad('cs2');card(row);H.sport='nfl';opened='nba';
  release(answer('cs2'));await flush();
  assert.deepEqual(calls.map(x=>x[0]),['cs2','nba']);
  assert.ok(teamOdds(row));assert.equal(cache.get(path).data.sport,'nba');
  assert.equal(pending.size,0);
})();
""", tmp_path)


def test_first_queue_also_drops_a_switched_mobile_row(tmp_path):
    run(PHONE + """
(async()=>{
  jobs=2;card(row);assert.equal(queue.length,1);
  H.sport='nfl';jobs=0;pump();await flush();
  assert.deepEqual(calls,[]);assert.equal(pending.size,0);assert.equal(cache.has(path),false);
})();
""", tmp_path)


def test_ready_card_without_a_loading_frame_takes_one_read_only_when_open(tmp_path):
    run(ENGINE + """
const last={id:null}, id='nhl|app|4', r={sport:'nhl'};
function paint(){
""" + cut(PLAYER, "    /* An already prepared card opens", "    try { V.setSport(r.sport)") + """
  last.id=id;
}
(async()=>{
  opened='';reply=s=>Promise.resolve(answer(s));paint();await flush();assert.equal(calls.length,0);
  opened='nhl';paint();paint();await flush();paint();await flush();
  assert.deepEqual(calls.map(x=>x[0]),['nhl']);
  assert.ok(teamOdds({...row,sport:'nhl'}));await step(8000);
  assert.equal(teamOdds({...row,sport:'nhl'}),null);
})();
""", tmp_path)
