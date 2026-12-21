"""changelog-bell-1220 review fixes: web/v3/bell.js run whole in node against DOM / hub stubs (no browser), the harness pattern of
tests/test_audit1215_webui.py. Covers the device-side rules a browser walk cannot reach in seconds:
  M1  a starred player with more than 40 lines: one new line is announced once, never the old lines again
  M2  What's new entries read once stay read however many alert ids the device marks afterwards
  M4  a tracked pick still open whose line moved under the same offer: one "line moved, recheck" item with Grader's number there
  m3  a settled pick on the side Grader did not grade shows Grader's side, never Grader's letter
  m4  the points / EV figure is the hub's own Edge value (GraderBell.edge), missing = left out"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BELL = ROOT / "web" / "v3" / "bell.js"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="node is not installed")

HARNESS = r"""
const fs = require('fs');
const store = {};
global.localStorage = {getItem: k => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = String(v); }};
function el() {
  return {attrs: {}, children: [], q: {}, style: {}, hidden: false, innerHTML: '', textContent: '', tabIndex: 0,
    classList: {toggle() {}, add() {}, remove() {}},
    setAttribute(k, v) { this.attrs[k] = String(v); }, getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; },
    hasAttribute(k) { return k in this.attrs; }, removeAttribute(k) { delete this.attrs[k]; },
    appendChild(c) { this.children.push(c); return c; }, insertBefore(c) { this.children.push(c); return c; },
    addEventListener() {}, focus() {}, remove() {}, closest() { return null; },
    getBoundingClientRect() { return {right: 900, bottom: 60}; },
    querySelector(sel) { if (/data-v3-bell/.test(sel)) return null; return this.q[sel] || (this.q[sel] = el()); },
    querySelectorAll() { return []; }};
}
const END = el(), BODY = el();
END.querySelector = function (sel) { return /data-v3-bell/.test(sel) ? (this.children[0] || null) : el(); };   // the bell button, once mounted
global.window = global;
global.document = {visibilityState: 'visible', body: BODY, documentElement: el(), addEventListener() {}, dispatchEvent() {},
  querySelector(sel) { return sel === '.sc-v3-bar .sc-appbar__end' ? END : sel === 'script[src="/upgrade/potd.js"]' ? el() : null; }, getElementById() { return null; }, createElement: el};
global.location = {search: '', origin: 'https://example.test', hash: ''};
global.addEventListener = () => {};
global.innerWidth = 1200;
global.MutationObserver = class { observe() {} disconnect() {} };
global.CustomEvent = class { constructor(t, o) { this.type = t; this.detail = o && o.detail; } };
global.setInterval = () => 0;
global.ScoutV3 = {page: 'cs2', esc: s => String(s), toast() {}, onHub() {}};
const DATA = {bell: {drops: [], whatsnew: {entries: []}}, potd: {sports: []}, mine: {member: 'one', receipts: []}};
let H = {member: 'one', read: path => Promise.resolve(JSON.parse(JSON.stringify(DATA[path]))), records: [], notices: [], alerts: [], watch: []};
global.GraderBell = () => ({records: H.records, notices: H.notices, alerts: H.alerts, watch: H.watch, matches: () => false,
  member: H.member, read: H.read,
  key: r => [r.sport, r.offer.platform, r.offer.offer_id].join('|'), playerKey: r => r.player.key, graded: () => true,
  unavailable: r => !!r.gone, edge: r => (r.edge === undefined ? null : r.edge), open() {}});
const row = (pk, id, line, extra) => Object.assign({sport: 'cs2', player: {key: pk, name: pk}, market: {stat: 'kills', stat_label: 'Kills'},
  offer: {platform: 'prizepicks', platform_label: 'PrizePicks', offer_id: String(id), line: line, revision: 'r' + line},
  scout: {side: 'over', grade: 'B', p_side: 0.6, p_over: 0.6}}, extra || {});
const tick = () => new Promise(r => setTimeout(r, 5));
async function settle() { for (let i = 0; i < 4; i++) await tick(); }
const S = () => JSON.parse(store['scout-bell-v1:' + H.member] || '{}');
const count = () => { const a = END.children[0] && END.children[0].attrs['aria-label'] || ''; const m = /(\d+) new/.exec(a); return m ? +m[1] : 0; };
const panel = () => BODY.children.find(c => c.attrs && c.attrs.role === 'dialog');
eval(fs.readFileSync(process.argv[1], 'utf8'));
"""


def _node(body):
    js = HARNESS + "\n(async () => {\n" + body + "\n})().catch(e => { console.error(e && e.stack || e); process.exit(1); });"
    out = subprocess.run([NODE, "-e", js, str(BELL)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_bell_reads_only_this_account_and_drops_late_or_unbound_receipts():
    got = _node(r"""
store['scout-bell-v1'] = JSON.stringify({items:[{id:'old', title:'Legacy view'}]});
const receipt = {id:'abc', player:'Private receipt', status:'hit', side:'over', line:12.5,
  timeline:[{kind:'settled',at:new Date().toISOString()}]};
let resolveOld;
const read = H.read;
H.read = path => path === 'mine' ? new Promise(r => {resolveOld = r;}) : read(path);
H.records = [row('player',11,12.5)];
H.notices = [{id:'cs2|prizepicks|11',view:'Account one view',at:Date.now()}];
scoutBell.open('alerts'); await settle();
const own = panel().q['.sc-bell__list'].innerHTML;
H.member = 'two'; H.notices = [];
H.read = path => path === 'mine' ? Promise.resolve({receipts:[receipt]}) : read(path);
scoutBell.refresh(); await settle();
resolveOld({member:'one',receipts:[receipt]}); await settle();
const other = panel().q['.sc-bell__list'].innerHTML;
console.log(JSON.stringify({own,other,items:S().items,first:JSON.parse(store['scout-bell-v1:one']).items.length}));
""")
    assert "Account one view" in got["own"] and "Legacy view" not in got["own"]
    assert "Account one view" not in got["other"] and "Private receipt" not in got["other"]
    assert got["items"] == [] and got["first"] == 1


def test_m1_starred_player_with_45_lines_gets_one_item_for_one_new_line():
    got = _node(r"""
H.watch = ['vargo'];
H.records = Array.from({length: 45}, (_, i) => row('vargo', 100 + i, 10.5 + i));
scoutBell.refresh(); await settle();                                   // first sight: a baseline
const base = S().items.length;
H.records = H.records.concat([row('vargo', 999, 60.5)]);
const per = [];
for (let i = 0; i < 4; i++) { scoutBell.refresh(); await settle(); per.push(S().items.filter(x => x.kind === 'follow').length); }
const keys = Object.keys(S().follow.vargo).length;
H.records = H.records.slice(10);                                        // 10 lines leave: kept as known (6 h), never re-announced
scoutBell.refresh(); await settle();
H.records = Array.from({length: 45}, (_, i) => row('vargo', 100 + i, 10.5 + i)).concat([row('vargo', 999, 60.5)]);
scoutBell.refresh(); await settle();
console.log(JSON.stringify({base, per, keys, after: S().items.filter(x => x.kind === 'follow').map(x => x.id)}));
""")
    assert got["base"] == 0
    assert got["per"] == [1, 1, 1, 1], got
    assert got["keys"] == 46
    assert got["after"] == ["follow:cs2|prizepicks|999"]


def test_m2_whats_new_stays_read_after_heavy_alert_traffic():
    got = _node(r"""
DATA.bell.whatsnew.entries = [{id: 'a', date: '2026-12-01', title: 'A', text: 'a'}, {id: 'b', date: '2026-12-05', title: 'B', text: 'b'},
                              {id: 'c', date: '2026-12-10', title: 'C', text: 'c'}];
scoutBell.refresh(); await settle();                                   // first read of the bell doc: a baseline
const first = count();
let n = 0;
for (let round = 0; round < 30; round++) {                              // 600 distinct alert ids marked read on this device
  H.records = Array.from({length: 20}, (_, i) => row('p' + (n + i), n + i, 20.5));
  H.notices = H.records.map(r => ({id: [r.sport, r.offer.platform, r.offer.offer_id].join('|'), view: 'Mine', at: Date.now()}));
  n += 20;
  scoutBell.refresh(); await settle();
  scoutBell.open('alerts'); await settle(); scoutBell.close();
}
// a fresh page on the same device: storage only
const s = S();
console.log(JSON.stringify({first, after: count(), news: s.news, seen: Object.keys(s.seen).length}));
""")
    assert got["first"] == 0
    assert got["after"] == 0, got
    assert sorted(got["news"]) == ["new:a", "new:b", "new:c"]
    assert got["seen"] >= 600


def test_m4_moved_line_on_an_open_pick_is_one_recheck_item_with_graders_number():
    got = _node(r"""
H.records = [row('vargo', 'ud1', 38.5, {edge: {v: 3.2, kind: 'pts', entry: 'PrizePicks 2-pick'}})];
DATA.mine.receipts = [{id: 'r1', status: 'pending', sport: 'cs2', platform: 'prizepicks', row_id: 'ud1', side: 'over', line: 38.5,
                       player: 'vargo', stat_label: 'Kills', platform_label: 'PrizePicks', timeline: []}];
scoutBell.refresh(); await settle();
const before = count();
H.records = [row('vargo', 'ud1', 40.5, {edge: {v: -1.4, kind: 'pts', entry: 'PrizePicks 2-pick'}})];
scoutBell.refresh(); await settle();
const after = count();
scoutBell.open('alerts'); await settle();
const html = panel().q['.sc-bell__list'].innerHTML;
console.log(JSON.stringify({before, after, html}));
""")
    assert got["before"] == 0 and got["after"] == 1, got
    html = got["html"]
    assert "line moved, recheck" in html and "vargo Over 38.5 Kills · line now 40.5" in html
    assert "60.0%" in html and "model estimate" in html and "\u22121.4 pts vs break-even" in html   # the board's own Edge value


def test_m3_settled_pick_on_the_other_side_names_graders_side_without_the_letter():
    got = _node(r"""
const at = new Date(Date.now() - 3600e3).toISOString();
const settled = (id, side, scout_side, on_side) => ({id, status: 'hit', sport: 'cs2', platform: 'underdog', side, line: 25.5, final: 27,
  player: 'brandr', stat_label: 'Kills', grade: 'B', scout_side, on_side, displayed_p: on_side ? 0.612 : null,
  timeline: [{kind: 'settled', at}]});
DATA.mine.receipts = [settled('own', 'over', 'over', true), settled('other', 'under', 'over', false)];
scoutBell.open('alerts'); await settle();
scoutBell.close(); scoutBell.open('alerts'); await settle();
const html = panel().q['.sc-bell__list'].innerHTML;
const parts = html.split('<article').slice(1);
console.log(JSON.stringify(parts));
""")
    own = next(p for p in got if "brandr Over 25.5" in p)
    other = next(p for p in got if "brandr Under 25.5" in p)
    assert ">B</b>" in own and "61.2%" in own
    assert ">B</b>" not in other and "Grader: Over" in other and "%" not in other.split("sc-bi__g")[1].split("</div>")[0]


def test_m4_edge_missing_is_left_out_and_ev_prints_as_ev():
    got = _node(r"""
H.watch = ['a', 'b'];
H.records = [];
scoutBell.refresh(); await settle();
H.records = [row('a', 1, 10.5, {edge: null}), row('b', 2, 11.5, {edge: {v: 4.25, kind: 'ev', entry: 'PrizePicks 2-pick'}})];
H.watch = ['a', 'b'];
scoutBell.refresh(); await settle();                                   // first sight of these players: baseline
H.records = H.records.concat([row('a', 3, 12.5, {edge: null}), row('b', 4, 13.5, {edge: {v: 4.25, kind: 'ev', entry: 'PrizePicks 2-pick'}})]);
scoutBell.refresh(); await settle();
scoutBell.open('alerts'); await settle();
console.log(JSON.stringify(panel().q['.sc-bell__list'].innerHTML.split('<article').slice(1)));
""")
    a = next(p for p in got if "a Over 12.5" in p)
    b = next(p for p in got if "b Over 13.5" in p)
    assert "break-even" not in a and "EV" not in a and "60.0%" in a
    assert "+4.3% EV" in b or "+4.2% EV" in b
