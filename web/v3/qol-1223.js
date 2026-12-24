/* qol-1223 (SCOUT_QOL_1223, ui_v3.qol_on): the parts of the small helps that need no place inside the hub.
   1. Phone Back closes an open sheet (More, Filters, Explore, Apps, sports list, Views, bell, a dialog) and nothing else.
   2. Desktop: ctrl / cmd / middle click on a player opens that prop in a new tab; the page buttons are at the top of the list too and
      the Left / Right arrows turn the page.
   3. My picks: what settled since yesterday, above the tiles.
   4. A pick's picture on the slip opens its card, as its name does (upgrade.js legHtml, hub action slip-card).
   No request, no timer; everything is read from what the page already holds. */
(function () {
  'use strict';
  var V = window.ScoutV3, D = document, W = window;
  if (!V) return;
  var esc = V.esc, $ = function (id) { return D.getElementById(id); };
  var phone = W.matchMedia('(max-width:1023px)');

  /* ---------------------------------------------------------------- 1. Back closes the sheet
     Opening adds one entry at the same address ({qSheet}, beside what the entry already says about the card). Back takes it off and
     the sheet closes; the hub's own popstate never sees that press. Closed any other way, the entry is taken off again, unless the
     press that closed it went somewhere: then it stays underneath and is stepped over when Back reaches it. */
  var SHEETS = '#sc-v3-more,#hub-filter-pop,#hub-views-pop,#sc-bell,dialog', skip = false, held = false, undo = 0, was = '';
  function sheets() {
    return [].filter.call(D.querySelectorAll(SHEETS), function (n) {
      if (n.id === 'u-account-changed') return false;
      return n.nodeName === 'DIALOG' ? n.open : !n.hidden && !!n.getClientRects().length;
    });
  }
  function top() { var all = sheets(), dlg = all.filter(function (n) { return n.nodeName === 'DIALOG'; }); return dlg.pop() || all.pop() || null; }
  function mine() { return !!(history.state && history.state.qSheet); }
  function shut(n) {
    if (n.nodeName === 'DIALOG') { if (n.dispatchEvent(new Event('cancel', {cancelable: true})) && n.open) n.close(); return; }
    var b = n.id === 'sc-v3-more' ? D.querySelector('.sc-v3-scrim') : n.id === 'sc-bell' ? n.querySelector('.sc-bell__scrim') :
      $(n.id === 'hub-filter-pop' ? 'hub-filters-toggle' : 'hub-views-toggle');
    if (b) b.click();
  }
  /* one step only: Back onto the entry of a sheet that is gone asks for it here and once more when the view draws itself; Chrome took
     both steps and left the site */
  function stepOver() { setTimeout(function () { if (mine() && !top() && !skip) { skip = true; history.back(); } }, 0); }
  function look() {
    held = false;
    if (undo) return;
    if (top()) {
      if (phone.matches && !mine() && !skip) try { history.pushState(Object.assign({}, history.state, {qSheet: 1}), '', location.href); } catch (e) { /* history blocked: Back leaves as before */ }
    } else if (mine() && !skip) stepOver();
  }
  W.addEventListener('popstate', function (e) {
    if (undo) { e.stopPropagation(); if (leftover()) history.back(); else undone(); return; }
    if (skip) { skip = false; e.stopPropagation(); if (top()) look(); return; }
    var n = top();
    if (e.state && e.state.qSheet) { if (!n) stepOver(); return; }      /* an entry whose sheet is gone */
    if (n && phone.matches) { e.stopPropagation(); shut(n); }
  }, true);
  /* loaded again with a sheet or a card open: neither is open now, but their steps are still in the history, and the first Back would do
     nothing. They are taken off (the step under them is always the board's own); a card that opens again adds a step of its own. V.stepping:
     app-like.js waits with that card until this is done. */
  function leftover() { var s = history.state, c = $('hub-card'); return !!s && !top() && !(c && !c.hidden) && !!(s.qSheet || s.hubCard || s.scV3Card); }
  function undone() {
    clearTimeout(undo); undo = 0; setTimeout(function () { V.stepping = false; }, 0);      /* once everybody has heard this step */
    if (leftover()) try { history.replaceState(null, '', location.href); } catch (e) { /* history blocked */ }
    if (location.href !== was) try { history.replaceState(history.state, '', was); } catch (e) { /* history blocked */ }
    if (top()) look();
  }
  if (leftover()) { was = location.href; V.stepping = true; undo = setTimeout(undone, 1500); history.back(); }
  new MutationObserver(function (list) {
    if (held || !list.some(function (m) { return m.target.matches && m.target.matches(SHEETS); })) return;
    held = true; Promise.resolve().then(look);
  }).observe(D.documentElement, {subtree: true, attributes: true, attributeFilter: ['hidden', 'open']});

  /* ---------------------------------------------------------------- 2. desktop */
  function propUrl(r) {                                          /* the card's own Copy link (upgrade-hub.js 'copy-link') */
    return location.origin + '/?' + new URLSearchParams({sport: r.sport, player: r.player.key, stat: r.market.stat, period: r.market.period, book: r.offer.platform, line: String(r.offer.line)});
  }
  function newTab(e) {
    if (e.type === 'auxclick' ? e.button !== 1 : !(e.ctrlKey || e.metaKey)) return;
    var b = e.target.closest && e.target.closest('#hub-rows .h-player[data-id]'), r = b && (V.boardRecs() || {})[b.getAttribute('data-id')];
    if (!r) return;
    e.preventDefault(); e.stopImmediatePropagation();
    var w = W.open(propUrl(r), '_blank'); if (w) w.opener = null;
  }
  W.addEventListener('click', newTab, true);
  W.addEventListener('auxclick', newTab, true);
  W.addEventListener('mousedown', function (e) { if (e.button === 1 && e.target.closest && e.target.closest('#hub-rows .h-player[data-id]')) e.preventDefault(); }, true);   /* no autoscroll wheel */
  W.addEventListener('keydown', function (e) {
    if ((e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') || e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey || e.shiftKey || top()) return;
    var hub = $('u-hub'), sec = $('hub-board-section'), at = D.activeElement;
    if (!hub || hub.hidden || !sec || sec.hidden || hub.classList.contains('h-card-open')) return;
    if (at && at !== D.body && at.closest('input,select,textarea,[contenteditable],[role=tab],[role=slider],#hub-rows')) return;
    var b = $('hub-pagination').querySelector('[data-hub="page"][data-id="' + (e.key === 'ArrowRight' ? 1 : -1) + '"]:not([disabled])');
    if (b && b.getClientRects().length) { e.preventDefault(); b.click(); }
  });
  function pager() {
    var from = $('hub-pagination'), title = D.querySelector('#hub-board-section .h-table-title');
    if (!from || !title) return;
    var box = $('q-page-top');
    if (!box) { box = D.createElement('div'); box.id = 'q-page-top'; box.setAttribute('role', 'group'); box.setAttribute('aria-label', 'Pages'); title.appendChild(box); }
    var on = from.querySelectorAll('[data-hub="page"]:not([disabled])').length > 0, html = on ? from.innerHTML : '';
    if (box.dataset.html !== html) { box.innerHTML = html; box.dataset.html = html; }
    box.hidden = !on;
  }

  /* ---------------------------------------------------------------- 3. since yesterday */
  var WORD = {hit: 'Won', miss: 'Lost', push: 'Push', void: 'Void'};
  function recent(doc) {
    var from = new Date(); from.setHours(0, 0, 0, 0); from.setDate(from.getDate() - 1);
    return (doc && doc.receipts || []).map(function (r) {
      var t = (r.timeline || []).filter(function (x) { return x.kind === 'settled'; }).pop();
      return {r: r, at: t ? Date.parse(t.at) : NaN};
    }).filter(function (x) { return WORD[x.r.status] && x.at >= from.getTime(); }).sort(function (a, b) { return b.at - a.at; });
  }
  function lastNight() {
    var sec = $('hub-picks-section'), body = $('hub-picks-body'), box = $('q-recent');
    if (!sec || !body || sec.hidden) return;
    var list = body.__v3Mine ? recent(body.__v3Mine()) : [];
    if (!list.length) { if (box) box.remove(); return; }
    if (!box) { box = D.createElement('section'); box.id = 'q-recent'; box.setAttribute('aria-label', 'Settled since yesterday'); }
    var place = sec.querySelector('.v3c-picks-top') || body;
    if (box.nextSibling !== place || box.parentNode !== sec) sec.insertBefore(box, place);
    var n = {}, open = box.dataset.all === '1';
    list.forEach(function (x) { n[x.r.status] = (n[x.r.status] || 0) + 1; });
    var words = ['hit', 'miss', 'push', 'void'].filter(function (k) { return n[k]; }).map(function (k) { return n[k] + ' ' + (k === 'push' && n[k] > 1 ? 'pushes' : WORD[k].toLowerCase()); }).join(' \u00b7 ');
    var html = '<header><h3>Settled since yesterday</h3><span>' + words + '</span></header><ul>' + (open ? list : list.slice(0, 5)).map(function (x) {
      var r = x.r;
      return '<li><span><b>' + esc(r.player) + '</b><small>' + (r.side === 'over' ? 'Over ' : 'Under ') + esc(r.line) + ' ' + esc(r.stat_label) + '</small></span><em class="is-' + r.status + '">' + WORD[r.status] + (r.final == null ? '' : ' <i>' + esc(r.final) + '</i>') + '</em></li>';
    }).join('') + '</ul>' + (list.length > 5 ? '<button type="button" data-q="all">' + (open ? 'Show fewer' : 'Show all ' + list.length) + '</button>' : '');
    if (box.dataset.html !== html) { box.innerHTML = html; box.dataset.html = html; }
  }
  D.addEventListener('click', function (e) {
    var b = e.target.closest && e.target.closest('#q-recent [data-q="all"]');
    if (!b) return;
    var box = $('q-recent'); box.dataset.all = box.dataset.all === '1' ? '' : '1'; lastNight();
    var again = box.querySelector('[data-q="all"]'); if (again) again.focus({preventScroll: true});
  });

  /* ---------------------------------------------------------------- 4. the pick's picture, and Enter on its name */
  D.addEventListener('click', function (e) {
    var f = e.target.closest && e.target.closest('.u-leg .sb-face,.u-leg .sb-av'), leg = f && f.closest('.u-leg'), b = leg && leg.querySelector('[data-hub="slip-card"]');
    if (b) b.click();
  });
  D.addEventListener('keydown', function (e) {
    if ((e.key === 'Enter' || e.key === ' ') && e.target.matches && e.target.matches('.u-leg-name[data-hub]')) { e.preventDefault(); e.target.click(); }
  });

  /* ---------------------------------------------------------------- 5. tactile badge pop when slip count changes */
  function pop(el) {
    if (!el) return;
    el.classList.remove('q-pop');
    void el.offsetWidth;
    el.classList.add('q-pop');
  }
  function watchSlipPop() {
    ['hub-tab-slip-n', 'hub-studio-tab-n', 'hub-slip-count'].forEach(function (id) {
      var el = $(id);
      if (!el || el.__qPop) return;
      el.__qPop = true;
      var last = el.textContent.trim();
      new MutationObserver(function () {
        var now = el.textContent.trim();
        if (now === last) return;
        last = now;
        pop(el);
      }).observe(el, {childList: true, characterData: true, subtree: true});
    });
  }

  /* ---------------------------------------------------------------- 6. sideways flick / arrow step between open player cards (sports.md #6) */
  function boardKeys() {
    var rows = D.querySelectorAll('#hub-rows > tr[data-record]');
    var out = [], seen = Object.create(null);
    for (var i = 0; i < rows.length; i++) {
      var k = rows[i].getAttribute('data-record');
      if (k && !seen[k]) { seen[k] = 1; out.push(k); }
    }
    return out;
  }
  function activeCardKey() {
    var head = D.querySelector('#hub-detail .h-card-head');
    if (head && head.__v3Card && head.__v3Card.record && head.__v3Card.record.key) return head.__v3Card.record.key;
    var add = D.querySelector('#hub-detail [data-hub="detail-add"][data-id], #hub-detail [data-id]');
    return add ? add.getAttribute('data-id') : '';
  }
  function stepCard(dir) {
    var card = $('hub-card');
    if (!card || card.hidden) return false;
    var keys = boardKeys();
    if (keys.length < 2) return false;
    var cur = activeCardKey(), idx = keys.indexOf(cur);
    if (idx < 0) return false;
    var next = keys[idx + dir];
    if (!next) return false;
    var bell = typeof W.GraderBell === 'function' ? W.GraderBell() : null;
    if (bell && typeof bell.open === 'function') {
      bell.open(next);
    } else {
      var btn = D.querySelector('#hub-rows > tr[data-record="' + next.replace(/"/g, '\\"') + '"] .h-player[data-id]');
      if (btn) btn.click(); else return false;
    }
    var detail = $('hub-detail');
    if (detail) {
      detail.classList.remove('q-slide-l', 'q-slide-r');
      void detail.offsetWidth;
      detail.classList.add(dir > 0 ? 'q-slide-l' : 'q-slide-r');
    }
    return true;
  }
  function wireCardSwipe() {
    var card = $('hub-card');
    if (!card || card.__qSwipe) return;
    card.__qSwipe = true;
    var sx = 0, sy = 0, st = 0, skipSwipe = false;
    var IGNORE = '.v3p-tabs3,.v3s-scroll,.h-player-markets,.v3p-c2__plot,.v3p-parlay-strip,.v3p-tablewrap,table,input,select,textarea,[role="slider"]';
    card.addEventListener('touchstart', function (e) {
      if (card.hidden || !e.touches || e.touches.length !== 1) { skipSwipe = true; return; }
      if (e.target && e.target.closest && e.target.closest(IGNORE)) { skipSwipe = true; return; }
      skipSwipe = false;
      sx = e.touches[0].clientX; sy = e.touches[0].clientY; st = Date.now();
    }, {passive: true});
    card.addEventListener('touchend', function (e) {
      if (skipSwipe || card.hidden || !e.changedTouches || !e.changedTouches.length) return;
      var dx = e.changedTouches[0].clientX - sx, dy = e.changedTouches[0].clientY - sy, dt = Date.now() - st;
      if (dt > 650 || Math.abs(dx) < 64 || Math.abs(dx) < Math.abs(dy) * 1.6) return;
      stepCard(dx < 0 ? 1 : -1);
    }, {passive: true});
    W.addEventListener('keydown', function (e) {
      if ((e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') || e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey || e.shiftKey || top()) return;
      if (card.hidden) return;
      var at = D.activeElement;
      if (at && at !== D.body && at.closest('input,select,textarea,[contenteditable],[role=tab],[role=slider]')) return;
      if (stepCard(e.key === 'ArrowRight' ? 1 : -1)) e.preventDefault();
    });
  }

  /* ---------------------------------------------------------------- 7. rolling digit transition when card line/chance/proj updates (craft.md #3) */
  function wireDigitRoll() {
    var detail = $('hub-detail');
    if (!detail || detail.__qRoll) return;
    detail.__qRoll = true;
    var lastWho = '', prev = Object.create(null);
    var parseVal = function (s) { var m = /-?\d+(?:\.\d+)?/.exec(String(s || '').replace(/,/g, '')); return m ? parseFloat(m[0]) : NaN; };
    function check() {
      var head = detail.querySelector('.h-card-head h3');
      var who = head ? head.textContent.trim() : '';
      if (!who) { lastWho = ''; prev = Object.create(null); return; }
      var samePlayer = who === lastWho;
      lastWho = who;
      var sels = [['line', '#hub-decision .h-dec-line, .v3p-sel3 .v3p-big'], ['chance', '#hub-decision .h-dec-chance > b'], ['proj', '#hub-decision .h-dec-proj b']];
      sels.forEach(function (pair) {
        var k = pair[0], el = detail.querySelector(pair[1]);
        if (!el) return;
        var txt = el.textContent.trim(), v = parseVal(txt);
        if (samePlayer && prev[k] && prev[k].txt !== txt && isFinite(v) && isFinite(prev[k].v)) {
          el.classList.remove('q-roll-up', 'q-roll-dn');
          void el.offsetWidth;
          el.classList.add(v > prev[k].v ? 'q-roll-up' : 'q-roll-dn');
        }
        prev[k] = {txt: txt, v: v};
      });
    }
    new MutationObserver(check).observe(detail, {childList: true, subtree: true, characterData: true});
  }

  /* ---------------------------------------------------------------- wiring: once the hub is in the page */
  function wire() {
    var hub = $('u-hub');
    if (!hub || hub.__qol) return;
    hub.__qol = true;
    var watch = function (id, fn) { var n = $(id), run = function () { try { fn(); } catch (e) { /* the page's own controls stay */ } }; if (!n) return; new MutationObserver(run).observe(n, {childList: true}); run(); };
    watch('hub-pagination', pager);
    watch('hub-picks-body', lastNight);
    watchSlipPop();
    wireCardSwipe();
    wireDigitRoll();
  }
  wire();
  if (!$('u-hub')) { var mo = new MutationObserver(function () { if ($('u-hub')) { mo.disconnect(); wire(); } }); mo.observe(D.body, {childList: true}); }
})();
