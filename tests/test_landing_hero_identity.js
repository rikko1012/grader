// Run with node. Exercise the shipped state functions with DOM paint stubbed.
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const src = fs.readFileSync('web/v3/landing-hero.js', 'utf8');
const lookup = src.match(/const inSlip =[^\n]+/)[0];
const toggle = src.slice(src.indexOf('  function toggle('), src.indexOf('  function act('));
const ctx = vm.createContext({assert});
vm.runInContext(`const S={app:'pp',slip:[]};const RM=true;const paint=()=>{};const $=()=>null;
${lookup}\n${toggle}
toggle('fl1'); assert.equal(inSlip('fl1'),true);
S.app='ud'; assert.equal(inSlip('fl1'),false);
toggle('fl1'); assert.equal(S.slip.length,2);
assert.equal(inSlip('fl1','pp'),true); assert.equal(inSlip('fl1','ud'),true);
// Removing a PP tray leg while browsing UD must preserve UD.
toggle('fl1','pp'); assert.equal(inSlip('fl1','pp'),false);
assert.equal(inSlip('fl1','ud'),true);
toggle('fl1','ud'); assert.equal(S.slip.length,0);
for(const id of ['a','b','c','d','e'])toggle(id);
assert.equal(S.slip.length,4);`,ctx);
assert.ok(src.includes('data-book="${l.app}"'));
assert.ok(src.includes('toggle(t.dataset.id, t.dataset.book)'));
console.log('Landing offer identity: cross-app selection, exact removal, capacity passed');
