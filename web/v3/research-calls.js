/* Past calls are scoped to the exact selected offer, independent of trial
   lines and split estimates. Private picks never enter the archive cache. */
(function () {
  'use strict';
  const V = window.ScoutV3;
  if (!V) return;
  const state = new WeakMap();
  // A member switch can precede the next /mine response. A receipt object
  // already seen under one session must never be shown under another.
  const owners = new WeakMap();
  const e = value => V.esc(String(value ?? ''));
  const list = value => Array.isArray(value) ? value : [];
  const txt = value => typeof value === 'string' ? value.trim() : '';
  const num = Number.isFinite;
  const fmt = v => num(v) ? String(+v.toFixed(3)) : '—';
  const pct = v => (100 * v).toFixed(1) + '%';
  const word = side => side === 'over' ? 'Over' : side === 'under' ? 'Under' : '';
  const outcome = (side, line, actual) => actual === line ? 'push' : (actual > line) === (side === 'over') ? 'hit' : 'miss';
  const resultWord = status => ({hit:'Hit', miss:'Miss', push:'Push', void:'Void', pending:'Pending'})[status];
  const date = new Intl.DateTimeFormat(undefined,{month:'short',day:'numeric',year:'numeric'});
  const when = value => /^\d{4}-\d\d-\d\d[T ]\d\d:\d\d.*(?:Z|[+-]\d\d:\d\d)$/.test(txt(value)) ? Date.parse(value) : NaN;
  const integer = v => Number.isSafeInteger(v) && v >= 0;
  const id = v => (typeof v === 'string' || Number.isSafeInteger(v)) && /^[1-9][0-9]{0,17}$/.test(String(v)) ? String(v) : '';
  const hltv = v => /^hltv[-:]([1-9][0-9]{0,17})$/.exec(txt(v))?.[1] || '';
  const source = row => (txt(row?.player_source) || txt(row?.source)).toLowerCase();
  const scopes = {map1:'1', maps12:'12', maps13:'123'};
  const scope = r => r.sport === 'cs2' ? scopes[r.market.period] : r.market.period;
  const variant = r => txt(r.market.line_type) || 'standard';
  const now = ctx => ctx.header.now?.() ?? Date.now();
  const title = ctx => [ctx.r.offer.platform_label || ctx.r.offer.platform, variant(ctx.r) !== 'standard' ? variant(ctx.r) : '',
    word(ctx.side), globalThis.scoutNames?.statName?.(ctx.r) || ctx.r.market.stat_label, ctx.r.market.period_label].filter(Boolean).join(' · ');
  const identity = (r, side) => JSON.stringify([r.sport, r.player.id, r.event.id, r.event.start_utc, r.market.stat,
    r.market.period, variant(r), r.offer.platform, r.offer.offer_id, r.offer.revision, r.offer.line, side]);
  let serial = 0;

  function supports({r,header,side}) {
    if (!header.member || !word(side) || !r.event?.id || !num(when(r.event.start_utc)) || !r.market?.stat
        || !scope(r) || !r.offer?.platform || !r.offer.offer_id || !r.player?.id || !r.player.key) return false;
    if (r.sport === 'cs2') return !!id(r.player.id) && ['kills','hs'].includes(r.market.stat);
    // These adapters freeze the provider's player key in the receipt's nick
    // column. Other adapters can store literal display names there instead.
    return ['nba','nfl'].includes(r.sport) && new RegExp('^' + r.sport + ':player:espn:[1-9][0-9]*$').test(r.player.id)
      && r.player.key === r.player.id.replace(/[^a-z0-9]/g,'');
  }
  function enabled(ctx) {
    const f = ctx.header.features?.archive_1220;
    return ctx.r.sport === 'cs2' && list(f?.sports).includes('cs2') && list(f?.tabs).includes('calls')
      && typeof ctx.header.api === 'function';
  }
  function publicCall(ctx, row, until) {
    const {r,side} = ctx;
    if (!row || source(row) !== 'hltv' || id(row.player_id) !== id(r.player.id)
        || row.stat !== r.market.stat || row.scope !== scope(r) || row.book !== r.offer.platform
        || row.line_type !== variant(r) || row.call?.side !== side
        || !num(row.line) || row.line < 0 || !integer(row.actual) || typeof row.counted !== 'boolean'
        || !num(row.call.p) || row.call.p < .5 || row.call.p > 1) return null;
    const event = hltv(row.match), t = when(row.start), at = when(row.logged_at || row.logged);
    if (!event || event === hltv(r.event.id) || !(at < t && t < until)) return null;
    const status = outcome(side,row.line,row.actual);
    if (row.result !== (status === 'push' ? 'push' : row.actual > row.line ? 'over' : 'under')
        || (status === 'push' ? row.grader_side_won != null : row.grader_side_won !== (status === 'hit'))) return null;
    // A label reconstructed today from the old probability is not a saved grade.
    const grade = row.call.grade_saved === true && row.counted ? txt(row.call.grade) || txt(row.call.letter) : '';
    return {event, t, at, side, line:row.line, actual:row.actual, opponent:txt(row.opponent),
      p:row.call.p, grade:/^[AB][+-]?$/.test(grade) ? grade : '', status, counted:row.counted,
      pick:id(row.pick_id), forecast:id(row.forecast_id)};
  }
  function verify(ctx, reply) {
    if (reply?.version !== 'arch-1' || reply.tab !== 'calls' || reply.sport !== 'cs2'
        || id(reply.player?.id) !== id(ctx.r.player.id) || !Array.isArray(reply.calls)) return null;
    const until = Math.min(now(ctx),when(ctx.r.event.start_utc));
    const events = new Map();
    for (const row of reply.calls) {
      const call = publicCall(ctx,row,until);
      if (!call) continue;
      // Multiple candidate calls on one match are never resolved by time,
      // by outcome, or by whichever line happens to look most favorable.
      events.set(call.event,events.has(call.event) ? null : call);
    }
    return {rows:[...events.values()].filter(Boolean),
      partial:!!(reply.trimmed_for_size || reply.trimmed > 0 || reply.total > reply.calls.length || reply.complete === false)};
  }

  function receipt(ctx, raw, calls, until) {
    const {r,side} = ctx;
    if (!raw || !txt(raw.id) || raw.sport !== r.sport || raw.platform !== r.offer.platform || raw.line_type !== variant(r)
        || raw.side !== side || raw.prop !== r.market.stat || raw.scope !== scope(r) || !num(raw.line)
        || (raw.member != null && raw.member !== ctx.header.member) || (raw.player_id != null && String(raw.player_id) !== String(r.player.id))
        || !['hit','miss','push','void','pending'].includes(raw.status)) return null;
    const at = when(raw.tracked_at), t = when(raw.start_utc);
    if (!(at < t && t < until)) return null;
    const scored = ['hit','miss','push'].includes(raw.status);
    if (scored && (!num(raw.final) || outcome(side,raw.line,raw.final) !== raw.status)) return null;
    let event;
    if (r.sport === 'cs2') {
      if (raw.line < 0 || (scored && !integer(raw.final))) return null;
      const forecast = id(raw.forecast_id), pick = id(raw.pick_id);
      const linked = calls.filter(c => {
        if (c.t !== t || c.line !== raw.line || (scored && c.actual !== raw.final)) return false;
        if (forecast && c.forecast && c.forecast !== forecast) return false;
        if (pick && c.pick && c.pick !== pick) return false;
        return (forecast && c.forecast === forecast) || (pick && c.pick === pick);
      });
      if (linked.length !== 1) return null;
      event = linked[0].event;
      const match = hltv(raw.match_slug);
      if (match && event !== match) return null;
    } else {
      if (raw.nick !== r.player.key || !new RegExp('^' + r.sport + ':espn:[1-9][0-9]*$').test(txt(raw.match_slug))) return null;
      event = raw.match_slug;
      if (event === r.event.id) return null;
    }
    return {event, t, at, side, line:raw.line, opponent:txt(raw.opponent), status:raw.status,
      actual:scored ? raw.final : null, corrected:raw.corrected === true};
  }
  function receipts(ctx, calls) {
    let input;
    if (typeof ctx.header.mineMember==='function' && ctx.header.mineMember()!==ctx.header.member) return [];
    try { input = list(ctx.header.mine?.()); } catch (_) { return []; }
    const until = Math.min(now(ctx),when(ctx.r.event.start_utc)), seen = new Set(), data = [];
    for (const item of input) {
      if (!item || typeof item !== 'object' || (owners.has(item) && owners.get(item) !== ctx.header.member)) continue;
      owners.set(item,ctx.header.member);
      const pick = receipt(ctx,item,calls,until);
      if (!pick || seen.has(item.id)) continue;
      seen.add(item.id); data.push(pick);
    }
    return data;
  }

  const button = (command, label, attrs='') => '<button type="button" data-rc-action="' + command + '" ' + attrs + '>' + label + '</button>';
  const sideLine = row => word(row.side) + ' ' + fmt(row.line);
  const priceLabel = row => row.grade ? 'Grade ' + row.grade : row.counted ? 'Record call' : 'Estimate';
  const square = (label,value) => '<div><b>' + e(value) + '</b><small>' + e(label) + '</small></div>';
  function summary(s) {
    // No player-wide summary here. The server can return many apps, periods,
    // alternate offers and sides; calculate only from the selected subset.
    if (!s.archive || s.archive.partial) return '';
    const counted = s.archive.rows.filter(c => c.counted), settled = counted.filter(c => c.status !== 'push');
    const n = settled.length;
    if (n < 5) return '';
    const avg = key => (settled.reduce((a,c) => a + c[key],0)/n).toFixed(1);
    const pushes = counted.length - n;
    return '<div class="rc-summary">' + square('Matched the call',settled.filter(c => c.status === 'hit').length + ' of ' + n)
      + square('Avg line',avg('line')) + square('Avg result',avg('actual')) + '</div>'
      + (pushes ? '<p class="rc-note">' + pushes + (pushes === 1 ? ' push' : ' pushes') + ' excluded.</p>' : '');
  }
  function outcomeCell(row) {
    const went = !num(row.actual) ? '' : row.line < row.actual ? 'Over' : row.line > row.actual ? 'Under' : 'On the line';
    return '<b class="rc-result is-' + e(row.status) + '">' + (num(row.actual) ? fmt(row.actual) + ' · ' : '') + e(resultWord(row.status)) + '</b>'
      + (went || row.corrected ? '<small>' + [went,row.corrected ? 'Corrected' : ''].filter(Boolean).join(' · ') + '</small>' : '');
  }
  function table(s,rows,mine,personal) {
    const headings = [['t','Date'],['line',personal ? 'Tracked line' : 'Line then'],
      [personal ? 'at' : 'p',personal ? 'Tracked on' : 'Grader then'],['actual','Result']];
    const direction = s.dir === 1 ? 'ascending' : 'descending';
    const options = headings.flatMap(([key,label]) => [-1,1].map(dir => {
      const text = key === 't' || key === 'at' ? dir === 1 ? 'oldest first' : 'newest first' : dir === 1 ? 'low to high' : 'high to low';
      return '<option value="' + key + '/' + dir + '"' + (key === s.sort && dir === s.dir ? ' selected' : '') + '>' + label + ' · ' + text + '</option>';
    }));
    const sorted = rows.slice().sort((a,b) => {
      if (num(a[s.sort]) !== num(b[s.sort])) return num(a[s.sort]) ? -1 : 1;
      return (a[s.sort] - b[s.sort])*s.dir || b.t - a.t || b.at - a.at;
    });
    const sortedHeadings = headings.map(([key,label]) => {
      const selected = key === s.sort;
      return '<th scope="col"' + (selected ? ' aria-sort="' + direction + '"' : '') + '>'
        + button('sort',label + '<span aria-hidden="true">' + (selected ? s.dir === 1 ? ' ↑' : ' ↓' : ' ↕') + '</span>','data-key="' + key + '"') + '</th>';
    }).join('');
    const body = sorted.slice(0,s.limit).map(row => {
      const yours = personal ? [] : mine.filter(q => q.event === row.event);
      const chance = personal ? '<b>' + e(date.format(row.at)) + '</b>' : '<b>' + e(pct(row.p)) + '</b>'
        + '<small class="rc-kind">' + e(priceLabel(row)) + '</small>';
      const own = [...new Set(yours.map(q => 'You · ' + sideLine(q) + ' · ' + resultWord(q.status)))];
      return '<tr><td class="rc-who"><b>' + e(date.format(row.t)) + '</b>'
        + (row.opponent ? '<small>vs ' + e(row.opponent) + '</small>' : '') + '</td>'
        + '<td><small class="rc-key">' + headings[1][1] + '</small><b>' + sideLine(row) + '</b></td>'
        + '<td><small class="rc-key">' + headings[2][1] + '</small>' + chance + '</td>'
        + '<td><small class="rc-key">Result</small>' + outcomeCell(row) + '</td></tr>'
        + (own.length ? '<tr class="rc-yours"><td colspan="4">' + own.map(text => '<span>' + e(text) + '</span>').join('') + '</td></tr>' : '');
    }).join('');
    return '<select data-rc-sort aria-label="Sort past ' + (personal ? 'picks' : 'calls') + '">' + options.join('') + '</select>'
      + '<table aria-label="' + (personal ? 'Your saved picks' : 'Earlier calls at their original lines') + '"><thead><tr>'
      + sortedHeadings + '</tr></thead><tbody>' + body + '</tbody></table>'
      + (rows.length > s.limit ? button('more','Show more · ' + (rows.length - s.limit) + ' left') : '');
  }
  function render(panel,s) {
    const calls = s.archive?.rows || [], mine = receipts(s.ctx,calls);
    const active = panel.contains(document.activeElement) ? document.activeElement : null;
    const personal = !s.enabled || (mine.length && (s.mine || !calls.length));
    const rows = personal ? mine : calls;
    let html = '<header><div><h3>' + (personal ? 'My past picks' : 'Past calls') + '</h3><p>' + e(title(s.ctx)) + '</p></div>';
    if (calls.length && mine.length) html += '<div class="rc-mode" role="group" aria-label="Call history source">'
      + button('calls','Calls · ' + calls.length,'aria-pressed="' + !personal + '"')
      + button('picks','My picks · ' + mine.length,'aria-pressed="' + !!personal + '"') + '</div>';
    html += '</header>';
    // A background score check must not push the selected row down or
    // replace its sort control and the member's focus with a loading label.
    if ((!rows.length && s.pending && !s.manual) || s.reading) html += '<p role="status" class="rc-note">' +
      (s.loadingCalls ? 'Checking past calls for this line…' : 'Checking saved records…') + '</p>';
    if (s.error) html += '<div class="rc-retry"><p>Past calls are unavailable.</p>' + button('retry','Retry') + '</div>';
    if (rows.length) {
      html += (personal ? '<p class="rc-note">Private · The lines you tracked in your loaded picks.</p>' : summary(s)) + table(s,rows,mine,personal);
      if (!personal) {
        const hints = [];
        if (calls.some(c => !c.counted)) hints.push('Estimates are not in this count.');
        if (s.archive.partial) hints.push('Only part of this archive is available.');
        if (mine.length) hints.push('Only you see the picks marked “You”.');
        const record = s.ctx.header.features?.public_record ? '<a href="/record">CS2 Public Record<span aria-hidden="true"> ↗</span></a>' : '';
        // A score check can still leave verified rows incomplete. Offer a
        // manual read only for that case, never for an intentionally capped list.
        const retry = s.incomplete && !s.pending && !s.queued && !s.recheckFailed
          && !(s.waitForScores && s.ctx.researchState === 'loading') ? button('retry','Check again') : '';
        if (record || hints.length) html += '<footer><p>' + hints.join(' ') + '</p>' + retry + record + '</footer>';
      }
    } else if (!s.pending && !s.reading && !s.error && !s.queued) {
      if (!personal && s.waitForScores && s.ctx.researchState === 'loading')
        html += '<p role="status" class="rc-note">Checking match results…</p>';
      else if (!personal && s.incomplete)
        html += '<div class="rc-retry"><p>No calls verified yet for this line.</p>' + button('retry','Check again') + '</div>';
      else html += '<p class="rc-note">' + (personal ? 'No loaded picks match this selection.' : 'No verified calls match this app, side and market.') + '</p>';
    }
    if (s.pending && s.manual) html += '<div class="rc-retry"><p role="status">Checking past calls…</p>'
      + button('retry',e(s.manual),'aria-disabled="true"') + '</div>';
    if (s.queued && !s.pending) html += '<div class="rc-retry"><p role="status">Still checking past calls…</p>' + button('retry','Check now') + '</div>';
    if (s.recheckFailed && !s.pending) html += '<div class="rc-retry"><p role="status">Showing the last verified calls.</p>' + button('retry','Retry') + '</div>';
    if (panel.__rcHtml === html) return;
    panel.__rcHtml = html;
    panel.innerHTML = html;
    if (!active) return;
    const next = active.matches('[data-rc-sort]') ? panel.querySelector('[data-rc-sort]')
      : [...panel.querySelectorAll('[data-rc-action]')].find(el => el.dataset.rcAction === active.dataset.rcAction && el.dataset.key === active.dataset.key);
    // A successful retry removes its button. Pick the visible phone or
    // desktop sort control without scrolling the sheet back to the table.
    const fallback = !next && [...panel.querySelectorAll('[data-rc-sort],[data-rc-action="sort"],a')]
      .find(el => el.getClientRects().length);
    if (!next && !fallback) panel.tabIndex = -1;
    (next || fallback || panel).focus({preventScroll:true});
  }
  function bind(panel,s) {
    panel.addEventListener('change', event => {
      const control = event.target;
      if (!control.matches('[data-rc-sort]')) return;
      const [key,dir] = control.value.split('/');
      if (!['t','at','p','actual','line'].includes(key) || !['-1','1'].includes(dir)) return;
      s.sort = key; s.dir = +dir;
      render(panel,s);
    });
    panel.addEventListener('click', event => {
      const b = event.target.closest('[data-rc-action]');
      if (!b || current(s) !== panel) return;
      const cmd = b.dataset.rcAction;
      if (cmd === 'retry') { request(s,b.textContent); return; }
      if (cmd === 'calls' || cmd === 'picks') {
        s.mine = cmd === 'picks'; s.sort = 't'; s.dir = -1; s.limit = 6;
      } else if (cmd === 'sort') {
        s.dir = b.dataset.key === s.sort ? -s.dir : -1; s.sort = b.dataset.key;
      } else if (cmd === 'more') s.limit += 12;
      else return;
      render(panel,s);
    });
  }

  function valid(s) {
    const {r,doc,head,header,side} = s.ctx;
    return head.isConnected && head.__v3Card === header && header.doc === doc && header.member === s.member
      && state.get(doc) === s && s.key === identity(r,side) && s.enabled === enabled(s.ctx);
  }
  function current(s) {
    if (!valid(s)) return null;
    const box = s.ctx.head.parentElement;
    return box?.dataset.v3tab === 'history'
      ? box.querySelector('.v3p-extra[data-panel=history] [data-rc-panel="' + s.token + '"]') : null;
  }
  function clearBar(bar) {
    if (!bar.hasAttribute('data-rc-mark')) return;
    bar.removeAttribute('data-rc-mark');
    bar.removeAttribute('data-rc-full');
    bar.removeAttribute('aria-description');
    bar.removeAttribute('title');
  }
  function cleanup(box) {
    if (!box) return;
    box.querySelectorAll('[data-rc-mark]').forEach(clearBar);
    box.querySelector('.rc-legend')?.remove();
    box.querySelector('.rc-marked')?.classList.remove('rc-marked');
  }
  // The current filtered rows and canonical series IDs are required. The DOM
  // position, nickname, day, opponent and matching score are never join keys.
  function chart(s,box) {
    const sample = s.ctx.sample;
    const plot = box.querySelector('.v3p-top2 .v3p-c2__plot');
    const bars = [...(plot?.querySelectorAll('[data-v3p-bar]') || [])];
    const shown = list(sample?.shown?.()), calls = s.archive?.rows || [];
    if (!s.visited || !sample?.comparable || !bars.length || bars.length !== shown.length
        || box.dataset.v3tab !== 'results') { cleanup(box); return; }
    const receiptsOnly = !s.enabled, rows = receiptsOnly ? receipts(s.ctx,calls) : calls;
    const events = new Map(), series = new Set(), repeats = new Set();
    for (const row of rows) events.set(row.event,events.has(row.event) ? null : row);
    for (const g of list(sample.rows)) {
      if (series.has(g.series_id)) repeats.add(g.series_id);
      series.add(g.series_id);
    }
    let selected = '', total = 0;
    const legends = new Set();
    for (const bar of bars) {
      const g = shown[Number(bar.dataset.v3pBar)], row = events.get(g?.series_id);
      if (!row || repeats.has(g.series_id) || !num(row.actual) || row.actual !== g.value
          || g.void || g.dnp || g.forfeit) { clearBar(bar); continue; }
      const status = row.status === 'hit' ? '✓' : row.status === 'miss' ? '×' : '=';
      const mark = receiptsOnly ? 'Y' : row.counted ? status : 'E';
      const label = (receiptsOnly ? 'You tracked' : priceLabel(row)) + ' · ' + sideLine(row)
        + (receiptsOnly ? '' : ' · ' + pct(row.p)) + ' · ' + resultWord(row.status);
      bar.setAttribute('data-rc-mark',mark);
      bar.setAttribute('data-rc-full',mark + ' ' + (receiptsOnly ? fmt(row.line) : pct(row.p)));
      bar.setAttribute('aria-description',label);
      bar.title = label;
      if (bar.getAttribute('aria-pressed') === 'true') selected = label;
      legends.add(mark); total++;
    }
    if (!total) { cleanup(box); return; }
    plot.classList.add('rc-marked');
    let legend = box.querySelector('.rc-legend');
    if (!legend) {
      legend = document.createElement('p');
      legend.className = 'rc-legend';
      const base = plot.closest('.v3s-scroll') || plot;
      (base.nextElementSibling?.matches('.v3s-window') ? base.nextElementSibling : base).insertAdjacentElement('afterend',legend);
    }
    const key = [['✓','Hit'],['×','Miss'],['=','Push'],['E','Estimate'],['Y','Your pick']]
      .filter(([mark]) => legends.has(mark)).map(pair => pair.join(' ')).join(' · ');
    legend.__key = (receiptsOnly ? 'Tracked lines' : 'Original calls') + ' · ' + key;
    const copy = legend.__key + (selected ? '\n' + selected : '');
    if (legend.textContent !== copy) legend.textContent = copy;
  }
  // A cold archive may outlast the first short wait. Only a confirmed
  // in-progress reply permits these spaced checks on the same open card.
  const spacedChecks = [18000, 30000, 45000, 60000, 75000, 90000];
  function scheduleCheck(s) {
    const delay = spacedChecks[s.round++];
    s.queued = true;
    const resume = () => {
      if (s.resume !== resume) return;
      if (!current(s)) {
        s.queued = s.read = false;
        s.continueRound = true;
        s.resume = null;
        return;
      }
      if (document.hidden) {
        document.addEventListener('visibilitychange',resume,{once:true});
        return;
      }
      request(s);
    };
    s.resume = resume;
    s.nextCheck = setTimeout(resume,delay);
  }
  // A live lookup may have raced the same player's completed scoreboard.
  // Make one new read only after the matching research packet was accepted.
  function scoresArrived(s) {
    if (!s.waitForScores || s.pending || s.ctx.researchState !== 'ready' || !current(s)) return false;
    if (document.hidden) {
      if (!s.onScoresVisible) {
        s.onScoresVisible = () => {
          s.onScoresVisible = null;
          scoresArrived(s);
        };
        document.addEventListener('visibilitychange',s.onScoresVisible,{once:true});
      }
      return false;
    }
    s.waitForScores = false;
    s.recheckedScores = true;
    request(s);
    return true;
  }
  async function request(s,manual='') {
    if (!s.enabled || s.pending || !current(s)) return;
    if (s.onScoresVisible) document.removeEventListener('visibilitychange',s.onScoresVisible);
    s.onScoresVisible = null;
    // Returning after a spaced check was interrupted consumes that check,
    // without restarting all the initial waits or the six-round budget.
    const follow = !!(s.queued || s.continueRound);
    s.continueRound = false;
    s.manual = manual;
    if (s.resume) document.removeEventListener('visibilitychange',s.resume);
    clearTimeout(s.nextCheck);
    s.resume = null;
    if (!follow) s.round = 0;
    s.queued = false; s.pending = true; s.error = false; s.loadingCalls = follow;
    const {r,header} = s.ctx;
    render(current(s),s);
    let reply, progressing = false, waiting = false, denied = false;
    const query = new URLSearchParams({tab:'calls',sport:r.sport,book:r.offer.platform,id:r.offer.offer_id});
    if (r.sport === 'cs2') query.set('defer','1');
    // Only an explicit pending response may schedule another read. A changed
    // card, tab or account cancels it. Never redraw the player or move focus.
    try {
      for (const delay of follow ? [0] : [0, 3000, 4000, 6000, 8000, 10000, 12000]) {
        if (delay) await new Promise(resolve => setTimeout(resolve,delay));
        if (!current(s)) return;
        if (delay && document.hidden) break;
        progressing = false;
        waiting = s.ctx.researchState === 'loading';
        reply = await header.api('archive?' + query);
        if (r.sport !== 'cs2' || reply?.sport !== 'cs2' || reply.tab !== 'calls' || reply.pending !== true) break;
        progressing = true;
        reply = null;
        if (!current(s)) return;
        if (!s.loadingCalls) {
          s.loadingCalls = true;
          render(current(s),s);
        }
      }
    } catch (error) { reply = null; denied = [401,403].includes(Number(error?.status)); }
    finally {
      s.pending = false; s.loadingCalls = false; s.manual = '';
      if (!current(s)) {
        // The tab went away during a delay or while awaiting the reply.
        // Re-read once on return. Never publish an answer on another tab.
        s.read = false;
        s.continueRound = follow;
        if (denied) {
          s.archive = null; s.incomplete = s.waitForScores = s.recheckFailed = false;
          s.error = s.read = true;
          // Results might still be displaying the marks from before this
          // request. Never remove a newer member's or offer's annotations.
          if (valid(s)) cleanup(s.ctx.head.parentElement);
        }
      }
    }
    const panel = current(s);
    if (!panel) return;
    if (progressing && s.round < spacedChecks.length) scheduleCheck(s);
    // current(s) checked the member, offer revision, market, side and
    // active tab again after awaiting the request. Keep only this card's
    // verified rows on a failure or an explicit pending reply. A valid
    // scoreboard can revoke earlier proof, even if still partial, so its
    // rows always replace the old ones. Loss of access clears them too.
    const verified = verify(s.ctx,reply);
    const keep = s.incomplete && s.archive?.rows.length && !denied
      && (!verified || reply?.pending === true || reply?.available === false);
    s.recheckFailed = !!keep && !s.queued;
    s.read = true;
    if (keep) {
      s.error = false;
      render(panel,s);
      return;
    }
    const archive = reply?.available === false ? {rows:[]} : verified;
    s.archive = archive; s.error = !archive && !s.queued;
    s.incomplete = r.sport === 'cs2' && !!archive?.partial && reply?.complete === false;
    s.waitForScores = s.incomplete && waiting && !s.recheckedScores;
    if (scoresArrived(s)) return;
    render(panel,s);
  }
  async function ensureMine(s) {
    if (typeof s.ctx.header.ensureMine !== 'function' || s.reading || !current(s)) return;
    s.reading = true;
    try { await s.ctx.header.ensureMine(); } catch (_) {}
    s.reading = false;
    const panel = current(s);
    if (panel) render(panel,s);
  }
  V.researchCalls = function(ctx) {
    const {r,doc,head,header,side} = ctx;
    if (!doc || !head || head.__v3Card !== header || header.doc !== doc || !supports(ctx)) {
      if (head) queueMicrotask(() => { if (head.isConnected && head.__v3Card === header) cleanup(head.parentElement); });
      return '';
    }
    const key = identity(r,side), open = enabled(ctx);
    if (!open && (r.sport === 'cs2' || typeof header.mine !== 'function')) {
      queueMicrotask(() => { if (head.isConnected && head.__v3Card === header) cleanup(head.parentElement); });
      return '';
    }
    let s = state.get(doc);
    if (!s || s.member !== header.member || s.key !== key || s.enabled !== open) {
      s = {ctx, key, token:++serial, member:header.member, enabled:open, limit:6, sort:'t', dir:-1};
      state.set(doc,s);
    }
    s.ctx = ctx;
    queueMicrotask(() => {
      if (!valid(s) || s.ctx !== ctx) return;
      const box = head.parentElement;
      try { chart(s,box); } catch (_) { cleanup(box); }
      const panel = current(s);
      if (!panel) return;
      s.visited = true;
      if (panel.__rc !== s) {
        panel.__rc = s;
        bind(panel,s);
        ensureMine(s);
      }
      if (s.enabled && !s.pending && !s.read) request(s);
      else if (scoresArrived(s)) return;
      render(panel,s);
    });
    return '<section class="rx-panel rc-panel" aria-label="Saved history" data-rc-panel="' + s.token + '"></section>';
  };
  // Quick chart selection updates the existing buttons without republishing the card.
  V.researchCalls.picked = function(box, bars) {
    const legend = box.querySelector('.rc-legend');
    if (!legend?.__key || box.dataset.v3tab !== 'results') return;
    const selected = bars.find(bar => bar.hasAttribute('data-rc-mark') && bar.getAttribute('aria-pressed') === 'true');
    const label = selected?.getAttribute('aria-description');
    const copy = legend.__key + (label ? '\n' + label : '');
    if (legend.textContent !== copy) legend.textContent = copy;
  };
})();
