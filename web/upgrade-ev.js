/* SCOUT_PICKEM_EV (default off): the pick'em +EV board, route #/ev under Tools (competitor spec 4.1).
 * Every number on this page comes from the server (workspace_ev.py, math in gradecore/ev_board.py, fair.py, payouts.py,
 * line_shift.py). The page only filters and sorts what it is given; filters that change the fair chance are sent back as
 * parameters. Saved views live in this browser only (a per-viewer convenience). */
const KEY = 'scout-ev-view';
const VIEW_V = 2;   /* saved-view format: 2 = saved under the 2-independent-books default */
/* the default filters (Reset, Clear all, and the fall-back when a saved view would hide every leg) */
const DEF_P = () => ({preset: 'equal', method: 'worst', min_books: 2, req: [], w: {}, min_liq: 0, max_width: 0.1});
const DEF_F = () => ({q: '', sport: 'all', market: '', lo: '', hi: '', quick: '', evOnly: true});
const S = {doc: null, loading: false, error: null, seq: 0, open: new Set(), showModel: false, restored: false, notice: '',
  p: Object.assign({app: 'prizepicks', entry: '', n: 0}, DEF_P()), f: DEF_F()};
let C = null, box = null;
/* evtop (ui_v3.py LAUNCH): the page opens with the picks - app, entry, the picks that beat it - and what explains or builds follows.
   Nothing is left out: only the order and the head change. */
const EVTOP = (' ' + (document.documentElement.dataset.launch || '') + ' ').includes(' evtop ');
/* review 2026-11-30 (AB-EV-3): price ages and slip expiries are judged on the server's clock (the hub's serverNow, read from the Date
   header of every API answer), so a phone whose clock is off never hides current prices or keeps passed ones */
const nowMs = () => (C && typeof C.serverNow === 'function' ? C.serverNow() : Date.now());
let generatedBatch = null, draftBusy = false, draftMessage = '';
let generating = false, generateMessage = '', slipCount = 4, noRepeats = true;
const PAGE_SIZE = 50;
/* owner 2026-11-20 ("make EV and arbitrage automatic, people shouldn't have to work that hard to get slips"): ready slips come from
   the server's background scan (workspace_auto.py: every verified entry, built from legs that beat it on 2 independent books), and
   the page re-reads both the prices and the ready slips once a minute while it is on screen. Nothing needs pressing. */
const AUTO_MS = 60000;
const A = {doc: null, error: false, busy: '', msg: {}, seq: 0, loading: false, asks: 0, again: 0};
let autoTimer = 0;
/* a card's message follows its slip (book rows + sides), not its position, so a re-read never shows it under another slip */
const sigOf = s => s.platform + ':' + s.entry_type + ':' + s.legs.map(l => [l.sport,l.book,l.row_id,l.side,l.line,l.revision].join('|')).join(',');
async function fetchAuto() {
  if (!C.autoOn) return;
  const n = ++A.seq;                                   /* the newest read wins: an older answer landing last is dropped (fetchDoc's S.seq) */
  A.loading = true;  // Automatic reads share the current request. A failed slip check can still demand a newer one.
  clearTimeout(A.again);
  try { const d = await C.api('auto-slips'); if (n !== A.seq) return; A.doc = d; A.error = false; A.asks = 0; }
  catch (e) { if (n !== A.seq) return; A.error = !stillMaking(e); }
  finally { if (n === A.seq) A.loading = false; }
  render();
}
/* 2027-01-02: the first visitor after a quiet spell starts the scan of every sport, which takes longer than this read and its two
   retries. The page then said the slips "could not be read" and asked again after a minute. While the server answers that it is busy
   making them, the page says so and asks again in about ten seconds, for about as long as one scan may take (workspace_auto.SCAN_S). */
const MOST_ASKS = 12;
function stillMaking(e) {
  if (A.doc || !e || e.status !== 503 || !e.doc || e.doc.error !== 'busy' || ++A.asks > MOST_ASKS) { A.asks = 0; return false; }
  A.again = setTimeout(() => { if (onScreen() && !A.loading) fetchAuto(); }, 9000 + Math.random() * 3000);
  return true;
}
/* edgetrue-1224: an answer grows older while it stands on the page - a kept first answer, or a field in use that holds the minute read
   back. What tells its age is written again every 15 s, in place: no request, and nothing under the finger is redrawn. */
const OLD_S = 120;
const sinceDoc = d => Math.max(0, (nowMs() - Date.parse(d && d.as_of)) / 1000) || 0;
function checkedText(d) {
  return 'Checked ' + checkedAgo(d.as_of) + (sinceDoc(d) < OLD_S ? ' · updates every minute' : typing() ? ' · paused while you search or filter' : '');
}
/* "right now" is only true of a new answer (the ready slips carry their own time) */
function pastWords(d) {
  if (sinceDoc(d) < OLD_S) return;
  const w = document.createTreeWalker(box, NodeFilter.SHOW_TEXT);
  for (let n = w.nextNode(); n; n = w.nextNode()) if (n.data.includes(' right now') && !n.parentElement.closest('.ev-ready,.ev-generated,option')) n.data = n.data.replaceAll(' right now', ' at that check');
}
function stamp() {
  const d = S.doc;
  if (!d || !onScreen()) return;
  const put = (e, t) => { if (e && e.textContent !== t) e.textContent = t; };
  put(box.querySelector('[data-ev-at]'), checkedText(d));
  box.querySelectorAll('[data-ev-age]').forEach(e => put(e, age(Number(e.dataset.evAge) + sinceDoc(d))));
  const none = box.querySelector('[data-ev-none]'), live = d.rows.filter(r => rowLive(r, d)), html = none && emptyRows(d, live, d.rows.length - live.length);
  if (html && none._html !== html) none.innerHTML = none._html = html;
  pastWords(d);
}
const onScreen = () => !!box && box.isConnected && !box.closest('[hidden]') && !document.hidden;
const typing = () => { const a = document.activeElement; return !!a && box.contains(a) && /^(INPUT|SELECT|TEXTAREA)$/.test(a.tagName); };
function tick() {
  if (!onScreen() || typing()) return;
  if (!S.loading && !generating && !draftBusy) fetchDoc();
  if (!A.loading) fetchAuto();
}
let pageKey = '', marketPage = 0, modelPage = 0;
function pager(kind, page, count) {
  if (count <= PAGE_SIZE) return '';
  return `<nav class="ev-pages" aria-label="${kind === 'market' ? 'Market priced' : 'No book price'} pages"><button data-ev="page" data-kind="${kind}" data-step="-1"${page === 0 ? ' disabled' : ''}>Previous</button><span role="status">${page * PAGE_SIZE + 1} &ndash; ${Math.min((page + 1) * PAGE_SIZE, count)} of ${count}</span><button data-ev="page" data-kind="${kind}" data-step="1"${(page + 1) * PAGE_SIZE >= count ? ' disabled' : ''}>Next</button></nav>`;
}

function load() {
  try {
    const v = JSON.parse(localStorage.getItem(KEY) || 'null');
    if (v && v.p && v.f) {
      /* owner 2026-11-12: a view saved before 2 independent books became the default carries the old default (1 book) and the
         old opening entry; those were never the member's choice, so they give way to today's defaults */
      if (v.v !== VIEW_V) { delete v.p.min_books; delete v.p.entry; delete v.p.n; }
      Object.assign(S.p, v.p); Object.assign(S.f, v.f); S.restored = true; return true;
    }
  } catch (e) { /* storage blocked */ }
  return false;
}
/* owner audit 2026-11-06 (T3): a saved view of Required books FanDuel + Polymarket and Sport NBA opened on "0 of 0 legs". A view
   whose filters (not the market) leave no priced leg is never saved, and never restored: the page opens on the defaults instead. */
const serverFiltered = () => { const p = S.p, d = DEF_P(); return p.req.length > 0 || p.preset !== d.preset || p.method !== d.method || p.min_books !== d.min_books || p.min_liq !== d.min_liq || p.max_width !== d.max_width; };
const clientFiltered = () => { const f = S.f; return f.sport !== 'all' || !!f.market || !!f.q || f.lo !== '' || f.hi !== '' || !!f.quick; };
function filtersHideAll(d) {
  if (!d || d.rows.some(keep)) return false;                 // a priced leg passes the filters (Only picks that beat the entry aside)
  return (clientFiltered() && d.rows.length > 0) || (serverFiltered() && !!(d.hidden && d.hidden.count));
}
function query() {
  const p = S.p, out = new URLSearchParams({app: p.app, entry: p.entry, n: String(p.n), preset: p.preset, method: p.method, min_books: String(p.min_books),
    min_liq: String(p.min_liq), max_width: String(p.max_width)});
  if (p.req.length) out.set('req', p.req.join(','));
  if (p.preset === 'custom') out.set('w', Object.entries(p.w).map(([b, v]) => b + ':' + v).join(','));
  return out.toString();
}
async function fetchDoc() {
  /* evopen-1224: the page's first read (and an app just picked) may be the last answer the server has: it comes at once and carries its
     time. A cold deferral instead asks only this visible page to check again. */
  const seq = ++S.seq, owner = box, settings = query();
  const path = 'pickem-ev?' + settings + (!S.doc || !S.p.entry ? '&open=1' : '');
  S.loading = true; S.pending = false; render();
  try {
    let d, aborted = false;
    for (let attempt = 0; attempt < 3; attempt++) {
      if (seq !== S.seq) return;
      if (attempt && (owner !== box || !onScreen() || settings !== query())) {
        S.loading = S.pending = false;
        return;
      }
      const last = attempt === 2;
      let retry;
      try { d = await C.api(path + '&ev_wait=' + (last ? '0' : '1')); }
      catch (e) {
        if (seq !== S.seq) return;
        // One timeout retry inside the same three-read budget. Never repeat a slip action.
        if (e.name === 'AbortError' && !aborted && !last && onScreen()) { aborted = true; continue; }
        if (e.status !== 503 || e.doc?.error !== 'ev_busy') throw e;
        retry = e;  // The input changed twice while pricing. No old result is safe.
      }
      if (seq !== S.seq) return;
      if (!retry && d?.state !== 'pending') break;
      // Prices from before a deferral are not proof. Drop them even on a
      // previously open board. Only the original visible read may continue.
      S.doc = S.docP = S.error = null;
      const wait = retry ? 3 : d.retry_after_s;
      if (last || !Number.isInteger(wait) || wait < 1 || wait > 10) throw retry || new Error('Prices unavailable');
      S.pending = true; render();
      if (!onScreen()) { S.loading = S.pending = false; return; }
      await new Promise(resolve => setTimeout(resolve, wait * 1000 + Math.random() * 750));
    }
    if (seq !== S.seq) return; S.error = null; S.doc = d; S.p.app = d.app; S.p.entry = d.entry; S.p.n = d.n; S.docP = JSON.parse(JSON.stringify(S.p));
    if (S.restored) {
      S.restored = false;
      if (filtersHideAll(d)) {
        Object.assign(S.p, DEF_P()); S.f = DEF_F();
        S.notice = 'Your saved view showed no legs right now, so the default view is shown.';
        S.loading = false;
        if (!onScreen()) { S.doc = S.docP = null; return; }  // Read the default view on return.
        return fetchDoc();
      }
    }
  }
  catch (e) {
    if (seq === S.seq) {
      S.error = e?.doc?.error === 'ev_busy' ? 'Prices are still busy. Try again in a moment.' : S.doc ? 'Prices could not be refreshed.' : e && e.name === 'AbortError' ? 'The answer took too long.' : e && e.status ? 'The price service answered with an error.' : 'The price service did not answer.';
      // bug #54: the board on screen is the last good copy - its app / entry / filters stay the ones it was asked with
      if (S.doc && S.docP) S.p = JSON.parse(JSON.stringify(S.docP));
    }
  }
  if (seq === S.seq) { S.loading = S.pending = false; render(); }
}

const esc = s => C.esc(s);
const pct = x => typeof x === 'number' ? (x * 100).toFixed(1) + '%' : '—';
const odds = a => typeof a === 'number' ? (a > 0 ? '+' + a : '−' + Math.abs(a)) : '—';
const evText = x => typeof x === 'number' ? (x > 0 ? '+' : x < 0 ? '−' : '') + Math.abs(x * 100).toFixed(1) + '%' : '—';
const evClass = x => typeof x === 'number' ? (x > 0 ? ' is-pos' : ' is-neg') : '';
const age = s => typeof s !== 'number' ? '—' : s < 90 ? Math.round(s) + 's' : s < 5400 ? Math.round(s / 60) + 'm' : Math.round(s / 3600) + 'h';
const checkedAgo = t => { const m = Math.floor((nowMs() - Date.parse(t)) / 60000); return !(m >= 1) ? 'just now' : m < 60 ? m + ' min ago' : C.when(t); };
const side = s => s === 'over' ? 'Over' : 'Under';
const ENTRY = {power: 'Power', flex: 'Flex', standard: 'Standard'};
const MODEL_EV_HIDDEN = ['nba', 'nfl'];
/* audit-1215 #3 (pb-2): the Grader chance printed here is the one the board and card print (p_shown: excluding pushes on an NBA
   whole line); p_model stays the raw chance. A doc from before p_shown prints p_model, as it did. The
   chance filters read the same printed chance */
const shownP = r => r.p_shown !== undefined ? r.p_shown : r.p_model;
const pickTerm = r => Number.isFinite(r.multiplier) && r.multiplier > 0 && r.multiplier !== 1 ? `${r.multiplier}× pick` : '';
const METHOD_LABEL = {worst: 'Worst case', multiplicative: 'Multiplicative', power: 'Power', shin: 'Shin'};
const REASON = {'weight 0': 'switched off in your settings', 'different line': 'on another line', 'settlement rules differ': 'settles a sit-out differently from the app', stale: 'older than its limit', 'one-sided': 'one side priced only', wide: 'book cut too large', 'different line too far': 'line too far from the app\'s line',
  'different line and no line-shift shape': 'different line, no shape for this stat', 'no valid quote time': 'no time on the price'};
const reason = r => REASON[r] || (r.startsWith('exchange spread') ? 'buy-sell gap too wide' : r.includes('liquidity') ? 'less money on it than your minimum' : r);

/* QOL 2026-11-07: search ignores case and accents (Jokić = jokic) and matches every word typed, in any order ("reaves points") */
const fold = s => String(s ?? '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
const textHas = (text, q) => { const t = fold(text); return fold(q).split(/\s+/).filter(Boolean).every(w => t.includes(w)); };
function quickOk(r) {
  const p = r.basis === 'market' ? r.p_market : shownP(r);
  if (S.f.quick === 'favorites') return typeof p === 'number' && p >= 0.6;
  if (S.f.quick === 'longshots') return typeof p === 'number' && p < 0.5;
  return true;
}
function keep(r) {
  const f = S.f, p = r.basis === 'market' ? r.p_market : shownP(r);
  if (f.sport !== 'all' && r.sport !== f.sport) return false;
  if (f.market && f.market !== r.stat_label) return false;
  if (f.q && !textHas([r.player, r.team, r.event, r.stat_label].join(' '), f.q)) return false;
  if (f.lo !== '' && !(typeof p === 'number' && p * 100 >= Number(f.lo))) return false;
  if (f.hi !== '' && !(typeof p === 'number' && p * 100 <= Number(f.hi))) return false;
  return quickOk(r);
}
function play(r, sports) {
  return `<b>${esc(r.player)}</b><small>${esc(side(r.side))} ${esc(r.line)} ${esc(r.stat_label || '')}${r.period_label ? ' · ' + esc(r.period_label) : ''}</small>`
    + `<small>${esc(r.event || '')}${r.start_utc ? ' · ' + esc(C.when(r.start_utc)) : ''}${sports > 1 ? ' · ' + esc(C.SPORTS[r.sport] || r.sport) : ''}</small>`;
}
function legOdds(r) {
  const term = pickTerm(r), m = term ? `<small>${esc(term)}</small>` : '';
  if (typeof r.american !== 'number') return '<span class="ev-na">Check entry price</span>' + m;
  return `<b>${odds(r.american)}</b><small>needs ${pct(r.be)}</small>${m}`;
}
function addBtn(r) {
  /* cs2-personal-1231: a pick for the member's own slip at 0U says so before the tap, with this row's own side */
  if (r.personal_0u) return `<button class="ev-add" data-ev="add" data-id="${esc(r.key)}" data-side="${esc(r.side)}" data-own-0u aria-label="Add ${window.scoutSize?.on() ? "" : "0U: "}${esc(r.player)} ${esc(side(r.side))} ${esc(r.line)} on ${esc(r.app_label)}, own slip only">${window.scoutSize?.on() ? "+ Slip" : "Add 0U"}</button>`;
  return `<button class="ev-add" data-ev="add" data-id="${esc(r.key)}" data-side="${esc(r.side)}" aria-label="Add ${esc(r.player)} ${esc(side(r.side))} ${esc(r.line)} to slip">+ Slip</button>`;
}
/* a price's age today: its age when the answer was built, and the time since */
const ageNow = s => typeof s !== 'number' ? age(s) : `<span data-ev-age="${s}">${age(s + sinceDoc(S.doc))}</span>`;
function sourcesHtml(r) {
  const width = s => {
    const info = s.kind === 'sportsbook' && window.ScoutPricing?.marketWidth?.(s.over, s.under);
    return info ? `<small> · ${esc(info.width)}¢ width</small>` : '';
  };
  const terms = s => {
    if (s.kind === 'exchange') return ' <small>exchange</small>';
    if (['unibet_au', 'pointsbet_au'].includes(s.book)) return ' <small>Fair chance only · unavailable in the US</small>';
    if (s.kind !== 'sportsbook' || s.line !== r.line || s.shifted || ![s.over, s.under].every(v => Number.isFinite(v) && v > 1)) return '';
    return ` <small>Decimal odds · Over ${esc(s.over)} / Under ${esc(s.under)}</small>`;
  };
  const rows = r.sources.map(s => `<tr><td>${esc(s.label)}${terms(s)}</td><td class="ev-num">${esc(s.line)}${s.shifted ? ` <small>read at ${esc(r.line)}</small>` : ''}</td>`
    + `<td class="ev-num">${pct(s.p)}</td><td class="ev-num">${s.width == null ? '—' : s.kind === 'exchange' ? (s.width * 100).toFixed(0) + '¢ buy-sell gap' : (s.width * 100).toFixed(1) + '% book cut'}${width(s)}</td>`
    + `<td class="ev-num">${typeof s.liquidity === 'number' ? '$' + Math.round(s.liquidity).toLocaleString() : '—'}</td><td class="ev-num">${ageNow(s.age_s)}</td><td class="ev-num">${esc(s.weight)}</td></tr>`).join('');
  const out = (r.left_out || []).map(d => `<li>${esc(d.label)} ${esc(d.line)}: ${esc(reason(d.reason))}${typeof d.age_s === 'number' ? ' · ' + ageNow(d.age_s) + ' old' : ''}</li>`).join('');
  return `<div class="ev-src"><table><thead><tr><th>Book</th><th>Line</th><th>${esc(side(r.side))} chance</th><th>Book cut</th><th>Money on it</th><th>Age</th><th>Counts as</th></tr></thead><tbody>${rows}</tbody></table>`
    + (out ? `<p class="ev-left">Left out (greyed, never priced):</p><ul class="ev-left-list">${out}</ul>` : '') + '</div>';
}
const clockOf = t => new Date(t).toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'});
function generatedHtml() {
  if (!generatedBatch) return '';
  const b=generatedBatch, app=b.options.platform==='prizepicks'?'PrizePicks':'Underdog';
  const exp=b.slips.map(s=>slipExpiry(s,S.doc)), now=nowMs(), dead=exp.filter(t=>t!=null&&t<=now).length;
  const card=(s,i)=>{
    const t=exp[i], gone=t!=null&&t<=now;
    const modifier=l=>{
      const d=gone?null:C.draftInfo?.(l);
      return d?.term?' · '+esc(d.term):'';
    };
    const state=gone?`<p class="ev-gen-state is-expired" role="status"><b>Prices too old</b> The book prices behind this slip passed their age limit at ${esc(clockOf(t))}. Generate again for current prices.</p>`
      :t!=null?`<p class="ev-gen-state">Book prices current until ${esc(clockOf(t))}. Copy and Open recheck them first.</p>`
      :`<p class="ev-gen-state">Copy and Open recheck the book prices first.</p>`;
    const off=draftBusy||gone?' disabled':'';
    return `<article class="ev-generated-card${gone?' is-expired':''}"><h4>Slip ${i+1}</h4>${state}<ol>${s.legs.map(l=>`<li><strong>${esc(l.player)}</strong><span>${esc(side(l.side))} ${esc(l.line)} ${esc(l.stat_label)}${modifier(l)}</span><small>${esc(C.SPORTS[l.sport]||l.sport)} · ${esc(l.period_label)} · ${esc(l.event_label)}</small>${C.legWithheld&&C.legWithheld(l)?'':`<small>Grader ${pct(l.shown_p)} at generation</small>`}</li>`).join('')}</ol><footer><button data-ev="copy-generated" data-id="${i}"${off}>Recheck & copy</button>${C.bookLinks?`<button data-ev="open-generated" data-id="${i}"${off}>Open in ${esc(app)}</button>`:''}</footer></article>`;
  };
  const fresh=dead?`<p class="ev-gen-state is-expired">${dead===b.slips.length?(b.slips.length===1?'This slip has':'Every slip here has'):dead+' of '+b.slips.length+' slips here have'} book prices past their age limit. <button data-ev="generate"${generating||S.loading||!S.doc?' disabled':''}>Generate a fresh batch</button></p>`:'';
  return `<section class="ev-generated" aria-label="Generated EV slips"><header><h3>${b.slips.length} generated EV ${b.slips.length===1?'slip':'slips'}</h3><p>${esc(app)} · ${esc(b.options.entryType)} · ${b.options.size} picks each · generated ${esc(C.when(b.created_at))}</p><p>${esc(b.note||'Each entry was rechecked against current offers.')} The book comparison uses the base table. Check the actual entry payout in the app. Generated slips stay here during this visit. Chances shown are Grader’s model chances at generation.</p>${fresh}</header><div class="ev-generated-grid">${b.slips.map(card).join('')}</div><p role="status">${esc(draftMessage)}</p></section>`;
}
// The unopened app only sends counts. Count losses by deadline so the tab
// stays accurate even while a member is typing or a refresh fails.
function otherBeats(d, app, now, schedule) {
  let beats = d?.plays?.[app] || 0;
  for (const [at, n] of d?.play_expiries?.[app] || []) {
    if (at * 1000 <= now) beats -= n;
    else { schedule?.(at * 1000); break; }
  }
  return Math.max(0, beats);
}
/* One deadline timer. A field in focus pauses network refresh, never expiry. */
let expiryTimer = 0;
function armExpiry() {
  clearTimeout(expiryTimer); expiryTimer = 0;
  const now = nowMs(), d = S.doc;
  let next = Infinity;
  const use = t => { if (t > now && t < next) next = t; };
  for (const r of d?.rows || []) use(rowExpiry(r, d));
  for (const r of d?.model_only || []) use(offerDeadline(r));
  for (const r of d?.research_lines || []) {
    use(offerDeadline(r));
    for (const q of r.comparisons || []) use(Date.parse(q.expires_at));
  }
  for (const s of generatedBatch?.slips || []) {
    use(slipExpiry(s, d));
    for (const l of s.legs || []) use(C.draftInfo?.(l)?.until);
  }
  const pageEnd = next;
  const ev = autoPart();
  if (ev?.max_age_s) use(Date.parse(ev.as_of) + ev.max_age_s * 1000);
  for (const e of ev?.entries || []) for (const s of e.slips) {
    use(Date.parse(s.expires_at));
    for (const l of s.legs) use(offerDeadline(l));
  }
  const readyEnd = next;
  for (const button of box.querySelectorAll('.ev-apps button[aria-pressed="false"]')) {
    const chip = button.querySelector('.ev-chip');
    const text = otherBeats(d, button.dataset.id, now, use) + ' beat the entry';
    if (chip && chip.textContent !== text) chip.textContent = text;
  }
  if (next < Infinity) expiryTimer = setTimeout(() => {
    if (!onScreen() || !d || S.doc !== d || nowMs() >= pageEnd) return render();
    if (nowMs() < readyEnd) return armExpiry(); // Off-tab count alone changed. Leave focus and results intact.
    // A ready-slip scan can expire while someone searches unrelated live prices.
    // Replace only its cards. Keep the search field and every market row in place.
    const ready = box.querySelector('.ev-ready'), jump = box.querySelector('[data-ev=ready]');
    if (ready) ready.outerHTML = readyHtml(d);
    const links = box.querySelector('.ev-jumps');
    if (links) links.outerHTML = slipLinks(d);
    if (jump) {
      const count = autoSlips(d)?.length || 0;
      if (!count) jump.remove();
      else {
        jump.textContent = pl(count, 'slip');
        jump.setAttribute('aria-label', 'View ' + pl(count, 'ready slip'));
      }
    }
    armExpiry();
  }, Math.min(2147483647, next - now + 50));
}
function rowHtml(r, sports) {
  const id = r.key + '|' + r.side, open = S.open.has(id);
  return `<li class="ev-row"><div class="ev-cell ev-play" data-label="Play">${play(r, sports)}</div>`
    + `<div class="ev-cell" data-label="App leg">${legOdds(r)}</div>`
    + `<div class="ev-cell ev-hit" data-label="To hit"><b>${pct(r.p_market)}</b></div>`
    + `<div class="ev-cell ev-ev${evClass(r.ev)}" data-label="Edge vs base"><b>${evText(r.ev)}</b></div>`
    + `<div class="ev-cell" data-label="Grader"><span>${pct(shownP(r))}</span></div>`
    + `<div class="ev-cell" data-label="Market"><button class="ev-books" data-ev="books" data-id="${esc(id)}" aria-expanded="${open}">${esc(r.books_label || (r.books + (r.books === 1 ? ' book' : ' books')))} ${open ? '▴' : '▾'}</button></div>`
    + `<div class="ev-cell ev-act">${addBtn(r)}</div>${open ? sourcesHtml(r) : ''}</li>`;
}
function modelRowHtml(r, sports) {
  return `<li class="ev-row ev-model-row"><div class="ev-cell ev-play" data-label="Play">${play(r, sports)}</div>`
    + `<div class="ev-cell" data-label="App leg">${legOdds(r)}</div>`
    + `<div class="ev-cell ev-hit" data-label="Grader"><b>${pct(shownP(r))}</b> <span class="ev-badge">No book price</span></div>`
    /* owner audit 2026-11-06 (T5): an NBA / NFL research chance has not held up on settled results (NFL 65%+ won 55.9%), so a leg
       with no book price shows no return figure there; the server sends none either (workspace_ev.build) */
    + (MODEL_EV_HIDDEN.includes(r.sport) || typeof r.ev_model !== 'number' ? '<div class="ev-cell ev-ev"></div>'
      : `<div class="ev-cell ev-ev${evClass(r.ev_model)}" data-label="Model edge vs base"><b>${evText(r.ev_model)}</b></div>`)
    + `<div class="ev-cell ev-act">${addBtn(r)}</div></li>`;
}
/* T3: every filter that differs from the defaults, as a chip above the list; the x removes that one filter */
function chips(d) {
  const p = S.p, f = S.f, D = DEF_P(), out = [];
  const label = b => ((d.options.books || []).find(x => x.id === b) || {}).label || b;
  p.req.forEach(b => out.push(['req:' + b, label(b) + ' required']));
  if (p.preset === 'sharp') out.push(['quick:sharp', 'Top books only']);
  if (p.preset === 'custom') out.push(['preset', 'Each book counted your way']);
  if (p.method !== D.method) out.push(['method', METHOD_LABEL[p.method] || 'Custom method']);
  if (p.min_books !== D.min_books) out.push(['min_books', p.min_books === 1 ? '1 book is enough' : 'At least ' + p.min_books + ' independent books']);
  if (p.min_liq !== D.min_liq) out.push(['min_liq', 'At least $' + Number(p.min_liq).toLocaleString() + ' on an exchange price']);
  if (p.max_width !== D.max_width) out.push(['max_width', 'Book cut up to ' + (p.max_width * 100).toFixed(0) + '%']);
  if (f.sport !== 'all') out.push(['sport', C.SPORTS[f.sport] || f.sport]);
  if (f.market) out.push(['market', f.market]);
  if (f.q) out.push(['q', 'Search: ' + f.q]);
  if (f.lo !== '') out.push(['lo', 'To hit from ' + f.lo + '%']);
  if (f.hi !== '') out.push(['hi', 'To hit up to ' + f.hi + '%']);
  if (f.quick === 'favorites') out.push(['quick:favorites', 'Favorites']);
  if (f.quick === 'longshots') out.push(['quick:longshots', 'Longshots']);
  return out;
}
function chipsHtml(d) {
  const c = chips(d);
  if (!c.length) return '';
  return `<div class="ev-chips" role="group" aria-label="Active filters"><span>Filters on:</span>${c.map(([k, t]) => `<button class="ev-chip-on" data-ev="unchip" data-id="${esc(k)}" aria-label="Remove filter ${esc(t)}">${esc(t)} <span aria-hidden="true">×</span></button>`).join('')}`
    + (c.length > 1 ? '<button class="ev-link" data-ev="clearall">Clear all</button>' : '') + '</div>';
}
/* search and sport: beside the entry, or (evtop) the first row of the filters */
function findHtml(d) {
  const many = (d.sports || []).length > 1;
  const markets = [...new Set([...(d.rows || []), ...(d.model_only || []), ...(d.research_lines || [])]
    .filter(r => S.f.sport === 'all' || r.sport === S.f.sport).map(r => r.stat_label).filter(Boolean))].sort();
  const sportOpts = [['all', 'All sports'], ...(C.sportOrder ? C.sportOrder(d.sports) : d.sports).map(s => [s, C.SPORTS[s] || s])];
  return `<label class="ev-search">Search<input id="ev-q" type="search" value="${esc(S.f.q)}" placeholder="Player, team or market"></label>`
    + (many ? `<label>Sport<select id="ev-sport">${sportOpts.map(([k, t]) => `<option value="${k}"${S.f.sport === k ? ' selected' : ''}>${esc(t)}</option>`).join('')}</select></label>` : '')
    + (markets.length > 1 ? `<label>Market<select id="ev-market"><option value="">All markets</option>${markets.map(k => `<option value="${esc(k)}"${S.f.market === k ? ' selected' : ''}>${esc(k)}</option>`).join('')}</select></label>` : '');
}
function filtersHtml(d) {
  const p = S.p, f = S.f, o = d.options, books = o.books || [];
  const methods = window.ScoutPricing ? (o.methods || []).filter(name => Object.hasOwn(METHOD_LABEL, name)) : [];
  const sel = (id, label, opts, v) => `<label>${label}<select id="ev-${id}">${opts.map(([k, t]) => `<option value="${esc(k)}"${String(k) === String(v) ? ' selected' : ''}>${esc(t)}</option>`).join('')}</select></label>`;
  const conflict = p.preset === 'custom' && p.req.some(id => p.w[id] === 0);
  const w = p.preset === 'custom' ? `<fieldset class="ev-weights"><legend>How much each book counts</legend>${books.map(b =>
    sel('w-' + b.id, b.label, o.weight_choices.filter(x => x > 0 || !p.req.includes(b.id) || p.w[b.id] === 0)
      .map(x => [x, x === 0 ? 'Off' : x + 'x']), p.w[b.id] ?? 1)).join('')}</fieldset>
    ${conflict ? '<p role="alert">A required book is off. Set its weight above zero or uncheck the requirement.</p>' : ''}` : '';
  const advanced = methods.length ? `<button type="button" data-ev="advanced" aria-expanded="${!!S.advanced}" aria-controls="ev-fair-settings">Advanced pricing</button>
    <div id="ev-fair-settings"${S.advanced ? '' : ' hidden'}>${S.advanced ? `<div class="ev-grid">${sel('method', 'Remove the vig', methods.map(m => [m, METHOD_LABEL[m]]), p.method)}</div>
    <p>Worst case uses the lowest fair chance for this side across the supported methods. Only prices at the exact line count. A shared feed counts once. Uncheck a required book before setting it to Off.</p>
    <p>Pick’em returns depend on the full entry. An unpublished payout has no calculated edge.${C.mtOn && window.ScoutPricing?.openValue ? ' For single-price Kelly sizing, use the sportsbook worksheet.' : ''}</p>
    ${C.mtOn && window.ScoutPricing?.openValue ? '<button type="button" data-ev="sportsbook-pricing">Open sportsbook worksheet</button>' : ''}` : ''}</div>` : '';
  return `<details class="ev-drawer"${S.drawer ? ' open' : ''}><summary>${EVTOP ? 'Search and filters' : 'Filters'}</summary><div class="ev-drawer-body">${EVTOP ? `<div class="ev-bar">${findHtml(d)}</div>` : ''}`
    + `<div class="ev-quick" role="group" aria-label="Quick filters">${[['sharp', 'Top books only'], ['favorites', 'Favorites'], ['longshots', 'Longshots']].map(([k, t]) => { const on = k === 'sharp' ? p.preset === 'sharp' : f.quick === k; return `<button data-ev="quick" data-id="${k}" aria-pressed="${on}">${on ? '<span aria-hidden="true">✓ </span>' : ''}${t}</button>`; }).join('')}`
    + `</div>`
    + `<div class="ev-grid">${sel('preset', 'How books count', o.presets.map(x => [x, x === 'equal' ? 'All the same' : x === 'sharp' ? 'Top books count more' : 'Choose for each book']), p.preset)}`
    + sel('min_books', 'Fewest independent books', Array.from({length: o.min_books_max}, (_, i) => [i + 1, String(i + 1)]), p.min_books)
    + sel('min_liq', 'Least money on an exchange price', o.min_liq_choices.map(x => [x, x ? '$' + x.toLocaleString() : 'Any']), p.min_liq)
    + sel('max_width', 'Largest book cut', o.max_width_choices.map(x => [x, (x * 100).toFixed(0) + '%']), p.max_width)
    + `<label>To hit from<input id="ev-lo" type="number" min="0" max="100" step="1" inputmode="numeric" value="${esc(f.lo)}" placeholder="0"></label>`
    + `<label>To hit up to<input id="ev-hi" type="number" min="0" max="100" step="1" inputmode="numeric" value="${esc(f.hi)}" placeholder="100"></label></div>`
    + `<fieldset class="ev-req"><legend>Required books (up to 2)</legend>${books.map(b => `<label><input type="checkbox" data-ev-req="${esc(b.id)}"${p.req.includes(b.id) ? ' checked' : ''}${!p.req.includes(b.id) && (p.req.length >= 2 || p.preset === 'custom' && p.w[b.id] === 0) ? ' disabled' : ''}> ${esc(b.label)}</label>`).join('') || '<span>No books right now</span>'}</fieldset>${w}${advanced}`
    + `<div class="ev-drawer-foot"><button data-ev="save">Save as my view</button><button data-ev="reset">Reset</button><span id="ev-saved" role="status"></span></div></div></details>`;
}
/* QOL 2026-11-07: every redraw rebuilt the page and dropped keyboard focus (a press on "1 book ▾", "+ Slip", a filter chip or a
   checkbox left focus nowhere). The control in focus is found again after the redraw. */
const cssEsc = s => window.CSS.escape(String(s));   /* the module's own CSS (its stylesheet text) hides the global CSS */
function focusKey(a) {
  if (!a || !box.contains(a)) return null;
  if (a.id) return '#' + cssEsc(a.id);
  if (a.dataset.evReq) return `[data-ev-req="${cssEsc(a.dataset.evReq)}"]`;
  if (!a.dataset.ev) return null;
  return `[data-ev="${cssEsc(a.dataset.ev)}"]` + (a.dataset.id != null ? `[data-id="${cssEsc(a.dataset.id)}"]` : '') + (a.dataset.side ? `[data-side="${cssEsc(a.dataset.side)}"]` : '');
}
let unpainted = false;   /* bugfix-1216: a redraw skipped while the page was hidden is owed on return, also with a filter in focus */
function render() {
  if (!onScreen()) { unpainted = true; return; }
  unpainted = false;
  const active = document.activeElement, fk = focusKey(active);
  const range = active?.type === 'search' ? [active.selectionStart, active.selectionEnd] : null;
  paintBox();
  C.added?.();
  armExpiry();
  if (fk && !box.contains(document.activeElement)) {
    const el = box.querySelector(fk);
    if (el && !el.disabled) {
      el.focus({preventScroll: true});
      if (range && el.type === 'search') el.setSelectionRange(...range);
    }
  }
}
/* review 2026-11-20: the ready slips carry their own build time (ev.as_of) and each slip the time its oldest book price passes the
   price-age rule (expires_at). A copy older than ev.max_age_s, or a slip past expires_at, is never shown - also when the minute
   re-read failed and the page still holds the last answer. */
function offerDeadline(r) {
  const values = [r.start_utc, r.lock_utc, r.offer_until].filter(Boolean).map(Date.parse);
  return values.some(x => !Number.isFinite(x)) ? 0 : Math.min(...values);
}
/* 2026-11-30 (C10 / S2): when a priced leg's oldest book price passes its kind's age limit (the limits the server priced it under,
   options.freshness_s), counted from the board's as_of: as_of + limit - age. Null when the row names no price age. */
function rowExpiry(r, d) {
  const lim = (d && d.options && d.options.freshness_s) || {}, at = Date.parse(d && d.as_of);
  if (!Number.isFinite(at)) return 0;
  const ex = (r.sources || []).map(s => Number.isFinite(s.age_s) && s.age_s >= 0 && Number.isFinite(lim[s.kind])
    ? at + (lim[s.kind] - s.age_s) * 1000 : 0);
  return Math.min(offerDeadline(r), ...ex);
}
const rowLive = (r, d) => { const t = rowExpiry(r, d); return t == null || t > nowMs(); };
/* a generated EV slip's expiry: the server's expires_at when the slip carries it, else the same rule on this page's own board
   (each leg's row, by its exact book row and side). Unknown = null: Copy / Open then recheck the book prices first anyway. */
const legKey = l => [l.sport, l.book, l.row_id].join('|');
function slipExpiry(slip, d) {
  const own = Date.parse(slip?.expires_at), offer = Math.min(...(slip?.legs || []).map(offerDeadline));
  if (slip?.expires_at && !Number.isFinite(own)) return 0;
  if (Number.isFinite(own)) return Math.min(own, offer);
  if (!d || !Array.isArray(d.rows)) return null;
  const ex = [];
  for (const l of slip.legs || []) {
    const r = d.rows.find(x => x.key === legKey(l) && x.side === l.side);
    const t = r ? rowExpiry(r, d) : null;
    if (t == null) return null;
    ex.push(t);
  }
  return ex.length ? Math.min(...ex, offer) : null;
}
/* the book-price recheck before a generated EV slip is copied or opened: the current shared board for the same settings (the page's
   own minute read, so no new build), every leg still a book-priced leg that beats the entry at the same line, with current prices */
async function recheckPrices(slip, evQuery) {
  const request = evQuery || query(), d = await C.api('pickem-ev?' + request);
  const settings = new URLSearchParams(request), minimum = Number(settings.get('min_books')) || 2;
  if (d.app !== slip.platform || d.entry !== slip.entry_type || d.n !== slip.legs.length)
    throw new Error('These prices are for a different entry. Generate again.');
  let until = slipExpiry(slip, d) ?? Infinity;
  for (const l of slip.legs || []) {
    const r = (d.rows || []).find(x => x.key === legKey(l) && x.side === l.side);
    const what = `${l.player} ${side(l.side)} ${l.line}`;
    if (!r || r.reference_only || r.basis !== 'market' || !Array.isArray(r.sources) || !r.sources.length ||
        !Number.isInteger(r.independent_books ?? r.books) || (r.independent_books ?? r.books) < minimum)
      throw new Error(`${what} no longer has a current book price. Generate again.`);
    if (r.line !== l.line) throw new Error(`${what}: the line is now ${r.line}. Generate again.`);
    const revision = l.revision ?? l.rev;
    if (revision != null && (r.revision ?? r.rev) !== revision) throw new Error(`${what} changed. Refresh prices and generate again.`);
    if (!(typeof r.ev === 'number' && r.ev > 0)) throw new Error(`${what} no longer beats the entry at the books' price. Generate again.`);
    until = Math.min(until, rowExpiry(r, d));
    if (until <= nowMs()) throw new Error(`The book prices behind ${what} are older than their limit. Generate again.`);
  }
  // The app-side check, draft recheck and OS handoff can each finish later.
  // Only retain the deadline, never the full board, across those waits.
  return until;
}
function autoPart() {
  const ev = A.doc && A.doc.ev;
  if (!ev || ev.state !== 'ok') return null;
  if (ev.max_age_s != null && (!Number.isFinite(ev.max_age_s) || ev.max_age_s <= 0 ||
      !(Date.parse(ev.as_of) + ev.max_age_s * 1000 > nowMs()))) return null;
  return ev;
}
const autoLive = s => !!s && (!s.expires_at || Date.parse(s.expires_at) > nowMs()) && s.legs.every(l => offerDeadline(l) > nowMs());
function autoSlips(d) {
  const ev = autoPart();
  if (!ev) return null;
  const out = [];
  ev.entries.forEach((e, ei) => {
    if (e.app !== d.app) return;
    e.slips.forEach((s, si) => {
      if (!autoLive(s)) return;
      if (S.f.sport !== 'all' && s.legs.some(l => l.sport !== S.f.sport)) return;
      out.push({e, s, id: ei + ':' + si, nth: si});
    });
  });
  return out.slice(0, 8);
}
function readyLeg(l, sports) {
  return `<li><strong>${esc(l.player)}</strong><span>${esc(side(l.side))} ${esc(l.line)} ${esc(l.stat_label || '')}${l.period_label ? ' · ' + esc(l.period_label) : ''}</span>`
    + `<small>${esc(l.event || '')}${l.start_utc ? ' · ' + esc(C.when(l.start_utc)) : ''}${sports > 1 ? ' · ' + esc(C.SPORTS[l.sport] || l.sport) : ''}</small>`
    + `<small class="ev-ready-num">Books ${pct(l.p_market)} · <b class="${evClass(l.ev).trim()}">${evText(l.ev)}</b> vs base table${l.books_label ? ' · ' + esc(l.books_label) : ''}</small></li>`;
}
function readyHtml(d) {
  if (!C.autoOn) return '';
  const list = autoSlips(d), app = d.app_label || (d.app === 'prizepicks' ? 'PrizePicks' : 'Underdog');
  const ev = autoPart(), sports = (d.sports || []).length, at = ev && ev.as_of ? C.when(ev.as_of) : '';   /* the part's own build time */
  let body;
  if (!A.doc) body = `<p class="ev-state" role="status">${A.error ? 'Ready slips could not be read. Grader tries again in a minute.' : 'Building ready slips from current prices…'}</p>`;
  else if (A.doc.ev?.state === 'no_sports') body = '<p class="ev-state" role="status">No sports with matching book prices are open to this account.</p>';
  else if (!list) body = `<p class="ev-state" role="status">Ready slips could not be built just now. Grader tries again in a minute.</p>`;
  else if (!list.length) body = readyEmpty(ev, d, app, at);
  else body = `<div class="ev-ready-grid">${list.map(({e, s, id, nth}) => {
    const m = A.msg[sigOf(s)] || '', busy = !!A.busy;
    return `<article class="ev-ready-card" data-auto="${esc(id)}"><div class="ev-ready-top"><h4>${esc(e.entry_label)} ${e.n}-pick${nth ? ' · option ' + (nth + 1) : ''}</h4>`
      + `<small>each pick needs ${pct(e.break_even)} · ${e.positive_legs} legs beat it</small></div><ol>${s.legs.map(l => readyLeg(l, sports)).join('')}</ol>`
      + `<div class="ev-ready-foot"><button data-ev="auto-add" data-id="${esc(id)}"${busy ? ' disabled' : ''}>Add to slip</button><button data-ev="auto-copy" data-id="${esc(id)}"${busy ? ' disabled' : ''}>Copy</button>`
      + (C.bookLinks ? `<button data-ev="auto-open" data-id="${esc(id)}"${busy ? ' disabled' : ''}>Open in ${esc(app)}</button>` : '')
      + `</div><p role="status">${esc(m)}</p></article>`;
  }).join('')}</div>`;
  return `<section class="ev-ready" aria-label="Ready slips"><div class="ev-ready-head"><h3>Ready slips <small>${esc(app)} · best first${at ? ' · built ' + esc(at) : ''}</small></h3>`
    + `<p>Built for you from legs that beat each entry on at least two independent books at the app's exact line. Each slip is rechecked when you add, copy or open it. The chance beside each leg is the books' chance; Grader's own chance stays on the board.</p></div>${body}</section>`;
}
/* C11 / C12 (2026-11-30): an empty ready-slip list says which of three things happened: (1) the scan could not build (above),
   (2) no leg beats any entry, (3) legs beat an entry but from too few games, with how many more eligible legs that entry needs.
   The priced-leg count is the selected app's own (priced_legs_by_app), never another app's; an older answer without it shows none. */
function readyEmpty(ev, d, app, at) {
  const mine = (ev.entries || []).filter(e => e.app === d.app), byApp = ev.priced_legs_by_app || null;
  const priced = byApp && typeof byApp[d.app] === 'number' ? byApp[d.app] : null;
  const where = S.f.sport !== 'all' ? ' in ' + esc(C.SPORTS[S.f.sport] || S.f.sport) : '';
  const checked = `${priced != null ? `Checked ${priced.toLocaleString()} priced ${esc(app)} legs` : 'Checked the priced legs'}${ev.books && ev.books.length ? ' at ' + esc(ev.books.join(', ')) : ''}${at ? ' · ' + esc(at) : ''}.`;
  const withEl = mine.filter(e => e.eligibility && e.eligibility.supported && e.positive_legs > 0);
  if (S.f.sport === 'all' && withEl.length && withEl.length === mine.filter(e => e.positive_legs > 0).length) {
    const miss = e => Math.max(0, e.n - e.eligibility.supported.games);
    const e = withEl.slice().sort((a, b) => miss(a) - miss(b) || b.n - a.n)[0], sc = e.eligibility;
    const why = eligShort(sc, e.n, 1, true, app) || e.shortage || 'No slip could be formed from these legs on this pass; Grader tries again within a minute.';
    return `<div class="ev-state ev-short" role="status"><b>Not enough eligible legs for these entries</b>`
      + `<p>Closest: ${esc(e.entry_label)} ${e.n}-pick. ${esc(availText(sc))}. ${esc(why)}</p>`
      + `<p>${checked} New slips appear here as prices change.</p></div>`;
  }
  const short = mine.filter(e => typeof e.needed === 'number' && e.needed > 0 && e.positive_legs > 0).sort((a, b) => a.needed - b.needed || b.n - a.n);
  if (S.f.sport === 'all' && short.length) {
    const e = short[0], games = typeof e.games === 'number' ? e.games : null;
    return `<div class="ev-state ev-short" role="status"><b>Not enough eligible legs for these entries</b>`
      + `<p>Closest: ${esc(e.entry_label)} ${e.n}-pick. ${e.positive_legs} ${e.positive_legs === 1 ? 'leg beats' : 'legs beat'} it${games != null ? ` from ${games} ${games === 1 ? 'game' : 'games'}` : ''}; ${e.needed} more eligible ${e.needed === 1 ? 'leg' : 'legs'} needed, each from a different game.</p>`
      + `<p>${checked} New slips appear here as prices change.</p></div>`;
  }
  if (mine.length && mine.every(e => e.positive_legs === 0))
    return `<p class="ev-state" role="status">${freshHtml('none', {at: Date.parse(ev.as_of), source: 'ready slips', html: `No ${esc(app)} leg beats an entry right now. ${checked} New slips appear here as prices change.`})}</p>`;
  return `<p class="ev-state" role="status">No ${esc(app)} slip can be built right now from legs that beat each entry${where}. ${checked} New slips appear here as prices change.</p>`;
}
function autoFind(id) {
  const [ei, si] = String(id).split(':').map(Number), ev = autoPart(), e = ev && ev.entries[ei];
  return e && autoLive(e.slips[si]) ? e.slips[si] : null;
}
async function autoAct(a, id) {
  const s = autoFind(id); if (!s || A.busy) return;
  const k = sigOf(s), selected = S.p.app;
  let until = Infinity;
  const sameAuto = () => onScreen() && S.p.app === selected && autoFind(id) === s;
  const usable = () => sameAuto() && nowMs() < until;
  A.busy = id; A.msg[k] = 'Checking current offers…'; render();
  try {
    // The automatic scan uses default book rules, irrespective of the user's current filters.
    until = await recheckPrices(s, new URLSearchParams({app: s.platform, entry: s.entry_type, n: String(s.legs.length), min_books: '2'}));
    if (!usable()) return;
    const slip = await C.autoSlip(s);
    if (!usable()) return;
    if (a === 'auto-add') { const res = await C.useGenerated(slip, usable); if (res && sameAuto()) A.msg[k] = 'Added. Your ' + (slip.platform === 'prizepicks' ? 'PrizePicks' : 'Underdog') + ' slip now holds these picks.'; }
    else if (a === 'auto-open') { const res = await C.openEV(slip, usable); if (res && sameAuto()) A.msg[k] = 'Current offers checked. Review the app before submitting.'; }
    else {
      await C.checkEV(slip);
      if (!usable()) return;
      const text = [`${slip.platform === 'prizepicks' ? 'PrizePicks' : 'Underdog'} ${ENTRY[slip.entry_type] || slip.entry_type} · ${slip.legs.length} picks`,
        ...slip.legs.map(l => `${l.player}: ${side(l.side)} ${l.line} ${l.stat_label} · ${l.period_label} · ${l.event_label}`)].join('\n');
      await navigator.clipboard.writeText(text); if (sameAuto()) A.msg[k] = 'Rechecked and copied. No entry has been placed.';
    }
  } catch (e) { if (!sameAuto()) return; A.msg[k] = (e && (e.doc && e.doc.error || e.message)) || 'A line changed. A new slip is built within a minute.'; fetchAuto(); }
  finally {
    if (!sameAuto()) delete A.msg[k];
    else if (!usable() && A.msg[k] === 'Checking current offers…') A.msg[k] = 'A price expired during the check. Refresh for a new slip.';
    A.busy = ''; render();
  }
}
/* "not enough eligible legs for this entry" (2026-11-30): book-priced legs that beat this entry, counted once per game (an entry
   takes one leg per game), against the entry size; '' when the count is enough or the board is not loaded */
function eligibleGames(d, sports) {
  if (!d || !Array.isArray(d.rows)) return null;
  const g = new Set(d.rows.filter(r => r.basis === 'market' && typeof r.ev === 'number' && r.ev > 0 && rowLive(r, d) && (!sports || sports.includes(r.sport)))
    .map(r => r.sport + '|' + r.event));
  return g.size;
}
function shortNote(d, sports) {
  const g = eligibleGames(d, sports);
  if (g == null || !d.n || g >= d.n) return '';
  return `${g} ${g === 1 ? 'game has' : 'games have'} a leg that beats this ${d.n}-pick entry; ${d.n - g} more eligible ${d.n - g === 1 ? 'leg' : 'legs'} needed, each from a different game.`;
}
/* audit-ev-1210: ONE eligibility breakdown (server ev_eligibility.py, sent as d.eligibility per Sport scope and on each ready-slip
   entry) behind the rows note, the ready-slip empty state and Generate: priced -> beats the entry -> can go in a slip -> one per
   game -> no-repeat allocation. The page only words it; nothing here picks or changes a leg. The words match ev_eligibility.shortage. */
const pl = (n, one, many) => `${Number(n).toLocaleString()} ${n === 1 ? one : (many || one + 's')}`;
const appName = d => d.app_label || (d.app === 'prizepicks' ? 'PrizePicks' : 'Underdog');
function eligScope(d) {
  const e = d && d.eligibility;
  if (!e || typeof e !== 'object') return null;
  if ((d.rows || []).some(r => !rowLive(r, d))) return null;
  const sc = S.f.sport === 'all' ? e.all : e[S.f.sport];
  return sc && sc.supported && sc.priced && sc.positive ? sc : null;
}
const availText = sc => `${pl(sc.supported.legs, 'leg')} · ${pl(sc.supported.games, 'game')} available`;
function eligShort(sc, size, count, noRep, app) {
  const s = sc.supported, p = sc.priced, v = sc.positive;
  if (!s.legs) {
    if (!p.legs) return `No ${app} leg has a current book price right now.`;
    if (!v.legs) return `No ${app} leg beats this entry right now (${pl(p.legs, 'priced leg')} checked).`;
    return `${pl(v.legs, 'leg')} ${v.legs === 1 ? 'beats' : 'beat'} this entry, but none can go in ${/^[AEIOU]/.test(app) ? 'an' : 'a'} ${app} slip right now (started, held, or not on the app's standard line).`;
  }
  if (s.games < size) return `A ${size}-pick entry needs ${size} different games; ${pl(s.games, 'game')} ${s.games === 1 ? 'has' : 'have'} a qualifying leg.`
    + (sc.largest_n ? ` The largest entry that can be filled is ${sc.largest_n}-pick.` : '');
  const fill = noRep ? sc.slips_no_repeat : sc.slips_repeat;
  if (typeof fill === 'number' && fill < count) return `${fill} of ${pl(count, 'slip')} can be filled at ${size} picks${noRep ? ' without repeat props' : ''}.`;
  return '';
}
/* the largest entry of this app the legs can fill (the same entry type first); offered as a button, never switched silently */
function fitEntry(d, sc) {
  if (!sc || !sc.largest_n || sc.supported.games >= d.n) return null;
  const es = (d.options.entries || []).filter(e => e.app === d.app && e.n === sc.largest_n);
  return es.find(e => e.entry === d.entry) || es[0] || null;
}
function eligStages(d, sc) {
  const app = esc(appName(d)), p = sc.priced, v = sc.positive, s = sc.supported, many = n => n >= 12 ? ' or more' : '';
  return `<details class="ev-elig"><summary>How this count is made</summary><ol>`
    + `<li>Priced on ${app}: ${pl(p.legs, 'leg')} · ${pl(p.games, 'game')}</li>`
    + `<li>Beat this ${esc(ENTRY[d.entry] || d.entry)} ${esc(d.n)}-pick entry: ${pl(v.legs, 'leg')} · ${pl(v.games, 'game')}</li>`
    + `<li>Can go in a slip (open, the app's standard line, book prices inside the age rule): ${pl(s.legs, 'leg')} · ${pl(s.games, 'game')}</li>`
    + `<li>One leg per game and player: up to ${pl(sc.max_picks, 'pick')} in one slip</li>`
    + `<li>${noRepeats ? `No repeat props: ${pl(sc.slips_no_repeat, 'full slip')}${many(sc.slips_no_repeat)}` : `Repeats allowed: ${pl(sc.slips_repeat, 'different slip')}${many(sc.slips_repeat)}`} at ${esc(d.n)} picks</li></ol></details>`;
}
function eligHtml(d) {
  const sc = eligScope(d);
  if (!sc) return '';
  const short = eligShort(sc, d.n, slipCount, noRepeats, appName(d)), fit = fitEntry(d, sc);
  const fill = noRepeats ? sc.slips_no_repeat : sc.slips_repeat, opt = [1, 2, 4, 8, 12].filter(n => n <= fill).pop();
  const btn = fit ? ` <button class="ev-link" data-ev="fit" data-id="${esc(fit.entry + '-' + fit.n)}">Use ${esc(ENTRY[fit.entry] || fit.entry)} ${esc(fit.n)}-pick</button>`
    : sc.supported.games >= d.n && opt && opt < slipCount ? ` <button class="ev-link" data-ev="fit-count" data-id="${opt}">Ask for ${pl(opt, 'slip')}</button>` : '';
  return `<div class="ev-avail" role="status"><p><b>${esc(availText(sc))}</b>${short ? ' ' + esc(short) : ''}${btn}</p>${eligStages(d, sc)}</div>`;
}
/* audit-ev-1210: one freshness language with Arbitrage and Moneylines (the hub's freshState): prices too old / no qualifying edge
   right now / no games. A page opened without the hub's helper still says the sentence. */
const freshHtml = (kind, o) => C.fresh ? C.fresh(kind, o) : (o.html != null ? o.html : esc(o.detail || ''));
const sourceAt = (d, age) => typeof age === 'number' && Number.isFinite(Date.parse(d.as_of)) ? Date.parse(d.as_of) - age * 1000 : null;
function emptyRows(d, live, aged) {
  const app = appName(d), f = d.freshness || {}, hid = d.hidden || {}, by = hid.by || {};
  if (!d.rows_total) {
    const issues = Object.entries(d.app_status || {}).filter(([s]) => S.f.sport === 'all' || S.f.sport === s);
    if (issues.length && !hid.count) {
      const where = issues.map(([s, state]) => esc(C.SPORTS[s] || s) + (state === 'stale' ? ' prices too old' : ' prices unavailable')).join(' · ');
      return `<b>${esc(app)} · ${where}</b> Refresh prices to check again. Only current app offers qualify for EV slips.`;
    }
    if (by.stale && by.stale === hid.count)
      return freshHtml('stale', {at: sourceAt(d, f.stale_newest_age_s), source: 'book prices', detail: `${pl(by.stale, `${app} leg`)} ${by.stale === 1 ? 'has' : 'have'} only book prices older than their limit.`});
    if ((d.research_lines || []).some(r => r.inventory_only && keep(r) && offerDeadline(r) > nowMs()))
      return `${esc(app)} lines are open for research. No line has enough qualifying book prices for this entry.`;
    if (!hid.count && !d.model_only_total) return freshHtml('no_games', {detail: `No ${app} leg is open for the sports on this page right now.`});
    return null;
  }
  if (!live.length && aged) {
    const ages = d.rows.flatMap(r => (r.sources || []).map(x => x.age_s)).filter(x => typeof x === 'number');
    return freshHtml('stale', {at: sourceAt(d, ages.length ? Math.min(...ages) : null), source: 'book prices', detail: `${pl(aged, `${app} leg`)} had book prices that passed their age limit since the last check.`});
  }
  if (S.f.evOnly && !clientFiltered() && !live.some(r => typeof r.ev === 'number' && r.ev > 0))
    return sinceDoc(d) >= OLD_S ? `No leg beat the entry at that check (${pl(live.length, 'priced leg')} checked).` : freshHtml('none', {at: sourceAt(d, f.newest_age_s), source: 'book prices', detail: `No leg beats the entry right now (${pl(live.length, 'priced leg')} checked).`});
  return null;
}
function generatorHtml() {
  return `<section class="ev-bar" aria-label="Generate EV slips"><label>Slips<select id="ev-slip-count">${[1,2,4,8,12].map(n=>`<option value="${n}"${n===slipCount?' selected':''}>${n===1?'1 slip':n+' slips'}</option>`).join('')}</select></label><label><input type="checkbox" id="ev-no-repeats"${noRepeats?' checked':''}> No repeat props</label>${S.doc?eligHtml(S.doc):''}<button data-ev="generate"${generating||S.loading||S.error||!S.doc?' disabled':''}>${generating?'Checking slips…':'Generate EV slips'}</button><p>Uses this app, entry size, sport and book settings. Only positive-EV standard lines that meet the entry rules; different players and games in each slip.</p><p role="status">${esc(generateMessage)}</p></section>`;
}
/* A separate, read-only shelf when an entry has no positive leg. Never send
   app listings, unmatched prices or model chances to the EV slip builder. */
let browseMarket = '', browseSport = '', browsePage = 0;
const researchSport = k => C.SPORTS[k] || String(k || '').toUpperCase();
function postedPair(q) {
  const units = {decimal:'decimal odds', multiplier:'pick multipliers', chance:'posted chances', ask:'exchange asks'};
  if (!units[q.kind] || ![q.over, q.under].every(x => Number.isFinite(x) && x > 0)) return '';
  const value = x => q.kind === 'ask' ? +(x * 100).toFixed(2) + '¢' :
    q.kind === 'chance' ? pct(x) : q.kind === 'multiplier' ? x + '×' : String(x);
  return `${q.label} · ${units[q.kind]} · Over ${value(q.over)} / Under ${value(q.under)}${q.rule ? ' · ' + q.rule : ''}`;
}
function lineResearch(d, live, model, hasPicks) {
  const now = nowMs(), app = appName(d), seen = new Set();
  const examples = [];
  function include(r, detail, note) {
    if (!keep(r) || !r.stat_label || offerDeadline(r) <= now) return;
    const k = [r.sport, r.player, r.event, r.stat_label, r.period_label, r.line].join('|');
    if (seen.has(k)) return;
    seen.add(k);
    const pair = r.pick_terms;
    const verified = r.app === 'underdog' && r.reference_only && Array.isArray(pair) && pair.length === 2 &&
      pair.every(x => Number.isFinite(x) && x > 0) && pair.some(x => x !== 1) && Date.parse(r.offer_until) > now;
    examples.push({r, detail, note, terms: verified ? 'UD picks · Over ' + pair[0] + '× · Under ' + pair[1] + '×' : ''});
  }
  for (const r of live) {
    if (r.ev > 0) {
      seen.add([r.sport, r.player, r.event, r.stat_label, r.period_label, r.line].join('|'));
      continue;
    }
    if (!S.f.evOnly) continue;
    const term = pickTerm(r);
    include(r, `${side(r.side)} · ${pct(r.p_market)}${r.be != null ? ' vs ' + pct(r.be) : ''}`,
      r.be == null ? [term, 'Entry payout needed'].filter(Boolean).join(' · ') : `${r.books_label || 'Books'} · ${evText(r.ev)} vs base`);
  }
  for (const r of d.research_lines || []) {
    if (!r.reference_only) continue;
    const quotes = (r.comparisons || []).filter(q => Date.parse(q.expires_at) > now);
    if (r.posted_only) {
      const pairs = quotes.filter(q => q.line === r.line).map(postedPair).filter(Boolean);
      if (pairs.length) include(r, pairs[0], pairs[1] || 'Same line · comparison only');
      continue;
    }
    if (!quotes.length && !r.offer_until) continue;
    const exact = quotes.some(q => r.line === q.line);
    include(r, quotes.length ? quotes.map(q => q.label + ' ' + q.line).join(' · ') : app + ' line',
      quotes.length ? (exact ? 'Too few matching sources' : 'Different book line') :
        /fantasy/i.test(r.stat_label) ? 'App scoring rules · no EV' : 'No qualifying book price');
  }
  // A small market sample must not hide the remaining current app lines in
  // search. The two model sides describe one line, so show it once, flat.
  const modelFallback = !hasPicks && !examples.length;
  for (const r of model) {
    if (!modelFallback && !['nba', 'nfl'].includes(r.sport)) continue;
    if (!modelFallback && r.offer_until) {
      include(r, app + ' line', 'No qualifying book price');
      continue;
    }
    if (!modelFallback) continue;
    include(r, `${side(r.side)} · ${pct(shownP(r))}`, 'Grader only · no book price');
  }
  if (!examples.length) return '';
  const sports = new Set(examples.map(x => x.r.sport));
  if (!sports.has(browseSport)) browseSport = '';
  const subset = browseSport ? examples.filter(x => x.r.sport === browseSport) : examples;
  const markets = new Set(subset.map(x => x.r.stat_label));
  // An empty selection means all markets. Keep the requested page on re-render.
  if (browseMarket && !markets.has(browseMarket)) { browseMarket = ''; browsePage = 0; }
  const ordered = [], rest = [], used = new Set();
  for (const x of subset) {
    if (browseMarket && x.r.stat_label !== browseMarket) continue;
    const k = x.r.stat_label;
    (used.has(k) ? rest : ordered).push(x);
    used.add(k);
  }
  const fantasy = ordered.findIndex(x => /fantasy/i.test(x.r.stat_label));
  if (fantasy >= 2) ordered.splice(1, 0, ...ordered.splice(fantasy, 1));
  const pool = ordered.concat(rest), size = 6, last = Math.ceil(pool.length / size) - 1;
  browsePage = Math.max(0, Math.min(last, browsePage));
  const cards = pool.slice(browsePage * size, (browsePage + 1) * size).map(({r, detail, note, terms}) =>
    `<li><div><b>${esc(r.player)}</b><small>${esc(researchSport(r.sport))} · ${esc(r.event || '')}</small></div>`
    + `<div><strong>${esc(r.line)} ${esc(r.stat_label)}</strong><small>${esc(r.period_label || '')} · ${esc(C.when(r.start_utc))}</small>${terms ? '<small>' + esc(terms) + '</small>' : ''}</div>`
    + `<div class="${r.posted_only ? 'ev-posted' : ''}"><b>${esc(detail)}</b><small>${esc(note)}</small></div></li>`).join('');
  const content = `<div class="ev-explore-top"><div><h3>Line research</h3><small>Comparison only · excluded from EV slips</small></div>`
    + `<select id="ev-research-market" aria-label="Research market"><option value="">All markets (${markets.size})</option>`
    + [...markets].sort().map(k => `<option value="${esc(k)}"${k === browseMarket ? ' selected' : ''}>${esc(k)}</option>`).join('')
    + '</select>' + (sports.size > 1 ? '<select id="ev-research-sport" aria-label="Research sport"><option value="">All research sports</option>'
      + [...sports].sort().map(k => `<option value="${esc(k)}"${k === browseSport ? ' selected' : ''}>${esc(researchSport(k))}</option>`).join('') + '</select>' : '')
    + `</div><ol>${cards}</ol>`
    + (last ? `<nav aria-label="Research pages"><button data-ev="browse" data-step="-1"${browsePage ? '' : ' disabled'}>Previous</button>`
      + `<span>${browsePage + 1} / ${last + 1}</span><button data-ev="browse" data-step="1"${browsePage < last ? '' : ' disabled'}>Next</button></nav>` : '');
  const board = examples.some(x => x.r.inventory_only)
    ? '<div class="ev-full"><small>Showing a sample of app lines</small><button data-hub="section" data-id="board">Full board</button></div>' : '';
  return `<section aria-label="Line research" class="ev-explore">${content}${board}</section>`;
}

function priceTools(d, research) {
  const count = autoSlips(d)?.length || 0;
  const buttons = (research ? '<button data-ev="explore">Research</button>' : '')
    + (count ? `<button data-ev="ready" aria-label="View ${pl(count,'ready slip')}">${pl(count,'slip')}</button>` : '');
  return buttons ? `<div class="ev-price-tools">${filtersHtml(d)}${buttons}</div>` : filtersHtml(d);
}
function slipLinks(d) {
  const other = (d.apps || []).find(app => app !== d.app);
  const count = other && !autoSlips(d)?.length ? autoSlips({app:other})?.length : 0;
  const switchApp = count ? `<button data-ev="other-slips" data-id="${esc(other)}">View ${pl(count, appName({app:other}) + ' slip')}</button>` : '';
  return `<div class="ev-jumps">${switchApp}<button data-hub="studio-open" data-id="build">Open slip builder</button>`
    + (C.mtOn ? '<button data-hub="mt-jump">Sportsbook prices</button>' : '') + '</div>';
}

function paintBox() {
  const d = S.doc;
  /* edgetrue-1224: nothing answered yet = one message and nothing to press that cannot work; a failure is told as a failure */
  box.dataset.evState = d ? '' : S.error ? 'failed' : 'loading';
  if (!d) {
    box.innerHTML = head() + (S.error ? `<div class="ev-state ev-fail" role="alert"><p><b>Prices did not load</b>${esc(S.error)}</p><button data-ev="refresh"${S.loading ? ' disabled' : ''}>${S.loading ? 'Trying…' : 'Try again'}</button></div>`
      : S.pending ? '<p class="ev-state" role="status">Prices are busy. Checking again shortly…</p>'
      : '<p class="ev-state" role="status">Checking current prices…</p>');
    return;
  }
  const live = d.rows.filter(r => rowLive(r, d)), aged = d.rows.length - live.length;   /* S2: never a row whose prices passed their limit */
  const sports = (d.sports || []).length, rows = live.filter(r => keep(r) && (!S.f.evOnly || (typeof r.ev === 'number' && r.ev > 0)));
  const model = d.model_only.filter(r => offerDeadline(r) > nowMs() && keep(r)), entries = d.options.entries.filter(e => e.app === d.app);
  const nextKey = JSON.stringify([S.f, d.app, d.entry, d.n]);   /* not as_of: the minute re-read keeps the page a member is on */
  if (nextKey !== pageKey) { pageKey = nextKey; marketPage = modelPage = browsePage = 0; }
  marketPage = Math.min(marketPage, Math.max(0, Math.ceil(rows.length / PAGE_SIZE) - 1));
  modelPage = Math.min(modelPage, Math.max(0, Math.ceil(model.length / PAGE_SIZE) - 1));
  const banner = d.hidden && d.hidden.text ? `<p class="ev-banner" role="status">${esc(d.hidden.text)} Old, one-sided or wide prices never set a chance.</p>` : '';
  const beats = live.filter(r => r.ev > 0).length;
  const apps = `<div class="ev-apps" role="group" aria-label="App">${(d.apps || [d.app]).map(a => `<button data-ev="app" data-id="${a}" aria-pressed="${d.app === a}">${a === 'prizepicks' ? 'PrizePicks' : 'Underdog'} <span class="ev-chip">${a === d.app ? beats : otherBeats(d, a, nowMs())} beat the entry</span></button>`).join('')}</div>`;
  const bar = `<div class="ev-bar"><label>Entry<select id="ev-entry">${entries.map(e => `<option value="${e.entry}-${e.n}"${e.entry === d.entry && e.n === d.n ? ' selected' : ''}>${ENTRY[e.entry] || e.entry} ${e.n}-pick · each leg needs ${pct(e.break_even)} (${odds(Math.round(e.american))})</option>`).join('')}</select></label>`
    + (EVTOP ? '' : findHtml(d)) + `</div>`;
  const told = (S.error ? `<p class="ev-banner ev-err" role="alert">${esc(S.error)} Showing the prices checked at ${esc(C.when(d.as_of))}. Use Refresh to try again.</p>` : '')   // bug #54
    + (S.notice ? `<p class="ev-banner" role="status">${esc(S.notice)}</p>` : '');
  const payout = (d.payout && d.payout.text ? `<p class="ev-banner">Base table only. ${esc(d.payout.text)} Check the final payout in the app before using a slip.</p>` : '');
  const quick = `<div class="ev-quick"><button data-ev="evonly" aria-pressed="${S.f.evOnly}">Only picks that beat the entry</button>${S.f.evOnly ? '<span>Turn off to explore every priced line.</span>' : '<span>All priced lines, including those below break-even.</span>'}</div>`;
  const title = `<h3>Market priced <small>${rows.length} of ${d.rows_total} legs${S.f.evOnly ? ' · only picks that beat the entry' : ''}</small></h3>`;
  const gone = (aged ? `<p class="ev-banner" role="status">${aged} ${aged === 1 ? 'leg is' : 'legs are'} hidden: ${aged === 1 ? 'its' : 'their'} book prices passed their age limit since the last check. Use Refresh for current prices.</p>` : '');
  const short = (rows.length && S.f.evOnly && !clientFiltered() ? (n => n ? `<p class="ev-banner ev-short-note">Not enough eligible legs for this entry: ${esc(n)}</p>` : '')(eligScope(d) ? eligShort(eligScope(d), d.n, 1, false, appName(d)) : shortNote(d)) : '');
  const list = (rows.length ? `<ol class="ev-list"><li class="ev-head" aria-hidden="true"><span>Play</span><span>App leg</span><span>To hit · need ${pct(d.break_even)}</span><span>Edge vs base</span><span>Grader</span><span>Market</span><span></span></li>${rows.slice(marketPage * PAGE_SIZE, (marketPage + 1) * PAGE_SIZE).map(r => rowHtml(r, sports)).join('')}</ol>${pager('market', marketPage, rows.length)}`
      : (x => x ? `<p class="ev-state" role="status" data-ev-none>${x}</p>` : '')(emptyRows(d, live, aged)) || `<p class="ev-state">${d.rows_total ? (S.f.evOnly ? (clientFiltered() ? 'No leg beats the entry right now with these filters.' : 'No leg beats the entry right now.') : 'No priced leg matches these filters.') : d.params.min_books > 1 ? `No pick'em leg has ${d.params.min_books} independent books on its exact line right now.` : 'No pick\'em leg has a current book price right now.'}${S.f.evOnly && d.rows_total ? ' <button class="ev-link" data-ev="evonly">Show every priced leg</button>' : ''}</p>`);
  const rest = `<section aria-label="Model only legs" class="ev-model"><h3>No book price <small>${model.length} legs · no book price to use on this exact line, ranked by Grader's chance</small></h3>`
    + (model.length ? `<button class="ev-link" data-ev="model" aria-expanded="${S.showModel}">${S.showModel ? 'Hide' : 'Show'} legs with no book price</button>${S.showModel ? `<ol class="ev-list ev-list-model"><li class="ev-head" aria-hidden="true"><span>Play</span><span>App leg</span><span>Grader</span><span>Model edge vs base</span><span></span></li>${model.slice(modelPage * PAGE_SIZE, (modelPage + 1) * PAGE_SIZE).map(r => modelRowHtml(r, sports)).join('')}</ol>${pager('model', modelPage, model.length)}` : ''}` : '<p class="ev-state">None right now.</p>')
    + `</section><details class="ev-how"><summary>How this works</summary>${EVTOP ? `<p>${ABOUT()}</p>` : ''}<p>To hit is the books' chance for this side at the app's exact line, with each book's cut taken out (the least favorable of three ways, so the chance is never flattered). A book counts only when it prices this exact line and settles a player who sits out the way the app does; nothing is moved over from another line. Exchange prices count only when buy and sell are within ${Math.round(d.options.max_spread * 100)}¢. Prices older than ${Math.round(d.options.freshness_s.sportsbook / 60)} minutes (exchanges ${Math.round(d.options.freshness_s.exchange / 60)}) are left out. Books that share one price feed count once, and by default a leg needs two independent books. Lower Fewest independent books to 1 to see legs that rest on a single book; they are marked 1 book.</p>`
    + `<p>Edge vs base divides the fair chance by the base table break-even chance and subtracts one. This comparison assumes equal odds on independent picks. It cannot tell you what the finished entry will return. Modified picks, ties and shared games can change the payout. Check the price in the app. Grader shows its own estimate alongside the book prices.</p>`
    + `<p>Payouts: ${esc(d.app_label)} table from ${d.payout_source.source ? `<a href="${esc(d.payout_source.source)}" target="_blank" rel="noopener">its help center</a>` : 'its help center'}, read ${esc(d.payout_source.read_at || '')}. The app's own entry screen is final. Grader links to the app and never places an entry.</p></details>`;
  const research = lineResearch(d, live, model, rows.length > 0);
  const legs = html => `<section aria-label="Market priced legs">${html}</section>` + slipLinks(d) + research;
  const filters = priceTools(d, research);
  box.classList.toggle('ev-top', EVTOP);
  box.innerHTML = head() + apps + bar + (EVTOP
    ? told + chipsHtml(d) + filters + legs(title + list + gone + short + quick) + payout + banner + readyHtml(d) + generatorHtml() + generatedHtml()
    : readyHtml(d) + generatorHtml() + told + payout + filters + chipsHtml(d) + banner + generatedHtml() + legs(quick + title + gone + short + list)) + rest;
  pastWords(d);
}
const ABOUT = () => `Pick'em legs whose chance from the books beats what the entry needs. Pick'em entry EV is per pick on the selected entry${C.mtOn ? '; sportsbook EV (one straight bet, per $100) is listed separately below' : ''}.`;
function head() {
  const d = S.doc;
  if (EVTOP) return `<div class="ev-lean"><div><h2 tabindex="-1">Best prices</h2>${d ? `<small data-ev-at title="${esc(C.when(d.as_of))}">${esc(checkedText(d))}</small>` : ''}</div>`
    + (d ? `<button data-ev="refresh"${S.loading ? ' disabled' : ''}>${S.loading ? 'Checking…' : 'Refresh'}</button>` : '') + '</div>';
  return `<div class="h-section-head ev-headline"><div><span class="h-eyebrow">PICK'EM PRICES</span><h2 tabindex="-1">Best prices</h2><p>${ABOUT()}</p></div>`
    + (d ? `<div class="ev-refresh"><button data-ev="refresh"${S.loading ? ' disabled' : ''}>${S.loading ? 'Checking…' : 'Refresh'}</button><small data-ev-at title="${esc(C.when(d.as_of))}">${esc(checkedText(d))}</small></div>` : '') + '</div>';
}

const CSS = '#u-hub .ev-avail{flex:1 1 100%;margin:0}#u-hub .ev-avail p{margin:0 0 4px}#u-hub .ev-avail b{color:var(--u-text)}'
  + `#u-hub .ev-explore{margin:12px 0 18px;border:1px solid var(--u-line);border-radius:14px;background:var(--u-panel);overflow:hidden}
  #u-hub .ev-explore :is(.ev-explore-top,nav),#u-hub .ev-jumps{display:flex;align-items:center;gap:10px;flex-wrap:wrap;justify-content:space-between}
  #u-hub .ev-jumps{margin-block:10px;justify-content:flex-start;gap:6px}
  #u-hub .ev-full{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:8px 14px;border-top:1px solid var(--u-line)}
  #u-hub .ev-full button{flex:none}
  #u-hub .ev-price-tools{display:flex;flex-wrap:wrap;gap:6px;align-items:flex-start;margin:0 0 8px}
  #u-hub .ev-price-tools .ev-drawer{flex:1 1 110px;min-width:0;margin:0}
  #u-hub .ev-price-tools .ev-drawer[open]{flex-basis:100%}
  #u-hub .ev-price-tools>button{min-height:44px;padding-inline:10px;font-size:13px}
  #u-hub :is(.ev-ready,.ev-explore){scroll-margin-top:76px}
  @media(max-width:370px){
    #u-hub .ev-price-tools>button{padding-inline:7px}
    #u-hub .ev-price-tools .ev-drawer>summary{padding:4px 8px;line-height:16px;font-size:13px}
  }
  #u-hub .ev-jumps button,#u-hub .ev-explore :is(button,select){min-height:44px;min-width:44px;max-width:100%;padding-inline:12px;font-size:13px}
  #u-hub .ev-explore :is(.ev-explore-top,nav){padding:10px 14px}
  #u-hub .ev-explore h3{font-size:17px;margin:0}
  #u-hub .ev-explore small{display:block;margin-top:2px;color:var(--u-muted);font-size:12px;line-height:1.4}
  #u-hub .ev-explore ol{padding:0;margin:0;list-style:none}
  #u-hub .ev-explore li{display:grid;grid-template-columns:1fr 1fr 1.3fr;gap:4px 14px;align-items:center;padding:12px 14px;font-size:14px;line-height:1.35}
  #u-hub .ev-explore :is(li,nav){border-top:1px solid var(--u-line)}
  #u-hub .ev-explore li>div{min-width:0;overflow-wrap:anywhere}
  #u-hub .ev-explore li>div:last-child{text-align:right;font-variant-numeric:tabular-nums}
  #u-hub .ev-explore nav{font-size:13px;color:var(--u-muted)}
  #u-hub .ev-explore .ev-explore-top select{width:auto;min-width:150px;max-width:min(100%,320px)}
  #u-hub .ev-ready,#u-hub .ev-explore{scroll-margin-top:96px}
  @media(max-width:719px){
    #u-hub .ev-jumps button{flex:auto;padding-inline:7px}
    #u-hub .ev-explore .ev-explore-top select{max-width:100%;width:100%;font-size:16px}
    #u-hub .ev-explore li{grid-template-columns:minmax(0,1fr) minmax(0,1fr);align-items:start}
    #u-hub .ev-explore li>div:nth-child(2){text-align:right}
    #u-hub .ev-explore li>div:last-child{grid-column:1/-1;display:flex;align-items:baseline;justify-content:space-between;gap:6px;text-align:left;font-size:13px}
    #u-hub .ev-explore li>div:last-child small{text-align:right}
    #u-hub .ev-explore li>div.ev-posted:last-child{display:block}
    #u-hub .ev-explore li>div.ev-posted:last-child small{text-align:left}
  }`
  + '#u-hub .ev-avail .ev-link{min-height:44px;margin-left:6px}#u-hub .ev-elig{font-size:12px;color:var(--u-muted)}#u-hub .ev-elig summary{min-height:44px;cursor:pointer}'
  + '#u-hub .ev-elig ol{margin:4px 0 0;padding-left:18px}#u-hub .ev-gen-state{margin:6px 0 4px;font-size:12px;color:var(--u-muted)}#u-hub .ev-gen-state.is-expired{color:var(--u-text)}#u-hub .ev-gen-state b{display:block}'
  + '#u-hub .ev-gen-state button{min-height:44px;margin-top:6px}#u-hub .ev-generated-card.is-expired ol{opacity:.6}'
  + '#u-hub .ev-short p{margin:4px 0 0}#u-hub .ev-short b,#u-hub .ev-state>b{color:var(--u-text)}'
  + '#u-hub .ev-ready{margin:0 0 16px}#u-hub .ev-ready-head p{color:var(--u-muted);font-size:13px;margin:0 0 10px}'
  + '#u-hub .ev-ready-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(280px,100%),1fr));gap:12px}'
  + '#u-hub .ev-ready-card{border:1px solid var(--u-line);border-radius:10px;padding:14px;min-width:0;background:var(--u-panel)}'
  + '#u-hub .ev-ready-card h4{margin:0;font-size:15px}#u-hub .ev-ready-top small{display:block;color:var(--u-muted);font-size:12px}'
  + '#u-hub .ev-ready-card ol{list-style:none;margin:8px 0 0;padding:0}#u-hub .ev-ready-card li{padding:9px 0;border-top:1px solid var(--u-line);overflow-wrap:anywhere}'
  + '#u-hub .ev-ready-card li>*{display:block}#u-hub .ev-ready-card li small{color:var(--u-muted);font-size:12px}#u-hub .ev-ready-num b.is-pos{color:var(--u-good,#16a34a)}'
  + '#u-hub .ev-ready-foot{display:flex;flex-wrap:wrap;gap:8px;padding-top:10px}#u-hub .ev-ready-foot button{min-height:44px;flex:1 1 auto}'
  + '#u-hub .ev-ready-card p[role=status]{margin:6px 0 0;font-size:12px;color:var(--u-muted)}#u-hub .ev-ready-card p[role=status]:empty{display:none}'
  + '#u-hub .ev-generated-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(280px,100%),1fr));gap:16px}#u-hub .ev-generated-card{border:1px solid var(--u-line);border-radius:10px;padding:16px;min-width:0}#u-hub .ev-generated-card li{padding:12px 0;border-bottom:1px solid var(--u-line);overflow-wrap:anywhere}#u-hub .ev-generated-card li>*{display:block}#u-hub .ev-generated-card footer{display:flex;flex-wrap:wrap;gap:8px;padding-top:12px}#u-hub .ev-generated-card button{min-height:44px}'
  + '#u-hub .ev-pages{display:flex;align-items:center;justify-content:center;gap:16px;padding:16px 0}#u-hub .ev-pages button{min-height:44px;padding:8px 16px}#u-hub .ev-pages button:disabled{opacity:.45}'
  + '#u-hub .ev-wrap{max-width:1180px}#u-hub .ev-headline{display:flex;justify-content:space-between;gap:12px;align-items:flex-start}'
  + '#u-hub .ev-refresh{display:flex;flex-direction:column;align-items:flex-end;gap:4px}#u-hub .ev-refresh small{color:var(--u-muted)}'
  + '#u-hub .ev-apps{display:flex;gap:8px;flex-wrap:wrap;margin:8px 0 10px}#u-hub .ev-apps button{min-height:44px;display:inline-flex;align-items:center;gap:8px}'
  + '#u-hub .ev-apps button[aria-pressed="true"]{border-color:var(--u-accent,#3b82f6);box-shadow:inset 0 0 0 1px var(--u-accent,#3b82f6)}'
  + '#u-hub .ev-chip{font-size:12px;padding:1px 7px;border-radius:999px;background:var(--u-panel-2,rgba(127,127,127,.15))}'
  + '#u-hub .ev-bar button{min-height:44px}#u-hub .ev-bar{display:flex;flex-wrap:wrap;gap:10px;align-items:end;margin:0 0 10px}#u-hub .ev-bar label,#u-hub .ev-grid label{display:flex;flex-direction:column;gap:3px;font-size:12px;color:var(--u-muted)}'
  + '#u-hub .ev-bar select,#u-hub .ev-bar input,#u-hub .ev-grid select,#u-hub .ev-grid input{min-height:44px;max-width:100%}#u-hub .ev-search{flex:1 1 200px}'
  + '#u-hub .ev-drawer{border:1px solid var(--u-line);border-radius:9px;background:var(--u-panel);margin:0 0 12px}#u-hub .ev-drawer summary{min-height:44px;display:flex;align-items:center;padding:0 12px;cursor:pointer;font-weight:600}'
  + '#u-hub .ev-drawer-body{padding:4px 12px 12px}#u-hub .ev-quick{display:flex;flex-wrap:wrap;gap:6px;margin:0 0 10px}#u-hub .ev-quick button{min-height:44px}'
  + '#u-hub .ev-quick button[aria-pressed="true"]{border-color:var(--u-accent,#3b82f6);background:rgba(59,130,246,.18);box-shadow:inset 0 0 0 1px var(--u-accent,#3b82f6);font-weight:600}'
  + '#u-hub .ev-chips{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin:0 0 12px}#u-hub .ev-chips>span{font-size:12px;color:var(--u-muted)}'
  + '#u-hub .ev-chip-on{min-height:44px;border-radius:999px;padding:0 12px;border:1px solid var(--u-accent,#3b82f6);background:rgba(59,130,246,.12)}'
  + '#u-hub .ev-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:10px}#u-hub .ev-req,#u-hub .ev-weights{border:0;padding:0;margin:10px 0 0;display:flex;flex-wrap:wrap;gap:6px 14px}'
  + '#u-hub .ev-req legend,#u-hub .ev-weights legend{font-size:12px;color:var(--u-muted);margin-bottom:4px}#u-hub .ev-req label{min-height:44px;display:inline-flex;align-items:center;gap:6px}'
  + '#u-hub [data-ev="advanced"],#u-hub [data-ev="sportsbook-pricing"],#u-hub .ev-weights select{min-height:44px}#u-hub [data-ev="advanced"]{margin-top:12px}#u-hub .ev-weights label{display:grid;gap:4px}#u-hub #ev-fair-settings{padding:12px 0 0;max-width:62ch}#u-hub #ev-fair-settings[hidden]{display:none}#u-hub #ev-fair-settings p{font-size:13px;color:var(--u-muted);line-height:1.5}'
  + '#u-hub .ev-drawer-foot{display:flex;gap:8px;align-items:center;margin-top:12px;flex-wrap:wrap}#u-hub .ev-drawer-foot span{color:var(--u-muted);font-size:12px}'
  + '#u-hub .ev-banner{padding:10px 12px;border-radius:8px;border:1px solid var(--u-line);background:var(--u-panel);margin:0 0 12px}#u-hub .ev-err{border-color:var(--u-warn,#d97706)}'
  + '#u-hub .ev-wrap h3{font-size:16px;margin:14px 0 6px}#u-hub .ev-wrap h3 small{font-weight:400;color:var(--u-muted);font-size:12px;margin-left:6px}'
  + '#u-hub .ev-list{list-style:none;margin:0;padding:0;border:1px solid var(--u-line);border-radius:9px;overflow:hidden}'
  + '#u-hub .ev-row,#u-hub .ev-head{display:grid;grid-template-columns:minmax(180px,2.2fr) 1fr 1fr .8fr .8fr 1fr 92px;gap:10px;align-items:center;padding:9px 12px;border-top:1px solid var(--u-line)}'
  + '#u-hub .ev-list-model .ev-row,#u-hub .ev-list-model .ev-head{grid-template-columns:minmax(180px,2.2fr) 1fr 1.2fr 1fr 92px}'
  + '#u-hub .ev-head{border-top:0;font-size:12px;color:var(--u-muted);background:var(--u-panel)}#u-hub .ev-cell small{display:block;color:var(--u-muted);font-size:12px}'
  + '#u-hub .ev-play b{display:block}#u-hub .ev-ev.is-pos b{color:var(--u-good,#16a34a)}#u-hub .ev-ev.is-neg b{color:var(--u-muted)}#u-hub .ev-na{color:var(--u-muted);font-size:12px}'
  + '#u-hub .ev-books,#u-hub .ev-add,#u-hub .ev-refresh button,#u-hub .ev-drawer-foot button{min-height:44px}#u-hub .ev-badge{display:inline-block;font-size:11px;padding:1px 6px;border-radius:999px;border:1px solid var(--u-line);color:var(--u-muted)}'
  + '#u-hub .ev-src{grid-column:1/-1;overflow-x:auto}#u-hub .ev-src table{width:100%;border-collapse:collapse;font-size:13px}#u-hub .ev-src th,#u-hub .ev-src td{text-align:left;padding:4px 6px;border-top:1px solid var(--u-line)}'
  + '#u-hub .ev-src .ev-num{white-space:nowrap}#u-hub .ev-left{margin:8px 0 2px;font-size:12px;color:var(--u-muted)}#u-hub .ev-left-list{margin:0;padding-left:18px;font-size:12px;color:var(--u-muted)}'
  + '#u-hub .ev-state{color:var(--u-muted)}#u-hub .ev-fail{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:12px 12px 12px 16px;border:1px solid var(--u-line);border-radius:12px;background:var(--u-panel)}'
  + '#u-hub .ev-fail p{margin:0;font-size:14px;line-height:1.4}#u-hub .ev-fail b{display:block;font-weight:600}#u-hub .ev-fail button{flex:none;min-height:44px;padding:0 16px}'
  + '#u-hub #hub-ev-body[data-ev-state="loading"]+#hub-ev-priced .h-market-tools[data-pg-state="loading"],#u-hub #hub-ev-body[data-ev-state="failed"]+#hub-ev-priced .h-market-tools:is([data-pg-state="loading"],[data-pg-state="failed"]){display:none}'
  + '#u-hub .ev-link{background:none;border:0;padding:0 4px;min-height:44px;color:var(--u-accent,#3b82f6);text-decoration:underline;cursor:pointer}'
  + '#u-hub .ev-how{margin:16px 0}#u-hub .ev-how summary{min-height:44px;display:flex;align-items:center;cursor:pointer;font-weight:600}#u-hub .ev-how p{color:var(--u-muted)}'
  + '#u-hub #hub-ev-body .h-eyebrow{font-size:11px;color:var(--u-muted)}#u-hub .ev-elig summary{display:flex;align-items:center}'
  /* evtop: the head is one row, the entry stands above its picks, the words come after them */
  + '#u-hub .ev-lean{display:flex;flex-direction:row;align-items:center;justify-content:space-between;gap:12px;margin:0 0 8px}#u-hub .ev-lean h2{margin:0;font-size:20px;line-height:24px}#u-hub .ev-lean small{color:var(--u-muted);font-size:12.5px}#u-hub .ev-lean button{min-height:44px;padding:0 14px;flex:none}'
  + '#u-hub .ev-top .ev-apps{margin:0 0 8px}#u-hub .ev-top .ev-list{margin:0 0 10px}#u-hub .ev-top .ev-apps button{flex:0 1 260px;justify-content:space-between;padding:0 14px}#u-hub .ev-top .ev-bar{margin:0 0 8px}#u-hub .ev-top .ev-drawer{margin:0 0 8px}#u-hub .ev-top .ev-drawer .ev-bar{padding-bottom:4px}#u-hub .ev-top .ev-quick{margin:10px 0;align-items:center}'
  + '@media(max-width:719px){#u-hub .ev-head{display:none}#u-hub .ev-row,#u-hub .ev-list-model .ev-row{grid-template-columns:1fr 1fr;gap:6px 12px}'
  + '#u-hub .ev-play{grid-column:1/-1}#u-hub .ev-cell[data-label]:not(.ev-play)::before{content:attr(data-label);display:block;font-size:11px;color:var(--u-muted)}'
  + '#u-hub .ev-act{grid-column:1/-1}#u-hub .ev-act .ev-add{width:100%}#u-hub .ev-headline{flex-direction:column}#u-hub .ev-refresh{align-items:flex-start}#u-hub .ev-top .ev-apps button{flex:1 1 0;min-width:0;flex-direction:column;align-items:flex-start;justify-content:center;gap:1px;min-height:48px;padding:4px 14px}#u-hub .ev-top .ev-apps .ev-chip{padding:0!important;background:none!important;color:inherit!important;opacity:.8}#u-hub .ev-bar>label{flex:1 1 100%}}';

function onClick(e) {
  const b = e.target.closest('[data-ev]'); if (!b || !box.contains(b) || b.disabled) return;
  const id = b.dataset.id, a = b.dataset.ev;
  if (a === 'browse') { browsePage = Math.max(0, browsePage + Number(b.dataset.step)); return render(); }
  if (a === 'other-slips') {
    if (!autoSlips({app:id})?.length) return render();
    S.p.app = id; S.p.entry = ''; S.p.n = 0;
    return fetchDoc().then(() => {
      if (onScreen() && S.doc?.app === id) box.querySelector('[data-ev=ready]')?.click();
    });
  }
  if (a === 'ready' || a === 'explore') {
    const el = box.querySelector(a === 'ready' ? '.ev-ready' : '.ev-explore');
    el?.scrollIntoView({block:'start'});
    el?.querySelector('select,button')?.focus({preventScroll:true}); return;
  }
  if (a === 'advanced') { S.drawer = true; S.advanced = !S.advanced; return render(); }
  if (a === 'sportsbook-pricing' && C.mtOn) return window.ScoutPricing?.openValue?.();
  if (a === 'page') { const step = Number(b.dataset.step); if (b.dataset.kind === 'market') marketPage = Math.max(0, marketPage + step); else modelPage = Math.max(0, modelPage + step); return render(); }
  if (a === 'auto-add' || a === 'auto-copy' || a === 'auto-open') return autoAct(a, id);
  if (a === 'copy-generated' || a === 'open-generated') {
    const batch=generatedBatch, idx=Number(id), slip=batch?.slips[idx];if(!slip||draftBusy)return;
    const selected=S.p.app, evQuery=batch.options?.evQuery;
    const sameBatch=()=>generatedBatch===batch&&generatedBatch?.slips[idx]===slip;
    const exp=slipExpiry(slip,S.doc);
    let until=exp??Infinity;
    const usable=()=>sameBatch()&&onScreen()&&selected===S.p.app&&nowMs()<until;
    if(exp!=null&&exp<=nowMs()){draftMessage='The book prices behind this slip are too old. Generate again for current prices.';return render();}
    draftBusy=true;draftMessage='Checking current book prices and offers…';render();
    Promise.resolve().then(async()=>{
      until=Math.min(until,await recheckPrices(slip,evQuery));
      if(!usable())return;
      await C.checkEV(slip);
      if(!usable())return;
      if(a==='open-generated'){const res=await C.openEV(slip,usable);if(res&&sameBatch())draftMessage='Current offers checked. Review the app before submitting.';}
      else {
        const text=[`${slip.platform==='prizepicks'?'PrizePicks':'Underdog'} ${slip.entry_type} · ${slip.legs.length} picks`,
          ...slip.legs.map(l=>`${l.player}: ${side(l.side)} ${l.line} ${l.stat_label} · ${l.period_label} · ${l.event_label}`)].join('\n');
        await navigator.clipboard.writeText(text);if(sameBatch())draftMessage='Rechecked and copied. No entry has been placed.';
      }
    }).catch(e=>{if(sameBatch())draftMessage=e.doc?.error||e.message||'Could not verify this slip. Generate again.';})
      .finally(()=>{
        if(sameBatch()&&draftMessage==='Checking current book prices and offers…')
          draftMessage=nowMs()>=until?'A price expired during the check. Generate a fresh batch.':'Check this slip again to continue.';
        draftBusy=false;render();
      });return;
  }
  if (a === 'generate') {
    if (generating || draftBusy || S.loading || !S.doc) return;
    generating=true;generatedBatch=null;draftMessage='';generateMessage='Reading current offers and entry rules…';render();
    const sports=S.f.sport==='all'?S.doc.sports:[S.f.sport];
    const {app,entry,n}=S.doc, requested=query(), sport=S.f.sport;
    Promise.resolve(C.generateEV({platform:app,entryType:entry,size:n,count:slipCount,
      sports,noRepeatProps:noRepeats,evQuery:requested})).then(batch=>{
        if(query()!==requested||S.f.sport!==sport)throw new Error('Your filters changed. Generate a slip for the current view.');
        if(!batch?.slips?.length||batch.slips.some(s=>s.platform!==app||s.entry_type!==entry||s.legs?.length!==n||s.legs.some(l=>l.book!==app||!sports.includes(l.sport))))
          throw new Error('The slip does not match this entry. Refresh and generate again.');
        generatedBatch=batch;
        generateMessage=(batch.slips.length===1?'1 slip':batch.slips.length+' slips')+' generated below.';
      })
      .catch(e=>{generateMessage=e.message||'Could not verify current offers. Try again.';const n=eligScope(S.doc)?'':shortNote(S.doc,sports);if(n)generateMessage+=' '+n;})
      .finally(()=>{generating=false;render();});return;
  }
  if (a === 'fit') { const [en, n] = String(id).split('-'); S.p.entry = en; S.p.n = Number(n); generateMessage = ''; return fetchDoc(); }
  if (a === 'fit-count') { slipCount = Number(id); generateMessage = ''; return render(); }
  if (a === 'refresh') {
    /* nothing loaded: one box and one button for both parts of the page, so the button asks for both (the hub's own Refresh, its guards) */
    if (!S.doc) document.querySelector('#hub-ev-priced .h-market-tools[data-pg-state="failed"] [data-hub="refresh-markets"]')?.click();
    return fetchDoc();
  }
  if (a === 'app' && id !== S.p.app) { S.p.app = id; S.p.entry = ''; S.p.n = 0; return fetchDoc();   /* the server opens each app on the entry that needs the lowest chance */ }
  if (a === 'books') { S.open.has(id) ? S.open.delete(id) : S.open.add(id); return render(); }
  if (a === 'model') { S.showModel = !S.showModel; return render(); }
  if (a === 'evonly') { S.f.evOnly = !S.f.evOnly; return render(); }
  if (a === 'quick') {                     /* T4: each is a toggle - a second press turns it off, and the button shows it is on */
    if (id === 'sharp') { const on = S.p.preset !== 'sharp'; S.p.preset = on ? 'sharp' : 'equal'; S.p.min_books = on ? Math.max(2, S.p.min_books) : 2; S.drawer = true; return fetchDoc(); }
    if (id !== 'favorites' && id !== 'longshots') return;
    S.f.quick = S.f.quick === id ? '' : id; S.drawer = true; return render();
  }
  if (a === 'unchip') {
    const [k, v] = String(id).split(/:(.*)/), D = DEF_P(), F = DEF_F();
    S.notice = '';
    if (k === 'req') { S.p.req = S.p.req.filter(x => x !== v); return fetchDoc(); }
    if (k === 'quick' && v === 'sharp') { S.p.preset = 'equal'; S.p.min_books = 2; return fetchDoc(); }
    if (k === 'preset') { S.p.preset = D.preset; S.p.w = {}; return fetchDoc(); }
    if (['method', 'min_books', 'min_liq', 'max_width'].includes(k)) { S.p[k] = D[k]; return fetchDoc(); }
    if (k === 'quick') { S.f.quick = ''; return render(); }
    if (['sport', 'market', 'q', 'lo', 'hi'].includes(k)) { S.f[k] = F[k]; return render(); }
    return;
  }
  if (a === 'clearall') { S.notice = ''; const keepEv = S.f.evOnly; Object.assign(S.p, DEF_P()); S.f = Object.assign(DEF_F(), {evOnly: keepEv}); return fetchDoc(); }
  if (a === 'save') {
    const m = box.querySelector('#ev-saved'), IN_APP = document.documentElement.hasAttribute('data-app-feel');
    if (S.loading || JSON.stringify(S.p) !== JSON.stringify(S.docP)) { if (m) m.textContent = 'Wait for the prices to load, then save.'; return; }
    if (filtersHideAll(S.doc)) { if (m) m.textContent = 'This view shows no legs right now, so it was not saved.'; return; }
    let ok = true; try { localStorage.setItem(KEY, JSON.stringify({v: VIEW_V, p: S.p, f: S.f})); } catch (err) { ok = false; }
    if (m) m.textContent = ok ? (IN_APP ? 'Saved on this phone.' : 'Saved in this browser.') : IN_APP ? 'It could not be saved on this phone.' : 'This browser does not allow saving.'; return;
  }
  if (a === 'reset') {
    try { localStorage.removeItem(KEY); } catch (err) { /* storage blocked */ }
    Object.assign(S.p, DEF_P()); S.f = DEF_F(); S.notice = '';
    return fetchDoc();
  }
  if (a === 'add') {
    const r = [...S.doc.rows, ...S.doc.model_only].find(x => x.key === id && x.side === b.dataset.side);
    if (!r || !rowLive(r, S.doc)) return render();
    return C.addLeg(id, b.dataset.side, r);
  }
}
function onChange(e) {
  const t = e.target, id = t.id || '';
  if(id==='ev-slip-count'){slipCount=Number(t.value);return render();}
  if(id==='ev-no-repeats'){noRepeats=t.checked;return render();}
  if (t.dataset.evReq) {
    const b = t.dataset.evReq;
    S.p.req = t.checked ? [...new Set([...S.p.req, b])].slice(0, 2) : S.p.req.filter(x => x !== b);
    if (t.checked && S.p.preset !== 'custom' && S.p.w[b] === 0) S.p.w[b] = 1;
    S.drawer = true; return fetchDoc();
  }
  if (id === 'ev-entry') { const [en, n] = t.value.split('-'); S.p.entry = en; S.p.n = Number(n); return fetchDoc(); }
  if (id === 'ev-sport') { S.f.sport = t.value; S.f.market = ''; browseMarket = browseSport = ''; return render(); }
  if (id === 'ev-market') { S.f.market = t.value; browseMarket = ''; return render(); }
  if (id === 'ev-research-market') { browseMarket = t.value; browsePage = 0; return render(); }
  if (id === 'ev-research-sport') { browseSport = t.value; browseMarket = ''; browsePage = 0; return render(); }
  if (id === 'ev-lo' || id === 'ev-hi') { S.f[id.slice(3)] = t.value; S.drawer = true; return render(); }
  if (id.startsWith('ev-w-')) { S.p.w[id.slice(5)] = Number(t.value); S.drawer = true; return fetchDoc(); }
  const k = id.slice(3);
  if (['preset', 'method', 'min_books', 'min_liq', 'max_width'].includes(k)) { S.p[k] = ['min_books', 'min_liq', 'max_width'].includes(k) ? Number(t.value) : t.value; S.drawer = true; return fetchDoc(); }
}
function onInput(e) {
  if (e.target.id !== 'ev-q') return;
  S.f.q = e.target.value; const pos = e.target.selectionStart; render();
  const q = box.querySelector('#ev-q'); if (q) { q.focus({preventScroll: true}); try { q.setSelectionRange(pos, pos); } catch (err) { /* type=search */ } }
}

function resumePrices() {
  if (!onScreen()) return;
  if (!S.loading && (!S.doc || nowMs() - Date.parse(S.doc.as_of) > AUTO_MS)) fetchDoc();
  else render();  // A request may have finished while the section was closed.
  if (C.autoOn && !A.loading && (!A.doc || nowMs() - Date.parse(A.doc.as_of) > AUTO_MS)) fetchAuto();
}

/* ctx: {api, esc, when, SPORTS, addLeg(key, side)} from the hub. paint() is called each time the #/ev section opens. */
export function paint(el, ctx) {
  C = ctx;
  if (box !== el) {
    box = el; box.classList.add('ev-wrap');
    if (!document.getElementById('hub-ev-style')) document.head.insertAdjacentHTML('beforeend', `<style id="hub-ev-style">${CSS}</style>`);
    box.addEventListener('click', onClick); box.addEventListener('change', onChange); box.addEventListener('input', onInput);
    box.addEventListener('toggle', e => { if (e.target.classList?.contains('ev-drawer')) S.drawer = e.target.open; }, true);
    /* owner point 6 (2026-11-30): Refresh from the new-version notice (web/scout-build.js) brings back the filters in use, saved
       or not; the saved view (KEY) is never written here */
    const sb = window.scoutBuild, d = sb && sb.takeDraft('ev.view');
    if (d && d.p && typeof d.p === 'object' && d.f && typeof d.f === 'object') { Object.assign(S.p, d.p); Object.assign(S.f, d.f); } else load();
    if (sb && !S.draftHook) { S.draftHook = true; sb.onBeforeRefresh(save => save('ev.view', {p: S.p, f: S.f})); }
  }
  resumePrices();
  if (!autoTimer) {
    autoTimer = setInterval(tick, AUTO_MS);
    setInterval(stamp, 15000);
    document.addEventListener('visibilitychange', () => { if (!typing() && !generating && !draftBusy) resumePrices(); else if (unpainted) render(); else stamp(); });
  }
}
