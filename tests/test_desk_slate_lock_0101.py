"""An authenticated salary receipt can cross its new lock during transport."""
import pytest

from tests.test_desk_dfs_outage_0101 import NODE, PIN, check

pytestmark = pytest.mark.skipif(not NODE, reason="Node is required")


HELD = PIN + r"""
let settle;
clock+=10000;
answers.push(new Promise(resolve=>settle=resolve));
await update();
const earliest=clock+1000;
const changed={...current(),until:earliest,revision:'b'.repeat(32),
  slate:{...slate,start:iso(earliest),games:games.map((g,i)=>i?g:{...g,start:iso(earliest)})}};
const original=sent.length;
assert(hook.allowed());
clock+=1600;
"""


def test_authenticated_renewal_crossing_earlier_slate_lock_ends_old_lineup():
    check(HELD + r"""
settle(changed);await flush();
assert(!hook.current(),'The former salary list survived the confirmed new lock.');
assert(!hook.allowed());
assert.equal(hook.items().length,0);
assert(!hook.player(first));
dfs.act('solve');
assert.equal(sent.length,original);
""")


def test_authenticated_renewal_crossing_earlier_file_deadline_ends_old_lineup():
    check(HELD + r"""
settle({...changed,slate,revision:'a'.repeat(32)});await flush();
assert(!hook.current());
assert(!hook.allowed());
assert.equal(hook.items().length,0);
clock=dfs.expiry();
answers.push(current());
await update();
assert(hook.current());
assert.deepEqual(sent.at(-1).lock,[first]);
assert(!sent.at(-1).players.some(p=>p.id===extra.id));
""")


@pytest.mark.parametrize('invalid', [
    "{...changed,revision:''}",
    "{...changed,slate:{...changed.slate,site:'draftkings'}}",
    "{...changed,slate:{...changed.slate,sport:'nfl'}}",
    "{...changed,now:changed.now-15000}",
    "{...changed,now:changed.until}",
    "{...changed,now:changed.until+1}",
    "{...changed,now:changed.now+0.5}",
    "{...changed,until:changed.until+1}",
    "{...changed,players:[]}",
])
def test_unproven_or_unrelated_receipt_does_not_revoke_current_lineup(invalid):
    check(HELD + """
settle(""" + invalid + """);await flush();
assert(hook.current());
assert(hook.allowed());
assert.deepEqual(sent.at(-1).lock,[first]);
""")
