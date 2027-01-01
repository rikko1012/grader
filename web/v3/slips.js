/* v3 slips.js - owned by page group B (slips).
   Scope: Slip Studio (#hub-studio-section), the slip column (.h-slip), book dialog, share card.
   Runs after shell.js in the same bundle, only on a v3 page (ScoutV3 is defined). Keep everything inside this IIFE: a syntax
   error here would stop the whole bundle (tests/test_ui_v3_gate.py parses every bundle file). Use the page's existing data and
   controls only (no mock data, no new API).

   What it does (display only; every node the hub renders stays, with its id and listeners):
   - Slips band: the title, the hub's own sync line and its My slip actions (+ Add player props, Download lineup image) move into
     one lit band above the tabs.
   - My slip: an aside with "This slip" (read from the entries on screen: platform, entry type, picks, payout, checked time) and the
     hub's "Before you track". Each leg gets an initials avatar (when it has no face) and its read (chance, grade or Lean) set at the
     right as the board row reads; the original read text stays in the leg for screen readers.
   - Auto-build: the hub's own controls are grouped into two panels; each <select> gets a segmented control that sets that select
     and fires its change event (the select stays the source of truth); the Generate block becomes the batch rail, mirroring the
     hub's live summary line. */
(function () {
  'use strict';
  if (!window.ScoutV3) return;
  var V = window.ScoutV3, esc = V.esc;
  var DL = '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M10 3.5v9M6 9l4 4 4-4M4 16.5h12"/></svg>';

  function initials(name) {
    var parts = String(name || '').trim().split(/\s+/).filter(Boolean);
    if (!parts.length) return '';
    return (parts.length > 1 ? parts[0].charAt(0) + parts[parts.length - 1].charAt(0) : parts[0].charAt(0)).toUpperCase();
  }
  function textOf(el) {                                    /* own text only (no child elements such as the sport tag) */
    var s = '';
    if (!el) return s;
    el.childNodes.forEach(function (n) { if (n.nodeType === 3) s += n.nodeValue; });
    return s.trim();
  }

  /* ---------------------------------------------------------------- leg decoration (studio + column) */
  var READ = /^(.*?)\s*((?:\d+(?:\.\d+)?%)|--)\s*$/;
  function readChip(label) {
    var g = /^([A-F][+-]?) (Over|Under)$/.exec(label);
    if (g) return '<span class="sc-grade sc-grade--sm"' + (g[1].charAt(0) === 'C' ? ' data-tier="c"' : '') + '>' + esc(g[1]) + '</span>';
    if (/^Lean (Over|Under)$/.test(label)) return '<span class="sc-grade sc-grade--sm sc-grade--lean">' + esc(label) + '</span>';
    return '';
  }
  function decorateLeg(leg) {
    if (leg.classList.contains('sb-dec')) return;
    leg.classList.add('sb-dec');
    var name = leg.querySelector('.u-leg-name');
    if (name) {
      var face = name.querySelector('.u-face');
      if (face) {
        var wrap = document.createElement('span'); wrap.className = 'sb-face';
        wrap.appendChild(face); leg.insertBefore(wrap, leg.firstChild);   /* the hub's own face node (its image load / fallback handlers are document-wide) */
      } else {
        var av = document.createElement('span'); av.className = 'sb-av'; av.setAttribute('aria-hidden', 'true');
        av.textContent = initials(textOf(name)); leg.insertBefore(av, leg.firstChild);
      }
    }
    /* the period stays one token ("Maps 1-2", "Full game"): never broken after its hyphen (the Nov 6 wrap rule); same text */
    var pick = leg.querySelector('.u-leg-pick');
    if (pick) [].slice.call(pick.childNodes).forEach(function (n) {
      if (n.nodeType !== 3) return;
      var m2 = /(·\s*)([^·]+?)\s*$/.exec(n.nodeValue);
      if (!m2 || !m2[2].trim()) return;
      var at = n.nodeValue.length - m2[0].length + m2[1].length, tail = n.splitText(at), rest = tail.nodeValue.replace(/\s+$/, '');
      var sp = document.createElement('span'); sp.className = 'sb-per'; sp.textContent = rest;
      tail.nodeValue = tail.nodeValue.slice(rest.length);
      tail.before(sp);
    });
    var meta = leg.querySelector('.u-leg-meta'), first = meta && meta.firstChild;
    if (!first || first.nodeType !== 3) return;
    var raw = first.nodeValue, rest = '', cut = raw.indexOf(' · ');
    if (cut >= 0) { rest = raw.slice(cut); raw = raw.slice(0, cut); }
    var m = READ.exec(raw.trim());
    if (!m || !m[1]) return;
    var label = m[1].trim(), chance = m[2] === '--' ? '—' : m[2], chip = readChip(label);
    var src = document.createElement('span'); src.className = 'sb-src'; src.textContent = raw;
    meta.replaceChild(src, first);
    if (rest) {
      var sep = document.createElement('span'); sep.className = 'sb-sep'; sep.textContent = ' · ';
      src.after(sep);
      var tail = rest.slice(3);
      if (tail) sep.after(document.createTextNode(tail));
    }
    if (!meta.textContent.replace(src.textContent, '').trim()) meta.classList.add('sb-only-src');
    var read = document.createElement('span'); read.className = 'sb-read'; read.setAttribute('aria-hidden', 'true');
    read.innerHTML = '<b class="sc-num">' + esc(chance) + '</b><small>' + (chip ? 'Model estimate' : esc(label)) + '</small>' + chip;
    leg.appendChild(read);
  }
  /* each leg's stake, from the board record it was added from (the hub's own leg id: sport|event|player|stat|period|platform|side|line)
     and only on Grader's side: the stake the board row and the card state for that line. No record on the board now = no stake shown. */
  var legIx = {n: -1, map: {}};
  function legIndex() {
    var recs = V.boardRecs ? V.boardRecs() : {}, keys = Object.keys(recs);
    if (keys.length === legIx.n) return legIx.map;
    var map = {};
    keys.forEach(function (k) {
      var r = recs[k];
      if (!r || !r.scout || !r.scout.side) return;
      map[[r.sport, r.event.id, r.player.id || r.player.name, r.market.stat, r.market.period, r.offer.platform, r.scout.side, r.offer.line].join('|')] = r;
    });
    legIx = {n: keys.length, map: map};
    return map;
  }
  function nowMs() {
    return window.scoutNow ? window.scoutNow() : Date.now();                /* the server's clock (upgrade.js), not the phone's */
  }
  function fmtLock(iso) {
    var ms = iso ? Date.parse(iso) - nowMs() : NaN;
    if (!isFinite(ms)) return null;
    if (ms <= 0) return {text: 'Started', cls: 'is-started', ms: ms};
    var mins = Math.round(ms / 60000);
    if (mins > 24 * 60) return null;
    if (mins < 60) return {text: 'Starts in ' + Math.max(1, mins) + 'm', cls: 'is-soon', ms: ms};
    var h = Math.floor(mins / 60), m = mins % 60;
    return {text: 'Starts in ' + h + 'h' + (m ? ' ' + m + 'm' : ''), cls: '', ms: ms};
  }
  function legStake(leg) {
    var x = leg.querySelector('[data-u="leg-x"]'), read = leg.querySelector('.sb-read');
    if (!x || !read) return;
    /* A validated draft with no stake must stay that way. legIndex keys
       omit the provider revision, so use the matching row's clock too. */
    var checked = leg.dataset.draftTerms === '1';
    var r = checked ? null : legIndex()[x.getAttribute('data-id')];
    /* live lock countdown pill (PickFinder builder parity, peers.md #17) */
    var lock = checked ? fmtLock(leg.dataset.draftLock) : r && r.event ? fmtLock(r.event.lock_utc || r.event.start_utc) : null;
    var lkEl = leg.querySelector('.sb-lock'), pick = leg.querySelector('.u-leg-pick');
    if (lock && pick) {
      if (!lkEl) { lkEl = document.createElement('span'); lkEl.className = 'sb-lock'; pick.appendChild(lkEl); }
      var cls = 'sb-lock' + (lock.cls ? ' ' + lock.cls : '');
      if (lkEl.className !== cls) lkEl.className = cls;
      if (lkEl.textContent !== lock.text) lkEl.textContent = lock.text;
    } else if (lkEl) {
      lkEl.remove();
    }
    if (!V.stakeOf) return;
    // An unverified legacy row key omits the revision and cannot fund a board allocation.
    var st = !checked && r && r.scout && r.scout.stake_basis === 'board' ? null : leg.dataset.stake || (r ? V.stakeOf(r, null) : null);
    var have = read.querySelector('.sb-stake');
    if (st == null) { if (have) have.remove(); return; }
    var html = (checked && leg.dataset.stakeBasis === 'board' && Number(st) > 0 ? 'Board stake' : 'Stake') + ' <b>' + esc(st) + 'U</b>';
    if (!have) { have = document.createElement('small'); have.className = 'sb-stake'; read.appendChild(have); }
    if (have.innerHTML !== html) have.innerHTML = html;
    if (r && V.leanOnly && V.leanOnly(r)) {
      var g = read.querySelector('.sc-grade'), lab = 'Lean ' + (r.scout.side === 'over' ? 'Over' : 'Under');
      if (!g) read.insertAdjacentHTML('beforeend', '<span class="sc-grade sc-grade--sm sc-grade--lean">' + esc(lab) + '</span>');
      var sm = read.querySelector(':scope > small:not(.sb-stake)');
      if (sm && /^(No grade: )?No grade yet$/.test(sm.textContent)) sm.textContent = 'Model estimate';   /* the leg's own read is "No grade: No grade yet" (upgrade.js) */
    }
  }
  function decorateCard(li) {                               /* Auto-build slip cards: initials when the leg has no face */
    if (li.classList.contains('sb-dec')) return;
    li.classList.add('sb-dec');
    if (li.querySelector('.u-face')) return;
    var who = li.querySelector('div > strong');
    var av = document.createElement('span'); av.className = 'sb-av'; av.setAttribute('aria-hidden', 'true');
    av.textContent = initials(who && who.textContent); li.insertBefore(av, li.firstChild);
  }

  /* ---------------------------------------------------------------- "This slip" (read from the entries on screen) */
  function paintSummary(sec) {
    var card = sec.querySelector('.sb-sum--slip');
    if (!card) return;
    var entries = sec.querySelectorAll('#hub-studio-body .u-entry');
    if (!entries.length) { card.hidden = true; return; }
    var rows = [];
    entries.forEach(function (e) {
      var h = e.querySelector('.u-entry-h > span'), type = e.querySelector('.u-entry-h .u-seg [aria-pressed="true"]');
      var picks = e.querySelectorAll('.u-leg').length, pay = null;
      e.querySelectorAll('.u-slip-metrics b').forEach(function (b) { if (!pay && /×$/.test(b.textContent.trim())) pay = b.textContent.trim(); });
      rows.push([textOf(h) + (type ? ' · ' + type.textContent.trim() : ''), picks + (picks === 1 ? ' pick' : ' picks') + (pay ? ' · ' + pay : '')]);
    });
    /* weakest-link callout + earliest lock across legs on screen */
    var ix = legIndex(), lowest = null, startedN = 0, soonest = null;
    sec.querySelectorAll('#hub-studio-body .u-leg').forEach(function (leg) {
      var b = leg.querySelector('.sb-read > b'), nm = leg.querySelector('.u-leg-name');
      var pct = b ? parseFloat(b.textContent) : NaN;
      if (isFinite(pct) && (!lowest || pct < lowest.pct)) lowest = {pct: pct, name: textOf(nm) || 'Pick'};
      /* the pick's own time, as its pill says it (legStake). The index knows Grader's side at the line of the last board only: a pick on
         the other side, or one whose line or start moved, was left out and a later game was named. */
      var x = leg.querySelector('[data-u="leg-x"]'), checked = leg.dataset.draftTerms === '1', r = !checked && x && ix[x.getAttribute('data-id')];
      var lk = checked ? fmtLock(leg.dataset.draftLock) : r && r.event ? fmtLock(r.event.lock_utc || r.event.start_utc) : null;
      if (lk) {
        if (lk.ms <= 0) startedN++;
        else if (!soonest || lk.ms < soonest.ms) soonest = lk;
      }
    });
    if (lowest && sec.querySelectorAll('#hub-studio-body .u-leg').length >= 2) {
      rows.push(['Lowest chance', lowest.name + ' · ' + lowest.pct.toFixed(1) + '%']);
    }
    if (startedN > 0) rows.push(['First lock', startedN + (startedN === 1 ? ' pick started' : ' picks started')]);
    else if (soonest) rows.push(['First lock', soonest.text.replace(/^Starts /, '')]);
    var st = sec.querySelector('#hub-studio-body .u-status p span');
    var at = st && /Checked (.+?)\.?$/.exec(st.textContent.trim());
    if (at) rows.push(['Checked', at[1]]);
    var html = '<h3>This slip</h3><dl>' + rows.map(function (r) { return '<div><dt>' + esc(r[0]) + '</dt><dd class="sc-num">' + esc(r[1]) + '</dd></div>'; }).join('') + '</dl>';
    if (card.innerHTML !== html) card.innerHTML = html;
    card.hidden = false;
  }

  /* ---------------------------------------------------------------- "Check a slip you have" (PLAN 6.7 / peers #11) */
  function normName(s) { return String(s || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/ø/gi, 'o').replace(/ł/gi, 'l').toLowerCase().replace(/[^a-z0-9]/g, ''); }
  function buildQuickCheck(aside) {
    if (!aside || aside.querySelector('.sb-check')) return;
    var box = document.createElement('details');
    box.className = 'sb-check';
    box.innerHTML =
      '<summary>Check a slip you have</summary>' +
      '<div class="sb-check__body">' +
        '<p class="sb-check__hint">Enter 1–6 player names (comma or new line) to find their open lines. Each line shows the Grader’s side.</p>' +
        '<textarea class="sb-check__in" rows="2" placeholder="e.g. donk, m0NESY, LeBron" aria-label="Player names to check"></textarea>' +
        '<div class="sb-check__acts">' +
          '<button type="button" class="sb-check__go">Find props</button>' +
          '<button type="button" class="sb-check__clr">Clear</button>' +
        '</div>' +
        '<div class="sb-check__out" aria-live="polite"></div>' +
      '</div>';
    aside.appendChild(box);
    var inp = box.querySelector('.sb-check__in'), out = box.querySelector('.sb-check__out');
    /* every open line this page has read so far */
    function openRows() {
      var recs = V.boardRecs ? V.boardRecs() : {};
      return Object.keys(recs).map(function (k) { return {k: k, r: recs[k]}; }).filter(function (x) {
        var r = x.r;
        return r && r.player && r.offer && (r.offer.platform === 'prizepicks' || r.offer.platform === 'underdog') &&
          r.market && r.market.line_type === 'standard' && r.scout && r.scout.side;
      });
    }
    function hitsOf(rows, raw) {
      var q = normName(raw);
      return q.length >= 2 ? rows.filter(function (x) { return normName(x.r.player.name).indexOf(q) >= 0; }) : [];
    }
    function sportName(id) {
      var i = document.querySelector('#hub-generation-sports input[value="' + id + '"]'), n = i && i.parentNode.querySelector('span');
      return n && n.firstChild && n.firstChild.nodeType === 3 && n.firstChild.nodeValue.trim() || id.toUpperCase();
    }
    /* the page reads one board at first: a name it does not hold is looked for on the others too, two boards at a time, and no
       further than the last name found. A board read in the last 45 s is not asked for again. */
    var asked = 0;
    function search() {
      var names = String(inp.value || '').split(/[\n,;]+/).map(function (x) { return x.trim(); }).filter(Boolean).slice(0, 6);
      var tok = ++asked, B = window.GraderBoard, rows = openRows(), failed = [];
      if (!names.length) { out.innerHTML = ''; return; }
      var missing = function () { return names.some(function (n) { return normName(n).length >= 2 && !hitsOf(rows, n).length; }); };
      var left = B && missing() ? B.sports().slice() : [];
      if (!left.length) { paint(names, rows, failed); return; }
      out.innerHTML = '<p class="sb-check__none">Looking\u2026</p>';
      (function next() {
        Promise.all(left.splice(0, 2).map(function (s) {
          return B.load(s).then(function (ok) { if (!ok) failed.push(s); }, function () { failed.push(s); });
        })).then(function () {
          if (tok !== asked) return;                                  /* another search, or Clear, came after this one */
          rows = openRows();
          if (left.length && missing()) next(); else paint(names, rows, failed);
        });
      })();
    }
    function paint(names, rows, failed) {
      var none = failed.length ? 'No line found yet: ' + (failed.length > 3 ? 'some sports' : failed.map(sportName).join(', ')) + ' did not load. Tap Find props to try again.' : 'No open PrizePicks or Underdog line ' + (window.GraderBoard ? 'right now.' : 'on the loaded boards.');
      out.innerHTML = names.map(function (raw) {
        var q = normName(raw), hits = hitsOf(rows, raw);
        hits.sort(function (a, b) { return (b.r.scout.p_side || 0) - (a.r.scout.p_side || 0); });
        if (!hits.length) return '<div class="sb-check__grp"><strong>' + esc(raw) + '</strong><p class="sb-check__none">' + esc(none) + '</p></div>';
        /* one group per player: a surname can be two people, and each line stands under the name it belongs to */
        var who = [], at = {};
        hits.forEach(function (x) {
          var id = x.r.sport + '|' + normName(x.r.player.name) + '|' + ((x.r.event || {}).id || '');
          if (!at[id]) who.push(at[id] = {name: x.r.player.name, team: (x.r.player || {}).team || '', hits: []});
          at[id].hits.push(x);
        });
        var exact = who.filter(function (w) { return normName(w.name) === q; });
        if (exact.length) who = exact;
        var pair = function (w) { return w.name.indexOf(' + ') > 0 ? 1 : 0; };      /* the player before a line on two players together */
        who.sort(function (a, b) { return pair(a) - pair(b); });
        return who.slice(0, 4).map(function (w) {
          return '<div class="sb-check__grp"><strong>' + esc(w.name) + (who.length > 1 && typeof w.team === 'string' && w.team ? ' <small>' + esc(w.team) + '</small>' : '') + '</strong><ul>' + w.hits.slice(0, 4).map(function (x) {
            var r = x.r, side = r.scout.side === 'over' ? 'Over' : 'Under', c = r.scout.p_side, p = typeof c === 'number' && isFinite(c) ? ' · ' + (c * 100).toFixed(1) + '%' : '';
            var plat = r.offer.platform === 'prizepicks' ? 'PrizePicks' : 'Underdog';
            var g = r.scout.grade && !r.scout.letter_held ? '<span class="sc-grade sc-grade--sm">' + esc(r.scout.grade) + '</span>' : '';
            var own = window.scoutOwnAdd ? window.scoutOwnAdd(r) : '';               /* a pick for the member's own slip at 0U says so before the tap */
            return '<li><span class="sb-check__m"><b>' + esc(side + ' ' + r.offer.line + ' ' + (r.market.stat_label || r.market.stat)) + '</b><small>' + esc(plat + ' · ' + (r.market.period_label || r.market.period) + p) + '</small></span>' + g +
              '<button type="button" class="sb-check__add" data-hub="add" data-id="' + esc(x.k) + '"' + (own ? ' data-own-0u' : '') + ' aria-label="' + esc(own || 'Add ' + r.player.name + ' ' + side + ' ' + r.offer.line) + '">' + (own && !(window.scoutSize && window.scoutSize.on()) ? 'Add 0U' : '+ Add') + '</button></li>';
          }).join('') + '</ul></div>';
        }).join('') + (who.length > 4 ? '<p class="sb-check__none">' + (who.length === 5 ? '1 more player matches “' : (who.length - 4) + ' more players match “') + esc(raw) + '”. Type the full name.</p>' : '');
      }).join('');
      if (window.scoutAdded) window.scoutAdded();                                 /* a line that is on the slip already says so */
    }
    box.querySelector('.sb-check__go').addEventListener('click', search);
    box.querySelector('.sb-check__clr').addEventListener('click', function () { asked++; inp.value = ''; out.innerHTML = ''; inp.focus(); });
  }

  /* ---------------------------------------------------------------- Auto-build: quick presets, sport shortcuts & segmented controls */
  var PRESETS = [
    {id: '2p', label: '2-Pick Power', sub: 'All picks hit', count: '2', entry: 'power', slips: '4'},
    {id: '3f', label: '3-Pick Flex', sub: 'Balanced', count: '3', entry: 'flex', slips: '4'},
    {id: '4f', label: '4-Pick Flex', sub: 'Higher payout', count: '4', entry: 'flex', slips: '4'},
    {id: '6f', label: '6-Pick Max', sub: 'Big upside', count: '6', entry: 'flex', slips: '2'}
  ];
  function entryValFor(sel, mode) {
    if (!sel) return '';
    var want = mode === 'power' ? ['power', 'standard'] : ['flex', 'insured'];
    for (var i = 0; i < want.length; i++) {
      var o = sel.querySelector('option[value="' + want[i] + '"]');
      if (o && !o.disabled) return want[i];
    }
    return '';
  }
  function setSelectValue(sel, val) {
    if (!sel || !val || sel.value === val) return false;
    var o = sel.querySelector('option[value="' + val + '"]');
    if (!o || o.disabled) return false;
    sel.value = val;
    sel.dispatchEvent(new Event('input', {bubbles: true}));
    sel.dispatchEvent(new Event('change', {bubbles: true}));
    return true;
  }
  function syncPresets(sec) {
    var qs = sec.querySelector('.sb-quickstart');
    if (!qs) return;
    var bSel = document.getElementById('hub-generation-book');
    var cSel = document.getElementById('hub-generation-count');
    var tSel = document.getElementById('hub-generation-type');
    var sSel = document.getElementById('hub-generation-slips');
    var isUd = !!(bSel && bSel.value === 'underdog');
    qs.querySelectorAll('.sb-qs-book[data-book]').forEach(function (b) {
      b.setAttribute('aria-pressed', String(!!(bSel && bSel.value === b.getAttribute('data-book'))));
    });
    qs.querySelectorAll('button[data-preset]').forEach(function (b) {
      var p = PRESETS.filter(function (x) { return x.id === b.getAttribute('data-preset'); })[0];
      if (!p) return;
      var tv = entryValFor(tSel, p.entry);
      var on = !!(cSel && cSel.value === p.count && sSel && sSel.value === p.slips && (!tv || (tSel && tSel.value === tv)));
      b.setAttribute('aria-pressed', String(on));
      if (p.id === '2p') {
        var lbl = b.querySelector('b'), want = isUd ? '2-Pick Std' : '2-Pick Power';
        if (lbl && lbl.textContent !== want) lbl.textContent = want;
      }
    });
  }
  function syncSportBar(sec) {
    var sp = document.getElementById('hub-generation-sports');
    var bar = sp && sp.querySelector('.sb-sport-bar');
    var visible = [], shown = 0, all = 0, changed = false;
    if (sp) {
      [].slice.call(sp.querySelectorAll(':scope > label')).forEach(function (lab) {
        var cb = lab.querySelector('input[type="checkbox"]');
        if (!cb) return;
        var n = lab.querySelector('.h-gen-n');
        /* put away only when it is known to have nothing here: its own count says 0, or the hub marked it (data-empty). A sport this page
           has not read is not an empty one, and the board's own row of sports says nothing about it: Slips can be opened first. */
        var hide = !!(n && n.getAttribute('data-zero') === 'true') || lab.getAttribute('data-empty') === 'true';
        all++; if (!hide) shown++;
        if (lab.classList.contains('sb-sport-empty') !== hide) { lab.classList.toggle('sb-sport-empty', hide); changed = true; }
        if (!hide && !cb.disabled) visible.push(cb);
      });
      var noneEl = sp.querySelector('.sb-sport-none');
      var showNone = all > 0 && !shown;
      if (showNone && !noneEl) {
        noneEl = document.createElement('p');
        noneEl.className = 'sb-sport-none';
        noneEl.textContent = 'No open lines on this platform right now.';
        sp.appendChild(noneEl);
      } else if (noneEl && noneEl.hidden !== !showNone) {
        noneEl.hidden = !showNone;
      }
    }
    var on = visible.filter(function (i) { return i.checked; }).length;
    var txt = on + ' / ' + visible.length;
    if (bar) {
      var nEl = bar.querySelector('.sb-sport-n');
      if (nEl && nEl.textContent !== txt) nEl.textContent = txt;
      var allB = bar.querySelector('[data-sb-sports="all"]'), wantAllDis = !visible.length || on === visible.length;
      var clrB = bar.querySelector('[data-sb-sports="none"]'), wantClrDis = on === 0;
      if (allB && allB.disabled !== wantAllDis) allB.disabled = wantAllDis;
      if (clrB && clrB.disabled !== wantClrDis) clrB.disabled = wantClrDis;
    }
    if (changed) sp.dispatchEvent(new CustomEvent('scout-sports'));      /* the hub names the same sports in the summary */
    syncJump(sec);
  }
  /* the chip counts the sports the summary at the foot of the page names */
  function syncJump(sec) {
    var jump = sec.querySelector('.sb-qs-jump-n'), p = document.getElementById('hub-generation-summary'), n = +(p && p.dataset.sports) || 0;
    var jTxt = n + (n === 1 ? ' sport' : ' sports');
    if (jump && jump.textContent !== jTxt) jump.textContent = jTxt;
  }

  var NUMBERED = /^(\d+) (?:slips?|picks?)$/;
  function syncSeg(sel) {
    var seg = sel.parentNode.querySelector('.sb-seg[data-for="' + sel.id + '"]');
    if (!seg) return;
    var opts = [].slice.call(sel.options), num = opts.every(function (o) { return NUMBERED.test(o.textContent.trim()); });
    var key = opts.map(function (o) { return o.value + '|' + o.textContent + '|' + o.disabled; }).join(';');
    if (seg.dataset.key !== key) {
      seg.dataset.key = key;
      seg.classList.toggle('is-num', num);
      seg.classList.toggle('is-wrap', opts.length > 3 && !num);
      seg.innerHTML = opts.map(function (o) {
        var t = o.textContent.trim(), short = num ? NUMBERED.exec(t)[1] : t;
        return '<button type="button" data-v="' + esc(o.value) + '"' + (o.disabled ? ' disabled' : '') + (short !== t ? ' aria-label="' + esc(t) + '"' : '') + '>' + esc(short) + '</button>';
      }).join('');
    }
    seg.querySelectorAll('button').forEach(function (b) { b.setAttribute('aria-pressed', String(b.getAttribute('data-v') === sel.value)); });
  }
  function syncAll(sec) {
    sec.querySelectorAll('.sb-panel select').forEach(syncSeg);
    syncPresets(sec);
    syncSportBar(sec);
  }

  var SUMMARY_TAIL = {};
  function mirrorSummary(sec) {
    var p = document.getElementById('hub-generation-summary'), big = sec.querySelector('.sb-big'), dl = sec.querySelector('.sb-rail .sb-sum');
    if (!p || !big || !dl) return;
    syncJump(sec);
    var parts = p.textContent.split(' · '), type = document.getElementById('hub-generation-type');
    var typeText = type && type.selectedOptions[0] ? type.selectedOptions[0].textContent.trim() : '';
    if (parts.length < 3) {                                  /* "Select at least one sport ..." */
      big.innerHTML = esc(p.textContent) + '<small></small>'; dl.innerHTML = ''; return;
    }
    var rules = [], bm = sec.querySelector('.bm-b[aria-pressed=true]:not([data-id=top])'), build = bm ? parts.pop() : '';   /* bm-1: the build has its own row */
    var pairs = bm && /^(corr|game)$/.test(bm.getAttribute('data-id'));
    if (pairs) rules.push('Same-game picks');
    [['hub-generation-games'], ['hub-generation-repeats', '!allow'], ['hub-generation-lines'], ['hub-generation-awphs', 'out']].forEach(function (r) {
      var s = document.getElementById(r[0]);
      if (!s || !s.selectedOptions[0] || (r[1] && (r[1] === '!allow' ? s.value === 'allow' : s.value !== r[1])) || (pairs && r[0] === 'hub-generation-games')) return;
      if (r[0] === 'hub-generation-awphs') { if (s.closest('[hidden]') || !sec.querySelector('#hub-generation-sports input[value=cs2]:checked')) return; rules.push('No AWPer headshots'); return; }
      if (r[0] === 'hub-generation-lines' && s.value === 'all') return;
      rules.push(s.selectedOptions[0].textContent.trim());
    });
    var row = function (k, v) { return v ? '<div><dt>' + esc(k) + '</dt><dd>' + esc(v) + '</dd></div>' : ''; };
    big.innerHTML = esc(parts[0]) + '<small>' + esc((build ? [build] : []).concat(parts.slice(1)).join(' · ')) + '</small>';
    dl.innerHTML = row('Build', build) + row('Platform', parts[1] + (typeText ? ' · ' + typeText : '')) + row('Sports', parts[2]) + row('Rules', rules.join(' · ')) +
      (parts.length > 3 ? row('Filter', parts.slice(3).join(' · ')) : '');
  }

  function buildGenerator(sec) {
    var gen = sec.querySelector('.h-generator'), controls = gen && gen.querySelector('.h-generator-controls');
    if (!gen || !controls || gen.querySelector('.sb-bcols')) return;
    var cols = document.createElement('div'); cols.className = 'sb-bcols';
    var build = document.createElement('div'); build.className = 'sb-build';
    var rail = document.createElement('div'); rail.className = 'sb-rail'; document.documentElement.classList.add('sc-rail');   /* shell.css */
    cols.appendChild(build); cols.appendChild(rail);
    var panels = [], cur = null;
    var sports = document.getElementById('hub-generation-sports');
    [].slice.call(controls.children).forEach(function (el) {
      if (el.classList.contains('h-generator-step')) {
        cur = document.createElement('section'); cur.className = 'sb-panel'; cur.setAttribute('aria-label', (el.textContent || '').replace(/^\s*\d+\s*/, '').trim());
        panels.push(cur); cur.appendChild(el);
        if (panels.length === 1 && sports) cur.appendChild(sports);
        return;
      }
      if (el.classList.contains('h-generation-submit')) { rail.appendChild(el); return; }
      if (cur) cur.appendChild(el);
    });
    /* Above-the-fold Quick-Config bar: platform pill switcher + live sports jump + 1-tap slip presets */
    var qs = document.createElement('div');
    qs.className = 'sb-quickstart';
    qs.innerHTML =
      '<div class="sb-qs-top">' +
        '<div class="sb-qs-books" role="group" aria-label="Slip platform">' +
          '<button type="button" class="sb-qs-book" data-book="prizepicks" aria-pressed="false">PrizePicks</button>' +
          '<button type="button" class="sb-qs-book" data-book="underdog" aria-pressed="false">Underdog</button>' +
        '</div>' +
        '<button type="button" class="sb-qs-jump"><span class="sb-qs-jump-n sc-num"></span><span class="sb-qs-jump-t">Customize</span></button>' +
      '</div>' +
      '<p class="sb-qs-h">Quick setup</p>' +
      '<div class="sb-presets" role="group" aria-label="Quick slip presets">' +
        PRESETS.map(function (p) {
          return '<button type="button" class="sb-preset" data-preset="' + esc(p.id) + '" aria-pressed="false"><b>' + esc(p.label) + '</b><small>' + esc(p.sub) + '</small></button>';
        }).join('') +
      '</div>';
    var modesEl = document.getElementById('hub-build-modes');
    if (modesEl && modesEl.parentNode === gen) gen.insertBefore(qs, modesEl);
    else build.appendChild(qs);
    panels.forEach(function (pn) { build.appendChild(pn); });
    /* instant All / Clear sport selection bar inside #hub-generation-sports */
    if (sports && !sports.querySelector('.sb-sport-bar')) {
      var leg = sports.querySelector('legend');
      var bar = document.createElement('div');
      bar.className = 'sb-sport-bar';
      bar.innerHTML = '<span class="sb-sport-n sc-num" aria-live="polite"></span>' +
        '<button type="button" class="sb-sport-btn" data-sb-sports="all">All</button>' +
        '<button type="button" class="sb-sport-btn" data-sb-sports="none">Clear</button>';
      if (leg) leg.after(bar); else sports.prepend(bar);
      new MutationObserver(function (list) {
        if (list.some(function (m) {
          var t = m.target;
          return !(t && t.nodeType === 1 && ((t.closest && t.closest('.sb-sport-bar')) || t.classList.contains('sb-sport-none') || m.attributeName === 'class'));
        })) syncSportBar(sec);
      }).observe(sports, {childList: true, subtree: true, attributes: true, attributeFilter: ['disabled', 'checked', 'data-zero', 'data-empty']});
    }
    var status = document.getElementById('hub-generation-status');
    if (status) rail.appendChild(status);
    /* 2026-11-30: a shortage explanation sits at the end of the form column, never in the phone's bottom bar (it would cover the form);
       on a phone / tablet it is brought into view when it appears */
    var whyBox = document.getElementById('hub-generation-why');
    if (whyBox) {
      build.appendChild(whyBox);
      new MutationObserver(function () {
        if (whyBox.firstElementChild && window.matchMedia && window.matchMedia('(max-width: 1023px)').matches && whyBox.scrollIntoView) whyBox.scrollIntoView({block: 'start'});
      }).observe(whyBox, {childList: true});
    }
    /* polish2: on the phone the generate result is the bar's own subtitle (one line), not a second panel stacked over the form; the
       hub's status node stays the live region for screen readers */
    var subLine = function () {
      var sub = rail.querySelector('.h-generation-submit'), t = status ? status.textContent.replace(/\s+/g, ' ').trim() : '';
      if (!sub) return;
      var n = sub.querySelector('.sb-stat');
      if (!n) { n = document.createElement('span'); n.className = 'sb-stat'; n.setAttribute('aria-hidden', 'true'); var big = sub.querySelector('.sb-big'); if (big) big.after(n); else sub.prepend(n); }
      if (n.textContent !== t) n.textContent = t;
      rail.classList.toggle('sb-has-stat', !!t);
    };
    /* qa 11-20: on a phone / tablet the generated slips sit far below the form (about 1,800px on a phone) and only the bar's one-line
       subtitle changed, so a tap on Generate looked like nothing happened: a fresh batch brings its first card into view (a member's own
       scrolling afterwards is left alone; the desktop shows the rail beside the form, unchanged) */
    var lastStat = status ? status.textContent : '';
    var showBatch = function () {
      var t = status ? status.textContent : '';
      if (t === lastStat) return;
      lastStat = t;
      if (!/^\d+ of \d+ slips? generated/.test(t.trim()) || !(window.matchMedia && window.matchMedia('(max-width: 1023px)').matches)) return;
      var first = document.querySelector('#hub-generated .h-batch-head') || document.querySelector('#hub-generated .h-generated-card') || document.getElementById('hub-generated');
      if (first && first.scrollIntoView) first.scrollIntoView({block: 'start'});
    };
    if (status) { new MutationObserver(function () { subLine(); showBatch(); }).observe(status, {childList: true, characterData: true, subtree: true}); setTimeout(subLine, 0); }
    var how = [].slice.call(gen.children).filter(function (c) { return c.tagName === 'DETAILS'; })[0];
    if (how) build.appendChild(how);
    controls.hidden = true;                                  /* now empty: its children moved into the panels and the rail */
    gen.appendChild(cols);
    /* each labelled select: a settings row with a segmented control (the select stays, hidden, as the source of truth) */
    cols.querySelectorAll('.sb-panel label').forEach(function (lab) {
      var sel = lab.querySelector(':scope > select');
      if (!sel || !sel.id) return;
      lab.classList.add('sb-set');
      lab.childNodes.forEach(function (n) {
        if (n.nodeType === 3 && n.nodeValue.trim()) { var s = document.createElement('span'); s.className = 'sb-set__l'; s.textContent = n.nodeValue.trim(); lab.replaceChild(s, n); }
      });
      var l = lab.querySelector('.sb-set__l');
      var seg = document.createElement('div'); seg.className = 'sb-seg'; seg.setAttribute('role', 'group'); seg.setAttribute('data-for', sel.id);
      if (l) seg.setAttribute('aria-label', l.textContent);
      sel.after(seg);
      syncSeg(sel);
      new MutationObserver(function () { syncSeg(sel); }).observe(sel, {childList: true, subtree: true, attributes: true});
    });
    gen.addEventListener('click', function (e) {
      var bk = e.target.closest('.sb-qs-book');
      if (bk) {
        e.preventDefault();
        setSelectValue(document.getElementById('hub-generation-book'), bk.getAttribute('data-book'));
        syncAll(sec);
        mirrorSummary(sec);
        return;
      }
      var jmp = e.target.closest('.sb-qs-jump');
      if (jmp) {
        e.preventDefault();
        var target = cols.querySelector('.sb-panel') || cols;
        if (target && target.scrollIntoView) target.scrollIntoView({behavior: 'smooth', block: 'start'});
        return;
      }
      var pre = e.target.closest('.sb-preset');
      if (pre) {
        e.preventDefault();
        var p = PRESETS.filter(function (x) { return x.id === pre.getAttribute('data-preset'); })[0];
        if (!p) return;
        var cSel = document.getElementById('hub-generation-count');
        var tSel = document.getElementById('hub-generation-type');
        var sSel = document.getElementById('hub-generation-slips');
        if (p.entry === 'power') setSelectValue(tSel, entryValFor(tSel, p.entry));      /* Flex has no 2 picks: leave it first */
        setSelectValue(cSel, p.count);
        setSelectValue(tSel, entryValFor(tSel, p.entry));
        setSelectValue(sSel, p.slips);
        syncAll(sec);
        mirrorSummary(sec);
        var genBtn = document.getElementById('hub-generate');
        if (genBtn) {
          genBtn.classList.remove('sb-gen-ping');
          void genBtn.offsetWidth;
          genBtn.classList.add('sb-gen-ping');
        }
        return;
      }
      var spBtn = e.target.closest('.sb-sport-btn');
      if (spBtn && !spBtn.disabled) {
        e.preventDefault();
        var wantAll = spBtn.getAttribute('data-sb-sports') === 'all';
        var sp = document.getElementById('hub-generation-sports');
        if (!sp) return;
        /* both mean every sport, also one put away for now: Clear would leave it to come back ticked, and All after Clear would leave it out for good */
        var cbs = [].slice.call(sp.querySelectorAll(':scope > label input[type="checkbox"]')).filter(function (cb) { return !cb.disabled; });
        var last = null;
        cbs.forEach(function (cb) {
          if (cb.checked === wantAll) return;
          cb.checked = wantAll;
          last = cb;
        });
        if (last) last.dispatchEvent(new Event('change', {bubbles: true}));
        syncSportBar(sec);
        mirrorSummary(sec);
        return;
      }
      var b = e.target.closest('.sb-seg button');
      if (!b || b.disabled) return;
      e.preventDefault();                                    /* a click inside a <label> would otherwise focus / open its select */
      var sel = document.getElementById(b.parentNode.getAttribute('data-for'));
      if (!sel || sel.value === b.getAttribute('data-v')) return;
      sel.value = b.getAttribute('data-v');
      sel.dispatchEvent(new Event('input', {bubbles: true}));
      sel.dispatchEvent(new Event('change', {bubbles: true}));
    });
    var sub = rail.querySelector('.h-generation-submit'), p = document.getElementById('hub-generation-summary');
    if (sub && p) {
      sub.insertAdjacentHTML('afterbegin', '<span class="sb-cap" aria-hidden="true">This batch</span><p class="sb-big sc-num" aria-hidden="true"></p><dl class="sb-sum" aria-hidden="true"></dl>');
      p.classList.add('sb-mirrored');
      new MutationObserver(function () { mirrorSummary(sec); }).observe(p, {childList: true, characterData: true, subtree: true});
      mirrorSummary(sec);
    }
    sec.addEventListener('change', function () { setTimeout(function () { syncAll(sec); mirrorSummary(sec); }, 0); });
  }

  /* ---------------------------------------------------------------- studio layout */
  function buildStudio(sec) {
    if (sec.querySelector('.sb-band')) return;
    var tabs = sec.querySelector('.h-studio-tabs'), intro = sec.querySelector('.h-studio-intro');
    var band = document.createElement('div');
    band.className = 'sb-band sc-lit';
    band.innerHTML = '<h2 class="sc-lit__title">Slips</h2>';
    if (intro) {
      band.appendChild(intro);
      intro.querySelectorAll(':scope > button').forEach(iconize);
      new MutationObserver(function (list) {                  /* the hub may add its lineup-image button later */
        list.forEach(function (m) { m.addedNodes.forEach(function (n) { if (n.tagName === 'BUTTON') iconize(n); }); });
      }).observe(intro, {childList: true});
    }
    sec.insertBefore(band, tabs || sec.firstChild);
    var panel = sec.querySelector('[data-studio-panel="slip"]'), explain = panel && panel.querySelector('.h-studio-explain');
    if (panel) {
      var aside = document.createElement('div'); aside.className = 'sb-aside';
      aside.innerHTML = '<div class="sb-sum sb-sum--slip" hidden></div>';
      buildQuickCheck(aside);
      if (explain) aside.appendChild(explain);
      panel.appendChild(aside);
    }
    buildGenerator(sec);
    syncAll(sec);
  }
  function iconize(b) {
    if (b.dataset.sbIcon) return;
    b.dataset.sbIcon = '1';
    var t = b.firstChild;
    if (t && t.nodeType === 3 && /^\+\s*/.test(t.nodeValue)) { t.nodeValue = t.nodeValue.replace(/^\+\s*/, ''); b.insertAdjacentHTML('afterbegin', V.ICON.plus); }
    else if (b.getAttribute('data-hub') === 'share-card') b.insertAdjacentHTML('afterbegin', DL);
  }

  /* ---------------------------------------------------------------- repaint watcher (one rAF per burst of hub repaints) */
  function watch(hub, sec) {
    var queued = false;
    function run() {
      queued = false;
      hub.querySelectorAll('#hub-studio-body .u-leg:not(.sb-dec), #hub-slip-content .u-leg:not(.sb-dec)').forEach(decorateLeg);
      hub.querySelectorAll('#hub-studio-body .u-leg, #hub-slip-content .u-leg').forEach(function (l) { try { legStake(l); } catch (e) { /* the leg keeps its read */ } });
      hub.querySelectorAll('#hub-generated .h-generated-card li:not(.sb-dec)').forEach(decorateCard);
      var sync = document.getElementById('hub-studio-sync');
      if (sync) sync.classList.toggle('sb-off', /^Not yet synced/.test(sync.textContent));
      paintSummary(sec);
      if (!sec.querySelector('[data-studio-panel="build"]').hidden) syncAll(sec);
    }
    function q() { if (!queued) { queued = true; (window.requestAnimationFrame || setTimeout)(run); } }
    ['hub-studio-body', 'hub-slip-content', 'hub-generated', 'hub-studio-sync'].forEach(function (id) {
      var el = document.getElementById(id);
      if (el) new MutationObserver(q).observe(el, {childList: true, subtree: true, characterData: true});
    });
    sec.querySelectorAll('[data-studio-panel]').forEach(function (p) { new MutationObserver(q).observe(p, {attributes: true, attributeFilter: ['hidden']}); });
    setInterval(function () { if (!document.hidden && !sec.hidden) q(); }, 30000);      /* the countdowns go on by themselves */
    document.addEventListener('scout-v3-recs', function () { legIx.n = -1; q(); });   /* a new board answer: stakes re-read */
    run();
  }

  /* an empty My slip leads with the studio (approved mock 08): the first time Slips opens in this page with nothing on the slip, the
     hub's own Auto-build tab is pressed once. My slip (its empty state) is one tap away and stays the tab whenever it holds picks. */
  function leadWithBuild(sec) {
    var done = false, auto = false;
    var tab = function (id) { return sec.querySelector('[role=tab][data-hub=studio-tab][data-id=' + id + ']'); };
    var count = function () { var n = document.getElementById('hub-studio-tab-n'); return n ? parseInt(n.textContent, 10) || 0 : 0; };
    function check() {
      if (done || sec.hidden) return;
      done = true;
      var slip = tab('slip'), build = tab('build');
      if (!count() && slip && slip.getAttribute('aria-selected') === 'true' && build) {
        var had = document.activeElement;
        auto = true; build.click();
        /* the hub focuses the tab it selects (keyboard use); our own switch is not a member's press, so no focus ring on arrival */
        if (document.activeElement === build && had !== build) build.blur();
      }
    }
    /* the switch is ours until the member picks a tab: once the slip holds picks (a saved slip that loads late, or a pick added from
       the board) My slip comes back, so a member with picks never lands on Auto-build because of it */
    sec.addEventListener('click', function (e) { if (e.isTrusted && e.target.closest && e.target.closest('[data-hub=studio-tab]')) auto = false; }, true);
    /* a build asked for on a card or a slip pick opens Auto-build on purpose: the switch is no longer ours */
    document.addEventListener('click', function (e) { if (e.target.closest && e.target.closest('[data-hub=build-around]')) auto = false; }, true);
    function back() {
      if (!auto || !count() || sec.hidden) return;       /* hidden: done the next time Slips opens (the hidden observer) */
      auto = false;
      var slip = tab('slip');
      if (slip && slip.getAttribute('aria-selected') !== 'true') { var had = document.activeElement; slip.click(); if (document.activeElement === slip && had !== slip) slip.blur(); }
    }
    new MutationObserver(function () { check(); back(); }).observe(sec, {attributes: true, attributeFilter: ['hidden']});
    var n = document.getElementById('hub-studio-tab-n');
    if (n) new MutationObserver(back).observe(n, {childList: true, characterData: true, subtree: true});
    check();
  }
  V.onHub(function (hub) {
    var sec = document.getElementById('hub-studio-section');
    if (!sec) return;
    buildStudio(sec);
    watch(hub, sec);
    leadWithBuild(sec);
  });
})();
