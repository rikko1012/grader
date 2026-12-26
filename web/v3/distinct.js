/* v3 distinct.js - distinct-1220 (WAVE_B_SPEC.md section 4: Prop Grader-only features in Slip, My picks and the Genie).
   Runs after shell.js in the member bundle, only on a v3 page (ScoutV3 is defined). Keep everything inside this IIFE: a syntax error here
   would stop the whole bundle (tests/test_ui_v3_gate.py parses every bundle file). Served only while one of its flags is on (ui_v3.bundle).

   What it adds (display only; the hub keeps painting its own sections and this file decorates beside them, idempotently):
   - Slip check (D-N5, SCOUT_WB_SLIP_CHECK): under My slip, the server's count facts for the legs on the slip ("3 Unders in one match",
     "2 legs from one team", "1 of 4 legs is against Grader's side"), each leg's Grader read now, and "Explain this slip": the measured
     pairs that tie legs of one match, what changed since each leg was added, Grader's strongest leg. POST /api/upgrade/slip-explain
     once per slip change (debounced), from the legs the hub already holds (window.GraderDistinct, no other request).
   - Ask the Genie about this slip (K6 slip, SCOUT_WB_GENIE_SLIP + SCOUT_GENIE): four questions answered from the same saved facts,
     charged to the Genie's daily allowance only when answered. Launch part genieall: the member can type the question too.
   - My picks (SCOUT_WB_TRACK_WATCH / SCOUT_WB_MYPICKS): "Updates on your tracked picks" (definite changes before lock: line moved,
     Grader's side changed, the app pulled the line), "Line seen vs close" counts, "My tendencies" (shares of your own tracked picks, no
     outcomes), a close chip on each receipt and "Review this slip" on each settled slip.
   - Share card (D-N9, SCOUT_WB_SHARE_CARD): one image or text card per receipt, built from its saved forecast only (player, line, side,
     Grader's letter and model estimate on Grader's side, forecast time, Public Record link). No record, result or money on it. */
(function () {
  'use strict';
  if (!window.ScoutV3) return;
  var V = window.ScoutV3, esc = V.esc;
  var SIDE = {over: 'Over', under: 'Under'};
  /* the routes' own flags turn parts on: the Genie chips and Share stay hidden until an answer's `features` says they are on (each
     route answers its features; a route answering 403 / 404 turns its own part off) */
  var F = {slip: true, genie: false, watch: true, mypicks: true, share: false};
  var S = {sig: '', facts: null, factsSig: '', trySig: '', busy: false, timer: 0, open: false, genie: null, genieBusy: false, events: null, review: null,
           reviewRev: null, reviewAt: 0, eventsAt: 0, openReview: {}, typed: '', asked: '', perm: null, reviewWait: 0, explainWait: 0, explainTries: 0, gen: 0,
           of: null, old: false, odd: 0, again: 0, held: null};
  var REVIEW_TTL = 600000;          /* the server keeps my-review 10 minutes: a close saved after the page loaded shows within that */
  /* a busy / limited answer: wait what Retry-After says, at least `floor` seconds (my-review 60 s, the slip check 3 s) */
  function retryAfter(r, floor) { var s = r && r.retry ? parseInt(r.retry, 10) : 0; return Math.max(floor == null ? 60 : floor, isFinite(s) ? s : 0) * 1000; }

  function num(x) { return typeof x === 'number' && isFinite(x); }
  function pct1(p) { return num(p) ? (p * 100).toFixed(1) + '%' : '\u2014'; }
  function lineTxt(v) { if (!num(v)) return '\u2014'; var r = Math.round(v * 100) / 100; return String(r); }
  function $(id) { return document.getElementById(id); }
  function call(path, body) {
    var g = hub();
    if (!g || !g.request) return Promise.resolve({status: 0, doc: null});
    return g.request(path, body).then(function (doc) {
      return {status: 200, doc: doc};
    }, function (err) {
      return {status: err.status || 0, doc: err.doc || null, retry: err.retryAt ? Math.ceil((err.retryAt - Date.now()) / 1000) : 0};
    });
  }
  function hub() { return window.GraderDistinct || null; }
  /* review-1220: one copy of the /mine doc and an id -> receipt map, rebuilt only when the hub's doc changes (a new doc, or older
     pages added to it: hub stamp()). Before, every receipt button cloned the whole doc on every paint (~2 x N clones a tick). */
  var M = {stamp: null, doc: null, byId: new Map(), at: 0, built: false};
  function mineIdx() {
    var g = hub();
    if (!g) return M;
    var st = g.stamp ? g.stamp() : null, now = Date.now();
    /* an older hub without stamp(): one copy per paint at most (5 s) */
    if (st !== null && st === M.stamp && M.built) return M;
    if (st === null && M.built && now - M.at < 5000) return M;
    var doc = null;
    try { doc = g.mine(); } catch (e) { doc = null; }
    var byId = new Map();
    ((doc && doc.receipts) || []).forEach(function (r) { if (r && r.id != null) byId.set(r.id, r); });
    M = {stamp: st, doc: doc, byId: byId, at: now, built: true};
    return M;
  }
  function mineRev() {
    var g = hub();
    if (!g) return null;
    if (g.rev) { try { return g.rev(); } catch (e) { return null; } }
    var m = mineIdx().doc;
    return m ? m.rev : null;
  }
  function features(doc) {
    var f = doc && doc.features;
    if (!f) return;
    F.slip = f.slip_check !== false; F.genie = f.genie_slip === true; F.watch = f.track_watch !== false;
    F.mypicks = f.mypicks !== false; F.share = f.share_card !== false;
  }

  /* ------------------------------------------------------------------------------------------------ slip check + explain */
  function legsNow() {
    var g = hub();
    if (!g) return [];
    try { return g.legs() || []; } catch (e) { return []; }
  }
  /* live5-1225: the slip check and a Genie answer were made for the numbers each pick's row had. Once a row says others, what they said of the
     Grader's side, chance and line is left out (the facts about the picks themselves stay), the answer goes, and the check is asked for again
     at a moment of this page's own: many slips hold the same pick. */
  function said() { var g = hub(); try { return g && g.said ? g.said() : null; } catch (e) { return null; } }
  function moved(was, now) { return !!was && !!now && now.some(function (x, i) { return !!x && !!was[i] && x.of !== was[i].of; }); }
  function unlike(legs, now) {               /* the server was a step ahead of the rows on screen, or behind them */
    return !!now && (legs || []).some(function (f, i) {
      var x = now[i];
      return !!x && !!x.of && f.line_now != null && (f.line_now !== x.line || (f.grader_side || null) !== x.side || num(f.chance) && num(x.p) && Math.abs(f.chance - x.p) > 6e-4);
    });
  }
  var ANEW = 'The numbers on this slip changed. Ask again for the new ones.';
  function outdated() {
    var now = said();
    if (!S.facts || !now) return;
    if (moved(S.of, now)) { S.of = now; S.old = true; S.odd = 0; if (S.genie) S.genie = {sentences: [ANEW]}; }
    else if (S.old && !unlike(S.facts.legs, now)) S.old = false;                    /* the rows say now what the check said before them */
    if (S.old && !S.again && !S.busy) S.again = setTimeout(function () { S.again = 0; if (S.old) explainNow(); }, 1500 + Math.random() * 18500);
  }
  function bare(f) {                          /* the check without what it said of the rows */
    var out = {};
    Object.keys(f).forEach(function (k) { out[k] = f[k]; });
    out.summary = [String((f.summary || [])[0] || '').split(' \u00b7 ')[0].replace(/\.?$/, '.')];
    out.balance = (f.balance || []).filter(function (b) { return b.code !== 'against'; });
    out.legs = (f.legs || []).map(function (l) {
      var x = {};
      Object.keys(l).forEach(function (k) { x[k] = l[k]; });
      x.grader_side = null; x.on_side = false; if (x.state !== 'started') x.state = 'same';
      return x;
    });
    out.rechecks = []; out.strongest = null; out.notes = {pairs: (f.notes || {}).pairs};
    return out;
  }
  function heldAnswer() {                     /* an answer read a step ahead of the rows waits for them, nine seconds at most */
    var h = S.held;
    if (!h) return;
    if (!unlike(h.doc.read, said())) S.genie = h.doc;
    else if (Date.now() > h.until) S.genie = {sentences: [ANEW], quota: h.doc.quota};
    else return;
    S.held = null; S.genieBusy = false; paintSlip(); if (typing()) showAnswer();
  }
  function sigOf(legs) {
    return legs.map(function (l) { return [l.sport, l.book, l.row_id, l.side, l.line].join('|'); }).join(';');
  }
  function mounts() {
    var out = [], body = $('hub-studio-body');
    if (body && body.parentNode) {
      var a = $('dx-slip-studio');
      if (!a) { a = document.createElement('section'); a.id = 'dx-slip-studio'; a.className = 'dx-card dx-slip'; a.hidden = true; body.parentNode.insertBefore(a, body.nextSibling); }
      out.push(a);
    }
    var side = $('hub-slip-content');
    if (side && side.parentNode) {
      var b = $('dx-slip-aside');
      if (!b) { b = document.createElement('section'); b.id = 'dx-slip-aside'; b.className = 'dx-card dx-slip dx-compact'; b.hidden = true; side.parentNode.insertBefore(b, side.nextSibling); }
      out.push(b);
    }
    return out;
  }
  function readTile(f) {
    if (!f.grader_side) return '<span class="dx-read dx-none">\u2014</span>';
    var tone = f.on_side ? 'good' : 'poor';
    var tile = f.std ? '' : f.letter ? '<i class="dx-tile">' + esc(f.letter) + '</i>' : '<i class="dx-tile dx-lean">Lean</i>';
    return '<span class="dx-read dx-' + tone + '">' + tile + '<b>' + esc(SIDE[f.grader_side]) + '</b>' +
      (f.chance != null ? '<em>' + pct1(f.chance) + '</em>' : '') + (f.std ? '<small>' + esc(f.std) + '</small>' : '') + '</span>';
  }
  function legRow(f) {
    var moved = f.state === 'moved' ? ' <small class="dx-moved">now ' + esc(lineTxt(f.line_now)) + '</small>' : '';
    var gone = f.state === 'gone' ? ' <small class="dx-moved">not listed now</small>' : f.state === 'started' ? ' <small class="dx-moved">started</small>' : '';
    return '<li class="dx-leg' + (f.on_side ? ' is-on' : f.grader_side ? ' is-against' : '') + '"><div><strong>' + esc(f.player) + ' ' +
      esc(SIDE[f.side] || '') + ' ' + esc(lineTxt(f.line)) + '</strong>' + moved + gone + '<small>' + esc([f.stat_label, f.period_label].filter(Boolean).join(' \u00b7 ')) +
      '</small></div>' + readTile(f) + '</li>';
  }
  /* genieall: the member types the question in the open explanation; the words typed live in S.typed and are put back after a repaint */
  function typing() { return / genieall /.test(' ' + (document.documentElement.getAttribute('data-launch') || '') + ' '); }
  function plain(t) { return String(t).replace(/That wish is outside my lamp\.\s*/, '').replace(/[\ud83c-\ud83e][\udc00-\udfff]/g, '').trim(); }
  var ASKS = [['Which pick is weakest?', 'Weakest pick'], ['Are any in the same game?', 'Same game'], ['What could sink this slip?', 'Risks'],
              ['Which leg does Grader like most?', 'Strongest pick'], ['What changed since I added them?', 'Changes']];
  function askHtml() {
    var g = S.genie, out;
    if (S.perm) {
      out = '<div class="dx-gem" role="dialog" aria-label="Let Google\u2019s Gemini read your questions?" tabindex="-1"><h4>Let Google\u2019s Gemini read your questions?</h4>' +
        '<p>Google\u2019s AI works out what you mean. It gets only the question, not your name, email, account or slips.</p>' +
        '<div><button type="button" data-dx="genie-ok" data-id="0">Not now</button><button type="button" data-dx="genie-ok" data-id="1">Allow</button></div>' +
        '<a href="/privacy" target="_blank" rel="noopener">Privacy Policy</a></div>';
    } else {
      out = '<div class="dx-chips" role="group" aria-label="Suggested questions">' + ASKS.map(function (q) {
        return '<button type="button" class="dx-chip" data-dx="genie" data-q="' + esc(q[0]) + '" aria-pressed="' + (S.asked === q[0] && !!g) + '"' + (S.genieBusy ? ' aria-disabled="true"' : '') + '>' + esc(q[1]) + '</button>';
      }).join('') + '</div><div class="dx-ask-out" role="status" aria-live="polite">' + (S.genieBusy ? '<div class="dx-genie-w"><p>Checking this slip\u2026</p></div>' :
        g ? '<div class="dx-genie-a">' + (g.sentences || []).map(function (t) { return '<p>' + esc(plain(t)) + '</p>'; }).join('') +
          (g.quota && num(g.quota.remaining_questions) ? '<small>' + esc(String(g.quota.remaining_questions)) + ' Genie questions left today</small>' : '') + '</div>' : '') + '</div>';
    }
    return '<form class="dx-genie dx-ask" data-dx-ask novalidate><div class="dx-ask-row"><input type="text" maxlength="300" autocomplete="off" enterkeyhint="go" placeholder="Ask about this slip" aria-label="Ask about this slip">' +
      '<button type="submit"' + (S.genieBusy ? ' aria-disabled="true"' : '') + '>Ask</button></div>' + out + '</form>';
  }
  function genieHtml() {
    if (!F.genie || !S.facts) return '';
    if (typing()) return askHtml();
    var g = S.genie, qs = ['Why do these legs go together?', 'What could sink this slip?', 'What changed since I added them?', 'Which leg does Grader like most?'];
    var ans = g ? '<div class="dx-genie-a" role="status">' + (g.intro ? '<p class="dx-genie-intro">' + esc(g.intro) + '</p>' : '') +
      (g.sentences || []).map(function (s) { return '<p>' + esc(s) + '</p>'; }).join('') +
      (g.quota && num(g.quota.remaining_questions) ? '<small>' + esc(String(g.quota.remaining_questions)) + ' Genie questions left today</small>' : '') + '</div>' : '';
    return '<div class="dx-genie"><h4>Ask the Genie about this slip</h4><div class="dx-chips">' + qs.map(function (q) {
      return '<button type="button" class="dx-chip" data-dx="genie" data-q="' + esc(q) + '"' + (S.genieBusy ? ' disabled' : '') + '>' + esc(q) + '</button>';
    }).join('') + '</div>' + ans + '</div>';
  }
  function slipHtml(f, compact) {
    var head = (f.summary || [])[0] || '';
    var bal = (f.balance || []).map(function (b) { return '<li data-code="' + esc(b.code) + '">' + esc(b.text) + '</li>'; }).join('');
    var pairs = (f.pairs || []).map(function (p) { return '<li class="dx-pair dx-' + esc(p.kind) + '">' + esc(p.text) + '</li>'; }).join('');
    /* review-1220: the "nothing to report" sentences come from the server (notes) and only when true for every leg; a leg whose board
       could not be read is never described as unchanged or unpaired */
    var notes = f.notes || {};
    var rec = (f.rechecks || []).map(function (r) { return '<li>' + esc(r.text) + '</li>'; }).join('') ||
      (notes.rechecks ? '<li>' + esc(notes.rechecks) + '</li>' : '');
    var legs = '<ol class="dx-legs">' + (f.legs || []).map(legRow).join('') + '</ol>';
    var explain = '<div class="dx-explain"' + (S.open ? '' : ' hidden') + '>' +
      ((pairs || notes.pairs) ? '<h4>How these legs go together</h4><ul class="dx-list">' + (pairs || '<li>' + esc(notes.pairs) + '</li>') + '</ul>' : '') +
      (rec ? '<h4>Since you added them</h4><ul class="dx-list">' + rec + '</ul>' : '') +
      (f.strongest ? '<p class="dx-strong">' + esc(f.strongest.text) + '</p>' : '') + genieHtml() +
      '<p class="dx-foot">From Grader\'s saved board data. Track rechecks every leg before it saves.</p></div>';
    return '<header><span class="dx-kicker">Slip check</span><h3>' + esc(head) + '</h3></header>' +
      (bal ? '<ul class="dx-facts">' + bal + '</ul>' : '<p class="dx-calm">No two legs share a side in one match, a team or a player.</p>') +
      (compact ? '' : legs) +
      '<button type="button" class="dx-btn" data-dx="explain" aria-expanded="' + (S.open ? 'true' : 'false') + '">' + (S.open ? 'Hide the explanation' : 'Explain this slip') + '</button>' +
      explain;
  }
  function paintSlip() {
    var legs = legsNow(), ms = mounts(), n = legs.length;
    var f = S.facts && S.factsSig === sigOf(legs) ? S.facts : null;    /* review-1220: never the earlier slip's facts */
    if (f) outdated();
    if (f && S.old) f = bare(f);
    ms.forEach(function (m) {
      var show = F.slip && !!f && n >= 2;
      if (m.hidden !== !show) m.hidden = !show;
      if (!show) return;
      var html = slipHtml(f, m.id === 'dx-slip-aside');
      if (m.__dx !== html) {
        var was = m.querySelector('[data-dx-ask] input'), on = was && was === document.activeElement, at = on ? was.selectionStart : 0;
        var row = m.querySelector('.dx-ask .dx-chips'), left = row ? row.scrollLeft : 0;
        m.innerHTML = html; m.__dx = html;
        var inp = m.querySelector('[data-dx-ask] input');
        if (inp) { inp.value = S.typed; if (on) { inp.focus({preventScroll: true}); try { inp.setSelectionRange(at, at); } catch (e) { /* keeps the end */ } } }
        row = m.querySelector('.dx-ask .dx-chips'); if (row && left) row.scrollLeft = left;
      }
    });
  }
  function explainNow() {
    var legs = legsNow();
    if (!F.slip || legs.length < 2 || S.busy) { paintSlip(); return; }
    var sig = sigOf(legs), from = said();
    S.busy = true;
    call('slip-explain', {legs: legs}).then(function (r) {
      S.busy = false;
      if (r.status === 403 || r.status === 404) { F.slip = false; S.facts = null; paintSlip(); return; }
      if (r.status === 200 && r.doc && sig === sigOf(legsNow())) { features(r.doc); if (S.factsSig !== sig || !typing()) { S.genie = null; S.perm = null; } S.facts = r.doc; S.factsSig = sig; S.sig = sig; S.explainTries = 0;
        var now = said(), late = moved(from, now) || unlike(r.doc.legs, now) && ++S.odd <= 3;      /* read a step before or after the rows: the next one */
        S.of = now; S.old = !!late; if (!late) S.odd = 0; }
      else if (r.status === 200 && legsNow().length >= 2) { clearTimeout(S.timer); S.timer = setTimeout(explainNow, 300); }   /* legs changed meanwhile */
      else if (r.status !== 200 && S.explainTries < 5) {
        /* review-1220: busy / limited / failed: ask again after Retry-After (at least 3 s), at most 5 times for one slip */
        S.explainTries++; S.explainWait = Date.now() + retryAfter(r, 3); S.sig = '';
      }
      paintSlip();
    });
  }
  function watchSlip() {
    var legs = legsNow(), sig = sigOf(legs);
    if (S.held && sig !== S.factsSig) { S.held = null; S.genieBusy = false; }
    heldAnswer();
    if (sig !== S.trySig) { S.trySig = sig; S.explainTries = 0; S.explainWait = 0; }
    if (sig !== S.sig) {
      if (legs.length < 2) { S.sig = sig; S.facts = null; S.genie = null; S.perm = null; paintSlip(); return; }
      paintSlip();                               /* the block hides at once: its facts belong to the earlier legs */
      if (Date.now() < S.explainWait) return;    /* a busy answer: wait out its Retry-After */
      clearTimeout(S.timer); S.timer = setTimeout(explainNow, 700); S.sig = sig;
    } else if (S.facts) paintSlip();          /* the hub repainted its section: keep the block in place */
  }
  function askGenie(q, allow) {
    var legs = legsNow(), sig = sigOf(legs), all = typing();
    q = String(q || '').trim();
    if (S.genieBusy || legs.length < 2) return;
    if (all) {
      S.asked = q; S.perm = null;
      if (!q) { S.genie = {sentences: ['Type a question about this slip first.']}; paintSlip(); return; }
    }
    S.genieBusy = true; paintSlip();
    var from = said(), body = {legs: legs, question: q};
    if (all) { if (allow === undefined) body.ask_first = true; else body.ai_permission = allow; }
    call('genie-slip', body).then(function (r) {
      S.genieBusy = false;
      if (all && sig !== sigOf(legsNow())) { paintSlip(); return; }          /* the answer belongs to the earlier picks */
      if (r.status === 403 || r.status === 404) F.genie = false;
      else if (all && r.status === 200 && r.doc && r.doc.ai_permission === 'ask' && !r.doc.sentences) S.perm = {q: q, at: Date.now()};
      else if (r.status === 200 && r.doc && moved(from, said())) S.genie = {sentences: [ANEW], quota: r.doc.quota};
      else if (r.status === 200 && r.doc && unlike(r.doc.read, said())) { S.held = {doc: r.doc, until: Date.now() + 9000}; S.genieBusy = true; }
      else if (r.status === 200 && r.doc) S.genie = r.doc;
      else if (r.status === 429 && r.doc && r.doc.error === 'daily_limit_reached') S.genie = {sentences: ['Today\'s Genie questions are used up. They come back tomorrow (UTC).'], quota: r.doc.quota};
      else if (all) S.genie = {sentences: [r.status === 429 ? 'Too many questions in a minute. Try again shortly.' : r.status === 413 ? 'Keep the question under 300 characters.' : 'Answers are not available right now. Try again.']};
      paintSlip();
      if (all) showAnswer();
    });
  }
  function showAnswer() {
    mounts().forEach(function (m) {
      var o = m.hidden ? null : m.querySelector(S.perm ? '.dx-gem' : '.dx-genie-a');
      if (!o || !o.getClientRects().length) return;
      if (S.perm) o.focus({preventScroll: true});
      o.scrollIntoView({block: 'nearest'});
    });
  }

  /* ------------------------------------------------------------------------------------------------ My picks */
  function picksMount() {
    var body = $('hub-picks-body');
    if (!body || !body.parentNode) return null;
    var p = $('dx-picks');
    if (!p) { p = document.createElement('section'); p.id = 'dx-picks'; p.className = 'dx-picks'; p.hidden = true; body.parentNode.insertBefore(p, body); }
    return p;
  }
  function sectionShown() { var s = $('hub-picks-section'); return !!(s && !s.hidden); }
  function loadPicks(force) {
    if (!sectionShown()) return;
    var now = Date.now();
    if (F.watch && (force || now - S.eventsAt > 120000)) {
      S.eventsAt = now;
      call('pick-events').then(function (r) {
        if (r.status === 404) { F.watch = false; S.events = null; }
        else if (r.status === 200 && r.doc) { features(r.doc); S.events = r.doc.events || []; }
        paintPicks();
      });
    }
    var rev = mineRev();
    /* a new receipt revision, or the server's 10-minute slot gone by (closes saved after the page loaded: review-1220) */
    if (F.mypicks && rev != null && (rev !== S.reviewRev || now - S.reviewAt > REVIEW_TTL) && now >= S.reviewWait) {
      S.reviewRev = rev; S.reviewAt = now;
      call('my-review').then(function (r) {
        if (r.status === 404) { F.mypicks = false; S.review = null; }
        else if (r.status === 200 && r.doc) { features(r.doc); S.review = r.doc; }
        else { S.reviewRev = null; S.reviewWait = Date.now() + retryAfter(r); }   /* busy / limited: ask again after a minute at least */
        paintPicks();
      });
    }
  }
  function closeBar(c) {
    var n = c.n || 1, w = function (k) { return (100 * (c[k] || 0) / n).toFixed(1) + '%'; };
    return '<div class="dx-bar" aria-hidden="true"><i class="dx-good" style="width:' + w('better') + '"></i><i class="dx-near" style="width:' + w('same') +
      '"></i><i class="dx-poor" style="width:' + w('worse') + '"></i></div>';
  }
  function eventsHtml() {
    if (!F.watch || !S.events || !S.events.length) return '';
    return '<section class="dx-card dx-events"><header><span class="dx-kicker">Before lock</span><h3>Updates on your tracked picks</h3></header><ul>' +
      S.events.slice(0, 12).map(function (e) {
        return '<li data-kind="' + esc(e.kind) + '"><button type="button" class="dx-ev" data-dx="open-receipt" data-id="' + esc(e.receipt_id) + '">' + esc(e.text) + '</button></li>';
      }).join('') + '</ul><p class="dx-foot">Grader keeps checking each tracked pick until its match starts. Your receipt keeps the line you tracked.</p></section>';
  }
  function reviewHtml() {
    var R = S.review;
    if (!F.mypicks || !R) return '';
    var out = '';
    var c = R.close_summary;
    if (c) {
      out += '<section class="dx-card dx-close"><header><span class="dx-kicker">Line seen vs close</span><h3>' + esc(c.better) + ' of ' + esc(c.n) +
        ' at a better line than the close</h3></header>' + closeBar(c) + '<p>' + esc(c.text) + '</p></section>';
    }
    var t = R.tendencies;
    if (t && t.lines && t.lines.length) {
      out += '<section class="dx-card dx-tend"><header><span class="dx-kicker">Private to you</span><h3>My tendencies</h3></header><ul class="dx-list">' +
        t.lines.map(function (l) { return '<li>' + esc(l.text) + '</li>'; }).join('') + '</ul>' +
        (t.by_sport && t.by_sport.length > 1 ? '<p class="dx-chips">' + t.by_sport.map(function (s) { return '<span class="dx-chip is-static">' + esc(s.name) + ' ' + esc(s.picks) + '</span>'; }).join('') + '</p>' : '') +
        '<p class="dx-foot">Counts of the picks you tracked, newest ' + esc(t.picks) + '. Results stay in your receipts.</p></section>';
    }
    return out;
  }
  function relWord(rel) { return rel === 'better' ? 'better line' : rel === 'worse' ? 'worse line' : 'same line'; }
  function receiptOf(id) { return mineIdx().byId.get(id) || null; }
  function decorateReceipts() {
    var body = $('hub-picks-body');
    if (!body) return;
    var close = (S.review && S.review.close) || {};
    body.querySelectorAll('[data-u="pick"][data-id]').forEach(function (btn) {
      var id = btn.getAttribute('data-id'), art = btn.closest('.u-pick') || btn.parentNode;
      if (!art) return;
      var c = F.mypicks ? close[id] : null, r = receiptOf(id);
      var html = (c ? '<span class="dx-chip dx-rel-' + esc(c.rel) + '">Close ' + esc(lineTxt(c.close)) + ' \u00b7 ' + esc(relWord(c.rel)) + '</span>' : '') +
        (F.share && r && shareable(r) ? '<button type="button" class="dx-chip dx-share-btn" data-dx="share" data-id="' + esc(id) + '">Share</button>' : '');
      var box = art.querySelector(':scope > .dx-rx');
      if (!html) { if (box) box.remove(); return; }
      if (!box) { box = document.createElement('div'); box.className = 'dx-rx'; art.appendChild(box); }
      if (box.__dx !== html) { box.innerHTML = html; box.__dx = html; }
    });
    var slips = (S.review && S.review.slips) || {};
    body.querySelectorAll('.h-picks-group').forEach(function (g) {
      var ids = [].map.call(g.querySelectorAll('[data-u="pick"][data-id]'), function (b) { return b.getAttribute('data-id'); });
      var recs = ids.map(receiptOf).filter(Boolean);
      if (!F.mypicks || !recs.length || recs.some(function (r) { return r.status === 'pending'; })) return;
      var head = g.querySelector('header');
      var sid = recs[0].slip_id;
      if (head && !head.querySelector('.dx-review-btn')) {
        var b = document.createElement('button'); b.type = 'button'; b.className = 'dx-chip dx-review-btn'; b.setAttribute('data-dx', 'review'); b.setAttribute('data-id', sid);
        head.appendChild(b);
      }
      var btn = head && head.querySelector('.dx-review-btn'), open = !!S.openReview[sid];
      if (btn) { btn.textContent = open ? 'Hide review' : 'Review this slip'; btn.setAttribute('aria-expanded', open ? 'true' : 'false'); }
      var box = g.querySelector(':scope > .dx-review');
      if (!open) { if (box) box.remove(); return; }
      var chk = slips[sid];
      var html = '<table><thead><tr><th>Leg</th><th>Model estimate when tracked</th><th>Line seen vs close</th><th>Final</th></tr></thead><tbody>' +
        recs.map(function (r) {
          var c = close[r.id];
          var est = r.on_side === false ? 'Grader\'s side ' + (SIDE[r.scout_side] || '\u2014') : pct1(r.displayed_p);
          return '<tr><td><b>' + esc(r.player) + ' ' + esc(SIDE[r.side] || '') + ' ' + esc(lineTxt(r.line)) + '</b><small>' + esc(r.stat_label || '') + '</small></td><td data-label="Model estimate when tracked">' + esc(est) +
            '</td><td data-label="Line seen vs close">' + (c ? esc(lineTxt(r.line)) + ' vs ' + esc(lineTxt(c.close)) + ' <span class="dx-rel-' + esc(c.rel) + '">' + esc(relWord(c.rel)) + '</span>' : '\u2014') +
            '</td><td data-label="Final">' + (num(r.final) ? esc(lineTxt(r.final)) + ' <small>' + esc(r.status === 'hit' ? 'went your way' : r.status === 'miss' ? 'went the other way' : r.status) + '</small>' : esc(r.status === 'void' ? 'void' : '\u2014')) + '</td></tr>';
        }).join('') + '</tbody></table>' +
        (chk && chk.checked_at ? '<p class="dx-foot">Rechecked at Track ' + esc(new Date(chk.checked_at).toLocaleString()) + '.</p>' : '');
      if (!box) { box = document.createElement('div'); box.className = 'dx-review'; g.appendChild(box); }
      if (box.__dx !== html) { box.innerHTML = html; box.__dx = html; }
    });
  }
  function paintPicks() {
    var p = picksMount();
    if (!p) return;
    var html = sectionShown() ? eventsHtml() + reviewHtml() : '';
    if (p.hidden !== !html) p.hidden = !html;
    if (p.__dx !== html) { p.innerHTML = html; p.__dx = html; }
    decorateReceipts();
    openFromHash();
  }
  function openFromHash() {
    var m = /^#(?:scout)?\/picks\?(?:.*&)?receipt=([A-Za-z0-9_-]{4,64})/.exec(location.hash);
    if (!m || S.hashDone === m[1]) return;
    var btn = document.querySelector('#hub-picks-body [data-u="pick"][data-id="' + m[1] + '"]');
    if (!btn) return;
    S.hashDone = m[1];
    if (btn.getAttribute('aria-expanded') !== 'true') btn.click();
    btn.scrollIntoView({block: 'center'});
    var id = m[1], again = function () {                  /* the hub repaints My picks and resets its scroll after a route: follow it */
      var b = document.querySelector('#hub-picks-body [data-u="pick"][data-id="' + id + '"]');
      if (b) b.scrollIntoView({block: 'center'});
    };
    setTimeout(again, 450); setTimeout(again, 1200);
  }

  /* ------------------------------------------------------------------------------------------------ share card (saved forecast) */
  function shareable(r) { return !!(r && r.player && SIDE[r.side] && num(r.line)); }
  function shareFacts(r) {
    var on = r.on_side !== false && r.scout_side === r.side;
    var shown = r.grade === undefined ? r.forecast_grade : r.grade;        /* std-1: the letter the member saw, never the model's own on another line or before its payout */
    var std = on && r.std && r.std.text ? r.std.text : null, g = !std && shown && !/^lean$/i.test(shown) ? shown : null;
    var read = on ? (std ? std : g ? g + ' ' + SIDE[r.side] : 'Lean ' + SIDE[r.side]) : (SIDE[r.scout_side] ? 'Grader\'s side: ' + SIDE[r.scout_side] : null);
    var p = on && num(r.displayed_p) ? r.displayed_p : null;
    var at = r.forecast_at || r.tracked_at;
    var when = at ? new Date(at).toLocaleString(undefined, {month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit', timeZoneName: 'short'}) : '';
    return {title: r.player + ' ' + SIDE[r.side] + ' ' + lineTxt(r.line), market: [r.stat_label, r.period_label].filter(Boolean).join(' \u00b7 '),
            app: r.platform_label || '', read: read, letter: on && !std ? (g || 'Lean') : null, chance: p, when: when, sport: r.sport};
  }
  function shareText(f) {
    return [f.title + ' ' + f.market + (f.app ? ' (' + f.app + ')' : ''),
            f.read ? 'Prop Grader: ' + f.read + (f.chance != null ? ' \u00b7 model estimate ' + pct1(f.chance) : '') : '',
            f.when ? 'Forecast saved ' + f.when : '',
            document.documentElement.hasAttribute('data-no-record') ? location.origin : 'Public Record: ' + location.origin + '/record'].filter(Boolean).join('\n');
  }
  function drawCard(f) {
    var c = document.createElement('canvas'), W = 1080, Hh = 1080;
    c.width = W; c.height = Hh;
    var x = c.getContext('2d');
    var g = x.createLinearGradient(0, 0, W, Hh);
    g.addColorStop(0, '#0C1430'); g.addColorStop(0.55, '#141B3D'); g.addColorStop(1, '#2A1F6B');
    x.fillStyle = g; x.fillRect(0, 0, W, Hh);
    var acc = getComputedStyle(document.documentElement).getPropertyValue('--sc-accent').trim() || '#4CC8F0';
    x.fillStyle = acc; x.fillRect(80, 96, 120, 8);
    var font = '"Outfit", system-ui, sans-serif';
    x.fillStyle = '#9AA5BB'; x.font = '600 34px ' + font; x.fillText(((f.app ? f.app + ' \u00b7 ' : '') + f.market).slice(0, 52), 80, 176);
    x.fillStyle = '#FFFFFF'; x.font = '700 76px ' + font;
    wrap(x, f.title, 80, 280, W - 160, 88);
    if (f.letter) {
      x.fillStyle = tileColor(f.letter); round(x, 80, 520, 180, 180, 28); x.fill();
      x.fillStyle = '#05121A'; x.font = '800 ' + (f.letter.length > 2 ? 64 : 96) + 'px ' + font; x.textAlign = 'center'; x.fillText(f.letter, 170, 645); x.textAlign = 'left';
    }
    x.fillStyle = '#E9ECF2'; x.font = '700 120px ' + font;
    if (f.chance != null) x.fillText(pct1(f.chance), f.letter ? 300 : 80, 650);
    x.fillStyle = '#9AA5BB'; x.font = '500 34px ' + font;
    x.fillText(f.chance != null ? 'Prop Grader model estimate' : (f.read || ''), f.letter ? 300 : 80, 708);
    if (f.when) x.fillText('Forecast saved ' + f.when, 80, 860);
    x.fillStyle = '#A9B6CE'; x.font = '600 34px ' + font; x.fillText(location.host + (document.documentElement.hasAttribute('data-no-record') ? '' : '/record \u00b7 Public Record'), 80, 940);
    return c;
  }
  /* the letter tile's colour follows the letter (green A/B, amber C, red D/F, indigo Lean), as the board's value colours do */
  function tileColor(l) {
    var c = String(l || '').charAt(0);
    return c === 'A' || c === 'B' ? '#5BD69A' : c === 'C' ? '#F2B84B' : c === 'D' || c === 'F' ? '#F07A7A' : '#8C9BFF';
  }
  function wrap(x, text, X, Y, maxW, lh) {
    var words = String(text).split(' '), line = '', y = Y;
    for (var i = 0; i < words.length; i++) {
      var t = line ? line + ' ' + words[i] : words[i];
      if (x.measureText(t).width > maxW && line) { x.fillText(line, X, y); line = words[i]; y += lh; } else line = t;
    }
    if (line) x.fillText(line, X, y);
  }
  function round(x, X, Y, w, h, r) {
    x.beginPath(); x.moveTo(X + r, Y); x.arcTo(X + w, Y, X + w, Y + h, r); x.arcTo(X + w, Y + h, X, Y + h, r); x.arcTo(X, Y + h, X, Y, r); x.arcTo(X, Y, X + w, Y, r); x.closePath();
  }
  function openShare(id) {
    var r = receiptOf(id);
    if (!r || !shareable(r)) return;
    var f = shareFacts(r), text = shareText(f), canvas = drawCard(f);
    var d = $('dx-share');
    if (!d) { d = document.createElement('dialog'); d.id = 'dx-share'; d.className = 'dx-sheet'; document.body.appendChild(d); }
    d.innerHTML = '<form method="dialog"><button class="dx-x" aria-label="Close share card">\u00d7</button></form><h3>Share this pick</h3>' +
      '<div class="dx-share-img"></div><pre class="dx-share-text"></pre><div class="dx-share-acts">' +
      '<button type="button" class="dx-btn" data-dx="share-image">Share image</button><button type="button" class="dx-btn dx-ghost" data-dx="share-copy">Copy text</button></div>' +
      '<p class="dx-foot">Built from the forecast saved when you tracked this pick.</p>';
    var img = new Image(); img.alt = f.title + ' share card'; img.src = canvas.toDataURL('image/png');
    d.querySelector('.dx-share-img').appendChild(img);
    d.querySelector('.dx-share-text').textContent = text;
    d.__dx = {text: text, canvas: canvas, name: (f.title.replace(/[^A-Za-z0-9]+/g, '-') + '.png')};
    if (d.showModal) d.showModal(); else d.setAttribute('open', '');
  }
  function shareImage(d) {
    var s = d.__dx;
    if (!s) return;
    s.canvas.toBlob(function (blob) {
      var file = blob && window.File ? new File([blob], s.name, {type: 'image/png'}) : null;
      if (file && navigator.canShare && navigator.canShare({files: [file]})) {
        navigator.share({files: [file], text: s.text}).catch(function () {});
      } else {
        var a = document.createElement('a'); a.href = s.canvas.toDataURL('image/png'); a.download = s.name; document.body.appendChild(a); a.click(); a.remove();
      }
    }, 'image/png');
  }

  /* ------------------------------------------------------------------------------------------------ wiring */
  document.addEventListener('click', function (e) {
    var t = e.target.closest && e.target.closest('[data-dx]');
    if (!t) return;
    var k = t.getAttribute('data-dx');
    if (k === 'explain') { S.open = !S.open; if (S.open) explainNow(); else paintSlip(); }
    else if (k === 'genie') { S.typed = ''; mounts().forEach(function (m) { var i = m.querySelector('[data-dx-ask] input'); if (i) i.value = ''; }); askGenie(t.getAttribute('data-q')); }
    else if (k === 'genie-ok') { if (S.perm && Date.now() - S.perm.at > 700) askGenie(S.perm.q, t.getAttribute('data-id') === '1'); }   /* not the finger that pressed Ask */
    else if (k === 'share') openShare(t.getAttribute('data-id'));
    else if (k === 'share-image') shareImage($('dx-share'));
    else if (k === 'share-copy') {
      var d = $('dx-share');
      if (d && d.__dx && navigator.clipboard) navigator.clipboard.writeText(d.__dx.text).then(function () { V.toast && V.toast('Copied'); }, function () {});
    } else if (k === 'review') { var id = t.getAttribute('data-id'); S.openReview[id] = !S.openReview[id]; decorateReceipts(); }
    else if (k === 'open-receipt') {
      var b = document.querySelector('#hub-picks-body [data-u="pick"][data-id="' + t.getAttribute('data-id') + '"]');
      if (b) { if (b.getAttribute('aria-expanded') !== 'true') b.click(); b.scrollIntoView({block: 'center', behavior: 'smooth'}); }
    }
  });
  document.addEventListener('input', function (e) { if (e.target.closest && e.target.closest('[data-dx-ask]')) S.typed = e.target.value; });
  document.addEventListener('submit', function (e) {
    var f = e.target;
    if (!f.hasAttribute || !f.hasAttribute('data-dx-ask')) return;
    e.preventDefault();
    var i = f.querySelector('input'); S.typed = i.value;
    if (window.matchMedia && window.matchMedia('(pointer: coarse)').matches) i.blur();         /* the keyboard would lie over the answer */
    askGenie(i.value);
  });
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && S.perm && e.target.closest && e.target.closest('[data-dx-ask]')) { e.preventDefault(); askGenie(S.perm.q, false); }
  });
  function tick() {
    if (!hub()) return;
    watchSlip();
    if (sectionShown()) { loadPicks(false); paintPicks(); }
  }
  V.onHub(function () {
    tick();
    setInterval(tick, 1500);
    document.addEventListener('scout-live-slip', tick);      /* live5-1225: a pick's row says other numbers: at once, not at the next look */
    var body = $('hub-picks-body');
    if (window.MutationObserver) {
      var mo = new MutationObserver(function () { if (sectionShown()) { decorateReceipts(); openFromHash(); } });
      var watchBody = function () { var b = $('hub-picks-body'); if (b && !b.__dxObs) { b.__dxObs = 1; mo.observe(b, {childList: true}); } };
      watchBody(); if (!body) setTimeout(watchBody, 2000);
    }
  });
})();
