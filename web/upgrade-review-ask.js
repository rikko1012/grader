/* ra-1210 (owner 2026-12-10: "We need more reviews. Prompt everyone who has won a slip with Prop Grader to leave a review with a
   direct link."). Served at /upgrade/review-ask.js and added to the member pages ONLY while SCOUT_REVIEW_ASK is on
   (server.review_ask_page); off, nothing here exists.
   One small card, fixed to the bottom corner (no layout shift on the board), asked for once the page is idle: the server decides
   (review_ask.py - a paid member whose tracked slip WON and no review; once per won slip; 30 quiet days after "Not now").
   The button is a plain link to /reviews#write (the form opens there); no incentive of any kind. A failure leaves the page as it was.
   It steps aside while a player card is open (that card has its own bottom dock) and leaves room after the board's last row. */
(function () {
  'use strict';
  if (window.scoutReviewAsk) return;
  /* launch-1225 4.5: inside the iPhone app only Apple's own prompt may ask for a rating (App Review 5.6.1). Nothing is asked of the server
     either, so the one ask a won slip has is kept for the site. A home-screen web page is the site. */
  if (/(?:^|\s)PropGraderApp\/1\.0(?:\s|$)/.test(navigator.userAgent)) return;
  window.scoutReviewAsk = true;
  var D = document, API = '/api/upgrade/review-ask', HREF = '/reviews#write', LS = 'pg_review_ask', QUIET = 30 * 864e5, RECHECK = 20 * 6e4;
  var TEXT = 'Tell other members what you think of Prop Grader. Every review is posted, good or bad.';
  var TITLE = {won: 'Your slip won'};
  var card = null, asked = 0, busy = false, GAP = 10;

  function store(fn) { try { return fn(window.localStorage); } catch (e) { return null; } }
  function local() { return store(function (s) { var v = JSON.parse(s.getItem(LS) || 'null'); return v && typeof v === 'object' ? v : {}; }) || {}; }
  function remember(k) { store(function (s) { var v = local(); v[k] = Date.now(); s.setItem(LS, JSON.stringify(v)); }); }
  /* the fast path: a dismissal on this device skips the request; the server keeps the same rule for every device */
  function quiet() { var v = local(); return typeof v.d === 'number' && Date.now() - v.d < QUIET; }

  function send(action, slip, keep) {
    try {
      fetch(API, {method: 'POST', credentials: 'same-origin', keepalive: !!keep, headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({action: action, slip_id: slip || null})}).catch(function () {});
    } catch (e) { /* the server simply asks again later */ }
  }

  var CSS = [
    '#pg-ra{--ra-bg:var(--sc-s1,var(--u-panel,#141a24));--ra-line:var(--sc-edge,var(--u-line,#2a3546));--ra-text:var(--sc-text,var(--u-text,#eef2f8));',
    '--ra-muted:var(--sc-muted,var(--u-muted,#a9b4c4));--ra-acc:var(--sc-accent,#5b9dff);--ra-cta:var(--sc-cta-bg,#2f6fed);--ra-cta-ink:var(--sc-cta-ink,#fff);',
    '--ra-shadow:0 1px 0 rgba(255,255,255,.04) inset,0 22px 48px -18px rgba(0,0,0,.7),0 2px 8px rgba(0,0,0,.35);',
    'position:fixed;right:24px;bottom:24px;z-index:94;width:360px;max-width:calc(100vw - 24px);box-sizing:border-box;margin:0;',
    'display:grid;grid-template-columns:auto minmax(0,1fr);gap:4px 14px;padding:16px 16px 14px;background:var(--ra-bg);color:var(--ra-text);',
    'border:1px solid var(--ra-line);border-radius:14px;box-shadow:var(--ra-shadow);font:400 14px/1.45 var(--sc-font,Outfit,system-ui,-apple-system,"Segoe UI",sans-serif);',
    'text-align:left;-webkit-font-smoothing:antialiased}',
    '#pg-ra[hidden]{display:none!important}',
    '#pg-ra .ra-mark{grid-row:1/span 3;width:38px;height:38px;border-radius:10px;display:grid;place-items:center;color:var(--ra-acc);',
    'background:color-mix(in srgb,var(--ra-acc) 14%,transparent);box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--ra-acc) 34%,transparent)}',
    '#pg-ra .ra-mark svg{width:20px;height:20px;display:block}',
    '#pg-ra h2{margin:1px 0 0;font-size:16px;line-height:1.3;font-weight:600;letter-spacing:-.01em;color:var(--ra-text)}',
    '#pg-ra p{margin:0;color:var(--ra-muted);font-size:13.5px;line-height:1.45}',
    '#pg-ra .ra-acts{display:flex;flex-wrap:wrap;gap:8px;margin-top:10px}',
    '#pg-ra .ra-go,#pg-ra .ra-no{font:inherit;font-size:14px;font-weight:600;min-height:40px;border-radius:9px;padding:0 16px;display:inline-flex;',
    'align-items:center;justify-content:center;cursor:pointer;text-decoration:none;box-sizing:border-box;transition:filter .16s,background .16s}',
    '#pg-ra .ra-go{background:var(--ra-cta);color:var(--ra-cta-ink);border:1px solid transparent}#pg-ra .ra-go:hover{filter:brightness(1.08)}',
    '#pg-ra .ra-no{background:transparent;color:var(--ra-text);border:1px solid var(--ra-line)}',
    '#pg-ra .ra-no:hover{background:color-mix(in srgb,var(--ra-text) 7%,transparent)}',
    '#pg-ra a:focus-visible,#pg-ra button:focus-visible{outline:2px solid var(--ra-acc);outline-offset:2px}',
    'html[data-theme=light] #pg-ra{--ra-bg:var(--sc-s1,var(--u-panel,#fff));--ra-line:var(--sc-edge,var(--u-line,rgba(16,24,48,.12)));',
    '--ra-text:var(--sc-text,var(--u-text,#0e1320));--ra-muted:var(--sc-muted,var(--u-muted,#4b566d));--ra-acc:var(--sc-accent,#1f5fd6);',
    '--ra-cta:var(--sc-cta-bg,#1f5fd6);--ra-shadow:0 18px 40px -18px rgba(16,24,48,.35),0 2px 6px rgba(16,24,48,.1)}',
    '@media (prefers-color-scheme:light){html[data-ui-v3]:not([data-theme]) #pg-ra{--ra-shadow:0 18px 40px -18px rgba(16,24,48,.35),0 2px 6px rgba(16,24,48,.1)}}',
    /* the classic hub keeps its light values inside .scout-hub (the root --u-* stay dark) and the card sits outside it: literal values */
    'html[data-theme=light]:not([data-ui-v3]) #pg-ra{--ra-bg:#fff;--ra-line:rgba(16,24,48,.12);--ra-text:#0e1320;--ra-muted:#4b566d;',
    '--ra-acc:#1f5fd6;--ra-cta:#1f5fd6;--ra-cta-ink:#fff}',
    '#pg-ra.ra-away{display:none!important}',                             /* a player card is open: stepped aside, not closed */
    /* room after the board's last row while the card shows, so the end of the board scrolls clear of it (nothing above moves) */
    'html.pg-ra-room #hub-center::after{content:"";display:block;height:var(--pg-ra-room,0px);pointer-events:none}',
    '@media (max-width:640px){#pg-ra{left:12px;right:12px;width:auto;max-width:none;padding:14px 14px 12px;gap:3px 12px}',
    '#pg-ra .ra-mark{width:34px;height:34px}#pg-ra .ra-acts{margin-top:8px}#pg-ra .ra-go{flex:1 1 auto}}',
    '@media (prefers-reduced-motion:no-preference){#pg-ra{animation:pg-ra-in .26s cubic-bezier(.2,.8,.2,1)}}',
    '@keyframes pg-ra-in{from{opacity:0;transform:translateY(10px)}to{opacity:1;transform:none}}',
    '@media print{#pg-ra{display:none!important}}'
  ].join('');
  var STAR = '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path fill="currentColor" d="M12 2.8l2.8 5.9 6.4.8-4.7 4.4 1.2 6.4L12 17.2l-5.7 3.1 1.2-6.4-4.7-4.4 6.4-.8z"/></svg>';

  /* ---- a player card (#hub-card) covers the board and has its own bottom dock (Slip, Previous, Next): while one is open the card
     steps aside, and an ask that arrives then waits (its "shown" too), so it is never spent unseen. The hub toggles hidden on it. */
  var pending = null, mo = null;
  function away() { var h = D.getElementById('hub-card'); return !!(h && !h.hidden); }
  function watch() {
    if (mo || !window.MutationObserver) return;
    mo = new MutationObserver(function (recs) {
      for (var i = 0; i < recs.length; i++) {
        if (recs[i].target.id === 'u-toast') { place(); continue; }
        if (recs[i].target.id !== 'hub-card') continue;
        if (pending) { if (!away()) { var d = pending; pending = null; show(d); } }
        else { place(); setTimeout(place, 400); }
        return;
      }
    });
    mo.observe(D.body, {attributes: true, attributeFilter: ['hidden'], subtree: true});
    // A slip save can finish after the click timers. Watch only the shared toast for that case.
    var toast = D.getElementById('u-toast');
    if (toast) mo.observe(toast, {attributes: true, attributeFilter: ['class']});
  }

  /* ---- placement: above any fixed bar or control at the bottom (phone tab bar, Slip tray, a toast, the update notice) */
  function layerOf(el, vh) {
    for (var n = el; n && n !== D.body && n !== D.documentElement; n = n.parentElement) {
      if (n === card) return null;
      var pos = getComputedStyle(n).position;
      if (pos === 'sticky') {                                               /* a bar stuck to the bottom inside a full-screen layer */
        var rs = n.getBoundingClientRect();
        if (rs.bottom >= vh - 4 && rs.height < vh * 0.5) return n;
        continue;
      }
      if (pos !== 'fixed') continue;
      return n.getBoundingClientRect().height >= vh * 0.9 ? null : n;       /* a whole-screen layer (the hub) is not a bar */
    }
    return null;
  }
  function place() {
    if (!card || card.hidden) return;
    var a = away();
    if (card.classList.contains('ra-away') !== a) card.classList.toggle('ra-away', a);
    if (a || !card.getClientRects().length) return;                         /* stepped aside: no box to measure */
    var vh = window.innerHeight, base = window.innerWidth <= 640 ? 12 : 24, bottom = base;
    card.style.right = window.innerWidth > 640 ? sideOf(vh, base) + 'px' : '';   /* a phone keeps the stylesheet's 12px edges */
    // A short toast between sample points can be invisible to hit testing.
    // Reserve its box even while it fades in and ignores pointer events.
    var toast = D.querySelector('#u-toast.on');
    if (toast && toast.getClientRects().length && getComputedStyle(toast).position === 'fixed') {
      var tr = toast.getBoundingClientRect(), cr = card.getBoundingClientRect();
      if (tr.left < cr.right && tr.right > cr.left && tr.top > cr.height + GAP) {
        bottom = Math.max(bottom, Math.ceil(vh - tr.top + GAP));
      }
    }
    for (var k = 0; k < 6; k++) {
      card.style.bottom = 'calc(' + bottom + 'px + env(safe-area-inset-bottom, 0px))';
      var r = card.getBoundingClientRect(), lift = 0;
      for (var x = r.left + 4; x < r.right; x += 16) {
        [r.top + 4, r.top + r.height / 2, r.bottom - 2, r.bottom + GAP - 1].forEach(function (y) {
          if (y >= vh) return;
          (D.elementsFromPoint ? D.elementsFromPoint(x, y) : []).forEach(function (el) {
            var n = card.contains(el) ? null : layerOf(el, vh), s = n && getComputedStyle(n);
            if (!n || s.visibility === 'hidden' || s.opacity === '0') return;
            lift = Math.max(lift, r.bottom + GAP - n.getBoundingClientRect().top);
          });
        });
      }
      if (lift <= 0) break;
      var next = Math.ceil(vh - r.bottom + lift);
      if (next > vh * 0.6) break;                                           /* no room above: it stays (it can be dismissed) */
      bottom = next;
    }
    room();
  }
  /* desktop: the Slip column on the right holds Track / Copy at its foot, so the card sits just left of it (over the board, whose
     rows scroll clear) when there is room; otherwise the corner */
  function sideOf(vh, base) {
    var w = window.innerWidth, s = D.querySelector('#u-hub .h-slip');
    if (!s || !s.getClientRects().length || getComputedStyle(s).visibility === 'hidden') return base;
    var r = s.getBoundingClientRect();
    if (r.left < w / 2 || r.right < w - 4 || r.height < vh * 0.5) return base;            /* not a full-height right column */
    var right = Math.ceil(w - r.left + base);
    return w - right - card.offsetWidth >= 200 ? right : base;
  }
  /* the board's scroller (#hub-center) gets room after its last row the height of the card's reach, so the last row and
     Previous / Next scroll clear; only space at the very end, so nothing visible moves */
  function room() {
    var sc = D.getElementById('hub-center'), R = D.documentElement;
    if (!sc) return;
    var r = card.getBoundingClientRect(), b = sc.getBoundingClientRect(), pad = parseFloat(getComputedStyle(sc).paddingBottom) || 0;
    var h = Math.max(0, Math.ceil(Math.min(b.bottom, window.innerHeight) - r.top + GAP - pad));
    R.style.setProperty('--pg-ra-room', h + 'px');
    if (!R.classList.contains('pg-ra-room')) R.classList.add('pg-ra-room');
  }

  function close(action) {
    if (!card) return;
    var slip = card.getAttribute('data-slip');
    if (action) send(action, slip, action === 'open');
    if (action === 'dismiss') remember('d');                              /* "Not now": 30 quiet days; "Leave a review" = shown */
    card.hidden = true;
    D.documentElement.classList.remove('pg-ra-room');
    D.documentElement.style.removeProperty('--pg-ra-room');
    if (mo) { mo.disconnect(); mo = null; }
    window.removeEventListener('resize', place);
    window.removeEventListener('hashchange', soon);
    D.removeEventListener('click', soon, true);
  }
  /* fixed layers come and go after it shows (a toast with Undo after an add, a sheet, a new view): place it again shortly after */
  var soonT = [];
  function soon() { soonT.forEach(clearTimeout); soonT = [setTimeout(place, 350), setTimeout(place, 1200)]; }

  function show(d) {
    if (card || !TITLE[d.kind]) return;
    if (away()) { pending = d; watch(); return; }                          /* shown (and recorded) once the player card closes */
    var st = D.createElement('style');
    st.id = 'pg-ra-style';
    st.textContent = CSS;
    D.head.appendChild(st);
    card = D.createElement('aside');
    card.id = 'pg-ra';
    card.setAttribute('aria-labelledby', 'pg-ra-title');
    card.setAttribute('data-kind', d.kind);
    card.setAttribute('data-slip', d.slip_id || '');
    card.innerHTML = '<span class="ra-mark">' + STAR + '</span><h2 id="pg-ra-title"></h2><p></p><div class="ra-acts">' +
      '<a class="ra-go" href="' + HREF + '">Leave a review</a><button type="button" class="ra-no">Not now</button></div>';
    card.querySelector('h2').textContent = TITLE[d.kind];
    card.querySelector('p').textContent = TEXT;
    card.querySelector('.ra-go').addEventListener('click', function () { close('open'); });
    card.querySelector('.ra-no').addEventListener('click', function () { close('dismiss'); });
    card.addEventListener('keydown', function (e) { if (e.key === 'Escape') close('dismiss'); });
    D.body.appendChild(card);
    watch();
    place();
    setTimeout(place, 400);                                                /* after the entrance animation and late bars */
    window.addEventListener('resize', place, {passive: true});
    window.addEventListener('hashchange', soon);
    D.addEventListener('click', soon, true);
    send('shown', d.slip_id);                                             /* once per settled slip: the server records it */
  }

  function check() {
    if (card || pending || busy || quiet() || D.hidden) return;
    busy = true;
    asked = Date.now();
    fetch(API, {credentials: 'same-origin', cache: 'no-store'}).then(function (r) { return r.ok ? r.json() : null; }).then(function (d) {
      busy = false;
      if (d && d.ask === true && typeof d.kind === 'string' && !quiet()) show(d);
    }).catch(function () { busy = false; });
  }

  function later() {
    var go = function () { (window.requestIdleCallback || function (f) { return setTimeout(f, 1); })(check, {timeout: 4000}); };
    setTimeout(go, 2500);                                                  /* never in the way of the page's own first loads */
  }
  D.addEventListener('visibilitychange', function () { if (!D.hidden && !card && !pending && Date.now() - asked > RECHECK) check(); });
  if (D.readyState === 'complete') later(); else window.addEventListener('load', later);
})();
