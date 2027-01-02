"""audit-1215 (webui cluster): member hub / EV / v3 board client fixes. Each test runs the page's own code (sliced from the
shipped file) in node against stubs, the same harness pattern as tests/test_audit1128_generate_client.py."""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from gradecore.tests.pickem_ref import reference_tables  # noqa: F401  (fixture: PrizePicks REFERENCE rates, as tests/test_pickem_ev.py)

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="node is not installed")


def _src(name):
    return (WEB / name).read_text(encoding="utf-8")


def _slice(src, start, end):
    i = src.index(start)
    return src[i:src.index(end, i)]


def _node(js, tz=None):
    env = dict(os.environ)
    if tz:
        env["TZ"] = tz
    out = subprocess.run([NODE, "-e", js], capture_output=True, text=True, encoding="utf-8", timeout=60, env=env)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


# ---------------------------------------------------------------------------------------------------- #2 card map dates
def test_2_card_last5_date_only_string_is_the_hltv_day_west_and_east_of_utc():
    """hltv._last5 sends match_overview.date as 'YYYY-MM-DD'. A date-only string is a day, not UTC midnight: a member in New York
    (or Tokyo) reads the HLTV day, as workspace.js / upgrade.js already do."""
    line = next(x for x in _src("upgrade-cards.js").splitlines() if "const shortDate = iso =>" in x)
    js = "const esc = s => String(s);\n" + line + "\nconsole.log(JSON.stringify([shortDate('2026-11-05'), shortDate('2026-01-01'), shortDate('bad')]));"
    for tz in ("America/New_York", "America/Los_Angeles", "Asia/Tokyo", "UTC"):
        got = _node(js, tz)
        assert re.fullmatch(r"\D*\b5\b\D*", got[0]) and "Nov" in got[0], (tz, got)
        assert re.fullmatch(r"\D*\b1\b\D*", got[1]) and "Jan" in got[1], (tz, got)
        assert got[2] == "bad", (tz, got)


# ---------------------------------------------------------------------------------------------------- #13 slip check clock
def test_13_slip_check_age_is_judged_on_the_server_clock_not_the_device_clock():
    """checked_at is the server's time; a device clock 2 min slow (or 6 min fast) must not reject every check as soon as it lands
    (Track and Copy stayed blocked). The page already keeps the server clock (SKEW / serverNow from the Date header)."""
    fn = _slice(_src("upgrade.js"), "  function freshCheck() {", "  function entries() {")
    js = r"""
let SKEW = 0; const serverNow = () => Date.now() + SKEW;
const T = {check: null, checkSig: 's'}; const sig = () => 's';
""" + fn + r"""
const out = [];
for (const skew of [120000, -360000, 0]) {            // server clock minus device clock: device 2 min slow, 6 min fast, right
  SKEW = skew;
  T.check = {checked_at: new Date(serverNow() - 5000).toISOString(), ttl_s: 300};   // checked 5 s ago on the server
  out.push(!!freshCheck());
  T.check = {checked_at: new Date(serverNow() - 301000).toISOString(), ttl_s: 300}; // past its 300 s on the server
  out.push(!!freshCheck());
}
console.log(JSON.stringify(out));
"""
    assert _node(js) == [True, False, True, False, True, False]


# ---------------------------------------------------------------------------------------------------- #39 board "N ago"
def test_39_board_read_ago_words_use_the_server_clock():
    """The hub's 'read N ago' words judge server timestamps; a device 10 min fast read a 1-minute-old line as '11m ago' while the
    server-clock checks beside it (unavailableReason) treated it as current."""
    line = next(x for x in _src("upgrade-hub.js").splitlines() if x.startswith("  const age = at =>"))
    js = r"""
let SKEW = 0; const C = {serverNow: () => Date.now() + SKEW};
""" + line + r"""
const out = [];
for (const skew of [-600000, 600000, 0]) {           // device 10 min fast, 10 min slow, right
  SKEW = skew;
  out.push(age(new Date(C.serverNow() - 60000).toISOString()), age(new Date(C.serverNow() - 3 * 3600000).toISOString()));
}
out.push(age('nope'));
console.log(JSON.stringify(out));
"""
    assert _node(js) == ["1m ago", "3h ago", "1m ago", "3h ago", "1m ago", "3h ago", "Time unavailable"]


# ---------------------------------------------------------------------------------------------------- #27 open repaints
def test_27_a_successful_open_repaints_the_slip_so_an_earlier_failure_text_goes():
    fn = _slice(_src("upgrade-hub.js"), "  async function openGeneratedSlip(id){", "  /* Generate a fresh batch")
    js = r"""
let paints = 0, painted = []; const paintBatch = () => { paints++; painted.push(H.batchMsg[0]); };
const slipAnswer = () => {};
const H = {batch: {slips: [{legs: []}]}, batchCheck: {}, batchMsg: {0: 'Not opened. A line changed. Your draft was kept.'}};
const C = {batchStatus: () => ({slips: [{state: 'current'}]}), openGenerated: async () => ({ok: true, legs: {}})};
""" + fn + r"""
openGeneratedSlip('0').then(() => console.log(JSON.stringify({paints, painted, check: H.batchCheck[0]})));
"""
    got = _node(js)
    assert got["check"] == {"ok": True, "legs": {}}
    assert got["paints"] == 1 and got["painted"] == [""], got


# ---------------------------------------------------------------------------------------------------- #28 early AWPer-HS choice
def test_28_an_awper_hs_choice_made_before_preferences_load_is_kept():
    """Like the Goblins / entry-type / sort controls: a change before /state answers is an early field, so loadPreferences keeps it
    (it had overwritten it with the saved value and saved that back)."""
    hub = _src("upgrade-hub.js")
    m = re.search(r"\$\('hub-generation-awphs'\)\.addEventListener\('change',(\(\)=>\{.*?\})\);\n", hub)
    assert m
    keep = next(x.strip() for x in hub.splitlines() if "if(!earlyFields.has('awpHs'))" in x)
    js = r"""
const earlyFields = new Set(); let preferencesReady = false, saves = 0;
const H = {awpHs: 'out'}, T = {}, C = {};
const cleanAwpHs = v => v === 'allow' ? 'allow' : 'out';
const $ = () => ({value: 'allow'});
const savePreferences = () => { saves++; };
const onChange = """ + m.group(1) + r""";
onChange();                                        // the member picks Allow before /state answers
const p = {awpHs: 'out'};                          // the saved value loadPreferences reads
""" + keep + r"""
console.log(JSON.stringify({h: H.awpHs, t: T.awpHs, saves}));
"""
    assert _node(js) == {"h": "allow", "t": "allow", "saves": 1}


# ---------------------------------------------------------------------------------------------------- #4 ready slip line
def test_4_ready_slip_never_takes_a_moved_line_under_the_same_offer_id():
    """A ready slip priced Over 18.5 must not become Over 19.5 in the tray / clipboard because the PP line moved under the same
    offer id; like the hub's genRec it refuses, so the 'line changed' message fires and a fresh slip is read."""
    hub = _src("upgrade-hub.js")
    fn = _slice(hub, "  const contractLife=", "  function expirePrices(){")
    fn += _slice(hub, "  const unavailableReason = r =>", "  function matches(r,")
    fn += _slice(hub, "  async function autoSlip(s){", "  async function addEvLeg(")
    js = r"""
const SC = %s;
const row = (id, line) => ({id, sport: 'nba', state: {kind: 'ok'}, offer: {platform: 'prizepicks', line,
  revision: SC.revision || 'v1', over: {offered: !SC.withdrawn}, under: {offered: true}}});
const recs = new Map([['prizepicks|a', row('a', SC.line_a)], ['prizepicks|b', row('b', 20.5)]]);
const R = {boards: {nba: {recs}}};
const C = {loadBoard: async () => {}, offerKey: (b, r) => b + '|' + r, started: () => false,
           makeLeg: (r, side) => ({row_id: r.id, side, line: r.offer.line})};
""" + fn + r"""
autoSlip({platform: 'prizepicks', entry_type: 'power', legs: [
  {sport: 'nba', book: 'prizepicks', row_id: 'a', side: 'over', line: 18.5, revision: 'v1'},
  {sport: 'nba', book: 'prizepicks', row_id: 'b', side: 'under', line: 20.5}]})
  .then(x => console.log(JSON.stringify({legs: x.legs})), e => console.log(JSON.stringify({error: e.message})));
"""
    moved = _node(js % json.dumps({"line_a": 19.5}))
    assert moved == {"error": "A line in this slip just changed. A new slip is built within a minute."}, moved
    same = _node(js % json.dumps({"line_a": 18.5}))
    assert [l["line"] for l in same["legs"]] == [18.5, 20.5], same
    # The wire contract now requires a numeric line. A stale revision or
    # withdrawn side cannot pass merely because the line number still matches.
    for changed in ({"line_a": "18.5"}, {"line_a": 18.5, "revision": "v2"}, {"line_a": 18.5, "withdrawn": True}):
        assert _node(js % json.dumps(changed)) == moved


# ---------------------------------------------------------------------------------------------------- #76 ready-slip read order
def test_76_an_older_ready_slips_answer_never_replaces_a_newer_one():
    """fetchAuto runs from the minute tick, paint() and autoAct's catch; two reads can overlap. The later-asked read wins, as the
    EV board's own fetchDoc does with S.seq."""
    ev = _src("upgrade-ev.js")
    a = next(x for x in ev.splitlines() if x.startswith("const A = {"))
    fn = _slice(ev, "async function fetchAuto() {", "const onScreen = ")
    js = a + r"""
const pending = [];
const C = {autoOn: true, api: () => new Promise((res, rej) => pending.push({res, rej}))};
let renders = 0; const render = () => { renders++; };
""" + fn + r"""
(async () => {
  const first = fetchAuto(), second = fetchAuto();   // two reads out at once
  pending[1].res({as_of: 'new'});                    // the newer one lands first
  await second;
  pending[0].res({as_of: 'old'});                    // the older one lands last
  await first;
  const afterOld = A.doc.as_of;
  const err = fetchAuto(), late = fetchAuto();
  pending[3].res({as_of: 'newest'}); await late;
  pending[2].rej(new Error('old read failed')); await err;   // an older read's failure does not flag the newer answer
  console.log(JSON.stringify({after_old: afterOld, doc: A.doc.as_of, error: A.error}));
})();
"""
    got = _node(js)
    assert got["after_old"] == "new" and got["doc"] == "newest" and got["error"] is False, got


def test_the_first_visit_waits_for_the_scan_it_started():
    """Live Jan 2, 2027: after a quiet spell the page got "busy" three times in seven seconds, said the slips could not be read and
    waited a minute. Busy = still being built: asked again in about ten seconds, with an end. Any other failure says so at once."""
    ev = _src("upgrade-ev.js")
    a = next(x for x in ev.splitlines() if x.startswith("const A = {"))
    fn = _slice(ev, "async function fetchAuto() {", "const onScreen = ")
    js = a + r"""
let next = [], waits = [], shown = true, timer = 0;
globalThis.setTimeout = (f, ms) => { waits.push({f, ms}); return ++timer; };
const cleared = []; globalThis.clearTimeout = id => cleared.push(id);
const C = {autoOn: true, api: async () => { const x = next.shift(); if (x.as_of) return x; throw x; }};
const render = () => {}, onScreen = () => shown;
const busy = {status: 503, doc: {error: 'busy'}}, broken = {status: 503, doc: {error: 'Prices are unavailable just now.'}};
""" + fn + r"""
(async () => {
  const out = {};
  next = [busy]; await fetchAuto();
  out.first = [A.error, waits.length, waits[0].ms >= 9000 && waits[0].ms <= 12000];
  shown = false; waits[0].f(); out.away = A.seq;                    // another page is open: nothing is asked
  shown = true; next = [{as_of: 'made'}]; waits[0].f(); await null; await null; await null;
  out.made = [A.doc.as_of, A.error, A.asks, waits.length];
  next = [busy]; await fetchAuto(); out.kept = [A.doc.as_of, waits.length];      // slips on the page: the minute read goes on as before
  A.doc = null; next = [broken]; await fetchAuto(); out.broken = [A.error, waits.length];
  let n = 0; do { next = [busy]; await fetchAuto(); n++; } while (!A.error && n < 50);
  out.end = [n, A.asks];
  console.log(JSON.stringify(out));
})();
"""
    got = _node(js)
    assert got == {"first": [False, 1, True], "away": 1, "made": ["made", False, 0, 1], "kept": ["made", 1],
                   "broken": [True, 1], "end": [13, 0]}, got


# ---------------------------------------------------------------------------------------------------- #3 EV page Grader chance
def _ev_fake(monkeypatch):
    """An NBA whole line (pb-2 excl_push record: the board prints scout.shown) and a half line (incl_push: the raw chance)."""
    import workspace_books as wb
    import workspace_ev as we
    from tests.book_rules_fixture import like_the_app
    from tests.test_pickem_ev import book, rec, snap
    like_the_app(monkeypatch)
    wb.reset()
    we._FAIR.clear(); we._LEGS.clear()
    whole = rec("w1", 24, p_over=0.52, p_under=0.42)
    whole["scout"].update(side="over", p_side=0.52, p_push=0.06, chance_basis="excl_push",
                          shown={"basis": "excl_push", "label": "Chance excluding pushes", "p_side": 0.5532, "p_over": 0.5532,
                                 "p_under": 0.4468, "p_push": 0.06})
    priced = rec("w2", 18, p_over=0.47, p_under=0.45)
    priced["scout"].update(side="over", p_side=0.47, p_push=0.08, chance_basis="excl_push",
                           shown={"basis": "excl_push", "label": "Chance excluding pushes", "p_side": 0.5109, "p_over": 0.5109,
                                  "p_under": 0.4891, "p_push": 0.08})
    half = rec("h1", 20.5, p_over=0.58, p_under=0.42)
    items = [(whole, []), (priced, [book("fanduel", 18, 1.80, 2.00, 60), book("betrivers", 18, 1.82, 1.98, 60)]), (half, [])]
    s = snap(items)
    monkeypatch.setattr(wb, "records", lambda srv, sport: ([r for r, _ in items], s) if sport == "nba" else (None, None))
    return we


def test_3_ev_rows_carry_the_chance_the_board_prints_and_keep_the_raw_one_for_math(monkeypatch, reference_tables):
    we = _ev_fake(monkeypatch)
    d = we.build(None, we.params({}, ["fanduel", "betrivers"]), {"nba": True})
    mo = {(r["key"].split("|")[2], r["side"]): r for r in d["model_only"]}
    w = mo[("pr-w1", "over")]
    assert w["p_model"] == 0.52 and w["p_shown"] == 0.5532                  # raw kept; the board's printed (excl push) chance beside it
    assert mo[("pr-w1", "under")]["p_shown"] == 0.4468
    h = mo[("pr-h1", "over")]
    assert h["p_shown"] == h["p_model"] == 0.58                               # an incl_push record prints its raw chance, as the board
    ranked = [r["p_shown"] for r in d["model_only"]]                          # the list is ranked by the chance it now prints
    assert ranked == sorted(ranked, reverse=True)
    m = next(r for r in d["rows"] if r["key"].endswith("pr-w2") and r["side"] == "over")
    assert m["p_model"] == 0.47 and m["p_shown"] == 0.5109


def test_3_ev_page_prints_the_shown_chance_in_both_grader_cells():
    ev = _src("upgrade-ev.js")
    helpers = "\n".join(x for x in ev.splitlines() if x.startswith(("const pct = ", "const evText = ", "const evClass = ", "const MODEL_EV_HIDDEN = ", "const shownP = ")))
    row = _slice(ev, "function rowHtml(r, sports) {", "\nfunction modelRowHtml")
    model = _slice(ev, "function modelRowHtml(r, sports) {", "\n}\n") + "\n}\n"
    js = helpers + r"""
const S = {open: new Set()}; const esc = s => String(s);
const play = () => '', legOdds = () => '', addBtn = () => '', sourcesHtml = () => '';
""" + row + "\n" + model + r"""
const base = {key: 'nba|prizepicks|w1', side: 'over', sport: 'nba', p_model: 0.52, p_shown: 0.5532};
const old = {key: 'nba|prizepicks|w1', side: 'over', sport: 'nba', p_model: 0.52};          // a doc from before p_shown
console.log(JSON.stringify([rowHtml(Object.assign({p_market: 0.55, ev: 0.01, books: 2}, base), 1), modelRowHtml(base, 1),
                            modelRowHtml(old, 1)]));
"""
    market, model_only, legacy = _node(js)
    assert "55.3%" in market and "52.0%" not in market
    assert "55.3%" in model_only and "52.0%" not in model_only
    assert "52.0%" in legacy


def test_3_ev_chance_filters_read_the_printed_chance():
    ev = _src("upgrade-ev.js")
    shown = next(x for x in ev.splitlines() if x.startswith("const shownP = "))
    fns = _slice(ev, "const fold = s =>", "\nfunction play(")
    js = shown + "\n" + fns + r"""
const S = {f: {sport: 'all', q: '', lo: '55', hi: '', quick: 'all'}};
const row = {basis: 'model only', sport: 'nba', p_model: 0.52, p_shown: 0.5532};
const a = keep(row); S.f.lo = ''; S.f.hi = '54'; const b = keep(row);
console.log(JSON.stringify([a, b]));
"""
    assert _node(js) == [True, False]          # a printed 55.3% passes 'at least 55%' and fails 'at most 54%'


# ---------------------------------------------------------------------------------------------------- #12 graded book-tab stake
def test_12_a_graded_sleeper_row_on_the_v3_board_reads_the_stake_its_card_prints():
    """Sleeper / Dabble rows come from the hub's book-board read (H.extraRecs), never the main board, so board.js had no record
    for them and painted no stake while the card printed 'Stake 1U'. The hub now publishes them; board.js indexes them apart so
    slips.js / Lines differ (V.boardRecs) read exactly what they did."""
    board = _src("v3/board.js")
    hub = _src("upgrade-hub.js")
    recs = _slice(board, "  var RECS = Object.create(null)", "  function paintStake(tr) {")
    listen = _slice(board, "  document.addEventListener('scout-board-committed'", "  document.dispatchEvent(new CustomEvent('scout-board-subscribed'));")
    pub = _slice(hub, "  let extraPub=null;", "  function paintBoard(")
    js = r"""
const listeners = {}, sent = [];
globalThis.window = globalThis;
window.scoutCardUI = {};
globalThis.CustomEvent = class { constructor(t, o) { this.type = t; this.detail = (o || {}).detail; } };
globalThis.document = {addEventListener: (t, f) => { (listeners[t] = listeners[t] || []).push(f); },
                       dispatchEvent: e => { sent.push(e.type); (listeners[e.type] || []).forEach(f => f(e)); }};
const V = {}; const soon = () => {};
""" + recs + "\n" + listen + r"""
const key = r => [r.sport, r.offer.platform, r.offer.offer_id].join('|');
const H = {extraRecs: []};
""" + pub + r"""
const row = (id, graded, units) => ({sport: 'nba', offer: {platform: 'sleeper', offer_id: id, revision: 'r1'},
  scout: {side: 'over', grade: 'B', units}, ...(graded ? {extra: {graded: 'dfs-1'}} : {extra: {}})});
const tr = id => ({getAttribute: a => a === 'data-record' ? 'nba|sleeper|' + id : a === 'data-offer-rev' ? 'r1' : null, querySelector: () => null});
const main = new Map([['nba|prizepicks|p1', {sport: 'nba', offer: {platform: 'prizepicks', offer_id: 'p1', revision: 'r1'}, scout: {side: 'over', grade: 'A', units: 2}}]]);
document.dispatchEvent(new CustomEvent('scout-board-committed', {detail: {sport: 'nba', records: main}}));
const out = {before: stakeOf(V.rowRecord(tr('s1')), null)};
publishExtra(); H.extraRecs = []; publishExtra();                // first paint / a fresh empty list: nothing to publish, no event
out.emptyEvents = sent.filter(t => t === 'scout-board-committed').length;
H.extraRecs = [row('s1', true, 1), row('s2', false, 1)];
publishExtra(); publishExtra();                                  // once per new list
out.labelPublished = window.scoutCardUI.stakeLabel === V.stakeLabel && typeof V.stakeLabel === 'function';
out.graded = stakeOf(V.rowRecord(tr('s1')), null);
out.ungraded = stakeOf(V.rowRecord(tr('s2')), null);
out.slipKeys = Object.keys(V.boardRecs());                       // slips / Lines differ: the main board only, as before
out.events = sent.filter(t => t === 'scout-board-committed').length;
H.extraRecs = [];                                                // the tab is left: its rows go
publishExtra();
out.after = V.rowRecord(tr('s1'));
console.log(JSON.stringify(out));
"""
    got = _node(js)
    assert got["before"] is None
    assert got["labelPublished"] is True
    assert got["graded"] == "1" and got["ungraded"] is None, got
    assert got["slipKeys"] == ["nba|prizepicks|p1"], got
    assert got["events"] == 2 and got["after"] is None, got
    assert got["emptyEvents"] == 1, got                          # only the main board's: an empty book tab sends nothing (CI 1215)


# ---------------------------------------------------------------------------------------------------- #40 My picks older pages
def test_40_my_picks_reads_older_pages_and_keeps_them_while_the_picks_do_not_move():
    up = _src("upgrade.js")
    fns = _slice(up, "  let mineRead =", "\n  /* audit 2026-11-05 S5/A9")
    js = r"""
const R = {me: {member: 'member-a'}};
const T = {mineState: 'idle', mine: null}; const said = []; const say = m => said.push(m); const paintTray = () => {};
const rcp = (id, slip, sport) => ({id, slip_id: slip, sport, status: 'hit'});
const PAGES = {
  '': {rev: 7, receipts: [rcp('r1', 's1', 'nba'), rcp('r2', 's1', 'nba')], slips: [{slip_id: 's1'}], next_before: 't2'},
  't2': {rev: 7, receipts: [rcp('r3', 's2', 'cs2')], slips: [{slip_id: 's2'}], next_before: 't3'},
  't3': {rev: 7, receipts: [rcp('r4', 's3', 'lol')], slips: [{slip_id: 's3'}], next_before: null}};
for (const page of Object.values(PAGES)) page.member = 'member-a';
let fail = false, asked = [];
const api = async path => { asked.push(path); if (fail) throw new Error('x'); const b = path.startsWith('mine?before=') ? decodeURIComponent(path.slice(12)) : '';
  return JSON.parse(JSON.stringify(PAGES[b])); };
""" + fns + r"""
(async () => {
  const out = {};
  await loadMine();
  out.first = T.mine.receipts.map(r => r.id);
  await loadOlderMine();
  out.second = T.mine.receipts.map(r => r.id); out.slips = T.mine.slips.map(t => t.slip_id); out.next = T.mine.next_before;
  await loadMine();                                        // a focus re-read: same rev, the older page stays
  out.kept = T.mine.receipts.map(r => r.id); out.keptNext = T.mine.next_before;
  await loadOlderMine(); out.third = T.mine.receipts.map(r => r.id); out.end = T.mine.next_before;
  const n = asked.length; await loadOlderMine(); out.noMore = asked.length === n;   // nothing left: no request
  PAGES[''].rev = 8; await loadMine();                     // the picks moved: back to the newest page
  out.moved = T.mine.receipts.map(r => r.id); out.movedNext = T.mine.next_before;
  fail = true; await loadOlderMine(); out.said = said; out.afterFail = T.mine.receipts.length;
  // A valid cursor and matching revision still cannot attach somebody else's page.
  fail = false; PAGES.t2.rev = 8; PAGES.t2.member = 'member-b';
  await loadOlderMine(); out.mismatched = [T.mine, T.mineState, T.olderBusy];
  PAGES.t2.member = 'member-a';
  await loadMine();
  const prior = T.mine, reading = loadOlderMine();
  R.me.member = 'member-b';
  await reading;
  out.changed = [mineDoc(), prior.receipts.map(r => r.id), T.olderBusy];
  console.log(JSON.stringify(out));
})();
"""
    got = _node(js)
    assert got["first"] == ["r1", "r2"]
    assert got["second"] == ["r1", "r2", "r3"] and got["slips"] == ["s1", "s2"] and got["next"] == "t3"
    assert got["kept"] == ["r1", "r2", "r3"] and got["keptNext"] == "t3"
    assert got["third"] == ["r1", "r2", "r3", "r4"] and got["end"] is None and got["noMore"]
    assert got["moved"] == ["r1", "r2"] and got["movedNext"] == "t2"
    assert got["said"] == ["Older picks did not load. Press again in a moment."] and got["afterFail"] == 2
    assert got["mismatched"] == [None, "unavailable", False]
    assert got["changed"] == [None, ["r1", "r2"], False]


def test_40_hub_my_picks_offers_older_picks_while_the_server_has_more():
    hub = _src("upgrade-hub.js")
    fn = _slice(hub, "  function paintTickets()", "  function refreshSlip()")
    fn += next(line for line in hub.splitlines() if "const RECORD = " in line) + "\n"
    fn += _slice(hub, "  function currentMine() {", "  /* Slips page: three tabs.")
    js = r"""
const document = {documentElement: {hasAttribute: () => false}};
const window = {}, R = {me: {member: 'member-a'}};
const box = {innerHTML: ''}, filters = {hidden: false};
const $ = id => id === 'hub-picks-body' ? box : {querySelector: () => filters};
const esc = s => String(s), when = s => String(s);
const H = {section: 'picks', pickSport: 'all', pickStatus: 'all'};
const C = {picksTab: () => '', PLATFORMS: {}, receiptHtml: r => '<i>' + r.id + '</i>'};
const T = {mine: {member: 'member-a', receipts: [{id: 'r1', slip_id: 's1', sport: 'nba', status: 'hit'}], slips: [{slip_id: 's1', platform: 'prizepicks'}], next_before: 't2'}};
""" + fn + r"""
const out = [];
paintPicks(); out.push(box.innerHTML);
H.pickSport = 'cs2'; paintPicks(); out.push(box.innerHTML);              // a sport only on older pages: the empty view offers them
H.pickSport = 'all'; T.mine.next_before = null; paintPicks(); out.push(box.innerHTML);
T.mine.next_before = 't2'; R.me.member = 'member-b'; paintPicks();
out.push([box.innerHTML, filters.hidden, box.__v3Mine()]);
console.log(JSON.stringify(out));
"""
    more, empty, done, switched = _node(js)
    assert 'data-hub="pick-older"' in more and "Older picks" in more and "Public Record" in more
    assert 'data-hub="pick-older"' in empty and "No picks in this view" in empty
    assert "pick-older" not in done
    assert switched == ["", True, None]
    assert "'pick-older'(){C.loadOlderMine?.().then(paintPicks);}" in hub


def test_40_v3_pick_pills_count_the_record_scope_like_the_tiles():
    picks = _src("v3/picks.js")
    block = _slice(picks, "    var counts = null;", "    var rows = top.querySelector")
    js = r"""
function num(x) { return typeof x === 'number' && isFinite(x); }
const run = mine => { """ + block + r""" return counts; };
const page = [{id: 'a', sport: 'nba'}, {id: 'b', sport: 'nba'}];
console.log(JSON.stringify([
  run({record: {picks: 300}, receipts: page, by_sport: [{sport: 'nba', picks: 200}, {sport: 'cs2', picks: 100}]}),
  run({record: {picks: 2}, receipts: page, by_sport: null})]));           // a doc with no groups: counted from the page, as before
"""
    scope, legacy = _node(js)
    assert scope == {"all": 300, "nba": 200, "cs2": 100}
    assert legacy == {"all": 2, "nba": 2}
