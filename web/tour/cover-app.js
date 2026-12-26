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
  const high = offer('nfl','underdog'), low = offer('nfl','prizepicks');
  const headshots = offer('cs2','prizepicks'), duel = P.cs2?.duel;
  const chapters = ['nba'];
  if (D.covers.nfl && P.nfl?.stat === 'Receptions' && high && low && high.side === 'under' &&
      low.side === high.side && high.line - low.line === .5 && high.g !== low.g &&
      Number.isFinite(P.nfl.proj) && P.nfl.vals?.length === 10 && Number.isInteger(low.line) &&
      P.nfl.vals.every(Number.isInteger) && P.nfl.vals.includes(low.line)) chapters.push('nfl');
  if (D.covers.cs2 && headshots && P.cs2.stat === 'Headshots' && duel?.rivals?.length === 5 &&
      duel.rivals.every(r => Number.isFinite(r[2]) && r[2] >= 0) && Number.isFinite(duel.me) && duel.me > 0) chapters.push('cs2');
  if (!chapters.includes(S.feature)) S.feature = 'nba';
  root.querySelector('.left').insertAdjacentHTML('beforeend','<button type="button" class="back-poster" data-act="poster">' +
    icon('', '<path d="m15 6-6 6 6 6"/>') + 'Back to players</button>');
  const get = q => cover.querySelector(q);
  const arrow = icon('', '<path d="m9 6 6 6-6 6"/>');
  const stat = {nba:'3-pointers',nfl:'Receptions',cs2:'Headshots'};
  const team = () => S.feature;
  const current = () => team() === 'nba' ? k : team() === 'cs2' ? headshots : S.book === 'prizepicks' ? low : high;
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
      get('.research').innerHTML = '<h3>' + esc(duel.what) + '</h3><p>' + duel.days + '-day form · Tap an opponent</p>' +
        '<div class="versus" role="group" aria-label="Compare individual form">' + values.map(([name,role,v],i) => '<div>' +
          (i ? '<button data-act="rival" type="button" data-id="' + (i-1) + '" aria-label="Compare ' + esc(p.name) + ' with ' + esc(name) + '"></button>' : '') +
          t.face({sport:'cs2',name}) + '<span>' +
          esc(name) + '<small>' + esc(role) + '</small></span><i style="--v:' + v / max * 100 + '%"></i><b>' + one(v) +
          '</b></div>').join('') + '</div>';
      choose(Number.isInteger(S.rival) && duel.rivals[S.rival] ? S.rival : 0);
    } else data(l);
    t.store();
  }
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
    const p = P[team()], values = p.vals.slice(-n), max = Math.max(l.line,...values)*1.32;
    const hit = values.filter(v => v < l.line).length, ties = values.filter(v => v === l.line).length;
    const record = hit + ' of ' + n + ' below ' + one(l.line) + (ties ? ' · ' + ties + ' tied' : '');
    const books = team() === 'nfl';
    const options = books ? [high,low].map(b =>
      '<button type="button" data-act="price" data-id="' + b.app + '" aria-pressed="' + (b === l) + '">' + logo(b.app) + esc(appName(b.app)) +
      ' ' + one(b.line) + '</button>') : windows.map(z => '<button type="button" data-act="games" data-id="' + z +
      '" aria-pressed="' + (n === z) + '">' + (z === streak && windows.length === 3 ? 'Streak · ' : 'Last ') + z + '</button>');
    // Let the visitor see what changes when they switch windows versus switching lines.
    const pct = hit * 100 / n;
    let desc;
    if (!books) {
      desc = 'He went under in ' + (Number.isInteger(pct) ? pct : one(pct)) + '% of these games. The ' +
        one(l.p) + '% forecast earns a B.';
    } else if (l === high) {
      desc = low.line + (low.line === 1 ? ' catch is' : ' catches are') + ' under ' + one(high.line) +
        '. Try ' + one(low.line) + ' to see the grade change.';
    } else {
      desc = (ties === 1 ? 'One Under becomes a tie' : ties + ' unders become ties') +
        ' at ' + one(low.line) + '. The grade changes from ' + esc(high.g) + ' to ' + esc(low.g) + '.';
    }
    get('.research').innerHTML =
      '<div class="lines" role="group" aria-label="' + (books ? 'Change book' : 'Games to show') + '">' + options.join('') + '</div>' +
      '<div class="histogram" role="slider" aria-label="Game history" tabindex="0" aria-valuemin="0" aria-valuemax="' + n +
      '" aria-valuenow="0" aria-valuetext="' + record + '">' +
      values.map(v => '<span><i style="height:max(3px,' + v/max*100 + '%)" class="' + (v === l.line ? 'tie' : v > l.line ? 'above':'') +
       '"><b>' + v + '</b></i></span>').join('') + '<div class="rule" style="bottom:' + l.line / max * 100 + '%"><b>' + one(l.line) + '</b></div></div>' +
      '<p class="counts">' + record + '</p><div class="model"><span>Projection <b>' + one(p.proj) + '</b></span>' +
      '<span>Under ' + one(l.line) + ' <b>' + one(l.p) + '%</b></span>' + t.letter(l.g) + '</div>' +
      '<p class="whygrade">' + desc + '</p>' +
      '<p class="hint">' + icon('', '<path d="M3 12h18M8 7l-5 5 5 5m8-10 5 5-5 5"/>') + 'Slide across the bars to check each game</p>';
    const graph = get('.histogram'), bars = [...graph.querySelectorAll('span')];
    const select = i => {
      const v = values[i-1];
      const text = !i ? record : 'Game ' + i + ' of ' + n + ' · ' + v + ' · ' +
        (v === l.line ? 'Tie' : v < l.line ? 'Under' : 'Over') + ' ' + one(l.line);
      bars.forEach((el,j) => el.toggleAttribute('data-focus',j === i-1));
      graph.setAttribute('aria-valuenow',i); graph.setAttribute('aria-valuetext',text); get('.counts').textContent = text;
    };
    const hitTest = e => Math.max(1,Math.min(n,Math.floor((e.clientX - graph.getBoundingClientRect().left) / bars[0].getBoundingClientRect().width) + 1));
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
      S.book = was.book; S.rival = was.rival;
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
    edition(id) { if (S.feature !== id) { show(id,'[data-id="' + id + '"]'); t.buzz(8); } },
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
      data(k,Number(id)); t.buzz(8); get('[data-id="' + id + '"]').focus({preventScroll:true});
      t.speak(get('.counts').textContent);
    },
    poster: closeView
  });
  let press, swiped = false;
  cover.addEventListener('pointerdown', e => {
    if (!e.isPrimary || e.button !== 0) return;
    swiped = false;
    press = e.target.closest('.arena') && chapters.length > 1 ? e : null;
  });
  cover.addEventListener('pointercancel', e => { if (press?.pointerId === e.pointerId) press = null; });
  cover.addEventListener('pointerup', e => {
    if (press?.pointerId !== e.pointerId) return;
    if (Math.abs(press.clientX - e.clientX) > Math.max(42,Math.abs(press.clientY - e.clientY))) {
      swiped = true;
      const index = (chapters.indexOf(team()) + (press.clientX > e.clientX ? 1 : -1) + chapters.length) % chapters.length;
      show(chapters[index]); t.buzz(8);
    }
    press = null;
  });
  // Chromium can also send a click to the same button when a drag ends.
  // A fresh pointerdown clears this immediately. Keyboard clicks still work.
  cover.addEventListener('click', e => {
    if (!swiped || !e.detail || !e.target.closest('.arena')) return;
    swiped = false; e.preventDefault(); e.stopPropagation();
  },true);
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') closeView();
  });
};
