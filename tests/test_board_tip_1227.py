"""Check the actual hub and service clocks together, without network, polls, or a real timer."""
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="Node required")


def part(name, first, last):
    source = (ROOT / "web" / name).read_text(encoding="utf-8")
    a = source.index(first)
    return source[a:source.index(last, a)]


def run(js):
    source = r"""
const assert = require('node:assert/strict');
const tip=Date.parse("2026-12-27T03:30:00Z"), iso=t=>new Date(tip+t).toISOString();
let now=tip-10000, reads=0, paints=0, listener=null, warnings=0, showing, serial=0;
const tasks=new Map(), root={isConnected:true}, $=()=>root, MX=false;
const serverNow=()=>now;
const document={hidden:false,querySelector:()=>null,addEventListener(name,fn){
  assert.equal(name,'visibilitychange');assert(!listener);listener=fn;
}};
function setTimeout(fn,ms){assert(ms>0&&ms<=2147483647);tasks.set(++serial,{fn,ms});return serial;}
function clearTimeout(id){tasks.delete(id);}
function wake(){assert.equal(tasks.size,1);const [id,t]=[...tasks][0];tasks.delete(id);t.fn();}
const game=(start,lock)=>({event:{start_utc:iso(start),lock_utc:iso(lock),status:'scheduled'},offer:{platform:'prizepicks'}});
const rows=Array.from({length:1357},(_,i)=>i%2?game(0,25000):game(25000,0));
rows.push(game(40000,30000));
const H={detail:rows[0],extraRecs:[],section:'board'};
const rec=x=>x, cardOpen=()=>!!H.detail, closeCard=()=>{H.detail=null;};
function paintBoard(){paints++;showing=openLines(rows);}
function expireRows(){}
function paintDetail(){}
function loadBookLines(){reads++;}
""" + part("upgrade.js", "  const locks = new WeakMap();", "  const startWord") + """
const C={started,serverNow,say:()=>warnings++};
""" + part("upgrade-hub.js", "  let LIVE=null;", "  const liveOf=") + part(
        "upgrade-hub.js", "  let nextPriceExpiry=", "  const unavailableReason ="
    ) + """
const unavailableReason=expiredOffer;
""" + js
    subprocess.run([NODE, "-"], input=source, check=True, text=True, encoding="utf8", timeout=10)


def test_same_fixture_and_earlier_lock_share_one_wakeup_across_filters_and_card():
    run(r"""
const parse=Date.parse;let calls=0;
Date.parse=x=>{calls++;return parse(x);};
paintBoard();
assert.equal(showing.length,1358);assert.equal(tasks.size,1);assert(calls<=4);
paintBoard();assert.equal(serial,1);
now=tip-1;wake();assert.equal(paints,2);assert(cardOpen());assert.equal(tasks.size,1);
now=tip;wake();
assert.equal(showing.length,1);assert.equal(showing[0],rows.at(-1));
assert(!cardOpen());assert.equal(warnings,1);
assert.equal(tasks.size,1);now+=30000;wake();assert(!showing.length);
assert(!reads);assert.equal(tasks.size,0);
""")


def test_price_deadline_still_wakes_first_and_hidden_resume_rechecks_the_current_clock():
    run(r"""
paintBoard();noteDeadline(tip-3000);assert.equal(tasks.size,1);
now=tip-3000;wake();assert.equal(showing.length,1358);assert(cardOpen());
document.hidden=true;listener();assert.equal(tasks.size,0);
now=tip+6000;document.hidden=false;listener();
assert.equal(showing.length,1);assert(!cardOpen());assert.equal(tasks.size,1);
assert(!reads);
""")


def test_long_game_timers_are_bounded_and_disconnect_clears_the_existing_timer():
    run(r"""
rows.splice(0,rows.length,game(8640000000,8640000000));H.detail=null;
paintBoard();assert.equal(tasks.size,1);assert([...tasks.values()][0].ms<=2147483647);
now+=2147483647;wake();assert.equal(paints,1);assert.equal(tasks.size,1);
root.isConnected=false;listener();assert.equal(tasks.size,0);
assert(!reads);
""")

def test_active_dabble_feed_keeps_its_original_deadline_when_a_different_game_locks():
    run(r"""
H.bookFeeds={dabble:{nfl:{expires_at:iso(12000)}}};
H.bookFresh=new Set(['dabble|nfl']);
paintBoard();now=tip;wake();
assert.equal(showing.length,1);assert(!reads);
assert.equal(tasks.size,1);assert.equal([...tasks.values()][0].ms,12002);
now+=12000;wake();assert.equal(reads,1);assert(!H.bookFresh.size);
now+=18000;wake();assert.equal(reads,1);assert(!showing.length);
""")


def test_paint_crossing_kickoff_is_rechecked_in_the_next_turn():
    run(r"""
// The clock can cross while we filter a large board.
now=tip-1;let crossed=false;
const first=rows[0];const original=C.started;
C.started=r=>{const block=original(r); if(!crossed){now=tip;crossed=true;}return block;};
paintBoard();assert(showing.includes(first));
assert.equal(tasks.size,1);assert([...tasks.values()][0].ms<=100);
wake();assert.equal(showing.length,1);assert(!cardOpen());assert(!reads);
""")


def test_persisted_page_rechecks_the_existing_clock_without_an_extra_visibility_event():
    run(r"""
paintBoard();clearTimeout(expiryTimer);expiryTimer=0;
now=tip+1;resumeExpiries();
assert.equal(showing.length,1);assert(!cardOpen());assert.equal(tasks.size,1);
assert(!reads);
""")
