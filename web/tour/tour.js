/* Prop Grader product tour: /tour on the site, and the first screen of the iPhone app.
   One line runs through all of it. The visitor calls a side on a real saved prop, the past games leave the line, the grade lands;
   the line moves with the app; the calls stack up as a slip; the slip opens into the board; the plan is picked on the same line.
   Last (plans.js on the site, app.js in the app) is the last step.
   Everything on the field rides on springs, so a tap or a drag in the middle of a movement carries on from where things are. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const D = JSON.parse($('pg-tour-data').textContent);
  const root = $('tour'), field = $('field'), knob = $('knob'), slip = $('slip'), more = $('more'), dock = $('dock'), who = $('who'), rails = $('rails'),
    legend = $('legend'), proj = $('proj'), sheet = $('sheet'), ping = $('ping'), [h1, sub] = $('head').children, [up, down] = root.querySelectorAll('.sky i');
  const [bulge, glow, core] = field.querySelectorAll('.line path');
  const calm = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const MARK = document.querySelector('.brand img').src;
  const esc = v => String(v ?? '').replace(/[<>&'"]/g, c => ({'<': '&lt;', '>': '&gt;', '&': '&amp;', "'": '&#39;', '"': '&quot;'})[c]);
  const SPORT = {nba: 'NBA', nfl: 'NFL', mlb: 'MLB', nhl: 'NHL', wnba: 'WNBA', cbb: 'CBB', cfb: 'CFB', soccer: 'Soccer', tennis: 'Tennis',
    cs2: 'CS2', lol: 'LoL', dota: 'Dota\u00a02', valorant: 'Valorant', cod: 'CoD'};
  const PATH = {next: 'M5 12h14m-6-6 6 6-6 6', spark: 'M12 3.500 13.900 9.100l5.600 1.900-5.600 1.900L12 18.500l-1.900-5.600L4.500 11l5.600-1.900Z', ok: 'm5 12.500 4.500 4.500L19 7.500',
    star: 'm12 3 2.700 5.700 6.200.9-4.500 4.300 1.100 6.200L12 17.100l-5.500 3 1.100-6.200L3.100 9.600l6.200-.9Z', swap: 'M4 8h15l-4-4M20 16H5l4 4'};
  const SHORT = {'3-pointers made': '3-PT made', 'Receiving yards': 'Rec yards'};
  const icon = (id, d) => '<svg viewBox="0 0 24 24" aria-hidden="true">' + (d || '<path d="' + PATH[id] + '"/>') + '</svg>';
  const logo = id => { const n = D.logos.indexOf(id); return n < 0 ? '<i class="lg none" aria-hidden="true">' + esc(id.slice(0, 2).toUpperCase()) + '</i>' : '<i class="lg" style="--n:' + n + '" aria-hidden="true"></i>'; };
  const appName = id => (D.apps.find(a => a[0] === id) || [])[1] || id;
  const Side = s => s === 'under' ? 'Under' : 'Over';
  const one = v => Number(v).toFixed(1), plain = v => String(Number(v)), many = n => Number(n).toLocaleString('en-US');
  const last = p => p.name.split(' ').slice(-1)[0];
  const day = new Date(D.date + 'T12:00:00Z').toLocaleDateString('en-US', {month: 'short', day: 'numeric', timeZone: 'UTC'});
  const face = p => {
    const n = D.faces.indexOf(p.sport + ':' + p.name), own = D.face && D.face[0] === p.name;
    return '<span class="face" style="--n:' + n + '" aria-hidden="true">' + (own ? '<img src="' + D.face[1] + '" alt="">' : n < 0 ? esc(p.name.split(/\s+/).map(s => s[0]).join('').slice(0, 2).toUpperCase()) : '<i></i>') + '</span>';
  };
  const buzz = ms => { try { if (navigator.vibrate) navigator.vibrate(ms); } catch (e) { /* no motor */ } };

  // ---- what the visitor did. It lives in this tab's history entry: a reload, or Back from the checkout, opens the same place.
  const S = {step: 0, calls: {}, app: '', k: 1, mode: '', sport: 'all', plan: ''};
  const LAST = 4, saved = history.state && history.state.pgTour;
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
    dots: 0, low: -1, x0: sp(0, 120, 21), x1: sp(0, 120, 21), y: sp(0), b: sp(0, 2900, 13), kx: sp(0), k: sp(100, 260, 22), pr: sp(0)};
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
    up.style.transform = down.style.transform = 'translate3d(0,' + r2(F.T + y) + 'px,0)';
  }
  function size() {
    const r = field.getBoundingClientRect(), t = root.getBoundingClientRect();
    if (!r.width) return false;
    F.W = r.width; F.H = r.height; F.L = r.left - t.left; F.T = r.top - t.top; F.big = innerWidth >= 900;
    if (F.big) root.style.setProperty('--edge', Math.round((innerWidth - Math.min(1200, innerWidth - 72)) / 2) + 'px');
    return true;
  }
  function look(b, v) { const c = v == null ? '' : fate(v, F.line); b.el.className = 'bead ' + c; b.el.textContent = v == null ? '' : plain(v); }
  const steps = p => [...new Set(p.lines.map(l => l.line))].sort((a, b) => b - a);
  /* Where everything belongs, for the mode the field is in. Only targets are set here; the springs do the travelling. */
  function place() {
    if (!size()) return;
    const {W, H, big, p, mode} = F, pad = big ? 0 : innerWidth < 360 ? 16 : Math.max(20, W / 2 - 270), kw = big ? 42 : 32;
    if (mode === 'off') { to(F.x0, W / 2); to(F.x1, W / 2); to(F.k, 0); for (const b of beads) to(b.s, 0); return; }
    to(F.x0, 0); to(F.x1, big ? innerWidth - F.L : W); to(F.k, 100);
    if (mode === 'ask') {
      F.bx = W / 2; to(F.y, H / 2); to(F.kx, W / 2); to(F.pr, 0);
      const gap = kw + (big ? 30 : 19), step = Math.min(big ? 40 : 26, (W / 2 - gap - 20) / 4);
      beads.forEach((b, i) => { const k = i < 5 ? i - 5 : i - 4; b.on = 1; b.out = 0; look(b); to(b.x, W / 2 + Math.sign(k) * (gap + (Math.abs(k) - 1) * step)); to(b.r, 0); to(b.s, big ? 32 : 38); });
      return;
    }
    if (mode === 'strip') {
      const w = knob.firstElementChild.offsetWidth, n = F.dots, from = pad + w + 34, end = W - pad - 10;
      to(F.y, H / 2); to(F.kx, pad + w / 2 - (big ? 0 : 4)); to(F.pr, 0); if (Math.abs(F.b.x) < 1) F.bx = W * .6;
      beads.forEach((b, i) => { const low = i === F.low; b.on = 1; b.out = 0; look(b); if (low) b.el.className = 'bead over'; to(b.r, low ? 15 : 0); to(b.x, n > 5 ? from + i * (end - from) / 9 : end - (n - 1 - i) * 30); to(b.s, i < n ? big ? 32 : 38 : 0); });
      return;
    }
    if (mode === 'plan') {
      const n = F.stops, i = F.stop, w = knob.firstElementChild.offsetWidth / 2 + 10;
      to(F.y, big ? 57 : 53); to(F.kx, Math.max(w, Math.min(W - w, W * (i + .5) / n))); if (Math.abs(F.b.x) < 1) F.bx = W * (i + .5) / n;
      for (const b of beads) { b.on = 1; to(b.r, 0); to(b.s, 0); }
      return;
    }
    if (mode === 'zoom') {                                 // close to the line: every app's own line is a rail
      const v = steps(p), mid = (v[0] + v[v.length - 1]) / 2, span = v[0] - v[v.length - 1] || 1, unit = Math.min(big ? 170 : 116, (H - (big ? 90 : 84)) / span), y = x => H / 2 + (mid - x) * unit;
      to(F.y, y(F.line)); to(F.kx, pad + kw); if (Math.abs(F.b.x) < 1) F.bx = W * .55;
      [...rails.children].forEach((el, i) => { el.style.transform = 'translateY(' + r2(y(v[i])) + 'px)'; });
      const from = pad + 2 * kw + (big ? 46 : 26), till = W - pad - (big ? 150 : 106);
      beads.forEach((b, i) => {
        const g = p.vals[i], yy = y(g), seen = yy > 12 && yy < H - 12;
        b.on = 0; b.out = 1; look(b, g); to(b.x, from + i * (till - from) / 9); to(b.r, Math.max(-40, Math.min(H + 40, yy)) - y(F.line)); to(b.s, seen ? (till - from) / 9 < 22 ? 78 : 92 : 0);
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
  function mode(m) { F.mode = m; field.dataset.mode = m; place(); }
  function clean() { field.classList.remove('has-proj', 'has-legend'); field.dataset.lean = ''; mates.splice(0).forEach(m => m.el.remove()); }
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
    h1.innerHTML = '<span class="in" style="--i:0">' + esc(a) + '</span> <span class="in" style="--i:1">' + esc(b) + '</span>';
    sub.innerHTML = '<span class="in" style="--i:2;display:block">' + s + '</span>';
    place();                         // a second line of words moves the field, and the light with it
  }
  function person(p, app) {
    who.innerHTML = face(p) + '<div class="who-t in"><b>' + esc(p.name) + '</b><small>' + esc(p.role) + ' · ' + esc(p.team) + ' vs ' + esc(p.opp) + '</small></div><div class="who-r in"><b>' + esc(p.stat) + (p.per === 'Full game' ? '' : ', ' + esc(p.per)) + '</b><small>' + logo(app) + esc(appName(app)) + '</small></div>';
  }
  const shown = p => Math.max(.06, Math.min(.97, (p - 48) / 16));           // the slider runs from a coin flip to 64%
  const meter = l => '<span class="meter ' + (l.side === 'over' ? 'o' : '') + '" style="--p:' + shown(l.p).toFixed(3) + '" aria-hidden="true"><i></i><u></u></span>';
  const letter = g => '<span class="g ' + (g === 'Lean' ? 'L' : g[0]) + '">' + esc(g) + '</span>';
  function row(p, l, opt = {}) {
    const tag = opt.fold ? 'button type="button" data-act="open" aria-expanded="false"' : 'div';
    return '<article class="row ' + (opt.cls || '') + '" data-key="' + esc(p.sport + p.name + p.stat) + '"' + (opt.i != null ? ' style="--i:' + opt.i + '"' : '') + '><' + tag + ' class="rmain">' + face(p) +
      '<span class="rn"><b>' + (opt.big ? Side(l.side) + ' ' + one(l.line) + ' ' + esc(p.stat.toLowerCase()) : esc(p.name)) + '</b><small>' + (opt.big ? logo(l.app) + 'on ' + esc(appName(l.app)) : '<i class="' + (l.side === 'over' ? 'o' : '') + '">' + Side(l.side) + ' ' + one(l.line) + '</i> ' + esc(SHORT[p.stat] || p.stat)) + '</small></span>' +
      meter(l) + (opt.big ? '<span class="ten" aria-hidden="true">' + '<i></i>'.repeat(p.vals.length) + '</span>' : '') + '<span class="pc"><span>' + one(l.p) + '</span>%</span>' + letter(l.g) + '</' + tag.split(' ')[0] + '>' + (opt.fold ? fold(p, l) : '') + '</article>';
  }
  function fold(p, l) {
    const t = [['L5', 'l5'], ['L10', 'l10'], ['L20', 'l20'], ['H2H', 'h2h'], ['SZN', 'szn']].map(([n, k]) => {
      const h = p.hist && p.hist[k], v = h && h.n && Number.isInteger(h[l.side]) ? h[l.side] : null;
      return '<span class="tile ' + (v == null ? '' : v / h.n >= .6 ? 'hi' : v / h.n < .4 ? 'lo' : '') + '"><small>' + n + '</small>' + (v == null ? '–' : v + '/' + h.n) + '</span>';
    }).join('');
    return '<div class="fold"><div><div class="tiles">' + t + '</div><div class="apps">Proj. ' + one(p.proj) + p.lines.slice(0, 5).map(x => '<span>' + logo(x.app) + one(x.line) + '</span>').join('') + '</div></div></div>';
  }
  function foot(o) {
    dock.innerHTML = (o.proof ? '<p class="proof in">' + o.proof + '</p>' : '') +
      (o.cta ? '<div class="acts' + (o.wait ? ' hide' : '') + '">' + (o.alt ? '<button type="button" class="alt" data-act="' + o.altAct + '">' + o.alt + '</button>' : '') +
        (o.href ? '<a class="cta" rel="noopener" href="' + esc(o.href) + '">' + o.cta + '</a>' : '<button type="button" class="cta" data-act="' + (o.act || 'next') + '">' + o.cta + icon('next') + '</button>') + '</div>' : '') + (o.fine || '');
  }
  function roll(el, from, end, ms = 650) {
    if (still || calm) { el.textContent = one(end); return; }
    const t0 = performance.now();
    (function f(t) { const k = Math.min(1, Math.max(0, (t - t0) / ms)); el.textContent = one(from + (end - from) * (1 - (1 - k) ** 3)); if (k < 1 && el.isConnected) requestAnimationFrame(f); })(t0);
  }
  const speak = t => { $('say').textContent = t; };
  function counted(p, line) {
    const t = tally(p, line), part = (k, w, c) => t[k] ? '<b class="' + c + '">' + t[k] + '</b> ' + w : '';
    return '<span>Last ' + p.vals.length + ' games</span><span>' + [part('under', 'under', 'u'), part('push', 'on it', ''), part('over', 'over', 'o')].filter(Boolean).join(' · ') + '</span>';
  }

  // ---- 1  Call it
  const tease = p => p === HERO ? ['Make the call.', 'Then see the grade.', 'A real prop from ' + day + '. <span class="nb">Tap Over or Under.</span>'] :
    p.sport === 'nba' ? ['Two more.', 'Trust your gut.', 'Same day, same PrizePicks slip.'] : ['Last one.', 'Counter-Strike 2.', 'Headshots on the first two maps.'];
  const NOUN = {'Receptions': 'catches', '3-pointers made': 'threes', 'Headshots': 'headshots'};
  function ask(p, app) {
    F.p = p; F.app = app; F.line = at(p, app).line;
    root.dataset.lit = ''; clean();
    const what = ' ' + (NOUN[p.stat] || p.stat.toLowerCase());
    field.querySelector('.over small').textContent = Math.floor(F.line) + 1 + ' or more' + what;
    field.querySelector('.under small').textContent = Math.ceil(F.line) - 1 + ' or fewer' + what;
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
    foot({cta: first ? 'Now try another app' : TURN.indexOf(p.sport) < TURN.length - 1 ? 'Last call' : 'See your slip', act: first ? 'next' : 'turn', alt: first && D.genie.length ? icon('spark') + 'Why?' : '', altAct: 'why', wait: !still});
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
    if (p.duel) return (p.hist.l10 ? 'Only <b>' + p.hist.l10[l.side] + ' of the last ' + p.hist.l10.n + '</b> went ' + Side(l.side) + '. ' : '') + 'But nobody on ' + esc(p.opp) + ' lands more headshots.';
    const t = tally(p, l.line), n = p.vals.length;
    return Side(l.side) + ' in <b>' + t[l.side] + ' of the last ' + n + '</b>. Projection <b>' + one(p.proj) + '</b>.';
  }
  function grade(p, l) {
    const el = slip.querySelector('.hide') || slip.querySelector('.row:last-child'), said = S.calls[p.sport], same = said === l.side;
    el.classList.remove('hide');
    if (!still) { el.classList.add('rise'); const m = el.querySelector('.meter'), to_ = m.style.getPropertyValue('--p'); m.style.setProperty('--p', 0); m.offsetWidth; m.style.setProperty('--p', to_); el.querySelector('.g').classList.add('stamp'); roll(el.querySelector('.pc span'), 50, l.p); buzz([0, 260, 14]); }
    root.dataset.lit = l.side; pluck(1500, F.kx.x);
    talk('You said ' + Side(said) + '.', same ? 'So did the grader.' : 'The grader said ' + Side(l.side) + '.', why(p, l));
    const a = dock.querySelector('.acts');
    if (a) { a.classList.remove('hide'); if (!still) a.classList.add('rise'); }
    speak('Grader: ' + Side(l.side) + ' ' + plain(l.line) + ', ' + one(l.p) + '%, ' + (l.g === 'Lean' ? 'Lean' : 'grade ' + l.g));
  }

  // ---- 2  Switch the app
  let nudged = false;
  function apps() {
    const p = HERO;
    F.p = p; F.app = S.app || 'underdog'; F.line = at(p, F.app).line;
    clean(); person(p, F.app);
    rails.innerHTML = steps(p).map(v => '<div class="rail"><span>' + one(v) + '</span><div role="group" aria-label="' + one(v) + '">' + p.lines.filter(l => l.line === v).map(l => '<button type="button" data-act="app" data-id="' + esc(l.app) + '" aria-pressed="' + (l.app === F.app) + '" aria-label="' + esc(appName(l.app)) + ' ' + one(v) + '">' + logo(l.app) + '</button>').join('') + '</div></div>').join('');
    const l = at(p, F.app);
    verdict(p, l.g ? l : top(p), true); slip.firstChild.classList.remove('hide');
    if (!l.g) paint(p, l, 0);
    setKnob('', one(F.line));
    beads.forEach(b => { b.out = 1; });
    mode('zoom');
    tell(p, l, !S.app);
    foot({cta: 'Build a slip', alt: D.genie.length ? icon('spark') + 'Why?' : '', altAct: 'why'});
    if (!S.app && !still) wait(3400, () => { nudged = true; app('prizepicks', true); });
  }
  function tell(p, l, start) {
    const t = top(p), side = t.side, name = appName(l.app), gap = Math.abs(t.line - l.line) === .5 ? 'Half a catch' : 'A full catch';
    root.dataset.lit = l.g === 'Lean' ? 'lean' : side;
    if (start) return talk('Same player.', 'Now switch the app.', 'Every app sets its own line. Tap one.');
    if (l.g === 'Lean') return talk(gap + ' lower.', 'The ' + t.g + ' is gone.', esc(name) + ' has ' + plain(l.line) + '. There it is only a Lean.');
    if (l.g) return talk(one(l.line) + ' is the one.', 'That is the ' + l.g + '.', esc(name) + ' has the better line for ' + Side(side) + '.');
    if (l.line === t.line) return talk('Same line here.', 'Same call.', esc(name) + ' has ' + plain(l.line) + ' too.');
    talk(gap + ' lower.', 'Worse for ' + Side(side) + '.', esc(name) + ' has ' + plain(l.line) + '. ' + esc(appName(t.app)) + ' still has ' + plain(t.line) + '.');
  }
  /* The row for the picked app. A book without a grade shows its line and the ten games at that line, never a chance. */
  function paint(p, l, from) {
    const r = slip.querySelector('.row'), t = tally(p, l.line), side = top(p).side, g = r.querySelector('.g'), pc = r.querySelector('.pc');
    r.classList.toggle('nog', !l.g); r.querySelectorAll('.ten i').forEach((d, i) => { d.className = fate(p.vals[i], l.line); });
    r.querySelector('.rn b').textContent = Side(side) + ' ' + one(l.line) + ' ' + p.stat.toLowerCase();
    r.querySelector('.rn small').innerHTML = logo(l.app) + (l.g ? 'on ' + esc(appName(l.app)) : t[side] + ' of ' + p.vals.length + ' went ' + Side(side));
    if (l.g) {
      g.outerHTML = letter(l.g); r.querySelector('.g').classList.add('stamp');
      const was = Number(pc.dataset.v) || from || l.p;
      pc.innerHTML = '<span></span>%'; roll(pc.firstChild, was, l.p, 420); pc.dataset.v = l.p;
      r.querySelector('.meter').style.setProperty('--p', shown(l.p).toFixed(3));
    } else { g.className = 'g L'; g.innerHTML = logo(l.app); pc.textContent = one(l.line); }
  }
  function app(id, auto) {
    if (F.mode !== 'zoom' || (id === F.app && !auto)) return;
    if (!auto) drop();
    const p = F.p, was = at(p, F.app), l = at(p, id), moved = l.line - F.line;
    F.app = id; F.line = l.line; if (!auto) { S.app = id; store(); } buzz(8);
    rails.querySelectorAll('button').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.id === id)));
    setKnob('', one(l.line)); place(); pluck(moved ? moved * -2400 : 900, F.W * .55);
    who.querySelector('.who-r small').innerHTML = logo(id) + esc(appName(id));
    tell(p, l);
    paint(p, l, was.p);
    speak(appName(id) + ' ' + plain(l.line) + (l.g ? ': ' + one(l.p) + '%, ' + l.g : ''));
    if (!pinged && moved) { pinged = true; bell(1900, notify); }
  }
  let pinged = false, ringing = 0;
  function bell(ms, f) { clearTimeout(ringing); ringing = setTimeout(f, ms); }          // the alert keeps its own time: a tap elsewhere neither loses it nor leaves it hanging
  function notify() {
    const l = HERO.lines.find(x => x.app === 'underdog' && x.from);
    if (!l || S.step !== 1) return;
    if (root.dataset.sheet === 'on') return bell(1500, notify);
    ping.innerHTML = '<img src="' + MARK + '" alt="" width="34" height="34"><div><b>' + esc(last(HERO)) + ' moved on ' + esc(appName(l.app)) + '</b><small>Line alert: ' + esc(HERO.stat.toLowerCase()) + ' ' + one(l.from) + ' to ' + one(l.line) + '</small></div>';
    ping.classList.add('on'); bell(5200, unping);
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
  function panel(n) {                                      // the slip so far, under the prop that is being called
    if (!slip.querySelector('.phead')) slip.innerHTML = '<div class="panel"><div class="phead"></div><div class="rows"></div></div>';
    slip.querySelector('.phead').innerHTML = logo(APP) + '<b>Your slip</b><span>' + (n + 1) + ' of ' + (TURN.length + 1) + '</span>';
    return slip.querySelector('.rows');
  }
  function hang(rows, app, text, low, cls) {               // the finished slip hangs from the line, and the line's tag names it
    slip.innerHTML = '<div class="panel"><div class="rows">' + rows.map(([q, l], i) => row(q, l, {i, cls: still ? '' : cls || ''})).join('') + '</div></div>';
    F.dots = rows.length; F.low = low; setKnob(app, text); mode('strip');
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
    const fixed = S.k > TURN.length + 1, rows = mine(), old = rects();
    if (fixed && D.swap) rows[0] = [D.swap, D.swap.lines[0]];
    stage('slip'); clean(); root.dataset.lit = 'calm';
    hang(rows, APP, rows.length + ' picks', fixed ? -1 : 0, 'deal'); travel(old); pluck(900, F.W * .6);
    if (fixed) return mended();
    const same = rows.filter(([q, l]) => S.calls[q.sport] === l.side).length;
    talk('One pick is weak.', 'The grade shows it.', 'You and the grader agreed on <span class="nb">' + same + ' of ' + rows.length + '.</span> ' + esc(last(HERO)) + ' at ' + plain(at(HERO, APP).line) + ' is only a Lean.');
    more.innerHTML = D.swap ? '<div class="build rise"><h2>Best replacement</h2><p>The top open NFL, NBA or CS2 pick on PrizePicks.</p><div class="panel">' + row(D.swap, D.swap.lines[0]) + '<p class="why">' + proof(D.swap) + '</p></div></div>' : '';
    foot(D.swap ? {cta: 'Swap it in', act: 'swap'} : {cta: 'See the whole board'});
    wait(650, () => { const r = slip.querySelector('.row'); if (r) r.classList.add('weak'); });
  }
  const proof = p => { const l = p.lines[0], h = p.hist.l10; return 'Projection <b>' + one(p.proj) + '</b>' + (h && h.n >= 10 ? ' · ' + Side(l.side) + ' in <b>' + h[l.side] + ' of the last ' + h.n + '</b>' : ''); };
  function mended() {
    talk('Swapped.', 'No Leans left.', 'Every pick is a B now. <span class="nb">Auto-Build</span> does it in one tap.');
    foot({cta: 'See the whole board'});
    more.innerHTML = '<div class="build rise"><h2>Let it build one</h2><p id="built">' + (['Two', 'Three', 'Four', 'Five', 'Six', 'Seven'][D.modes.length - 2] || D.modes.length) + ' ways to build. None of them puts a Lean on a slip.</p><div class="modes" role="group" aria-label="Ways to build">' + D.modes.map(m => '<button type="button" class="chip" data-act="mode" data-id="' + m.id + '" aria-pressed="' + (m.id === S.mode) + '">' + icon('', m.icon) + esc(m.name) + '</button>').join('') + '</div></div>';
    if (S.mode) build(S.mode, true);
  }
  function swap() {
    const r = slip.querySelector('.row'), n = more.querySelector('.panel'), from = n && n.getBoundingClientRect();
    if (!r || !D.swap || S.k > TURN.length + 1) return;
    drop(); S.k = TURN.length + 2; store(); buzz(8);
    r.classList.add('out'); if (n) n.classList.add('gone');
    wait(200, () => {                                      // the replacement travels up into the empty place
      r.outerHTML = row(D.swap, D.swap.lines[0]);
      const now = slip.querySelector('.row'), b = now.getBoundingClientRect();
      if (from && now.animate && !still) { now.classList.add('lift'); now.animate([{transform: 'translate(' + (from.left - b.left) + 'px,' + (from.top - b.top) + 'px)'}, {transform: 'none'}], {duration: 520, easing: 'cubic-bezier(.3,1.25,.5,1)'}).onfinish = () => now.classList.remove('lift'); }
      F.low = -1; place(); pluck(-1300, F.W * .7); buzz(14); mended();
    });
  }
  function build(id, quiet) {
    const m = D.modes.find(x => x.id === id);
    if (!m) return;
    S.mode = id; store();
    more.querySelectorAll('.chip').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.id === id)));
    const say = $('built');
    if (!m.legs.length) { say.textContent = m.description; return; }
    hang(m.legs.map(l => [l, l]), m.app, m.name, -1, quiet ? '' : 'deal');
    if (!quiet) pluck(1300, F.W * .7);
    say.innerHTML = '<b>' + many(m.seen) + '</b> lines checked, <b>' + many(m.fit) + '</b> good enough. ' + esc(m.why[0] ? m.why[0] + ' They can also miss together.' : m.description);
    if (!quiet) speak(m.name + ': ' + m.legs.map(l => l.name + ' ' + Side(l.side) + ' ' + l.line).join(', '));
  }

  // ---- 4  The board
  function board() {
    const old = rects();
    stage('board'); clean(); root.dataset.lit = 'calm'; F.dots = 10; F.low = -1; setKnob('', day); mode('strip');
    const n = Object.keys(S.calls).length, total = Object.values(D.counts).reduce((t, c) => t + c.graded, 0);
    talk(n ? 'You made ' + n + ' call' + (n > 1 ? 's.' : '.') : 'One prop down.', 'The grader made ' + many(total) + '.', 'NFL, NBA and CS2, all on one morning. Tap any row.');
    const order = ['all', ...Object.keys(D.counts)];
    slip.innerHTML = '<div class="sports" role="group" aria-label="Sports">' + order.map(s => '<button type="button" class="chip" data-act="sport" data-id="' + s + '" aria-pressed="' + (s === S.sport) + '">' + (s === 'all' ? 'All' : SPORT[s] || s) + '</button>').join('') + '</div><div class="panel"><div class="scroll"><div class="rows"></div></div></div>';
    list();
    travel(old); pluck(900, F.W * .6);
    foot({cta: Last.enter});
  }
  function list() {
    const rows = D.board.filter(p => S.sport === 'all' || p.sport === S.sport), box = slip.querySelector('.rows');
    box.innerHTML = rows.length ? rows.map((p, i) => row(p, p.lines.find(l => l.app === p.app), {fold: true, i: Math.min(i, 9), cls: still ? '' : 'deal'})).join('') + '<p class="none"><b>Also on the live board, in season</b>' + D.sports.filter(s => !D.counts[s]).map(s => esc(SPORT[s] || s)).join(', ') + '</p>' : '';
    slip.querySelector('.scroll').scrollTop = 0;
  }

  // ---- moving between the steps
  function stage(s) { root.dataset.stage = s; }
  const STEPS = [
    () => { stage('field'); ask(HERO, 'underdog'); if (S.calls.nfl && still) result(HERO, at(HERO, 'underdog')); },
    () => { stage('field'); apps(); }, turn, board,
    () => { stage('last'); clean(); root.dataset.lit = 'calm'; Last.show(); }];
  function show(quiet) {
    drop(); unping(); shut();
    still = calm || Boolean(quiet);
    if (still) root.classList.add('still');
    root.dataset.scene = String(S.step);
    $('prog').style.setProperty('--at', S.step / LAST);
    $('prog').setAttribute('aria-label', 'Step ' + (S.step + 1) + ' of ' + (LAST + 1));
    STEPS[S.step]();
    if (quiet) { if (raf) cancelAnimationFrame(raf); raf = 0; draw(); requestAnimationFrame(() => requestAnimationFrame(() => root.classList.remove('still'))); }
    still = calm;
  }
  function go(n) {
    if (n === S.step || n < 0 || n > LAST) return;
    store();
    if (n === 2 && S.k > TURN.length + 2) S.k = 1;
    S.step = n;
    history.pushState({pgTour: JSON.parse(JSON.stringify(S)), inside: true}, '');
    show();
    h1.focus({preventScroll: true});
  }
  addEventListener('popstate', e => { const s = e.state && e.state.pgTour; if (s) Object.assign(S, s); else S.step = 0; show(true); });

  // ---- Genie: the member app's own answers about this line
  let opener = null;
  function ask_(i) {
    sheet.querySelector('.talk').innerHTML = '<p class="me">' + esc(D.genie[i][0]) + '</p><p class="it">' + esc(D.genie[i][1]) + '</p>';
    sheet.querySelectorAll('.asks button').forEach((b, k) => b.setAttribute('aria-pressed', String(k === i)));
  }
  function openSheet() {
    drop(); opener = document.activeElement;
    sheet.innerHTML = '<div class="grab"></div><h2>' + icon('spark') + 'Ask Genie about this line</h2><div class="talk" aria-live="polite"></div><div class="asks">' + D.genie.map((g, i) => '<button type="button" class="chip" data-act="genie" data-id="' + i + '">' + esc(g[0]) + '</button>').join('') + '</div>';
    ask_(1 % D.genie.length); sheet.inert = false; root.dataset.sheet = 'on'; sheet.style.removeProperty('--dy');
    sheet.querySelector('.asks button').focus({preventScroll: true});
  }
  function shut() { if (root.dataset.sheet !== 'on') return; root.dataset.sheet = ''; sheet.inert = true; sheet.style.removeProperty('transition'); sheet.style.removeProperty('--dy'); if (opener && opener.isConnected) opener.focus({preventScroll: true}); }

  // ---- taps, and the tag that can be pulled off the line
  const ACT = {
    next() { go(S.step + 1); }, skip() { go(LAST); }, call, app: id => app(id), why: openSheet, shut, swap,
    back() { if (history.state && history.state.inside) history.back(); else go(S.step - 1); },
    turn() { S.k++; store(); show(); h1.focus({preventScroll: true}); },
    mode: id => { drop(); build(id); buzz(8); },
    genie: id => ask_(Number(id)),
    sport(id, b) { S.sport = id; store(); slip.querySelectorAll('.sports .chip').forEach(x => x.setAttribute('aria-pressed', String(x === b))); b.scrollIntoView({behavior: calm ? 'auto' : 'smooth', inline: 'center', block: 'nearest'}); list(); },
    open(_, b) { const r = b.closest('.row'), on = r.classList.toggle('open'); b.setAttribute('aria-expanded', String(on)); slip.querySelectorAll('.row.open').forEach(x => { if (x !== r) { x.classList.remove('open'); x.querySelector('.rmain').setAttribute('aria-expanded', 'false'); } }); }};
  let swallow = 0;
  root.addEventListener('click', e => {
    if (performance.now() < swallow) return;               // the click a mouse sends after a pull is not a tap
    const b = e.target.closest('[data-act]');
    if (!b) { if (queue.length && S.step !== 1 && F.mode !== 'ask' && !e.target.closest('a')) hurry(); return; }
    const f = ACT[b.dataset.act] || Last.acts[b.dataset.act];
    if (f) f(b.dataset.id, b);
  });
  field.addEventListener('pointerdown', e => { if (F.mode === 'ask' && e.isPrimary) drag = {y: e.clientY, x: e.clientX, d: 0, id: e.pointerId, on: false}; });
  addEventListener('pointermove', e => {
    if (!drag || e.pointerId !== drag.id) return;
    const d = e.clientY - drag.y;
    if (!drag.on) { if (Math.abs(d) < 6) return; drag.on = true; F.bx = F.W / 2; try { field.setPointerCapture(drag.id); } catch (x) { /* gone */ } }
    const max = F.H * .36, soft = Math.sign(d) * max * (1 - Math.exp(-Math.abs(d) / max));
    drag.d = soft; F.b.x = F.b.to = soft; F.b.v = 0; field.dataset.lean = Math.abs(soft) > 30 ? soft < 0 ? 'over' : 'under' : '';
    root.dataset.lit = field.dataset.lean; draw();
  });
  function letGo(e) {
    if (!drag || e.pointerId !== drag.id) return;
    const g = drag; drag = null;
    if (!g.on) return;
    swallow = performance.now() + 400; F.b.to = 0; moving.add(F.b); wake();
    if (e.type === 'pointerup' && Math.abs(g.d) > 30) call(g.d < 0 ? 'over' : 'under'); else { field.dataset.lean = ''; root.dataset.lit = ''; }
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

  Last.start({S, D, F, esc, icon, logo, appName, talk, foot, mode, place, setKnob, pluck, field, rails, more, store, calm, MARK, SPORT, SHOW: go});
  history.replaceState({pgTour: JSON.parse(JSON.stringify(S)), inside: Boolean(history.state && history.state.inside)}, '');
  show(true);                                              // the first picture is the finished one; on a first visit the line is then drawn out from its middle
  if (!saved && !calm) { const all = [F.x0, F.x1, ...beads.map(b => b.x)]; all.forEach(s => { s.x = F.W / 2; moving.add(s); }); draw(); wake(); }
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(() => place());
  const strip = new Image();
  strip.onload = () => root.style.setProperty('--strip', 'url("' + D.strip + '")');
  requestAnimationFrame(() => setTimeout(() => { strip.src = D.strip; }, 0));
})();
