/* bl-1222 (SCOUT_BOOKS_ON_CARDS): the card's Lines block. Every book's line for the player, stat and period on screen, best first for
   the side on screen, under the selected line and above the tabs. The server (card_books.py) collects, orders and compares; this file
   prints. One small read per prop while its card is open. Display only: no chance, grade or stake is worked out here. */
(function () {
  'use strict';
  var FIRST = 5, FRESH = 60000, RETRY = 20000, KEEP = 48;
  var num = function (v) { return typeof v === 'number' && isFinite(v); };
  var esc = function (s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]; }); };
  var word = function (side) { return side === 'under' ? 'Under' : 'Over'; };

  /* ---------------------------------------------------------------- text (pure: the unit tests read these) */
  function price(x, side, odds) {
    var v = x[side];
    if (!v) return x.reported ? '' : '—';
    if (!num(v.price)) return 'Offered';                       /* PrizePicks standard: the entry sets the payout, not this side */
    if (x.price_kind === 'decimal') return x.book === 'underdog' || x.book === 'epick' ? v.price.toFixed(2) : odds(v.price);
    if (x.price_kind === 'multiplier') return v.price.toFixed(2) + 'x';
    if (x.price_kind === 'chance') return (v.price * 100).toFixed(1) + '%';
    if (x.price_kind === 'ask') return +(v.price * 100).toFixed(1) + '¢';
    return v.price.toFixed(2);
  }
  function ago(x, now) {
    var t = Date.parse(x.seen_at || '');
    if (!isFinite(t)) return '';
    var m = Math.max(0, Math.floor((now - t) / 60000));
    return m < 1 ? 'Just now' : m < 60 ? m + ' min ago' : Math.floor(m / 60) + ' h ago';
  }
  var chance = function (x, side) { var p = x[side === 'under' ? 'p_under' : 'p_over']; return num(p) ? (p * 100).toFixed(1) + '%' : ''; };
  /* One sentence, from the server's verdict. here = the line on screen {book, line}. */
  function say(doc, side, here, odds, names) {
    var v = doc[side] && doc[side].say, w = word(side);
    if (!v) return '';
    var more = v.books.length - 1, at = names(v.book) || v.label;
    var pay = v.price ? (names(v.price.book) || v.price.label) + ' ' + price({over: v.price, under: v.price, price_kind: v.price.price_kind, book: v.price.book}, side, odds) : '';
    if (v.kind === 'only') return 'Only ' + at + ' lists this prop right now.';
    if (v.kind === 'same') return 'Same line everywhere.' + (pay ? ' Best sportsbook price: ' + pay + '.' : '');
    if (v.kind === 'price') return pay ? 'Best sportsbook price for the ' + w + ' ' + v.line + ': ' + pay + '.' : '';
    var mine = here && here.line === v.line;
    if (mine) return 'Best line for the ' + w + ': ' + v.line + '.' + (pay && v.price.book !== here.book ? ' Best sportsbook price: ' + pay + '.' : '');
    return 'Line is better at ' + at + (more > 0 ? ' and ' + more + ' more' : '') + ': ' + w + ' ' + v.line + '.';
  }
  var alive = function (x, now) { var t = Date.parse(x.expires_at || ''); return !isFinite(t) || t > now; };

  function rowHtml(x, i, ctx) {
    var on = x.id && x.id === ctx.id, open = !x.id && ctx.open === x.book + '|' + x.line, best = ctx.best[x.book + '|' + x.line];
    var tag = {goblin: 'Goblin', demon: 'Demon', 'over only': 'Over only', 'under only': 'Under only'}[x.line_type] || '';
    var c = chance(x, ctx.side);
    var cell = function (sd) {
      var t = price(x, sd, ctx.odds);
      return '<span class="bl-px' + (sd === ctx.side ? ' is-side' : '') + (t === 'Offered' || t === '—' ? ' is-word' : '') + '"><span class="bl-sr">' + word(sd) + ' </span>' + esc(t) + '</span>';
    };
    var body = '<span class="bl-bk">' + (ctx.logo(x.book) || '<i class="bl-nologo" aria-hidden="true">' + esc(x.book_label.charAt(0)) + '</i>')
      + '<span class="bl-nm"><b>' + esc(x.book_label) + '</b><small>' + (tag ? esc(tag) + ' · ' : '') + esc(ago(x, ctx.now)) + '</small></span></span>'
      + '<span class="bl-ln' + (best ? ' is-best' : '') + '"><span class="bl-sr">Line </span>' + esc(x.line) + '</span>'
      + '<span class="bl-ch">' + (c ? '<span class="bl-sr">Chance, ' + word(ctx.side) + ' </span>' + c : '<span aria-hidden="true">—</span>') + '</span>'
      + (x.reported ? '<span class="bl-px is-word bl-rep">Line only</span>' : cell('over') + cell('under'));
    var act = x.id ? 'data-hub="card-line" data-id="' + esc(x.id) + '"' + (on ? ' aria-current="true"' : '')
      : 'data-bl-open="' + esc(x.book + '|' + x.line) + '" aria-expanded="' + (open ? 'true' : 'false') + '"';
    var html = '<li><button type="button" class="bl-row' + (on ? ' is-on' : '') + '" ' + act + '>' + body + '</button>';
    if (open || on && (x.track || x.link)) {
      var o = chance(x, 'over'), u = chance(x, 'under'), t = ctx.track || {}, can = x.track && x[ctx.side] && num(x[ctx.side].price), mine = can && ctx.tracked && ctx.tracked(x, ctx.side);
      var id = x.book + '|' + x.line + '|' + ctx.side, st = t.id === id ? t : {};
      html += '<div class="bl-more">' + (open ? '<p>' + (o || u ? '<b>Grader at ' + esc(x.line) + ':</b> ' + [o && 'Over ' + o, u && 'Under ' + u].filter(Boolean).join(' · ') + '. ' : 'Grader has no chance at ' + esc(x.line) + '. ')
          + (can ? '' : 'Slips cover PrizePicks and Underdog.') + '</p>' : '')
        + (can ? (mine || st.state === 'done' ? '<p class="bl-ok" role="status">' + word(ctx.side) + ' ' + esc(x.line) + ' is in My picks.</p>'
          : '<button type="button" class="bl-track" data-bl-track="' + esc(id) + '"' + (st.state === 'busy' ? ' aria-busy="true"' : '') + '>Track ' + word(ctx.side) + ' ' + esc(x.line) + ' at ' + esc(x.book_label) + '</button>'
            + '<small role="status">' + esc(st.text || 'Saved as one pick. Slips cover PrizePicks and Underdog.') + '</small>') : '')
        + (x.link ? '<a href="' + esc(x.link) + '" target="_blank" rel="noopener noreferrer">Open ' + esc(x.book_label) + '</a>' : '') + '</div>';
    }
    return html + '</li>';
  }
  /* The block for one answer; '' when no book lists the prop. */
  function html(doc, ctx) {
    var pick = function (list) { return (list || []).map(function (i) { return doc.lines[i]; }).filter(function (x) { return x && alive(x, ctx.now); }); };
    var mains = pick(doc[ctx.side].order), other = pick(doc.other);
    if (!mains.length) return '';
    var v = doc[ctx.side].say, whole = mains.length === doc[ctx.side].order.length;
    ctx.best = {};
    if (v && v.kind === 'better' && v.books.length * 2 <= mains.length) v.books.forEach(function (b) { ctx.best[b + '|' + v.line] = true; });
    var shown = ctx.all ? mains : mains.slice(0, FIRST);
    if (!ctx.all && ctx.id) mains.slice(FIRST).forEach(function (x) { if (x.id === ctx.id) shown = shown.slice(0, FIRST - 1).concat([x]); });
    var n = mains.length, hidden = n - shown.length + other.length;
    var line = whole ? say(doc, ctx.side, ctx.here, ctx.odds, ctx.names || function () { return ''; }) : '';
    return '<section class="bl" aria-label="Lines at every book"><header><h4>Lines</h4><span>' + n + (n === 1 ? ' book' : ' books') + '</span></header>'
      + (line ? '<p class="bl-say">' + esc(line) + '</p>' : '')
      + '<div class="bl-cols" aria-hidden="true"><span>Book</span><span>Line</span><span>Grader</span><span>Over</span><span>Under</span></div>'
      + '<ul>' + shown.map(function (x, i) { return rowHtml(x, i, ctx); }).join('') + '</ul>'
      + (ctx.all && other.length ? '<h5>Other lines</h5><ul>' + other.map(function (x, i) { return rowHtml(x, i, ctx); }).join('') + '</ul>' : '')
      + (hidden > 0 || ctx.all && (n > FIRST || other.length) ? '<button type="button" class="bl-all" data-bl-all aria-expanded="' + (ctx.all ? 'true' : 'false') + '">'
        + (ctx.all ? 'Show fewer' : n > shown.length ? 'Show all ' + n + ' books' : 'Show ' + other.length + ' other ' + (other.length === 1 ? 'line' : 'lines')) + '</button>' : '')
      + '</section>';
  }
  var waiting = function (n) {
    var rows = '';
    for (var i = 0; i < Math.max(1, Math.min(FIRST, n || 1)); i++) rows += '<li><span class="bl-row bl-wait"></span></li>';
    return '<section class="bl" aria-label="Lines at every book" aria-busy="true"><header><h4>Lines</h4></header><p class="bl-say bl-wait-say">Reading every book</p><ul>' + rows + '</ul></section>';
  };
  if (typeof module === 'object' && module.exports) { module.exports = {price: price, ago: ago, say: say, html: html}; return; }

  /* ---------------------------------------------------------------- the card */
  var V = window.ScoutV3;
  if (!V) return;
  var DOCS = {}, UI = {}, timer = 0, next = 0, redraw = null, shown = null, card = null, sideOn = 'over';
  var propOf = function (r) { return [r.event && r.event.id, r.player && r.player.key, r.market && r.market.stat, r.market && r.market.period].join('|'); };
  var pace = function () { if (window.ScoutLiveSteps) FRESH = 30000; };                          /* live-1223: as often as the server makes a new one */
  var isDoc = function (d) { return !!d && Array.isArray(d.lines) && !!d.over && !!d.under; };
  /* cards-1222: the lines that came with a card's early copy (player.js many). The card opens with its block in place; later it reads its
     own, as ever. The newest answer is kept, and never one for another prop. */
  V.bookLinesHeld = function (r, d, at) {
    pace();
    var prop = propOf(r), key = r.sport + '|' + prop, e = DOCS[key];
    if (!isDoc(d) || d.prop !== prop || d.sport !== r.sport || e && (e.busy || e.at >= at)) return;
    if (d.again > 0) at += d.again * 1000 - FRESH;      /* made from a copy a few minutes old: shown as the card opens, and read again then */
    delete DOCS[key];
    DOCS[key] = {doc: d, at: at, tried: at, busy: false, fail: false};
    var keys = Object.keys(DOCS), open = shown && shown.sport + '|' + propOf(shown);
    keys.slice(0, Math.max(0, keys.length - KEEP)).forEach(function (k) { if (!DOCS[k].busy && k !== open) delete DOCS[k]; });
  };
  function load(key, sport, prop, model) {
    var e = DOCS[key] || (DOCS[key] = {doc: null, at: 0, tried: 0, busy: false});
    if (e.busy || Date.now() - e.tried < (e.doc ? FRESH : RETRY) && e.tried) return e;
    if (e.doc && Date.now() - e.at < FRESH) return e;
    e.busy = true; e.tried = Date.now();
    model.api('card-lines?sport=' + encodeURIComponent(sport) + '&prop=' + encodeURIComponent(prop)).then(function (d) {
      if (isDoc(d)) {
        e.doc = d; e.at = Date.now(); e.fail = false;
        if (!(d.again > 0)) e.asks = 0;
        else if ((e.asks = (e.asks || 0) + 1) < 5) e.at = e.tried = Date.now() - FRESH + d.again * 1000;      /* a copy from a few minutes ago: the newest one is seconds away */
      } else e.fail = true;
    }, function () { e.fail = true; }).then(function () {      /* the last answer stays until its own quotes expire */
      e.busy = false;
      var keys = Object.keys(DOCS);
      keys.slice(0, Math.max(0, keys.length - KEEP)).forEach(function (k) { if (!DOCS[k].busy) delete DOCS[k]; });
      if (redraw) redraw();
    });
    return e;
  }
  function tick() {
    clearTimeout(timer);
    timer = setTimeout(function () { var card = document.getElementById('hub-card'); if (redraw && card && !card.hidden && !document.hidden) redraw(); }, 30000);
  }
  /* the open card asks again as soon as that newest copy may be there (its own answer's, or the one that came with the early copy) */
  function soon(e) {
    clearTimeout(next);
    if (!e.busy && e.doc && e.doc.again > 0 && (e.asks || 0) < 5) next = setTimeout(function () { var card = document.getElementById('hub-card'); if (redraw && card && !card.hidden) redraw(); }, Math.max(0, e.tried + FRESH - Date.now()) + 40);
  }
  /* r = the line on screen, model = the card's own model, side = the side on screen */
  V.bookLines = function (r, model, side, odds, again) {
    if (!r || !model || !model.features || model.features.card_lines !== true || !r.event || !r.player || !r.market) return '';
    pace();
    redraw = again; shown = r; card = model; sideOn = side === 'under' ? 'under' : 'over';
    var prop = propOf(r), key = r.sport + '|' + prop, e = load(key, r.sport, prop, model), ui = UI[key] || {};
    tick();
    soon(e);
    if (!e.doc) return e.fail ? '' : waiting((model.offers || []).length);
    var mine = model.mine ? model.mine() : [];
    return html(e.doc, {side: sideOn, track: ui.track, tracked: function (x, sd) {
      return mine.some(function (m) { return m.platform === x.book && m.nick === r.player.key && m.prop === r.market.stat && m.line === x.line && m.side.toLowerCase() === sd && m.match_slug === r.event.id && m.scope === r.market.period; });
    }, id: [r.sport, r.offer.platform, r.offer.offer_id].join('|'), here: {book: r.offer.platform === 'kalshi_props' ? 'kalshi' : r.offer.platform, line: r.offer.line},
      now: model.now ? model.now() : Date.now(), all: !!ui.all, open: ui.open, odds: function (v) { return odds('decimal', v); }, logo: V.bookLogo || function () { return ''; }});
  };
  function track(t) {
    var r = shown, key = r.sport + '|' + propOf(r), ui = UI[key] || (UI[key] = {}), id = t.getAttribute('data-bl-track'), p = id.split('|');
    if (!card || !card.trackBook || ui.track && ui.track.state === 'busy') return;
    var again = ui.track && ui.track.id === id && ui.track.idem;       /* a press repeated after a lost answer is the same press */
    var me = ui.track = {id: id, state: 'busy', text: 'Saving', idem: again || Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 12)};
    redraw();
    card.trackBook({sport: r.sport, prop: propOf(r), book: p[0], line: Number(p[1]), side: p[2], idem: me.idem}).then(function () { me.state = 'done'; }, function (e) {
      me.state = 'failed'; me.text = e && e.doc && e.doc.text || 'This pick was not saved. Try again.';
      if (e && e.status === 409) me.idem = null;
    }).then(function () { if (redraw) redraw(); });
  }
  /* live-1223: a line of the prop on the open card moved: its block is read again now, not at its next turn */
  document.addEventListener('scout-live-moved', function (ev) {
    var key = shown && shown.sport + '|' + propOf(shown), e = key && DOCS[key], card = document.getElementById('hub-card');
    if (!e || e.busy || !redraw || !card || card.hidden || !ev.detail.props.has(key)) return;
    e.at = e.tried = 0;
    redraw();
  });
  document.addEventListener('click', function (ev) {
    var tr = ev.target.closest && ev.target.closest('.v3p-lines [data-bl-track]');
    if (tr && shown && redraw) return track(tr);
    var t = ev.target.closest && ev.target.closest('.v3p-lines [data-bl-all],.v3p-lines [data-bl-open]');
    var r = t && shown;
    if (!r || !redraw) return;
    var key = r.sport + '|' + propOf(r), ui = UI[key] || (UI[key] = {}), box = t.closest('#hub-detail'), y = t.getBoundingClientRect().top, sel;
    if (t.hasAttribute('data-bl-all')) { ui.all = !ui.all; sel = '.v3p-lines [data-bl-all]'; }
    else { var k = t.getAttribute('data-bl-open'); ui.open = ui.open === k ? null : k; sel = '.v3p-lines [data-bl-open="' + (window.CSS && CSS.escape ? CSS.escape(k) : k) + '"]'; }
    redraw();
    Promise.resolve().then(function () {
      var n = box.querySelector(sel); if (!n) return;
      if (t.hasAttribute('data-bl-open') || !ui.all) { var d = n.getBoundingClientRect().top - y; if (Math.abs(d) > .5) box.scrollTop += d; }
      n.focus({preventScroll: true});
    });
  });
})();
