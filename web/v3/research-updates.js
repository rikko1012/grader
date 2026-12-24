/* The board already has everything needed for this comparison. No requests,
   notifications, grading, tracking or receipt storage. One frozen baseline per
   tab visit. Reloads and sport switches do not acknowledge the changes. */
(function (root) {
  'use strict';
  const VERSION = 'scout-visit-v1';
  const AWAY = 30 * 60000, KEEP = 7 * 86400000, BOARD_MS = 45000, READ_MS = 30 * 60000;
  const SAMPLES = 128, MASK_BYTES = 2048, PAGE = 6;
  const finite = Number.isFinite;
  const esc = t => String(t ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  const letter = x => typeof x === 'string' && /^[ABCDF][+-]?$/.test(x);
  const top = x => x === 'A' || x === 'A-' || x === 'A+';
  const fresh = (at, now, max) => finite(at) && at > 0 && at <= now && now - at < max;
  // The server Date header is rounded to seconds. Two adjacent reads can
  // appear in reverse millisecond order. This tolerance is for visits only.
  const recent = (at, now, max) => finite(at) && at > 0 && at <= now + 1500 && now-at < max;
  const live = b => !!b && !b.error && !b.refreshFailed && !b.invalid && !b.retry &&
    !b.coverage?.quote_only && fresh(b.at, Date.now(), BOARD_MS);
  const member = R => R?.me?.scratch === false && typeof R.me.member === 'string' && R.me.member.trim() || '';
  const hidden = H => new Set(H.research?.apps?.()?.hide || []);
  const idle = () => new Promise(resolve => root.requestIdleCallback ?
    root.requestIdleCallback(resolve, {timeout:180}) : root.setTimeout(resolve, 0));

  // Public market identifiers only. The price, offer id and revision can all
  // change at a refresh. A distinct alternate is never promoted to the main line.
  function identity(r) {
    const parts = [r?.sport, r?.event?.id, r?.player?.key, r?.market?.stat,
      r?.market?.period, r?.offer?.platform];
    if (!parts.every(x => typeof x === 'string' && x.trim())) return null;
    return JSON.stringify([...parts, r.market.line_type || r.offer.line_type || '']);
  }
  function token(text) {
    // Two compact indices for a bounded set of public rows. Not used for users.
    let a = 2166136261, b = 0x9e3779b9;
    for (let i = 0; i < text.length; i++) {
      const c = text.charCodeAt(i);
      a = Math.imul(a ^ c, 16777619);
      b = Math.imul(b ^ c, 0x85ebca6b); b ^= b >>> 13;
    }
    return (a >>> 0).toString(16).padStart(8,'0') + (b >>> 0).toString(16).padStart(8,'0');
  }
  // The presence mask can suppress a new-line notice on a collision, never
  // manufacture one. Exact old letters/lines are retained for a small sample.
  function contains(mask, id, mark = false) {
    for (let n = 0; n < 3; n++) {
      const i = parseInt(id.slice(n * 5, n * 5 + 5), 16) % (MASK_BYTES * 8);
      if (mark) mask[i >> 3] |= 1 << (i & 7);
      else if (!(mask[i >> 3] & 1 << (i & 7))) return false;
    }
    return true;
  }
  function oldCut(cut, now) {
    if (!recent(cut?.at, now, KEEP) || !Array.isArray(cut.books) || !Array.isArray(cut.rows) ||
        cut.rows.length > SAMPLES || typeof cut.mask !== 'string' || cut.mask.length > 3000) return null;
    try {
      const mask = Uint8Array.from(atob(cut.mask), c => c.charCodeAt(0));
      if (mask.length !== MASK_BYTES) return null;
      const rows = new Map();
      for (const [id, grade, line, side] of cut.rows) {
        if (!/^[0-9a-f]{16}$/.test(id) || !contains(mask, id) || !(grade === '' || letter(grade)) ||
            !finite(line) || !['over','under',''].includes(side)) return null;
        rows.set(id, {grade, line, side});
      }
      return {mask, rows, books: new Set(cut.books), at:cut.at, complete:cut.complete === true};
    } catch (_) { return null; }
  }

  // Only match a currently loaded, pending pick with the exact public fixture,
  // book, player and market. No receipt fields are copied into storage or HTML.
  function pendingKey(sport, book, start, event, player, team, stat, period, type) {
    const at = Date.parse(start);
    if (!finite(at) || ![sport,book,event,player,stat,period].every(x => typeof x === 'string' && x.trim())) return null;
    return JSON.stringify([sport,book,at,event,player,team || '',stat,period,type || 'standard']);
  }
  function tracked(C,ignoreMine) {
    const set = new Set();
    if (C.T?.mineState === 'ok' && C.T.mine !== ignoreMine) for (const item of C.T.mine?.receipts || []) {
      if (item.status !== 'pending') continue;
      const k = pendingKey(item.sport,item.platform,item.start_utc,item.matchup,item.player,item.team,
        item.stat_label,item.period_label,item.line_type);
      if (k) set.add(k);
    }
    return set;
  }
  function pendingIdentity(r) {
    return pendingKey(r.sport,r.offer.platform,r.event.start_utc,r.event.label,r.player.name,
      r.player.team,r.market.stat_label,r.market.period_label,r.market.line_type || r.offer.line_type);
  }
  function valid(env, b, r, now) {
    const {offer:o, event:e, scout:s} = r;
    const read = Date.parse(o?.seen_at || b.feeds?.[o?.platform]?.at);
    const start = Date.parse(e?.start_utc), lock = Date.parse(e?.lock_utc || e?.start_utc);
    const feed = b.feeds?.[o?.platform];
    if (!finite(o?.line) || !s || !finite(read) || read > now + 1500 || now - read >= READ_MS ||
        !(start > now) || !(lock > now) || e.started || e.locked ||
        ['started','locked','postponed','cancelled','canceled','final'].includes(e.status) ||
        !['fresh','ready','live','ok'].includes(r.state?.kind) || r.extra || r.inventory_only || r.view_only ||
        s.chance_withheld || s.hold || s.letter_held || s.offer_fact?.actionable === false ||
        feed && feed.state !== 'ok' || env.C.started?.(r) || env.unavailableReason?.(r) ||
        ![o.over,o.under].some(side => side?.offered === true) || s.side && !o[s.side]?.offered) return null;
    const end = s.offer_fact?.valid_until;
    if (end != null && !(finite(end) && end * 1000 > now)) return null;
    const until = Math.min(start,lock,read + READ_MS,end == null ? Infinity : end * 1000);
    const grade = root.ScoutMetrics?.grade(r,s.side,now);
    return {grade:letter(grade) ? grade : '', line:o.line, read, until,
      side:['over','under'].includes(s.side) ? s.side : ''};
  }

  function compare(prev, row, complete) {
    if (!prev || !prev.books.has(row.book)) return null;
    const before = prev.rows.get(row.id);
    const posted = !before && prev.complete && complete && row.read >= Math.floor(prev.at/1000)*1000 &&
      !contains(prev.mask,row.id);
    const newTop = top(row.grade) && (posted || before && !top(before.grade));
    const changed = before?.grade && row.grade && row.grade !== before.grade;
    const moved = before && before.line !== row.line && (row.tracked || row.watched);
    const tags = [];
    if (newTop) tags.push('New ' + row.grade);
    if (posted && row.watched) tags.push('Watchlist post');
    if (changed && !newTop) tags.push('Grade change');
    if (moved) tags.push(row.tracked ? 'Tracked line moved' : 'Watchlist line moved');
    if (!tags.length) return null;
    return {tags, before, changed:!!changed, moved:!!moved, priority:moved && row.tracked ? 0 : newTop ? 1 : posted ? 2 : 3};
  }
  function visible(H, row) {
    return (!H.sport || H.sport === 'all' || H.sport === row.r.sport) &&
      (!H.book || H.book === 'all' || H.book === row.book) &&
      (!H.game || H.game === 'all' || H.game === row.r.sport + '|' + row.r.event.id);
  }
  async function scan(env, baselines, now, ignoreMine) {
    const {R,C,H} = env, omit = hidden(H), watch = new Set(H.watch || []), pending = tracked(C,ignoreMine);
    const cuts = {}, changes = [], boards = [];
    for (const sport of env.allowed()) {
      const b = R.boards?.[sport];
      if (!live(b) || !b.recs?.size || H.sport && H.sport !== 'all' && H.sport !== sport) continue;
      const prior = oldCut(baselines[sport], now);
      const mask = new Uint8Array(MASK_BYTES), index = new Map(), books = new Set(), pendingRows = new Map();
      const complete = !b.omitted || (typeof b.omitted === 'object' && !Object.values(b.omitted).some(Boolean));
      boards.push([b,b.at,b.recs]);
      let n = 0;
      for (const r of b.recs.values()) {
        if (++n % 480 === 0) await idle();
        const market = identity(r);
        if (!market || r.sport !== sport || omit.has(r.offer.platform)) continue;
        const id = token(market);
        const trackedKey = pending.size && pendingIdentity(r);
        if (trackedKey && pending.has(trackedKey))
          pendingRows.set(trackedKey,pendingRows.has(trackedKey) ? null : id);
        contains(mask,id,true);  // a held row returning to view is not a new post
        if (index.has(id)) { index.set(id,null); continue; } // ambiguous ladder, no guessed movement
        const evidence = valid(env,b,r,now);
        if (!evidence) { index.set(id,null); continue; }
        const book = r.offer.platform;
        books.add(book);
        const watched = watch.has(sport + '|' + r.player.key);
        const priority = watched ? 1 : top(evidence.grade) ? 2 : evidence.grade ? 3 : 4;
        index.set(id,{id,r,book,watched,priority,...evidence});
      }
      if (!books.size) continue;
      for (const id of pendingRows.values()) {
        const item = index.get(id);
        if (item) { item.tracked = true; item.priority = 0; }
      }
      const sample = [];
      for (const row of index.values()) {
        if (!row) continue;
        if (row.priority < 4) sample.push(row);
        const delta = compare(prior,row,complete);
        if (delta && visible(H,row)) changes.push({...row,...delta});
      }
      sample.sort((a,b)=>a.priority-b.priority || (a.id < b.id ? -1 : 1));
      cuts[sport] = {at:now,complete,books:[...books],mask:btoa(String.fromCharCode(...mask)),
        rows:sample.slice(0,SAMPLES).map(q=>[q.id,q.grade,q.line,q.side])};
    }
    changes.sort((a,b)=>a.priority-b.priority || b.read-a.read || (a.id < b.id ? -1 : 1));
    return {cuts,changes,boards};
  }

  const gradeText = (side, grade) => grade ? (side === 'over' ? 'Over ' : side === 'under' ? 'Under ' : '') + grade : '';
  function entry(row, i) {
    const r = row.r, book = r.offer.platform_label || r.offer.platform;
    const grade = gradeText(row.side,row.grade);
    const gradeNote = row.changed ? gradeText(row.before.side,row.before.grade) + ' → ' + grade : grade;
    const line = row.moved ? row.before.line + ' → ' + row.line : String(row.line);
    const what = [r.market.stat_label || r.market.stat, line, r.market.period_label || r.market.period, book];
    return `<button type="button" class="ru-change" data-ru-row="${i}"><span><strong>${esc(r.player.name)}</strong>
      <span>${esc(what.join(' · '))}</span><small>${esc(r.event.label)}</small></span>
      <span><b>${esc(row.tags.join(' · '))}</b><small>${esc(gradeNote)}</small></span></button>`;
  }
  function read(area, key) {
    try {
      const data = JSON.parse(root[area].getItem(key) || 'null');
      return data && typeof data === 'object' && data.cuts && typeof data.cuts === 'object' ? data : null;
    } catch (_) { return null; }
  }
  function write(area, key, value) {
    try { root[area].setItem(key,JSON.stringify(value)); return true; }
    catch (_) { return false; }
  }

  async function scope(actor) {
    if (!actor || !root.crypto?.subtle) return '';
    // The server already uses a pseudonymous member id. Do not put that id in
    // storage keys, rendered elements or debug messages.
    const bytes = new TextEncoder().encode(VERSION + '|' + actor);
    const digest = new Uint8Array(await root.crypto.subtle.digest('SHA-256',bytes));
    return VERSION + ':' + Array.from(digest.slice(0,16),v=>v.toString(16).padStart(2,'0')).join('');
  }

  function create(env) {
    const {R,H,C,container} = env;
    if (!container) return {paint(){}};
    let actor = '', ownerKey = '', baseline, rows = [], cursor = 0, away = 0, run = 0, busy = false, timer = 0;
    let ignoreMine, rendered = '', stamp = '', lastWrite = 0;
    const ready = () => container.isConnected && !document.hidden && H.section === 'board' &&
      !H.loading && (!env.ready || env.ready()) && !!member(R);
    const clear = () => {
      clearTimeout(timer); rows = []; cursor = 0; rendered = ''; container.hidden = true;
      if (container.childNodes.length) container.replaceChildren();
    };
    function render() {
      if (!rows.length) return clear();
      const opened = !!container.querySelector('details[open]');
      cursor = Math.max(0, Math.min(cursor, Math.floor((rows.length - 1) / PAGE)));
      const offset = cursor * PAGE;
      const page = rows.slice(offset,offset+PAGE);
      const html = `<details class="ru-stream"${opened ? ' open' : ''}><summary>
        <span>Since you last looked</span><b>${rows.length} ${rows.length === 1 ? 'update' : 'updates'}</b></summary>
        <p>Compared with your previous visit${document.documentElement.hasAttribute('data-app-feel') ? '' : ' in this browser'}. Open a row for the latest line.</p>
        <div class="ru-list">${page.map((row,i)=>entry(row,offset+i)).join('')}</div>
        ${rows.length > PAGE ? `<div class="ru-pages"><button type="button" data-ru-page="-1"${!cursor?' disabled':''}>Previous</button>
          <span>${cursor+1} / ${Math.ceil(rows.length/PAGE)}</span>
          <button type="button" data-ru-page="1"${offset + PAGE >= rows.length?' disabled':''}>Next</button></div>` : ''}
      </details>`;
      const signature = html.replace('<details class="ru-stream" open>','<details class="ru-stream">');
      if (rendered !== signature) {
        rendered = signature;
        const focus = document.activeElement;
        const was = container.contains(focus) ? focus.dataset.ruRow ?? focus.dataset.ruPage ?? 'summary' : null;
        container.innerHTML = html;
        if (was != null) container.querySelector(was === 'summary' ? 'summary' :
          '[data-ru-' + (focus.dataset.ruRow != null?'row':'page') + '="' + was + '"]')?.focus({preventScroll:true});
      }
      container.hidden = false;
    }
    async function update(seq) {
      await idle();
      if (!ready() || seq !== run) return;
      const user = member(R);
      if (actor !== user) { actor = user; ownerKey = ''; baseline = null; clear(); }
      const key = ownerKey || await scope(user);
      if (!key || seq !== run || user !== member(R) || !ready()) return;
      ownerKey = key;
      const now = C.serverNow();
      if (!finite(now)) return clear();
      if (!baseline) {
        const visit = read('sessionStorage',key);
        const last = read('localStorage',key);
        baseline = recent(visit?.at,now,AWAY) ? visit.cuts : recent(last?.at,now,KEEP) ? last.cuts : {};
      }
      const data = await scan(env,baseline,now,ignoreMine);
      if (seq !== run || !ready() || user !== member(R)) return;
      if (data.boards.some(([b,at,map])=>!live(b) || b.at !== at || b.recs !== map)) return clear();
      if (!Object.keys(data.cuts).length) return clear();
      // Without a tab baseline reloads would silently compare against the last
      // automatic refresh. Disable the strip if browser storage is unavailable.
      const fingerprint = JSON.stringify(Object.entries(data.cuts).map(([sport,q])=>[sport,q.books,q.mask,q.rows,q.complete]));
      if (fingerprint !== stamp || now-lastWrite >= BOARD_MS) {
        if (!write('sessionStorage',key,{at:now,cuts:baseline})) return clear();
        const last = read('localStorage',key);
        const saved = {};
        for (const sport of env.allowed()) {
          const prior = last?.cuts?.[sport], next = data.cuts[sport];
          if (next) saved[sport] = next;
          else if (recent(prior?.at,now,KEEP)) saved[sport] = prior;
        }
        if (!write('localStorage',key,{at:now,cuts:saved})) return clear();
        lastWrite = now; stamp = fingerprint;
      }
      rows = data.changes.filter(row => row.until > C.serverNow());
      render();
      clearTimeout(timer);
      if (rows.length) {
        const expiry = Math.min(...rows.map(r=>r.until-C.serverNow()),...data.boards.map(([b])=>b.at+BOARD_MS-Date.now()));
        timer = setTimeout(paint,Math.max(1,expiry+2));
      }
    }
    function paint() {
      run++;
      if (actor !== member(R)) {
        if (actor) ignoreMine = C.T?.mine;
        clear(); actor = ''; ownerKey = ''; baseline = null; stamp = ''; lastWrite = 0;
      }
      if (!ready()) return clear();
      if (busy) return;
      busy = true;
      const seq = run;
      update(seq).catch(clear).finally(()=>{
        busy = false;
        if (seq !== run) paint();
      });
    }
    container.addEventListener('click',event=>{
      const btn = event.target.closest('button');
      if (!btn || !ready() || actor !== member(R)) return;
      if (btn.dataset.ruPage) {
        cursor += Number(btn.dataset.ruPage);
        render();
        return;
      }
      const row = rows[Number(btn.dataset.ruRow)];
      if (!row) return;
      const b = R.boards?.[row.r.sport];
      // Resolve again, even if the browser was suspended while the card was open.
      if (!live(b) || !env.allowed().includes(row.r.sport) || !visible(H,row) || hidden(H).has(row.book)) return paint();
      const current = [...b.recs.values()].filter(r=>identity(r)===identity(row.r));
      const r = current.length === 1 && current[0];
      const evidence = r && valid(env,b,r,C.serverNow());
      if (!evidence || evidence.line !== row.line || evidence.grade !== row.grade) return paint();
      env.openCard(env.key(r));
    });
    document.addEventListener('visibilitychange',()=>{
      if (document.hidden) { away = Date.now(); clearTimeout(timer); return; }
      if (away && Date.now()-away >= AWAY) baseline = null;
      away = 0;
      paint();
    });
    return {paint};
  }
  if (typeof module !== 'undefined' && module.exports) module.exports = {identity,token,oldCut,valid,compare,scan};
  root.ScoutUpdates = {create};
})(globalThis);
