/* bl-1222 (SCOUT_BOOKS_ON_CARDS): the card's Lines block. Every book's line for the player, stat and period on screen, best first for
   the side on screen, under the selected line and above the tabs. The server (card_books.py) collects, orders and compares; this file
   prints. One small read per prop while its card is open. Display only: no chance, grade or stake is worked out here. */
(function () {
  'use strict';
  var FIRST = 5, FRESH = 60000, RETRY = 20000, KEEP = 24;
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
      + '<span class="bl-ch"><span class="bl-sr">Grader chance, ' + word(ctx.side) + ' </span>' + (c || '<span aria-hidden="true">—</span><span class="bl-sr">none</span>') + '</span>'
      + (x.reported ? '<span class="bl-px is-word bl-rep">Line only</span>' : cell('over') + cell('under'));
    var act = x.id ? 'data-hub="card-line" data-id="' + esc(x.id) + '"' + (on ? ' aria-current="true"' : '')
      : 'data-bl-open="' + esc(x.book + '|' + x.line) + '" aria-expanded="' + (open ? 'true' : 'false') + '"';
    var html = '<li><button type="button" class="bl-row' + (on || open ? ' is-on' : '') + '" ' + act + '>' + body + '</button>';
    if (open) {
      var o = chance(x, 'over'), u = chance(x, 'under');
      html += '<p class="bl-more">' + (o || u ? '<b>Grader at ' + esc(x.line) + ':</b> ' + [o && 'Over ' + o, u && 'Under ' + u].filter(Boolean).join(' · ') + '. ' : 'Grader has no chance at ' + esc(x.line) + '. ')
        + 'Slips cover PrizePicks and Underdog.' + (x.link ? ' <a href="' + esc(x.link) + '" target="_blank" rel="noopener noreferrer">Open ' + esc(x.book_label) + '</a>' : '') + '</p>';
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
    if (v && v.kind === 'better') v.books.forEach(function (b) { ctx.best[b + '|' + v.line] = true; });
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
  var DOCS = {}, UI = {}, timer = 0, redraw = null, shown = null;
  var propOf = function (r) { return [r.event && r.event.id, r.player && r.player.key, r.market && r.market.stat, r.market && r.market.period].join('|'); };
  function load(key, sport, prop, model) {
    var e = DOCS[key] || (DOCS[key] = {doc: null, at: 0, tried: 0, busy: false});
    if (e.busy || Date.now() - e.tried < (e.doc ? FRESH : RETRY) && e.tried) return e;
    if (e.doc && Date.now() - e.at < FRESH) return e;
    e.busy = true; e.tried = Date.now();
    model.api('card-lines?sport=' + encodeURIComponent(sport) + '&prop=' + encodeURIComponent(prop)).then(function (d) {
      if (d && Array.isArray(d.lines) && d.over && d.under) { e.doc = d; e.at = Date.now(); e.fail = false; } else e.fail = true;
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
  /* r = the line on screen, model = the card's own model, side = the side on screen */
  V.bookLines = function (r, model, side, odds, again) {
    if (!r || !model || !model.features || model.features.card_lines !== true || !r.event || !r.player || !r.market) return '';
    redraw = again; shown = r;
    var prop = propOf(r), key = r.sport + '|' + prop, e = load(key, r.sport, prop, model), ui = UI[key] || {};
    tick();
    if (!e.doc) return e.fail ? '' : waiting((model.offers || []).length);
    return html(e.doc, {side: side === 'under' ? 'under' : 'over', id: [r.sport, r.offer.platform, r.offer.offer_id].join('|'), here: {book: r.offer.platform, line: r.offer.line},
      now: model.now ? model.now() : Date.now(), all: !!ui.all, open: ui.open, odds: function (v) { return odds('decimal', v); }, logo: V.bookLogo || function () { return ''; }});
  };
  document.addEventListener('click', function (ev) {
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
