/* v3 faces.js - player headshots and team logos on the v3 cards (owner 2026-11-20: "Add player and team pictures to cards also").
   Runs after the page groups in the member and landing bundles, only on a v3 page (ScoutV3 is defined). One IIFE: a syntax error
   here would stop the whole bundle (tests/test_ui_v3_gate.py parses every bundle file).

   Display only:
   - Pictures come from Grader's own origin (/img/..., img_cache.py), never from a third-party host. Which board player has a READY
     picture is read from /img/index/<sport>.json (exact ids from the board snapshot; a name maps only when one board player has it).
   - A picture needs the card's sport, read from the card itself (the row's record key, the open card's record key, the leg's or
     slip card's sport tag, the receipt's sport): a sport without pictures or an unknown sport keeps the monogram, and a name
     is never looked up in another sport's list (review 2026-11-20: a LoL nick equal to a CS2 nick showed the CS2 face).
   - CS2 (owner 2026-12-03 "HLTV photos and logos"): the server lists a CS2 picture only for the exact HLTV player / team id it
     resolved for that board player (img_hltv.py); the list stays keyed by the record's own player id, the file is named by the
     HLTV id. A CS2 player without a ready HLTV photo keeps the monogram; the match strip's two team names get their HLTV logos.
   - Where the card carries the player's exact id (the open card's line doc, matched by its record key; an NBA / NFL hotlink id),
     only that id's picture is used: an id with no ready picture keeps the monogram, never a name match. Without an id, only
     that sport's own board can name the player (one board player with that name).
   - Each card keeps its monogram: the picture is laid over it and removed again if it cannot load; nothing else in the card moves.
     The hub's own nodes are never replaced; where a card has no avatar node yet (esports board rows, My picks rows) one is added
     once that sport's board has pictures (the monogram where a player has none, so every name stays aligned).
   - Where the hub draws an ESPN hotlink (NBA / NFL faces), it is swapped for the same-origin copy when that copy is ready.
   - The hub repaints by innerHTML: one MutationObserver re-applies, idempotently; an image already in the browser cache shows at
     once (no fade on a repaint).
   - instant-1222 (scoutFlags.faces): the small first board brings its players' picture addresses (window.scoutFirstPics, the event
     scout-first-pics). They stand in until the list is read, their pictures start before a row exists, and the loaded elements
     themselves go into the rows, in the rows' own first paint. */
(function () {
  'use strict';
  if (!window.ScoutV3) return;
  var D = document, root = D.documentElement;
  var PAGE = root.getAttribute('data-v3-page') || '';
  var SPORT_OF = {CS2: 'cs2', NBA: 'nba', NFL: 'nfl', Soccer: 'soccer', Tennis: 'tennis', LoL: 'lol', League: 'lol',
    Dota: 'dota', 'Dota 2': 'dota', DOTA: 'dota', CBB: 'cbb', CFB: 'cfb', NHL: 'nhl', WNBA: 'wnba', MLB: 'mlb',
    Valorant: 'valorant', VAL: 'valorant', VALORANT: 'valorant', CoD: 'cod', COD: 'cod', 'Call of Duty': 'cod'};
  var WITH = Object.create(null);
  Object.keys(SPORT_OF).forEach(function (label) { WITH[SPORT_OF[label]] = 1; });
  var IDX = {}, LOADING = {}, SEEN = {}, LAST = {}, REFRESH_MS = 90000;
  var CARDS = {}, CARD_KEYS = [];                          /* the hub's teed line docs: record key -> exact player id + sport */
  var EMPTY_RETRY_MS = 15000;                              /* a list that came back empty (a cold server) is asked again sooner */
  var FLAGS = window.scoutFlags, FIRST = window.scoutFast === true && !!FLAGS && !!FLAGS.faces;
  var POOL = {}, pooled = 0, POOL_MAX = 320, KEPT = null;  /* class + address -> loaded or loading elements not in a row yet */

  /* ---------------------------------------------------------------- the ready-picture lists */
  // A restart can return a team logo minutes before its player's photo. Only
  // recheck a visible missing CS2 face, never fetch an unverified file by name.
  var csCheck = 0, csRechecks = 0, retry = {}, attempts = {};
  // Only a confirmed cold portrait build can bring the existing four retries
  // forward. No new polling budget or retry for another player's old tab.
  var building = Object.create(null), warmDelays = [2400, 5200, 8900];
  function missingCS2Photo() {
    var selector = '#hub-detail[data-id^="cs2|"] .v3p-avatar, ' +
      '#hub-detail[data-id^="cs2|"] .h-card-head > .u-face, ' +
      '.v3p-duo .d-portrait, .v3p-duo .d-mini, #hub-rows tr[data-record^="cs2|"] .h-c-player';
    var boxes = D.querySelectorAll(selector);
    for (var i=0; i<boxes.length; i++) {
      var n = boxes[i], rect = n.getBoundingClientRect();
      if (rect.top >= window.innerHeight || rect.bottom <= 0 || !rect.width || !rect.height) continue;
      if (!n.querySelector('.v3f-img, .u-face-shot, [data-kind="portrait"] img') &&
          !(n.dataset.face && n.querySelector('img'))) return true;
    }
    return false;
  }
  function checkCS2() {
    csCheck = 0;
    if (D.hidden || LOADING.cs2 || csRechecks >= 4 || !missingCS2Photo()) return;
    if (Date.now() - LAST.cs2 < EMPTY_RETRY_MS) return;
    csRechecks++;
    want('cs2', true);
  }
  // A new index can contain badges before portraits. Retry only while a visible player is missing.
  function retryVisible(sport) {
    if (D.hidden || sport === 'cs2' || retry[sport] || attempts[sport] >= 4) return;
    var delay = building[sport] && warmDelays[attempts[sport] || 0];
    retry[sport] = setTimeout(function () {
      retry[sport] = 0;
      if (D.hidden || LOADING[sport]) return;
      var sel = '#hub-rows tr[data-record^="' + sport + '|"] .h-c-player, #hub-detail[data-id^="' + sport +
        '|"] .h-card-head, .h-player-head[data-v3f-sport="' + sport + '"], .u-face[data-rx-portrait="' + sport + '"]';
      if (!Array.prototype.some.call(D.querySelectorAll(sel), function (el) {
        var r = el.getBoundingClientRect();
        return r.width && r.height && r.top < innerHeight && r.bottom > 0 && !el.querySelector('.v3f-img,.u-face-shot');
      })) return;
      attempts[sport] = (attempts[sport] || 0) + 1;
      want(sport, true);
    }, delay ? delay + Math.floor(Math.random() * 450) : 22500);
  }
  function want(sport, visibleMissing) {
    if (!WITH[sport] || PAGE === 'landing' || PAGE === 'record') return;
    SEEN[sport] = 1;
    if (sport === 'cs2' && !csCheck && csRechecks < 4 && !D.hidden) {
      csCheck = setTimeout(checkCS2, 22500);
    }
    var refresh = visibleMissing === true ? (building[sport] ? 0 : EMPTY_RETRY_MS) : REFRESH_MS;
    if (LOADING[sport] || (LAST[sport] && Date.now() - LAST[sport] < refresh)) return;
    delete building[sport];
    LOADING[sport] = 1; retryVisible(sport);
    var early = window.scoutEarlyImg && window.scoutEarlyImg[sport];
    if (early) delete window.scoutEarlyImg[sport];
    // A stalled index must not block every later request for this sport. A
    // borrowed startup promise cannot be cancelled, so ignore any late reply.
    var control = !early && window.AbortController ? new AbortController() : null;
    var started = Date.now(), settled = false;
    function finish(ok) {
      if (settled) return false;
      settled = true;
      clearTimeout(deadline);
      LOADING[sport] = 0;
      // Keep the existing visible-only retry at 22.5s eligible after failure.
      LAST[sport] = ok ? Date.now() : started;
      return true;
    }
    var deadline = setTimeout(function () {
      if (finish(false) && control) control.abort();
    }, 12000);
    var opts = {credentials: 'same-origin'};
    if (control) opts.signal = control.signal;
    var req = early || fetch('/img/index/' + sport + '.json', opts).then(function (r) {
      if (r.ok) return r.json();
      if (r.body) r.body.cancel().catch(function () {});
      return null;
    });
    req.then(function (d) {
      if (!finish(d && d.p && d.n)) return;
      if (d && d.p && d.n) {
        if (d.warming === true && /^(cfb|cbb|nhl|nba|nfl)$/.test(sport)) {
          building[sport] = true;
          clearTimeout(retry[sport]);
          retry[sport] = 0;
          retryVisible(sport);
          // Keep a verified partial roster visible while the full list is built.
          if (!Object.keys(d.p).length) return;
        }
        /* right after a start the list is empty while its first build runs: the first board's pictures stay for that one answer.
           Not for CS2, where an empty list can mean a portrait was taken back */
        var had = IDX[sport];
        if (had && had.first && !had.waited && sport !== 'cs2' && !Object.keys(d.p).length) had.waited = 1;
        else IDX[sport] = d;
        if (sport === 'cs2' && window.ScoutV3.duos) window.ScoutV3.duos.photosReady();
        if (!Object.keys(d.p).length) LAST[sport] = Date.now() - REFRESH_MS + EMPTY_RETRY_MS;
        schedule();
      }
    }, function () { finish(false); });
  }
  /* the sport's list. The first board's pictures go with it: once the page has dropped them (sign-out) they are gone here too */
  function list(sport) {
    var d = IDX[sport];
    if (d && d.first && dropped()) { forget(); return null; }
    return d;
  }
  /* one sport's list only. pid known -> that exact id or nothing (no name fallback); no pid -> that board's one player of that name */
  function bySport(sport, name, pid) {
    var d = list(sport);
    if (!d) return null;
    // A roster alias or a newly-added league needs an exact ID, even for a currently unique name.
    var byName = /^(nba|nfl|soccer|tennis|cs2)$/.test(sport);
    var id = pid || (byName && name && Object.prototype.hasOwnProperty.call(d.n, name) ? d.n[name] : null);
    var f = id && Object.prototype.hasOwnProperty.call(d.p, id) && d.p[id];
    return f ? {i: f[0] || '', t: f[1] || '', team: f[2] || ''} : null;
  }
  function face(sport, name, pid) {
    if (!sport || !WITH[sport] || pid === null) return null;       /* no identity: keep the monogram */
    want(sport);
    var match = bySport(sport, String(name || '').trim(), pid ? String(pid) : '');
    // A retry may have expired with this sport filtered out or the app hidden.
    // Re-arm for an incomplete visible face even when the index itself is fresh.
    if (LAST[sport] && (!match || !match.i)) retryVisible(sport);
    return match;
  }
  function sportOfKey(k) { var s = String(k || '').split('|')[0]; return WITH[s] ? s : ''; }
  /* a sport whose board has pictures gives every row an avatar (the monogram where there is no picture), so names stay aligned */
  function anyPics(sport) { var d = list(sport); if (!d) return false; if (d.__any == null) d.__any = Object.keys(d.p).length > 0; return d.__any; }
  function teamLogo(sport, team) {
    var d = list(sport);
    if (sport) want(sport);
    return d && d.tn && team ? d.tn[String(team).trim()] || '' : '';
  }
  window.ScoutV3.teamLogo = teamLogo;                                   /* the Moneylines cards (views.js) */
  /* Reuse the existing first-party index. Never match a CS2 photo by nickname. */
  if (window.ScoutV3.duos) window.ScoutV3.duoPhoto = function (pid, team) {
    var f = pid && face('cs2', '', pid);
    return {portrait: f && f.i || '', logo: teamLogo('cs2', team) || (f && f.team === team && f.t) || ''};
  };

  /* ---------------------------------------------------------------- the hub's line docs (teed, never re-fetched) */
  var nativeFetch = window.fetch;
  if (typeof nativeFetch === 'function') {
    window.fetch = function (input, init) {
      var p = nativeFetch.apply(this, arguments);
      try {
        var u = typeof input === 'string' ? input : (input && input.url) || '';
        if (/\/api\/upgrade\/board(?:\?|$)/.test(u)) {
          var bm = /[?&]sport=([a-z0-9]+)/i.exec(u);
          var bs = bm ? bm[1].toLowerCase() : 'cs2';
          if (WITH[bs]) want(bs);
        }
        if (/\/api\/upgrade\/line\?/.test(u)) {
          p.then(function (r) {
            if (r && r.ok) r.clone().json().then(function (d) {
              var rec = d && d.record;
              if (!rec || !rec.player || !rec.offer || !rec.sport) return;
              var k = [rec.sport, rec.offer.platform, rec.offer.offer_id].join('|');   /* the hub's record key (#hub-detail[data-id]) */
              if (!CARDS[k]) { CARD_KEYS.push(k); if (CARD_KEYS.length > 48) delete CARDS[CARD_KEYS.shift()]; }
              CARDS[k] = {id: String(rec.player.id || ''), sport: rec.sport};
              want(rec.sport); schedule();
            }, function () { /* not JSON */ });
          }, function () { /* the hub sees its own failure */ });
        }
      } catch (e) { /* never in the hub's way */ }
      return p;
    };
  }

  /* ---------------------------------------------------------------- the first board's pictures (instant-1222) */
  var OWN = /^\/img\/[pt]\/[a-z0-9]+\/[a-z0-9_-]+\.webp(?:\?v=[a-f0-9]+)?$/;
  var TAKEN = {}, IDLE = [], idling = 0, gate = null, NOW = [];
  var PLAYERS_MAX = 96, SETTLE_MS = 1500;
  function own(u) { return typeof u === 'string' && OWN.test(u) ? u : ''; }
  function dropped() { var w = window.scoutFirstPics; return !w || !Object.keys(w).length; }
  function forget() {                                      /* the page dropped them (signed out, another member) */
    Object.keys(IDX).forEach(function (s) { if (IDX[s].first) delete IDX[s]; });
    POOL = {}; pooled = 0; IDLE = []; TAKEN = {}; NOW = [];
    if (gate) gate.end();
  }
  /* our own checked copy, players in the server's order. The names keep it: JSON puts number ids (CS2) in number order */
  function checked(x) {
    if (!x || typeof x !== 'object' || !x.p || typeof x.p !== 'object') return null;
    var d = {p: {}, n: {}, tn: {}, first: 1, order: []}, has = Object.prototype.hasOwnProperty;
    Object.keys(x.p).forEach(function (id) {
      var v = x.p[id];
      if (!Array.isArray(v)) return;
      var i = own(v[0]), t = own(v[1]);
      if (i || t) d.p[id] = [i, t, typeof v[2] === 'string' ? v[2] : ''];
    });
    var add = function (id) { if (has.call(d.p, id) && d.order.indexOf(id) < 0) d.order.push(id); };
    Object.keys(x.n || {}).forEach(function (name) { if (has.call(d.p, x.n[name])) { d.n[name] = x.n[name]; add(String(x.n[name])); } });
    Object.keys(d.p).forEach(add);
    Object.keys(x.tn || {}).forEach(function (team) { if (own(x.tn[team])) d.tn[team] = x.tn[team]; });
    return d.order.length || Object.keys(d.tn).length ? d : null;
  }
  function begin(cls, src, priority, done) {
    var im = make(cls), k = cls + ' ' + src, old;
    while (pooled >= POOL_MAX && (old = Object.keys(POOL)[0])) { pooled -= POOL[old].length; delete POOL[old]; }   /* the oldest unused go */
    if (done) { im.addEventListener('load', done); im.addEventListener('error', done); }
    im.fetchPriority = priority; im.__tries = tries(src);
    (POOL[k] || (POOL[k] = [])).push(im); pooled++;
    im.src = src;
    return im;
  }
  /* window.scoutFacesSettled: every face started for the board on screen has loaded or failed, or 1.5 s passed. Never rejects */
  function newGate() {
    var g = {left: 0, open: true}, res, p = new Promise(function (r) { res = r; });
    g.end = function () { if (g.open) { g.open = false; clearTimeout(g.t); res(); } };
    g.t = setTimeout(g.end, SETTLE_MS);
    window.scoutFacesSettled = p;
    return g;
  }
  /* every picture of the board on screen. All's sports arrive one event after the other and share one page: started together, at
     the end of that same task, before any row can be put in */
  function startNow() {
    if (!NOW.length) return;                               /* dropped meanwhile */
    var g = gate, uses = {}, n = 0, share = Math.ceil(PLAYERS_MAX / NOW.length), ids = [];
    NOW.forEach(function (d) { d.order.slice(0, share).forEach(function (id) { ids.push(d.p[id]); }); });
    NOW = [];
    ids.forEach(function (f) {
      var high = n++ < 12;
      [['v3f-img', f[0]], ['v3f-badge', f[1]]].forEach(function (x, mark) {
        if (!x[1]) return;
        var k = x[0] + ' ' + x[1];                         /* a team's mark sits in several rows: one element for each */
        uses[k] = (uses[k] || 0) + 1;
        if (POOL[k] && POOL[k].length >= uses[k]) return;
        var im = begin(x[0], x[1], high && !mark ? 'high' : 'auto', mark ? null : function () { if (!--g.left) g.end(); });
        if (!mark) g.left++;
        if (im.decode) im.decode().catch(function () { /* its row keeps the monogram */ });
      });
    });
    if (!g.left) g.end();
  }
  function saver() { var c = navigator.connection; return !!c && (c.saveData === true || /(^|-)2g$/.test(c.effectiveType || '')); }
  function idleNext() {                                    /* other sports: the first 6 rows, one picture after the other */
    if (idling || !IDLE.length || D.hidden) return;
    if (dropped() || saver()) { IDLE = []; return; }
    var x = IDLE.shift();
    if (POOL[x[0] + ' ' + x[1]]) { idleNext(); return; }
    idling = 1;
    begin(x[0], x[1], 'low', function () { idling = 0; setTimeout(idleNext, 0); });
  }
  function takeFirst(sport, now) {
    var all = window.scoutFirstPics, x = all && all[sport];
    if (!WITH[sport] || !x) return;
    TAKEN[sport] = x;
    var d = checked(x);
    if (!d) return;
    if (!IDX[sport] || IDX[sport].first) IDX[sport] = d;   /* never over the list, never LAST[sport]: the list is read as before */
    if (now) {
      if (!NOW.length) { if (gate) gate.end(); gate = newGate(); Promise.resolve().then(startNow); }
      NOW.push(d);
    } else if (!saver()) {
      d.order.slice(0, 6).forEach(function (id) {
        if (d.p[id][0]) IDLE.push(['v3f-img', d.p[id][0]]);
        if (d.p[id][1]) IDLE.push(['v3f-badge', d.p[id][1]]);
      });
      idleNext();
    }
    schedule();
  }
  /* new board rows in this change: their pictures go in now, before the browser draws them, from the rows they replace where the
     picture is the same */
  function rowsNow(changes) {
    var added = false, gone = [], i, j, n;
    for (i = 0; i < changes.length; i++) {
      if (changes[i].target.id !== 'hub-rows') continue;
      if (changes[i].addedNodes.length) added = true;
      for (j = 0; j < changes[i].removedNodes.length; j++) gone.push(changes[i].removedNodes[j]);
    }
    if (!added || !Object.keys(IDX).length) return;
    KEPT = {};
    for (i = 0; i < gone.length; i++) {
      n = gone[i];
      if (n.nodeType === 1 && !n.isConnected) n.querySelectorAll('.v3f-img.is-in, .v3f-badge.is-in').forEach(function (im) {
        var k = (im.classList.contains('v3f-img') ? 'v3f-img ' : 'v3f-badge ') + im.getAttribute('src');
        (KEPT[k] || (KEPT[k] = [])).push(im);
      });
    }
    try { boardRows(D); } catch (e) { /* the next pass tries again */ }
    KEPT = null;
  }

  /* ---------------------------------------------------------------- painting */
  function ownText(el) {
    var s = '';
    if (el) el.childNodes.forEach(function (n) { if (n.nodeType === 3) s += n.nodeValue; });
    return s.trim();
  }
  function initials(n) {
    var w = String(n || '').trim().split(/\s+/).filter(Boolean);
    return w.length ? (w.length > 1 ? w[0].charAt(0) + w[w.length - 1].charAt(0) : w[0].slice(0, 2)).toUpperCase() : '';
  }
  /* A picture that could not be loaded is asked for again after 3 to 8 seconds, then four times over the next one to two minutes, then every
     2 to 5 minutes (WAIT, seconds), so the pictures come back by themselves after a restart of the server; its letters stand meanwhile.
     Back on the page or on the network the count starts again. Without it a face was asked for on every pass, for as long as its row was on the page, and a badge never again.
     The match strip's crests do so under "crest" (ui_v3.py LAUNCH; matchup-card.css has the club's two letters), the photos of the
     two-player card through ScoutV3.pictureTries. */
  var CREST = (' ' + (root.dataset.launch || '') + ' ').indexOf(' crest ') >= 0, CRASH = {}, WAIT = [[3, 8], [12, 24], [12, 24], [20, 45], [20, 45], [120, 300]];
  function resting(src) { return !!CRASH[src] && Date.now() < CRASH[src].at; }
  function tries(src) { return CRASH[src] ? CRASH[src].n : 0; }
  /* `before` = the failures known when this picture was asked for: an opening card draws its strip twice, and two pictures that waited for
     the same answer are one failed try */
  function failed(src, before) {
    var c = CRASH[src] || (CRASH[src] = {n: 0, at: 0});
    if (before < c.n) return;
    var w = WAIT[Math.min(c.n++, WAIT.length - 1)], ms = 1000 * (w[0] + Math.random() * (w[1] - w[0]));
    c.at = Date.now() + ms;
    setTimeout(schedule, ms + 20);
  }
  window.ScoutV3.pictureTries = {resting: resting, tries: tries, failed: failed};
  window.addEventListener('online', function () { CRASH = {}; schedule(); });
  function loaded(im) {
    var box = im.parentNode, face = im.classList.contains('v3f-img');
    if (!box || !box.classList.contains('v3f')) return;   /* a repaint superseded this request, or no row yet */
    im.classList.add('is-in');
    if (face) box.classList.add('v3f-on');
    /* Keep the hub's existing picture until its own replacement is ready. */
    box.querySelectorAll(face ? ':scope > img.u-face-shot' : ':scope > img.u-face-logo').forEach(function (n) { n.remove(); });
  }
  function make(cls) {
    var im = D.createElement('img');
    im.className = cls; im.alt = ''; im.setAttribute('aria-hidden', 'true'); im.decoding = 'async';
    im.width = im.height = cls === 'v3f-img' ? 160 : 128;
    im.addEventListener('load', function () { loaded(im); });
    im.addEventListener('error', function () {
      var box = im.parentNode;
      failed(im.getAttribute('src'), im.__tries);
      if (!box) return;
      im.remove();
      if (cls === 'v3f-img') box.classList.remove('v3f-on');      /* the monogram under it stays */
    });
    return im;
  }
  function good(im) { return im.complete && im.naturalWidth > 0; }
  /* an element already holding this picture: the one of the row this repaint replaces, or one started before the rows */
  function inHand(cls, src) {
    if (!FIRST) return null;
    var k = cls + ' ' + src, l = KEPT && KEPT[k], im;
    while (l && (im = l.pop())) if (!im.isConnected) return im;
    l = POOL[k];
    while (l && (im = l.shift())) {
      pooled--;
      if (!l.length) delete POOL[k];
      if (!im.complete || im.naturalWidth) return im;             /* one that failed is asked for again, as any row's */
    }
    return null;
  }
  function img(cls, src, box) {
    var im = inHand(cls, src), held = !!im;
    if (!im) im = make(cls);
    else if (good(im)) im.decoding = 'sync';                      /* already here: drawn in the row's own first paint */
    box.appendChild(im);
    if (!held) { im.__tries = tries(src); im.src = src; }
    if (good(im)) loaded(im);
  }
  /* NBA / NFL: the hub's own face carries the exact ESPN id in its hotlink (kept on the node once the hotlink is swapped) */
  function espnPid(box) {
    if (!box) return '';
    var have = box.getAttribute('data-v3f-pid');
    if (have) return have;
    var im = box.querySelector(':scope > img.u-face-shot'), m = im && /\/headshots\/(nba|nfl)\/players\/full\/(\d+)\.png/.exec(im.getAttribute('src') || '');
    var pid = m ? m[1] + ':player:espn:' + m[2] : '';
    if (pid) box.setAttribute('data-v3f-pid', pid);
    return pid;
  }
  /* Keep the same identity on the avatar after replacing a hotlink. The
     board's exact ID takes precedence, including when names are duplicated. */
  function recordPid(box, exact) {
    // A recycled row that lost its exact ID must not match by name or by
    // an ESPN hotlink saved for the previous player.
    if (!exact) return box && box.__v3fBound ? null : espnPid(box);
    if (box) box.__v3fBound = true;
    if (box && box.getAttribute('data-v3f-pid') !== String(exact)) {
      var previous = espnPid(box);
      if (previous && previous !== String(exact)) {
        clear(box);
        box.querySelectorAll(':scope > img.u-face-shot, :scope > img.u-face-logo').forEach(function (n) { n.remove(); });
      }
      box.setAttribute('data-v3f-pid', String(exact));
    }
    return exact;
  }
  /* box: the card's avatar node (hub .u-face, slips .sb-av / .sb-face, player .v3p-avatar, or one added here) */
  function clear(box) {                                    /* no picture for this card (any more): back to the monogram */
    if (!box || !box.hasAttribute('data-v3f')) return;
    box.removeAttribute('data-v3f');
    box.classList.remove('v3f-on');
    box.querySelectorAll(':scope > .v3f-img, :scope > .v3f-badge').forEach(function (n) { n.remove(); });
  }
  function paint(box, f) {
    if (!box) return;
    if (!f) { clear(box); return; }
    var sig = f.i + '|' + f.t, i = f.i && !resting(f.i), t = f.t && !resting(f.t);      /* one that failed waits for its second try */
    if (box.getAttribute('data-v3f') === sig && (!i || box.querySelector(':scope > .v3f-img')) && (!t || box.querySelector(':scope > .v3f-badge'))) return;
    box.setAttribute('data-v3f', sig);
    box.classList.add('v3f');
    var face = 0, badge = 0;                                      /* the same address keeps its element */
    box.querySelectorAll(':scope > .v3f-img, :scope > .v3f-badge').forEach(function (n) {
      var src = FIRST && n.getAttribute('src'), isFace = n.classList.contains('v3f-img');
      if (src && isFace && !face && src === f.i) face = 1;
      else if (src && !isFace && !badge && src === f.t) badge = 1;
      else n.remove();
    });
    if (!face) box.classList.remove('v3f-on');
    if (i && !face) img('v3f-img', f.i, box);
    if (t && !badge) img('v3f-badge', f.t, box);
  }
  // A virtualized row can change IDs without replacing its text or nodes.
  // Take the previous face off before paint, then let the normal pass resolve
  // only the new sport and player. A price change for the same athlete is fine.
  function identityChanged(change) {
    var el = change.target, kind = change.attributeName, value = el.getAttribute(kind);
    if (change.oldValue === value || !el.isConnected) return false;
    if (kind === 'data-record' && sportOfKey(change.oldValue) === sportOfKey(value)) return false;
    if (!el.matches('tr[data-record], .h-player-head, .u-face, #hub-rows tr')) return false;
    var box = el.classList.contains('u-face') ? el : el.querySelector('.u-face');
    if (box) {
      clear(box);
      box.removeAttribute('data-v3f-pid');
      if (kind === 'data-face-id' && change.oldValue) box.__v3fBound = true;
      box.querySelectorAll(':scope > img.u-face-shot, :scope > img.u-face-logo').forEach(function (n) { n.remove(); });
    }
    return true;
  }
  function newBox(name, size, cls) {
    var s = D.createElement('span');
    s.className = 'u-face v3f v3f-new' + (cls ? ' ' + cls : '');
    s.style.setProperty('--face', size + 'px');
    s.setAttribute('aria-hidden', 'true');
    var i = D.createElement('i'); i.textContent = initials(name); s.appendChild(i);
    return s;
  }

  /* board rows: name + sport tag in the row's button */
  function boardRows(scope) {
    // The Form and Players views pass the same exact ids as the main board.
    scope.querySelectorAll('#u-hub .rx-body .u-face[data-rx-portrait], dialog.cs-sheet .u-face[data-rx-portrait], #v3-tool-section .pgd-face[data-rx-portrait]').forEach(function (box) {
      var sport = box.dataset.rxPortrait;
      if (WITH[sport]) paint(box, face(sport, box.dataset.name, recordPid(box, box.dataset.faceId)));
    });
    scope.querySelectorAll('#u-hub td.h-c-player').forEach(function (td) {
      var btn = td.querySelector(':scope > .h-player'); if (!btn) return;
      var b = btn.querySelector('b'), tr = td.closest('tr[data-record]');
      var sport = tr ? sportOfKey(tr.getAttribute('data-record')) : '', name = b ? b.textContent.trim() : '';
      if (!WITH[sport] || !name) return;
      var box = td.querySelector(':scope > .u-face'), f = face(sport, name, recordPid(box, tr && tr.dataset.faceId));
      if (!box) {
        if (!anyPics(sport)) return;
        var init = td.querySelector(':scope > .sc-bd-av');           /* board.js's desktop initial: replaced, never a second avatar */
        box = newBox(name, 32, 'h-face'); td.insertBefore(box, init || btn);
        if (init) init.remove();
      }
      paint(box, f);
    });
    scope.querySelectorAll('#u-hub .h-player-head').forEach(function (h) {
      var b = h.querySelector(':scope > b'), sp = h.querySelector(':scope > span:not(.u-face)');
      var name = b ? b.textContent.trim() : '', bits = sp ? sp.textContent.split(' · ') : [];
      var sport = SPORT_OF[(bits[bits.length - 1] || '').trim()] || '';
      if (!WITH[sport] || !name) return;
      if (h.dataset && h.dataset.v3fSport !== sport) h.dataset.v3fSport = sport;
      var box = h.querySelector(':scope > .u-face'), f = face(sport, name, recordPid(box, h.dataset && h.dataset.faceId));
      if (!box) { if (!anyPics(sport)) return; box = newBox(name, 24, 'h-face'); h.insertBefore(box, h.firstChild); }
      paint(box, f);
    });
  }
  /* the player card hero + its match strip */
  function playerCard(scope) {
    var head = scope.querySelector('#u-hub #hub-detail .h-card-head');
    if (!head) return;
    var title = head.querySelector('#hub-card-title'), name = ownText(title), detail = head.closest('#hub-detail');
    var k = detail ? detail.getAttribute('data-id') || '' : '', sport = sportOfKey(k), c = CARDS[k];
    var box = head.querySelector(':scope > .u-face, :scope > .v3p-avatar');
    if (!WITH[sport]) { if (box) clear(box); return; }         /* Unknown sport: the monogram, never another sport's face */
    /* the card is one exact record: its line doc's player id (or the NBA / NFL hotlink id) or no picture - never its name */
    var pid = recordPid(box, head.__v3Card ? head.__v3Card.pid : c && c.sport === sport && c.id);
    if (box) paint(box, pid ? face(sport, name, pid) : null);
    scope.querySelectorAll('#u-hub #hub-detail .sc-matchup__team').forEach(function (t) {
      var b = t.querySelector(':scope > b'), team = b ? b.textContent.trim() : '', logo = teamLogo(sport, team);
      var have = t.querySelector(':scope > .v3f-team');
      var before = tries(logo);
      if (!logo || (CREST && resting(logo))) { if (have) have.remove(); return; }
      if (have && have.getAttribute('data-src') === logo) return;
      if (have) have.remove();
      var im = D.createElement('img');
      im.className = 'v3f-team'; im.alt = ''; im.setAttribute('aria-hidden', 'true'); im.width = im.height = 128; im.decoding = 'async';
      im.setAttribute('data-src', logo);
      im.addEventListener('load', function () { im.classList.add('is-in'); });
      im.addEventListener('error', function () { if (CREST) failed(logo, before); im.remove(); });
      im.src = logo;
      if (im.complete && im.naturalWidth) im.classList.add('is-in');
      t.insertBefore(im, b);
    });
  }
  /* slip legs (studio, slip column, tray) and Auto-build cards */
  /* a leg names its own board record (slip-card's id): that record's player id, so two Dota players of one nickname never share a photo */
  function legPid(nm, sport, name) {
    var recs = CREST && window.ScoutV3.boardRecs && window.ScoutV3.boardRecs(), r = recs && recs[nm.getAttribute('data-id') || ''];
    return r && r.sport === sport && r.player && r.player.name === name ? String(r.player.id || '') : '';
  }
  function legs(scope) {
    scope.querySelectorAll('.u-leg').forEach(function (leg) {
      var nm = leg.querySelector('.u-leg-name'); if (!nm) return;
      var tag = nm.querySelector(':scope > i'), sport = tag ? SPORT_OF[tag.textContent.trim()] || '' : '', name = ownText(nm);
      var box = leg.querySelector('.sb-face > .u-face, :scope > .sb-av, .u-leg-name > .u-face');
      if (!box || !name) return;
      paint(box, face(sport, name, espnPid(box) || legPid(nm, sport, name)));                /* a leg is a current board offer of its tagged sport */
    });
    /* Auto-build cards: every leg is a current board offer (the hub drops a leg whose board row it does not have); the leg's sport
       is its own tag (the first part of its line "<Sport> · <event>"), its id the NBA / NFL hotlink where the hub draws one */
    scope.querySelectorAll('#u-hub .h-generated-card li').forEach(function (li) {
      var box = li.querySelector(':scope > .sb-av, :scope > .u-face'), who = li.querySelector('div > strong');
      var tag = li.querySelector('div > small'), name = who ? who.textContent.trim() : '';
      var sport = tag ? SPORT_OF[(tag.textContent.split(' · ')[0] || '').trim()] || '' : '';
      if (!box || !name) return;
      paint(box, face(sport, name, espnPid(box)));
    });
  }
  /* My picks rows (hub section and tray) */
  function picks(scope) {
    scope.querySelectorAll('.u-pick > button').forEach(function (btn) {
      var b = btn.querySelector(':scope > span > b'), sm = btn.querySelector(':scope > span > small');
      if (!b || !sm) return;
      var name = b.textContent.replace(/\s+(Over|Under)\s+\S+\s*$/, '').trim();
      var sport = SPORT_OF[(sm.textContent.split(' · ')[0] || '').trim()] || '';
      if (!WITH[sport] || !name) return;
      var box = btn.querySelector(':scope > .u-face'), pid = espnPid(box), f = face(sport, pid ? '' : name, pid);
      if (f && !pid) {                                       /* a receipt has no player id: only today's board player with that name
                                                                who plays for one of the receipt's two teams */
        var match = (sm.textContent.split(' · ').pop() || '').split(' vs ').map(function (x) { return x.trim(); });
        if (!f.team || match.indexOf(f.team) < 0) f = null;
      }
      if (!box) {
        if (!anyPics(sport)) return;
        box = newBox(name, 32); btn.insertBefore(box, btn.firstChild);
        var art = btn.closest('.u-pick'); if (art) art.classList.add('u-pick-face');   /* the row's face column (picks.css) */
      }
      paint(box, f);
    });
  }

  function researchClubs(scope){
    scope.querySelectorAll('#u-hub [data-rx-club]').forEach(function(slot){
      var sport=slot.getAttribute('data-rx-sport'), club=slot.getAttribute('data-rx-club');
      if(!WITH[sport] || !club)return;
      var logo=teamLogo(sport,club);
      if(!logo || typeof logo!=='string' || (slot.dataset.last===logo && slot.firstChild))return;
      if(resting(logo)){if(!slot.firstChild)slot.classList.remove('has-picture');return;}
      var before=tries(logo);slot.dataset.last=logo;
      var im=D.createElement('img');
      im.width=im.height=80;im.alt='';im.decoding='async';im.loading='lazy';im.referrerPolicy='no-referrer';
      im.onload=function(){slot.classList.add('has-picture');};
      im.onerror=function(){failed(logo,before);if(im.parentNode!==slot)return;slot.classList.remove('has-picture');im.remove();};
      im.src=logo;slot.replaceChildren(im);
    });
  }
  function pass() {
    timer = 0;
    try { boardRows(D); } catch (e) { /* pictures are optional */ }
    try { researchClubs(D); } catch (e) { /* optional club badges */ }
    try { playerCard(D); } catch (e) { /* " */ }
    try { legs(D); } catch (e) { /* " */ }
    try { picks(D); } catch (e) { /* " */ }
    try { if (window.ScoutV3.duos) window.ScoutV3.duos.photosReady(); } catch (e) { /* " */ }
  }
  var timer = 0;
  function schedule() { if (!timer) timer = (window.requestAnimationFrame || setTimeout)(pass); }

  if (PAGE === 'landing' || PAGE === 'record') return;      /* signed-out pages: no member board to read */
  if (window.MutationObserver) {
    new MutationObserver(function (list) {
      for (var j = 0; j < list.length; j++) {
        if (list[j].type === 'attributes' && identityChanged(list[j])) schedule();
      }
      if (FIRST) { if (Object.keys(TAKEN).length && dropped()) forget(); rowsNow(list); }
      for (var i = 0; i < list.length; i++) {
        var t = list[i].target;
        if (list[i].addedNodes.length && !(t.classList && (t.classList.contains('v3f') || t.classList.contains('sc-matchup__team')))) { schedule(); return; }
      }
    }).observe(D.documentElement, {childList: true, subtree: true, attributes: true, attributeOldValue: true,
      attributeFilter: ['data-face-id', 'data-record', 'data-rx-portrait']});
  }
  D.addEventListener('visibilitychange', function () { if (!D.hidden) { CRASH = {}; schedule(); if (FIRST) idleNext(); } });
  window.scoutFacesSettled = Promise.resolve();            /* nothing to wait for until a first board brings pictures */
  if (FIRST) {
    if (window.scoutFirstPics) Object.keys(window.scoutFirstPics).forEach(function (s) { takeFirst(s, true); });
    D.addEventListener('scout-first-pics', function (e) {
      if (e.detail) takeFirst(e.detail.sport, e.detail.now === true);
    });
  }
  setInterval(function () {
    if (D.hidden) return;
    Object.keys(SEEN).forEach(want);
  }, REFRESH_MS + 1000);
  if (D.readyState === 'loading') D.addEventListener('DOMContentLoaded', schedule); else schedule();
})();
