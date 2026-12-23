/* app-frame.js (app-feel-1222, owner: "our app feels and act's like a site", "stop this zoomed in look"): the installed app's frame.
   Runs only under html[data-app-feel] (ui_v3.APP_MARK sets it before the first paint) and only up to 760px; a wider window gets every
   node back where the page had it. It draws nothing new about the props: it moves or presses the controls the page already has.
     1. one header: .sc-v3-bar carries the screen's title and count, the Apps picker, search and the bell; theme and help are rows in More
     2. an "i" on the other screens holds their explaining text (read from the page when it is pressed)
     3. a player card has its own bar (back, name, link, star), inside the card's dialog
     4. the board's controls are one block of 44 + 44 + 40 px that slides under the header while the list moves down; the rest is in
        one Refine sheet
     5. the bottom bar counts only real picks
     6. from the first frame every row has its final place: the picked sport is lit, and numbers wait for the real ones
   Ids and classes the native shell uses (.sc-v3-tabs [data-v3-nav], .sc-v3-scrim, .h-refresh[data-hub=refresh], #hub-card,
   #hub-detail > .v3p-tabs3, #sc-v3-more) stay as they are. */
(function () {
  'use strict';
  var D = document, root = D.documentElement, V = window.ScoutV3;
  if (!V || !root.hasAttribute('data-app-feel')) return;
  var bar = D.querySelector('.sc-v3-bar'), tabs = D.querySelector('.sc-v3-tabs');
  if (!bar || !tabs) return;
  var PHONE = window.matchMedia('(max-width:760px)'), end = bar.querySelector('.sc-appbar__end');
  function $(id) { return D.getElementById(id); }
  function text(n) { return n ? (n.textContent || '').replace(/\s+/g, ' ').trim() : ''; }
  function put(n, t) { if (n && n.textContent !== t) n.textContent = t; }
  function svg(p) { return '<svg viewBox="0 0 20 20" aria-hidden="true">' + p + '</svg>'; }
  function make(tag, cls, html) { var n = D.createElement(tag); n.className = cls; if (html) n.innerHTML = html; if (tag === 'button') n.type = 'button'; return n; }
  function watch(n, o, fn) { if (n) new MutationObserver(fn).observe(n, o); }
  var ICON = {
    back: svg('<path d="M12.5 4.5L7 10l5.5 5.5"/>'),
    info: svg('<circle cx="10" cy="10" r="7.2"/><path d="M10 9.3v4.2M10 6.4v.1"/>'),
    refine: svg('<path d="M3 6.5h6M13 6.5h4M3 13.5h3M10 13.5h7"/><circle cx="11" cy="6.5" r="1.9"/><circle cx="8" cy="13.5" r="1.9"/>'),
    link: svg('<path d="M8.4 11.6a3 3 0 004.3 0l2.5-2.5a3 3 0 00-4.3-4.3l-.8.8"/><path d="M11.6 8.4a3 3 0 00-4.3 0l-2.5 2.5a3 3 0 004.3 4.3l.8-.8"/>'),
    star: svg('<path d="M10 3l2.2 4.4 4.8.7-3.5 3.4.8 4.8L10 14l-4.3 2.3.8-4.8L3 8.1l4.8-.7z"/>'),
    close: svg('<path d="M5.5 5.5l9 9M14.5 5.5l-9 9"/>'),
    chev: svg('<path d="M8 5l5 5-5 5"/>'),
    again: svg('<path d="M16.2 10a6.2 6.2 0 11-1.9-4.4"/><path d="M16.6 2.9v3.5h-3.5"/>'),
    save: svg('<path d="M5.5 3.2h9v13.6L10 13.4l-4.5 3.4z"/>'),
    dates: svg('<rect x="3" y="4.2" width="14" height="12.6" rx="2"/><path d="M3 8.2h14M7 2.6v3M13 2.6v3"/>'),
    about: svg('<path d="M10 3l5.8 2v4.6c0 3.6-2.3 6.1-5.8 7.4-3.5-1.3-5.8-3.8-5.8-7.4V5z"/><path d="M7.6 9.8l1.8 1.8 3.2-3.4"/>')
  };

  /* ---------------------------------------------------------------- a node that moves goes back to the same place */
  var moved = [];
  function take(n, host, before) {
    if (!n || (n.parentNode === host && (!before || n.nextElementSibling === before))) return;
    if (!n.__afHome) { n.__afHome = D.createComment('af'); n.parentNode.insertBefore(n.__afHome, n); moved.push(n); }
    host.insertBefore(n, before || null);
  }
  function giveBack() {
    moved.forEach(function (n) {
      var m = n.__afHome;
      n.__afHome = null;
      if (m && m.parentNode) m.parentNode.replaceChild(n, m);
    });
    moved = [];
  }

  /* ---------------------------------------------------------------- 1. the one header */
  var SCREENS = [['guide', 'sc-guide'], ['potd', 'potd-section'], ['ml', 'v3-ml-section'], ['board', 'hub-board-section'], ['slips', 'hub-studio-section'], ['picks', 'hub-picks-section'], ['ev', 'hub-ev-section'], ['arb', 'hub-arb-section'],
    ['books', 'hub-books-section'], ['record', 'hub-record-section'], ['alerts', 'hub-alerts-section'], ['tools', 'hub-tools-section']];
  var OWN = {guide: '#sc-guide-t', potd: '#potd-section h1', ml: '#v3-ml-title'};      /* screens the page itself still names "Tools" */
  /* the explaining text at the top of each screen: off the page in the app (app-frame.css hides the same nodes), one tap away here */
  var INTRO = {
    slips: ['#hub-studio-section [data-studio-panel]:not([hidden]) .h-generator>h2', '#hub-studio-section [data-studio-panel]:not([hidden]) .h-generator>h2+p',
      '#hub-studio-section [data-studio-panel]:not([hidden]) .h-tracked-slips>header h2', '#hub-studio-section [data-studio-panel]:not([hidden]) .h-tracked-slips>header p', '#hub-studio-sync'],
    picks: ['#hub-picks-section>.h-section-head p'],
    board: ['#v3x-view-note:not([hidden])'],
    ml: ['#v3-ml-section .v3x-lit__in p'],
    ev: ['#hub-ev-section .ev-headline p', '#hub-ev-section .h-market-tools>.h-section-head p'],
    arb: ['#hub-arb-section .h-market-tools>.h-section-head p'],
    books: ['#hub-books-section .h-books-strip>.h-section-head p'],
    record: ['#hub-record-section>.h-section-head p'],
    tools: ['#hub-tools-section>.h-section-head p'],
    alerts: ['#hub-alerts-body>h2:first-child', '#hub-alerts-body>h2:first-child+p']
  };
  var head = make('div', 'af-title', '<b class="af-t"></b><span class="af-s"></span>');
  head.setAttribute('aria-hidden', 'true');                 /* the page's own h1 (kept, visually hidden) is the spoken title */
  bar.querySelector('.sc-brand').insertAdjacentElement('afterend', head);
  var info = make('button', 'sc-iconbtn af-info', ICON.info);
  info.setAttribute('data-af', 'info'); info.setAttribute('aria-haspopup', 'dialog'); info.setAttribute('aria-label', 'About this screen');
  end.insertBefore(info, end.firstChild);

  function screenNow() {
    var h = $('u-hub');
    if (!h || h.hidden) return '';
    for (var i = 0; i < SCREENS.length; i++) { var s = $(SCREENS[i][1]); if (s && !s.hidden) return SCREENS[i][0]; }
    return 'other';
  }
  function introOf(screen) {
    return (INTRO[screen] || []).map(function (q) { return D.querySelector(q); }).filter(function (n) { return n && text(n); });
  }
  /* two parts: the first always shows, the second only while the row has room for all of it (app-frame.css) */
  function two(host, a, b) {
    var k = a + '|' + b;
    if (host.getAttribute('data-k') === k) return;
    host.setAttribute('data-k', k);
    host.innerHTML = '<span>' + V.esc(a) + '</span>' + (b ? '<span>' + V.esc(b) + '</span>' : '');
  }
  var ROUTE = {slips: 'Slips', ev: 'EV', arb: 'Arbitrage', books: 'Sportsbooks', picks: 'My picks', record: 'Public Record', results: 'Public Record', tools: 'Tools', alerts: 'Alerts'};
  var shown = null, ready = false;
  function paintHead() {
    var sc = screenNow(), t = '', s = '';
    if (sc) t = text($('hub-title'));
    else if (/[?&]view=classic\b/.test(location.search) || V.page === 'sports-results') t = 'Prop Grader';
    else { var m = /^#\/(\w+)/.exec(location.hash); t = ROUTE[m && m[1]] || 'Player props'; sc = m && ROUTE[m[1]] ? m[1] : 'board'; }
    var cut = /^(.+\S)( player props)$/i.exec(t);
    if (OWN[sc]) { t = text(D.querySelector(OWN[sc])) || t; cut = null; }
    if (sc === 'board') s = text(D.querySelector('#u-hub .sc-bd-meta')) || text($('hub-count')) || (/view=classic/.test(location.search) ? '' : 'Loading lines…');
    else if (sc === 'slips') {
      var sync = $('hub-studio-sync');
      s = text(sync) || 'Saved to your account';
      if (sync) sync.classList.toggle('af-bad', /fail/i.test(s));      /* a failed save stays on the page in full, here its first words */
      if (/fail/i.test(s)) s = s.split('. ')[0];
    }
    var tool = sc === 'board' && $('v3x-view-note') && !$('v3x-view-note').hidden && text(D.querySelector('.sc-v3-edge [aria-current]'));
    if (tool) { s = (cut ? cut[1] : t) + ' · ' + s; t = tool; cut = null; }      /* Line moves and Lines differ are the board with one filter */
    two(head.firstChild, cut ? cut[1] : t, cut ? cut[2] : '');
    if (!ready) {                                               /* no number stands in the frame before the first lines are in */
      ready = !!sc && !!text($('hub-count')) && !/^Loading/.test(text($('hub-count')));
      root.toggleAttribute('data-af-wait', !ready && PHONE.matches);
      if (ready) early();
    }
    var off = V.offline && (sc === 'board' || /^Offline/.test(V.offline));      /* app-live.js: no connection, or a server that is slow, and from when the lines on the board are */
    if (off) s = sc === 'board' ? V.offline : V.offline.split(' · ')[0];
    head.classList.toggle('af-off', !!off);
    var p = s.indexOf(' · ');
    two(head.lastChild, p > 0 ? s.slice(0, p) : s, p > 0 ? s.slice(p) : '');
    head.classList.toggle('af-one', !s);
    info.hidden = !introOf(sc).length;
    if (shown !== sc) {
      shown = sc;
      bar.setAttribute('data-af-screen', sc);
      closeSheets();
      showControls();
      if (sc === 'board') requestAnimationFrame(function () { [$('hub-sports'), $('hub-platform')].forEach(function (r) { if (r) settle(r); }); });      /* placed while the board was hidden */
    }
  }

  V.paintHead = paintHead;

  /* Apps, search, bell in that order; theme and help stay in the bar's markup (not shown) and are pressed from More */
  function orderEnd() {
    if (!PHONE.matches) return;
    var want = [D.querySelector('.rx-book-list'), info, end.querySelector('[data-v3="search"]'), end.querySelector('[data-v3-bell]')].filter(Boolean);
    var next = [].filter.call(end.children, function (n) { return want.indexOf(n) < 0; })[0] || null;
    for (var i = want.length - 1; i >= 0; i--) {
      if (want[i].parentNode !== end || want[i].nextElementSibling !== next) take(want[i], end, next);
      next = want[i];
    }
    helpDot();
  }

  /* ---------------------------------------------------------------- sheets of the frame (the page's own dialog look) */
  var sheets = [];
  function sheet(cls, title, host, from) {
    var d = make('dialog', 'rx-sheet u-dialog af-sheet ' + cls, '<div class="rx-x"><button type="button" data-af="close" aria-label="Close">' + ICON.close + '</button></div>' +
      '<div class="rx-inner"><h2 id="' + cls + '-h" tabindex="-1" autofocus>' + V.esc(title) + '</h2><div class="af-body"></div></div>');
    d.setAttribute('aria-labelledby', cls + '-h');
    d.addEventListener('click', function (e) { if (e.target === d || e.target.closest('[data-af="close"]')) d.close(); });
    /* a tap does not focus a button on the iPhone, so the page would have nowhere to give the focus back to */
    d.addEventListener('close', function () { var a = D.activeElement, b = from(); if (b && (!a || a === D.body || d.contains(a))) b.focus({preventScroll: true}); });
    host.appendChild(d);
    sheets.push(d);
    return d;
  }
  function closeSheets() { sheets.forEach(function (d) { if (d.open) d.close(); }); }

  /* 2. the "i": the screen's own explaining text, copied when it is asked for */
  var about = null;
  function openInfo() {
    var list = introOf(screenNow());
    if (!list.length) return;
    if (!about) about = sheet('af-about', '', D.body, function () { return info.hidden ? null : info; });
    put(about.querySelector('h2'), text(head.firstChild));
    about.querySelector('.af-body').innerHTML = list.map(function (n) {
      return /^H\d$/.test(n.tagName) ? '<h3>' + V.esc(text(n)) + '</h3>' : '<p>' + V.esc(text(n)) + '</p>';
    }).join('');
    about.showModal();
  }
  info.addEventListener('click', openInfo);

  /* ---------------------------------------------------------------- More: theme and help */
  function helpDot() {
    var h = bar.querySelector('[data-v3-help]'), m = tabs.querySelector('[data-v3="more"]');
    if (h && !h.__af) { h.__af = 1; watch(h, {attributes: true, attributeFilter: ['class']}, helpDot); }
    if (m) m.classList.toggle('af-dot', !!h && h.classList.contains('is-fresh') && PHONE.matches);
  }
  function moreRows() {
    var s = $('sc-v3-more');
    if (!s || !PHONE.matches || !s.querySelector('.sc-more__g') || s.querySelector('[data-af-group]')) return;
    var help = bar.querySelector('[data-v3-help]'), th = bar.querySelector('[data-v3="theme"]'), g = make('div', 'sc-more__g');
    g.setAttribute('role', 'group'); g.setAttribute('aria-label', 'This app'); g.setAttribute('data-af-group', '');
    g.innerHTML = '<div class="sc-more__h" aria-hidden="true">This app</div><div class="sc-more__list">' +
      (help ? '<button type="button" class="sc-more__a' + (help.classList.contains('is-fresh') ? ' af-dot' : '') + '" data-af="help">' + V.ICON.help + '<span>' + V.esc(help.getAttribute('aria-label')) + '</span></button>' : '') +
      (th ? '<button type="button" class="sc-more__a" data-af="theme">' + th.innerHTML + '<span>' + V.esc(th.getAttribute('aria-label')) + '</span></button>' : '') + '</div>';
    s.insertBefore(g, s.querySelector('.sc-more__g[aria-label="Legal"]'));
    g.addEventListener('click', function (e) {
      var b = e.target.closest('[data-af]');
      if (!b) return;
      if (b.getAttribute('data-af') === 'theme') {
        th.click();
        b.innerHTML = th.innerHTML + '<span>' + V.esc(th.getAttribute('aria-label')) + '</span>';
        return;
      }
      var veil = D.querySelector('.sc-v3-scrim');
      if (veil) veil.click();                                 /* closes More and gives the focus back to its tab */
      setTimeout(function () { help.click(); }, 0);           /* after this press has bubbled: a press outside its menu closes it */
    });
  }
  /* a tap beside the open help menu only closes it (it does not also open the card under the finger) */
  window.addEventListener('click', function (e) {
    var h = $('sc-help'), b = bar.querySelector('[data-v3-help]');
    if (!h || h.hidden || !b || !PHONE.matches || h.contains(e.target) || e.target.closest('[data-v3-help]')) return;
    e.preventDefault(); e.stopPropagation();
    b.click();
  }, true);
  function findMore() { var s = $('sc-v3-more'); if (!s || s.__af) return !!s; s.__af = 1; moreRows(); watch(s, {childList: true}, moreRows); return true; }
  if (!findMore()) {
    var mo = new MutationObserver(function () { if (findMore()) mo.disconnect(); });
    mo.observe(D.body, {childList: true});
  }

  /* ---------------------------------------------------------------- 5. the bottom bar: a number only when there are picks */
  function noZero(b) {
    if (!b || b.__af) return;
    b.__af = 1;
    function paint() { b.classList.toggle('af-none', !(parseInt(b.textContent, 10) > 0)); }
    watch(b, {childList: true, characterData: true, subtree: true}, paint);
    paint();
  }
  noZero(tabs.querySelector('[data-v3-count="slip"]'));
  /* the page learns about its Edge tools when it is mounted and swaps Public Record for Edge then: the app shows its five from the start */
  function boot(yes) {
    var m = /^#\/(\w+)/.exec(location.hash), k = {slips: 'slips', ev: 'edge', arb: 'edge', books: 'edge', picks: 'picks'}[m && m[1]] || (m && ROUTE[m[1]] ? '' : 'board');
    root.toggleAttribute('data-af-boot', yes);
    tabs.querySelectorAll('[data-v3-nav]').forEach(function (a) { a.classList.toggle('af-cur', yes && a.getAttribute('data-v3-nav') === k); });
  }
  if (V.page === 'cs2' && !$('u-hub') && !/[?&]view=classic\b/.test(location.search)) {
    boot(true);
    watch(tabs, {subtree: true, attributes: true, attributeFilter: ['hidden', 'aria-current']}, function () { if (root.hasAttribute('data-af-boot') && tabs.querySelector('[aria-current]')) boot(false); });
    setTimeout(function () { boot(false); }, 6000);
  }

  /* ---------------------------------------------------------------- 3. the card's own bar */
  function cardBar() {
    var card = $('hub-card'), detail = $('hub-detail');
    if (!card || !detail || card.querySelector('.af-cardbar')) return;
    var cb = make('div', 'af-cardbar', '<button type="button" class="af-ib" data-af="back" aria-label="Back to the board">' + ICON.back + '</button><b class="af-name" aria-hidden="true"></b>' +
      '<button type="button" class="af-ib" data-af="link" aria-label="Copy link">' + ICON.link + '</button><button type="button" class="af-ib af-star" data-af="star" aria-label="Watch">' + ICON.star + '</button>');
    card.insertBefore(cb, detail);
    var own = {back: '.h-back', link: '.h-share', star: '.h-star'}, name = cb.querySelector('.af-name'), seen = null, eye = null;
    function the(k) { return detail.querySelector(':scope>.h-card-head>' + own[k]); }
    cb.addEventListener('click', function (e) {
      var b = e.target.closest('[data-af]'), t = b && the(b.getAttribute('data-af'));
      if (t) t.click();
    });
    function mirror() {
      ['back', 'link', 'star'].forEach(function (k) {
        var b = cb.querySelector('[data-af="' + k + '"]'), t = the(k);
        if (k !== 'back') b.hidden = !t;
        if (!t) return;
        ['aria-label', 'aria-pressed'].forEach(function (a) {
          var v = t.getAttribute(a);
          if (v == null) b.removeAttribute(a); else if (b.getAttribute(a) !== v) b.setAttribute(a, v);
        });
      });
      var h = $('hub-card-title');
      if (h === seen) return;
      seen = h;
      if (eye) eye.disconnect();
      if (!h) { cb.classList.remove('af-named'); put(name, ''); return; }
      put(name, (h.firstChild && h.firstChild.nodeType === 3 ? h.firstChild.nodeValue : text(h)).trim());
      if (!window.IntersectionObserver) return;
      eye = new IntersectionObserver(function (l) {
        var x = l[l.length - 1];
        cb.classList.toggle('af-named', !x.isIntersecting && x.boundingClientRect.top < 60);
      }, {root: detail});
      eye.observe(h);
    }
    watch(detail, {childList: true, subtree: true, attributes: true, attributeFilter: ['aria-pressed']}, function (list) {
      for (var i = 0; i < list.length; i++) if (list[i].target === detail || list[i].target.parentNode === detail || list[i].type === 'attributes') { mirror(); return; }
    });
    function state() { bar.classList.toggle('af-under', !card.hidden); if (!card.hidden) mirror(); }
    watch(card, {attributes: true, attributeFilter: ['hidden']}, state);
    state();
  }

  /* ---------------------------------------------------------------- 4. the board's controls */
  var box = null, refineB = null, refine = null, cancel = null, away = false;
  function showControls() { if (away && box) { away = false; box.classList.remove('af-away'); } }
  function slideControls(sc) {
    var last = 0, run = 0;
    sc.addEventListener('scroll', function () {
      if (!box) return;
      var y = sc.scrollTop, d = y - last;
      last = y;
      if (y < 72) { run = 0; showControls(); return; }          /* the top, and the bounce above it */
      if ((d > 0) !== (run > 0)) run = 0;
      run += d;
      if (run > 12 && !away) { away = true; box.classList.add('af-away'); } else if (run < -4) showControls();
    }, {passive: true});
  }
  function research(q) { return D.querySelector('#hub-board-section .rx-actions ' + q); }
  function paintRefine() {
    if (!refineB) return;
    var n = (parseInt(text($('hub-filter-n')), 10) || 0) + (parseInt(text(research('[data-rx="filters"] b')), 10) || 0);
    put(refineB.querySelector('b'), n ? String(n) : '');
    var l = n ? 'Refine, ' + n + ' on' : 'Refine';
    if (refineB.getAttribute('aria-label') !== l) refineB.setAttribute('aria-label', l);
  }
  /* one row of the sheet: opens is the id of the part it unfolds */
  function row(k, icon, label, more, opens) {
    return '<button type="button" class="af-row" data-af="' + k + '"' + (opens ? ' aria-expanded="false" aria-controls="' + opens + '"' : more ? ' aria-haspopup="dialog"' : '') + '>' + icon + '<span>' + label + '</span><b></b>' + (more ? ICON.chev : '') + '</button>';
  }
  function fold(k, open) {
    var b = refine.querySelector('[data-af="' + k + '"]'), n = $(b.getAttribute('aria-controls'));
    n.hidden = !open; b.setAttribute('aria-expanded', String(open));
    if (open) n.scrollIntoView({block: 'nearest'});
  }
  function buildRefine(sec) {
    refine = sheet('af-filters', 'Refine', sec, function () { return refineB; });
    refine.querySelector('.af-body').innerHTML = '<div class="af-slot" data-slot="quick"></div><div class="af-slot" data-slot="filters"></div><div class="af-rows">' +
      row('ranges', ICON.dates, 'Teams, dates and price ranges', true) + row('views', ICON.save, 'Saved views', true, 'af-views') + '<div class="af-slot af-views" id="af-views" data-slot="views" hidden></div>' +
      row('build', V.ICON.slip, 'Build from this view', true) + row('share', ICON.link, 'Copy link to this view') + row('refresh', ICON.again, 'Refresh all boards') +
      row('grades', ICON.about, '', true, 'af-grades') + '<div id="af-grades" class="af-note" hidden></div></div>';
    refine.appendChild(make('footer', '', '<button type="button" data-hub="clear-filters">Clear filters</button><button type="button" class="rx-primary" data-af="close">Done</button>'));
    refine.addEventListener('click', function (e) {
      var b = e.target.closest('[data-af]'), k = b && b.getAttribute('data-af');
      if (k === 'ranges') { refine.close(); press(research('[data-rx="filters"]')); }
      else if (k === 'build') { refine.close(); press(research('[data-rx="use-view"]')); }
      else if (k === 'share') { press(research('[data-rx="share"]')); refine.close(); }
      else if (k === 'refresh') { press(D.querySelector('#u-hub .h-refresh[data-hub="refresh"]')); refine.close(); }
      else if (k === 'grades' || k === 'views') fold(k, b.getAttribute('aria-expanded') !== 'true');
      else if (e.target.closest('[data-hub="manage-alerts"],[data-hub="save-alert"]')) refine.close();
    });
    fillRefine();
  }
  function press(b) { if (b) b.click(); }
  function slot(k) { return refine.querySelector('[data-slot="' + k + '"]'); }
  function fillRefine() {
    take($('hub-filter-pop'), slot('filters'));
    take($('hub-views-pop'), slot('views'));
    if ($('hub-quick9')) take($('hub-quick9'), slot('quick'));
  }
  function openRefine() {
    fillRefine();
    var more = refine.querySelector('details.sc-more-filters'), g = $('hub-health') && $('hub-health').querySelector('details'), rg = research('[data-rx="filters"]');
    if (more) more.open = true;
    refine.querySelector('[data-af="ranges"]').hidden = !rg;
    put(refine.querySelector('[data-af="ranges"] b'), text(rg && rg.querySelector('b')));
    refine.querySelector('[data-af="build"]').hidden = !research('[data-rx="use-view"]');
    refine.querySelector('[data-af="share"]').hidden = !research('[data-rx="share"]');
    fold('views', false); fold('grades', false);
    refine.querySelector('[data-af="grades"]').hidden = !g;
    if (g) {
      put(refine.querySelector('[data-af="grades"] span'), text(g.querySelector('summary')));
      $('af-grades').innerHTML = [].filter.call(g.children, function (n) { return n.tagName !== 'SUMMARY'; }).map(function (n) { return '<p>' + V.esc(text(n)) + '</p>'; }).join('');
    }
    refine.showModal();
    refine.querySelector('.rx-inner').scrollTop = 0;
  }
  /* the sports and the apps rest on the page's 16px edge. The page scrolls the picked one to 0 or 9px from the row's own edge; its
     scroll event comes before the next picture, so the last few pixels are never seen. A row the member scrolled is left alone. */
  function settle(r) {
    if (!box || !r.clientWidth || r.__afHand) return;
    var edge = r.getBoundingClientRect().left + 16, l = r.querySelectorAll('button[data-id]');
    for (var i = 0; i < l.length; i++) {
      var q = l[i].getBoundingClientRect(), d = q.width ? q.left - edge : 99;
      if (d > -17 && d < 17) { if (Math.abs(d) > .5) r.scrollLeft += d; return; }
    }
  }
  /* the page adds the picked sport's pill only when its lines are in; until then its name stands lit in the same place */
  var tint = $('af-first') ? $('af-first').style.getPropertyValue('--a') : '';      /* the sport's own colour, from the first frame (app-first.html) */
  function early() {
    var r = $('hub-sports'), g = r && r.querySelector('.af-now'), t = r && /^(.+\S) player props$/i.exec(text($('hub-title')));
    var need = !!(box && t && !ready && !r.querySelector('[aria-pressed="true"]'));
    if (need === !!g) return;
    if (g) { g.remove(); return; }
    g = make('span', 'af-now');
    g.textContent = t[1]; g.setAttribute('aria-hidden', 'true');
    if (tint) g.style.setProperty('--sc-accent', tint);
    r.insertBefore(g, r.firstChild);
  }
  function pillRow(r) {
    if (!r) return;
    ['pointerdown', 'touchstart', 'wheel'].forEach(function (k) { r.addEventListener(k, function () { r.__afHand = true; }, {passive: true}); });
    r.addEventListener('scroll', function () { settle(r); }, {passive: true});
    watch(r, {subtree: true, attributes: true, attributeFilter: ['aria-pressed']}, function () { r.__afHand = false; });
    settle(r);
  }
  function sortButton(sec) {
    /* board.js makes this button in the iPhone app, and on every phone with the new card (cards-1223); opened from the home screen
       without it there is none, so the same one is made here */
    if (sec.querySelector('.pg-board-tools') || root.hasAttribute('data-pg-iphone') || root.getAttribute('data-pg-cards') === '1') return;
    var b = make('button', 'pg-board-tools', '<span></span><strong>Board tools</strong>');
    b.setAttribute('aria-expanded', 'false');
    b.addEventListener('click', function () { b.setAttribute('aria-expanded', String(b.getAttribute('aria-expanded') !== 'true')); });
    function label() {
      var s = $('hub-sort'), v = sec.querySelector('.h-viewmode [aria-pressed="true"]');
      put(b.firstChild, (v && v.getAttribute('data-id') === 'games' ? 'By game · ' : '') + text(s && s.selectedOptions[0]));
    }
    sec.addEventListener('change', label);
    watch(sec.querySelector('.h-table-title'), {childList: true, subtree: true, attributes: true, attributeFilter: ['aria-pressed']}, label);
    label();
    sec.appendChild(b);
  }
  /* a sort chosen in "Teams, dates and price ranges" has its own name: the sort button says it */
  function sortNote() {
    var sec = $('hub-board-section'), b = box && box.querySelector('.pg-board-tools'), n = $('hub-sort-note');
    if (!b || !sec) return;
    var s = b.querySelector('.af-sort');
    if (!s) { s = make('span', 'af-sort'); b.insertBefore(s, b.querySelector('strong')); }
    put(s, sec.classList.contains('rx-special-sort') ? text(n) : '');
  }
  function adopt() {
    var sec = $('hub-board-section');
    if (!box || !sec) return;
    ['.rx-bar', '.pg-board-tools'].forEach(function (q) { var n = sec.querySelector(':scope>' + q); if (n) take(n, box); });
    if ($('hub-quick9') && refine && !refine.contains($('hub-quick9'))) take($('hub-quick9'), slot('quick'));
    paintRefine();
    sortNote();
  }
  function controls() {
    var sec = $('hub-board-section'), tb = $('hub-sports') && $('hub-sports').closest('.h-toolbar');
    if (!sec || !tb || box) return;
    box = make('div', 'af-controls');
    sec.insertBefore(box, sec.firstChild);
    sec.setAttribute('data-af-frame', '');      /* cards-1223.css and board.js leave a head with this mark to the app */
    take(tb, box);
    refineB = refineB || make('button', 'af-refine', ICON.refine + '<span>Refine</span><b></b>');
    refineB.setAttribute('data-af', 'refine'); refineB.setAttribute('aria-haspopup', 'dialog'); refineB.setAttribute('data-tour-anchor', 'board-filters');
    tb.appendChild(refineB);
    cancel = cancel || make('button', 'af-cancel', 'Cancel');
    tb.appendChild(cancel);
    if (!refine) {
      buildRefine(sec);
      refineB.addEventListener('click', openRefine);
      cancel.addEventListener('click', function () {
        var q = $('hub-q');
        if (q && q.value) { q.value = ''; q.dispatchEvent(new Event('input', {bubbles: true})); }
        sec.classList.remove('sc-bd-search');
        if (q) q.blur();
      });
    } else fillRefine();
    box.addEventListener('focusin', showControls);
    sortButton(sec);
    adopt();
  }

  /* a keyboard shows where the focus is; a finger does not need the frame round the first row of a sheet */
  window.addEventListener('keydown', function (e) { if (e.key === 'Tab' || /^Arrow/.test(e.key)) root.setAttribute('data-af-keys', ''); }, true);
  window.addEventListener('pointerdown', function () { if (root.hasAttribute('data-af-keys')) root.removeAttribute('data-af-keys'); }, {capture: true, passive: true});

  /* Slips: its three tabs sit right under the header (the actions of My slip after them), and an empty slip shows no 0 */
  function slips() {
    var sec = $('hub-studio-section'), t = sec && sec.querySelector(':scope>.h-studio-tabs'), band = sec && sec.querySelector(':scope>.sb-band');
    if (t && band) take(t, sec, band);
    noZero($('hub-studio-tab-n'));
  }

  /* ---------------------------------------------------------------- phone on / off */
  var hubEl = null;
  function on() {
    orderEnd();
    if (hubEl) { controls(); cardBar(); slips(); }
    paintHead();
  }
  function off() {
    closeSheets();
    giveBack();
    if (refineB) refineB.remove();
    if (cancel) cancel.remove();
    if (box) { box.parentNode.removeAttribute('data-af-frame'); box.remove(); box = null; away = false; }
    root.removeAttribute('data-af-wait');
    early();
    helpDot();
  }
  function apply() { if (PHONE.matches) on(); else off(); }
  if (PHONE.addEventListener) PHONE.addEventListener('change', apply);

  V.onHub(function (hub) {
    hubEl = hub;
    var center = $('hub-center'), sec = $('hub-board-section');
    apply();
    if (center) {
      slideControls(center);
      /* a screen is shown or hidden: at once. Its own text arrives later (EV, Moneylines, Alerts): once per frame */
      var due = false, soon = function () { if (due) return; due = true; requestAnimationFrame(function () { due = false; paintHead(); }); };
      var follow = function () {
        SCREENS.forEach(function (s) {
          var n = $(s[1]);
          if (!n || n.__af) return;
          n.__af = 1;
          watch(n, {attributes: true, attributeFilter: ['hidden']}, paintHead);
          if (INTRO[s[0]] && s[0] !== 'board') watch(n, {childList: true, subtree: true}, function () { if (!n.hidden) soon(); });
        });
      };
      follow();
      watch(center, {childList: true}, follow);
      watch(center.querySelector('.h-top'), {childList: true, subtree: true, characterData: true}, function () { if (PHONE.matches) orderEnd(); paintHead(); });
    }
    watch(hub, {attributes: true, attributeFilter: ['hidden']}, paintHead);
    watch(D.querySelector('.sc-v3-edge'), {subtree: true, childList: true, attributes: true, attributeFilter: ['aria-current', 'hidden']}, paintHead);
    watch($('hub-studio-sync'), {childList: true, characterData: true, subtree: true}, paintHead);
    if (sec) {
      watch(sec, {childList: true}, function () { if (PHONE.matches) { controls(); adopt(); } var n = $('v3x-view-note'); if (n && !n.__af) { n.__af = 1; watch(n, {attributes: true, childList: true, attributeFilter: ['hidden']}, paintHead); paintHead(); } });
      watch(sec, {attributes: true, attributeFilter: ['class']}, function () { if (sec.classList.contains('sc-bd-search')) showControls(); sortNote(); });
      watch(sec.querySelector('.h-table-title'), {childList: true, subtree: true}, function () { if (PHONE.matches) adopt(); });
      pillRow($('hub-sports')); pillRow($('hub-platform'));
      watch($('hub-sports'), {childList: true}, early);
      early();
      watch($('hub-filter-n'), {childList: true, characterData: true, subtree: true}, paintRefine);
    }
    /* a direction on the Alerts page names the place this control has in the app */
    var al = $('hub-alerts-body');
    function where() {
      if (!al || !PHONE.matches) return;
      al.querySelectorAll('p').forEach(function (n) { if (/choose Views \u203a/.test(n.textContent) && !n.firstElementChild) n.textContent = n.textContent.replace('choose Views \u203a', 'choose Refine \u203a Saved views \u203a'); });
    }
    watch(al, {childList: true, subtree: true}, where);
    where();
    /* the public record's page links: the arrow that says "opens another page" is a browser mark */
    var rec = $('hub-record-body');
    watch(rec, {childList: true, subtree: true}, arrows);
    function arrows() {
      if (!rec || !PHONE.matches) return;
      rec.querySelectorAll('a').forEach(function (a) { var n = a.lastChild; if (n && n.nodeType === 3 && /\s*[↗→]\s*$/.test(n.nodeValue)) n.nodeValue = n.nodeValue.replace(/\s*[↗→]\s*$/, ''); });
    }
    arrows();
  });
  watch(end, {childList: true}, function () { if (PHONE.matches) orderEnd(); });
  window.addEventListener('hashchange', paintHead);
  apply();
})();
