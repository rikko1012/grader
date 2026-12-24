/* The ad landing page at /start (start_v2.py inlines this file). The page is complete without it: the server prints the ad angle's
   headline, every section and picture is there, the recording's first frame stands in the phone, and there is only no join bar. This file is the only
   thing that sets html.js. What it does:
   1. Counts: the page view and the Join / Discord / tour clicks go to this site only, as anonymous daily totals (landing_funnel.py). Nothing
      is sent with Global Privacy Control or Do Not Track on, and nothing here stops or changes a click: Join is a plain link.
   2. Arrivals: elements marked .rv get .in as they come into view. They are never hidden, they only move.
   3. Join bar: shown after the hero button has scrolled away; away over the plans, the last button and the footer.
   4. The recording: fetched only after the page has loaded and never for a data-saving browser, shown only once it is playing (its
      real still shows until then, and stays if it never plays), paused off screen; a refused start is retried on the first touch.
   5. The ad's own utm tags go on to the checkout and to the tour, and nothing else of the address does (web/tour/plans.js: same rule).
   6. What follows the recording's own clock (the constants below): the touch dot, and the colour of the strip under
      the app that holds the home indicator, which is the colour of whichever of the app's bottom bars is above it. */
(function () {
  'use strict';
  /* Seconds of the recording, FROM THE CLIP'S LOG (footage/board_first_c/clip.json): set them again when the clip changes. */
  var TAP_AT = 2.0, BACK_AT = 11.267;
  var TAPS = [                   /* finger down at, dot shown this long before, place in % of the app picture */
    { at: TAP_AT, lead: 0.55, x: 51, y: 11.68 },      /* the prop's row on the board (also --tap-x, --tap-y in start2.css) */
    { at: BACK_AT, lead: 0.25, x: 11.19, y: 11.06 }   /* the card's own Back */
  ];
  var TAP_RIPPLE = 0.6;          /* the ripple lasts this long */
  var BAR_UP = 7.15;             /* the card's own action bar appears at the bottom (log 7.167) ... */
  var BAR_DOWN = 10.083;         /* ... and gives way to the navigation bar (log 10.1) */
  var D = document, W = window, R = D.documentElement;
  R.classList.add('js');

  /* counts */
  var quiet = !!(navigator.globalPrivacyControl || navigator.doNotTrack === '1' || W.doNotTrack === '1');
  function send(e, pos, plan) {
    if (quiet || !navigator.sendBeacon) return;
    try {
      navigator.sendBeacon('/api/landing_funnel', JSON.stringify({ e: e, v: 'v2', a: R.getAttribute('data-angle') || 'none', pos: pos || '', plan: plan || '' }));
    } catch (x) {}
  }
  D.addEventListener('click', function (ev) {
    var a = ev.target && ev.target.closest ? ev.target.closest('[data-ev]') : null;
    if (a) send(a.getAttribute('data-ev'), a.getAttribute('data-pos'), a.getAttribute('data-plan'));
  }, true);
  if (D.visibilityState === 'hidden') {          /* opened in a background tab: a view when it is first seen */
    D.addEventListener('visibilitychange', function once() {
      if (D.visibilityState === 'hidden') return;
      D.removeEventListener('visibilitychange', once);
      send('view');
    });
  } else send('view');

  var calm = !!(W.matchMedia && W.matchMedia('(prefers-reduced-motion: reduce)').matches);

  function ready() {
    function $(s) { return D.querySelector(s); }
    function $$(s) { return [].slice.call(D.querySelectorAll(s)); }

    /* arrivals */
    var rv = $$('.rv'), beat = $('.bub-b');
    function showAll() { rv.forEach(function (e) { e.classList.add('in'); }); if (beat) beat.classList.add('go'); }
    if (calm || !('IntersectionObserver' in W)) showAll();
    else {
      var io = new IntersectionObserver(function (es) {
        es.forEach(function (e) { if (e.isIntersecting) { e.target.classList.add(e.target === beat ? 'go' : 'in'); io.unobserve(e.target); } });
      }, { rootMargin: '0px 0px -8% 0px', threshold: 0.05 });
      rv.forEach(function (e) { io.observe(e); });
      if (beat) io.observe(beat);
      W.addEventListener('pagehide', showAll);
    }

    /* the ad's tags on the way out */
    var tags = location.search.slice(1).split('&').filter(function (p) { return /^utm_(source|medium|campaign|term|content)=/.test(p); }).join('&');
    if (tags) $$('a[href*="whop.com/checkout/"],a[href^="/pay?"],a[href="/tour"]').forEach(function (a) {
      var h = a.getAttribute('href');
      a.setAttribute('href', h + (h.indexOf('?') < 0 ? '?' : '&') + tags);
    });

    /* join bar */
    var dock = $('#dock'), hero = $('#hero-join'), tick = 0;
    var stops = $$('#plans, #last, #foot');
    function upd() {
      tick = 0;
      if (!dock || !hero) return;
      var vh = W.innerHeight;
      var past = hero.getBoundingClientRect().bottom < 0;
      var busy = stops.some(function (el) { var r = el.getBoundingClientRect(); return r.bottom > 0 && r.top < vh; });
      var on = past && !busy;
      dock.classList.toggle('show', on);
      var link = dock.querySelector('a'); if (link) link.tabIndex = on ? 0 : -1;
    }
    function later() { if (!tick) tick = W.requestAnimationFrame(upd); }
    W.addEventListener('scroll', later, { passive: true });
    W.addEventListener('resize', later);
    upd();

    /* the recording. Its real still sits under it and is what the visitor sees first. The video is transparent until it
       is playing and has a frame to show (WebKit can report "no source" for a moment while it picks one, and a refused
       autoplay never plays at all): only then does .on go on the box. Nothing swaps the still away, so if no frame ever
       comes, after 3 s or after 30, the still simply stays. */
    var v = $('#vid'), box = $('#vid-box');
    if (v && box && !calm && v.canPlayType && !(navigator.connection && navigator.connection.saveData)) {
      var on = false, loaded = false, seen = true;
      var reveal = function () { if (!on) { on = true; box.classList.add('on'); } };
      var painted = function () {
        if (on || v.paused || v.readyState < 2 || !v.videoWidth) return;
        if (v.requestVideoFrameCallback) v.requestVideoFrameCallback(reveal);
        if (v.currentTime > 0.05) reveal();   /* frames are already being shown */
      };
      v.addEventListener('playing', painted);
      v.addEventListener('timeupdate', painted);
      painted();
      /* follow(t): state is worked out from the time alone, so a loop, a seek or a pause can never leave the dot behind */
      var home = $('#ph-home'), dot = $('#tap');
      var follow = function (t) {
        if (home) home.classList.toggle('act', t > BAR_UP && t < BAR_DOWN);
        if (!dot) return;
        var pre = false, hit = false;
        if (on) TAPS.forEach(function (k) {
          var d = t - k.at;
          if (d < -k.lead || d >= TAP_RIPPLE) return;
          if (d < 0) pre = true; else hit = true;
          dot.style.left = k.x + '%'; dot.style.top = k.y + '%';
        });
        dot.classList.toggle('pre', pre);
        dot.classList.toggle('hit', hit);
      };
      v.addEventListener('pause', function () { if (dot) dot.classList.remove('pre', 'hit'); });
      if (v.requestVideoFrameCallback) {
        var each = function (n, m) { follow(m.mediaTime); v.requestVideoFrameCallback(each); };
        v.requestVideoFrameCallback(each);
      } else {   /* timeupdate comes 4 times a second, too coarse for a 250 ms fade: read the clock every painted frame */
        var run = 0, poll = function () { follow(v.currentTime); run = v.paused ? 0 : W.requestAnimationFrame(poll); };
        v.addEventListener('playing', function () { if (!run) run = W.requestAnimationFrame(poll); });
      }
      var play = function () {
        if (!loaded || !seen) return;
        var p = v.play();
        if (p && p.catch) p.catch(function () {});
      };
      var kick = function () { play(); W.removeEventListener('touchstart', kick); W.removeEventListener('scroll', kick); };
      W.addEventListener('touchstart', kick, { passive: true });
      W.addEventListener('scroll', kick, { passive: true });
      if ('IntersectionObserver' in W) {
        new IntersectionObserver(function (es) {
          es.forEach(function (e) { seen = e.isIntersecting; if (seen) play(); else v.pause(); });
        }, { threshold: 0.05 }).observe(box);
      }
      var begin = function () { loaded = true; play(); };
      if (D.readyState === 'complete') setTimeout(begin, 0); else W.addEventListener('load', function () { setTimeout(begin, 0); });
    }
  }
  if (D.readyState === 'loading') D.addEventListener('DOMContentLoaded', ready); else ready();
})();
