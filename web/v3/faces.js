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
     once (no fade on a repaint). */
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

  /* ---------------------------------------------------------------- the ready-picture lists */
  // A restart can return a team logo minutes before its player's photo. Only
  // recheck a visible missing CS2 face, never fetch an unverified file by name.
  var csCheck = 0, csRechecks = 0, retry = {}, attempts = {};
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
    }, 22500);
  }
  function want(sport, visibleMissing) {
    if (!WITH[sport] || PAGE === 'landing' || PAGE === 'record') return;
    SEEN[sport] = 1;
    if (sport === 'cs2' && !csCheck && csRechecks < 4 && !D.hidden) {
      csCheck = setTimeout(checkCS2, 22500);
    }
    var refresh = visibleMissing === true ? EMPTY_RETRY_MS : REFRESH_MS;
    if (LOADING[sport] || (LAST[sport] && Date.now() - LAST[sport] < refresh)) return;
    LOADING[sport] = 1; retryVisible(sport);
    var early = window.scoutEarlyImg && window.scoutEarlyImg[sport];
    if (early) delete window.scoutEarlyImg[sport];
    var req = early || fetch('/img/index/' + sport + '.json', {credentials: 'same-origin'}).then(function (r) {
      return r.ok ? r.json() : null;
    });
    req.then(function (d) {
      LOADING[sport] = 0; LAST[sport] = Date.now();
      if (d && d.p && d.n) {
        IDX[sport] = d;
        if (sport === 'cs2' && window.ScoutV3.duos) window.ScoutV3.duos.photosReady();
        if (!Object.keys(d.p).length) LAST[sport] = Date.now() - REFRESH_MS + EMPTY_RETRY_MS;
        schedule();
      }
    }, function () { LOADING[sport] = 0; LAST[sport] = Date.now(); });
  }
  /* one sport's list only. pid known -> that exact id or nothing (no name fallback); no pid -> that board's one player of that name */
  function bySport(sport, name, pid) {
    var d = IDX[sport];
    if (!d) return null;
    // A roster alias or a newly-added league needs an exact ID, even for a currently unique name.
    var byName = /^(nba|nfl|soccer|tennis|cs2)$/.test(sport);
    var id = pid || (byName && name && Object.prototype.hasOwnProperty.call(d.n, name) ? d.n[name] : null);
    var f = id && Object.prototype.hasOwnProperty.call(d.p, id) && d.p[id];
    return f ? {i: f[0] || '', t: f[1] || '', team: f[2] || ''} : null;
  }
  function face(sport, name, pid) {
    if (!sport || !WITH[sport]) return null;               /* unknown sport / a sport without pictures: the monogram */
    want(sport);
    var match = bySport(sport, String(name || '').trim(), pid ? String(pid) : '');
    // A retry may have expired with this sport filtered out or the app hidden.
    // Re-arm for an incomplete visible face even when the index itself is fresh.
    if (LAST[sport] && (!match || !match.i)) retryVisible(sport);
    return match;
  }
  function sportOfKey(k) { var s = String(k || '').split('|')[0]; return WITH[s] ? s : ''; }
  /* a sport whose board has pictures gives every row an avatar (the monogram where there is no picture), so names stay aligned */
  function anyPics(sport) { var d = IDX[sport]; if (!d) return false; if (d.__any == null) d.__any = Object.keys(d.p).length > 0; return d.__any; }
  function teamLogo(sport, team) {
    var d = IDX[sport];
    if (sport) want(sport);
    return d && d.tn && team ? d.tn[String(team).trim()] || '' : '';
  }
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
  function img(cls, src, box) {
    var im = D.createElement('img');
    im.className = cls; im.alt = ''; im.setAttribute('aria-hidden', 'true'); im.decoding = 'async';
    im.width = im.height = cls === 'v3f-img' ? 160 : 128;
    function loaded() {
      if (im.parentNode !== box) return;   /* a repaint superseded this request */
      im.classList.add('is-in');
      if (cls === 'v3f-img') box.classList.add('v3f-on');
      /* Keep the hub's existing picture until its own replacement is ready. */
      box.querySelectorAll(cls === 'v3f-img' ? ':scope > img.u-face-shot' : ':scope > img.u-face-logo').forEach(function (n) { n.remove(); });
    }
    im.addEventListener('load', loaded);
    im.addEventListener('error', function () {
      if (im.parentNode !== box) return;
      im.remove();
      if (cls === 'v3f-img') box.classList.remove('v3f-on');      /* the monogram under it stays */
    });
    box.appendChild(im);
    im.src = src;
    if (im.complete && im.naturalWidth) loaded();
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
    if (!exact) return espnPid(box);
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
    var sig = f.i + '|' + f.t;
    if (box.getAttribute('data-v3f') === sig && (!f.i || box.querySelector(':scope > .v3f-img'))) return;
    box.setAttribute('data-v3f', sig);
    box.classList.add('v3f');
    box.querySelectorAll(':scope > .v3f-img, :scope > .v3f-badge').forEach(function (n) { n.remove(); });
    box.classList.remove('v3f-on');
    if (f.i) img('v3f-img', f.i, box);
    if (f.t) img('v3f-badge', f.t, box);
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
    scope.querySelectorAll('#u-hub .rx-body .u-face[data-rx-portrait], dialog.cs-sheet .u-face[data-rx-portrait]').forEach(function (box) {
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
      if (!logo) { if (have) have.remove(); return; }
      if (have && have.getAttribute('data-src') === logo) return;
      if (have) have.remove();
      var im = D.createElement('img');
      im.className = 'v3f-team'; im.alt = ''; im.setAttribute('aria-hidden', 'true'); im.width = im.height = 128; im.decoding = 'async';
      im.setAttribute('data-src', logo);
      im.addEventListener('load', function () { im.classList.add('is-in'); });
      im.addEventListener('error', function () { im.remove(); });
      im.src = logo;
      if (im.complete && im.naturalWidth) im.classList.add('is-in');
      t.insertBefore(im, b);
    });
  }
  /* slip legs (studio, slip column, tray) and Auto-build cards */
  function legs(scope) {
    scope.querySelectorAll('.u-leg').forEach(function (leg) {
      var nm = leg.querySelector('.u-leg-name'); if (!nm) return;
      var tag = nm.querySelector(':scope > i'), sport = tag ? SPORT_OF[tag.textContent.trim()] || '' : '', name = ownText(nm);
      var box = leg.querySelector('.sb-face > .u-face, :scope > .sb-av, .u-leg-name > .u-face');
      if (!box || !name) return;
      paint(box, face(sport, name, espnPid(box)));                /* a leg is a current board offer of its tagged sport */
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
      if(!logo || typeof logo!=='string' || slot.dataset.last===logo)return;
      slot.dataset.last=logo;
      var im=D.createElement('img');
      im.width=im.height=80;im.alt='';im.decoding='async';im.loading='lazy';im.referrerPolicy='no-referrer';
      im.onload=function(){slot.classList.add('has-picture');};
      im.onerror=function(){slot.classList.remove('has-picture');im.remove();};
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
  }
  var timer = 0;
  function schedule() { if (!timer) timer = (window.requestAnimationFrame || setTimeout)(pass); }

  if (PAGE === 'landing' || PAGE === 'record') return;      /* signed-out pages: no member board to read */
  if (window.MutationObserver) {
    new MutationObserver(function (list) {
      for (var i = 0; i < list.length; i++) {
        var t = list[i].target;
        if (list[i].addedNodes.length && !(t.classList && (t.classList.contains('v3f') || t.classList.contains('sc-matchup__team')))) { schedule(); return; }
      }
    }).observe(D.documentElement, {childList: true, subtree: true});
  }
  D.addEventListener('visibilitychange', function () { if (!D.hidden) schedule(); });
  setInterval(function () {
    if (D.hidden) return;
    Object.keys(SEEN).forEach(want);
  }, REFRESH_MS + 1000);
  if (D.readyState === 'loading') D.addEventListener('DOMContentLoaded', schedule); else schedule();
})();
