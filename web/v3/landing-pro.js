/* Prop Grader landing, the 2026-12-01 upgrade pass (landing_v3.pro_enabled): the sports switcher (WAI-ARIA tabs: click, arrow
   keys, Home / End), the "how it works" steps (their scenes play in turn), the tool tiles (each plays once in view), the
   hero tour's second start and the scroll reveals of the new blocks. No fetch, no storage; every block is server-rendered
   in its finished frame, so with scripts off, with reduced motion, or without IntersectionObserver everything is shown at
   once and nothing moves. */
(() => {
  'use strict';
  if (!document.body.classList.contains('pro')) return;
  { const hx = document.getElementById('hx'); if (hx) hx.classList.add('hx-ready'); }      /* the hero script has run or failed: the height held for it is released either way */
  const $$ = (s, r) => [...(r || document).querySelectorAll(s)];
  const RM = matchMedia('(prefers-reduced-motion: reduce)').matches || !('IntersectionObserver' in window);

  /* ---- sports switcher ---- */
  const sp = document.getElementById('sp');
  if (sp) {
    const tabs = $$('[role="tab"]', sp), panels = $$('[role="tabpanel"]', sp);
    const pick = (t, focus) => {
      tabs.forEach(x => { const on = x === t; x.setAttribute('aria-selected', on ? 'true' : 'false'); x.tabIndex = on ? 0 : -1; });
      panels.forEach(p => { const on = p.id === t.getAttribute('aria-controls'); p.hidden = !on; p.classList.toggle('in', on); });
      if (focus) t.focus();
      if (t.scrollIntoView && t.parentElement.scrollWidth > t.parentElement.clientWidth) t.scrollIntoView({block: 'nearest', inline: 'center', behavior: RM ? 'auto' : 'smooth'});
    };
    tabs.forEach((t, i) => {
      t.addEventListener('click', () => pick(t, false));
      t.addEventListener('keydown', e => {
        const k = e.key, n = tabs.length;
        const j = k === 'ArrowRight' ? (i + 1) % n : k === 'ArrowLeft' ? (i + n - 1) % n : k === 'Home' ? 0 : k === 'End' ? n - 1 : -1;
        if (j < 0) return;
        e.preventDefault(); pick(tabs[j], true);
      });
    });
  }

  /* ---- how it works on phones: three dots under the swipe row say there is more to the side and which card is in view ---- */
  const hwRow = document.getElementById('hw');
  if (hwRow) {
    const cards = $$('.hw-s', hwRow), dots = document.createElement('div');
    dots.className = 'hw-dots'; dots.setAttribute('aria-hidden', 'true');
    cards.forEach((_, i) => { const d = document.createElement('i'); if (!i) d.className = 'on'; dots.appendChild(d); });
    hwRow.after(dots);
    let raf = 0;
    hwRow.addEventListener('scroll', () => {
      if (raf) return;
      raf = requestAnimationFrame(() => {
        raf = 0;
        const mid = hwRow.scrollLeft + hwRow.clientWidth / 2;
        let best = 0, gap = Infinity;
        cards.forEach((c, i) => { const x = Math.abs(c.offsetLeft + c.offsetWidth / 2 - mid); if (x < gap) { gap = x; best = i; } });
        [...dots.children].forEach((el, i) => el.classList.toggle('on', i === best));
      });
    }, {passive: true});
  }

  /* ---- the three-device hero (phones and tablets): its loop runs only while it is on screen and the tab is in front ---- */
  const dv3 = document.getElementById('dv3');
  if (dv3 && !RM) {
    let seen = false;
    const sync = () => dv3.classList.toggle('run', seen && !document.hidden);
    new IntersectionObserver(es => { seen = es[0].isIntersecting; sync(); }, {threshold: 0.15}).observe(dv3);
    document.addEventListener('visibilitychange', sync);
  }

  /* ---- reveals ---- */
  const targets = $$('.pro-facts ul, .pro-hd, .hw, .tl-grid, .sp, .why-t, .why-cta');
  targets.forEach(el => el.classList.add('pro-rv'));
  if (RM) { targets.forEach(el => el.classList.add('seen', 'done')); return; }
  const io = new IntersectionObserver(es => es.forEach(e => {
    if (!e.isIntersecting) return;
    e.target.classList.add('seen'); io.unobserve(e.target);
    setTimeout(() => e.target.classList.add('done'), 1200);          /* hover transitions lose the stagger delay afterwards */
  }), {threshold: 0.08, rootMargin: '0px 0px -6% 0px'});
  targets.forEach(el => io.observe(el));

  /* ---- hero demo (wide screens): under the centred head the window starts low, so its tour (which starts at 35% in view)
     builds the slip below the first screen. Play it again from the start, once, when nearly the whole window is on screen:
     the Replay button's own path. A visitor who has touched the demo is left alone. ---- */
  const hx = document.getElementById('hx'), hxRe = hx && hx.querySelector('.hx-replay');
  if (hxRe) {
    let touched = false;
    ['pointerdown', 'keydown'].forEach(ev => hx.addEventListener(ev, e => { if (e.isTrusted) touched = true; }));
    const need = Math.min(0.94, (innerHeight - 90) * 0.92 / (hx.offsetHeight || 1));
    const hio = new IntersectionObserver(es => {
      if (es[es.length - 1].intersectionRatio < need) return;
      hio.disconnect();
      if (!touched && scrollY > 8) hxRe.click();
    }, {threshold: need});
    hio.observe(hx);
  }

  /* ---- did the mouse itself move? A card that scrolls under a resting pointer gets pointer events too (pointerenter in
     every browser, pointermove in some); those must not count as a visitor pointing at it. A move counts when the pointer
     is somewhere new; the first one seen counts unless the page has just scrolled. ---- */
  let px = -1, py = -1, moved = false, lastScroll = 0;
  addEventListener('scroll', () => { lastScroll = performance.now(); }, {passive: true});
  addEventListener('pointermove', e => {
    if (e.pointerType !== 'mouse') return;
    moved = px < 0 ? performance.now() - lastScroll > 400 : e.clientX !== px || e.clientY !== py;
    px = e.clientX; py = e.clientY;
  }, {capture: true, passive: true});
  const SHARES = Array.from({length: 21}, (_, i) => i / 20);       /* observer steps of 5%: a short window still gets its turn */

  /* ---- how it works: one step is "on" at a time and its scene plays. Side by side (wide screens) the steps take turns on a
     timer once most of the block is in view; a mouse moved onto a step, or keyboard focus, holds that step. Stacked in a column
     (761 to 1100 px) each step plays once as it arrives and stays lit; in the phone swipe row the card in view is the one on.
     A scene that has not played yet waits empty (.arm, added last), so its finished frame is never seen first, then blanked
     and replayed; .was marks the steps that may rest in their finished frame. ---- */
  const hw = document.getElementById('hw');
  if (hw) {
    const steps = $$('.hw-s', hw), wide = matchMedia('(min-width: 1101px)'), swipe = matchMedia('(max-width: 760px)'), T = 3800;
    const played = new Set(), inview = new Set();
    let cur = -1, timer = null, vis = false, mouseAt = -1, keyAt = -1;
    hw.style.setProperty('--hw-t', T + 'ms');
    const lit = k => steps[k].classList.contains('on');
    const set = (n, keep) => {                                       /* keep: the other steps stay lit */
      const s = steps[n], fresh = hw.classList.contains('arm') && !s.classList.contains('was');
      cur = n; played.add(n);
      steps.forEach((x, i) => { if (!keep || i === n) x.classList.remove('on'); x.classList.remove('fresh'); });
      void hw.offsetWidth;                                           /* restart the scene's animations */
      s.classList.add('on', 'was'); s.classList.toggle('fresh', fresh);
    };
    /* which scenes rest in their finished frame while they are not on: the ones that have played and, side by side, every
       step but the one that plays first (they are dimmed until their turn). Stacked or swiped, an unplayed scene waits empty. */
    const rest = () => steps.forEach((s, i) => s.classList.toggle('was', played.has(i) || (wide.matches && (i > 0 || cur >= 0))));
    const heldAt = () => mouseAt >= 0 ? mouseAt : keyAt;
    const tick = () => { if (heldAt() < 0 && vis && wide.matches && !document.hidden) set((cur + 1) % steps.length); };
    const run = () => { clearInterval(timer); timer = setInterval(tick, T); };
    const hold = () => { hw.classList.add('held'); const k = heldAt(); if (cur !== k) set(k); };
    const free = () => {
      const k = heldAt();
      if (k >= 0) { if (cur !== k) set(k); return; }                 /* the other hold (mouse or keyboard) is still there */
      hw.classList.remove('held'); if (timer) run();                 /* the bar and the interval start again together */
    };
    const sync = () => {                                             /* start or stop the turns for this layout and position */
      clearInterval(timer); timer = null;
      if (!wide.matches) { mouseAt = keyAt = -1; hw.classList.remove('held'); }
      const on = vis && wide.matches;
      hw.classList.toggle('live', on);
      if (on) { const k = heldAt(); if (k < 0) set(cur < 0 ? 0 : cur); else if (cur !== k) set(k); rest(); run(); }
    };
    const scenes = steps.map(s => s.querySelector('.hw-v'));
    let whole = false, share = 0, tall = false;
    const block = new IntersectionObserver(es => {                   /* in view once the first scene is whole on screen (or the block fills most of a short window); out under 30% of the block */
      const was = vis;
      es.forEach(e => {
        if (e.target === hw) { share = e.intersectionRatio; tall = e.intersectionRect.height >= innerHeight * 0.7; }
        else whole = e.intersectionRatio >= 0.89;
      });
      if (whole || tall) vis = true; else if (share < 0.3) vis = false;
      if (vis !== was) sync();
    }, {threshold: SHARES});
    block.observe(hw); block.observe(scenes[0]);
    /* stacked or swiped: a step plays when its scene comes into view, 60% of its width (past the swipe row's snap point) and
       nearly all of its height, or most of a short window. Steps that arrive together (a tall screen, a jump link) take turns, top first. */
    const near = e => {
      const b = e.boundingClientRect, i = e.intersectionRect;
      return e.isIntersecting && b.width > 0 && b.height > 0 && i.width / b.width >= 0.6 && (i.height / b.height >= 0.89 || i.height >= innerHeight * 0.7);
    };
    const arrive = k => {
      if (wide.matches || !inview.has(k)) return;
      if (swipe.matches) { if (k !== cur || !lit(k)) set(k); } else if (!lit(k)) set(k, true);
    };
    const each = new IntersectionObserver(es => {
      const inn = [];                                                /* the steps that came into view with this callback */
      es.forEach(e => { const k = scenes.indexOf(e.target), n = near(e); if (n && !inview.has(k)) inn.push(k); if (n) inview.add(k); else inview.delete(k); });
      inn.sort((a, b) => a - b).forEach((k, i) => { if (i) setTimeout(arrive, 700 * i, k); else arrive(k); });
    }, {threshold: SHARES});
    let byKey = false;                                               /* engines without :focus-visible: was the last input a key? */
    addEventListener('keydown', () => { byKey = true; }, true); addEventListener('pointerdown', () => { byKey = false; }, true);
    const keyed = s => { try { return s.matches(':focus-visible'); } catch (_) { return byKey; } };
    steps.forEach((s, k) => {
      each.observe(scenes[k]);
      s.addEventListener('pointermove', e => { if (e.pointerType === 'mouse' && moved && wide.matches && mouseAt !== k) { mouseAt = k; hold(); } });
      s.addEventListener('pointerleave', () => { if (mouseAt === k) { mouseAt = -1; free(); } });
      s.addEventListener('focusin', () => { if (wide.matches && keyed(s)) { keyAt = k; hold(); } });
      s.addEventListener('focusout', () => { if (keyAt === k) { keyAt = -1; free(); } });
      s.addEventListener('click', () => {
        const r = s.getBoundingClientRect();                         /* a tap on the card peeking at the side brings it in; arriving lights it */
        if (swipe.matches && Math.min(r.right, innerWidth) - Math.max(r.left, 0) < r.width * 0.6) { hw.scrollTo({left: s.offsetLeft - steps[0].offsetLeft, behavior: 'smooth'}); return; }
        if (cur !== k || !lit(k) || (timer && heldAt() < 0)) set(k, !wide.matches && !swipe.matches); if (timer) run();   /* a tap on the running step plays it again, bar and timer together */
      });
    });
    document.addEventListener('visibilitychange', () => { if (!document.hidden && timer && heldAt() < 0) { set(cur); run(); } });
    /* the layout changed (a window resized, a tablet turned) across 1100 or 760 px: outside the column one step is on at a
       time; the turns start or stop; the steps on screen are looked at again */
    const relay = () => {
      if (wide.matches || swipe.matches) steps.forEach((s, i) => { if (i !== cur) s.classList.remove('on'); });
      sync(); rest();
      inview.clear(); scenes.forEach(v => { each.unobserve(v); each.observe(v); });
    };
    [wide, swipe].forEach(m => { if (m.addEventListener) m.addEventListener('change', relay); else m.addListener(relay); });
    rest(); hw.classList.add('arm');                                 /* armed last, once every observer above exists */
  }

  /* ---- tool tiles: a scene stays empty until it plays, so it is never seen finished first. It plays once when most of the
     scene itself is on screen, never before its tile has faded in with the grid (tiles that arrive together take turns, left
     to right), and again when a mouse is moved onto the tile and stays a moment. ---- */
  const tiles = $$('.tl-grid li'), grid = document.querySelector('.tl-grid'), due = [];
  let shown = 0;                                                     /* when the grid's own fade-in began (0: not yet) */
  const play = t => { t.classList.remove('play'); void t.offsetWidth; t.classList.add('play'); t.dataset.at = String(performance.now()); };
  const scene = t => { const vz = t.querySelector('.vz'); return vz && vz.offsetHeight ? vz : t; };
  const soon = (t, i) => setTimeout(() => {                          /* scrolled past while it waited: it plays when it is next on screen */
    const r = scene(t).getBoundingClientRect();
    if (Math.min(r.bottom, innerHeight) - Math.max(r.top, 0) >= r.height * 0.5) play(t); else tio.observe(scene(t));
  }, Math.max(250, shown + 500 - performance.now()) + 250 * Math.min(i, 3));
  const tio = new IntersectionObserver(es => {
    es.filter(e => e.isIntersecting && e.intersectionRatio >= 0.59)
      .sort((a, b) => Math.round(a.boundingClientRect.top - b.boundingClientRect.top) || a.boundingClientRect.left - b.boundingClientRect.left)
      .forEach((e, i) => { const t = e.target.closest('li'); tio.unobserve(e.target); if (shown) soon(t, i); else due.push(t); });
  }, {threshold: 0.6});
  tiles.forEach(t => { const vz = t.querySelector('.vz'); tio.observe(vz && vz.offsetHeight ? vz : t); });
  if (grid) {
    const fade = () => { if (!shown && grid.classList.contains('seen')) { shown = performance.now(); due.splice(0).forEach(soon); } };
    new MutationObserver(fade).observe(grid, {attributes: true, attributeFilter: ['class']});
    fade();
  }
  if (grid) grid.classList.add('arm');                               /* armed last, like the steps */
  if (matchMedia('(hover: hover) and (pointer: fine)').matches) {
    tiles.forEach(t => {
      let wait = 0, inside = false;
      t.addEventListener('pointermove', e => {
        if (inside || !moved || e.pointerType !== 'mouse') return;
        inside = true;
        wait = setTimeout(() => { if (t.classList.contains('play') && performance.now() - Number(t.dataset.at || 0) >= 2600) play(t); }, 160);
      });
      t.addEventListener('pointerleave', () => { inside = false; clearTimeout(wait); });
    });
  }
})();
