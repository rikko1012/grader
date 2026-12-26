/* App-only player stories. No creative claim is rendered without its own
   athlete, period, history and exact source offer. The rest of the tour
   still works if an athlete or a supported book drops out of the replay. */
window.pgCover = function(t) {
  'use strict';
  const {D, S, root, P, esc, logo, icon, one, Side, appName} = t;
  const cover = root.querySelector('#cover');
  const unavailable = () => { cover?.remove(); root.removeAttribute('data-cover'); };
  if (!cover) return unavailable();
  const offer = (k,b) => P[k]?.lines?.find(l => l.app === b && l.g && l.p > 0 && l.p < 100 && Number.isFinite(l.p) && Number.isFinite(l.line) && l.line > 0);
  const kyrie = P.nba, k = offer('nba','prizepicks');
  if (!D.covers?.nba || kyrie?.stat !== '3-pointers made' || k?.g !== 'B' || k.side !== 'under' ||
      !Number.isFinite(kyrie.proj) || kyrie.proj >= k.line || kyrie.vals?.length !== 10 || !kyrie.vals.every(Number.isInteger) ||
      kyrie.vals.some(v => v < 0)) return unavailable();
  // Count consecutive results from the newest game. A push ends the run.
  let streak = 0;
  for (let i = kyrie.vals.length - 1; i >= 0 && kyrie.vals[i] < k.line; --i) streak++;
  if (streak < 5) return unavailable();
  const run = ['Five','Six','Seven','Eight','Nine','Ten'][streak - 5] + ' straight unders.';
  const windows = [...new Set([5,streak,10])];
  S.nbaWindow = windows.includes(t.saved?.nbaWindow) ? t.saved.nbaWindow : 10;
  const high = offer('nfl','underdog'), low = offer('nfl','prizepicks');
  const headshots = offer('cs2','prizepicks'), duel = P.cs2?.duel;
  const chapters = ['nba'];
  if (D.covers.nfl && P.nfl?.stat === 'Receptions' && high && low && high.side === 'under' &&
      low.side === high.side && high.line - low.line === .5 && high.g !== low.g &&
      Number.isFinite(P.nfl.proj) && P.nfl.vals?.length === 10 && Number.isInteger(low.line) &&
      P.nfl.vals.every(Number.isInteger) && P.nfl.vals.includes(low.line)) chapters.push('nfl');
  if (D.covers.cs2 && headshots && P.cs2.stat === 'Headshots' && duel?.rivals?.length === 5 &&
      duel.rivals.every(r => Number.isFinite(r[2]) && r[2] >= 0) && Number.isFinite(duel.me) && duel.me > 0) chapters.push('cs2');
  root.querySelector('.left').insertAdjacentHTML('beforeend','<button type="button" class="back-poster" data-act="poster">' +
    icon('', '<path d="m15 6-6 6 6 6"/>') + 'Back to players</button>');
  const get = q => cover.querySelector(q);
  const arrow = icon('', '<path d="m9 6 6 6-6 6"/>');
  const stat = {nba:'3-pointers',nfl:'Receptions',cs2:'Headshots'};
  // Preserve the studied offer all the way to the replay. A partial match,
  // even on the same athlete, is not evidence for this line.
  Last.studiedLeg = (build,leg) => build.app === k.app &&
    ['sport','name','team','per','stat'].every(key => leg[key] === kyrie[key]) &&
    ['line','side','p','g'].every(key => leg[key] === k[key]) &&
    [' at ',' vs '].some(join => [kyrie.team + join + kyrie.opp, kyrie.opp + join + kyrie.team].includes(leg.match));
  const matched = D.modes.find(m => m.legs.some(leg => Last.studiedLeg(m,leg)));
  const other = offer('cs2','underdog');
  const alternatives = [headshots, other].filter(Boolean);
  const savedBook = history.state?.pgTour?.duelBook;
  S.duelBook = alternatives.some(l => l.app === savedBook) ? savedBook : '';
  const canCompare = chapters.includes('cs2') && other && other.side === headshots.side && other.line !== headshots.line;
  const csLine = () => canCompare && S.duelBook === other.app ? other : headshots;
  const team = () => S.feature;
  const current = () => team() === 'nba' ? k : team() === 'cs2' ? csLine() : S.book === 'prizepicks' ? low : high;
  function statement(sp) {
    if (sp === 'nfl') return ['Same player.', 'Two grades.', 'Compare the lines on Underdog and PrizePicks.'];
    if (sp === 'cs2') return ['How does ' + P.cs2.name, 'stack up?', 'Compare ' + P.cs2.name + ' with the full opposing lineup.'];
    return [run, 'Why a B?', 'Compare the projection with the last 10 games.'];
  }
  const replay = 'Replay';
  function create() {
    const sp = team(), p = P[sp], l = current(), [start, end, sub] = statement(sp);
    // Keep the first response and its buttons in place, including on slow loads.
    get('.inspect')?.remove();
    for (const section of ['.arena','.copy','.editions']) get(section).hidden = false;
    cover.dataset.sport = sp;
    const set = (q, value) => { const el = get(q); if (el.textContent !== value) el.textContent = value; };
    set('.surname small',[t.SPORT[sp],p.role].filter(Boolean).join(' · '));
    if (get('.athlete-name').textContent !== p.name)
      get('.athlete-name').innerHTML = p.name.split(' ').map(w => '<b>' + esc(w) + '</b>').join(' ');
    set('.surname span',p.team + ' vs ' + p.opp);
    get('.sample').setAttribute('aria-label','See the breakdown for ' + p.name + ', ' + Side(l.side) + ' ' +
      one(l.line) + ' ' + p.stat + ', ' + l.g + ', ' + one(l.p) + '% model chance');
    get('.stamp').classList.toggle('compact',l.g.length > 2);
    set('.stamp',l.g);
    set('.subject b',stat[sp]);
    get('.market').innerHTML = logo(l.app) + Side(l.side) + ' ' + one(l.line);
    set('.estimate',sp === 'cs2' ? 'Maps 1, 2' : 'Proj. ' + one(p.proj));
    set('.rightnote b',one(l.p) + '%');
    for (const b of cover.querySelectorAll('[data-act=edition]')) {
      b.hidden = !chapters.includes(b.dataset.id);
      b.setAttribute('aria-pressed',String(b.dataset.id === sp));
    }
    if (get('.hook').textContent !== start + ' ' + end)
      get('.hook').innerHTML = esc(start) + ' <em>' + esc(end) + '</em>';
    get('.storylink').firstChild.nodeValue = sp === 'nba' ? 'Check the numbers' : sp === 'cs2' ? 'View matchup' : 'Compare the grades';
    set('#story-detail',sub);
    const img = get('.athlete');
    if (img.getAttribute('src') !== D.covers[sp]) {
      img.hidden = false;
      get('.arena').classList.remove('no-photo');
      img.src = D.covers[sp];
    }
    const fallback = () => {
      if (!img.naturalWidth && img.isConnected) {
        img.hidden = true;
        img.closest('.arena').classList.add('no-photo');
      }
    };
    img.onerror = fallback;
    if (img.complete) fallback();
    if (S.expanded) open();
  }
  function open() {
    S.expanded = true;
    const sp = team(), p = P[sp], l = current();
    S.study = sp;
    const next = sp === 'nfl' ? 'Move the line' : sp === 'nba' && matched ? 'See Irving in Auto-build' :
      D.board.some(row => row.sport === sp) ? 'Explore the ' + t.SPORT[sp] + ' board' : 'Explore the board';
    t.dock.querySelector('.continue-study').innerHTML = esc(next) + icon('','<path d="M4 12h15m-6-6 6 6-6 6"/>');
    root.setAttribute('data-expanded','');
    get('.arena').hidden = true;
    get('.copy').hidden = true;
    get('.editions').hidden = true;
    get('.inspect')?.remove();
    const cap = '<button class="return" type="button" data-act="closeStudy">' + arrow + 'Back</button>';
    const title = sp === 'cs2' ? '<div class="contest" aria-live="polite"></div>' : '<div class="dossier">' + t.face(p) + '<div><b>' + esc(p.name) + '</b><small>' + esc(p.team) + ' vs ' +
      esc(p.opp) + ' · ' + esc(p.stat) + '</small></div></div>';
    cover.insertAdjacentHTML('beforeend','<div class="inspect">' + cap + '<small class="source">' + t.SPORT[sp] + ' · ' + esc(replay) + '</small>' +
      title + '<div class="research"></div></div>');
    if (sp === 'cs2') {
      const values = [[p.name,p.role,duel.me],...duel.rivals], max = Math.max(...values.map(x => x[2]));
      get('.research').innerHTML = '<h3>' + esc(duel.what) + '</h3><p>' + duel.days + '-day form<span> · Tap a rival</span></p>' +
        '<div class="versus" role="group" aria-label="Compare individual form">' + values.map(([name,role,v],i) => '<div>' +
          (i ? '<button data-act="rival" type="button" data-id="' + (i-1) + '" aria-label="Compare ' + esc(p.name) + ' with ' + esc(name) + '"></button>' : '') +
          t.face({sport:'cs2',name}) + '<span>' +
          esc(name) + '<small>' + esc(role) + '</small></span><i style="--v:' + v / max * 100 + '%"></i><b>' + one(v) +
          '</b></div>').join('') + '</div>';
      if (canCompare) {
        get('.contest').insertAdjacentHTML('afterend','<section class="duel-market" aria-label="Headshots on the first two maps"><small>' +
          esc(p.name) + ' · Maps 1, 2</small><div>' + alternatives.map(v =>
            '<button type="button" data-act="duelBook" data-id="' + esc(v.app) + '" aria-label="' +
            esc(appName(v.app) + ' ' + Side(v.side) + ' ' + one(v.line) + ', ' + one(v.p) + '%, ' + v.g) + '">' +
            logo(v.app) + '<b>' + Side(v.side) + ' ' + one(v.line) + '</b><span>' + esc(v.g) + '</span></button>').join('') + '</div></section>');
        book();
      }
      choose(Number.isInteger(S.rival) && duel.rivals[S.rival] ? S.rival : 0);
    } else data(l, sp === 'nba' && windows.includes(S.nbaWindow) ? S.nbaWindow : 10);
    t.store();
  }
  function book() {
    const l = csLine();
    for (const b of cover.querySelectorAll('[data-act=duelBook]')) b.setAttribute('aria-pressed',String(b.dataset.id === l.app));
    get('.duel-market small').textContent = P.cs2.name + ' · Headshots, Maps 1, 2 · ' + one(l.p) + '% model';
  }
  // The offer at checkout is a recap of the actual study the visitor opened.
  // No selection is carried over to the live member board.
  const recap = Last.recap;
  Last.recap = () => {
    const build = recap();
    if (build || !S.study || S.study !== team() || !chapters.includes(S.study)) return build;
    const p = P[S.study], l = current(), name = esc(p.name);
    const badge = t.letter(l.g);
    const pair = S.study === 'nfl' ? [high,low] : S.study === 'cs2' && canCompare ? [headshots,other] : null;
    const line = x => '<div class="snapshot-offer" ' + (x.app === l.app ? 'data-chosen' : '') + '>' +
        logo(x.app) + '<b>' + esc(appName(x.app)) + '</b><span>' + Side(x.side) + ' ' + one(x.line) +
        '</span><strong>' + one(x.p) + '%</strong>' + t.letter(x.g) + '</div>';
    const intro = '<div class="snapshot-cap">' + t.face(p) + '<div><b>' + name + '</b><small>' +
      esc(stat[S.study]) + ' · ' + (S.study === 'cs2' ? 'Maps 1, 2' : esc(p.team + ' vs ' + p.opp)) + '</small></div><small>Replay</small></div>';
    const details = pair ? pair.map(line).join('') :
      '<div class="snapshot-single">' + logo(l.app) + '<b>' + Side(l.side) + ' ' + one(l.line) +
      '</b><span>Proj. ' + one(p.proj) + '</span><strong>' + one(l.p) + '%</strong>' + badge + '</div>';
    return '<section aria-label="Your grade replay" class="peek recap study-snapshot" data-sport="' + S.study + '">' + intro + details + '</section>';
  };
  function choose(i) {
    const [name,,v] = duel.rivals[i];
    const left = P.cs2.name;
    const line = (n,val) => '<div>' + t.face({sport:'cs2',name:n}) + '<span><b>' + esc(n) + '</b>' + one(val) + '</span></div>';
    // Player rates from the same period, not a record of mutual games.
    const gap = duel.me - v;
    get('.contest').innerHTML = line(left,duel.me) + '<div class="gap"><small>' +
      esc(left) + '</small><b>' + (gap > 0 ? '+' : gap < 0 ? '−' : '') + one(Math.abs(gap)) +
      '</b><small>per map</small></div>' + line(name,v);
    for (const b of cover.querySelectorAll('[data-act=rival]')) b.setAttribute('aria-pressed',String(+b.dataset.id === i));
  }
  function data(l,n = 10) {
    // All ten games keep their position and scale. Only the selected window
    // contributes to the record, slider and spoken counts.
    const p = P[team()], books = team() === 'nfl', start = p.vals.length - n, values = p.vals.slice(start);
    const max = Math.max(books ? high.line : l.line, ...p.vals) * 1.32;
    const hit = values.filter(v => v < l.line).length, ties = values.filter(v => v === l.line).length;
    const record = hit + ' of ' + n + ' below ' + one(l.line) + (ties ? ' · ' + ties + ' tied' : '');
    const options = books ? [high,low].map(b =>
      '<button type="button" data-act="price" data-id="' + b.app + '" aria-pressed="' + (b === l) + '">' + logo(b.app) + esc(appName(b.app)) +
      ' ' + one(b.line) + '</button>') : windows.map(z => '<button type="button" data-act="games" data-id="' + z +
      '" aria-pressed="' + (n === z) + '">' + (z === streak && windows.length === 3 ? 'Streak · ' : 'Last ') + z + '</button>');
    const pct = hit * 100 / n;
    let desc;
    if (!books) {
      desc = 'Under in ' + (Number.isInteger(pct) ? pct : one(pct)) + '% of these games. The ' +
        one(l.p) + '% forecast earns a B. An A starts at 60%.';
    } else if (l === high) {
      desc = low.line + (low.line === 1 ? ' catch is' : ' catches are') + ' under ' + one(high.line) +
        '. Try ' + one(low.line) + ' to see the grade change.';
    } else {
      desc = (ties === 1 ? 'One Under becomes a tie' : ties + ' unders become ties') +
        ' at ' + one(low.line) + '. The grade changes from ' + esc(high.g) + ' to ' + esc(low.g) + '.';
    }
    // Display the saved sports grade. The zoomed scale uses sports/model/grade_policy.py
    // bands, never a new grade from a rounded forecast or an esports threshold.
    const bands = [['Lean',50],['C',53.45],['B',55.59],['A',60]];
    const position = v => (v - 50) / 15 * 100;
    const scale = l.p >= 50 && l.p <= 65 && bands.some(([g,cut],i) =>
      l.g === g && l.p >= cut && (!bands[i+1] || l.p < bands[i+1][1])) ?
      '<div class="grade-scale" role="img" aria-label="' + t.SPORT[team()] + ' forecast ' + one(l.p) + '%, grade ' + esc(l.g) +
      '. Lean below 53.45%. C starts at 53.45%. B starts at 55.59%. A starts at 60%." style="--forecast:' + position(l.p) + '%">' +
      bands.map(([g,cut],i) => '<div' + (g === l.g ? ' class="current"' : '') +
        ' style="width:' + (position(bands[i+1]?.[1] || 65) - position(cut)) + '%">' + g +
        (g === 'A' ? ' <small>60%+</small>' : g === 'B' ? ' <small>55.59%+</small>' : '') + '</div>').join('') + '</div>' : '';
    const column = (v,i) => {
      const idle = i < start;
      const side = v === l.line ? 'tie' : v > l.line ? 'above' : 'below';
      return (idle ? '<em class="history" aria-hidden="true">' : '<span class="game">') +
        '<i style="height:max(3px,' + v/max*100 + '%)" class="' + (idle ? 'past' : side) + '"><b>' +
        v + '</b></i>' + (idle ? '</em>' : '</span>');
    };
    get('.research').innerHTML =
      '<div class="lines" role="group" aria-label="' + (books ? 'Change book' : 'Games to show') + '">' + options.join('') + '</div>' +
      '<div class="form-head"><b>Last ' + n + ' games</b><p class="hint">' +
      icon('', '<path d="M3 12h18M8 7l-5 5 5 5m8-10 5 5-5 5"/>') + 'Slide across the bars</p></div>' +
      '<div class="histogram" role="slider" aria-label="Game history" tabindex="0" aria-valuemin="0" aria-valuemax="' + n +
      '" aria-valuenow="0" aria-valuetext="' + record + '">' + p.vals.map(column).join('') +
      '<div class="rule" style="bottom:' + l.line / max * 100 + '%"><b>' + one(l.line) + '</b></div></div>' +
      '<p class="counts">' + record + '</p>' +
      '<div class="verdict"><div class="model"><span>Projection <b>' + one(p.proj) + '</b></span>' +
      '<span>Model · Under ' + one(l.line) + ' <b>' + one(l.p) + '%</b></span>' + t.letter(l.g) + '</div>' +
      scale + '<p class="whygrade">' + desc + '</p></div>';
    const graph = get('.histogram'), bars = [...graph.querySelectorAll('.game')];
    const select = i => {
      const v = values[i-1];
      const text = !i ? record : 'Game ' + i + ' of ' + n + ' · ' + v + ' · ' +
        (v === l.line ? 'Tie' : v < l.line ? 'Under' : 'Over') + ' ' + one(l.line);
      bars.forEach((el,j) => el.toggleAttribute('data-focus',j === i-1));
      graph.setAttribute('aria-valuenow',i); graph.setAttribute('aria-valuetext',text); get('.counts').textContent = text;
    };
    const hitTest = e => {
      const first = bars[0].getBoundingClientRect();
      const i = Math.floor((e.clientX - first.left) / first.width);
      return i < 0 || i >= n ? 0 : i + 1;
    };
    graph.onpointerdown = e => {
      graph.setPointerCapture(e.pointerId);
      const i = hitTest(e); select(i === +graph.getAttribute('aria-valuenow') ? 0 : i);
    };
    graph.onpointermove = e => { if(graph.hasPointerCapture(e.pointerId)) select(hitTest(e)); };
    graph.onkeydown = e => {
      const pos = +graph.getAttribute('aria-valuenow');
      if(['ArrowLeft','ArrowDown','ArrowUp','ArrowRight','Home','End'].includes(e.key)) {
        e.preventDefault();
        select(e.key === 'Home' ? 0 : e.key === 'End' ? n : Math.max(0,Math.min(n,pos+(['ArrowUp','ArrowRight'].includes(e.key)?1:-1))));
      }
    };
  }
  function show(key,focus) {
    if (!chapters.includes(key)) return;
    S.feature = key; S.expanded = false;
    root.removeAttribute('data-expanded'); t.store(); create();
    if (focus) get(focus).focus({preventScroll:true});
  }
  Last.cover = () => {
    // A sport can disappear between visits, including in older history entries.
    // Return to the default cover without opening a different player's study.
    if (!chapters.includes(S.feature)) {
      S.feature = 'nba'; S.expanded = false; S.study = '';
      if (!S.players) S.coverEntry = false;
      t.store();
    }
    root.toggleAttribute('data-cover', !S.players);
    root.toggleAttribute('data-players', S.players);
    root.toggleAttribute('data-expanded', S.expanded && !S.players);
    if (S.players) return false;
    create(); return true;
  };
  // Study and More are views of the opening step. Keep its cover underneath
  // each of them, while choices within a view replace just its own entry.
  const players = Last.acts.players, back = Last.back;
  let returning = null;
  function enter(more) {
    if (returning || S.step !== -1 || S.in || S.players || S.expanded) return;
    t.store();
    S.coverEntry = true; S.players = more; S.expanded = !more;
    history.pushState({pgTour: S, inside: true}, '');
    if (more) players();
    else { open(); t.buzz(8); get('.return').focus({preventScroll:true}); }
  }
  function focusView(was) {
    const target = S.players ? root.querySelector('.back-poster') :
      get(S.expanded ? '.return' : was.players ? '.hook' : '.sample');
    target?.focus({preventScroll:true});
  }
  Last.back = was => {
    const closed = returning;
    returning = null;
    if (back(was)) return true;  // sign-in has its own focus and slide
    if (S.step !== -1 || S.in) return false;
    if (!S.players && !S.expanded) {
      was = closed || was;
      if (was.step !== -1 || (!was.players && !was.expanded)) return false;
      S.book = was.book; S.rival = was.rival; S.duelBook = was.duelBook; S.study = '';
      if (closed && !was.players && S.feature === was.feature) { t.store(); return true; }
    }
    t.show(true);
    focusView(was);
    return true;
  };
  function closeView() {
    if (returning || S.in || S.step !== -1 || (!S.players && !S.expanded)) return;
    const was = {...S};
    S.players = S.expanded = S.coverEntry = false;
    S.study = '';
    if (was.coverEntry && history.state?.inside && history.length > 1) {
      // Paint and focus immediately. show() also stores the scene, so wait
      // for popstate before saving anything over the entry for Forward.
      returning = was;
      history.back();
      Last.cover();
    } else t.show(true);  // older saved sessions opened in place
    focusView(was);
  }
  Object.assign(Last.acts, {
    carry() {
      if (S.step !== -1 || !S.expanded || S.in || returning) return;
      if (team() === 'nfl') { Last.acts.compare(); return; }
      t.buzz(8);
      if (team() === 'nba' && matched) {
        S.route = 'auto'; S.mode = matched.id; S.k = t.turns + 2; t.go(2);
      } else {
        S.sport = D.board.some(row => row.sport === team()) ? team() : 'all';
        t.go(3);
      }
    },
    duelBook(id) {
      if (!canCompare || team() !== 'cs2' || !alternatives.some(l => l.app === id)) return;
      S.duelBook = id; book(); t.store(); t.buzz(6);
      t.speak(appName(id) + ', ' + get('.duel-market small').textContent + ', ' + csLine().g);
    },
    edition(id) {
      if (S.feature === id || !chapters.includes(id)) return;
      const dir = Math.sign(chapters.indexOf(id) - chapters.indexOf(team()));
      show(id,'[data-id="' + id + '"]'); settle(22 * dir); t.buzz(8);
    },
    inspect() { enter(false); },
    players() { enter(true); },
    closeStudy: closeView,
    rival(id) {
      if (team() !== 'cs2' || !duel.rivals[Number(id)]) return;
      S.rival = Number(id); choose(S.rival); t.store(); t.buzz(8);
    },
    price(id) {
      if (team() !== 'nfl' || (id !== high.app && id !== low.app)) return;
      S.book = id; data(current()); t.store(); t.buzz(8);
      const b = get('[data-id="' + id + '"]'); b.focus({preventScroll:true});
      t.speak(b.innerText + '. ' + one(current().p) + '% ' + current().g);
    },
    games(id) {
      if (team() !== 'nba' || !windows.includes(Number(id))) return;
      S.nbaWindow = Number(id); data(k,S.nbaWindow); t.store();
      t.buzz(8); get('[data-id="' + id + '"]').focus({preventScroll:true});
      t.speak(get('.counts').textContent);
    },
    poster: closeView
  });
  // The card and its highlight track the finger. Let vertical scrolling and
  // edge gestures cancel the drag without changing the selected sport.
  const stack = get('.arena'), foil = get('.foil');
  const still = matchMedia('(prefers-reduced-motion: reduce)');
  const tilt = dx => 'translateX(' + dx + 'px) rotate(' + dx * .038 + 'deg)';
  let press, travel, shine, swiped = false, tapAfterSwipe = false;
  function settle(dx) {
    travel?.cancel(); shine?.cancel();
    stack.style.transform = foil.style.backgroundPosition = '';
    if (still.matches || !dx) return;
    const timing = {duration:280, easing:'cubic-bezier(.16,.78,.25,1)'};
    travel = stack.animate([{transform:tilt(dx)}, {transform:tilt(0)}],timing);
    shine = foil.animate([{backgroundPosition:(dx > 0 ? '85%' : '15%')}, {backgroundPosition:'50%'}],timing);
  }
  cover.addEventListener('pointerdown', e => {
    tapAfterSwipe = false;
    if (!e.isPrimary || e.button !== 0) {
      if (press) press.nextTap = false;
      return;
    }
    const nextTap = swiped && e.pointerType === 'touch' && e.target.closest('.sample');
    swiped = false;
    press = null;
    if (!stack.contains(e.target) || chapters.length < 2) return;
    settle(0);
    press = {pointerId:e.pointerId, x:e.clientX, y:e.clientY, dx:0, nextTap, start:e.timeStamp};
  });
  cover.addEventListener('pointermove', e => {
    if (press?.pointerId !== e.pointerId) return;
    const dx = e.clientX - press.x;
    if (Math.hypot(dx, e.clientY - press.y) >= 8) press.nextTap = false;
    if (!swiped && Math.abs(dx) < Math.max(8,Math.abs(e.clientY - press.y))) return;
    if (!swiped && stack.hasPointerCapture !== undefined) stack.setPointerCapture(e.pointerId);
    swiped = true;
    if (still.matches) return;
    press.dx = Math.max(-96,Math.min(96,dx * .64));
    stack.style.transform = tilt(press.dx);
    foil.style.backgroundPosition = (50 + press.dx * .45) + '%';
  });
  function cancel(e) {
    if (press?.pointerId !== e.pointerId) return;
    settle(press.dx); press = null;
  }
  cover.addEventListener('pointercancel', cancel);
  // A touch already has implicit capture on the button. Its transfer to the
  // stack also fires lostpointercapture, but does not end the swipe.
  stack.addEventListener('lostpointercapture', e => { if (e.target === stack) cancel(e); });
  cover.addEventListener('pointerup', e => {
    if (press?.pointerId !== e.pointerId) return;
    const delta = press.x - e.clientX;
    if (Math.abs(delta) > Math.max(42,Math.abs(press.y - e.clientY))) {
      swiped = true;
      const dir = Math.sign(delta);
      const index = (chapters.indexOf(team()) + dir + chapters.length) % chapters.length;
      show(chapters[index]); settle(36 * dir); t.buzz(8);
      t.speak(get('.sample').getAttribute('aria-label'));
    } else {
      tapAfterSwipe = press.nextTap && !swiped && e.timeStamp - press.start < 450 &&
        Math.hypot(delta, e.clientY - press.y) < 8 && press.nextTap === e.target.closest('.sample');
      settle(press.dx);
    }
    press = null;
  });
  // After a flick some browsers deliver the next tap without a click.
  // Accept only a separate short, stationary touch on the new card.
  get('.sample').addEventListener('touchend', e => {
    if (!tapAfterSwipe) return;
    tapAfterSwipe = false;
    if (!e.isTrusted || !e.cancelable || e.touches.length) return;
    e.preventDefault();
    enter(false);
  }, {passive:false});
  // A drag can send clicks to both the capture surface and the button.
  // Only a fresh pointerdown begins a tap. Keyboard clicks still work.
  cover.addEventListener('click', e => {
    if (!swiped || !e.detail || !e.target.closest('.arena')) return;
    e.preventDefault(); e.stopPropagation();
  },true);
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') closeView();
  });
};
