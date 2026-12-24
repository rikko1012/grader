/* compare-tool.js (SCOUT_TOOLS_NEW, bundle nba-tools): Compare in the hub: up to six props side by side, which line is better and why, the same
   prop on the other books, what changed since it was added, a link to share, and how each player did with and without a teammate.
   The list, the ranking rule and the shared link are the old page's own (web/sports/compare.js); the numbers are the kit's (sheets-tool.js). */
(function () {
  'use strict';
  const V = window.ScoutV3, T = V && V.tools, K = T && T.kit, S = window.SportsStats, L = window.SportsLabels, R = window.SportsRows, C = window.SportsCompare;
  if (!K || T.compare) return;
  const {esc, nn, pct, line, num, ago, when, DAY, SIDE, href} = K;
  const stat = r => L.STAT[r.stat] || L.statLabel(r.stat), book = p => esc(S.bookName(p));
  const title = r => `${r.player} ${r.lean ? SIDE[r.lean] + ' ' : ''}${line(r.line)} ${stat(r)}`;

  /* the member board of the sports service: the parts the old page read, in the same words */
  async function boardOf(lg, fresh) {
    const P = '/api/sports/board', one = p => K.get(P, Object.assign({league: lg}, p ? {part: p} : {}), fresh);
    const [a, v, m] = await Promise.all([one(lg === 'nba' ? 'primary' : ''), one('view').catch(() => null), one('more')]), b = a.data, fc = Object.assign({}, b.fc, m.data.fc);
    const dec = d => d.markets.map(x => { const e = d.events[x.e] || b.events[x.e]; return Object.assign({}, x, {ev: e, matchup: e ? `${L.teamTag(e.away && e.away.abbr, lg) || 'TBD'} @ ${L.teamTag(e.home && e.home.abbr, lg) || 'TBD'}` : ''}); });
    let markets = dec(b).concat(dec(m.data));
    Object.keys(fc).forEach(k => { fc[k] = Object.assign({}, fc[k], {id: k}); });
    if (lg === 'nba') markets = R.starterMarkets(b, markets, fc, Date.now());
    return {markets, fc, view: v ? v.data.rows || {} : {}, kept: a.kept || m.kept, at: Math.min(a.at, m.at)};
  }
  /* why a prop has no rank, in the words of this page */
  function why(r) {
    if (!r.rec && !r.shown) return 'This line is not on the board right now.';
    if (!r.shown) return 'No chance at this line.';
    if (!r.lean) return 'No side at this line.';
    if (!nn(r.edge)) return 'No sportsbook price at this line.';
    if (!(r.edge > 1e-9)) return `The books price ${SIDE[r.lean]} at least as high.`;
    return `${SIDE[r.lean]} is not offered on ${S.bookName(r.book)}.`;
  }

  T.compare = function (sec, q) {
    const lg = K.league(q), share = q.get('c') || '', id = lg + ':' + share, el = K.page(sec, 'compare'), key = () => C.list(lg).map(x => C.shareItem(x)).join();
    if (el.vtId === id && (share || el.vtList === key())) { if (el.vtBack) K.back(el); return; }
    if (el.vtId === id) { el.vtLoad(); return; }                /* a line was added elsewhere */
    el.vtId = id; el.vtLive = null;
    const shared = share ? C.parseShare(share) : null;
    el.innerHTML = K.band('Compare', 'Up to six props side by side', K.lgPills('compare', lg)) + '<div class="vt-body"></div>';
    const body = el.querySelector('.vt-body');
    let items = [], B = null, undo = null, chk = null, refused = [], ready = false, live = [], got0 = 0;
    K.faces(lg, el);
    el.vtLoad = load;
    async function load(fresh) {
      const mine = el.vtSeq = (el.vtSeq || 0) + 1, list = C.list(lg);
      el.vtList = key();
      if (!shared && !list.length) { items = live = []; got0 = Date.now(); empty(); return; }
      if (!B) V.state(body, 'loading', {rows: 6, label: 'Loading your props'});
      let b, c;
      try {
        [b, c] = await Promise.all([boardOf(lg, fresh), shared && shared.length ? K.get('/api/sports/compare/check', {league: lg, items: C.shareString(shared)}, fresh).then(v => v.data) : null]);
      } catch (e) { if (mine === el.vtSeq) { B = null; live = []; got0 = 0; K.error(body, e, () => load(true)); } return; }
      let its = list; const no = [];
      if (shared) {
        const idx = C.indexBoard(b.markets); its = [];
        ((c && c.items) || []).forEach((x, i) => {
          const it = shared[i] || {p: x.p, o: x.o, l: x.l}, h = idx[it.p + '|' + it.o], full = h ? Object.assign({r: h.q.r, k: h.m.k, pid: h.m.pid, n: h.m.n, st: h.m.st, e: h.m.e}, it) : it;
          if (x.status === 'ok') its.push(full); else no.push({item: full, status: x.status, text: x.text});
        });
      }
      const ok = await K.letters(lg, C.buildRows(b, its, Date.now()).rows);
      if (mine !== el.vtSeq) return;
      B = b; chk = c; items = its; refused = no; ready = ok; got0 = b.kept ? 0 : b.at; K.redraw(el);
    }
    /* what is held, as of now: a started game's line moves down to what changed */
    function show() {
      const built = C.buildRows(B, items, Date.now());
      built.rows.forEach(r => { r.matchup = r.m.matchup; K.board(lg, r, true); });
      live = built.rows; ready = ready || K.have(lg);
      K.hold(body, () => draw(built.rows, refused.concat(built.changed), chk, ready));
    }
    el.vtLive = {at: () => got0, load, over: () => live.some(r => K.gone(r.start)), holds: true, draw: () => { if (B) show(); }};
    const empty = () => {
      body.innerHTML = undoBar() + `<div class="vt-none0"><b>Nothing to compare yet</b><p>Press + beside a line on a sheet or on a player’s page. Up to ${C.MAX} props, from one game or many.</p><p><a class="vt-btn vt-main" href="${esc(href('sheets', {lg}))}">Open the ${K.LGS[lg]} sheets</a></p></div>`;
    };
    const undoBar = () => undo ? `<p class="vt-say" role="status">${esc(undo.text)} <button type="button" class="vt-link" data-vt="undo">Undo</button></p>` : '';
    function draw(rows, changed, chk, ready) {
      const res = C.rank(rows), order = res.ranked.concat(res.noPick.map(x => x.row)), groups = C.sameGame(rows), best = res.best;
      let h = undoBar() + K.kept(B);
      if (!ready) h += '<p class="vt-say" role="status">The grades did not load. <button type="button" class="vt-link" data-vt="again">Try again</button></p>';
      if (shared) h += `<div class="vt-shared"><p><b>Shared comparison.</b> ${items.length} of ${shared.length} props are still open at the same line. Checked ${chk && chk.checked_at ? ago(chk.checked_at) : 'now'}.</p><p>${items.length ? '<button type="button" class="vt-btn vt-main" data-vt="keep">Save as my comparison</button>' : ''}<a class="vt-btn" href="${esc(href('compare', {lg}))}" data-swap>My comparison</a></p></div>`;
      if (order.length) {
        h += `<section class="vt-best"><h2>${best ? 'Better line' : 'No better line yet'}</h2>${best ? `<p class="vt-best__p">${K.face(lg, best.pid, best.player, 44)}<span><b>${esc(title(best))}</b><small>${pct(best.pLean)} · ${R.edgeText(best.edge)} points over the books · ${book(best.book)}</small></span></p>` : '<p>None of these has a side the books price lower than Grader does.</p>'}
          <p class="vt-fine">The best line is the one where Grader’s chance is furthest above the books’ chance.</p></section>`;
        h += K.wrap(side(order), 'vt-cmpwrap');
        groups.forEach(g => { h += `<p class="vt-say"><b>Same game, ${esc(g.matchup)}.</b> ${esc(g.rows.map(r => r.player + ' ' + stat(r)).join(', '))} tend to win or lose together. Their chances are not combined here.</p>`; });
      }
      h += moved(changed) + (order.length ? books(rows) + splits(order) + (shared ? '' : `<div class="vt-acts vt-end"><button type="button" class="vt-btn" data-vt="share">Copy share link</button><button type="button" class="vt-btn" data-vt="clear">Clear comparison</button></div><p class="vt-url" hidden></p>`) : '');
      if (!order.length && !changed.length && !shared) { empty(); return; }
      if (!order.length && shared && !changed.length) h += '<p class="vt-say">None of the shared props is open now.</p>';
      const old = Array.from(body.querySelectorAll('.vt-wo'));
      body.innerHTML = h;
      body.querySelectorAll('.vt-wo').forEach(d => K.carry(old.find(x => x.dataset.k === d.dataset.k), d));
    }
    /* one column per prop, one row per number: every number of the old cards and of the old table once */
    function side(rows) {
      const hit = h => h && h.n ? `${h.o} over, ${h.u} under${h.p ? `, ${h.p} push` : ''}<small>${h.n} games</small>` : '–';
      const F = [
        ['Pick', r => K.pick(r, true)],
        ['Chance', r => r.shown && r.lean ? `<b>${pct(r.pLean)}</b>${r.shown.basis === 'excl_push' ? '<small>Pushes left out</small>' : ''}` : '–'],
        ['vs books', r => nn(r.edge) ? `<b class="${r.edge > 0 ? 'vt-up' : ''}">${R.edgeText(r.edge)}</b>${r.gap ? '<small>Far from the books</small>' : ''}` : '–'],
        ['Over', r => r.shown ? pct(r.shown.po) : '–'], ['Under', r => r.shown ? pct(r.shown.pu) : '–'], ['Push', r => r.shown && r.shown.pp > .0005 ? pct(r.shown.pp) : '–'],
        ['Books', r => r.market ? `${pct(r.market.po)} over<small>${pct(r.market.pu)} under · ${S.plural(r.market.n, 'book')}</small>` : '–'],
        ['Projection', r => r.scout && nn(r.scout.mu) ? `<b>${num(r.scout.mu, 1)}</b>${r.scout.iv && nn(r.scout.iv[0]) ? `<small>Usually ${line(r.scout.iv[0])} to ${line(r.scout.iv[1])}</small>` : ''}` : '–'],
        ['Last 10', r => hit(r.hit && r.hit.l10)], ['Last 5', r => hit(r.hit && r.hit.l5)],
        ['Confidence', r => r.conf && nn(r.conf.score) ? `<span title="${esc(r.conf.why.join('; '))}">${r.conf.score} of 5</span>` : '–'],
        ['Game', r => `${esc(r.matchup)}<small>${esc(when(r.start, DAY))}</small>`],
        ['Checked', r => `${ago(r.q.t)}${r.scout && r.scout.at ? `<small>Projection ${ago(r.scout.at)}</small>` : ''}`],
        ['Rank', r => r.rank ? `<b>${r.rank}</b> of ${rows.filter(x => x.rank).length}` : `<small>${esc(why(r))}</small>`],
        ['', r => `<div class="vt-colacts">${r.rec && r.lean && r.leanOffered !== false && r.rec.slip_ok !== false && !r.rec.research_only && !r.rec.view_only ? `<button type="button" class="vt-btn" data-hub="add" data-id="${esc(r.key2)}">Add to slip</button>` : ''}${r.key2 ? `<button type="button" class="vt-btn" data-hub="slip-card" data-id="${esc(r.key2)}">Open card</button>` : ''}</div>`]];
      return `<table class="vt-table vt-side6"><caption class="sc-sr">Props side by side</caption><thead><tr><th scope="col"><span class="sc-sr">Number</span></th>${rows.map(r => `<th scope="col"${r.rank === 1 ? ' class="is-best"' : ''}><div class="vt-col"><a href="${esc(href('player', {id: r.pid, lg, stat: r.stat, q: r.rid}))}">${K.face(lg, r.pid, r.player, 36)}<b>${esc(r.player)}</b></a>${shared ? '' : `<button type="button" class="vt-x" data-vt="drop" data-it="${esc(JSON.stringify(r.item))}" aria-label="Remove ${esc(title(r))}">×</button>`}</div>
        <span class="vt-colline">${line(r.line)} ${esc(stat(r))}</span><small>${esc([L.teamTag(r.team, lg), r.ro || r.pos].filter(Boolean).join(' · '))} · ${book(r.book)}</small></th>`).join('')}</tr></thead><tbody>${F.map(f => `<tr><th scope="row">${f[0] || '<span class="sc-sr">Actions</span>'}</th>${rows.map(r => `<td>${f[1](r)}</td>`).join('')}</tr>`).join('')}</tbody></table>`;
    }
    function moved(list) {
      return list.length ? `<section class="vt-sec"><h2>${shared ? 'No longer open at that line' : 'Changed since you added them'}</h2><ul class="vt-list">${list.map(c => { const it = c.item, j = esc(JSON.stringify(it));
        return `<li><span><b>${esc((it.n || 'Prop') + ' ' + line(it.l))}</b> ${esc(it.st ? L.statLabel(it.st) : '')} on ${book(it.p)}<small>${esc(c.status === 'moved' && nn(c.to) ? `The line moved from ${line(it.l)} to ${line(c.to)}.` : c.status === 'started' ? 'The game has started.' : c.status === 'pulled' ? 'The line has left the board.' : K.txt(c.text || ''))}</small></span>${shared ? '' : `<span class="vt-acts">${c.status === 'moved' ? `<button type="button" class="vt-btn" data-vt="use" data-it="${j}" data-to="${esc(c.to)}">Compare the new line</button>` : ''}<button type="button" class="vt-btn" data-vt="drop" data-it="${j}">Remove</button></span>`}</li>`; }).join('')}</ul></section>` : '';
    }
    /* the same player and stat elsewhere. A row of the board shows the board's chance, as above; the others the chance read at their own line */
    function books(rows) {
      const seen = {}, out = [];
      rows.forEach(r => {
        if (seen[r.key]) return; seen[r.key] = 1;
        const bl = C.bookLines(r.m, {fc: B.fc, view: B.view, now: Date.now()});
        if (bl.books < 2) return;
        const at = {};
        rows.forEach(x => { if (x.key === r.key && x.shown) at[x.line] = x.shown; });
        const p = x => at[x.line] || x, best = s => { const b = bl.best[s]; return `<li${r.lean === s ? ' class="is-on"' : ''}><b class="vt-side ${s}">${SIDE[s]}</b> ${b ? `<b>${line(b.line)}</b> on ${book(b.book)}` : 'No book offers it'}</li>`; };
        out.push(`<h3>${esc(r.player)} · ${esc(stat(r))}</h3><ul class="vt-bestline"><li>Best line</li>${best('over')}${best('under')}</ul>${K.wrap(`<table class="vt-table vt-mini"><thead><tr><th scope="col">Book</th><th scope="col" class="num">Line</th><th scope="col" class="num">Over</th><th scope="col" class="num">Under</th></tr></thead><tbody>${bl.lines.map(x => `<tr><th scope="row">${book(x.book)}</th><td class="num"><b>${line(x.line)}</b></td><td class="num">${x.offered[0] ? pct(p(x).po) : 'Not offered'}</td><td class="num">${x.offered[1] ? pct(p(x).pu) : 'Not offered'}</td></tr>`).join('')}</tbody></table>`)}`);
      });
      return out.length ? `<details class="vt-det" open><summary>The same prop on other books</summary>${out.join('')}<p class="vt-fine">For an Over the lowest line is better, for an Under the highest.</p></details>` : '';
    }
    /* with and without a teammate: read only when a player's part is opened */
    function splits(rows) {
      const one = {};
      return `<section class="vt-sec"><h2>With and without a teammate</h2>${rows.filter(r => !one[r.pid] && (one[r.pid] = 1)).map(r => `<details class="vt-det vt-wo" data-k="${esc([r.pid, r.stat, r.line].join())}" data-pid="${esc(r.pid)}" data-stat="${esc(r.stat)}" data-line="${r.line}"><summary>${esc(r.player)}</summary><div></div></details>`).join('')}</section>`;
    }
    body.addEventListener('toggle', e => {
      const d = e.target, box = d.classList && d.classList.contains('vt-wo') && d.open && !d.vtOn && d.querySelector('div');
      if (!box) return;
      d.vtOn = 1;
      const go = async () => {
        V.state(box, 'loading', {rows: 3});
        try {
          const [P, H] = await Promise.all([K.get('/api/sports/player', {league: lg, id: d.dataset.pid}), K.get('/api/sports/history', {league: lg, id: d.dataset.pid})]);
          K.without(box, lg, P.data, H.data.games, {stat: d.dataset.stat, line: +d.dataset.line});
        } catch (x) { K.error(box, x, go); }
      };
      go();
    }, true);
    const keep = (list, text) => { undo = text ? {text, list: C.list(lg)} : null; C.save(lg, list); if (B) { items = list; show(); } load(); };
    el.vtDo = {
      again: () => load(true),
      drop: b => { const it = JSON.parse(b.dataset.it); keep(C.remove(C.list(lg), it), `Removed ${it.n || 'the prop'} ${line(it.l)}.`); },
      use: b => { const it = JSON.parse(b.dataset.it); keep(C.remove(C.list(lg), it).concat(Object.assign({}, it, {l: +b.dataset.to}))); },
      clear: () => keep([], 'Comparison cleared.'),
      undo: () => keep(undo.list),
      keep: () => { C.save(lg, items); V.toast('Saved as your comparison'); T.open(href('compare', {lg}), true); },
      share: () => {
        const url = location.origin + '/' + href('compare', {lg, c: C.shareString(C.list(lg))}), out = body.querySelector('.vt-url');
        const show = ok => { out.hidden = false; out.innerHTML = `<label>${ok ? 'Link copied' : 'Copy this link'}<input readonly value="${esc(url)}"></label>`; if (!ok) out.querySelector('input').select(); };
        try { navigator.clipboard.writeText(url).then(() => show(true), () => show(false)); } catch (e) { show(false); }
      }
    };
    load();
  };
})();
