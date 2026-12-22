/* The landing's third pass (landing_multi3.py). The server sends every section in its finished state, so without script, or with reduced
   motion, nothing is missing. This adds the tabs, the Auto-build picker, the phone tour and the one-time motion, all only on screen. */
(function () {
  'use strict';
  var D = document, W = window, R = D.documentElement, IO = 'IntersectionObserver' in W;
  var MOTION = R.classList.contains('motion') && IO;
  function $(s, r) { return (r || D).querySelector(s); }
  function $$(s, r) { return Array.prototype.slice.call((r || D).querySelectorAll(s)); }
  function safe(f) { try { f(); } catch (e) { if (W.console) console.warn('landing', e); } }
  function watch(els, opts, fn) {
    var o = new IntersectionObserver(function (es) { es.forEach(function (e) { fn(e, o); }); }, opts);
    els.forEach(function (el) { if (el) o.observe(el); });
    return o;
  }

  /* a failed sign-in code: fixed words only, never text from the URL */
  safe(function () {
    var code = new URLSearchParams(location.search).get('signin_error');
    if (!code) return;
    var msg = { expired: 'Sign-in expired. Please try again.', whop: 'Whop sign-in did not complete. Please try again.',
      no_account: 'Whop did not return your account. Please try again.' };
    var el = D.getElementById('signin-error');
    el.textContent = Object.prototype.hasOwnProperty.call(msg, code) ? msg[code] : 'Sign-in did not complete. Please try again.';
    el.hidden = false;
  });

  /* the win-back link (/save50): the Monthly buttons carry the owner's code to Whop's checkout. A fixed code, never text from the URL */
  safe(function () {
    if (location.pathname.replace(/\/+$/, '') !== '/save50') return;
    var ref = $('a.btn-nav[href*="whop.com/checkout/"]');
    if (!ref) return;
    var base = ref.getAttribute('href');
    $$('a[href]').forEach(function (a) {
      if (a.getAttribute('href') === base) a.setAttribute('href', base + (base.indexOf('?') < 0 ? '?' : '&') + 'promoCode=SAVE50');
    });
  });

  /* tab lists: board, player cards, sports */
  function replay(el) { if (!MOTION || !el) return; el.classList.remove('go'); void el.offsetWidth; el.classList.add('go'); }
  $$('[role=tablist]').forEach(function (list) {
    safe(function () {
      var tabs = $$('[role=tab]', list);
      function pick(t, focus) {
        tabs.forEach(function (x) {
          var on = x === t;
          x.setAttribute('aria-selected', on ? 'true' : 'false');
          if (on) x.removeAttribute('tabindex'); else x.setAttribute('tabindex', '-1');
          D.getElementById(x.getAttribute('aria-controls')).hidden = !on;
        });
        if (focus) t.focus({ preventScroll: true });
        if (list.scrollWidth > list.clientWidth) list.scrollTo({ left: t.offsetLeft - list.offsetLeft - (list.clientWidth - t.offsetWidth) / 2, behavior: MOTION ? 'smooth' : 'auto' });
        replay(D.getElementById(t.getAttribute('aria-controls')));
      }
      tabs.forEach(function (t, i) {
        t.addEventListener('click', function () { pick(t); });
        t.addEventListener('keydown', function (e) {
          var k = { ArrowRight: i + 1, ArrowDown: i + 1, ArrowLeft: i - 1, ArrowUp: i - 1, Home: 0, End: tabs.length - 1 }[e.key];
          if (k === undefined) return;
          e.preventDefault();
          pick(tabs[(k + tabs.length) % tabs.length], true);
        });
      });
    });
  });

  /* board: the rest of the rows on a phone */
  $$('.bd-more').forEach(function (b) {
    b.addEventListener('click', function () {
      var p = b.closest('.bd-p'), all = p.classList.toggle('all');
      b.setAttribute('aria-expanded', all ? 'true' : 'false');
      b.textContent = b.getAttribute(all ? 'data-less' : 'data-more');
      if (!all) b.scrollIntoView({ block: 'center' });
    });
  });

  /* player card: games counted, opponents */
  $$('.cd').forEach(function (c) {
    safe(function () {
      /* The exact saved example portraits. A changed example keeps its initials. */
      var portrait = {
        'nba|PHI|LeBron James': 'sample-nba-james-2b344f870c.webp',
        'nfl|LAC|Ladd McConkey': 'sample-nfl-mcconkey-f39f4eaf2d.webp',
        'cs2|BBL|salazar': 'sample-cs2-salazar-e09f982325.webp'
      }[[c.dataset.sp, $('.cd-od b', c).textContent, $('.cd-top b', c).textContent].join('|')];
      if (portrait) {
        var face = D.createElement('img');
        face.alt = '';
        face.onload = function () { $('.av', c).replaceChildren(face); };
        face.src = '/iphone/' + portrait;
      }
      var summary = $('.cd-say', c);
      if (summary) summary.setAttribute('aria-live', 'polite');
      var choices = $$('.line-compare button', c);
      function lineChart() {
        if (!choices.length) return;
        var n = Number($('.cd-bars', c).dataset.w);
        var line = Number($('.line-compare button[aria-pressed=true]', c).dataset.line);
        var over = $('.cd-rh p', c).textContent.trim().indexOf('Over') === 0;
        var bars = $$('.cd-bars li', c), hits = 0, mx = 0;
        bars.forEach(function (bar, i) {
          var result = Number($('b', bar).textContent);
          mx = Math.max(mx, result);
          bar.className = result === line ? 'pu' : (result > line) === over ? 'on' : 'off';
          if (i >= bars.length - n) {
            if (bar.className === 'on') hits++;
          }
        });
        $('.chart-line', c).textContent = line;
        $('.cd-bars', c).style.setProperty('--ly', Math.min(1, line / (mx || 1)));
        $('.cd-lg span', c).textContent = 'dashed line = ' + line;
        summary.textContent = hits + ' of ' + Math.min(n, bars.length);
        var note = $('.push-note', c);
        if (!note) {
          note = D.createElement('p');
          note.className = 'push-note';
          note.setAttribute('aria-live', 'polite');
          $('.cd-b', c).appendChild(note);
        }
        var low = Number(choices[0].dataset.line), high = Number(choices[1].dataset.line);
        var count = bars.slice(-n).filter(function (bar) { return Number($('b', bar).textContent) === low; }).length;
        note.textContent = count ? count + (count === 1 ? ' game landed' : ' games landed') + ' on ' + low + '. ' +
          (line === low ? 'A push at ' + low + '.' : 'Below the ' + high + ' line.') : 'No games landed on ' + low + ' in this stretch.';
      }
      choices.forEach(function (choice) {
        choice.addEventListener('click', function () {
          choices.forEach(function (b) { b.setAttribute('aria-pressed', b === choice ? 'true' : 'false'); });
          lineChart();
        });
      });
      lineChart();
      $$('.cd-ws button', c).forEach(function (b) {
        b.addEventListener('click', function () {
          $$('.cd-ws button', c).forEach(function (x) { x.setAttribute('aria-pressed', x === b ? 'true' : 'false'); });
          $('.cd-bars', c).setAttribute('data-w', b.getAttribute('data-w'));
          if (choices.length) lineChart(); else summary.textContent = b.getAttribute('data-say');
          replay(c);
        });
      });
      $$('.vs-c button', c).forEach(function (b) {
        b.addEventListener('click', function () {
          $$('.vs-c button', c).forEach(function (x) {
            var on = x === b;
            x.setAttribute('aria-pressed', on ? 'true' : 'false');
            D.getElementById(x.getAttribute('aria-controls')).hidden = !on;
          });
        });
      });
    });
  });
  if (MOTION) watch($$('.cd, .gap'), { threshold: 0.35 }, function (e, o) { if (e.isIntersecting) { o.unobserve(e.target); e.target.classList.add('go'); } });

  /* Auto-build: pick a build, its saved slip assembles. The finished slip is what a still page shows. */
  safe(function () {
    var sec = D.getElementById('auto-build'), tiles = $$('.ab-b'), timers = [], raf = 0, played = false;
    if (!sec || !tiles.length) return;
    function later(ms, f) { timers.push(setTimeout(f, ms)); }
    function nf(n) { return n.toLocaleString('en-US'); }
    function clean() {                                        /* every panel back to its finished state */
      timers.forEach(clearTimeout); timers = []; cancelAnimationFrame(raf);
      $$('.ab-p', sec).forEach(function (p) {
        p.classList.remove('run');
        $$('.on', p).forEach(function (x) { x.classList.remove('on'); });
        $$('[data-n]', p).forEach(function (b) { b.textContent = nf(Number(b.getAttribute('data-n'))); });
      });
    }
    function play(p) {
      clean();
      var legs = $$('.leg', p), arcs = $$('.arc', p), why = $('.ab-why', p), ns = $$('[data-n]', p);
      if (!MOTION || !legs.length) return;
      p.classList.add('run'); played = true;
      var to = ns.map(function (b) { return Number(b.getAttribute('data-n')); }), t0 = null;
      raf = requestAnimationFrame(function step(t) {          /* the funnel counts in turn: lines, graded, picks */
        if (t0 === null) t0 = t;
        var busy = false;
        ns.slice(0, 2).forEach(function (b, i) {
          var k = Math.min(1, Math.max(0, (t - t0 - i * 260) / 480));
          b.textContent = nf(Math.round(to[i] * (1 - Math.pow(1 - k, 3))));
          if (k < 1) busy = true;
        });
        if (busy) raf = requestAnimationFrame(step);
      });
      ns[2].textContent = '0';
      legs.forEach(function (l, i) { later(560 + i * 360, function () { l.classList.add('on'); ns[2].textContent = String(i + 1); }); });
      var end = 560 + legs.length * 360 + 160, fin = end + arcs.length * 170;
      arcs.forEach(function (a, i) { later(end + i * 170, function () { a.classList.add('on'); }); });
      if (why) later(fin, function () { why.classList.add('on'); });
      later(fin + 700, clean);
    }
    function pick(b) {
      tiles.forEach(function (x) {
        x.setAttribute('aria-pressed', x === b ? 'true' : 'false');
        D.getElementById(x.getAttribute('aria-controls')).hidden = x !== b;
      });
      sec.style.setProperty('--h', b.style.getPropertyValue('--h'));
      var p = D.getElementById(b.getAttribute('aria-controls')), r = p.getBoundingClientRect();
      play(p);
      if (r.top > W.innerHeight * 0.62) W.scrollBy({ top: r.top - W.innerHeight * 0.4, behavior: MOTION ? 'smooth' : 'auto' });
    }
    tiles.forEach(function (b) { b.addEventListener('click', function () { pick(b); }); });
    $$('.ab-why li', sec).forEach(function (li) {             /* the reason under the pointer lights its two picks */
      var p = li.closest('.ab-p');
      function lit(on) {
        [li.getAttribute('data-a'), li.getAttribute('data-b')].forEach(function (i) { $$('.leg', p)[+i].classList.toggle('hot', on); });
        $('.arc[data-k="' + li.getAttribute('data-k') + '"]', p).classList.toggle('hot', on);
      }
      li.addEventListener('pointerenter', function () { lit(true); });
      li.addEventListener('pointerleave', function () { lit(false); });
    });
    if (MOTION) {
      var first = D.getElementById(tiles[0].getAttribute('aria-controls'));
      watch([first], { threshold: 0.4 }, function (e, o) {
        if (!e.isIntersecting) return;
        o.disconnect();
        if (!played && !D.hidden) play(first);
      });
    }
    D.addEventListener('visibilitychange', function () { if (D.hidden) clean(); });
  });

  /* the phone's tour: one screen at a time, switched whole (never two at once), then scrolled */
  safe(function () {
    var tour = D.getElementById('tour'), btns = $$('.tr-c [data-s]'), stop = $('.tr-p');
    if (!tour) return;
    var slides = $$('.tr-s', tour), nav = $$('.tr-nav', tour), cur = 0, tm = 0, an = null, seen = false, paused = false;
    function load(im) { if (im && im.getAttribute('data-src')) { im.src = im.getAttribute('data-src'); im.removeAttribute('data-src'); } }
    function rest() { setTimeout(function () { $$('img[data-src]', tour).forEach(load); }, 600); }
    if (D.readyState === 'complete') rest(); else W.addEventListener('load', rest);
    function still() { clearTimeout(tm); if (an) { an.cancel(); an = null; } }
    function show(i) {
      still(); cur = i;
      load($('img', slides[i])); if (i === 3) load(nav[1]);
      slides.forEach(function (s, k) { s.classList.toggle('on', k === i); s.classList.toggle('in', k === i); });
      nav[0].hidden = i === 3; nav[1].hidden = i !== 3;
      btns.forEach(function (b, k) { b.setAttribute('aria-pressed', k === i ? 'true' : 'false'); });
    }
    function run() {
      still();
      if (!MOTION || paused || !seen || D.hidden) return;
      tm = setTimeout(function () {
        var im = $('img', slides[cur]), h = slides[cur].clientHeight, far = Math.min(im.offsetHeight - h, h * 0.95);
        if (far > 8 && im.animate) an = im.animate([{ transform: 'none' }, { transform: 'translateY(' + -far + 'px)' }], { duration: 2600, easing: 'cubic-bezier(.65,0,.25,1)', fill: 'forwards' });
        tm = setTimeout(function () { show((cur + 1) % slides.length); run(); }, far > 8 ? 4000 : 1800);
      }, 1500);
    }
    function pause(on) {
      paused = on;
      stop.classList.toggle('off', on);
      stop.setAttribute('aria-label', on ? 'Play the tour' : 'Pause the tour');
      run();
    }
    btns.forEach(function (b, i) { b.addEventListener('click', function () { show(i); pause(true); }); });
    stop.addEventListener('click', function () { pause(!paused); });
    if (MOTION) watch([tour], { threshold: 0.3 }, function (e) { seen = e.isIntersecting; run(); });
    D.addEventListener('visibilitychange', run);
  });

  /* reviews: buttons and arrow keys move one card */
  safe(function () {
    var w = $('.review-window');
    if (!w) return;
    function go(d) { w.scrollBy({ left: d * ($('.review-track>li', w).offsetWidth + 14), behavior: MOTION ? 'smooth' : 'auto' }); }
    $('#review-prev').addEventListener('click', function () { go(-1); });
    $('#review-next').addEventListener('click', function () { go(1); });
    w.addEventListener('keydown', function (e) {
      if (e.target !== w || (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight')) return;
      e.preventDefault();
      go(e.key === 'ArrowRight' ? 1 : -1);
    });
  });

  /* FAQ: one open at a time (none to start with on a phone); closed answers stay findable with the browser's search */
  safe(function () {
    var items = $$('#acc .ai');
    function set(it, open) {
      $('button', it).setAttribute('aria-expanded', open ? 'true' : 'false');
      it.classList.toggle('open', open);
      if (open) $('.ap', it).removeAttribute('hidden'); else $('.ap', it).setAttribute('hidden', 'until-found');
    }
    items.forEach(function (it) {
      var b = $('button', it);
      if (b.getAttribute('aria-expanded') !== 'true' || W.innerWidth < 768) set(it, false);
      b.addEventListener('click', function () {
        var open = b.getAttribute('aria-expanded') !== 'true';
        items.forEach(function (o) { set(o, o === it && open); });
      });
      $('.ap', it).addEventListener('beforematch', function () { items.forEach(function (o) { set(o, o === it); }); });
    });
  });

  /* phone join bar: after the hero button has gone, never over the plans, the last call or a focused control */
  safe(function () {
    var dock = D.getElementById('dock'), hero = D.getElementById('hero-cta');
    if (!dock || !hero || !IO) return;
    var past = false, over = {}, low = false;
    function set() {
      var show = past && !low && !Object.keys(over).some(function (k) { return over[k]; });
      dock.classList.toggle('show', show);
      D.body.classList.toggle('dock-on', show);
    }
    watch([hero], { threshold: 0 }, function (e) { past = !e.isIntersecting && e.boundingClientRect.top < 0; set(); });
    watch([$('#plans'), $('#plan'), $('#final'), $('#foot')], { threshold: 0 }, function (e) { over[e.target.id] = e.isIntersecting; set(); });
    function focusCheck() {
      var a = D.activeElement;
      low = !!(a && a !== D.body && !dock.contains(a) && a.getBoundingClientRect().bottom > W.innerHeight - 96);
      set();
    }
    D.addEventListener('focusin', focusCheck);
    D.addEventListener('focusout', function () { setTimeout(focusCheck, 0); });
    W.addEventListener('scroll', function () { if (low) focusCheck(); }, { passive: true });
  });
})();
