/* bl-1222 (SCOUT_BOOKS_ON_CARDS): the card's Lines block. Every book's line for the player, stat and period on screen, best first for
   the side on screen, under the selected line and above the tabs. The server (card_books.py) collects, orders and compares; this file
   prints. One small read per prop while its card is open. Display only: no chance, grade or stake is worked out here. */
(function () {
  'use strict';
  var FIRST = 5, FRESH = 60000, RETRY = 20000, KEEP = 48;
  var num = function (v) { return typeof v === 'number' && isFinite(v); };
  var esc = function (s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]; }); };
  var word = function (side) { return side === 'under' ? 'Under' : 'Over'; };

  /* "2 apps" where only pick'em apps are counted, "books" as soon as a sportsbook or an exchange is among them: the board's own rule
     (upgrade-hub.js APP_IDS; tests/test_launch_board_browser.py holds the two lists together) */
  var APP_IDS = ['prizepicks', 'underdog', 'sleeper', 'dabble', 'splash', 'epick', 'hotstreak', 'betr', 'parlayplay'];
  function places(n, books) {
    var apps = n > 0 && books.every(function (b) { return APP_IDS.indexOf(String(b).split(':').pop().toLowerCase()) >= 0; });
    return n + (apps ? ' app' : ' book') + (n === 1 ? '' : 's');
  }
  var bookOf = function (x) { return x.book; };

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

  /* A quote may outlive the source of its displayed chance. Preserve the
     book price and the cached response. Only an exact live read can stand in. */
  function liveRow(doc, x, now) {
    if (!x || !alive(x, now)) return null;
    if (x.chance_until == null || Date.parse(x.chance_until) > now || doc.lines.some(function (y) {
      return y && y.id && alive(y, now) && y.line === x.line && y.p_over === x.p_over && y.p_under === x.p_under;
    })) return x;
    return Object.assign({}, x, {p_over: null, p_under: null, track: false});
  }

  /* one-1: a line has one chance at every app; its letter also counts what the app pays. Where the letters differ each row names its own. */
  function letters(rows) {
    var mark = function (x) { return x.grade ? x.grade + ' ' + x.side : ''; }, all = new Set(rows.map(mark).filter(Boolean)), at = {};
    rows.forEach(function (x) { if (x.grade) (at[x.line + ' ' + x.side] = at[x.line + ' ' + x.side] || new Set()).add(x.grade); });
    return {show: all.size > 1, pay: function (line, side) {      /* the sentence about one chance stands only over rows that show one */
      var s = at[line + ' ' + side], p = new Set(rows.filter(function (x) { return x.line === line; }).map(function (x) { return chance(x, side); }).filter(Boolean));
      return !!s && s.size > 1 && p.size === 1;
    }};
  }
  function letter(x, ctx) {
    if (!ctx.letters || !x.grade) return '';
    return '<small class="bl-gr"><span class="bl-sr">, grade </span>' + esc(x.grade) + (x.side === ctx.side ? '' : ' ' + word(x.side)) + '</small>';
  }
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
      + '<span class="bl-ch">' + (c ? '<span class="bl-sr">Chance, ' + word(ctx.side) + ' </span>' + c + letter(x, ctx) : '<span aria-hidden="true">—</span>') + '</span>'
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
    var pick = function (list) { return (list || []).map(function (i) { return liveRow(doc, doc.lines[i], ctx.now); }).filter(Boolean); };
    var mains = pick(doc[ctx.side].order), other = pick(doc.other);
    if (!mains.length) return '';
    var v = doc[ctx.side].say, whole = mains.length === doc[ctx.side].order.length;
    ctx.best = {};
    if (whole && v && v.kind === 'better' && v.books.length * 2 <= mains.length) v.books.forEach(function (b) { ctx.best[b + '|' + v.line] = true; });
    var marks = letters(mains.concat(other)), why = marks.pay(ctx.here.line, ctx.side);
    ctx.letters = marks.show;
    var shown = ctx.all ? mains : mains.slice(0, FIRST);
    if (!ctx.all && ctx.id) mains.slice(FIRST).forEach(function (x) { if (x.id === ctx.id) shown = shown.slice(0, FIRST - 1).concat([x]); });
    var n = mains.length, hidden = n - shown.length + other.length;
    var line = whole ? say(doc, ctx.side, ctx.here, ctx.odds, ctx.names || function () { return ''; }) : '';
    return '<section class="bl" aria-label="Lines at every book"><header><h4>Lines</h4><span>' + places(n, mains.map(bookOf)) + '</span></header>'
      + (line ? '<p class="bl-say">' + esc(line) + '</p>' : '')
      + (why ? '<p class="bl-why">' + word(ctx.side) + ' ' + esc(ctx.here.line) + ' has one chance at every app. The letter also counts the payout: where this side pays less than a standard pick, the letter is lower.</p>' : '')
      + '<div class="bl-cols" aria-hidden="true"><span>Book</span><span>Line</span><span>Grader</span><span>Over</span><span>Under</span></div>'
      + '<ul>' + shown.map(function (x, i) { return rowHtml(x, i, ctx); }).join('') + '</ul>'
      + (ctx.all && other.length ? '<h5>Other lines</h5><ul>' + other.map(function (x, i) { return rowHtml(x, i, ctx); }).join('') + '</ul>' : '')
      + (hidden > 0 || ctx.all && (n > FIRST || other.length) ? '<button type="button" class="bl-all" data-bl-all aria-expanded="' + (ctx.all ? 'true' : 'false') + '">'
        + (ctx.all ? 'Show fewer' : n > shown.length ? 'Show all ' + places(n, mains.map(bookOf)) : 'Show ' + other.length + ' other ' + (other.length === 1 ? 'line' : 'lines')) + '</button>' : '')
      + '</section>';
  }
  /* The Lines tab's own tables from the same answer: the same books, times and prices as the block above the tabs (Dec 24, 2026: the tab
     read the card's older copy: PrizePicks twice, 19 minutes against 3, a book missing, "Best" on both sides of one number). */
  function bestAt(doc, x, side) {
    var v = doc[side] && doc[side].say;
    if (!v || x.line !== v.line) return false;
    return v.price ? v.price.book === x.book : v.kind === 'better' && v.books.length * 2 <= doc[side].order.length && v.books.indexOf(x.book) >= 0;      /* the block's own rule: a line most books have is not marked */
  }
  function tabRows(doc, ctx) {
    var ids = doc[ctx.side].order.concat(doc.other || []);
    return ids.map(function (i) { return doc.lines[i]; }).filter(function (x) { return x && alive(x, ctx.now); });
  }
  function tabHtml(doc, ctx) {
    var rows = tabRows(doc, ctx), whole = rows.length === doc[ctx.side].order.length + (doc.other || []).length;
    var cell = function (x, sd) {
      if (x.reported) return sd === 'over' ? '<td>Line only</td>' : '<td class="h-odds-na"></td>';
      var t = price(x, sd, ctx.odds), b = whole && bestAt(doc, x, sd);
      return t === '—' ? '<td class="h-odds-na"></td>' : '<td class="' + (b ? 'is-best' : '') + '">' + esc(t) + (b ? ' <span class="h-odds-best">Best</span>' : '') + '</td>';
    };
    return rows.map(function (x) {
      var tag = {goblin: 'Goblin', demon: 'Demon', 'over only': 'Over only', 'under only': 'Under only'}[x.line_type] || '', at = ago(x, ctx.now);
      at = at ? 'checked ' + at.charAt(0).toLowerCase() + at.slice(1) : '';
      return '<tr class="' + (x.id && x.id === ctx.id ? 'is-selected' : '') + '"><th scope="row">' + esc(x.book_label) + (tag ? ' <small>' + tag + '</small>' : '')
        + (at ? '<small class="h-odds-seen-m">' + esc(at) + '</small>' : '') + '</th><td>' + (x.line === ctx.here.line ? '<b>' + esc(x.line) + '</b>' : esc(x.line)) + '</td>'
        + cell(x, 'over') + cell(x, 'under') + '<td class="h-odds-seen">' + (x.seen_at ? '<time datetime="' + esc(x.seen_at) + '">' + esc(at) + '</time>' : '') + '</td></tr>';
    }).join('');
  }
  /* the side's best line in one row, or null when the answer names none */
  function tabBest(doc, side, odds) {
    var v = doc[side] && doc[side].say;
    if (!v) return null;
    return {line: v.line, who: v.price ? v.price.label : v.kind === 'better' ? v.label + (v.books.length > 1 ? ' and ' + (v.books.length - 1) + ' more' : '') : v.kind === 'only' ? v.label + ' only' : 'Same at every book',
      price: v.price ? price({over: v.price, under: v.price, price_kind: v.price.price_kind, book: v.price.book}, side, odds) : '', books: v.books, book: v.price ? v.price.book : v.book, kind: v.price ? 'price' : v.kind};
  }
  var waiting = function (n) {
    var rows = '';
    for (var i = 0; i < Math.max(1, Math.min(FIRST, n || 1)); i++) rows += '<li><span class="bl-row bl-wait"></span></li>';
    return '<section class="bl" aria-label="Lines at every book" aria-busy="true"><header><h4>Lines</h4></header><p class="bl-say bl-wait-say">Reading every book</p><ul>' + rows + '</ul></section>';
  };
  /* live4-1225: the answer may be made of a board up to a minute older (or newer) than the rows on screen, and a reading can fail. A line
     that is a row of the board says what that row says now: its line, chance, side and letter; a book's own line keeps the chance its
     number has on the board. With one line moved, what was compared over all of them (the sentence, the best line, "Best") is of another
     moment: moved = it is left out until the next answer. doc itself is never changed.
     r = the row the card stands on, row(id) = the board's row or nothing, offers = the prop's rows on the board. */
  function onScreen(doc, r, row, offers) {
    var idOf = function (q) { return [q.sport, q.offer.platform, q.offer.offer_id].join('|'); }, named = {}, was = {}, now = {}, moved = false;
    var rows = [r].concat((offers || []).filter(function (q) { return idOf(q) !== idOf(r) && row(idOf(q)); }));
    doc.lines.forEach(function (x) { if (x.id) named[x.id] = true; });
    /* a feed that gives a moved line a new id: the book's line that left the board is its one line of that kind the answer does not name */
    var next = function (x) {
      var kind = function (t) { return t === 'main' || t === 'balanced' || t === 'book line' ? 'standard' : t || 'standard'; };
      var left = doc.lines.filter(function (y) { return y.id && y.book === x.book && kind(y.line_type) === kind(x.line_type) && y.id !== idOf(r) && !row(y.id); });
      var come = rows.filter(function (q) { return q.offer.platform === x.book && kind(q.market.line_type) === kind(x.line_type) && !named[idOf(q)]; });
      return left.length === 1 && come.length === 1 ? come[0] : null;
    };
    var lines = doc.lines.map(function (x) {
      var q = x.id && (x.id === idOf(r) ? r : row(x.id) || next(x));
      if (!q || !q.scout || !num(+q.offer.line)) return x;
      var s = q.scout, d = s.shown && s.shown.basis === 'excl_push' && num(s.shown.p_push) ? s.shown : s, no = s.chance_withheld, y = Object.assign({}, x, {id: idOf(q), line: +q.offer.line});
      ['p_over', 'p_under', 'side', 'grade'].forEach(function (k) { delete y[k]; });
      if (!no && num(d.p_over)) y.p_over = d.p_over;
      if (!no && num(d.p_under)) y.p_under = d.p_under;
      if (s.grade && !s.hold) { y.side = s.side; y.grade = s.grade; }
      ['over', 'under'].forEach(function (sd) { if (q.offer[sd] && q.offer[sd].offered === false) y[sd] = null; });      /* a side the app took down stays down */
      if (Date.parse(q.offer.expires_at) < Date.parse(y.expires_at || '9999')) y.expires_at = q.offer.expires_at;
      if (y.line !== x.line) {                               /* another line has its own price, time and end; a saved pick is of the line the server knows */
        moved = true;
        ['over', 'under'].forEach(function (sd) {
          var v = q.offer[sd], p = v && v[{ask: 'ask', multiplier: 'payout'}[x.price_kind] || 'price'];
          y[sd] = v && v.offered ? {offered: true, price: num(p) && p > 0 ? p : null} : null;
        });
        y.seen_at = q.offer.seen_at; y.expires_at = q.offer.expires_at; delete y.track;
      }
      if (num(x.p_over) || num(x.p_under)) was[x.line] = true;
      if ((num(y.p_over) || num(y.p_under)) && (!now[y.line] || y.book === 'prizepicks' || y.book === 'underdog')) now[y.line] = y;
      return y;
    }).map(function (x) {
      if (x.id || !now[x.line] && !was[x.line]) return x;
      var y = Object.assign({}, x), q = now[x.line] || {};
      ['p_over', 'p_under'].forEach(function (k) { if (num(q[k])) y[k] = q[k]; else delete y[k]; });
      return y;
    });
    var mine = doc.lines.some(function (x) { return x.id === idOf(r); }) || !lines.some(function (x) { return x.book === r.offer.platform; }) || lines.some(function (x) { return x.book === r.offer.platform && x.line === +r.offer.line; });
    if (!mine) moved = true;                                 /* the answer does not know the card's own line yet */
    var part = function (sd) { return moved ? {order: doc[sd].order, say: null} : doc[sd]; };
    return Object.assign({}, doc, {lines: lines, over: part('over'), under: part('under'), moved: moved});
  }
  /* The block for one answer; '' when no book lists the prop. */
  function html(doc, ctx) {
    var pick = function (list) { return (list || []).map(function (i) { return doc.lines[i]; }).filter(function (x) { return x && alive(x, ctx.now); }); };
    var mains = pick(doc[ctx.side].order), other = pick(doc.other);
    if (!mains.length) return '';
    var v = doc[ctx.side].say, whole = mains.length === doc[ctx.side].order.length;
    ctx.best = {};
    if (v && v.kind === 'better' && v.books.length * 2 <= mains.length) v.books.forEach(function (b) { ctx.best[b + '|' + v.line] = true; });
    var marks = letters(mains.concat(other)), why = marks.pay(ctx.here.line, ctx.side);
    ctx.letters = marks.show;
    var shown = ctx.all ? mains : mains.slice(0, FIRST);
    if (!ctx.all && ctx.id) mains.slice(FIRST).forEach(function (x) { if (x.id === ctx.id) shown = shown.slice(0, FIRST - 1).concat([x]); });
    var n = mains.length, hidden = n - shown.length + other.length;
    var line = whole ? say(doc, ctx.side, ctx.here, ctx.odds, ctx.names || function () { return ''; }) : '';
    return '<section class="bl" aria-label="Lines at every book"><header><h4>Lines</h4><span>' + places(n, mains.map(bookOf)) + '</span></header>'
      + (line ? '<p class="bl-say">' + esc(line) + '</p>' : '')
      + (why ? '<p class="bl-why">' + word(ctx.side) + ' ' + esc(ctx.here.line) + ' has one chance at every app. The letter also counts the payout: where this side pays less than a standard pick, the letter is lower.</p>' : '')
      + '<div class="bl-cols" aria-hidden="true"><span>Book</span><span>Line</span><span>Grader</span><span>Over</span><span>Under</span></div>'
      + '<ul>' + shown.map(function (x, i) { return rowHtml(x, i, ctx); }).join('') + '</ul>'
      + (ctx.all && other.length ? '<h5>Other lines</h5><ul>' + other.map(function (x, i) { return rowHtml(x, i, ctx); }).join('') + '</ul>' : '')
      + (hidden > 0 || ctx.all && (n > FIRST || other.length) ? '<button type="button" class="bl-all" data-bl-all aria-expanded="' + (ctx.all ? 'true' : 'false') + '">'
        + (ctx.all ? 'Show fewer' : n > shown.length ? 'Show all ' + places(n, mains.map(bookOf)) : 'Show ' + other.length + ' other ' + (other.length === 1 ? 'line' : 'lines')) + '</button>' : '')
      + '</section>';
  }
  /* The Lines tab's own tables from the same answer: the same books, times and prices as the block above the tabs (Dec 24, 2026: the tab
     read the card's older copy: PrizePicks twice, 19 minutes against 3, a book missing, "Best" on both sides of one number). */
  function bestAt(doc, x, side) {
    var v = doc[side] && doc[side].say;
    if (!v || x.line !== v.line) return false;
    return v.price ? v.price.book === x.book : v.kind === 'better' && v.books.length * 2 <= doc[side].order.length && v.books.indexOf(x.book) >= 0;      /* the block's own rule: a line most books have is not marked */
  }
  function tabRows(doc, ctx) {
    var ids = doc[ctx.side].order.concat(doc.other || []);
    return ids.map(function (i) { return doc.lines[i]; }).filter(function (x) { return x && alive(x, ctx.now); });
  }
  function tabHtml(doc, ctx) {
    var rows = tabRows(doc, ctx), whole = rows.length === doc[ctx.side].order.length + (doc.other || []).length;
    var cell = function (x, sd) {
      if (x.reported) return sd === 'over' ? '<td>Line only</td>' : '<td class="h-odds-na"></td>';
      var t = price(x, sd, ctx.odds), b = whole && bestAt(doc, x, sd);
      return t === '—' ? '<td class="h-odds-na"></td>' : '<td class="' + (b ? 'is-best' : '') + '">' + esc(t) + (b ? ' <span class="h-odds-best">Best</span>' : '') + '</td>';
    };
    return rows.map(function (x) {
      var tag = {goblin: 'Goblin', demon: 'Demon', 'over only': 'Over only', 'under only': 'Under only'}[x.line_type] || '', at = ago(x, ctx.now);
      at = at ? 'checked ' + at.charAt(0).toLowerCase() + at.slice(1) : '';
      return '<tr class="' + (x.id && x.id === ctx.id ? 'is-selected' : '') + '"><th scope="row">' + esc(x.book_label) + (tag ? ' <small>' + tag + '</small>' : '')
        + (at ? '<small class="h-odds-seen-m">' + esc(at) + '</small>' : '') + '</th><td>' + (x.line === ctx.here.line ? '<b>' + esc(x.line) + '</b>' : esc(x.line)) + '</td>'
        + cell(x, 'over') + cell(x, 'under') + '<td class="h-odds-seen">' + (x.seen_at ? '<time datetime="' + esc(x.seen_at) + '">' + esc(at) + '</time>' : '') + '</td></tr>';
    }).join('');
  }
  /* the side's best line in one row, or null when the answer names none */
  function tabBest(doc, side, odds) {
    var v = doc[side] && doc[side].say;
    if (!v) return null;
    return {line: v.line, who: v.price ? v.price.label : v.kind === 'better' ? v.label + (v.books.length > 1 ? ' and ' + (v.books.length - 1) + ' more' : '') : v.kind === 'only' ? v.label + ' only' : 'Same at every book',
      price: v.price ? price({over: v.price, under: v.price, price_kind: v.price.price_kind, book: v.price.book}, side, odds) : '', books: v.books, book: v.price ? v.price.book : v.book, kind: v.price ? 'price' : v.kind};
  }
  var waiting = function (n) {
    var rows = '';
    for (var i = 0; i < Math.max(1, Math.min(FIRST, n || 1)); i++) rows += '<li><span class="bl-row bl-wait"></span></li>';
    return '<section class="bl" aria-label="Lines at every book" aria-busy="true"><header><h4>Lines</h4></header><p class="bl-say bl-wait-say">Reading every book</p><ul>' + rows + '</ul></section>';
  };
  if (typeof module === 'object' && module.exports) { module.exports = {price: price, ago: ago, say: say, html: html, tabHtml: tabHtml, tabBest: tabBest, onScreen: onScreen}; return; }

  /* ---------------------------------------------------------------- the card */
  var V = window.ScoutV3;
  if (!V) return;
  var DOCS = {}, UI = {}, timer = 0, next = 0, redraw = null, shown = null, card = null, sideOn = 'over', moved = 0;
  var propOf = function (r) { return [r.event && r.event.id, r.player && r.player.key, r.market && r.market.stat, r.market && r.market.period].join('|'); };
  var isDoc = function (d) { return !!d && Array.isArray(d.lines) && !!d.over && Array.isArray(d.over.order) && !!d.under && Array.isArray(d.under.order); };
  /* cards-1222: the lines that came with a card's early copy (player.js many). The card opens with its block in place; later it reads its
     own, as ever. The newest answer is kept, and never one for another prop. */
  V.bookLinesHeld = function (r, d, at) {
    var prop = propOf(r), key = r.sport + '|' + prop, e = DOCS[key];
    if (!isDoc(d) || d.prop !== prop || d.sport !== r.sport || e && (e.busy || e.refused || e.retryAt || (e.received || e.at) >= at)) return;
    var received = at;   /* again moves only the next read, never the receipt used to reject an older preview */
    if (d.again > 0) at += d.again * 1000 - FRESH;      /* made from a copy a few minutes old: shown as the card opens, and read again then */
    delete DOCS[key];
    DOCS[key] = {doc: d, at: at, received: received, tried: at, busy: false, fail: false};
    var keys = Object.keys(DOCS), open = shown && shown.sport + '|' + propOf(shown);
    keys.slice(0, Math.max(0, keys.length - KEEP)).forEach(function (k) { if (!DOCS[k].busy && k !== open) delete DOCS[k]; });
  };
  function load(key, sport, prop, model) {
    var e = DOCS[key] || (DOCS[key] = {doc: null, at: 0, tried: 0, busy: false});
    if (e.busy || e.refused || (e.retryAt ? Date.now() < e.retryAt : e.tried && Date.now() - e.tried < (e.doc ? FRESH : RETRY))) return e;
    if (e.doc && Date.now() - e.at < FRESH) return e;
    e.busy = true; e.tried = Date.now(); e.retryAt = 0;
    model.api('card-lines?sport=' + encodeURIComponent(sport) + '&prop=' + encodeURIComponent(prop)).then(function (d) {
      if (isDoc(d) && d.sport === sport && d.prop === prop) {
        e.doc = d; e.received = e.at = Date.now(); e.fail = false; e.misses = 0;
        if (!(d.again > 0)) e.asks = 0;
        else if ((e.asks = (e.asks || 0) + 1) < 5) e.at = e.tried = Date.now() - FRESH + d.again * 1000;      /* a copy from a few minutes ago: the newest one is seconds away */
      } else e.fail = true;
    }, function (err) {
      e.fail = true;
      if (err && (err.status === 401 || err.status === 403)) {
        e.doc = null; e.refused = true; return;
      }
      if (!err || !(err.name === 'AbortError' || err.status === 429 || err.status === 503 && err.doc &&
          ['lines_unavailable', 'temporarily_busy', 'busy'].indexOf(err.doc.error) >= 0)) return;
      e.misses = (e.misses || 0) + 1;
      var delay = e.misses <= 3 ? 4000 * Math.pow(2, e.misses - 1) + Math.random() * 500 : (e.doc ? FRESH : RETRY);
      e.retryAt = Math.max(err.retryAt || 0, Date.now() + delay);
    }).then(function () {      /* the last answer stays until its own quotes expire */
      e.busy = false;
      var keys = Object.keys(DOCS);
      var open = shown && shown.sport + '|' + propOf(shown);
      keys.slice(0, Math.max(0, keys.length - KEEP)).forEach(function (k) { if (!DOCS[k].busy && k !== open) delete DOCS[k]; });
      if (redraw && key === open) redraw();
    });
    return e;
  }
  function tick(doc, now) {
    clearTimeout(timer);
    var wait = 30000;
    function sooner(raw) {
      var t = Date.parse(raw || '');
      if (t > now) wait = Math.min(wait, Math.ceil(t - now));
    }
    if (doc) doc.lines.forEach(function (x) { sooner(x.expires_at); sooner(x.chance_until); });
    timer = setTimeout(function () { var card = document.getElementById('hub-card'); if (redraw && card && !card.hidden && !document.hidden) redraw(); }, wait);
  }
  /* the open card asks again as soon as that newest copy may be there (its own answer's, or the one that came with the early copy) */
  function soon(e) {
    clearTimeout(next);
    if (e.busy || e.refused) return;
    var due = e.retryAt ? (e.misses <= 3 && e.retryAt) : (!e.fail && e.doc && e.doc.again > 0 && (e.asks || 0) < 5 && e.tried + FRESH);
    if (!due) return;
    next = setTimeout(function () {
      var box = document.getElementById('hub-card');
      if (!redraw || !box || box.hidden || document.hidden || !shown || DOCS[shown.sport + '|' + propOf(shown)] !== e) return;
      if (due > Date.now()) soon(e); else redraw();
    }, Math.min(2147483600, Math.max(0, due - Date.now()) + 40));
  }
  var seenNow = function (doc, r, model) {
    if (!window.ScoutLiveSteps) return doc;
    var recs = V.boardRecs ? V.boardRecs() : {}, h = window.scoutLiveHooks;
    return onScreen(doc, r, function (id) { var q = recs[id]; return q && h && h.kin ? h.kin(q) : q; }, model.offers);
  };
  /* r = the line on screen, model = the card's own model, side = the side on screen */
  V.bookLines = function (r, model, side, odds, again) {
    if (!r || !model || !model.features || model.features.card_lines !== true || !r.event || !r.player || !r.market) return '';
    if (window.ScoutLiveSteps) FRESH = 30000;                /* live-1223: as often as the server makes a new one */
    redraw = again; shown = r; card = model; sideOn = side === 'under' ? 'under' : 'over';
    var prop = propOf(r), key = r.sport + '|' + prop, e = load(key, r.sport, prop, model), ui = UI[key] || {};
    var now = model.now ? model.now() : Date.now();
    tick(e.doc, now);
    soon(e);
    if (!e.doc && e.misses && !e.refused) return '<section class="bl" role="status"><header><h4>Lines</h4></header><p class="bl-say">' +
      (e.misses <= 3 ? 'Book lines are delayed. Checking again…' : 'Book lines are temporarily unavailable.') + '</p></section>';
    if (!e.doc) return e.fail ? '' : waiting((model.offers || []).length);
    var mine = model.mine ? model.mine() : [];
    return html(seenNow(e.doc, r, model), {side: sideOn, track: ui.track, tracked: function (x, sd) {
      return mine.some(function (m) { return m.platform === x.book && m.nick === r.player.key && m.prop === r.market.stat && m.line === x.line && m.side.toLowerCase() === sd && m.match_slug === r.event.id && m.scope === r.market.period; });
    }, id: [r.sport, r.offer.platform, r.offer.offer_id].join('|'), here: {book: r.offer.platform === 'kalshi_props' ? 'kalshi' : r.offer.platform, line: r.offer.line},
      now: now, all: !!ui.all, open: ui.open, odds: function (v) { return odds('decimal', v); }, logo: V.bookLogo || function () { return ''; }});
  };
  /* The open card's Lines tab, printed from the block's own answer. Nothing is touched before that answer is there. */
  V.bookLinesTab = function (body, r, odds) {
    var e = shown && r && propOf(r) === propOf(shown) && r.sport === shown.sport && DOCS[r.sport + '|' + propOf(r)], d = e && e.doc, px = function (v) { return odds('decimal', v); };
    if (!d || !card) return false;
    d = seenNow(d, r, card);
    var set = function (n, h) { if (n && (n.__bl !== h || n.__got !== n.innerHTML)) { n.innerHTML = h; n.__bl = h; n.__got = n.innerHTML; } };
    var now = card.now ? card.now() : Date.now(), ctx = {side: sideOn, id: [r.sport, r.offer.platform, r.offer.offer_id].join('|'), here: {line: r.offer.line}, now: now, odds: px};
    var rows = tabRows(d, ctx), sec = body.querySelector('.h-odds'), n = rows.length, m = new Set(rows.map(function (x) { return x.book; })).size;
    if (sec && (n || d.lines.length)) {
      set(sec.querySelector('.h-odds-table tbody'), tabHtml(d, ctx));
      set(sec.querySelector('.h-sec-head small'), n + (n === 1 ? ' line' : ' lines') + ' · ' + places(m, rows.map(bookOf)));
      set(sec.querySelector('.h-history-note'), 'Best marks a line another book does not have: the Over’s lowest, the Under’s highest, or the better sportsbook price at that line. Odds are shown for comparison: they never move Grader’s grade.');
    }
    var best = body.querySelector('.h-best-lines table tbody');
    if (best) ['over', 'under'].forEach(function (sd, i) {
      var b = tabBest(d, sd, px), tr = best.rows[i];
      if (!tr || tr.cells.length < 4) return;
      if (d[sd].order.some(function (j) { return !alive(d.lines[j], now); })) {
        [1, 2, 3].forEach(function (j) { set(tr.cells[j], '—'); });
        return;
      }
      if (d.moved) [1, 2, 3].forEach(function (j) { set(tr.cells[j], '—'); });      /* compared over lines that have moved since */
      if (!b) return;
      var had = tr.__had || (tr.__had = {text: tr.cells[1].textContent, price: tr.cells[2].textContent, needs: tr.cells[3].textContent});
      var same = b.kind === 'better' && had.text.indexOf(String(b.line)) === 0 && had.text.indexOf(d[sd].say.label) > 0;
      set(tr.cells[1], '<b>' + esc(b.line) + '</b> <small>' + esc(b.who) + '</small>');
      set(tr.cells[2], esc(b.price || (same ? had.price : '—')));
      set(tr.cells[3], esc(same ? had.needs : '—'));
    });
    var at = {};
    d.lines.forEach(function (x) { if (x.id) at[x.id] = x; });
    body.querySelectorAll('.h-line-shop [data-hub="detail-line"]').forEach(function (b) {      /* its rows open a line; their time is the same check */
      var x = at[b.dataset.id], tr = b.closest('tr'), td = tr && tr.lastElementChild;
      if (x && x.seen_at && td && !td.children.length) { var t = ago(x, now); t = t.charAt(0).toLowerCase() + t.slice(1); if (td.textContent !== t) td.textContent = t; }
    });
    return true;
  };
  /* live-1223: a line of the prop on the open card moved: its block is read again now, not at its next turn */
  document.addEventListener('scout-live-moved', function (ev) {
    var key = shown && shown.sport + '|' + propOf(shown), e = key && DOCS[key], card = document.getElementById('hub-card');
    if (!e || !redraw || !card || card.hidden || !ev.detail.props.has(key)) return;
    redraw();                                                  /* live4-1225: another app's row of the prop moved: said at once */
    if (e.busy) return;
    /* live-1225: after a regrade hundreds of open cards hear it in the same second: each reads at a moment of its own */
    clearTimeout(moved);
    moved = setTimeout(function () {
      if (e.busy || !redraw || card.hidden || !shown || shown.sport + '|' + propOf(shown) !== key) return;
      e.at = e.tried = 0;
      redraw();
    }, Math.random() * 3000);
  });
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
