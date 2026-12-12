/* Prop Grader multi-sport landing (SCOUT_LANDING_MULTI). Inlined by landing_multi.py. Its own scripts: the sport tabs of the
   saved-example board, the three-device group (one entrance, loops only while on screen, a small pointer parallax) and the
   three demos (the card's last 5 / 10 / 20 recount, the moved line, the slip). Every number is in the page already
   (server-rendered from web/v3/landing-multi.json): nothing is fetched, nothing is stored. With script off, with reduced motion
   or without IntersectionObserver every block is its finished frame. */
(() => {
  'use strict';
  const D = document, $ = (s, r) => (r || D).querySelector(s), $$ = (s, r) => [...(r || D).querySelectorAll(s)];
  const IO = 'IntersectionObserver' in window;
  const RM = matchMedia('(prefers-reduced-motion: reduce)').matches || !IO;

  /* ---- the saved-example board: sport tabs ---- */
  const root = D.getElementById('board');
  if (root) {
    const tabs = $$('[role="tab"]', root), panels = $$('[role="tabpanel"]', root);
    const show = (i, focus) => {
      tabs.forEach((t, j) => {
        t.setAttribute('aria-selected', j === i ? 'true' : 'false');
        t.tabIndex = j === i ? 0 : -1;
        panels[j].hidden = j !== i;
      });
      if (focus) tabs[i].focus();
    };
    tabs.forEach((t, i) => {
      t.addEventListener('click', () => show(i, false));
      t.addEventListener('keydown', e => {
        const d = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0;
        if (!d) return;
        e.preventDefault();
        show((i + d + tabs.length) % tabs.length, true);
      });
    });
  }

  // Use cached, finished examples only. No member endpoints or checkouts in the practice slip.
  const requested = (new URLSearchParams(location.search).get('sport') || '').toLowerCase();
  const initial = $$('.mb-tabs button').find(b => b.dataset.sp === requested);
  if (initial) initial.click();
  const study = $('#study'), samples = $$('[data-study]');
  if (study && study.showModal && samples.length) {
    const body = $('.study-body', study);
    const el = (tag, value, cls) => {
      const e = D.createElement(tag);
      if (cls) e.className = cls;
      if (value != null) e.textContent = value;
      return e;
    };
    const btn = (label,act,cls) => {
      const b = el('button', label, cls);
      b.type = 'button';
      b.onclick = act;
      return b;
    };
    const rows = samples.map(e=>JSON.parse(e.dataset.study));
    const describe = r => r.side+' '+r.line+' '+r.stat;
    $('.study-top button').onclick = () => study.close();
    study.addEventListener('click', e => { if(e.target === study) study.close(); });
    const openStudy = (r,sport) => {
      study.dataset.sp = sport;
      const title = $('#study-title');
      title.textContent = 'Player card';
      const heading = el('div',null,'study-name');
      const name = el('b',r.name);
      name.append(el('small',[r.role,r.match,r.per].filter(Boolean).join(' / ')));
      heading.append(name,el('strong',r.grade,'mg big '+r.grade[0].toLowerCase()));
      const bands = el('div',null,'study-bands');
      const results = el('p'), meter = el('div',null,'study-meter');
      const select = i => {
        const [k,n] = r.hist[i];
        results.textContent = r.side+' '+r.line+' in '+k+' of the last '+n+(sport==='cs2'?' series':' games');
        meter.style.setProperty('--pct',100*k/n+'%');
        $$('button',bands).forEach(b=>b.setAttribute('aria-pressed',String(+b.dataset.idx===i)));
      };
      r.hist.forEach((h,i)=>{
        if(!h) return;
        const b=btn(['L5','L10','L20'][i],()=>select(i));
        b.dataset.idx=i;
        bands.append(b);
      });
      results.setAttribute('aria-live','polite');
      if (r.hist[1]) select(1);
      const gap = +(r.proj-r.line).toFixed(2);
      const reason = gap ? Math.abs(gap)+(gap>0?' above':' below')+' the line' : 'at the line';
      const offers = el('div',null,'study-apps');
      for(const [label,line] of r.lines) {
        const item=el('span',label+' ');
        item.append(el('b',line));
        offers.append(item);
      }
      const date = el('small','Saved '+r.date+' / Example only');
      const showCard = () => {
        title.textContent='Player card';
        body.replaceChildren(heading,el('h3',describe(r)),el('p',r.book+' / '+r.p+'% model estimate'),
          el('p','Projection '+r.proj+', '+reason+'.'),bands,results,meter,
          el('small','Past results at this line. The model estimate is separate.'),offers,
          btn('Add to practice slip',()=>showSlip(0),'study-next'),date);
      };
      // Second leg must be from the same saved day and app, a different event, and a
      // real letter on that exact line. Never transfer an estimate across apps.
      const others = [];
      for(const x of rows) {
        if(x.date!==r.date || x.match===r.match || x.name===r.name)continue;
        const line = x.lines.find(l=>l[0]===r.book && ['over','under'].includes(l[2]) && l[3]>0 && l[4] && l[4]!=='Lean');
        if(line) others.push({name:x.name,line:line[1],side:line[2]==='over'?'Over':'Under',p:line[3],grade:line[4],stat:x.stat});
      }
      const showSlip = index => {
        title.textContent='Slip Studio';
        const legs = others.length ? [r,others[index]] : [r];
        body.replaceChildren(el('h3',r.book+' practice slip'),el('p',legs.length===2?'Your pick and a second pick from another matchup.':'Your first pick is in the draft.'));
        legs.forEach((x,i)=>{
          const leg = el('div',null,'study-leg');
          const player=el('b',x.name);
          player.append(el('small',describe(x)));
          leg.append(player,el('b',x.p+'%'),el('strong',x.grade,'mg'));
          leg.style.setProperty('--delay',i*160+'ms');
          body.append(leg);
        });
        body.append(el('small','Saved model estimates. This demo places and saves nothing.'));
        if(others.length>1) body.append(btn('Swap second pick',()=>showSlip((index+1)%others.length),'study-next'));
        body.append(btn('Back to player',()=>{showCard();$('.study-next',body).focus();},'study-return'),date);
        const plans = el('a','See membership plans','study-plans');
        plans.href='#pricing';
        plans.onclick=()=>study.close();
        body.insertBefore(plans,date);
        $('button',body).focus();
      };
      showCard();
      study.showModal();
    };
    samples.forEach((e,i)=>{
      const b = $('.mb-who b',e), r=rows[i], sport=e.closest('[data-sp]').dataset.sp;
      const link=btn(r.name,()=>openStudy(r,sport),'study-link');
      link.setAttribute('aria-haspopup','dialog');
      b.replaceChildren(link);
      e.onclick=ev=>{if(!link.contains(ev.target))link.click();};
    });
    $('.study-note').hidden=false;
  }

  /* ---- the player card: the three windows are buttons; the open one sets the sentence above them ---- */
  const say = D.getElementById('mc-say'), wins = $$('.mc-t');
  const open = (b, grow) => {
    wins.forEach(x => { const on = x === b; x.classList.toggle('on', on); x.setAttribute('aria-pressed', on ? 'true' : 'false'); });
    const k = b.dataset.k, n = b.dataset.n, w = b.dataset.w;
    if (say) say.textContent = k + ' of the ' + (w === 'last ' + n ? w : 'last ' + n);
    const bar = $('u', b);
    if (grow && bar && !RM) {                                          /* the bar of the opened window fills again */
      const to = bar.style.transform;
      bar.style.transition = 'none'; bar.style.transform = 'scaleX(0)';
      void bar.offsetWidth;
      bar.style.transition = ''; bar.style.transform = to;
    }
  };
  let touched = false;
  wins.forEach(b => b.addEventListener('click', () => { touched = true; if (say) say.setAttribute('aria-live', 'polite'); open(b, true); }));   /* announced only when the visitor opens a window, never by the timer */

  if (RM) return;

  /* ---- numbers count up to the value the server printed ---- */
  const count = (el, from, to, ms, dp) => {
    const t0 = performance.now(), text = el.dataset.final || (el.dataset.final = el.textContent);
    const step = now => {
      const k = Math.min(1, (now - t0) / ms), e = 1 - Math.pow(1 - k, 3);
      el.textContent = k < 1 ? (from + (to - from) * e).toFixed(dp) : text;
      if (k < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  };

  /* ---- the phone: a tour of the member app, looped. Real screens cut into strips (web/landing/multi-tour-*.webp): the NBA
     board scrolls, a tap opens the NFL board, then CS2, then back to NBA; a tap on a player opens the card, which scrolls and
     opens its own tabs; Back returns to the board. Every frame is a function of one clock that only runs while the phone is
     on screen and the tab is visible, and that waits before the first switch until the later strips have loaded. Sizes are
     the app's own, in CSS px of a 390 x 810 phone (the window between the two bars is 694 high). ---- */
  const mkTour = root => {
    const vp = $('.mtr-vp', root), first = vp && $('img', vp);
    if (!first) return null;
    const T = 28, VH = 694, VW = 390, HEAD = 770.5, TB = 49, later = [];
    const pic = (k, w, h, into) => { const i = new Image(w, h); i.decoding = 'async'; i.alt = ''; i.style.opacity = '0'; i.src = '/landing/multi-tour-' + k + '.webp'; (into || vp).appendChild(i); later.push(i); return i; };
    const nba = [first, 1340], nfl = [pic('nfl', 780, 2360), 1180], cs2 = [pic('cs2', 780, 2240), 1120];
    const card = D.createElement('div'); card.className = 'mtr-c'; vp.appendChild(card);
    const head = pic('card', 780, 1541, card);
    const panes = [['results', 1005], ['minutes', 1499.5], ['lines', 1449.5], ['stats', 1899.5]].map(([k, h]) => [pic('card-' + k, 780, h * 2, card), h]);
    const bar = D.createElement('div'); bar.className = 'mtr-tb'; card.appendChild(bar);
    const bars = pic('tabs', 780, 392, bar);
    const tap = D.createElement('i'); tap.className = 'mtr-tap'; vp.appendChild(tap);
    /* [second, scroll offset] */
    const S_NBA = [[0.7, 0], [2.7, 560], [2.8, 560], [3.45, 0], [10.45, 0], [11.35, 330], [12.6, 330], [12.6, 0]];
    const S_NFL = [[4.3, 0], [5.95, 480], [6.05, 480], [6.65, 0]];
    const S_CS2 = [[7.5, 0], [9.0, 420], [9.1, 420], [9.65, 0]];
    const S_CARD = [[13.0, 0], [14.3, HEAD], [14.7, HEAD], [15.9, 1130], [16.4, 1130], [16.4, HEAD], [16.7, HEAD], [18.4, 1560], [18.9, 1560], [18.9, HEAD], [19.2, HEAD], [21.0, 1520],
      [21.5, 1520], [21.5, HEAD], [21.8, HEAD], [25.0, 2020], [25.15, 2020], [26.15, 0]];
    /* [second, x, y] inside the window: the NFL, CS2 and NBA tabs, the player's row, the card's own tabs, Back */
    const TAPS = [[3.75, 316, 95], [6.95, 108, 95], [9.95, 245, 95], [11.75, 96, 358], [16.2, 128, 25], [18.7, 291, 25], [21.3, 354, 25], [26.5, 49, 34]];
    const ez = x => x < 0.5 ? 4 * x * x * x : 1 - Math.pow(2 - 2 * x, 3) / 2;
    const at = (kf, t) => {
      for (let i = 0; i < kf.length; i++) {
        if (t < kf[i][0]) return i ? kf[i - 1][1] + (kf[i][1] - kf[i - 1][1]) * ez((t - kf[i - 1][0]) / (kf[i][0] - kf[i - 1][0])) : kf[0][1];
      }
      return kf[kf.length - 1][1];
    };
    const up = (t, a, d) => Math.min(1, Math.max(0, (t - a) / d));
    const move = (el, y, h) => { el.style.transform = 'translate3d(0,' + (y / h * 100).toFixed(3) + '%,0)'; };
    const render = t => {
      describe(t);
      move(nba[0], -at(S_NBA, t), nba[1]);
      move(nfl[0], -at(S_NFL, t), nfl[1]);
      move(cs2[0], -at(S_CS2, t), cs2[1]);
      nfl[0].style.opacity = up(t, 3.95, 0.16) * (t < 7.4 ? 1 : 0);
      cs2[0].style.opacity = up(t, 7.15, 0.16) * (1 - up(t, 10.15, 0.16));
      const o = up(t, 11.95, 0.24) * (1 - up(t, 26.7, 0.24)), s = at(S_CARD, t);
      const p = t < 16.4 ? 0 : t < 18.9 ? 1 : t < 21.5 ? 2 : t < 27 ? 3 : 0;
      card.style.opacity = ez(o); card.style.visibility = o ? 'visible' : 'hidden';
      card.style.transform = 'translate3d(0,' + ((1 - ez(o)) * 6).toFixed(3) + '%,0)';
      move(head, -s, HEAD); head.style.opacity = '1';
      move(bar, Math.max(HEAD - s, 0), TB);
      bars.style.opacity = '1'; bars.style.transform = 'translate3d(0,' + (-25 * p) + '%,0)';
      panes.forEach(([el, h], i) => { el.style.opacity = i === p ? '1' : '0'; if (i === p) move(el, HEAD + TB - s, h); });
      let a = 0, k = 1;
      for (const [tp, x, y] of TAPS) {
        if (t > tp - 0.5 && t < tp + 0.45) {
          a = t < tp ? up(t, tp - 0.5, 0.2) : 1 - up(t, tp, 0.45);
          k = t < tp ? 1.3 - 0.45 * up(t, tp - 0.3, 0.3) : 0.85 + 0.9 * up(t, tp, 0.45);
          tap.style.left = (x / VW * 100).toFixed(2) + '%'; tap.style.top = (y / VH * 100).toFixed(2) + '%';
        }
      }
      tap.style.opacity = a.toFixed(3); tap.style.transform = 'scale(' + k.toFixed(3) + ')';
    };
    let t = 0, last = 0, on = false, ready = false, raf = 0;
    const controls = $('.walk'), toggle = $('#walk-play');
    const chapters = $$('button:not(#walk-play)',controls);
    const captions = [
      'Compare grades across apps on a single board.',
      'Open a player to see the projection and recent results.',
      'Compare the line across apps before choosing a side.',
      'Look closer at the player stats behind the projection.'
    ];
    let chapter = -1, paused = false;
    const describe = t => {
      if (!ready) return;
      const next = t < 12 || t >= 26.8 ? 0 : t < 18.9 ? 1 : t < 21.5 ? 2 : 3;
      if (chapter === next) return;
      chapter=next;
      chapters.forEach((b,i)=>b.setAttribute('aria-pressed',String(i===next)));
      $('p',controls).textContent=captions[next];
    };
    const update = () => {
      toggle.textContent = paused ? 'Play' : 'Pause';
      root.closest('.mdv').classList.toggle('walk-paused',paused);
      if (on && !paused && !raf) { last=performance.now();raf=requestAnimationFrame(frame); }
    };
    const start = requested==='nfl' ? 4.2 : requested==='cs2' ? 7.45 : 0;
    chapters.forEach((b,i)=>b.onclick=()=>{
      paused=true;
      t=[start || 1.65,12.75,19.5,22.2][i];
      render(t);
      update();
    });
    toggle.onclick=()=>{paused=!paused;update();};
    const loaded = () => {
      ready=true;
      if(typeof start==='number' && start)t=start;
      controls.hidden=false;
      render(t);
    };
    Promise.all(later.map(i => new Promise((ok, no) => { if (i.complete && i.naturalWidth) ok(); else { i.onload = ok; i.onerror = no; } })
      .then(() => i.decode ? i.decode().catch(() => 0) : 0))).then(loaded, () => 0);
    const frame = now => {
      raf = 0;
      if (!on || paused) return;
      t += Math.min(0.1, Math.max(0, (now - last) / 1000)); last = now;
      if (!ready && t > 3.5) t = 3.5;                                   /* the board waits at its top for the other screens */
      if (t >= T) t -= T;
      render(t);
      raf = requestAnimationFrame(frame);
    };
    render(0);
    return v => { on = v; update(); };
  };

  /* ---- the three devices ---- */
  const mdv = D.getElementById('mdv');
  if (mdv) {
    let seen = false;
    const mtr = D.getElementById('mtr'), tour = mtr ? mkTour(mtr) : null;
    mdv.classList.add('arm');
    const sync = () => { const on = seen && !D.hidden; mdv.classList.toggle('run', on); if (tour) tour(on); };
    new IntersectionObserver(es => {
      seen = es[0].isIntersecting;
      if (seen) mdv.classList.add('in');
      sync();
    }, {threshold: 0.01, rootMargin: "0px 0px 200px 0px"}).observe(mdv);
    D.addEventListener('visibilitychange', sync);
    if (matchMedia('(hover: hover) and (pointer: fine)').matches) {    /* parallax: the near devices move a little more */
      const layers = [['.mdv-lap', 6], ['.mdv-tab', 12], ['.mdv-ph', 16]].map(([s, k]) => [$(s, mdv), k]).filter(x => x[0]);
      const hero = mdv.closest('section') || mdv;
      let raf = 0, mx = 0, my = 0;
      const paint = () => { raf = 0; layers.forEach(([el, k]) => { el.style.setProperty('--px', (mx * k).toFixed(1) + 'px'); el.style.setProperty('--py', (my * k * 0.6).toFixed(1) + 'px'); }); };
      hero.addEventListener('pointermove', e => {
        const r = hero.getBoundingClientRect();
        mx = (e.clientX - r.left) / r.width - 0.5; my = (e.clientY - r.top) / r.height - 0.5;
        if (!raf) raf = requestAnimationFrame(paint);
      }, {passive: true});
      hero.addEventListener('pointerleave', () => { mx = my = 0; if (!raf) raf = requestAnimationFrame(paint); });
    }
  }

  /* ---- the demos: each plays when it scrolls into view and again the next time it comes back ---- */
  let cycle = 0;
  const play = el => {
    el.classList.remove('arm'); el.classList.add('play');
    const kind = el.dataset.demo;
    if (kind === 'card') {
      const p = $('[data-count]', el);
      if (p) count(p, 50, parseFloat(p.dataset.count), 1100, 1);
      wins.forEach((b, i) => setTimeout(() => { const n = $('em', b); if (n) count(n, 0, +b.dataset.k, 600, 0); }, 250 + i * 160));
      clearInterval(cycle);
      if (!touched && wins.length > 1) {                               /* then the windows take turns: the recount */
        let i = wins.findIndex(b => b.classList.contains('on'));
        cycle = setInterval(() => { if (touched || D.hidden) return; i = (i + 1) % wins.length; open(wins[i], true); }, 2600);
      }
    } else if (kind === 'lines') {
      $$('li[data-from]', el).forEach(li => { const b = $('b', li); if (b) setTimeout(() => count(b, parseFloat(li.dataset.from), parseFloat(b.dataset.final || b.textContent), 900, 1), 700); });
    } else if (kind === 'slip') {
      const n = D.getElementById('ms-n'), legs = $$('.ms-leg', el).length;
      if (n) { n.textContent = '0'; for (let i = 1; i <= legs; i++) setTimeout(() => { n.textContent = String(i); }, 110 * i + 200); }
    }
  };
  const rest = el => { el.classList.remove('play'); el.classList.add('arm'); if (el.dataset.demo === 'card') clearInterval(cycle); };
  const demos = $$('[data-demo]');
  demos.forEach(el => {
    $$('.mc-l li, .ml-t li, .ms-leg', el).forEach((li, i) => li.style.setProperty('--i', i));
    el.classList.add('arm');
  });
  const dio = new IntersectionObserver(es => es.forEach(e => {
    const on = e.target.classList.contains('play');
    if (e.isIntersecting && e.intersectionRatio >= 0.3 && !on) play(e.target);
    else if (!e.isIntersecting && on) rest(e.target);
  }), {threshold: [0, 0.3]});
  demos.forEach(el => dio.observe(el));

  /* ---- reveals of this page's own blocks ---- */
  const rv = $$('.mu-facts ul, .mu-hd, .mb, .bn-c');
  rv.forEach(el => el.classList.add('mu-rv'));
  const rio = new IntersectionObserver(es => es.forEach(e => {
    if (!e.isIntersecting) return;
    e.target.classList.add('seen'); rio.unobserve(e.target);
  }), {threshold: 0.06, rootMargin: '0px 0px -5% 0px'});
  rv.forEach(el => rio.observe(el));
})();
