/* app-feel.js (app-feel-1222, owner: "our app feels and act's like a site"): how the installed app moves under a finger.
   Runs only under html[data-app-feel] (ui_v3.APP_MARK: the iPhone app, or a page opened from the home screen), phone widths. It draws
   nothing about the props and presses only the page's own controls:
     1. pull to refresh on the list itself (the header and the bottom bar stay where they are)
     2. a player card slides in over the board, and back off it
     3. sheets rise, follow the finger and are thrown away; a tap beside them slides them away
     4. a bottom tab fades its page in where it was left; the tab already open runs its list to the top
     5. every press answers on touch; no selection, preview, drag or lit-up hover by mistake
     6. typing: the header stays, the right keys show, the keyboard goes when the list moves
     7. ScoutV3.tick(kind): a small haptic, once the native side knows it
   Everything that moves is transform / opacity through the Web Animations API, so it can be caught half-way and leaves no style behind.
   State first: the page has already closed what is still sliding away; only a finger, a scrim, a Close button or a card's Back slides
   first and then presses the page's own control. Reduced motion: nothing moves. Styles: app-feel.css. */
(function () {
  'use strict';
  var W = window, D = document, root = D.documentElement, V = W.ScoutV3;
  if (!V || !root.hasAttribute('data-app-feel') || !Element.prototype.animate) return;
  var PHONE = W.matchMedia('(max-width:1023px)'), CALM = W.matchMedia('(prefers-reduced-motion:reduce)');
  /* an iPhone's own list stretches at its ends and reports it (scrollTop below 0); every other engine gets the same stretch from here */
  var IPHONE = !!(W.CSS && CSS.supports && CSS.supports('-webkit-touch-callout', 'none'));
  var EASE = 'cubic-bezier(.32,.72,0,1)';
  function $(id) { return D.getElementById(id); }
  function on(n, type, fn, how) { if (n) n.addEventListener(type, fn, how || {passive: true}); }
  function up(n, q) { return n && n.closest ? n.closest(q) : null; }
  function make(cls, html) { var n = D.createElement('div'); n.className = cls; n.setAttribute('aria-hidden', 'true'); if (html) n.innerHTML = html; return n; }
  function still() { return CALM.matches || !PHONE.matches; }
  /* At the app's compact viewport a 44px button is only 33 points wide. Use the
     actual scale, not the user agent alone. A browser, a Home Screen shortcut
     or an app running at full scale keeps the original member layout. */
  if (root.hasAttribute('data-pg-iphone') && W.visualViewport) {
    function measureControls() {
      var scale = W.visualViewport.scale;
      root.toggleAttribute('data-fe-fit', scale > 0 && scale < .92);
    }
    measureControls();
    on(W.visualViewport, 'resize', measureControls);
  }
  /* launch-1225 "throw" (html[data-launch]): a sheet goes where it was thrown. A finger's speed (px a ms, down is +) carries it on by speed x 499
     (.998/.002, how far iOS lets a list coast); past the middle it goes, thrown up it stays */
  var THROW = (' ' + (root.dataset.launch || '') + ' ').indexOf(' throw ') >= 0, COAST = 499;
  function speed(pts, now) {                                    /* of its last 80 ms: a finger that turns round goes the way it goes now */
    var b = pts[pts.length - 1], a = pts.filter(function (p) { return b[0] - p[0] <= 80; })[0]; return b[0] > a[0] && now - b[0] <= 90 ? (b[1] - a[1]) / (b[0] - a[0]) : 0;
  }

  /* ---------------------------------------------------------------- 7. haptics: unknown to the native side until it learns the word */
  var felt = 0, owed = 0;
  function send(kind) { felt = performance.now(); try { W.webkit.messageHandlers.propGraderResearch.postMessage({action: 'haptic', kind: kind}); } catch (e) { /* no native side */ } }
  /* one in 50 ms: an outcome that comes with its own press waits that long, anything smaller is left out */
  function tick(kind) {
    var ago = performance.now() - felt;
    if (ago >= 50 && !owed) { send(kind || 'light'); return; }
    if (kind !== 'success' && kind !== 'error') return;
    clearTimeout(owed); owed = setTimeout(function () { owed = 0; send(kind); }, Math.max(0, 60 - ago));
  }
  V.tick = tick;
  /* what a press came to is read off the page's own words, never guessed at the press: success = it is done, error = the app said no. One
     answer for one press; words that came by themselves answer nothing */
  var DONE = /^(?:Added |Copied |Saved\.|Swapped |Shared\. |Slip restored|(?:Link|View link) copied|Share card downloaded|Rechecked and opened|Price tracked|Alert saved|Live highlight saved|Thanks\. )|is back on your slip\.|picks? tracked\./;
  var ASIDE = / is on your slip\.$|^(?:Removed |Slip (?:tray )?cleared|Now |Showing |Connected again|No connection|Not saved yet)/;
  var NO = /(?:did not|could not|cannot|failed|no longer|no eligible|not ready|not offered|has left|unavailable|needs a fresh|already on your|A slip holds|changed|Rechecking|is busy|again|wait a |Too many|expired|has started|Select |invalid|Nothing was)/i;
  var asked = null, heard = W.WeakSet ? new WeakSet() : null;
  function answer(kind, p) { if (!p || p.said || Date.now() - p.at > 20000) return; p.said = true; tick(kind); }
  function words(t, p) { t = t.trim(); if (!t || ASIDE.test(t)) return; if (DONE.test(t)) answer('success', p); else if (NO.test(t)) answer('error', p); }
  function once(n, how, fn) { if (n && heard && W.MutationObserver && !heard.has(n)) { heard.add(n); new MutationObserver(fn).observe(n, how); } }
  function listen() {
    [].forEach.call(D.querySelectorAll('.u-toast'), function (n) { once(n, {childList: true, characterData: true, subtree: true}, function () { words(n.textContent, asked); }); });
    /* slips being built: Generate is held until they stand there, or the line under it says why not */
    var b = $('hub-generate'), line = $('hub-generation-status'), run = null;
    function built() {
      if (b.disabled) { run = run || asked; return; }
      var p = run || (asked && asked.build ? asked : null), t = line.textContent;
      if (!p || p.made || !t) return;
      run = null; p.made = true;
      tick(/ generated and rechecked|^Built from /.test(t) ? 'success' : 'error');
    }
    if (b && line) { once(b, {attributes: true, attributeFilter: ['disabled']}, built); once(line, {childList: true, characterData: true, subtree: true}, built); }
  }
  function heed(e) {
    var p = asked = {at: Date.now(), n: picks(), build: !!up(e.target, BUILD)}, box = up(e.target, '[data-hub="use-generated"]') && $('hub-generated'), mo;
    listen();
    setTimeout(listen, 0);
    if (up(e.target, ADD)) setTimeout(function () { if (picks() > p.n) answer('success', p); }, 90);
    if (box && W.MutationObserver) {                              /* a refused one says so in its own card */
      mo = new MutationObserver(function () { if (/Not opened\.|Could not recheck/.test(box.textContent)) answer('error', p); if (p.said) mo.disconnect(); });
      setTimeout(function () { if (!p.said) mo.observe(box, {childList: true, characterData: true, subtree: true}); }, 0);
      setTimeout(function () { mo.disconnect(); }, 20000);
    }
  }

  /* one movement. stop() takes it off at once; done() always comes, also on a page that was put away before the last frame */
  function run(n, frames, ms, ease, done, more) {
    var o = {duration: ms, easing: ease || EASE, fill: 'both'}, a = null, over = false, t = 0;
    for (var k in more || {}) o[k] = more[k];
    function end() { if (over) return; over = true; clearTimeout(t); if (done) done(); }
    try { a = n.animate(frames, o); a.onfinish = end; } catch (e) { /* an engine without ::backdrop movement: the scrim just changes */ }
    function late() { if (a && a.playState === 'paused') t = setTimeout(late, 200); else end(); }
    t = setTimeout(late, a ? ms + 200 : 0);
    return {stop: function () { over = true; clearTimeout(t); try { if (a) a.cancel(); } catch (e) { /* gone */ } },
      far: function () { try { return +a.effect.getComputedTiming().progress || 0; } catch (e) { return 1; } }};
  }
  function shiftOf(n, axis) { var v = getComputedStyle(n).translate; return v && v !== 'none' ? parseFloat(v.split(' ')[axis]) || 0 : 0; }

  /* iOS draws its own back swipe: what that brings must be there at once, not slide a second time */
  var inPop = false;
  on(W, 'popstate', function () { inPop = true; setTimeout(function () { inPop = false; }, 0); }, true);

  /* ---------------------------------------------------------------- 3. sheets */
  /* a press that does nothing but close the sheet it is in */
  var SHUT = '[data-rx="close"],[data-bell="close"],[data-split-action="cancel"],[data-u="tclose"],[data-u="pclose"],.dx-sheet form[method="dialog"] button,.h-pop-foot [data-hub="filters"]';
  var sheets = [], falling = [], again = false;
  function sheetOf(n) {
    if (n.__fe) return n.__fe;
    var s = null;
    if (n.nodeName === 'DIALOG') s = {el: n, box: n, dlg: true, shut: function () { if (n.open && n.dispatchEvent(new Event('cancel', {cancelable: true}))) n.close(); }};
    else if (n.id === 'sc-v3-more') s = {el: n, box: n, veil: D.querySelector('.sc-v3-scrim'), shut: function () { s.veil.click(); }};
    else if (n.id === 'sc-bell') s = {el: n, box: n.querySelector('.sc-bell__box'), veil: n.querySelector('.sc-bell__scrim'), shut: function () { s.veil.click(); }};
    else if (n.id === 'sc-help') s = {el: n, box: n, menu: true};
    else if (n.id === 'hub-filter-pop' || n.id === 'hub-views-pop')
      s = {el: n, box: n, own: true, shut: function () { var b = D.querySelector('[aria-controls="' + n.id + '"]'); if (b && !n.hidden) b.click(); }};
    if (!s || !s.box) return null;
    s.moves = []; s.on = false;
    sheets = sheets.filter(function (x) { return x.el.isConnected; });
    n.__fe = s; sheets.push(s);
    return s;
  }
  function hold(s) { s.moves.forEach(function (m) { m.stop(); }); s.moves = []; }
  function standing(s) { return s.moves.length && s.path ? s.path[0] + (s.path[1] - s.path[0]) * s.moves[0].far() : 0; }
  /* where the sheet stands: y px below its place, the scrim as light as that */
  function place(s, y) {
    var k = Math.max(0, Math.min(1, 1 - y / (s.h || 1)));
    s.box.style.translate = y ? '0 ' + y + 'px' : '';
    if (s.dlg) { if (y) s.el.style.setProperty('--fe-k', k); else s.el.style.removeProperty('--fe-k'); } else if (s.veil) s.veil.style.opacity = y ? k : '';
  }
  function glide(s, from, to, ms, ease, done) {
    var h = s.h || 1, k = [{opacity: 1 - Math.max(0, Math.min(1, from / h))}, {opacity: 1 - Math.max(0, Math.min(1, to / h))}];
    hold(s); place(s, 0);
    s.path = [from, to];
    s.moves.push(run(s.box, [{translate: '0 ' + from + 'px'}, {translate: '0 ' + to + 'px'}], ms, ease, function () { hold(s); if (done) done(); }));
    if (s.scrim) s.moves.push(run(s.scrim, k, ms, 'linear'));
    else if (s.dlg) s.moves.push(run(s.el, k, ms, 'linear', null, {pseudoElement: '::backdrop'}));
    else if (s.veil) s.moves.push(run(s.veil, k, ms, 'linear'));
  }
  /* everything this file put on a sheet comes off */
  function rest(s) {
    hold(s); place(s, 0);
    if (s.was !== undefined) { if (s.was === null) s.el.removeAttribute('style'); else s.el.setAttribute('style', s.was); s.was = undefined; }
    if (s.shown) { s.shown = false; s.el.style.removeProperty('display'); s.el.style.removeProperty('pointer-events'); if (s.veil && !s.own && s.veil !== s.el) s.veil.style.removeProperty('display'); }
    if (s.scrim) { s.scrim.remove(); s.scrim = null; }
    if (s.own && s.veil && !s.on) { s.veil.remove(); s.veil = null; }
    s.box.style.willChange = '';
    falling = falling.filter(function (x) { return x !== s; });
  }
  function rise(s) {
    rest(s);
    if (!PHONE.matches || s.own && up(s.el, 'dialog')) return;
    var r = s.box.getBoundingClientRect();
    s.h = r.height; s.r = r; s.disp = getComputedStyle(s.el).display;
    s.low = !s.menu && r.height > 0 && r.width >= W.innerWidth * .8 && r.bottom > W.innerHeight - 110;
    s.box.classList.toggle('fe-low', s.low); s.box.classList.toggle('fe-grab', s.low && r.top > 20);       /* a full screen has no bar to pull */
    if (s.own && s.low) { s.veil = make('fe-veil'); s.el.parentNode.insertBefore(s.veil, s.el); }
    if (s.low && !s.ready) { s.ready = true; follow(s); }
    if (CALM.matches) return;
    if (s.low) glide(s, s.h, 0, 280);
    else { s.path = null; s.moves.push(run(s.box, [{opacity: 0}, {opacity: 1}], 140, 'ease-out', function () { hold(s); })); }
  }
  /* the page has closed it already: what is seen slides away from where it stands */
  function fall(s, from) {
    if (s.went || !s.low || still() || inPop || s.dlg && (s.el.parentNode !== D.body || !s.r)) { rest(s); return; }
    var e = s.el.style;
    if (s.dlg) {
      s.was = s.el.getAttribute('style');
      s.scrim = make('fe-scrim'); D.body.appendChild(s.scrim);
      e.cssText = 'position:fixed!important;inset:auto!important;left:' + s.r.left + 'px!important;top:' + s.r.top + 'px!important;width:' + s.r.width + 'px!important;height:' + s.r.height +
        'px!important;max-width:none!important;max-height:none!important;margin:0!important;z-index:299!important;pointer-events:none!important';
      s.h = s.r.height;
    } else { s.shown = true; e.setProperty('pointer-events', 'none'); if (s.veil && !s.own) s.veil.style.setProperty('display', 'block', 'important'); }
    e.setProperty('display', s.disp, 'important');
    s.fell = Date.now(); falling.push(s);
    glide(s, from, s.h, 230, THROW ? EASE : 'cubic-bezier(.4,0,.8,.4)', function () { rest(s); });
  }
  function sheetChanged(n) {
    var s = sheetOf(n);
    if (!s) return;
    var now = s.dlg ? n.open : !n.hidden;
    if (now === s.on) return;
    s.on = now;
    if (now) rise(s); else fall(s, Math.max(0, standing(s)));
  }
  /* slides an open sheet away, then lets the page close it */
  function away(s, from, ms, ease, shut) {
    glide(s, from, s.h, ms, ease, function () { s.went = true; setTimeout(function () { s.went = false; }, 0); shut(); });
  }
  function scroller(n, box) {
    for (; n && n.nodeType === 1; n = n.parentNode) {
      if (n.scrollHeight > n.clientHeight + 1 && /auto|scroll/.test(getComputedStyle(n).overflowY)) return n;
      if (n === box) return null;
    }
    return null;
  }
  function follow(s) {
    var g = null, box = s.box;
    on(box, 'touchstart', function (e) {
      if (e.touches.length !== 1 || !PHONE.matches || CALM.matches && !THROW || !s.on) { g = null; return; }
      var t = e.touches[0], moving = s.moves.length > 0, at = standing(s), sc = scroller(e.target, box), top = box.getBoundingClientRect();
      s.h = top.height;
      g = {x: t.clientX, y: t.clientY, from: at, on: moving, at: at, free: !sc || sc.scrollTop <= 0, no: !!up(e.target, 'input[type="range"],textarea'), pts: [[e.timeStamp, t.clientY]]};
      if (moving) { hold(s); place(s, at); }                /* caught on its way */
    });
    on(box, 'touchmove', function (e) {
      if (!g || g.no) return;
      if (e.touches.length !== 1) { g.no = !g.on; return; }
      var t = e.touches[0], dy = t.clientY - g.y, dx = t.clientX - g.x;
      if (!g.on) {
        if (Math.abs(dy) < 7 && Math.abs(dx) < 7) return;
        if (dy <= 0 || Math.abs(dx) > dy || !g.free) { g.no = true; return; }
        g.on = true; g.y += g.slack = Math.min(dy, 7); dy = t.clientY - g.y;
        if (!CALM.matches) box.style.willChange = 'translate';
        lift(true);
      }
      if (e.cancelable) e.preventDefault();
      g.at = g.from + dy;
      if (g.at < 0) g.at = Math.max(-10, g.at * .15);
      g.pts.push([e.timeStamp, t.clientY]);
      if (g.pts.length > 6) g.pts.shift();
      if (!CALM.matches) place(s, g.at);
    }, {passive: false});
    function end(e) {
      var k = g; g = null;
      if (!k || !k.on) return;
      var v = speed(k.pts, e.timeStamp), goes = e.type === 'touchend' && k.at > 0 && (THROW ? v > -.2 && (k.at > s.h * .25 || k.at + (k.slack || 0) + v * COAST > s.h / 2) : k.at > s.h * .25 && v > -.2 || v > .5 && k.at > 12);
      box.style.willChange = '';
      if (CALM.matches) { if (goes) s.shut(); return; }      /* nothing moved: it is gone at once, or stays */
      if (goes) {
        tick('light');                                            /* (one that springs back says nothing) */
        away(s, k.at, Math.round(Math.max(120, Math.min(240, (s.h - k.at) / Math.max(v, 1.6)))), 'cubic-bezier(.3,.6,.6,1)', s.shut);
      } else glide(s, k.at, 0, 260);
    }
    on(box, 'touchend', end); on(box, 'touchcancel', end);
  }
  /* the open sheet a press would only close: the scrim beside it, or its own Close / Done */
  function closing(e) {
    for (var i = sheets.length - 1; i >= 0; i--) {
      var s = sheets[i], t = e.target;
      if (!s.on || !s.low || s.dlg && !s.el.open) continue;
      if (s.dlg && t === s.el) { var r = s.box.getBoundingClientRect(); if (e.clientY < r.top || e.clientY > r.bottom || e.clientX < r.left || e.clientX > r.right) return s; continue; }
      if (t === s.veil || s.el.contains(t) && up(t, SHUT)) return s;
    }
    return null;
  }
  function pressShut(e) {
    if (again || !e.isTrusted || !PHONE.matches) return false;
    var s = closing(e), t = e.target;
    if (!s || CALM.matches && !(s.own && t === s.veil)) return false;
    e.preventDefault(); e.stopImmediatePropagation();
    var from = Math.max(0, standing(s)), b = t === s.veil || t === s.el ? t : up(t, SHUT);
    function press() {
      again = true;
      try { if (t === s.veil && s.own) s.shut(); else b.click(); } finally { again = false; }
      if (s.dlg && s.el.open && t === s.el) s.shut();
    }
    if (CALM.matches) press(); else away(s, from, 220, THROW ? EASE : 'cubic-bezier(.4,0,.8,.4)', press);
    return true;
  }

  /* ---------------------------------------------------------------- 5. every press answers on touch */
  var TAP = 'button,a[href],summary,select,label,[role="button"],[role="tab"],[role="menuitem"],tr[data-record]', down = null;
  function lift(now) {
    var p = down;
    down = null;
    if (!p) return;
    clearTimeout(p.t);
    function back() {
      if (!p.a) { p.n.removeAttribute('data-fe-down'); return; }
      if (CALM.matches) { p.a.cancel(); return; }
      try { p.a.updatePlaybackRate(-.35); p.a.play(); p.a.onfinish = function () { p.a.cancel(); }; } catch (e) { p.a.cancel(); }
    }
    var held = Date.now() - p.at;
    if (now || held > 70) back(); else setTimeout(back, 70 - held);        /* a very quick tap is still seen */
  }
  function press(e) {
    lift(true);
    if (e.touches.length !== 1 || !PHONE.matches) return;
    var n = up(e.target, TAP), t = e.touches[0];
    if (n && n.matches('#hub-rows [data-hub="expand"]')) n = up(n, 'tr[data-record]') || n;      /* what opens the card is the whole card */
    if (!n || n.disabled || n.getAttribute('aria-disabled') === 'true' || up(n, '[inert]')) return;
    down = {n: n, x: t.clientX, y: t.clientY, at: Date.now()};
    if (up(n, 'tr.pg-card')) { n.setAttribute('data-fe-down', ''); return; }      /* the new cards' own rules let no animation through: they and their buttons are pressed by a mark (app-feel.css) */
    var card = n.nodeName === 'TR' || n.offsetHeight > 120, wide = n.offsetWidth > 240, was = parseFloat(getComputedStyle(n).opacity);
    var to = {opacity: was * (card ? .9 : wide ? .6 : .72)};
    if (!CALM.matches && (card || !wide)) to.scale = card ? '.985' : '.96';
    try { down.a = n.animate([{}, to], {duration: CALM.matches ? 1 : 60, fill: 'forwards', easing: 'ease-out'}); } catch (x) { down = null; }
  }

  /* values in the research tables, and anything being typed, stay selectable; the rest is controls */
  function free(n) { return !!up(n, 'input,textarea,select,[contenteditable="true"],#hub-detail table,.rx-body table,.dx-share-text'); }
  on(D, 'contextmenu', function (e) { if (PHONE.matches && !free(e.target)) e.preventDefault(); }, true);
  on(D, 'dragstart', function (e) { if (PHONE.matches && !up(e.target, '[draggable="true"]')) e.preventDefault(); }, true);

  /* a hover look lights up on a tap and stays lit until the next one: in the app those rules never match */
  var seen = [];
  function cool(rules) {
    for (var i = 0; i < rules.length; i++) {
      var r = rules[i];
      if (r.selectorText && r.selectorText.indexOf(':hover') >= 0) r.selectorText = r.selectorText.replace(/:hover/g, '.fe-no');
      if (r.cssRules && r.cssRules.length) cool(r.cssRules);
    }
  }
  function coolAll() {
    [].forEach.call(D.styleSheets, function (s) {
      if (seen.indexOf(s) >= 0) return;
      try { cool(s.cssRules); } catch (e) { /* another site's font sheet: no looks in it */ }
      seen.push(s);
    });
  }
  function soon(fn, ms) { setTimeout(function () { if (W.requestIdleCallback) W.requestIdleCallback(fn, {timeout: 1500}); else fn(); }, ms); }
  soon(coolAll, 900);

  /* ---------------------------------------------------------------- 6. typing */
  function typing() { var n = D.activeElement; return n && /^(INPUT|TEXTAREA)$/.test(n.nodeName) && !/^(checkbox|radio|range|button|submit|file)$/.test(n.type) ? n : null; }
  function hints(n) {
    if (!n || !/^(INPUT|TEXTAREA)$/.test(n.nodeName)) return;
    if (!n.getAttribute('enterkeyhint')) n.setAttribute('enterkeyhint', n.type === 'search' ? 'search' : 'done');
    if (n.type === 'number' && !n.getAttribute('inputmode')) n.setAttribute('inputmode', 'decimal');
  }
  /* the page itself is never scrolled: whatever the keyboard pushed up comes back, and for search (at the top) it never leaves */
  function steady() { if (root.classList.contains('hub-open') && (W.scrollY || root.scrollTop || D.body.scrollTop)) { W.scrollTo(0, 0); D.body.scrollTop = 0; } }
  on(D, 'focusin', function (e) { if (e.target.id === 'hub-q') { steady(); requestAnimationFrame(steady); } });
  on(D, 'focusout', function () { setTimeout(function () { if (!typing()) steady(); }, 120); });
  if (W.visualViewport) on(W.visualViewport, 'scroll', function () { var n = typing(); if (!n || n.id === 'hub-q') steady(); });

  /* ---------------------------------------------------------------- the finger, for all of the above */
  var touch = null;
  on(D, 'touchstart', function (e) {
    if (card) card.gone();                                                 /* a card on its way out is closed before this touch does anything */
    if (!root.hasAttribute('data-fe-finger')) root.setAttribute('data-fe-finger', '');
    falling.slice().forEach(function (s) { if (Date.now() - s.fell > 60) rest(s); });
    sheets.forEach(function (s) {
      if (!s.on || !s.dlg || !s.low) return;
      var r = s.box.getBoundingClientRect();
      s.r = {left: r.left, top: r.top - standing(s), width: r.width, height: r.height};
    });
    var t = e.touches[0];
    touch = {x: t.clientX, y: t.clientY, n: e.target, pts: [[e.timeStamp, t.clientY]], top: THROW && up(e.target, '#hub-card .h-card-head') ? $('hub-detail').scrollTop : 0};
    hints(e.target);
    press(e);
  }, {capture: true, passive: true});
  on(D, 'touchmove', function (e) {
    var t = e.touches[0], dx = t.clientX - (touch ? touch.x : t.clientX), dy = t.clientY - (touch ? touch.y : t.clientY);
    if (touch) { touch.pts.push([e.timeStamp, t.clientY]); if (touch.pts.length > 6) touch.pts.shift(); }
    if (down && Math.abs(dx) + Math.abs(dy) > 8) lift(true);
    var n = Math.abs(dy) > 12 && touch ? typing() : null;
    /* the list is being moved: the keyboard goes. Not from the last searches under the field: they close with it, so a tap that moved a
       little hit nothing and a slide through the names shut them */
    if (n && n !== touch.n && !n.contains(touch.n) && !up(touch.n, '.sc-bd-recent')) n.blur();
  }, {capture: true, passive: true});
  on(D, 'touchend', function () { lift(); }, {capture: true, passive: true});
  on(D, 'touchcancel', function () { lift(true); }, {capture: true, passive: true});
  on(D, 'scroll', function (e) { if (down && e.target.contains(down.n)) lift(true); }, {capture: true, passive: true});      /* (a row of tabs that moves by itself undoes no press) */
  on(W, 'keydown', function (e) { if ((e.key === 'Tab' || /^Arrow/.test(e.key)) && root.hasAttribute('data-fe-finger')) root.removeAttribute('data-fe-finger'); }, true);

  /* a pull that nothing under the finger can follow goes nowhere. The two bars and the scrims always hold it; the lists only in an engine
     that cannot keep a scroll inside its own box (a listener that may say no makes every scroll under it wait for its answer) */
  function guard(e) {
    if (!touch || !e.cancelable || e.touches.length !== 1 || !PHONE.matches || !root.classList.contains('hub-open')) return;
    var dx = e.touches[0].clientX - touch.x, dy = e.touches[0].clientY - touch.y, n = e.target, x = Math.abs(dx) > Math.abs(dy);
    if (Math.abs(dx) + Math.abs(dy) < 10 || up(n, 'input[type="range"]')) return;
    for (; n && n.nodeType === 1; n = n.parentNode) {
      if (x ? n.scrollWidth <= n.clientWidth + 1 : n.scrollHeight <= n.clientHeight + 1) continue;
      var c = getComputedStyle(n);
      if (/auto|scroll/.test(x ? c.overflowX : c.overflowY) && (x || (dy > 0 ? n.scrollTop > 0 : n.scrollTop < n.scrollHeight - n.clientHeight - 1))) return;
    }
    e.preventDefault();
  }
  (W.CSS && CSS.supports && CSS.supports('overscroll-behavior', 'contain') ? [].slice.call(D.querySelectorAll('.sc-v3-bar,.sc-v3-tabs')) : [D]).forEach(function (n) { on(n, 'touchmove', guard, {passive: false}); });

  var card = null, change = null;                            /* set once the hub is in the page */
  /* ---------------------------------------------------------------- one look at what the page opens and closes, before it is painted */
  var seer = new MutationObserver(function (list) {
    var hubby = false;
    list.forEach(function (r) {
      var n = r.target;
      if (n.id === 'hub-card' || /^hub-[a-z]+-section$/.test(n.id)) hubby = true;
      else if (n.nodeName === 'DIALOG' || n.id === 'sc-v3-more' || n.id === 'sc-bell' || n.id === 'sc-help' || n.id === 'hub-filter-pop' || n.id === 'hub-views-pop') sheetChanged(n);
    });
    if (hubby && change) change();
  });
  seer.observe(D.body, {attributes: true, attributeFilter: ['hidden', 'open'], subtree: true});

  /* ---------------------------------------------------------------- the hub: its list, its card, its pages */
  V.onHub(function (hub) {
    var center = $('hub-center'), panel = $('hub-card'), detail = $('hub-detail'), bar = D.querySelector('.sc-v3-bar'), tabs = D.querySelector('.sc-v3-tabs');
    if (!center || !panel || !detail || !bar || !tabs) return;

    /* 2. the card. halt() leaves the page exactly as the hub has it */
    var CLOSE = '[data-hub="card-close"]', dim = make('fe-dim'), moves = [], out = false, open = !panel.hidden, visit = false;
    dim.hidden = true;
    hub.insertBefore(dim, panel);
    function halt() {
      moves.forEach(function (m) { m.stop(); });
      moves = [];
      dim.hidden = true;
      delete detail.__appClosing;
      if (panel.style.pointerEvents) panel.style.pointerEvents = '';
    }
    /* from (none: where it stands) / to: how far off to the right the card is, 0 to 1. The board goes a quarter as far and darkens. All
       sizes are read before anything is written */
    function slide(from, to, ms, done) {
      var r = panel.getBoundingClientRect(), h = hub.getBoundingClientRect(), high = bar.offsetHeight, over = r.top < h.top - 4;        /* it has a header of its own and covers ours */
      if (from == null) from = Math.max(0, Math.min(1, (r.left - h.left) / (r.width || 1)));
      halt();
      dim.style.top = over ? -high + 'px' : '';
      dim.hidden = false;
      moves = [run(panel, [{translate: from * 100 + '% 0'}, {translate: to * 100 + '% 0'}], ms, EASE, done),
        run(dim, [{opacity: .5 * (1 - from)}, {opacity: .5 * (1 - to)}], ms)];
      (over ? [center, bar] : [center]).forEach(function (b) { moves.push(run(b, [{translate: -24 * (1 - from) + '% 0'}, {translate: -24 * (1 - to) + '% 0'}], ms)); });
    }
    /* moved: the card came with another page (a pick out of My slip): its Back leads to that page, not to the board under it */
    function arrive(moved) {
      out = false; visit = moved;
      if (still() || inPop) halt(); else slide(1, 0, 320, halt);
    }
    /* a finger closes the card: the card itself slides away from where it stands, and the page closes it when it is out of sight. Nothing is
       copied, moved or styled again, so it starts with the finger and nothing of the card stays behind. What is pressed on the way finds it
       closed: gone() comes first. Every other way out (the phone's Back, a key, the page itself) closes it at once. */
    function goOut() {
      if (out) return true;
      if (panel.hidden || visit || still() || !detail.querySelector(CLOSE)) return false;
      out = true;
      if (W.GraderBoard && W.GraderBoard.settle) W.GraderBoard.settle();      /* the board comes into sight with the first step: what it is owed is painted now */
      slide(null, 1, 300, gone);
      /* Keep the outgoing frame intact when the first research answer arrives mid-slide.
         The hub still accepts the answer. halt clears this on every exit, including an interruption. */
      detail.__appClosing = true;
      panel.style.pointerEvents = 'none';                    /* a quick tap is for the board under it */
      return true;
    }
    function gone() {
      if (!out) return;
      out = false;
      var b = !panel.hidden && detail.querySelector(CLOSE);  /* (looked up now: the card may have been drawn again on the way) */
      if (b) b.click();
      halt();
    }

    /* 4. pages: each comes back where it was left */
    var PAGE = /^hub-[a-z]+-section$/, at = page(), left = {}, noted = '', bringing = null, since = 0;
    /* applike-1223: Slips keeps its tab in the app, so each of its tabs has a place of its own */
    function slot(id) { var t = V.place && id === 'hub-studio-section' && $(id).querySelector('.h-studio-tabs [aria-selected="true"]'); return t ? id + '|' + t.getAttribute('data-id') : id; }
    function page() { for (var n = center.firstElementChild; n; n = n.nextElementSibling) if (PAGE.test(n.id) && !n.hidden) return n.id; return ''; }
    /* measured from the page's own top: what stands above it (the Edge strip, the title) differs from page to page */
    function keep() {
      var n = $(at);
      if (!n || n.hidden) return;                            /* the page has turned already: the list stands where the new one put it */
      if (!bringing) left[slot(at)] = center.scrollTop > 0 ? center.scrollTop - n.offsetTop : null;
      noted = at;
    }
    on(center, 'scroll', function () { noted = ''; });         /* a place holds until the list moves */
    on(D, 'scout:board-land', function () {
      if (W.scoutPolish0101 === false) return;
      if (bringing) bringing();
      delete left[slot('hub-board-section')];
    });
    /* the first frames follow what the page still changes above it; a page that is still filling takes its place as soon as it is long
       enough, unless something else moves it first */
    function bring(id, from) {
      var n = $(id), mine = null, t = 0, ro = null, first = 4;
      function stop() { clearTimeout(t); if (ro) ro.disconnect(); if (bringing === stop) bringing = null; }
      function set() {
        if (bringing !== stop) return;
        var y = from + n.offsetTop, is = center.scrollTop;
        if (!first && mine !== null && Math.abs(is - mine) > 2) { stop(); return; }
        if (Math.abs(is - y) > 1) center.scrollTop = y;
        mine = center.scrollTop;
        if (first) { first--; requestAnimationFrame(set); } else if (mine >= y - 1 || !ro) stop();
      }
      bringing = stop;
      if (W.ResizeObserver) { ro = new ResizeObserver(function () { if (!first) set(); }); ro.observe(n); t = setTimeout(stop, 4000); }
      set();
    }
    function turn(id) {
      if (bringing) bringing();
      /* the phone's own Back can turn the page before its place is read: an older place of ours is not where the member left it, and the hub
         has put the board back by itself */
      if (noted !== at) left[slot(at)] = null;
      at = id; since = Date.now(); soon(coolAll, 900);
      id = slot(id);
      if (left[id] != null) bring(at, left[id]);
      if (!still() && !inPop) { var f = run(center, [{opacity: .3}, {opacity: 1}], 120, 'ease-out', function () { f.stop(); }); }
    }
    on(center, 'touchstart', function () { if (bringing) bringing(); });
    /* a tab of Slips is pressed: the one that opens stands where it was left */
    function slipTab() {
      var was = slot(at);
      setTimeout(function () {
        var now = slot(at);
        if (now === was || at !== 'hub-studio-section') return;
        if (bringing) bringing();
        if (left[now] != null) bring(at, left[now]);
      }, 0);
    }

    /* a page the hub empties to say "Loading" while it reads again keeps what it showed until the new answer is in */
    ['hub-record-body', 'hub-book-board'].forEach(function (id) {
      var box = $(id);
      if (!box) return;
      new MutationObserver(function (list) {
        if (Date.now() - since > 400 || box.children.length !== 1 || !/^Loading\b/.test(box.textContent.trim())) return;
        var old = [];
        list.forEach(function (r) { [].forEach.call(r.removedNodes, function (n) { if (n.parentNode !== box) old.push(n); }); });
        if (old.some(function (n) { return n.nodeType === 1 && !/^Loading\b/.test(n.textContent.trim()); })) box.replaceChildren.apply(box, old);
      }).observe(box, {childList: true});
    });

    function mine(e) { e.preventDefault(); e.stopImmediatePropagation(); }
    card = {gone: gone, keep: keep, slip: slipTab, back: function (e) {
      if (!up(e.target, '#hub-card ' + CLOSE) || !goOut()) return false;
      mine(e);
      return true;
    }, flick: function (e) {                                  /* a pull down on the card's head, as the hub reads it */
      var t = e.changedTouches[0], n = touch && touch.n;
      if (e.type !== 'touchend' || e.touches.length || !t || !up(n, '#hub-card .h-card-head') || up(n, 'button,a,select')) return;
      var dy = t.clientY - touch.y, v = THROW ? speed(touch.pts, e.timeStamp) : 0, thrown = THROW && dy > 12 && dy > Math.abs(t.clientX - touch.x) && touch.top <= 0 && dy + v * COAST > panel.offsetHeight / 2;
      if (v < -.2 && dy > 70) { lift(true); e.stopImmediatePropagation(); return; }      /* pulled and pushed back up: it stays (the hub reads the distance alone) */
      if (dy <= 70 && !thrown) return;
      if (goOut()) { lift(true); e.stopImmediatePropagation(); }
      else if (dy <= 70 && (n = detail.querySelector(CLOSE))) n.click();                          /* (further than that the hub closes it itself) */
    }, tab: function (e, a) {
      if (a.getAttribute('aria-current') !== 'page') { tick('select'); return false; }
      if (!panel.hidden) {                                   /* the board's tab over an open card: back to the board */
        var b = detail.querySelector(CLOSE);
        if (b) { mine(e); if (!goOut()) b.click(); return true; }
      }
      toTop();
      return false;
    }};
    /* a page that gets shorter on the way (Auto-build gives way to My slip) stops the engine's own run: it is started again */
    var run0 = 0;
    function toTop() {
      var was = -1, again = 0;
      function go() { center.scrollTo({top: 0, behavior: still() || again > 2 ? 'auto' : 'smooth'}); }
      clearInterval(run0);
      go();
      run0 = setInterval(function () {
        var y = center.scrollTop;
        if (y <= 0 || again > 3) { clearInterval(run0); return; }
        if (y === was) { again++; go(); }
        was = y;
      }, 70);
    }
    on(center, 'touchstart', function () { clearInterval(run0); });
    change = function () {
      var id = page(), moved = id !== at, now = !panel.hidden;
      if (now !== open) { open = now; if (now) arrive(moved); else { out = false; halt(); } }
      if (moved) turn(id);
    };
    pull(hub, center);
  });

  /* ---------------------------------------------------------------- 1. pull to refresh */
  function pull(hub, center) {
    var ring = make('fe-pull', '<svg viewBox="0 0 28 28"><circle cx="14" cy="14" r="10.5"/><path d="M14 3.5a10.5 10.5 0 0110.5 10.5"/></svg>'), top = make('fe-top');
    var g = null, busy = false, held = null, live = false, atTop = true, REST = 52, GO = 64;
    ring.hidden = true;
    hub.appendChild(ring); center.appendChild(top);
    function soft(y, h) { return y <= 0 ? 0 : h * (1 - 1 / (y * .55 / h + 1)); }       /* the resistance an iPhone list has */
    function show(y) {
      ring.hidden = false;
      ring.style.opacity = Math.max(0, Math.min(1, (y - 14) / 40));
      ring.style.transform = 'translate3d(0,' + (CALM.matches ? 12 : Math.max(6, y / 2 - 14)) + 'px,0) rotate(' + (CALM.matches ? 0 : Math.round(y * 3.2)) + 'deg)';
    }
    function lit() { ring.getAnimations().forEach(function (a) { a.cancel(); }); }
    function drop() { lit(); ring.hidden = true; ring.classList.remove('is-on'); ring.style.opacity = ring.style.transform = ''; }
    function set(y) { center.style.translate = y && !CALM.matches ? '0 ' + y + 'px' : ''; }
    function ease(from, to, done) {
      if (held) held.stop();
      if (CALM.matches) { held = null; set(0); done(); return; }
      held = run(center, [{translate: '0 ' + from + 'px'}, {translate: '0 ' + to + 'px'}], 300, EASE, function () { held.stop(); held = null; set(to); done(); });
    }
    /* the page's own refresh: a price page has its own, every other page has the board's */
    function button() {
      var s = [].filter.call(center.children, function (n) { return n.nodeName === 'SECTION' && !n.hidden; })[0], b = s && s.querySelector('[data-hub="refresh-markets"]');
      return b && !b.disabled && b.getClientRects().length ? b : hub.querySelector('.h-refresh[data-hub="refresh"]') || hub.querySelector('[data-hub="refresh"]');
    }
    /* did new lines come? An answer "nothing changed" leaves every line the object it was (board.js boardRecs) */
    function lines() { return V.boardRecs ? V.boardRecs() : {}; }
    function other(was) { var now = lines(), k = Object.keys(now); return k.length !== Object.keys(was).length || k.some(function (id) { return now[id] !== was[id]; }); }
    function refresh(from) {
      var b = button(), t0 = Date.now(), t = 0, mo = null, over = false;
      if (!b) { finish(from); return; }
      busy = true;
      var was = Object.assign({}, lines());
      ring.classList.add('is-on');
      ring.style.opacity = 1; ring.style.transform = 'translate3d(0,12px,0)';
      ease(from, REST, function () {});
      function working() { return b.isConnected && (b.getAttribute('aria-busy') === 'true' || b.disabled); }
      function end() {
        if (over) return;
        over = true; clearTimeout(t); mo.disconnect();
        if (V.offline) tick('error'); else if (other(was)) tick('success');      /* new lines, or none could come; nothing new says nothing */
        requestAnimationFrame(function () { busy = false; finish(CALM.matches ? 0 : REST); });       /* after the frame that shows the new board */
      }
      function check() { if (!working() && Date.now() - t0 > 600) end(); }
      mo = new MutationObserver(function () { setTimeout(check, 0); });
      mo.observe(b, {attributes: true, attributeFilter: ['aria-busy', 'disabled']});
      t = setTimeout(end, 6000);
      b.click();
      setTimeout(check, 650);
    }
    function finish(from) {
      if (!CALM.matches) run(ring, [{opacity: ring.style.opacity || 0}, {opacity: 0}], 200, 'ease-out');
      ease(from, 0, drop);
    }
    function move(e) {
      if (!g || e.touches.length !== 1) { if (g && !g.on) g = null; return; }
      var t = e.touches[0], dy = t.clientY - g.y, dx = t.clientX - g.x, own = IPHONE ? Math.max(0, -center.scrollTop) : 0;
      if (!g.on) {
        if (Math.abs(dy) < 7 && Math.abs(dx) < 7) return;
        if (dy <= 0 || Math.abs(dx) > dy * .8) { g = null; return; }
        if (IPHONE && !own && dy < 26) return;               /* its own stretch starts a little later */
        g.on = true; g.own = own > 0; g.y0 = g.y + (IPHONE ? 0 : 7);
        lit();
        lift(true);
      }
      if (!g.own && e.cancelable) e.preventDefault();
      if (g.own) g.at = own; else { g.at = g.from + soft(t.clientY - g.y0, g.h); set(g.at); }
      show(g.at);
      if (g.at >= GO !== g.far) { g.far = !g.far; if (g.far) tick('light'); }
    }
    function end(e) {
      var k = g;
      g = null;
      arm();
      if (!k || !k.on) return;
      if (e.type === 'touchend' && k.at >= GO) refresh(k.own ? 0 : k.at);      /* its own stretch goes back by itself while ours opens */
      else if (k.own) { run(ring, [{opacity: ring.style.opacity || 0}, {opacity: 0}], 180, 'ease-out', drop); }
      else finish(k.at);
    }
    /* only while the list stands at its top may a touch be held back for this: everywhere else it scrolls without asking */
    function arm() {
      if (g || live === (IPHONE || atTop)) return;
      live = !live;
      center[live ? 'addEventListener' : 'removeEventListener']('touchmove', move, {passive: IPHONE});
    }
    if (W.IntersectionObserver && !IPHONE) new IntersectionObserver(function (l) { atTop = l[l.length - 1].isIntersecting; arm(); }, {root: center}).observe(top);
    arm();
    on(center, 'touchstart', function (e) {
      if (busy || e.touches.length !== 1 || !PHONE.matches || up(e.target, 'dialog,.h-pop,.fe-veil,input[type="range"]') || center.scrollTop > 0) { g = null; return; }
      var from = held ? shiftOf(center, 1) : 0;
      if (held) { held.stop(); held = null; set(from); lit(); }        /* caught on its way back */
      g = {x: e.touches[0].clientX, y: e.touches[0].clientY, h: center.clientHeight, from: from, at: from, on: false, far: false};
      if (from) { g.on = true; g.y0 = g.y; }
    });
    on(center, 'touchend', end); on(center, 'touchcancel', end);
  }

  /* ---------------------------------------------------------------- presses, before the page sees them */
  var ADD = '#hub-rows .h-add,[data-hub="add"],[data-hub="detail-add"],[data-v3p="add"]';
  var H_SELECT = '#hub-sports button,#hub-books button,.rx-tabs button,.sb-qs-book,.sb-seg button,#hub-card [role="tab"],#hub-card .v3p-seg button,#hub-card .h-series-bar,[data-hub="studio-tab"]';
  var BUILD = '#hub-generate,.bm-b,.h-gen-act,#hub-build-panel button,[data-rx="pool-run"]';
  var H_LIGHT = ADD + ',#hub-generate,[data-rx="pool-run"],[data-hub="use-generated"],[data-u="copy"],[data-u="track"],.sb-preset,.rx-pool-preset,.bm-b,.sb-sport-btn,.h-star,#hub-quick9 button,[data-rx="use-view"]';
  function picks() { var n = $('hub-slip-count') || $('hub-tab-slip-n'); return n ? parseInt(n.textContent, 10) || 0 : 0; }
  on(W, 'click', function (e) {
    if (pressShut(e) || !card) return;
    card.keep();
    if (V.place && up(e.target, '[data-hub="studio-tab"]')) card.slip();
    if (!e.isTrusted || e.defaultPrevented || card.back(e)) return;
    var a = up(e.target, '.sc-v3-tabs [data-v3-nav]');
    if (a) { card.tab(e, a); return; }
    heed(e);
    if (up(e.target, H_LIGHT)) { tick('light'); return; }
    if (up(e.target, H_SELECT)) { tick('select'); }
  }, true);
  ['popstate', 'hashchange'].forEach(function (t) { on(W, t, function () { if (card) card.keep(); }, true); });
  on(W, 'keydown', function () { if (card) card.gone(); }, true);
  on(W, 'touchend', function (e) { if (card) card.flick(e); }, {capture: true, passive: true});
})();
