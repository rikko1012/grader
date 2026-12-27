/* Questions never leave the replay or persist after the dialog closes. */
window.pgAskTour = t => {
  'use strict';
  const {D,S,P,F,root,slip,esc,face,icon,SPORT,one,Side,appName} = t;
  const closeIcon = icon('', '<path d="m6 6 12 12M18 6 6 18"/>');
  const forward = icon('', '<path d="m9 6 6 6-6 6"/>');
  const gem = root.querySelector('.ask-open svg').outerHTML;
  let current;

  // Only the fixed heading is a handle. Leave taps on Close, the keyboard,
  // nested lists and the sport / question carousels to the system.
  t.sheetPull = d => {
    const bar = d.querySelector(':scope > header');
    if (!bar?.setPointerCapture || !d.animate) return;
    const still = matchMedia('(prefers-reduced-motion: reduce)');
    const move = y => 'translate3d(0,' + y + 'px,0)';
    let held, spring, leaving = false;
    bar.setAttribute('data-pull','');
    function settle(dismiss) {
      const start = held?.pull;
      held = null;
      d.style.transform = '';
      if (!start || !d.open) return;
      leaving = dismiss;
      const done = () => { if (dismiss && d.open) d.close(); };
      if (still.matches) {
        // Keep the modal above the board through the synthetic touch click.
        if (dismiss) requestAnimationFrame(done);
        return;
      }
      spring = d.animate([{transform:move(start)}, {transform:move(dismiss ? d.offsetHeight + 24 : 0)}],
        {duration:dismiss ? 170 : 225, easing:dismiss ? 'cubic-bezier(.28,.66,.5,1)' : 'cubic-bezier(.18,.85,.24,1)'});
      if (dismiss) spring.finished.then(done,done);
    }
    d.addEventListener('click',e => {
      if (leaving) { e.preventDefault(); e.stopImmediatePropagation(); }
    },true);
    bar.addEventListener('pointerdown', e => {
      if (leaving || !d.open || !e.isPrimary || e.button !== 0 || e.target.closest('button,a') ||
          getComputedStyle(bar).touchAction !== 'none') return;
      e.preventDefault(); // A canceled grab should not blur Genie's question field.
      spring?.cancel();
      bar.setPointerCapture(e.pointerId);
      held = {id:e.pointerId,x:e.clientX,y:e.clientY,time:e.timeStamp,pull:0};
    });
    bar.addEventListener('pointermove', e => {
      if (held?.id !== e.pointerId) return;
      const dy = e.clientY - held.y, dx = Math.abs(e.clientX - held.x);
      if (!held.pull && Math.max(dx,Math.abs(dy)) < 8) return;
      if (!held.pull && dy < dx) { held = null; return; }
      held.pull = Math.max(0,dy);
      if (!still.matches) d.style.transform = move(held.pull);
    });
    bar.addEventListener('pointerup', e => {
      if (held?.id !== e.pointerId) return;
      const dy = Math.min(held.pull,e.clientY - held.y);
      settle(dy > Math.min(115,d.clientHeight * .22) ||
        (dy > 48 && dy / Math.max(1,e.timeStamp - held.time) > .65));
    });
    const cancel = e => {
      if (held?.id === e.pointerId && (e.type === 'pointercancel' || e.target === bar)) settle(false);
    };
    bar.addEventListener('pointercancel',cancel);
    bar.addEventListener('lostpointercapture',cancel);
    const background = () => { if (document.hidden && held) settle(false); };
    document.addEventListener('visibilitychange',background);
    d.addEventListener('close',() => document.removeEventListener('visibilitychange',background),{once:true});
  };

  // Native modal focus handling, with enough room for the iPhone keyboard.
  function open(kind, trigger, contents) {
    if (current?.open || S.in || document.hidden || !window.HTMLDialogElement?.prototype.showModal) return;
    const d = current = document.createElement('dialog');
    d.className = 'app-sheet ' + kind;
    d.setAttribute('aria-labelledby',kind + '-title');
    d.innerHTML = contents;
    root.append(d);
    const vv = window.visualViewport;
    const size = () => {
      const h = Math.min(innerHeight,vv?.height || innerHeight);
      d.style.setProperty('--available', h + 'px');
      d.style.setProperty('--lift', Math.max(0,innerHeight-h-(vv?.offsetTop || 0)) + 'px');
      d.toggleAttribute('data-keyboard',innerHeight-h > 115);
    };
    const close = () => d.close();
    const closeOnOutside = e => {
      if (e.target !== d) return;
      const r = d.getBoundingClientRect();
      if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) close();
    };
    d.addEventListener('click', e => {
      e.stopPropagation();
      if (e.target.closest('[data-ask-close],[data-reviews-close],[data-sheet-close]')) close();
      else closeOnOutside(e);
    });
    d.addEventListener('close', () => {
      vv?.removeEventListener('resize',size);
      vv?.removeEventListener('scroll',size);
      removeEventListener('popstate',close);
      removeEventListener('pagehide',close);
      d.remove();
      if (current === d) current = null;
      // A StoreKit quote can replace the plan controls while this sheet is open.
      const back = trigger.isConnected ? trigger : trigger.closest('.plan-try,.plan-footer') &&
        [...root.querySelectorAll('.plan-try,.plan-footer [data-act]')].find(b => b.dataset.act === trigger.dataset.act);
      if (!current && back?.offsetWidth) back.focus({preventScroll:true});
    }, {once:true});
    vv?.addEventListener('resize',size);
    vv?.addEventListener('scroll',size);
    addEventListener('popstate',close);
    addEventListener('pagehide',close);
    size();
    d.showModal();
    t.sheetPull(d);
    t.previewOpened?.();
    d.querySelector('h2')?.focus({preventScroll:true});
    return d;
  }
  t.openPanel = open;
  t.closePanel = () => { if (current?.open) current.close(); };

  Last.acts.tourInfo = (_,trigger) => {
    const content = root.querySelector('#tour-information');
    if (!content || S.step !== -1) return;
    open('tour-info',trigger,'<header><h2 tabindex="-1" id="tour-info-title">About Prop Grader</h2>' +
      '<button type="button" data-sheet-close aria-label="Close information">' + closeIcon + '</button></header>' +
      '<div class="opinions">' + content.innerHTML + '</div>');
  };

  Last.acts.reviews = (_, trigger) => {
    const [score, total, date] = D.store;
    const quotes = D.whop_quotes || [];
    if (!quotes.length && !score) return;
    const rating = score ? '<div class="store-score"><strong>' + esc(score) + '<small> / 5</small></strong>' +
      '<span>' + esc(total) + ' reviews on Whop<small>As of ' + esc(date) + '</small></span></div>' : '';
    open('whop-reviews',trigger,'<header><h2 tabindex="-1" id="whop-reviews-title">Whop reviews</h2>' +
      '<button type="button" data-reviews-close aria-label="Close reviews">' + closeIcon + '</button></header>' +
      '<div class="opinions"><p>From the 1Time Esports store on Whop</p>' + rating +
      quotes.map(q => '<figure><blockquote>“' + esc(q.text) + '”</blockquote><figcaption>' + esc(q.by) + '</figcaption></figure>').join('') +
      '<p>These reviews cover the store, including products outside the app.</p></div>');
  };

  const offered = (p,book) => p && p.lines.find(l => l.app === (book || p.app));
  function context() {
    const sport = S.step === 3 ? S.sport || 'all' : 'all';
    const group = D.board.filter(p => sport === 'all' || p.sport === sport);
    let player, book;
    if (S.step === -1) {
      player = root.hasAttribute('data-cover') && !root.hasAttribute('data-players') ? P[S.feature] : D.door[S.door];
      if (player === P.nfl) book = S.book;
      if (player === P.cs2) book = S.duelBook;
    } else if (S.step === 1) {
      player = t.HERO; book = F.app || S.app;
    } else if (S.step === 3) {
      const rows = [...slip.querySelectorAll('.scroll .rows .row')];
      player = group[rows.findIndex(r => r.classList.contains('open'))];
    } else if (S.step === 2) {
      const mode = D.modes.find(m => m.id === S.mode);
      const index = slip.querySelector('[data-act=leg][aria-expanded=true]')?.dataset.id;
      const leg = mode?.legs[index];
      if (leg) {
        const matches = D.board.filter(p => ['sport','name','team','stat','per'].every(k => p[k] === leg[k]) &&
          [' at ',' vs '].some(v => [p.team + v + p.opp,p.opp + v + p.team].includes(leg.match)) &&
          p.lines.some(l => l.app === mode.app && ['line','side','p','g'].every(k => l[k] === leg[k])));
        if (matches.length === 1) { player = matches[0]; book = mode.app; }
      }
    }
    return {player, line:offered(player,book) || offered(player), sport, group};
  }

  // Only render a game timeline when the source supplied game order. For
  // aggregates we can compare the counts, never the sequence or missing ties.
  function graphic({kind,player:p,line:l,evidence:h}) {
    if (!kind || !l || !p || !Number.isFinite(l.line)) return '';
    const row = (label,value,n,color) => '<div class="ask-track"><div>' + esc(label) + '<b>' + esc(value) +
      '</b></div><i aria-hidden="true"><i style="width:' + n + '%;background:' + color + '"></i></i></div>';
    if (kind === 'projection' && Number.isFinite(p.proj) && p.proj >= 0 && l.line >= 0) {
      const distance = one(Math.abs(p.proj - l.line));
      const gap = +distance === 0 ? 'On the line' : distance + (p.proj < l.line ? ' below the line' : ' above the line');
      const scale = 95 / Math.max(1,p.proj,l.line);
      return '<figure class="ask-proof"><figcaption>' + esc(gap) + '</figcaption>' +
        row('Projection',one(p.proj),scale*p.proj,'#83d0ff') +
        row(appName(l.app) + ' line',one(l.line),scale*l.line,'#f7ba89') + '</figure>';
    }
    if (!h?.n || !['grade','history'].includes(kind)) return '';
    const side = Side(h.side), offer = side + ' ' + one(l.line);
    const past = h.hits + ' of ' + h.n + (h.pushes ? ' · ' + h.pushes + (h.pushes === 1 ? ' tie' : ' ties') : '');
    const color = h.side === 'over' ? '#ffb476' : '#82cfff';
    if (h.values?.length === h.n && h.n <= 10 && h.values.every(v => v >= 0)) {
      const scale = 75 / Math.max(1,l.line,...h.values);
      const columns = h.values.map(v => {
        const c = v === l.line ? '#c8cdd9' : v < l.line ? '#82cfff' : '#ffb476';
        return '<span><i style="height:' + scale*v + '%;background:' + c + '"><b>' + esc(v) + '</b></i></span>';
      }).join('');
      return '<figure class="ask-proof"><figcaption>' + esc(h.period + ' · ' + offer) + '<b>' + esc(past) +
        '</b></figcaption><div class="ask-bars" role="img" aria-label="Oldest to newest, ' + esc(h.values.join(', ')) +
        '"><i style="bottom:' + scale*l.line + '%"></i>' + columns + '</div></figure>';
    }
    return '<figure class="ask-proof"><figcaption>' + esc(offer + ' · ' + p.stat) + '</figcaption>' +
      (h.side === l.side && Number.isFinite(l.p) ? row('Model estimate',one(l.p) + '%',l.p,color) : '') +
      row(h.period + ' results',past,100*h.hits/h.n,'#b9c5d3') + '</figure>';
  }

  Last.acts.question = (_, trigger) => {
    if (S.step === t.LAST && (!trigger?.matches('.plan-try') || trigger.closest('[inert]') || !root.hasAttribute('data-neat'))) return;
    const d = open('ask-replay',trigger,
      '<header><h2 tabindex="-1" id="ask-replay-title">' + gem + 'Ask Genie</h2><span>Replay</span>' +
      '<button type="button" data-ask-close aria-label="Close Ask Genie">' + closeIcon + '</button></header>' +
      '<div class="ask-switch" role="group" aria-label="Ask about">' +
      '<button type="button" data-ask-scope="board"></button><button type="button" data-ask-scope="player"></button></div>' +
      '<div class="ask-log" tabindex="0" role="region" aria-label="Genie response"><p class="ask-said"></p><section class="ask-answer" aria-live="polite" aria-atomic="true"></section></div>' +
      '<div class="ask-ideas" aria-label="Questions to try" role="group"></div>' +
      '<form method="dialog" autocomplete="off"><input type="text" id="ask-query" enterkeyhint="send" maxlength="200" aria-label="Ask about the board or a player" ' +
      'placeholder="Ask about a player or the board"><button type="submit" aria-label="Send question">' +
      icon('', '<path d="M12 20V4m-7 7 7-7 7 7"/>') + '</button></form>');
    if (!d) return;
    const q = sel => d.querySelector(sel);
    const {sport,group,...initial} = context();
    const board = q('[data-ask-scope=board]'), who = q('[data-ask-scope=player]');
    const input = q('#ask-query'), send = q('[type=submit]');
    const selection = {sport,...initial};
    let last = initial.player || group[0] || P.nba, lastLine = initial.line || offered(last), list = [];
    const name = sport === 'all' ? 'Board' : (SPORT[sport] || sport) + ' board';
    board.textContent = name + ' · ' + group.length;
    const intro = () => selection.player ? 'Why this grade?' : 'Top 3 lines on the board';
    function render(question,returnFocus = false) {
      const prompt = question.trim().slice(0,200);
      if (!prompt) return;
      const keyboard = returnFocus || d.querySelector('button:focus-visible');
      const a = window.pgAskReplay(t,selection,prompt);
      if (a.player) {
        if (a.line) selection.line = a.line;
        else if (!samePlayer(selection.player,a.player)) selection.line = offered(a.player);
        last = selection.player = a.player;
        lastLine = selection.line;
      } else if (a.items?.some(i => i.player)) {
        selection.player = selection.line = null;
      }
      const player = selection.player;
      board.setAttribute('aria-pressed',String(!player));
      who.setAttribute('aria-pressed',String(!!player));
      who.innerHTML = last ? face(last) + '<span>' + esc(last.name) + '</span>' : 'Player';
      who.disabled = !last;
      q('.ask-said').textContent = prompt;
      list = a.items || [];
      q('.ask-answer').innerHTML = '<h3 tabindex="-1">' + esc(a.title) + '</h3><p>' + esc(a.text) + '</p>' + graphic(a) +
        (list.length ? '<div class="ask-list">' + list.map((r,i) => {
          const content = '<span><b>' + esc(r.label) + '</b><small>' + esc(r.detail || '') + '</small></span><strong>' + esc(String(r.value)) + '</strong>';
          return r.player ? '<button type="button" data-ask-row="' + i + '">' + face(r.player) + content + forward + '</button>' : '<div>' + content + '</div>';
        }).join('') + '</div>' : '');
      const ideas = (player ? ['Last 10?', 'Compare lines', 'Why this grade?', 'Matchup?', 'Projection?'] :
        [sport === 'all' ? 'Show NBA A grades' : 'Show A grades', 'Which lines moved?', 'Best last 10?', 'Top 3 lines on the board'])
        .filter(s => s.toLowerCase() !== prompt.toLowerCase());
      q('.ask-ideas').innerHTML = ideas.map(s => '<button type="button" data-ask-prompt>' + esc(s) + '</button>').join('');
      q('.ask-ideas').scrollLeft = q('.ask-log').scrollTop = 0;
      input.value = '';
      input.blur();
      send.disabled = true;
      if (keyboard) q('.ask-answer h3').focus({preventScroll:true});
    }
    function samePlayer(a,b) {
      return a && b && ['sport','name','team','opp','stat','per'].every(k => a[k] === b[k]);
    }
    d.addEventListener('click',e => {
      const b = e.target.closest('button');
      if (!b || !d.open) return;
      const row = list[b.dataset.askRow];
      if (row?.player) {
        last = selection.player = row.player;
        lastLine = selection.line = row.line || offered(last);
        render(intro());
      } else if (b.dataset.askScope) {
        const current = b.dataset.askScope === 'player';
        selection.player = current ? last : null;
        selection.line = current ? lastLine : null;
        render(intro());
      } else if (b.hasAttribute('data-ask-prompt')) render(b.textContent);
    });
    input.addEventListener('input',() => { send.disabled = !input.value.trim(); });
    // The preview also runs in a document where form navigation is disabled.
    const ask = e => { e.preventDefault(); render(input.value, e.type === 'keydown'); };
    send.addEventListener('click',ask);
    input.addEventListener('keydown', e => {
      if (e.key === 'Enter' && !e.isComposing && !e.repeat && input.value.trim()) ask(e);
    });
    q('form').addEventListener('submit',ask);
    render(intro());
  };
};
