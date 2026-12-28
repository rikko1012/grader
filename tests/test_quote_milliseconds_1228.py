"""Public quotes carry milliseconds, HTTP Date only whole seconds. Never show one early."""
import pytest
from tests.test_page_restart_1223 import cut, run, NODE, HUB


@pytest.mark.skipif(not NODE, reason="node is needed")
def test_subsecond_batch_reappears_once_on_its_real_clock_without_a_network_retry(tmp_path):
    js=cut(HUB,"  let nextPriceExpiry=","  function redrawExpired(")
    run(r"""
let now=Date.parse('2026-12-28T00:35:00Z');
const doc={isConnected:true},$=()=>doc, document={hidden:false}, C={serverNow:()=>now};
const jobs=new Map();let next=0, paints=0;
const setTimeout=(fn,ms)=>{jobs.set(++next,{fn,ms});return next;};
const clearTimeout=i=>jobs.delete(i);
const iso=step=>new Date(now+step).toISOString();
const make=(ms,end=40000)=>({inventory_only:true,inventory_until:(now+end)/1000,
   offer:{seen_at:iso(ms),platform:'underdog'},event:{start_utc:iso(50000)}});
const rows=Array.from({length:2920},()=>make(480));
const current=()=>rows.filter(r=>!expiredOffer(r));
function redrawExpired(){paints++;current();}
function advance(){
  const [key,job]=Array.from(jobs.entries())[0];jobs.delete(key);
  now+=job.ms;job.fn();
}
""" + js + r"""
assert.equal(expiredOffer(make(2000)),true);
assert.equal(expiredOffer(make(100,20)),true);
assert.equal(expiredOffer(make(0,-1)),true);
assert.equal(jobs.size,0);
assert.equal(current().length,0);
assert.equal(jobs.size,1);
assert.equal(Array.from(jobs.values())[0].ms,482);
advance();
assert.equal(current().length,2920);
assert.equal(paints,1);
assert.equal(jobs.size,1);
advance();
assert.equal(current().length,0);
assert.equal(jobs.size,0);
""",tmp_path)
