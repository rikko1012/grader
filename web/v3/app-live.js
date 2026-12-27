/* app-live.js (app-native-1223): what the installed app remembers and how it stays current. Runs only under html[data-app-feel]
   (ui_v3.APP_MARK: the iPhone app, or a page opened from the home screen). It reads what the page shows and presses the page's own
   controls; it changes no number.
     1. the last sport, app and tab are kept on this phone (app-open.js brings them back)
     2. without a connection the last board stays on screen, one short line above the bottom bar says since when, and it is read again when
        the connection is back
     3. back from the background after more than a minute: fresh lines, and the row being read stays where it is
     4. the keyboard never covers the field it types into, and the bottom bar steps aside while one types
     5. the frame around the page has the colour of the theme
   The first frame (app-first.html, only in the iPhone app's own page) goes when this file, the last of the bundle, has run. */
(function () {
  'use strict';
  var W = window, D = document, root = D.documentElement, V = W.ScoutV3;
  if (!V || !root.hasAttribute('data-app-feel')) return;
  function $(id) { return D.getElementById(id); }

  /* ---------------------------------------------------------------- 1. the last place */
  var PLACE = 'scout-app-place', kept = null, due = 0;
  function pressed(q, a) { var n = D.querySelector(q); return n ? n.getAttribute(a) || '' : ''; }
  function place() {
    var hub = $('u-hub'), tab = pressed('.sc-v3-tabs [data-v3-nav][aria-current="page"]', 'data-v3-nav');
    if (!hub || hub.hidden || !/^(?:board|slips|edge|picks)$/.test(tab)) return null;       /* a page out of More is a visit, not a place to open on */
    var p = {at: tab}, m = /[?&]sport=([a-z0-9]+)/.exec(location.hash);
    if (tab === 'edge') p.at = pressed('.sc-v3-edge [data-v3-edge][aria-current]', 'data-v3-edge') || (/^#\/(ev|arb|books)\b/.exec(location.hash) || [])[1] || 'ev';
    if (tab === 'slips') p.sub = pressed('#hub-studio-section .h-studio-tabs [aria-selected="true"]', 'data-id');
    var on = D.querySelector('#hub-sports [data-id][aria-pressed="true"]');
    p.sport = on ? on.getAttribute('data-id') : m && m[1] || kept && kept.sport || '';
    p.name = on && on.firstChild ? (on.firstChild.nodeValue || '').trim() : kept && kept.sport === p.sport && kept.name || '';
    p.tint = (root.dataset.theme || (W.matchMedia('(prefers-color-scheme:light)').matches ? 'light' : 'dark')) + getComputedStyle(root).getPropertyValue('--sc-accent').trim();
    p.form = !!D.querySelector('#hub-board-section[data-rx-mode="form"]');
    try {
      for (var i = 0; i < sessionStorage.length; i++) {
        var k = sessionStorage.key(i);
        if (/^scout-board-state:/.test(k)) { p.key = k; p.book = (JSON.parse(sessionStorage.getItem(k)) || {}).book || 'all'; }
      }
    } catch (e) { /* storage blocked: the app opens on the board */ }
    return p;
  }
  function keep() {
    clearTimeout(due); due = 0;
    var p = place(), s = p && JSON.stringify(p);
    if (!p || kept && s === JSON.stringify(kept)) return;
    kept = p;
    try { localStorage.setItem(PLACE, s); } catch (e) { /* storage blocked */ }
  }
  function soon() { if (!due) due = setTimeout(keep, 350); }
  V.onHub(function (hub) {
    hub.addEventListener('click', soon);
    [].forEach.call(D.querySelectorAll('.sc-v3-bar,.sc-v3-tabs'), function (n) { n.addEventListener('click', soon); });
    W.addEventListener('hashchange', soon);
    W.addEventListener('popstate', soon);
    W.addEventListener('pagehide', keep);
    back();
  });
  /* what the address cannot say: the Form view is one more press on the board. (A sport that is out of season or an app that lists nothing
     today is the hub's own business: it opens on All.) */
  function back() {
    var p = W.scoutAppPlace;
    W.scoutAppPlace = null;
    if (!p || p.form !== true || p.at !== 'board') return;
    var t = 0, mine = setInterval(look, 60);
    function stop() { clearInterval(mine); ['pointerdown', 'keydown'].forEach(function (k) { W.removeEventListener(k, stop, true); }); }
    function look() {
      var b = D.querySelector('#hub-board-section .rx-tabs [data-rid="form"]');
      if (b) b.click();
      if (b || ++t > 200) stop();
    }
    ['pointerdown', 'keydown'].forEach(function (k) { W.addEventListener(k, stop, true); });      /* the member is choosing: nothing else moves */
    look();
  }

  /* ---------------------------------------------------------------- 2. no connection */
  /* Only a board read the network lost, twice, with no answer to one small question either, counts, or the phone itself saying so: a
     server that answers, whatever it says, is handled by the page as on the site. The page asks for a board with the mark of the copy it holds (If-None-Match); without a
     connection that copy is still the last one there is, so the answer is "not changed" and nothing on screen goes away.
     That holds for four minutes after a sport's last real answer (HOLD, the page's own BOARD_HOLD). From then on the page hears what really
     happened: its own rule takes over, no line of that sport can be added any more, and the rows go if it lasts.
     A slow server is no lost connection. The page stops a read by itself after 15 s: that one is not asked again and nobody is told
     "No connection"; the line above the bottom bar says from when the lines are once that is some minutes ago (on All it names the sport), and the page
     asks at its own next time. Neither is a server that says something, whatever it is: during a release the proxy answers in its place, with a page
     of its own. The page hears that answer as it is and says what it says for any read that failed. This file adds no question to a server that is behind: one more after a lost answer (twice: not again until that board has come),
     one after "Connected again", later each time no board came of it (tries), and none while the last board was slow (slow). */
  var ask = W.fetch, off = 0, born = D.querySelector('#hub-rows [data-record]') ? Date.now() : 0, last = {}, behind = {}, gone = {}, HOLD = 240000, asked = {}, next = 0, gap = 0, voice = null, twice = {}, tries = 0, slow = 0, pause = 0, old = 0;
  var BOARD = /^\/api\/upgrade\/board(?:\?(?:.*&)?sport=([a-z0-9]+)|\?|$)/, SMALL = /^\/api\/upgrade\/live\?board=([a-z0-9]+)&/;      /* live-1223: what changed on a board, asked instead of the whole */
  function wait(ms) { return new Promise(function (ok) { setTimeout(ok, ms); }); }
  /* what the proxy says in place of a server that is not there is no answer either (the server's own words are always JSON) */
  function real(p) { return p.then(function (r) { if (r.status > 501 && !/json/.test(r.headers.get('Content-Type') || '')) throw r; return r; }); }
  function say(t) {
    if (!voice) { voice = D.createElement('div'); voice.className = 'af-say'; voice.setAttribute('role', 'status'); D.body.appendChild(voice); }
    voice.textContent = t;
  }
  /* what is seen of it: one line above the bottom bar, there only while there is something to say (app-live.css). The time belongs to the
     lines of the board: every other page says "Offline" alone, and a slow board says nothing there. The voice has read it out already.
     It has a room of its own: list, card and the bars that stand under them end above it (.af-room and html.af-says, app-live.css). */
  var line = null, room0 = null;
  function paint() {
    var sec = $('hub-board-section'), lines = !!sec && !sec.hidden, t = V.offline || '';
    if (!lines) t = /^Offline/.test(t) ? 'Offline' : '';
    if (!line) {
      if (!t) return;
      room0 = D.createElement('div'); room0.className = 'af-room'; room0.setAttribute('aria-hidden', 'true'); D.body.appendChild(room0);
      if (V._keepLive) V._keepLive(room0);                      /* the open hub makes what lies beside it inert: a tap on the room would reach the page behind it */
      line = D.createElement('div'); line.className = 'af-off'; line.setAttribute('aria-hidden', 'true'); D.body.appendChild(line);
    }
    if (line.textContent !== t) line.textContent = t;
    line.hidden = room0.hidden = !t;
    if (t && line.scrollWidth > line.clientWidth + 1) line.textContent = t.replace(/^.* lines from /, 'Some lines from ');      /* more names than the phone is wide: the time stays readable */
    root.classList.toggle('af-says', !!t);                      /* a class, not html:has(...): one page-wide :has() makes Chromium restyle the whole page at every small change */
    clearInterval(tick); tick = 0;
    if (t) { low(); tick = setInterval(low, 500); }
  }
  /* it stands on the bottom bar. A message of the page stands above whatever ends above its room right now: the Generate bar of Slips once it
     is reached, the card's own bar (--af-over) */
  var tick = 0;
  function low() {
    if (D.hidden) return;
    var bar = D.querySelector('.sc-v3-tabs'), top = bar && bar.getClientRects().length ? bar.getBoundingClientRect().top : W.innerHeight, up = Math.round(W.innerHeight - top + 8) + 'px', over;
    top -= 44; over = top;
    [].forEach.call(D.querySelectorAll('#hub-studio-section .sb-rail,#hub-detail>.v3p-dock:not(.is-view),.u-tray-btn'), function (n) {
      var r = n.getBoundingClientRect();
      if (r.height && r.bottom > top - 40 && r.top < top) top = r.top;
    });
    over = Math.round(W.innerHeight - top + (top < over ? 8 : 2)) + 'px';
    if (root.style.getPropertyValue('--af-low') !== up) root.style.setProperty('--af-low', up);
    if (root.style.getPropertyValue('--af-over') !== over) root.style.setProperty('--af-over', over);
  }
  function head(t) { if (V.offline === t || !V.offline && !t) return; V.offline = t; paint(); }
  V.onHub(function () { var sec = $('hub-board-section'); if (sec && W.MutationObserver) new MutationObserver(paint).observe(sec, {attributes: true, attributeFilter: ['hidden']}); });
  function clock(t) { return new Date(t).toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'}); }
  /* each sport has a time of its own: last = its last real answer, behind = a read since then did not come, gone = the page has dropped its
     lines (it asks without the mark of a copy) */
  function age(k) { return last[k] || born; }
  function shown() {
    var on = pressed('#hub-sports [data-id][aria-pressed="true"]', 'data-id');
    return on && on !== 'all' ? [on] : [].map.call(D.querySelectorAll('#hub-sports [data-id]'), function (n) { return n.getAttribute('data-id'); }).filter(function (k) { return k !== 'all'; });
  }
  function oldest(l) { return l.reduce(function (t, k) { var a = gone[k] ? 0 : age(k); return a && (!t || a < t) ? a : t; }, 0); }
  function called(k) { var n = D.querySelector('#hub-sports [data-id="' + k + '"]'); return n && n.firstChild ? n.firstChild.textContent.trim() : ''; }
  /* the server is behind: once the lines on screen are three minutes old it is said from when they are */
  function aged() {
    clearTimeout(old);
    var l = shown(), now = Date.now(), wait = 0, late = [];
    if (off) { var t = oldest(l); head('Offline' + (t ? ' \u00b7 from ' + clock(t) : '')); return; }
    l.forEach(function (k) {
      if (!behind[k] || gone[k] || !age(k)) return;
      var left = age(k) + 180000 - now;
      if (left > 0) wait = wait ? Math.min(wait, left) : left;
      else late.push(k);
    });
    if (wait) old = setTimeout(aged, wait);
    if (!late.length || !D.querySelector('#hub-rows [data-record]')) return head('');      /* (a sport whose lines never came has none to date) */
    var who = late.length === l.length ? [] : late.map(called).filter(Boolean), more = who.length - 2;
    head((who.length ? (more > 0 ? who.slice(0, 2).join(', ') + ' and ' + more + ' more: lines' : who.join(' and ') + ' lines') : 'Lines') + ' from ' + clock(oldest(late)));
  }
  V.onHub(function () { var row = $('hub-sports'); if (row && W.MutationObserver) new MutationObserver(aged).observe(row, {childList: true, subtree: true, attributes: true, attributeFilter: ['aria-pressed']}); });      /* the tabs stay and only their mark moves (live-1223) */
  function up(board) {
    if (board && !off) aged();
    /* the phone has just said it has no network: an answer that was still on its way is no connection */
    if (!off || navigator.onLine === false && Date.now() - off < 5000) return;
    off = 0; clearTimeout(next); aged();
    say('Connected again.');
    if (board) return;
    /* something answers, maybe not a board yet, and every phone that was cut off hears it at the same moment: each waits a little of its
       own, twice as long every time no board came of it */
    var from = Date.now();
    clearTimeout(pause);
    pause = setTimeout(function () {
      if (off) return;
      fresh(from);
      /* whatever else on the screen had to give up asks again, by its own button */
      [].forEach.call(D.querySelectorAll('#u-hub [data-hub="detail-retry"],#u-hub [data-hub="record-retry"],#u-hub [data-hub="refresh-markets"]'), function (n) { if (n.getClientRects().length) n.click(); });
    }, Math.min(500 * Math.pow(2, tries++), 60000) * (.5 + Math.random()));
  }
  function down() {
    if (off) return;
    off = Date.now(); gap = Math.min(8000 * Math.pow(3, tries), 60000);
    var t = oldest(shown()), at = t ? clock(t) : '';
    aged();
    say('No connection.' + (at ? ' The lines on screen are from ' + at + '.' : ''));
    knock();
  }
  /* the phone has a network but the server was out of reach: one small question, less and less often, until something answers */
  function knock() {
    clearTimeout(next);
    next = setTimeout(function () {
      if (!off) return;
      if (D.hidden || navigator.onLine === false) { knock(); return; }
      ask.call(W, '/site.webmanifest', {cache: 'no-store'}).then(function () { up(); }, function () { gap = Math.min(gap * 1.5, 45000); knock(); });
    }, gap + Math.random() * 2000);
  }
  /* WebKit can cancel a pending read just after beforeunload, before pagehide.
     Its fallback would start a second request from the outgoing document.
     Finish the handoff without retrying. Leave writes (including draft saves)
     and keepalive alone. If navigation is cancelled the current app stays usable. */
  var leaving = false, resetLeave = 0;
  function resumeReads() { clearTimeout(resetLeave); leaving = false; }
  W.addEventListener('beforeunload', function (e) {
    if (e.defaultPrevented) return;
    leaving = true;
    clearTimeout(resetLeave);
    resetLeave = setTimeout(resumeReads, 500);
  });
  W.addEventListener('pagehide', function () { clearTimeout(resetLeave); leaving = true; });
  W.addEventListener('pageshow', resumeReads);
  W.fetch = function (url, how) {
    var path = typeof url !== 'string' ? '' : url.indexOf(location.origin + '/') === 0 ? url.slice(location.origin.length) : url;
    if (leaving && /^\/(api\/upgrade|img\/index)\//.test(path) && !(how && how.keepalive) &&
        (!how || !how.method || String(how.method).toUpperCase() === 'GET')) {
      return Promise.reject(new DOMException('Leaving board', 'AbortError'));
    }
    var p = ask.apply(W, arguments);
    if (path.charAt(0) !== '/' || path.charAt(1) === '/') return p;
    var board = BOARD.exec(path), key = board && (board[1] || 'cs2'), from = Date.now(), page = how && how.signal, small = SMALL.exec(path);
    if (small) asked[small[1]] = from;
    if (board) { asked[key] = from; if (last[key] && !(how && how.headers && how.headers['If-None-Match'])) gone[key] = true; }
    function ok(r) {
      var came = !!board && (r.ok || r.status === 304);       /* the server's own "no" is an answer, but no board */
      if (came) { twice[key] = behind[key] = gone[key] = false; last[key] = Date.now(); tries = 0; slow = Date.now() - from > 8000 ? Date.now() : 0; }
      up(came);
      return r;
    }
    /* (the page gives a read 15 s: one that ends much later was cut off by a phone that slept, and says nothing about the server) */
    function late() { if (Date.now() - from < 30000) { slow = Date.now(); behind[key] = true; aged(); } }
    /* the page itself has stopped waiting: slow, not lost */
    function stopped() { if (leaving) return true; if (!page || !page.aborted) return false; late(); return true; }
    /* words that are not the server's own came all the same: the phone has its connection, the server is behind */
    function proxy() { if (off) up(); if (board) late(); }
    if (!board || !how || !how.headers || !how.headers['If-None-Match']) { real(p).then(ok, function (e) { if (e instanceof Response) proxy(); else if (board) stopped(); }); return p; }
    /* "not changed" while the last real answer is young; after that the page gets what really came of its question (e) */
    function same(e) {
      if (!age(key)) last[key] = from;
      if (Date.now() - age(key) < HOLD) return new Response(null, {status: 304});
      throw e || new TypeError('No answer');
    }
    /* one small question tells whether the server is there. Anything answers: only the boards do not come, it is behind and not gone */
    function lost(e) {
      if (off || navigator.onLine === false) { down(); return same(e); }
      return Promise.race([ask.call(W, '/site.webmanifest', {cache: 'no-store'}), wait(8000).then(function () { throw 0; })]).then(late, down).then(function () { return same(e); });
    }
    return real(off ? Promise.race([p, wait(4000).then(function () { throw 0; })]) : p).then(ok, function (e) {
      if (stopped()) return same(e);
      if (e instanceof Response) { proxy(); return e; }
      if (off || navigator.onLine === false || twice[key]) return lost(e);
      /* one lost answer is no lost connection (a phone that wakes up loses what was under way): once more, then it is */
      twice[key] = true;
      return wait(1200).then(function () {
        if (stopped()) return same(e);
        var stop = new AbortController(), t = setTimeout(function () { stop.abort(); }, 8000);
        if (page) page.addEventListener('abort', function () { stop.abort(); }, {once: true});
        return real(ask.call(W, url, Object.assign({}, how, {signal: stop.signal}))).then(function (r) { clearTimeout(t); return ok(r); }, function (x) { if (x instanceof Response) { proxy(); return x; } if (!stop.signal.aborted) return lost(x); late(); return same(x); });
      });
    });
  };
  D.addEventListener('scout-board-committed', function (e) { var d = e.detail; if (d && d.records && !last[d.sport]) last[d.sport] = Date.now(); });      /* the page's first read is under way before this file */
  /* a small answer that brought a board up to date, or said that nothing changed, is a real answer for its lines */
  D.addEventListener('scout-board-live', function (e) {
    var k = e.detail.sport;
    last[k] = Date.now(); twice[k] = behind[k] = gone[k] = false; tries = slow = 0;
    if (!off) aged();
  });
  W.addEventListener('offline', down);
  W.addEventListener('online', function () { if (off) up(); });
  if (navigator.onLine === false) down();

  /* ---------------------------------------------------------------- 3. back from the background */
  /* The page's own reading goes first (it asks for the boards that are due). A board on screen it did not ask for is asked for by its
     Refresh, which never doubles a read that is under way. */
  function fresh(since) {
    var from = since || Date.now();
    setTimeout(function () {
      var b = D.querySelector('#u-hub .h-refresh'), sec = $('hub-board-section'), on = pressed('#hub-sports [data-id][aria-pressed="true"]', 'data-id');
      if (D.hidden || !b || b.disabled || !sec || sec.hidden || slow && Date.now() - slow < 300000) return;
      var want = on !== 'all' ? [on] : [].map.call(D.querySelectorAll('#hub-sports [data-id]'), function (n) { return n.getAttribute('data-id'); }).filter(function (k) { return k !== 'all'; });
      /* (the page hears "online" in the same moment; and once no board came of it several times, the page's own question of the last minute
         was one: the app does not add a second to it) */
      var near = tries > 2 ? 60000 : 300;
      if (want.some(function (k) { return !(asked[k] >= from - near); })) b.click();
    }, 0);
  }
  var away = 0;
  D.addEventListener('visibilitychange', function () {
    if (D.hidden) { away = Date.now(); keep(); return; }
    if (away && Date.now() - away > 60000) fresh();
    away = 0;
  });
  /* new lines above the row being read push it nowhere (an iPhone does not hold a list by itself). Only for what arrives by itself:
     a sort, a filter or a finger moves the list as ever. */
  V.onHub(function () {
    var list = $('hub-center'), sec = $('hub-board-section'), rows = $('hub-rows'), seen = null, stood = 0, due = 0, acted = 0, finger = false, roll = false;
    if (!list || !sec || !rows || !W.MutationObserver) return;
    /* the browser's own scroll anchoring stays on: it holds the row where hold() must not act (a finger down, a rolling list, just after a press) */
    function look() {
      clearTimeout(due); due = 0; seen = null;
      if (finger || sec.hidden || list.scrollTop < 40) return;
      var box = list.getBoundingClientRect(), x = box.left + box.width / 2, n = null, out = [], part = [];
      function at(y) { var e = D.elementFromPoint(x, y); return e && e.closest('#hub-rows>tr[data-record]'); }
      for (var y = box.top + 8; !n && y < box.bottom; y += 60) n = at(y);
      for (; n && out.length < 4; n = n.nextElementSibling) {
        var t = n.dataset.record ? n.getBoundingClientRect().top : box.bottom;
        if (n.dataset.record) (at(t + 6) === n ? out : part).push([n, n.dataset.record, t]);       /* a row that shows its head comes before one that is half away */
      }
      out = out.concat(part);
      if (out.length) { seen = out; stood = list.scrollTop; }
    }
    function later() { clearTimeout(due); due = setTimeout(function () { roll = false; look(); }, 160); }
    list.addEventListener('scroll', function () {
      if (roll || finger || Date.now() - acted < 700) { roll = true; seen = null; }      /* a member moves it: what stood where is no longer known until it rests */
      else if (!seen || Math.abs(list.scrollTop - stood) > 1) return look();      /* the page moved it (rows took their real height): known again at once, the next lines may be a moment away */
      later();                                                    /* (or it stands where hold() has just put it) */
    }, {passive: true});
    list.addEventListener('touchstart', function () { finger = roll = true; }, {passive: true});
    ['touchend', 'touchcancel'].forEach(function (k) { list.addEventListener(k, function (e) { finger = e.touches.length > 0; later(); }, {passive: true}); });
    ['pointerdown', 'click', 'keydown', 'input', 'change'].forEach(function (k) { D.addEventListener(k, function (e) { if (e.isTrusted) acted = Date.now(); }, {capture: true, passive: true}); });
    function hold() {
      if (sec.hidden || !list.clientHeight) { seen = null; return; }      /* another page stands in the list: it is not ours to move */
      if (!seen || finger) return;
      if (Date.now() - acted < 700) { later(); return; }
      /* sent somewhere else, and its scroll is told only after this: what stood where is old, it is not pulled back. (A list that got
         shorter than the place it stood at is put at its new end by the browser: nobody sent it there, the row is held.) */
      var end = list.scrollHeight - list.clientHeight;
      if (Math.abs(list.scrollTop - stood) > 1 && !(stood > end && list.scrollTop > end - 2)) { look(); return; }
      for (var i = 0; i < seen.length; i++) {
        var r = seen[i], n = r[0].parentNode === rows ? r[0] : rows.querySelector('tr[data-record="' + CSS.escape(r[1]) + '"]');
        if (!n || !n.getClientRects().length) continue;
        var d = n.getBoundingClientRect().top - r[2];
        if (Math.abs(d) > .5) { list.scrollTop += d; stood = list.scrollTop; }
        seen = [[n, r[1], r[2]]];                                /* the next answer, a moment later, holds the same row */
        break;
      }
      later();
    }
    /* rows that come, go or change places; and whatever gets taller or shorter above (it is told after the layout, before the picture) */
    new MutationObserver(function (l) { if (seen && l.some(function (m) { return m.target === rows || !rows.contains(m.target); })) hold(); }).observe(sec, {childList: true, subtree: true});
    if (W.ResizeObserver) new ResizeObserver(hold).observe(sec);
  });

  /* ---------------------------------------------------------------- 4. the keyboard */
  /* the room it takes is added under the list or the sheet, and a field that is still under it is brought up. The search of the board is
     at the top and never moves (app-feel.js). */
  var eye = W.visualViewport;
  /* what is seen of the page, in the page's own pixels, whatever size the app shows it at (ui_v3.app_scale) and with two fingers' zoom taken out */
  function eyeTall() { return eye.height * (eye.width ? root.clientWidth / eye.width : 1); }
  function field() { var n = D.activeElement; return n && (n.nodeName === 'TEXTAREA' || n.nodeName === 'INPUT' && !/^(?:checkbox|radio|range|button|submit|file)$/.test(n.type)) ? n : null; }
  function room() {
    var n = field(), h = n ? Math.round(root.clientHeight - eyeTall()) : 0;
    if (h < 80) h = 0;
    if (root.hasAttribute('data-af-kb') !== !!h || h) { root.toggleAttribute('data-af-kb', !!h); root.style.setProperty('--af-kb', h + 'px'); }
    if (!h || n.id === 'hub-q') return;
    var r = n.getBoundingClientRect(), low = r.bottom + 12 - (eye.offsetTop + eye.height), box = n.parentElement;
    if (low <= 0) return;
    while (box && !(box.scrollHeight > box.clientHeight + 1 && /auto|scroll/.test(getComputedStyle(box).overflowY))) box = box.parentElement;
    if (box) box.scrollTop += low;
  }
  if (eye) {
    eye.addEventListener('resize', room);
    D.addEventListener('focusin', function () { if (root.hasAttribute('data-af-kb')) requestAnimationFrame(room); });
    D.addEventListener('focusout', function () { setTimeout(room, 60); });
  }

  /* launch-1225 "bar" (html[data-launch]): while a field has the focus and the keyboard takes at least 120 px (the page got shorter, or only
     what is seen of it), the bottom bar steps aside; it is back 120 ms after (data-af-typing, app-live.css) */
  var MARKS = ' ' + (root.dataset.launch || '') + ' ', small = W.matchMedia('(max-width:1023px)'), tall = 0, wide = 0, after = 0;
  function typing() {
    if (W.innerWidth !== wide) { wide = W.innerWidth; tall = 0; }
    tall = Math.max(tall, W.innerHeight);
    var away = small.matches && !!field() && tall - Math.min(W.innerHeight, eye ? eyeTall() : W.innerHeight) >= 120;
    clearTimeout(after);
    if (away) root.setAttribute('data-af-typing', '');
    else if (root.hasAttribute('data-af-typing')) after = setTimeout(function () { root.removeAttribute('data-af-typing'); }, 120);
  }
  if (MARKS.indexOf(' bar ') >= 0) {
    typing();
    W.addEventListener('resize', typing);
    if (eye) eye.addEventListener('resize', typing);
    D.addEventListener('focusin', typing);
    D.addEventListener('focusout', function () { setTimeout(typing, 0); });
  }

  /* ---------------------------------------------------------------- 5. the frame around the page */
  /* launch-1225 "theme": the app's own frame takes its colour from this tag; the sun button (shell.js setTheme) changes data-theme */
  if (MARKS.indexOf(' theme ') >= 0) {
    var tag = D.querySelector('meta[name="theme-color"]'), day = W.matchMedia('(prefers-color-scheme:light)');
    if (!tag) { tag = D.createElement('meta'); tag.name = 'theme-color'; D.head.appendChild(tag); }
    var colour = function () { tag.content = (root.dataset.theme || (day.matches ? 'light' : 'dark')) === 'light' ? '#f6f7f9' : '#0c0e11'; };
    colour();
    if (W.MutationObserver) new MutationObserver(colour).observe(root, {attributes: true, attributeFilter: ['data-theme']});
    if (day.addEventListener) day.addEventListener('change', colour);
  }

  if (W.scoutFirstLook) W.scoutFirstLook();
})();
