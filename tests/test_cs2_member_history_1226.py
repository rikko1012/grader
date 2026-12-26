"""Board, tools and hit sorting must read the same HLTV series, including after a move."""
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[1] / "web"


def part(path, start, end):
    text = (WEB / path).read_text(encoding="utf8")
    i = text.index(start)
    return text[i:text.index(end, i)]


@pytest.mark.skipif(not shutil.which("node"), reason="JavaScript runtime")
def test_board_and_tools_do_not_substitute_lan_or_previous_line_history():
    js = """
    const assert = require('node:assert/strict');
    const num = Number.isFinite, document = {documentElement:{dataset:{hltvOnly:'cs2'}}};
    const offerKey = (b,id) => b+'|'+id, R = {hits:{}};
    """ + part('upgrade.js', 'function sameHits(', '/* the shared pass') + part(
        'upgrade.js', 'const hltvL10 =', '/* ---- offer helpers') + """
    const C = {tallies, hltvL10};
    const keyOf = r => r.offer.offer_id, typeOf = r => r.market.line_type;
    const LETTER = /^[ABC]/, Side = x => x, B = () => ({...C, look:() => ({}), refuse:() => ''});
    """ + part('upgrade-hub.js', 'const parOf =', '/* the server sends ev') + part(
        'v3/cs2-tools.js', 'function ofRecord(r)', 'const home =') + """
    const r = {sport:'cs2', player:{name:'r3salt'}, event:{},
      offer:{platform:'underdog',offer_id:'a',line:15.5},
      market:{stat:'hs',line_type:'standard'}, scout:{side:'over'},
      history:{l10:{n:10, over:2, under:8}},
      parity:{be:.53,hit:{hits:2,n:10,key:-.33,below:true}}};
    for (const saved of [undefined, {line:14.5,l10:{n:10,over:5,under:5}}]) {
      R.hits['underdog|a'] = saved;
      assert.equal(pastEdge(r), null);
      assert.doesNotMatch(ofRecord(r).l10, /[0-9]/);
    }
    R.hits['underdog|a']={line:15.5,l10:{n:10,over:4,under:6}};
    assert.equal(ofRecord(r).l10,'4 of 10');
    assert.deepEqual(pastEdge(r),{hits:4,n:10,key:.4-.53,below:true});
    r.scout.side = 'under';
    assert.equal(ofRecord(r).l10,'6 of 10');
    assert.equal(pastEdge(r).below,false);
    assert.equal(pastEdge({...r,parity:null}),undefined);
    for(const other of [{...r, sport:'nba'}, {...r,extra:true}]) {
      assert.deepEqual(pastEdge(other),r.parity.hit);
      assert.equal(ofRecord(other).l10,'8 of 10');
    }
    """
    subprocess.run(["node", "-"], input=js, text=True, encoding="utf8", check=True)


@pytest.mark.skipif(not shutil.which("node"), reason="JavaScript runtime")
def test_first_page_and_autobuild_follow_service_locks_in_both_clock_directions():
    js = """
    const assert = require('node:assert/strict');
    let service = Date.parse('2026-12-26T06:00Z');
    const serverNow = () => service;
    """ + part('upgrade.js', 'const locks = new WeakMap()', 'const startWord =') + """
    const event={start_utc:'2026-12-26T08:00Z',lock_utc:'2026-12-26T07:45Z'};
    Date.now = () => service + 48*3600000;
    assert.equal(started({event}), false);
    service = Date.parse(event.lock_utc);
    Date.now = () => service - 48*3600000;
    assert.equal(started({event}), true);
    event.lock_utc = '2026-12-26T07:55Z';
    assert.equal(started({event}), false);
    event.status = 'started';
    assert.equal(started({event}), true);
    """
    subprocess.run(["node", "-"], input=js, text=True, encoding="utf8", check=True)
