/* my-sports-1223 (SCOUT_MY_SPORTS): "choose what sports they want to see first instead of having to keep swiping left" (owner 2026-12-23).
     1. the sheet behind the board's "9 sports" button gets one button more: Choose my sports
     2. its own sheet: a tap follows a sport (the order of the taps is the order), up and down change it, Save
     3. one small question on a member's first plain visit (SCOUT_MY_SPORTS_ASK), gone for good after an answer or Skip
   The choice itself, the row and the other pickers are the hub's (upgrade-hub.js, window.GraderMySports). */
(function () {
  'use strict';
  var W = window, D = document, V = W.ScoutV3;
  if (!V) return;
  var esc = V.esc, NAMES = {nba: 'NBA', wnba: 'WNBA', cbb: 'College basketball', nfl: 'NFL', cfb: 'College football', mlb: 'MLB', nhl: 'NHL', soccer: 'Soccer', tennis: 'Tennis',
    cs2: 'CS2', lol: 'LoL', valorant: 'Valorant', dota: 'Dota 2', cod: 'CoD'};
  var dlg = null, draft = [], from = null, bar = null, asking = false;
  function M() { var m = W.GraderMySports; return m && m.on() ? m : null; }
  function name(s) { return NAMES[s] || M().label(s) || s.toUpperCase(); }
  function icon(d) { return '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="' + d + '"/></svg>'; }

  /* ---------------------------------------------------------------- 1. the way in */
  D.addEventListener('click', function (e) {
    if (!e.target.closest || !e.target.closest('.rx-sport-list') || !M()) return;
    setTimeout(function () {
      var box = D.querySelector('dialog.rx-sheet[data-kind="sports"][open]'), foot = box && box.querySelector('footer');
      if (!foot || foot.querySelector('.my-open')) return;
      var b = D.createElement('button');
      b.type = 'button'; b.className = 'rx-primary my-open'; b.textContent = M().get().v.length ? 'Change my sports' : 'Choose my sports';
      b.addEventListener('click', function () { box.close(); open(D.querySelector('.rx-sport-list')); });
      foot.appendChild(b);
    }, 0);
  });

  /* ---------------------------------------------------------------- 2. the sheet */
  function row(s, i) {
    var on = i >= 0, n = esc(name(s)), id = ' data-id="' + esc(s) + '"';
    return '<li>' + '<button type="button" class="my-pick" data-my="pick"' + id + ' aria-pressed="' + on + '"><i>' + (on ? i + 1 : icon('M12 6v12M6 12h12')) + '</i><b>' + n + '</b>' +
      (M().quiet(s) ? '<small>No lines right now</small>' : '') + '</button>' +
      (on && draft.length > 1 ? '<button type="button" class="my-move" data-my="up"' + id + ' aria-label="Move ' + n + ' up"' + (i ? '' : ' disabled') + '>' + icon('M6 15l6-6 6 6') + '</button>' +
        '<button type="button" class="my-move" data-my="down"' + id + ' aria-label="Move ' + n + ' down"' + (i < draft.length - 1 ? '' : ' disabled') + '>' + icon('M6 9l6 6 6-6') + '</button>' : '') + '</li>';
  }
  function paint() {
    var rest = M().all().filter(function (s) { return draft.indexOf(s) < 0; }), at = D.activeElement, act = at && dlg.contains(at) ? [at.dataset.my, at.dataset.id] : null;
    dlg.querySelector('.my-list').innerHTML = (draft.length ? '<ol aria-label="My sports">' + draft.map(row).join('') + '</ol>' : '') +
      (rest.length ? (draft.length ? '<h3>More sports</h3>' : '') + '<ul aria-label="' + (draft.length ? 'More sports' : 'Sports') + '">' + rest.map(function (s) { return row(s, -1); }).join('') + '</ul>' : '');
    dlg.querySelector('[data-my="save"]').disabled = !draft.length && !M().get().v.length;
    dlg.querySelector('[data-my="clear"]').hidden = !draft.length;
    if (!act || !act[0]) return;
    var q = function (a) { return dlg.querySelector('[data-my="' + a + '"][data-id="' + act[1] + '"]:not(:disabled)'); }, to = act[1] ? q(act[0]) || q('pick') : dlg.querySelector('[data-my="' + act[0] + '"]:not([hidden])');
    if (to) to.focus({preventScroll: true});
  }
  function build() {
    dlg = D.createElement('dialog');
    dlg.className = 'rx-sheet u-dialog my-sheet'; dlg.setAttribute('aria-labelledby', 'my-title');
    dlg.innerHTML = '<div class="rx-x"><button type="button" data-my="close" aria-label="Close">' + icon('M6 6l12 12M18 6L6 18') + '</button></div><div class="rx-inner"><h2 id="my-title">My sports</h2>' +
      '<p>Tap the sports you follow. The first one opens first.</p><div class="my-list"></div></div>' +
      '<footer><button type="button" data-my="clear">Clear</button><button type="button" class="rx-primary" data-my="save">Save</button></footer>';
    dlg.addEventListener('click', function (e) {
      if (e.target === dlg) { dlg.close(); return; }
      var b = e.target.closest('[data-my]'), s = b && b.dataset.id, i = draft.indexOf(s);
      if (!b || !M()) return;
      switch (b.dataset.my) {
        case 'close': dlg.close(); return;
        case 'pick': if (i < 0) draft.push(s); else draft.splice(i, 1); break;
        case 'up': if (i > 0) draft.splice(i - 1, 0, draft.splice(i, 1)[0]); break;
        case 'down': if (i > -1) draft.splice(i + 1, 0, draft.splice(i, 1)[0]); break;
        case 'clear': draft = []; break;
        case 'save':
          asking = false; dlg.close(); done();
          M().save(draft);
          M().say(draft.length ? 'Saved. ' + name(draft[0]) + ' comes first.' : 'Saved. Your board shows every sport.');
          return;
      }
      paint();
    });
    dlg.addEventListener('close', function () {
      if (asking) skip();                                   /* opened by the question and closed without a choice: that is Skip */
      if (from && from.isConnected && from.getClientRects().length) from.focus({preventScroll: true}); from = null; });
    D.body.appendChild(dlg);
  }
  function open(back) {
    if (!M()) return;
    if (!dlg) build();
    draft = M().get().v; from = back || null;
    paint();
    if (!dlg.open) dlg.showModal();
    dlg.querySelector('.rx-inner').scrollTop = 0;
  }

  /* ---------------------------------------------------------------- 3. the question */
  function done() { if (bar) { bar.remove(); bar = null; } }
  function skip() { asking = false; done(); var m = M(); if (m && !m.get().at) m.save([]); }
  function typing(n) { return !!(n && n.matches && n.matches('textarea,select,input:not([type=checkbox]):not([type=radio]):not([type=range]):not([type=button])')); }
  /* it steps aside while somebody types, and once they went on (a card, another page, a sport) it does not come back on this visit */
  D.addEventListener('focusin', function (e) { if (bar) bar.hidden = typing(e.target); });
  D.addEventListener('focusout', function (e) { if (bar) bar.hidden = typing(e.relatedTarget); });
  D.addEventListener('click', function (e) {
    if (!bar || bar.contains(e.target)) return;
    var sport = !!(e.target.closest && e.target.closest('#hub-sports [data-id]'));
    setTimeout(function () { if (bar && (sport || M() && M().busy())) done(); }, 0);
  }, true);
  function seen(k) { try { return localStorage.getItem(k); } catch (e) { return '1'; } }      /* storage blocked: it could not be kept, so nothing is asked */
  function asked(m) { return seen('scout-my-sports-asked') || seen('scout-my-sports-asked:' + m.member); }      /* per member: a phone can have two (the first key: before Dec 24) */
  function ask() {
    var end = Date.now() + 40000;
    (function tick() {
      var m = M(), root = D.documentElement;
      /* the tour marks itself seen when it starts: the question waits until it is over */
      if (root.classList.contains('sc-tour-on')) { end = Date.now() + 40000; setTimeout(tick, 1000); return; }
      if (Date.now() > end || !m || !m.ask || !m.openedPlain() || root.hasAttribute('data-pg-setup-complete') || asked(m)) return;
      /* a new member's first visit is the tour's */
      if (W.GraderMe && seen('scout-tour-v1') === null || typing(D.activeElement)) { setTimeout(tick, 500); return; }
      if (!m.ready() || m.busy() || D.hidden || D.querySelector('dialog[open],#pg-ra,#u-session') || !D.querySelector('#hub-rows>tr[data-record]')) { setTimeout(tick, 500); return; }
      if (m.get().at || m.all().length < 3) return;
      try { localStorage.setItem('scout-my-sports-asked:' + m.member, '1'); } catch (e) { return; }
      bar = D.createElement('div');
      bar.className = 'my-ask'; bar.setAttribute('role', 'region'); bar.setAttribute('aria-label', 'Pick your sports');
      bar.innerHTML = '<p><b>Pick your sports</b><span>They come first on your board.</span></p><button type="button" data-a="skip">Skip</button><button type="button" data-a="go">Choose</button>';
      bar.addEventListener('click', function (e) {
        var b = e.target.closest('button');
        if (!b || !M()) return;
        if (b.dataset.a === 'go') { asking = true; open(D.querySelector('.rx-sport-list')); } else skip();
      });
      D.getElementById('u-hub').appendChild(bar);
    })();
  }

  /* the Moneylines row is drawn by its own page part: the same order there */
  D.addEventListener('scout:my-sports', function () {
    var box = D.querySelector('.v3x-pills'), m = M(); if (!box || !m) return;
    var all = [].slice.call(box.querySelectorAll('[data-v3x-sport]')), key = function (n) { return n.dataset.v3xSport; };
    m.order(all.filter(function (n) { return key(n) !== 'all'; }), key).forEach(function (n) { box.appendChild(n); });
  });
  V.onHub(function () { setTimeout(ask, 1500); });
})();
