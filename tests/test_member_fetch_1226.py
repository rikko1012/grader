"""An All-sports batch cannot overwrite a later price check on one tab."""
import pytest

from tests.test_page_restart_1223 import HUB, NODE, cut, run


@pytest.mark.skipif(NODE is None, reason="node is needed")
def test_newer_book_read_survives_old_batch_and_forced_followup(tmp_path):
    run("""
const H={section:'board',sport:'all',mx:{},mxAt:{}},MX=true,FAST=true;
const isOpen=()=>true,document={hidden:false},C={serverNow:Date.now};
const R={boards:{nba:{at:4,recs:new Map()},nfl:{at:8,recs:new Map()}}},boardRequests=new Map(),calls=[];
const visibleSports=()=>Object.keys(R.boards),cardOpen=()=>false,paintBoardSoon=()=>{};
const flush=()=>new Promise(resolve=>setImmediate(resolve));
function api(path){
  return new Promise(resolve=>calls.push({sport:path.split('=')[1],resolve:d=>resolve({...d,rows:{},props:{},sport:path.split('=')[1],as_of:new Date().toISOString()})}));
}
""" + cut(HUB, '  function readQueue(', '  const slateHints=') +
        cut(HUB, '  const mxEditions=', '  function currentBest(') +
        cut(HUB, '  const edgeVisible =', '  /* ---- Dota model estimates') + """
(async()=>{
  const all=loadMarketEdge(['nba','nfl']);
  await flush();
  assert.equal(calls.length,2);
  H.sport='nba';
  calls[0].resolve({revision:'original'});
  await flush();
  assert.equal(H.mx.nba.revision,'original');
  edgeIfStale(['nba']);
  await flush();
  assert.equal(calls.length,2);
  R.boards.nba.at++;
  edgeIfStale(['nba']);
  await flush();
  assert.equal(calls.length,3);
  edgeIfStale(['nba'],true);
  edgeIfStale(['nba'],true);
  await flush();
  assert.equal(calls.length,3);
  calls[2].resolve({revision:'changed'});
  await flush();
  assert.equal(calls.length,4);
  calls[3].resolve({revision:'refreshed'});
  await flush();
  calls[1].resolve({revision:'other sport'});
  await all;
  assert.equal(H.mx.nba.revision,'refreshed');
  assert.equal(H.mx.nfl.revision,'other sport');
  H.mxAt.nba-=61000;
  edgeIfStale(['nba']);
  await flush();
  assert.equal(calls.length,5);
  calls[4].resolve({revision:'after cache expiry'});
})();
""", tmp_path)
