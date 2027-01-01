"""A failed replacement upload cannot revive superseded published salaries."""
import pytest

from tests.test_desk_dfs_outage_0101 import NODE, PIN, check

pytestmark = pytest.mark.skipif(not NODE, reason="Node is required")


@pytest.mark.parametrize("reply,valid", [
    ("{available:false}", False),
    ("{...current(),revision:'b'.repeat(32)}", False),
    ("{...current(),until:clock+1000}", False),
    ("{pending:true,retryAfter:3}", True),
    ("current()", True),
])
def test_renewal_during_failed_replacement_upload(reply, valid):
    check(PIN + r"""
let settle, fail;
clock+=10000;
answers.push(new Promise(resolve=>settle=resolve));
await update();
dfs.act('import');
PGDfsCSV.read=()=>new Promise((_,reject)=>fail=reject);
const uploading=dfs.field('file','',{files:[{name:'replacement.csv',size:500}]});
const receipt=""" + reply + r""";
clock+=1600;
settle(receipt);
await flush();
assert(!hook.current(),'No exports while a replacement is pending');
fail(new Error('Unreadable CSV'));
await uploading;
await flush();
let copied='';
Object.defineProperty(globalThis,'navigator',{configurable:true,
  value:{clipboard:{writeText:async text=>{copied=text;}}}});
dfs.act('copy');
const valid=""" + ("true" if valid else "false") + r""";
assert.equal(Boolean(copied),valid,'Copy must respect the pending renewal result');
assert.equal(hook.current(),valid);
assert.equal(hook.allowed(),valid);
assert.equal(hook.items().length,valid?1:0);
if(!valid)assert(!hook.player(first));
""")


def test_slates_disabled_during_replacement_clears_export():
    check(PIN + r"""
let fail;
clock+=10000;
dfs.act('import');
PGDfsCSV.read=()=>new Promise((_,reject)=>fail=reject);
const uploading=dfs.field('file','',{files:[{name:'replacement.csv',size:500}]});
S.cfg.slates=false;
install();
dfs.reconcile(true);
await flush();
fail(new Error('Unreadable CSV'));
await uploading;
assert(!hook.current(),'A disabled publication must not remain exportable');
assert(!hook.allowed());
assert.equal(hook.items().length,0);
assert(!hook.player(first));
""")


def test_shorter_unexpired_renewal_during_replacement_caps_exports():
    check(PIN + r"""
let settle, fail;
clock+=10000;
answers.push(new Promise(resolve=>settle=resolve));
await update();
dfs.act('import');
PGDfsCSV.read=()=>new Promise((_,reject)=>fail=reject);
const uploading=dfs.field('file','',{files:[{name:'replacement.csv',size:500}]});
settle({...current(),until:clock+3000});
await flush();
fail(new Error('Unreadable CSV'));
await uploading;
clock+=2999;
assert(hook.current(),'The same lineup is valid until the new deadline');
clock++;
assert(!hook.current(),'The shortened renewal must cap exports immediately at expiry');
""")


def test_failed_replacement_resumes_the_due_renewal():
    check(PIN + r"""
let fail;
dfs.act('import');
PGDfsCSV.read=()=>new Promise((_,reject)=>fail=reject);
const uploading=dfs.field('file','',{files:[{name:'replacement.csv',size:500}]});
const before=calls.length;
clock+=45001;
answers.push({available:false});
dfs.expire(clock);
await flush();
assert.equal(calls.length,before);
fail(new Error('Unreadable CSV'));
await uploading;
await flush();
assert.equal(calls.length,before+1);
assert(!hook.current());
assert.equal(hook.items().length,0);
""")
