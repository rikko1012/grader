/* The phone's replay. Move the threshold through the same ten results.
   A stop is an offer on this board. A price or grade always belongs to that offer alone. */
window.pgLineCompare = T => {
  'use strict';
  const {S, F, D, HERO: p, root, field, rails, legend, who, beads, slip, appName, one, logo, esc, to} = T;
  const book = id => p.lines.find(l => l.app === id);
  const high = book('underdog'), low = book('prizepicks');
  if (p !== T.P.nfl || !high?.g || !low?.g || high.side !== 'under' || low.side !== 'under') return;

  const n = p.vals.length;
  const stops = [...new Set(p.lines.map(l => l.line))].sort((a, b) => b - a);
  const offers = stops.map(v => p.lines.filter(l => l.line === v));
  const target = i => offers[i].find(l => l.g) || offers[i][0];
  const tally = line => {
    const under = p.vals.filter(v => v < line).length, ties = p.vals.filter(v => v === line).length;
    return {under, ties, over: n - under - ties};
  };
  const count = (v, word) => v + ' ' + word + (v === 1 ? '' : 's');
  const key = tally(low.line).ties;
  const name = l => appName(l.app) + ' ' + one(l.line);
  const selected = () => book(F.app) || high;

  // The server's Genie answers describe only the original offer. For the other
  // books stick to the same replay's actual results, lines and recorded moves.
  Last.compareGenie = () => {
    const l = S.step === 1 ? selected() : S.step < 0 ? book(S.book) || high : high;
    if (l === high) return [l.app, l.line, D.genie.map(([q, a]) => [q, a.replace('saved projection', 'projection')])];
    const {under, ties, over} = tally(l.line), at = one(l.line);
    const answers = [
      ['What is the projection?', p.name + ' projects for ' + one(p.proj) + ' ' + p.stat.toLowerCase() + ' against a line of ' + at + ' on ' + appName(l.app) + '.'],
      ['How often did this line hit?', under + ' of the last ' + n + ' results went Under ' + at + '. ' + over + ' went Over' + (ties ? ' and ' + ties + ' landed exactly on ' + at : '') + '. ' +
        (l.g ? 'The forecast for Under ' + at + ' was ' + one(l.p) + '% (' + l.g + ').' : 'There’s no grade for this book in the replay.')],
      ['Is there a better line elsewhere?', l.line < high.line ?
        'For Under, ' + name(high) + ' is easier than ' + name(l) + '. A game with ' + low.line + ' catches counts as Under ' + one(high.line) + '.' :
        name(l) + ' matches ' + name(high) + '. These are the highest lines in this comparison.']
    ];
    if (l.from != null) answers.push(['Did this line move?', appName(l.app) + ' moved from ' + one(l.from) + ' to ' + at + '.']);
    return [l.app, l.line, answers];
  };

  // Games stay put when the line moves. Keep the two fives on the exact
  // middle rail. Fan the games outside the range into a row on each side.
  const rows = new Map();
  p.vals.forEach((v, i) => {
    const k = v > stops[0] ? -1 : v < stops[stops.length - 1] ? stops.length : stops.indexOf(v);
    if (!rows.has(k)) rows.set(k, []);
    rows.get(k).push(i);
  });
  for (const row of rows.values()) row.sort((a, b) => p.vals[a] - p.vals[b]);
  let slider, tracks, pitch, first;
  const y = i => first + pitch * i;
  Last.modes.zoom = pad => {
    const {W, H, line, big} = F, bottom = H - 32;
    pitch = Math.max(45, Math.min(116, bottom / (stops.length + .85), (bottom - 122) / (stops.length - 1)));
    first = (bottom - pitch * (stops.length - 1)) / 2;
    const active = y(stops.indexOf(line));
    slider.style.setProperty('--cmp-inset', first + 'px');
    to(F.y, active); to(F.kx, pad + 34); to(F.pr, 0);
    tracks.forEach((el, i) => { el.style.transform = 'translateY(' + y(i) + 'px)'; });
    for (const [k, row] of rows) {
      const inside = k >= 0 && k < stops.length;
      const edge = Math.min(first * .38, first - 41);
      const cy = inside ? y(k) : k < 0 ? edge : bottom - edge;
      const w = Math.min(inside ? 56 : 44, (W - 2 * pad) / row.length, pitch * .88);
      const diameter = Math.min(inside ? 40 : 32, w - (inside ? 11 : 6), inside ? pitch - 9 : Math.max(20, edge * 2 - 8));
      const half = ((row.length - 1) * w + diameter) / 2;
      const cx = inside ? Math.min(W / 2, tracks[k].querySelector('[role=group]').offsetLeft - half - 12) : W / 2;
      const note = tracks[k]?.querySelector('.cmp-note');
      if (note) note.style.left = cx + 'px';
      row.forEach((i, j) => {
        const b = beads[i];
        b.on = 0; b.out = 1; T.look(b, p.vals[i]);
        if (inside) b.el.classList.add('cmp-focus');
        to(b.x, cx + (j - (row.length - 1) / 2) * w);
        to(b.r, cy - active); to(b.s, diameter * 100 / (big ? 36 : 26));
      });
    }
  };

  function describe(l, start) {
    if (start) return T.talk('Move the line.', '', 'Drag to <b>' + one(low.line) + '</b> or tap <b>' + esc(appName(low.app)) + '</b>.<br>Watch ' +
      (key === 2 ? 'both games' : 'the ' + count(key, 'game')) + ' with ' + low.line + ' catches.');
    if (l === low) return T.talk('The ' + high.g + ' is gone.', '', (key === 2 ? 'Both ' + low.line + 's now tie the line.' : low.line + ' catches now tie the line.') +
      ' The chance of Under drops from <b>' + one(high.p) + '%</b> to <b>' + one(low.p) + '%</b>.');
    if (l === high) return T.talk('Back to an ' + high.g + '.', '', 'At <b>' + one(l.line) + '</b>, ' + low.line + ' catches count as Under again. That’s <b>' + tally(l.line).under + ' of ' + n + '</b>.');
    T.talk(l.line === high.line ? 'Same line.' : low.line + ' is now Over.', '', esc(appName(l.app)) + ' lists <b>' + one(l.line) + '</b>. ' +
      (l.line === high.line ? 'That matches ' + esc(appName(high.app)) + '.' : 'The ' + key + ' games with ' + low.line + ' catches move to Over.'));
  }

  function paint(l, start = false) {
    const {under, ties, over} = tally(l.line);
    F.app = l.app; F.line = l.line;
    T.setKnob('', one(l.line));
    who.querySelector('.who-r small').innerHTML = logo(l.app) + esc(appName(l.app));
    slider.setAttribute('aria-valuenow', l.line);
    slider.setAttribute('aria-valuetext', name(l) + (l.g ? ', ' + l.g : ', no grade'));
    tracks.forEach((el, i) => el.toggleAttribute('data-current', stops[i] === l.line));
    const note = rails.querySelector('.cmp-note');
    note.textContent = l.line === low.line ? count(key, 'tie') : (key === 2 ? 'Both' : key) + (l.line > low.line ? ' Under' : ' Over');
    rails.querySelectorAll('button').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.id === l.app)));
    legend.innerHTML = '<span>Last ' + n + ' games</span><span><b class="u">' + under + ' Under</b><b>' + count(ties, 'tie') + '</b><b class="o">' + over + ' Over</b></span>';
    slip.innerHTML = l.g ? T.row(p, l, {big: true, cls: 'big'}) :
      '<div class="row big nog"><div class="rmain"><span class="g L">' + logo(l.app) + '</span><span class="rn"><b>' + esc(name(l)) +
      '</b><small>No grade in this replay</small></span><span class="pc">' + under + '/' + n + '</span><em class="cap">Under</em></div></div>';
    if (l.from != null) slip.querySelector('.rn small').innerHTML = (l.g ? logo(l.app) + 'Moved ' : 'No grade · ') + one(l.from) + ' → ' + one(l.line);
    describe(l, start);
  }

  function choose(l) {
    if (F.mode !== 'zoom' || l.app === F.app || root.dataset.sheet === 'on') return;
    const from = F.line;
    paint(l);
    S.app = l.app; T.store(); T.buzz(8);
    T.pluck((from - l.line) * 850, F.W * .5);
    const {under, ties, over} = tally(l.line);
    T.speak(name(l) + '. ' + under + ' Under, ' + count(ties, 'tie') + ', ' + over + ' Over. ' +
      (l.g ? 'Under ' + one(l.p) + '%, ' + l.g + '.' : 'No grade.'));
  }

  function controls() {
    function follow(e) {
      const i = Math.max(0, Math.min(stops.length - 1, Math.round((e.clientY - drag.top - first) / pitch)));
      if (stops[i] !== F.line) choose(stops[i] === drag.from.line ? drag.from : target(i));
      // Only the wire flexes between detents. The displayed line and its
      // probability always snap together at an actual offer.
      if (!T.calm && e.type === 'pointermove') {
        F.bx = Math.max(30, Math.min(F.W - 30, e.clientX - drag.left));
        F.b.v = 0;
        F.b.x = 16 * Math.tanh((e.clientY - drag.top - y(i)) / 25);
        to(F.b, F.b.x);
      }
    }
    let drag;
    slider.addEventListener('pointerdown', e => {
      if (!e.isPrimary || e.button !== 0) return;
      const {left, top} = field.getBoundingClientRect();
      drag = {id: e.pointerId, left, top, y: e.clientY, moved: false, from: selected()};
      slider.setPointerCapture(e.pointerId);
    });
    slider.addEventListener('pointermove', e => {
      if (drag?.id !== e.pointerId || !drag.moved && Math.abs(e.clientY - drag.y) < 5) return;
      drag.moved = true;
      follow(e);
    });
    const release = e => {
      if (drag?.id !== e.pointerId) return;
      if (e.type === 'pointerup') follow(e); else choose(drag.from);
      if (drag.moved) to(F.b, 0);
      drag = null;
    };
    for (const type of ['pointerup', 'pointercancel', 'lostpointercapture']) slider.addEventListener(type, release);
    slider.addEventListener('keydown', e => {
      const i = stops.indexOf(F.line), last = stops.length - 1;
      const k = {ArrowUp: i - 1, ArrowRight: i - 1, ArrowDown: i + 1, ArrowLeft: i + 1, Home: last, End: 0}[e.key];
      if (k == null) return;
      e.preventDefault();
      if (offers[k] && k !== i) choose(target(k));
    });
    for (const b of rails.querySelectorAll('button')) b.addEventListener('click', e => {
      e.stopPropagation();
      choose(book(b.dataset.id));
    });
  }

  Last.compare = () => {
    const l = book(S.app) || high;
    T.clean(); T.person(p, l.app);
    F.p = p; F.app = l.app; F.line = l.line; root.dataset.lit = '';
    rails.innerHTML = '<div class="cmp-slider" role="slider" aria-label="Receptions line" aria-describedby="legend" aria-orientation="vertical" tabindex="0" aria-valuemin="' +
      stops[stops.length - 1] + '" aria-valuemax="' + stops[0] + '"></div>' +
      offers.map((lines, i) => '<div class="rail cmp-track"><span>' + one(stops[i]) + '</span><div role="group" aria-label="' + one(stops[i]) + '">' +
        lines.map(o => '<button type="button" data-act="app" data-id="' + esc(o.app) + '" aria-label="' + esc(name(o)) + '">' +
          (o.g ? '<b>' + esc(appName(o.app)) + '</b>' : '') + logo(o.app) + '</button>').join('') + '</div>' +
          (stops[i] === low.line ? '<small class="cmp-note" aria-hidden="true"></small>' : '') + '</div>').join('');
    slider = rails.firstElementChild;
    tracks = [...rails.querySelectorAll('.cmp-track')];
    controls();
    T.foot({cta: 'Build a slip', alt: D.genie.length ? T.icon('spark') + 'Why?' : '', altAct: 'why', more: Last.beside?.() || ''});
    field.classList.add('has-legend');
    T.mode('zoom');
    paint(l, !S.app);
  };
};
