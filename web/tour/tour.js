/* Prop Grader product tour: /tour on the site, and what the iPhone app opens with.
   One line runs through all of it. The visitor calls a side on a real saved prop, the past games leave the line, the grade lands;
   the line moves with the app; the calls stack up as a slip; the slip opens into the board; the plan is picked on the same line.
   Last (plans.js) is the last step. In the app, app.js adds to it: the opening screen before the first step, the sign-in screen and the shell.
   Everything on the field rides on springs, so a tap or a drag in the middle of a movement carries on from where things are. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const D = JSON.parse($('pg-tour-data').textContent);
  const root = $('tour'), field = $('field'), knob = $('knob'), slip = $('slip'), more = $('more'), dock = $('dock'), who = $('who'), rails = $('rails'),
    legend = $('legend'), proj = $('proj'), sheet = $('sheet'), ping = $('ping'), [h1, sub] = $('head').children, [up, down] = root.querySelectorAll('.sky i');
  const [bulge, glow, core] = field.querySelectorAll('.line path'), halves = [...field.querySelectorAll('.half')];
  const calm = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const MARK = document.querySelector('.brand img').src;
  const esc = v => String(v ?? '').replace(/[<>&'"]/g, c => ({'<': '&lt;', '>': '&gt;', '&': '&amp;', "'": '&#39;', '"': '&quot;'})[c]);
  const SPORT = {nba: 'NBA', nfl: 'NFL', mlb: 'MLB', nhl: 'NHL', wnba: 'WNBA', cbb: 'CBB', cfb: 'CFB', soccer: 'Soccer', tennis: 'Tennis',
    cs2: 'CS2', lol: 'LoL', dota: 'Dota\u00a02', valorant: 'Valorant', cod: 'CoD'};
  const PATH = {next: 'M5 12h14m-6-6 6 6-6 6', spark: 'M12 3.500 13.900 9.100l5.600 1.900-5.600 1.900L12 18.500l-1.900-5.600L4.500 11l5.600-1.900Z', ok: 'm5 12.500 4.500 4.500L19 7.500',
    star: 'm12 3 2.700 5.700 6.200.9-4.500 4.300 1.100 6.200L12 17.100l-5.500 3 1.100-6.200L3.100 9.600l6.200-.9Z', swap: 'M4 8h15l-4-4M20 16H5l4 4'};
  const SHORT = {'3-pointers made': '3-PT made', 'Receiving yards': 'Rec yards', 'Passes attempted': 'Passes', 'Rush attempts': 'Rush att.'};
  const icon = (id, d) => '<svg viewBox="0 0 24 24" aria-hidden="true">' + (d || '<path d="' + PATH[id] + '"/>') + '</svg>';
  const logo = id => { const n = D.logos.indexOf(id); return n < 0 ? '<i class="lg none" aria-hidden="true">' + esc(id.slice(0, 2).toUpperCase()) + '</i>' : '<i class="lg" style="--n:' + n + '" aria-hidden="true"></i>'; };
  const appName = id => (D.apps.find(a => a[0] === id) || [])[1] || id;
  const Side = s => s === 'under' ? 'Under' : 'Over';
  const one = v => Number(v).toFixed(1), plain = v => String(Number(v)), many = n => Number(n).toLocaleString('en-US');
  const last = p => p.name.split(' ').slice(-1)[0];
  const face = p => {
    const id = p.sport + ':' + p.name, n = D.faces.indexOf(id), own = D.face[p.name] || D.replay_faces?.[id];
    const w = p.name.split(/\s+/), two = (w[1] ? w[0][0] + w[1][0] : p.name.slice(0, 2)).toUpperCase();      // always two letters: one alone reads as a grade
    return '<span class="face" style="--n:' + n + '" aria-hidden="true">' + (own ? '<img src="' + own + '" alt="">' : n < 0 ? esc(two) : '<i></i>') + '</span>';
  };
  const buzz = (ms, kind) => { if (Last.tick) return Last.tick(kind || 'light', ms); try { if (navigator.vibrate) navigator.vibrate(ms); } catch (e) { /* no motor */ } };

  // ---- what the visitor did. It lives in this tab's history entry: a reload, or Back from the checkout, opens the same place.
  const LAST = 4, FIRST = Last.door ? -1 : 0;                // the app has its opening screen in front of the first step
  const S = {step: FIRST, calls: {}, app: '', k: 1, mode: '', sport: 'all', plan: '', door: 0, in: false, out: ''};
  if (Last.door) Object.assign(S, {route: '', study: '', book: '', players: false, feature: 'nba', expanded: false,
    rival: 0, coverEntry: false});
  const saved = history.state && history.state.pgTour;
  if (saved) for (const k in S) if (typeof saved[k] === typeof S[k]) S[k] = saved[k];
  const store = () => history.replaceState({pgTour: JSON.parse(JSON.stringify(S)), inside: Boolean(history.state && history.state.inside)}, '');
  const P = D.props, HAVE = ['nfl', 'nba', 'cs2'].filter(k => P[k]), HERO = P[HAVE[0]], TURN = HAVE.slice(1);
  const at = (p, app) => p.lines.find(l => l.app === app) || p.lines.find(l => l.g);
  const top = p => p.lines.filter(l => l.g).sort((a, b) => b.p - a.p)[0];
  const fate = (v, line) => v === line ? 'push' : v > line ? 'over' : 'under';
  const tally = (p, line) => p.vals.reduce((t, v) => { t[fate(v, line)]++; return t; }, {over: 0, under: 0, push: 0});

  // ---- springs
  const moving = new Set();
  let raf = 0, clock = 0, still = calm, drag = null;
  const sp = (x, k = 190, c = 23) => ({x, to: x, v: 0, k, c});
  function to(s, x, k, c) {
    s.to = x;
    if (k) { s.k = k; s.c = c; }
    if (still) { s.x = x; s.v = 0; }
    moving.add(s); wake();
  }
  function wake() { if (!raf) { clock = performance.now(); raf = requestAnimationFrame(tick); } }
  function tick(t) {
    let dt = Math.min(.04, Math.max(.001, (t - clock) / 1000));
    clock = t;
    for (; dt > 0; dt -= .004) { const h = Math.min(.004, dt); for (const s of moving) { s.v += (s.k * (s.to - s.x) - s.c * s.v) * h; s.x += s.v * h; } }
    for (const s of moving) if (Math.abs(s.v) < 1 && Math.abs(s.to - s.x) < .06) { s.x = s.to; s.v = 0; moving.delete(s); }
    draw();
    raf = moving.size ? requestAnimationFrame(tick) : 0;
  }

  // ---- the field: the line, its knob, ten games, five opponents
  const F = {W: 0, H: 0, L: 0, T: 0, big: false, mode: 'ask', p: HERO, app: '', line: 0, bx: 0,
    sat: [], low: -1, x0: sp(0, 120, 21), x1: sp(0, 120, 21), y: sp(0), b: sp(0, 2900, 13), kx: sp(0), k: sp(100, 260, 22), pr: sp(0)};
  const thing = cls => { const el = document.createElement('div'); el.className = cls; $('beads').append(el); return {el, x: sp(0), r: sp(0), s: sp(0, 260, 20), on: 1, out: 0}; };
  const beads = Array.from({length: 10}, () => thing('bead')), mates = [];
  function wave(x) {                                       // how far the bent line is from straight at x: the same curve the path draws
    const b = F.b.x;
    if (!b) return 0;
    const u = Math.max(0, Math.min(1, x < F.bx ? (x - F.x0.x) / (F.bx - F.x0.x || 1) : (F.x1.x - x) / (F.x1.x - F.bx || 1)));
    return b * u * u * (3 - 2 * u);
  }
  const r2 = v => Math.round(v * 100) / 100;
  function draw() {
    const y = r2(F.y.x), a = r2(F.x0.x), z = r2(F.x1.x), m = r2(Math.max(a, Math.min(z, F.bx))), b = r2(F.y.x + F.b.x), l = r2((m - a) / 3), r = r2((z - m) / 3);
    const d = z - a < 2 ? 'M0 0' : 'M' + a + ' ' + y + 'C' + (a + l) + ' ' + y + ' ' + (m - l) + ' ' + b + ' ' + m + ' ' + b + 'C' + (m + r) + ' ' + b + ' ' + (z - r) + ' ' + y + ' ' + z + ' ' + y;
    core.setAttribute('d', d); glow.setAttribute('d', d);
    const bent = Math.abs(F.b.x) > .4;                     // the light goes with the line: what is above it stays amber, what is below it stays blue
    if (bent || bulge.dataset.on) { bulge.dataset.on = bent ? F.b.x > 0 ? 'a' : 'u' : ''; bulge.setAttribute('d', bent ? d + 'V' + y + 'H' + a + 'Z' : 'M0 0'); }
    knob.style.transform = 'translate3d(' + r2(F.kx.x) + 'px,' + r2(y + wave(F.kx.x)) + 'px,0) scale(' + r2(Math.max(0, F.k.x) / 100) + ')';
    for (const o of mates.length ? beads.concat(mates) : beads)
      o.el.style.transform = 'translate3d(' + r2(o.x.x) + 'px,' + r2(y + o.r.x + (o.on ? wave(o.x.x) : 0)) + 'px,0) scale(' + r2(Math.max(0, o.s.x) / 100) + ')';
    proj.style.transform = 'translate3d(0,' + r2(y + F.pr.x) + 'px,0)';
    if (F.rider) { F.rider.style.transform = 'translate3d(0,' + r2(F.b.x * .55) + 'px,0)'; F.rider.style.opacity = r2(Math.max(0, 1 - Math.abs(F.b.x) / 84)); }      // what stands over the tag goes when it is pulled
    up.style.transform = down.style.transform = 'translate3d(0,' + r2(F.T + y) + 'px,0)';
  }
  function size() {
    const r = field.getBoundingClientRect(), t = root.getBoundingClientRect();
    if (!r.width) return false;
    F.W = r.width; F.H = r.height; F.L = r.left - t.left; F.T = r.top - t.top; F.big = innerWidth >= 900;
    if (F.big) root.style.setProperty('--edge', Math.round((innerWidth - Math.min(1200, innerWidth - 72)) / 2) + 'px');
    return true;
  }
  function look(b, v) { const c = v == null ? '' : fate(v, F.line); b.el.className = 'bead ' + c; b.el.textContent = v == null ? '' : plain(v); b.of = ''; }
  function sit(b, p, low) { b.el.className = 'bead who' + (low ? ' low' : ''); if (b.of !== p.name) { b.of = p.name; b.el.innerHTML = face(p); } }
  const steps = p => [...new Set(p.lines.map(l => l.line))].sort((a, b) => b - a);
  /* Where everything belongs, for the mode the field is in. Only targets are set here; the springs do the travelling. */
  function place() {
    const was = F.T;
    if (!size()) return;
    if (was && !still) F.y.x += was - F.T;                   // the page around it may change its places: the line goes on from where it was seen
    const {W, H, big, p, mode} = F, pad = big ? 0 : innerWidth < 360 ? 16 : Math.max(20, W / 2 - 270), kw = big ? 42 : 32;
    if (mode === 'off') { to(F.x0, W / 2); to(F.x1, W / 2); to(F.k, 0); for (const b of beads) to(b.s, 0); return; }
    to(F.x0, 0); to(F.x1, big ? innerWidth - F.L : W); to(F.k, 100);
    if (Last.modes && Last.modes[mode]) return Last.modes[mode](pad, kw);
    if (mode === 'ask') {
      F.bx = W / 2; to(F.y, H / 2); to(F.kx, W / 2); to(F.pr, 0);
      const gap = kw + (big ? 30 : 19), step = Math.min(big ? 40 : 26, (W / 2 - gap - 20) / 4);
      beads.forEach((b, i) => { const k = i < 5 ? i - 5 : i - 4; b.on = 1; b.out = 0; look(b); to(b.x, W / 2 + Math.sign(k) * (gap + (Math.abs(k) - 1) * step)); to(b.r, 0); to(b.s, big ? 32 : 38); });
      return;
    }
    if (mode === 'strip') {
      const w = knob.firstElementChild.offsetWidth, on = F.sat, n = on.length, end = W - pad - (big ? 20 : 13), gap = Math.min(big ? 54 : 40, (end - pad - w - 40) / Math.max(1, n - 1));
      to(F.y, H / 2); to(F.kx, pad + w / 2 - (big ? 0 : 4)); to(F.pr, 0); if (Math.abs(F.b.x) < 1) F.bx = W * .6;
      beads.forEach((b, i) => { const low = i === F.low; b.on = 1; b.out = 0; if (i < n) sit(b, on[i], low); else look(b); to(b.r, low ? big ? 18 : 10 : 0); to(b.x, end - Math.max(0, n - 1 - i) * gap); to(b.s, i < n ? 100 : 0); });
      return;
    }
    if (mode === 'plan') {
      const n = F.stops, i = F.stop, w = knob.firstElementChild.offsetWidth / 2 + 10;
      to(F.y, big ? 57 : 53); to(F.kx, Math.max(w, Math.min(W - w, W * (i + .5) / n))); if (Math.abs(F.b.x) < 1) F.bx = W * (i + .5) / n;
      for (const b of beads) { b.on = 1; to(b.r, 0); to(b.s, 0); }
      return;
    }
    if (mode === 'zoom') {                                 // close to the line: every app's own line is a rail
      const v = steps(p), mid = (v[0] + v[v.length - 1]) / 2, span = v[0] - v[v.length - 1] || 1, unit = Math.min(big ? 170 : 116, Math.max((H - (big ? 90 : 124)) / span, Math.min(48 / Math.min(...v.slice(1).map((x, i) => v[i] - x), 1), (H - 90) / span))), y = x => H / 2 + (mid - x) * unit;
      const past = Math.max(1, ...p.vals.map(g => Math.max(g - v[0], v[v.length - 1] - g))), room = Math.max(0, H / 2 - span * unit / 2 - 14);      // games beyond the outer lines keep their order in the room that is left
      const spot = g => { const d = Math.max(g - v[0], v[v.length - 1] - g); if (d <= 0) return y(g); const near = Math.min(room, Math.max(35, Math.min(unit / 2, room * .42))), far = past * unit <= room ? d * unit : near + (d - .5) * (room - near) / Math.max(.5, past - .5); return g > v[0] ? y(v[0]) - far : y(v[v.length - 1]) + far; };
      to(F.y, y(F.line)); to(F.kx, pad + kw); if (Math.abs(F.b.x) < 1) F.bx = W * .55;
      [...rails.children].forEach((el, i) => { el.style.transform = 'translateY(' + r2(y(v[i])) + 'px)'; });
      const from = pad + 2 * kw + (big ? 46 : 26), till = W - pad - (big ? 150 : 106);
      beads.forEach((b, i) => {
        const g = p.vals[i], out = g > v[0] || g < v[v.length - 1];      // clear of the labels and the logos there is the whole width
        b.on = 0; b.out = 1; look(b, g); to(b.x, out ? pad + 13 + i * (W - 2 * pad - 26) / 9 : from + i * (till - from) / 9); to(b.r, spot(g) - y(F.line)); to(b.s, big ? 92 : 78);
      });
      return;
    }
    const top = big ? 34 : 24, foot = big ? 64 : 40;
    if (mode === 'duel') {                                 // the line is now the player's own number, the five opponents hang from it
      const u = p.duel, all = [u.me, ...u.rivals.map(r => r[2])], hi = Math.max(...all), lo = Math.min(...all), rad = big ? 36 : 26, room = H - top - foot - rad - (big ? 62 : 46), unit = Math.max(0, Math.min(big ? 90 : 60, room / (hi - lo || 1))), edge = big ? 40 : pad + 24;
      to(F.y, top + (hi - u.me) * unit + 6); to(F.kx, W - pad - (F.big ? 46 : 34));
      for (const b of beads) { b.on = 1; to(b.r, 0); to(b.s, 0); }
      mates.forEach((m, i) => { m.on = 0; to(m.x, edge + i * (W - edge - (big ? 170 : W < 360 ? 66 : 116)) / 4); to(m.r, rad + (u.me - u.rivals[i][2]) * unit); to(m.s, m.out ? 100 : 0); });
      return;
    }
    const hi = Math.max(...p.vals, F.line, p.proj), lo = Math.min(...p.vals, F.line, p.proj), room = H - top - foot, unit = Math.min(big ? 76 : 46, room / (hi - lo || 1));
    const y = top + (room - (hi - lo) * unit) / 2 + (hi - F.line) * unit, from = pad + (big ? 18 : 13), till = W - pad - (big ? 128 : 100);
    to(F.y, y); to(F.kx, W - pad - kw); to(F.pr, (F.line - p.proj) * unit);
    const near = (F.line - p.proj) * unit, off = big ? 38 : 31;                 // the words keep clear of the knob
    proj.lastElementChild.style.setProperty('--dy', r2((near < 0 ? Math.min(0, -off - near) : Math.max(0, off - near)) - 8) + 'px');
    beads.forEach((b, i) => { b.on = b.out ? 0 : 1; to(b.x, from + i * (till - from) / 9); to(b.r, b.out ? (F.line - p.vals[i]) * unit : 0); to(b.s, b.out ? 100 : big ? 32 : 38); if (b.out) look(b, p.vals[i]); });
  }
  function mode(m) { F.mode = m; field.dataset.mode = m; halves.forEach(h => { h.disabled = m !== 'ask'; }); place(); }
  function clean() { field.classList.remove('has-proj', 'has-legend'); legend.textContent = field.dataset.lean = ''; mates.splice(0).forEach(m => m.el.remove()); }
  function setKnob(app, text) { knob.firstElementChild.innerHTML = (app ? logo(app) : '') + esc(text); }
  function pluck(v, x) { if (calm) return; if (x != null && Math.abs(F.b.x) < 1) F.bx = x; F.b.v += v; moving.add(F.b); wake(); }

  // ---- things that happen one after the other. A tap in between brings the rest at once.
  let queue = [];
  function wait(ms, f) {
    if (still) return f();
    const q = {f, id: setTimeout(() => { queue = queue.filter(x => x !== q); f(); }, ms)};
    queue.push(q);
  }
  function drop() { queue.forEach(q => clearTimeout(q.id)); queue = []; }
  function hurry() { const q = queue; drop(); q.forEach(x => x.f()); }

  // ---- words, rows, buttons
  function talk(a, b, s) {
    h1.innerHTML = '<span class="in" style="--i:0">' + esc(a) + '</span>' + (b ? ' <span class="in" style="--i:1">' + esc(b) + '</span>' : '');
    sub.innerHTML = '<span class="in" style="--i:2;display:block">' + s + '</span>';
    place();                         // a second line of words moves the field, and the light with it
  }
  function person(p, app) {
    who.innerHTML = face(p) + '<div class="who-t in"><b>' + esc(p.name) + '</b><small>' + esc(p.role) + ' · ' + esc(p.team) + ' vs ' + esc(p.opp) + '</small></div><div class="who-r in"><b>' + esc(p.stat) + (p.per === 'Full game' ? '' : ', ' + esc(p.per)) + '</b><small>' + logo(app) + esc(appName(app)) + '</small></div>';
  }
  const shown = p => p / 100;                              // the bar is the chance itself; its small mark is an even 50%
  const meter = l => '<span class="meter ' + (l.side === 'over' ? 'o' : '') + '" style="--p:' + shown(l.p).toFixed(3) + '" aria-hidden="true"><i></i><u></u></span>';
  const letter = g => '<span class="g ' + (g === 'Lean' ? 'L' : g[0]) + '">' + esc(g) + '</span>';
  function row(p, l, opt = {}) {
    const tag = opt.fold ? 'button type="button" data-act="open" aria-expanded="false"' : 'div';
    return '<article class="row ' + (opt.cls || '') + '" data-key="' + esc(p.sport + p.name + p.stat) + '"' + (opt.i != null ? ' style="--i:' + opt.i + '"' : '') + '><' + tag + ' class="rmain">' + face(p) +
      '<span class="rn"><b>' + (opt.big ? Side(l.side) + ' ' + one(l.line) + ' ' + esc(p.stat.toLowerCase()) : esc(p.name)) + '</b><small>' + (opt.big ? logo(l.app) + 'on ' + esc(appName(l.app)) : '<i class="' + (l.side === 'over' ? 'o' : '') + '">' + Side(l.side) + ' ' + one(l.line) + '</i> ' + esc(SHORT[p.stat] || p.stat)) + '</small></span>' +
      meter(l) + (opt.big ? '<span class="ten" aria-hidden="true">' + '<i></i>'.repeat(p.vals.length) + '</span>' : '') + '<span class="pc"><span>' + one(l.p) + '</span>%</span>' + (opt.big ? '<em class="cap">chance</em>' : '') + letter(l.g) + '</' + tag.split(' ')[0] + '>' + (opt.fold ? fold(p, l) : '') + '</article>';
  }
  const COLS = '<div class="cols" aria-hidden="true"><span>Chance</span><span>Grade</span></div>';
  const proof = (p, l) => { const h = p.hist.l10; return 'Projection <b>' + one(p.proj) + '</b>' + (h && h.n >= 10 ? ' · ' + Side(l.side) + ' in <b>' + h[l.side] + ' of the last ' + h.n + '</b>' : ''); };
  const catch_ = (p, l) => p.only ? '. ' + esc(appName(l.app)) + ' has only the ' + Side(l.side) + ' here.' : p.less ? '. This side pays less, so the letter is lower.' : '';
  function fold(p, l) {                                    // an opened row says why in one sentence, then every app's own line
    return '<div class="fold"><div><p class="said">' + proof(p, l) + catch_(p, l) + '</p><div class="apps">' + p.lines.slice(0, 5).map(x => '<span>' + logo(x.app) + one(x.line) + '</span>').join('') + '</div></div></div>';
  }
  function foot(o) {
    dock.innerHTML = (o.proof ? '<p class="proof in">' + o.proof + '</p>' : '') +
      (o.cta ? '<div class="acts' + (o.wait ? ' hide' : '') + '">' + (o.alt ? '<button type="button" class="alt" data-act="' + o.altAct + '">' + o.alt + '</button>' : '') + (o.more || '') +
        (o.href ? '<a class="cta" rel="noopener" href="' + esc(o.href) + '">' + o.cta + '</a>' : '<button type="button" class="cta" data-act="' + (o.act || 'next') + '">' + o.cta + icon('next') + '</button>') + '</div>' : '') + (o.fine || '');
  }
  /* A chance is never counted up: a number on its way would be a wrong one. The final digits slide in as one piece, then the letter lands beside them. */
  function settle(digits, g) {
    if (still || calm || !digits.animate) return;
    digits.animate([{transform: 'translateY(.4em)', opacity: 0}, {transform: 'none', opacity: 1}], {duration: 220, easing: 'cubic-bezier(.2,.8,.2,1)'});
    g.classList.add('stamp'); g.style.animationDelay = '.22s';
  }
  const speak = t => { $('say').textContent = t; };
  function counted(p, line) {
    const t = tally(p, line), part = (k, w, c) => t[k] ? '<b class="' + c + '">' + t[k] + '</b> ' + w : '';
    return '<span>Last ' + p.vals.length + ' games</span><span>' + [part('under', 'under', 'u'), part('push', 'on it', ''), part('over', 'over', 'o')].filter(Boolean).join(' · ') + '</span>';
  }

  // ---- 1  Call it
  const tease = p => p === HERO ? ['Make the call.', 'Then see the grade.', 'A real prop. <span class="nb">Tap Over or Under.</span>'] :
    p.sport === 'nba' ? [Last.door && !S.calls[HERO.sport] ? 'Call two props.' : 'Two more calls.', '', 'Now on PrizePicks. The slip takes the grader’s side.'] : ['The last one is Counter-Strike 2.', '', 'Headshots on the first two maps.'];
  const NOUN = {'Receptions': 'catches', '3-pointers made': 'threes', 'Headshots': 'headshots'};
  function sides(p, line) {                                // what each side of the line means, in the prop's own words
    const what = ' ' + (NOUN[p.stat] || p.stat.toLowerCase());
    halves[0].querySelector('small').textContent = Math.floor(line) + 1 + ' or more' + what;
    halves[1].querySelector('small').textContent = Math.ceil(line) - 1 + ' or fewer' + what;
  }
  function ask(p, app) {
    F.p = p; F.app = app; F.line = at(p, app).line;
    root.dataset.lit = ''; clean(); sides(p, F.line);
    setKnob(app, one(F.line)); person(p, app); mode('ask'); talk(...tease(p));
    const [score, reviews] = D.store;
    foot({proof: p === HERO && score ? icon('star') + '<b>' + esc(score) + '</b> · ' + esc(reviews) + ' reviews on Whop' : 'Tap a side, or pull the ' + one(F.line) + ' tag'});
  }
  function call(side) {
    if (F.mode !== 'ask') return;
    const p = F.p, l = at(p, F.app);
    S.calls[p.sport] = side; store(); buzz(10);
    root.dataset.lit = side; field.dataset.lean = '';
    pluck(side === 'over' ? -2300 : 2300, F.W / 2);
    result(p, l);
  }
  /* The games leave the line, then the projection (or the five opponents), then the grade. */
  function result(p, l) {
    const first = p === HERO;
    verdict(p, l, first);
    foot({cta: first ? 'Now try another app' : TURN.indexOf(p.sport) < TURN.length - 1 ? 'Last call' : 'See the slip', act: first ? 'next' : 'turn', alt: first && D.genie.length ? icon('spark') + 'Why?' : '', altAct: 'why', wait: !still});
    if (p.duel) { duel(p); wait(1500, () => grade(p, l)); return; }
    mode('show');
    beads.forEach((b, i) => wait(300 + i * 52, () => { b.out = 1; b.on = 0; place(); pluck(p.vals[i] > F.line ? -170 : 170, b.x.to); }));
    wait(880, () => { legend.innerHTML = counted(p, F.line); field.classList.add('has-legend'); });
    wait(1150, () => { const s = proj.lastElementChild; s.textContent = 'Projection ' + one(p.proj); proj.style.setProperty('--pr', s.offsetWidth + (F.big ? 10 : 30) + 'px'); field.classList.add('has-proj'); });
    wait(1630, () => grade(p, l));
  }
  function duel(p) {
    const u = p.duel;
    for (const r of u.rivals) { const m = thing('mate'); m.x.x = F.W / 2; m.el.innerHTML = face({sport: 'cs2', name: r[0]}) + '<em><b>' + one(r[2]) + '</b>' + esc(r[0]) + '</em>'; mates.push(m); }
    setKnob('', p.name + ' ' + one(u.me));
    field.classList.add('has-legend');
    legend.innerHTML = '<span>' + esc(u.what) + ', last ' + u.days + ' days</span><span>The five on ' + esc(p.opp) + '</span>';
    mode('duel');
    mates.forEach((m, i) => wait(160 + i * 90, () => { m.out = 1; place(); }));
  }
  function verdict(p, l, big) {
    if (big) { slip.innerHTML = '<div class="panel"><div class="rows">' + row(p, l, {big, cls: 'big'}) + '</div></div>'; if (!still) slip.firstChild.classList.add('hide'); return; }
    const box = panel(TURN.indexOf(p.sport) + 1);
    box.insertAdjacentHTML('beforeend', row(p, l, {cls: still ? '' : 'hide'}));
  }
  function why(p, l) {
    if (p.duel) return (p.hist.l10 ? 'Only <b>' + p.hist.l10[l.side] + ' of the last ' + p.hist.l10.n + '</b> went ' + Side(l.side) + '. ' : '') + 'But <b>' + one(p.duel.me) + '</b> a map is <b>' + one(p.duel.me * 2) + '</b> over two maps, and the line is ' + plain(l.line) + '.';
    const t = tally(p, l.line), n = p.vals.length;
    return Side(l.side) + ' in <b>' + t[l.side] + ' of the last ' + n + '</b>. Projection <b>' + one(p.proj) + '</b>.';
  }
  function grade(p, l) {
    const el = slip.querySelector('.hide') || slip.querySelector('.row:last-child'), said = S.calls[p.sport], same = said === l.side;
    el.classList.remove('hide');
    if (!still) { el.classList.add('rise'); const m = el.querySelector('.meter'), to_ = m.style.getPropertyValue('--p'); m.style.setProperty('--p', 0); m.offsetWidth; m.style.setProperty('--p', to_); settle(el.querySelector('.pc span'), el.querySelector('.g')); buzz([0, 260, 14]); }
    root.dataset.lit = l.side; pluck(1500, F.kx.x);
    talk('You said ' + Side(said) + '.', same ? 'So did the grader.' : 'The grader said ' + Side(l.side) + '.', why(p, l));
    const a = dock.querySelector('.acts');
    if (a) { a.classList.remove('hide'); if (!still) a.classList.add('rise'); }
    speak('Grader: ' + Side(l.side) + ' ' + plain(l.line) + ', ' + one(l.p) + '%, ' + (l.g === 'Lean' ? 'Lean' : 'grade ' + l.g));
  }

  // ---- 2  Switch the app
  let nudged = false;
  function apps() {
    if (Last.compare) return Last.compare();
    const p = HERO;
    F.p = p; F.app = S.app || 'underdog'; F.line = at(p, F.app).line;
    clean(); person(p, F.app);
    rails.innerHTML = steps(p).map(v => '<div class="rail"><span>' + one(v) + '</span><div role="group" aria-label="' + one(v) + '">' + p.lines.filter(l => l.line === v).map(l => '<button type="button" data-act="app" data-id="' + esc(l.app) + '" aria-pressed="' + (l.app === F.app) + '" aria-label="' + esc(appName(l.app)) + ' ' + one(v) + '">' + logo(l.app) + '</button>').join('') + '</div></div>').join('');
    const l = at(p, F.app);
    verdict(p, l.g ? l : top(p), true); slip.firstChild.classList.remove('hide');
    if (!l.g) paint(p, l);
    setKnob('', one(F.line));
    beads.forEach(b => { b.out = 1; });
    mode('zoom');
    tell(p, l, !S.app);
    foot({cta: 'Build a slip', alt: D.genie.length ? icon('spark') + 'Why?' : '', altAct: 'why', more: Last.beside ? Last.beside() : ''});
    if (!S.app && !still) wait(3400, () => { nudged = true; app('prizepicks', true); });
  }
  function tell(p, l, start) {
    const t = top(p), side = t.side, name = appName(l.app), gap = Math.abs(t.line - l.line) === .5 ? 'Half a catch' : 'A full catch';
    root.dataset.lit = l.g === 'Lean' ? 'lean' : side;
    if (start) return talk('Same player.', 'Now switch the app.', 'Every app sets its own line. Tap one.');
    const on = tally(p, l.line).push;
    if (l.g === 'Lean') return talk(gap + ' lower.', 'The ' + t.g + ' is gone.', esc(name) + ' has ' + plain(l.line) + (on ? ', and ' + esc(last(p)) + ' landed exactly on ' + plain(l.line) + ' in <b>' + on + ' of the last ' + p.vals.length + '</b>' : '') + '. There it is only a Lean.');
    if (l.g) return talk(one(l.line) + ' is the one.', 'That is the ' + l.g + '.', esc(name) + ' has the better line for ' + Side(side) + '.');
    if (l.line === t.line) return talk('Same line here.', 'Same call.', esc(name) + ' has ' + plain(l.line) + ' too.');
    talk(gap + ' lower.', 'Worse for ' + Side(side) + '.', esc(name) + ' has ' + plain(l.line) + '. ' + esc(appName(t.app)) + ' still has ' + plain(t.line) + '.');
  }
  /* The row for the picked app. A book without a grade shows its line and the ten games at that line, never a chance. */
  function paint(p, l) {
    const r = slip.querySelector('.row'), t = tally(p, l.line), side = top(p).side, g = r.querySelector('.g'), pc = r.querySelector('.pc');
    r.classList.toggle('nog', !l.g); r.querySelector('.cap').textContent = l.g ? 'chance' : 'line'; r.querySelectorAll('.ten i').forEach((d, i) => { d.className = fate(p.vals[i], l.line); });
    r.querySelector('.rn b').textContent = Side(side) + ' ' + one(l.line) + ' ' + p.stat.toLowerCase();
    r.querySelector('.rn small').innerHTML = logo(l.app) + (l.g ? 'on ' + esc(appName(l.app)) : t[side] + ' of ' + p.vals.length + ' went ' + Side(side));
    if (l.g) {
      g.outerHTML = letter(l.g);
      pc.innerHTML = '<span>' + one(l.p) + '</span>%'; settle(pc.firstChild, r.querySelector('.g'));
      r.querySelector('.meter').style.setProperty('--p', shown(l.p).toFixed(3));
    } else { g.className = 'g L'; g.innerHTML = logo(l.app); pc.textContent = one(l.line); }
  }
  function app(id, auto) {
    if (F.mode !== 'zoom' || (id === F.app && !auto)) return;
    if (!auto) drop();
    const p = F.p, l = at(p, id), moved = l.line - F.line;
    F.app = id; F.line = l.line; if (!auto) { S.app = id; store(); } buzz(8);
    rails.querySelectorAll('button').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.id === id)));
    setKnob('', one(l.line)); place(); pluck(moved ? moved * -2400 : 900, F.W * .55);
    who.querySelector('.who-r small').innerHTML = logo(id) + esc(appName(id));
    tell(p, l);
    paint(p, l);
    speak(appName(id) + ' ' + plain(l.line) + (l.g ? ': ' + one(l.p) + '%, ' + l.g : ''));
    if (!pinged && moved) { pinged = true; bell(1900, notify); }
  }
  let pinged = false, ringing = 0;
  function bell(ms, f) { clearTimeout(ringing); ringing = setTimeout(f, ms); }          // the alert keeps its own time: a tap elsewhere neither loses it nor leaves it hanging
  function notify() {
    const l = HERO.lines.find(x => x.app === 'underdog' && x.from);
    if (!l || S.step !== 1) return;
    if (root.dataset.sheet === 'on') return bell(1500, notify);
    ping.innerHTML = '<img src="' + MARK + '" alt="" width="34" height="34"><div><b>' + esc(appName(l.app)) + ' moved ' + esc(last(HERO)) + ' to ' + one(l.line) + '</b><small>Line alert · ' + esc(HERO.stat) + ', it was ' + one(l.from) + '</small></div>';
    ping.classList.add('on'); bell(3200, unping);
  }
  const unping = () => { clearTimeout(ringing); ping.classList.remove('on'); };

  const rects = () => new Map([...slip.querySelectorAll('.row')].map(r => [r.dataset.key, r.getBoundingClientRect()]));
  function travel(old) {                                   // rows that were on screen go to their new places, they are not drawn anew
    if (still) return;
    slip.querySelectorAll('.row').forEach(r => {
      const o = old.get(r.dataset.key), now = r.getBoundingClientRect();
      if (o && r.animate) { r.classList.remove('deal'); r.animate([{transform: 'translate(' + (o.left - now.left) + 'px,' + (o.top - now.top) + 'px)'}, {transform: 'none'}], {duration: 620, easing: 'cubic-bezier(.2,.8,.2,1)'}); }
    });
  }

  // ---- 3  Two more calls, the slip, the weak pick
  const APP = 'prizepicks';
  const mine = () => [[HERO, at(HERO, APP)], ...TURN.map(k => [P[k], at(P[k], APP)])];
  const whole = () => { const r = mine(); if (D.swap) r[0] = [D.swap, D.swap.lines[0]]; return r; };
  const FIRSTS = D.modes.find(m => m.id === 'top' && m.legs.some(l => D.swap && l.name === D.swap.name));
  function panel(n) {                                      // the slip so far, under the prop that is being called
    if (!slip.querySelector('.phead')) slip.innerHTML = '<div class="panel"><div class="phead"></div><div class="rows"></div></div>';
    slip.querySelector('.phead').innerHTML = logo(APP) + '<b>' + esc(appName(APP)) + ' slip</b><span>' + (n + 1) + ' of ' + (TURN.length + 1) + '</span>' + COLS;
    return slip.querySelector('.rows');
  }
  function hang(rows, app, text, low, cls) {               // the finished slip hangs from the line, and the line's tag names it
    slip.innerHTML = '<div class="panel">' + COLS + '<div class="rows">' + rows.map(([q, l], i) => row(q, l, {i, cls: still ? '' : cls || ''})).join('') + '</div></div>';
    F.sat = rows.map(r => r[0]); F.low = low; setKnob(app, text); mode('strip');
  }
  function turn() {                                        // S.k: the next call, then the slip (weak pick in it), then the fixed slip
    if (S.k <= TURN.length) {
      stage('field');
      const p = P[TURN[S.k - 1]], done = S.calls[p.sport], old = rects();
      panel(S.k - 1).innerHTML = mine().slice(0, S.k).map(([q, l]) => row(q, l)).join('');
      ask(p, APP); travel(old);
      if (done && still) result(p, at(p, APP));
      return;
    }
    const fixed = S.k > TURN.length + 1, rows = fixed ? whole() : mine(), old = rects();
    progress();
    stage('slip'); clean(); root.dataset.lit = 'calm';
    hang(rows, APP, rows.length + ' picks', fixed ? -1 : 0, 'deal'); travel(old); pluck(900, F.W * .6);
    if (fixed) return mended();
    // The app can start at Compare. Count only answered questions, using the
    // exact line originally shown to the player before the slip changed apps.
    const called = Last.door ? rows.filter(([q]) => ['over','under'].includes(S.calls[q.sport])) : rows;
    const same = called.filter(([q, l]) => S.calls[q.sport] === (Last.door && q === HERO ? at(HERO, 'underdog') : l).side).length;
    const agreement = called.length ? 'You and the grader agreed on <span class="nb">' + same + ' of ' + called.length + '.</span> ' : '';
    talk('One pick is weak.', 'The grade shows it.', agreement + esc(last(HERO)) + ' at ' + plain(at(HERO, APP).line) + ' is only a Lean.');
    more.innerHTML = D.swap ? '<div class="build rise"><h2>Best replacement</h2><p>' + (FIRSTS ? 'Ranked first of the ' + FIRSTS.fit + ' that fit a PrizePicks slip.' : 'From the same morning’s board.') + '</p><div class="panel">' + row(D.swap, D.swap.lines[0]) + '<p class="why">' + proof(D.swap, D.swap.lines[0]) + '</p></div></div>' : '';
    foot(D.swap ? {cta: 'Swap it in', act: 'swap'} : {cta: 'See the whole board'});
    wait(650, () => { const r = slip.querySelector('.row'); if (r) r.classList.add('weak'); });
  }
  const WAYS = {corr: 'Same-game picks that tend to go together. They can also miss together.', top: 'The top-ranked picks.', soon: 'Only games starting in the next few hours.',
    mixed: 'Two or more sports on every PrizePicks slip.'};
  function mended() {
    if (Last.builder) return Last.builder();
    mended.words(); h1.dataset.way = '';
    foot({cta: 'See the whole board'});
    more.innerHTML = '<div class="build rise"><h2>Let it build one</h2><p id="built">' + (['Two', 'Three', 'Four', 'Five', 'Six', 'Seven'][D.modes.length - 2] || D.modes.length) + ' ways to build, and a Lean is never on the slip.</p><div class="modes" role="group" aria-label="Ways to build">' + D.modes.map(m => '<button type="button" class="chip" data-act="mode" data-id="' + m.id + '" aria-pressed="' + (m.id === S.mode) + '">' + icon('', m.icon) + esc(m.name) + '</button>').join('') + '</div></div>';
    if (S.mode) build(S.mode, true);
  }
  mended.words = () => talk('Swapped.', 'No Leans left.', 'No pick is below a B. <span class="nb">Auto-build</span> does it in one tap.');
  function swap() {
    const r = slip.querySelector('.row'), n = more.querySelector('.panel'), from = n && n.getBoundingClientRect();
    if (!r || !D.swap || S.k > TURN.length + 1) return;
    drop(); S.k = TURN.length + 2; store(); buzz(8); progress();
    r.classList.add('out'); if (n) n.classList.add('gone');
    wait(200, () => {                                      // the replacement travels up into the empty place
      r.outerHTML = row(D.swap, D.swap.lines[0]);
      const now = slip.querySelector('.row'), b = now.getBoundingClientRect();
      if (from && now.animate && !still) { now.classList.add('lift'); now.animate([{transform: 'translate(' + (from.left - b.left) + 'px,' + (from.top - b.top) + 'px)'}, {transform: 'none'}], {duration: 520, easing: 'cubic-bezier(.3,1.25,.5,1)'}).onfinish = () => now.classList.remove('lift'); }
      F.sat = whole().map(q => q[0]); F.low = -1; place(); pluck(-1300, F.W * .7); buzz(14, 'medium'); mended();
    });
  }
  function build(id, quiet) {
    const m = D.modes.find(x => x.id === id);
    if (!m) return;
    S.mode = id; store();
    more.querySelectorAll('.chip').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.id === id)));
    const own = whole(), n = m.legs.length;
    $('built').textContent = WAYS[id] || m.description;
    if (n) talk(m.name + '.', n + ' picks, none below a B.', '<b>' + many(m.seen) + '</b> lines checked, <b>' + many(m.fit) + '</b> fit.');
    else if (h1.dataset.way) mended.words();
    h1.dataset.way = n ? id : '';
    if (n) hang(m.legs.map(l => [l, l]), m.app, m.name, -1, quiet ? '' : 'deal');     // this build's own saved slip, or the visitor's back in its place
    else if (F.sat[0] !== own[0][0]) hang(own, APP, own.length + ' picks', -1, quiet ? '' : 'deal');
    if (!quiet) { pluck(n ? 1300 : 700, F.W * .7); speak(m.name + ': ' + (n ? m.legs.map(l => l.name + ' ' + Side(l.side) + ' ' + l.line).join(', ') : $('built').textContent)); }
  }

  // ---- 4  The board: every sport there is a saved board of, and how many props each graded. No dates on the tour (owner, Dec 24)
  const NUM = ['No', 'One', 'Two', 'Three', 'Four', 'Five', 'Six', 'Seven', 'Eight', 'Nine', 'Ten', 'Eleven', 'Twelve', 'Thirteen', 'Fourteen'];
  const kinds = Object.keys(D.counts);
  const graded = id => many(kinds.reduce((t, k) => t + (id === 'all' || id === k ? D.counts[k].graded : 0), 0)) + ' graded';
  const tagged = () => setKnob('', graded(S.sport));
  const chosen = b => b.scrollIntoView({behavior: calm || still ? 'auto' : 'smooth', inline: 'center', block: 'nearest'});
  function board() {
    const old = rects();
    if (!kinds.includes(S.sport)) S.sport = 'all';
    stage('board'); clean(); root.dataset.lit = 'calm'; F.sat = []; F.low = -1; tagged(); mode('strip');
    const n = Object.keys(S.calls).length, total = Object.values(D.counts).reduce((t, c) => t + c.graded, 0);
    if (Last.boardTitle) Last.boardTitle(many(total));
    else talk('You called ' + (n || 'no') + ' line' + (n === 1 ? '.' : 's.'), many(total) + ' were graded.', '<span class="nb">' + (NUM[kinds.length] || kinds.length) + (kinds.length === 1 ? ' sport on a real board.' : ' sports on real boards.') + '</span> <span class="nb">Tap a row for the reason.</span>');
    const order = ['all', ...kinds];
    slip.innerHTML = '<div class="sports" role="group" aria-label="Sports">' + order.map(s => '<button type="button" class="chip" data-act="sport" data-id="' + s + '" aria-pressed="' + (s === S.sport) + '">' + (s === 'all' ? 'All' : SPORT[s] || s) + '</button>').join('') + '</div><div class="panel">' + COLS + '<div class="scroll"><div class="rows"></div></div></div>';
    list();
    if (S.sport !== 'all') chosen(slip.querySelector('.sports [aria-pressed=true]'));
    travel(old); pluck(900, F.W * .6);
    foot({cta: Last.enter});
  }
  function list() {
    const rows = D.board.filter(p => S.sport === 'all' || p.sport === S.sport), box = slip.querySelector('.rows');
    box.innerHTML = rows.length ? rows.map((p, i) => row(p, p.lines.find(l => l.app === p.app), {fold: true, i: Math.min(i, 9), cls: still ? '' : 'deal'})).join('') + '<p class="none">' + (S.sport === 'cs2' ? '<b>CS2 has a stricter scale</b>Its A starts at 74%. In the NFL and NBA it starts at 60%.' : '<b>More sports when their lines are up</b>' + D.sports.filter(s => !D.counts[s]).map(s => esc(SPORT[s] || s)).join(', ')) + '</p>' : '';
    slip.querySelector('.scroll').scrollTop = 0;
  }

  // ---- moving between the steps
  function stage(s) { root.dataset.stage = s; }
  const STEPS = [
    () => { stage('field'); ask(HERO, 'underdog'); if (S.calls.nfl && still) result(HERO, at(HERO, 'underdog')); },
    () => { stage('field'); apps(); }, turn, board,
    () => { stage('last'); clean(); root.dataset.lit = 'calm'; Last.show(); }];
  function progress() {                                    // the third step is four screens long: the bar moves on each of them
    const part = S.step === 2 ? (Math.min(S.k, TURN.length + 2) - 1) / (TURN.length + 2) : 0;
    $('prog').style.setProperty('--at', Math.max(0, S.step + part) / LAST);
    $('prog').setAttribute('aria-label', 'Step ' + (Math.max(0, S.step) + 1) + ' of ' + (LAST + 1));
  }
  function show(quiet) {
    drop(); unping(); shut();
    still = calm || Boolean(quiet);
    if (still) root.classList.add('still');
    const now = S.step < 0 ? 'door' : String(S.step);
    if (root.dataset.scene !== now) root.scrollTop = 0;       // only a phone held sideways scrolls (tour.css)
    root.dataset.scene = now;
    progress();
    $('when').textContent = 'Replay';
    (STEPS[S.step] || Last.door)();
    if (Last.shown) Last.shown(quiet);
    if (quiet) { if (raf) cancelAnimationFrame(raf); raf = 0; draw(); requestAnimationFrame(() => requestAnimationFrame(() => root.classList.remove('still'))); }
    still = calm;
  }
  function go(n) {
    if (n === S.step || n < FIRST || n > LAST) return;
    store();
    if (n === 2 && S.k > TURN.length + 2) S.k = 1;
    S.step = n;
    history.pushState({pgTour: JSON.parse(JSON.stringify(S)), inside: true}, '');
    show();
    h1.focus({preventScroll: true});
  }
  addEventListener('popstate', e => { const s = e.state && e.state.pgTour, was = {...S}; if (s) Object.assign(S, s); else { S.step = FIRST; S.in = false; }
    if (was.plan) { S.plan = was.plan; S.out = was.out; store(); }      // an older entry knows an older plan: the one chosen last stays, on every step
    if (!Last.back || !Last.back(was)) show(true); });

  // ---- Genie: the member app's own answers about this line
  let opener = null;
  function ask_(i) {
    const answers = Last.compareGenie ? Last.compareGenie()[2] : D.genie;
    sheet.querySelector('.talk').innerHTML = '<p class="me">' + esc(answers[i][0]) + '</p><p class="it">' + esc(answers[i][1]) + '</p>';
    sheet.querySelectorAll('.asks button').forEach((b, k) => b.setAttribute('aria-pressed', String(k === i)));
  }
  function openSheet(_, button) {
    drop(); opener = button || document.activeElement;
    const [book, line, answers] = Last.compareGenie ? Last.compareGenie() : [HERO.app, at(HERO, HERO.app).line, D.genie];
    sheet.innerHTML = '<div class="grab"></div><h2>' + icon('spark') + 'Ask Genie: ' + esc(appName(book)) + ' ' + one(line) + '</h2><div class="talk" aria-live="polite"></div><div class="asks">' + answers.map((g, i) => '<button type="button" class="chip" data-act="genie" data-id="' + i + '">' + esc(g[0]) + '</button>').join('') + '</div>';
    if (Last.door) {
      root.querySelector('.frame').inert = true;
      sheet.querySelector('h2').insertAdjacentHTML('beforeend', '<button type="button" class="close-genie" data-act="shut" aria-label="Close Ask Genie">' +
        icon('', '<path d="M6 6l12 12M18 6 6 18"/>') + '</button>');
    }
    ask_(1 % answers.length); sheet.inert = false; root.dataset.sheet = 'on'; sheet.style.removeProperty('--dy');
    sheet.querySelector(Last.door ? '.asks button[aria-pressed=true]' : '.asks button').focus({preventScroll: true});
  }
  function shut() {
    if (root.dataset.sheet !== 'on') return;
    root.dataset.sheet = ''; sheet.inert = true; sheet.style.removeProperty('transition'); sheet.style.removeProperty('--dy');
    if (Last.door) root.querySelector('.frame').inert = !!S.in || !!$('opened');
    if (opener && opener.isConnected) opener.focus({preventScroll: true});
  }
  if (Last.door) sheet.addEventListener('keydown', e => {
    if (e.key !== 'Tab' || sheet.inert) return;
    const buttons = sheet.querySelectorAll('button');
    const first = buttons[0], last = buttons[buttons.length - 1];
    if (e.target !== (e.shiftKey ? first : last)) return;
    e.preventDefault(); (e.shiftKey ? last : first).focus();
  });

  // ---- taps, and the tag that can be pulled off the line
  const ACT = {
    next() { go(S.step + 1); }, skip() { go(LAST); }, call, app: id => app(id), why: openSheet, shut, swap,
    back() { if (history.state && history.state.inside) history.back(); else go(S.step - 1); },
    turn() { S.k++; store(); show(); h1.focus({preventScroll: true}); },
    mode: id => { drop(); build(id); buzz(8); },
    genie: id => ask_(Number(id)),
    sport(id, b) { S.sport = id; store(); slip.querySelectorAll('.sports .chip').forEach(x => x.setAttribute('aria-pressed', String(x === b))); chosen(b); list(); tagged(); place(); pluck(500, F.W * .6); speak(b.textContent + ', ' + graded(id)); },
    open(_, b) { const r = b.closest('.row'), on = r.classList.toggle('open'); b.setAttribute('aria-expanded', String(on)); slip.querySelectorAll('.row.open').forEach(x => { if (x !== r) { x.classList.remove('open'); x.querySelector('.rmain').setAttribute('aria-expanded', 'false'); } }); }};
  let swallow = 0;
  root.addEventListener('click', e => {
    if (performance.now() < swallow) return;               // the click a mouse sends after a pull is not a tap
    const b = e.target.closest('[data-act]');
    if (!b) { if (queue.length && S.step !== 1 && F.mode !== 'ask' && !e.target.closest('a')) hurry(); return; }
    const f = ACT[b.dataset.act] || Last.acts[b.dataset.act];
    if (f) { if (b.tagName === 'A') e.preventDefault(); f(b.dataset.id, b, e); }
  });
  const pulls = m => m === 'ask' ? call : Last.pulls && Last.pulls[m];       // what a pull on the tag does where the field is now
  field.addEventListener('pointerdown', e => { if (pulls(F.mode) && e.isPrimary) drag = {y: e.clientY, x: e.clientX, d: 0, id: e.pointerId, on: false, lit: root.dataset.lit || ''}; });
  addEventListener('pointermove', e => {
    if (!drag || e.pointerId !== drag.id) return;
    const d = e.clientY - drag.y;
    if (!drag.on) { if (Math.abs(d) < 6) return; drag.on = true; F.bx = F.W / 2; try { field.setPointerCapture(drag.id); } catch (x) { /* gone */ } }
    const max = F.H * .36, soft = Math.sign(d) * max * (1 - Math.exp(-Math.abs(d) / max));
    drag.d = soft; F.b.x = F.b.to = soft; F.b.v = 0; field.dataset.lean = Math.abs(soft) > 30 ? soft < 0 ? 'over' : 'under' : '';
    root.dataset.lit = field.dataset.lean || drag.lit; draw();
  });
  function letGo(e) {
    if (!drag || e.pointerId !== drag.id) return;
    const g = drag; drag = null;
    if (!g.on) return;
    swallow = performance.now() + 400; F.b.to = 0; moving.add(F.b); wake();
    const action = pulls(F.mode);
    if (action && e.type === 'pointerup' && Math.abs(g.d) > 30) action(g.d < 0 ? 'over' : 'under'); else { field.dataset.lean = ''; root.dataset.lit = g.lit; }
  }
  addEventListener('pointerup', letGo); addEventListener('pointercancel', letGo);
  let pull = null;
  sheet.addEventListener('pointerdown', e => { if (!e.target.closest('button') && innerWidth < 900) { pull = {y: e.clientY, t: e.timeStamp, d: 0}; sheet.style.transition = 'none'; sheet.setPointerCapture(e.pointerId); } });
  sheet.addEventListener('pointermove', e => { if (pull) { pull.d = Math.max(0, e.clientY - pull.y); sheet.style.setProperty('--dy', pull.d + 'px'); } });
  const endPull = e => { if (!pull) return; const g = pull; pull = null; sheet.style.removeProperty('transition'); if (g.d > 90 || g.d / Math.max(1, e.timeStamp - g.t) > .5) shut(); else sheet.style.setProperty('--dy', '0px'); };
  sheet.addEventListener('pointerup', endPull); sheet.addEventListener('pointercancel', endPull);
  ping.addEventListener('click', unping); ping.addEventListener('touchmove', unping, {passive: true});
  addEventListener('keydown', e => { if (e.key === 'Escape') shut(); });
  root.addEventListener('touchstart', () => {}, {passive: true});          // iOS shows a pressed state only with a listener
  document.addEventListener('gesturestart', e => e.preventDefault());
  let width = innerWidth;
  new ResizeObserver(() => { if (width !== innerWidth) { width = innerWidth; still = true; place(); still = calm; draw(); } else place(); }).observe(field);

  Last.start({S, D, F, P, LAST, HERO, saved, root, field, rails, more, dock, who, h1, sub, beads, esc, icon, logo, appName, Side, one, letter, talk, foot, person, mode, stage, place, clean, setKnob, pluck,
    to, look, settle, store, go, show, buzz, speak, sides, legend, calm, SPORT, row, COLS, slip, hang, whole, drop, face, turns: TURN.length});
  history.replaceState({pgTour: JSON.parse(JSON.stringify(S)), inside: Boolean(history.state && history.state.inside)}, '');
  show(true);                                              // the first picture is the finished one; on a first visit the line is then drawn out from its middle
  if (!saved && !calm) { const all = [F.x0, F.x1, ...beads.map(b => b.x)]; all.forEach(s => { s.x = F.W / 2; moving.add(s); }); draw(); wake(); }
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(() => place());
  const strip = new Image();
  strip.onload = () => root.style.setProperty('--strip', 'url("' + D.strip + '")');
  requestAnimationFrame(() => setTimeout(() => { strip.src = D.strip; }, 0));
})();
