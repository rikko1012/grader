/* Line Replay uses only the accepted card, its current board offers, and its
   unfiltered game sample. A threshold comparison never becomes a new pick. */
(function () {
  'use strict';
  const V = window.ScoutV3, M = window.ScoutMetrics;
  if (!V || !M) return;
  const states = new WeakMap();
  const text = x => typeof x === 'string' ? x.trim() : '';
  const esc = x => V.esc(String(x ?? ''));
  const num = Number.isFinite;
  const label = q => text(q.offer.platform_label) || q.offer.platform;
  const offerKey = q => JSON.stringify([q.offer.platform, q.offer.offer_id]);
  const revision = q => JSON.stringify([offerKey(q), q.offer.revision, q.offer.line, q.market.line_type]);
  const stamp = t => /(?:Z|[+-]\d\d:\d\d)$/i.test(text(t)) ? Date.parse(t) : NaN;
  const metric = m => JSON.stringify([m.metric, m.metric_id, m.metric_type, m.metric_subtype, m.stat_subtype,
    m.subtype, m.unit, m.scope, m.scoring_system, M.fold(m.stat_label)]);
  let serial = 0, expiry, testExpiry;

  function same(r, q) {
    if (!q?.market || !q.player || !q.event || !q.offer || M.lineKey(r) !== M.lineKey(q) ||
        metric(r.market) !== metric(q.market) || r.event.id_kind !== q.event.id_kind ||
        r.event.date !== q.event.date || r.event.best_of !== q.event.best_of ||
        !M.consistent([r,q])) return false;
    // A nickname without a roster ID must have matching team AND opponent.
    const a = r.player, b = q.player;
    if (a.id != null || b.id != null) return a.id != null && b.id != null && String(a.id) === String(b.id);
    return !!(text(a.team) && text(b.team) && text(a.opponent) && text(b.opponent));
  }

  function available(q, side, now) {
    const o = q.offer, s = q.scout, t = q.event;
    if (!s || !M.active(q,side) || !text(o.platform) || o.platform !== M.fold(o.platform) ||
        !num(stamp(o.seen_at)) || !num(stamp(t.start_utc)) || t.status !== 'scheduled' ||
        q.forecast_pending || q.inventory_only || q.extra?.reference_only || s.chance_withheld ||
        s.letter_held || s.rotation_split || s.offer_fact?.actionable === false || s.offer_fact?.chance_withheld ||
        o.suspended || o[side].suspended || o[side].available === false || o.withdrawn || o.stale) return 0;
    // Sports currently exposes these two publication-only holds as short
    // labels, without a reason code. A line beside the standard one carries no
    // letter of its own (std_line); past results need none, and none is shown
    // here. Fail closed for any other hold.
    if (s.hold && s.hold.code !== 'std_line' && !(['nba','nfl'].includes(q.sport) && !s.hold.code && s.validation?.kind === 'research' &&
        s.hold.label === 'Model estimate' && ['Letters switched off','No grade yet'].includes(s.hold.short) &&
        o.over?.offered === true && o.under?.offered === true)) return 0;
    let end = M.quoteUntil(q,now);
    for (const limit of [t.lock_utc, o.expires_at, o[side].expires_at, q.extra?.expires_at]) {
      if (limit != null) end = Math.min(end, stamp(limit));
    }
    return end > now ? end : 0;
  }

  function offersFor({r,header,side}, now) {
    if (!r.sport || !r.event.id || r.event.id_kind !== 'canonical' || !r.player.key ||
        /fantasy|combo_kills/i.test(r.market.stat) && !r.market.scoring_system ||
        !r.market.stat || !r.market.period || !available(r,side,now)) return;
    const matches = new Map(), conflicts = new Set();
    for (const q of header.offers) {
      if (!q?.offer) continue;
      const key = offerKey(q);
      // A repeated board key with conflicting data is never last-write-wins.
      if (matches.has(key)) conflicts.add(key);
      matches.set(key,q);
    }
    const local = [], cross = [], seen = new Set();
    let until = available(r,side,now);
    for (const [key,q] of matches) {
      if (conflicts.has(key) || !same(r,q)) continue;
      const end = available(q,side,now);
      if (!end) continue;
      until = Math.min(until,end);
      if (q.offer.platform === r.offer.platform) { local.push(q); continue; }
      const option = JSON.stringify([q.offer.platform,q.offer.line,M.kind(q)]);
      if (q.offer.line === r.offer.line || seen.has(option)) continue;
      seen.add(option);
      cross.push(q);
    }
    if (!local.some(q => revision(q) === revision(r))) return;
    return {local,cross,until};
  }

  function gamesFor({r,sample,doc}, now) {
    if (sample?.comparable !== true || !Array.isArray(sample.rows) ||
        [r.history?.scope, doc.history?.scope].some(scope => scope && scope !== r.market.period)) return [];
    const games = [], keys = new Set(), duplicates = new Set();
    for (const row of sample.rows) {
      if (!num(row?.value) || row.void || row.forfeit || row.dnp || row.cancelled || row.postponed ||
          row.completed === false || !text(row.opponent) || /^(?:unknown|n\/a|tbd|[-—?])$/i.test(text(row.opponent)) ||
          row.stat && row.stat !== r.market.stat || row.period && row.period !== r.market.period) continue;
      const day = text(row.date).slice(0,10), at = Date.parse(day + 'T00:00:00Z');
      if (!num(at) || at > now || new Date(at).toISOString().slice(0,10) !== day ||
          row.date !== day && !(stamp(row.date) <= now)) continue;
      const key = row.research_id || row.game_id || JSON.stringify([day,M.fold(row.opponent)]);
      if (keys.has(key)) duplicates.add(key);
      keys.add(key);
      games.push({day, key, opponent:text(row.opponent), value:row.value});
    }
    return games.filter(g => !duplicates.has(g.key)).slice(0,10);
  }

  const formatDay = new Intl.DateTimeFormat('en-US',{month:'short',day:'numeric',year:'numeric',timeZone:'UTC'});
  const compare = (value,line) => value === line ? 'Tied' : value > line ? 'Over' : 'Under';
  const number = value => Number.isInteger(value) ? value.toFixed(1) : String(value);
  const swap = '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true"><path d="M4 8h16l-4-4M20 16H4l4 4"/></svg>';
  const option = q => label(q) + ' · ' + number(q.offer.line) + (M.kind(q) === 'standard' ? '' : ' · ' + M.kind(q));

  function body(s, games, cross) {
    const {r,side} = s.ctx, at = cross.findIndex(q => revision(q) === s.choice);
    if (at < 0 || !games.length) return '';
    const [a,b] = s.reverse ? [cross[at],r] : [r,cross[at]];
    const left = a.offer.line, right = b.offer.line, n = games.length;
    const tally = M.replay(games,left,right,side), count = tally.changed.length;
    const isolate = s.isolate && count > 0 && count < n;
    const sideWord = side === 'over' ? 'Over' : 'Under';
    // Each esports row is one series total for the specified map scope.
    // Keep Map 1 etc. in the subtitle. Never expand a row into map results.
    const [unit,plural] = ['cs2','lol','dota','valorant','cod'].includes(r.sport) ? ['Series','series'] :
      r.sport === 'tennis' ? ['Match','matches'] : ['Game','games'];
    const heading = esc(window.scoutCardUI?.statName?.(r) || r.market.stat_label || r.market.stat) + ' · ' + esc(r.market.period_label || r.market.period);
    const picker = cross.length > 1 ? '<label class="lr-choose">Compare with<select data-lr="alt">' +
      cross.map((q,i) => '<option value="' + i + '"' + (at === i ? ' selected' : '') + '>' + esc(option(q)) + '</option>').join('') +
      '</select></label>' : '';
    function summary(q,total) {
      const score = total.hit + '/' + n;
      const icon = window.ScoutResearch?.bookLogo?.(q.offer.platform) || '';
      return '<div class="lr-offer"><strong>' + icon + esc(label(q)) + '</strong><b>' + sideWord + ' ' + number(q.offer.line) + '</b>' +
        '<span><b>' + score + '</b> ' + sideWord.toLowerCase() + ' <span class="lr-ties"><span>· </span>' + total.push + ' tied</span></span>' +
        '<div class="lr-range" aria-hidden="true"><i style="width:' + 100*total.hit/n + '%"></i><i style="width:' +
        100*total.push/n + '%"></i></div></div>';
    }
    const caption = count + ' of ' + n + (n === 1 ? ' result' : ' results') + (count === 1 ? ' changes' : ' change');
    const tableId = 'lr-log-' + s.token;
    const controls = count > 0 && count < n ? '<button type="button" data-lr="isolate" aria-controls="' + tableId +
      '" aria-pressed="' + isolate + '" aria-label="' + (isolate ? 'Show all ' + plural : 'Isolate ' + plural + ' that changed') + '">' +
      (isolate ? 'Show all' : 'Isolate') + '</button>' : '';
    const rows = games.map(g => {
      const x = compare(g.value,left), y = compare(g.value,right);
      if (isolate && x === y) return '';
      return '<tr' + (x === y ? '' : ' data-changed') + '><th scope="row"><time datetime="' + g.day + '">' +
        formatDay.format(new Date(g.day)) + '</time><span>' + esc(g.opponent) + '</span></th><td><b>' +
        esc(g.value) + '</b></td><td>' + x + '</td><td>' + y + '</td></tr>';
    }).filter(Boolean);
    const more = !isolate && n > 4;
    const col = q => '<th scope="col"><span class="lr-reader">' + esc(label(q)) + ' </span>' + number(q.offer.line) + '</th>';
    return '<div class="lr-intro"><div><div class="lr-heading"><h3>Line Replay</h3><span>' + n + ' ' + (n === 1 ? unit.toLowerCase() : plural) + '</span></div>' +
      '<div class="lr-stat">' + heading + '</div></div>' + picker + '</div>' +
      '<div class="lr-pair">' + summary(a,tally.a) +
      '<button type="button" data-lr="swap" aria-label="Swap line columns">' + swap + '</button>' + summary(b,tally.b) + '</div>' +
      '<div class="lr-status"><strong role="status" aria-atomic="true">' + caption +
      '<span class="lr-reader">. ' + esc(label(a)) + ' ' + number(left) + ' compared with ' + esc(label(b)) + ' ' +
        number(right) + '. ' + (isolate ? 'Changed ' + plural + ' only.' : 'Newest ' + plural + ' first.') + '</span></strong>' + controls + '</div>' +
      '<table id="' + tableId + '" aria-label="Historical comparisons, newest first"><thead><tr><th scope="col">' + unit + '</th>' +
      '<th scope="col">Value</th>' + col(a) + col(b) + '</tr></thead><tbody>' +
      rows.slice(0, more && !s.all ? 4 : n).join('') + '</tbody></table>' +
      (more ? '<button class="lr-more" type="button" data-lr="all" aria-controls="' + tableId + '" aria-expanded="' + s.all + '">' +
        (s.all ? 'Show fewer ' + plural : 'Show all ' + n + ' ' + plural) + '</button>' : '') +
      '<div class="lr-note">Past results at these two lines. Ties count separately. Check the app’s rules for ties.</div>';
  }

  function current(s) {
    const {head,header,doc} = s.ctx;
    if (!head.isConnected || head.__v3Card !== header || header.doc !== doc || states.get(doc) !== s) return;
    return head.parentElement.querySelector('[data-line-replay="' + s.token + '"]');
  }

  // The player sheet observes child replacements. Keep its host stable and
  // touch the HTML only when the offers, games or local controls actually change.
  function render(panel,s) {
    if (current(s) !== panel) return;
    const {header} = s.ctx, now = header.now?.() ?? Date.now();
    const set = offersFor(s.ctx,now), games = gamesFor(s.ctx,now);
    const html = set && body(s,games,set.cross);
    clearTimeout(expiry);
    panel.hidden = !html;
    if (!html) return;
    s.options = set.cross.map(revision);
    expiry = setTimeout(recheck,Math.max(100,set.until - now + 5));
    if (panel.__lrHTML === html) return;
    const focus = panel.contains(document.activeElement) && document.activeElement.dataset.lr;
    if (panel.__lrHTML && V.player?.updatePanel) {
      const next = panel.cloneNode(false);
      next.innerHTML = html;
      V.player.updatePanel(panel,next);
    } else panel.innerHTML = html;
    panel.__lrHTML = html;
    if (focus && !panel.contains(document.activeElement)) panel.querySelector('[data-lr="' + focus + '"]')?.focus({preventScroll:true});
  }
  function recheck() {
    const panel = document.querySelector('#hub-detail [data-line-replay]');
    if (panel?.__lr) render(panel,panel.__lr);
  }
  document.addEventListener('visibilitychange', () => { if (!document.hidden) recheck(); });
  window.addEventListener('pageshow',recheck);

  function bind(panel,s) {
    panel.__lr = s;
    panel.addEventListener('change',ev => {
      if (!ev.target.matches('select[data-lr="alt"]')) return;
      const choice = s.options[ev.target.selectedIndex];
      if (!choice) return;
      s.choice = choice;
      s.isolate = s.all = false;
      render(panel,s);
    });
    panel.addEventListener('click',ev => {
      const key = ev.target.closest('button[data-lr]')?.dataset.lr;
      if (key === 'swap') s.reverse = !s.reverse;
      else if (key === 'all') s.all = !s.all;
      else if (key === 'isolate') {
        s.isolate = !s.isolate;
        s.all = !s.isolate;
      } else return;
      render(panel,s);
    });
  }

  // A typed threshold belongs only to this open card. Never make an offer
  // object for it, send it to the server, or include it in a selection.
  const tests = new WeakMap(), manualBooks = new Map([
    ['novig','Novig'],['betmgm','BetMGM'],['caesars','Caesars'],
    ['fanatics','Fanatics'],['bet365','bet365'],['thescore','theScore Bet']
  ]);
  const mark = id => manualBooks.has(id) ?
    '<i class="pg-book-logo" data-book="' + id + '" aria-hidden="true"></i>' : '';
  const trialKey = ({r,side}) => JSON.stringify([M.lineKey(r),revision(r),side,metric(r.market)]);
  const trialSide = c => c.head.parentElement?.querySelector('#hub-decision .h-side-toggle [aria-pressed=true]')?.dataset.id;
  function snapshot(c) {
    const {head,r,doc,header,side} = c;
    if (!head.isConnected || !header.member || head.__v3Card !== header || doc.record !== r ||
        header.doc !== doc || !Array.isArray(header.offers) || trialSide(c) !== side ||
        !['over','under'].includes(side) || !num(r.offer.line) || r.offer.line < 0) return;
    const now = header.now?.() ?? Date.now(), set = offersFor(c,now);
    if (!set) return;
    const games = gamesFor(c,now);
    if (!games.length) return;
    return {games, ttl:Math.max(100,available(r,side,now) - now + 5)};
  }
  function trialBody(c, games, value, book) {
    const {r,side} = c, base = r.offer.line;
    const {a,b,n,changed} = M.replay(games,base,value,side);
    const stat = side === 'under' ? 'Under' : 'Over';
    const item = (title,x,col) => '<div><span>' + title + '</span><b>' + stat + ' ' + number(x) + '</b>' +
      '<small>' + col.hit + ' of ' + n + ' ' + side + ' · ' + col.push + ' tied</small></div>';
    const notes = changed.map(({row:g}) =>
      '<li><span><time datetime="' + g.day + '">' + formatDay.format(new Date(g.day)) + '</time>' +
      esc(g.opponent) + '</span><b>' + esc(g.value) + '</b><span>' + compare(g.value,base) +
      ' <span aria-hidden="true">→</span><span class="lr-reader">to</span> ' + compare(g.value,value) + '</span></li>');
    return '<div class="ml-results" tabindex="-1" role="group" aria-label="Results at each line">' +
      item((window.ScoutResearch?.bookLogo?.(r.offer.platform)||'')+esc(label(r)),base,a) +
      item(mark(book)+'Your line'+(book?' · '+esc(manualBooks.get(book)):''),value,b) + '</div>' +
      '<strong class="ml-count" role="status">' + (base === value ? 'Same line. ' : '') + changed.length +
      ' of ' + n + (n===1?' result':' results') + (changed.length===1?' changes':' change') + '</strong>' +
      (notes.length?'<ol aria-label="Changed results, newest first">' + notes.join('') + '</ol>':'') +
      '<p>Historical comparison only. App rules can differ. Your entry stays on this card and leaves the grade and slip unchanged.</p>';
  }
  function syncTest(el,s) {
    const {c} = s, member = c.header.member;
    if (tests.get(c.doc) !== s || !el.isConnected) return;
    const sample = s.member === member && s.key === trialKey(c) && snapshot(c);
    clearTimeout(testExpiry);
    if (!sample) {
      tests.delete(c.doc);
      el.hidden = true;
      el.replaceChildren();
      return;
    }
    testExpiry = setTimeout(() => syncTest(el,s), sample.ttl);
    const output = el.querySelector('.ml-answer');
    const html = s.value === null ? '' : trialBody(c,sample.games,s.value,s.book);
    if (output.__html !== html) output.innerHTML = output.__html = html;
    for (const btn of el.querySelectorAll('[data-ml-book]')) {
      const state = String(btn.dataset.mlBook === s.book);
      if (btn.getAttribute('aria-pressed') !== state) btn.setAttribute('aria-pressed', state);
    }
  }
  function recheckTest() {
    const el = document.querySelector('#hub-detail [data-ml-test]');
    if (el?.__test && !el.hidden) syncTest(el,el.__test);
  }
  window.addEventListener('pageshow', recheckTest);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) recheckTest(); });
  function bindTest(el,s) {
    const input = el.querySelector('input'), error = el.querySelector('.ml-error');
    input.value = s.text;
    function reset() {
      s.value = null;
      s.text = input.value;
      error.textContent = '';
      input.removeAttribute('aria-invalid');
    }
    function apply() {
      reset();
      const raw = s.text.trim().replace(',', '.');
      if (!/^(?:[0-9]{1,6}(?:\.[0-9]{1,3})?|\.[0-9]{1,3})$/.test(raw)) {
        error.textContent = 'Enter one number, like 5.5.';
        input.setAttribute('aria-invalid','true');
        input.focus({preventScroll:true});
      } else s.value = Number(raw);
      syncTest(el,s);
      if (s.value !== null) {
        const answer = el.querySelector('.ml-results');
        if (answer) {
          input.blur();
          answer.focus({preventScroll:true});
          const box = answer.getBoundingClientRect();
          const height = window.visualViewport?.height || innerHeight;
          if (box.bottom + 116 > height || box.top < 120) {
            answer.scrollIntoView({block:'center',inline:'nearest'});
          }
        }
      }
    }
    el.addEventListener('toggle', () => {
      s.open = el.open;
      if (el.open) syncTest(el,s);
    });
    el.addEventListener('click', ev => {
      const target = ev.target.closest('button');
      if (!target) return;
      const id = target.dataset.mlBook;
      if (manualBooks.has(id)) {
        s.book = s.book === id ? '' : id;
        syncTest(el,s);
      } else if (target.matches('[data-ml-run]')) apply();
    });
    input.addEventListener('keydown', e => {
      if (e.key === 'Enter' && !e.isComposing) {e.preventDefault(); apply();}
    });
    input.addEventListener('input', () => {reset(); syncTest(el,s);});
    el.open = !!s.open;
  }
  V.testLine = function(c) {
    if (!snapshot(c)) return '';
    const {r,doc,header} = c, key = trialKey(c);
    let s = tests.get(doc);
    if (!s || s.key !== key || s.member !== header.member) {
      if (s) clearTimeout(testExpiry);
      s = {token:++serial, key, member:header.member, value:null, text:'', book:''};
      tests.set(doc,s);
    }
    s.c = c;
    queueMicrotask(() => {
      if (s.c !== c || !c.head.isConnected || tests.get(doc) !== s) return;
      const el = c.head.parentElement.querySelector('[data-ml-test="' + s.token + '"]');
      if (!el) return;
      if (el.__test !== s) {el.__test=s; bindTest(el,s);}
      syncTest(el,s);
    });
    const err = 'ml-error-' + s.token;
    return '<details class="rx-panel lr-test" data-ml-test="'+s.token+'"><summary>' +
      '<span>Check another line</span><small>Manual</small></summary>' +
      '<div class="ml-body"><p><b>' + esc(window.scoutCardUI?.statName?.(r) || r.market.stat_label || r.market.stat) + '</b> · ' +
      esc(r.market.period_label || r.market.period) + ' · ' + esc(label(r)) + ' ' + number(r.offer.line) + '</p>' +
      '<p>Use the same stat and period.</p>' +
      '<div class="ml-fields"><label>Your line<input type="text" inputmode="decimal" maxlength="12" autocomplete="off" '+
      'autocapitalize="off" spellcheck="false" aria-describedby="'+err+'"></label>'+
      '<button type="button" data-ml-run>Compare</button></div>' +
      '<span id="'+err+'" class="ml-error" role="alert"></span>' +
      '<p class="ml-label">Source <span>· Optional</span></p>' +
      '<div class="ml-books" role="group" aria-label="Optional source for the line you enter">' +
      Array.from(manualBooks,([id,title]) => '<button type="button" data-ml-book="'+id+'" aria-pressed="false">' +
        mark(id) + esc(title) + '</button>').join('') + '</div>' +
      '<p class="ml-hint">Labels only. You enter the line.</p>' +
      '<div class="ml-answer" aria-live="polite"></div></div></details>';
  };

  V.lineReplay = function(ctx) {
    const {r,doc,head,header,side} = ctx;
    if (!doc || doc.record !== r || head.__v3Card !== header || header.doc !== doc ||
        !Array.isArray(header.offers) || !header.offers.length ||
        head.parentElement?.querySelector('#hub-decision .h-side-toggle [aria-pressed=true]')?.dataset.id !== side) return '';
    const now = header.now?.() ?? Date.now(), set = offersFor(ctx,now);
    if (!set || !gamesFor(ctx,now).length) return '';
    const key = JSON.stringify([M.lineKey(r), revision(r), side, metric(r.market)]);
    let s = states.get(doc);
    // Preserve existing same-app ladders, but never fall back to one after
    // the user has been comparing a different app on this card.
    if (!set.cross.length) return s?.key === key ? '' : ctx.local(set.local);
    if (!s || s.key !== key || s.member !== header.member) {
      // Start on a line with its own grade, else on the nearest one: a book's ladder begins far away.
      const far = q => q.scout.hold?.code === 'std_line' ? Math.abs(q.offer.line - r.offer.line) : 0;
      const near = set.cross.reduce((a,q) => far(q) < far(a) ? q : a);
      s = {token:++serial, key, member:header.member, choice:revision(near), reverse:false, isolate:false, all:false};
      states.set(doc,s);
    }
    s.ctx = ctx;
    // Do not silently replace a selected quote after a move or withdrawal.
    if (!set.cross.some(q => revision(q) === s.choice)) return '';
    queueMicrotask(() => {
      if (s.ctx !== ctx) return;
      const panel = current(s);
      if (!panel) return;
      if (panel.__lr !== s) bind(panel,s);
      render(panel,s);
    });
    return '<section class="rx-panel rx-runback lr-panel" data-line-replay="' + s.token + '" aria-label="Line Replay"></section>';
  };
})();
