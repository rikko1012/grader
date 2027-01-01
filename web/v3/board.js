/* v3 board.js - owned by page group A (boards).
   Scope: the research hub board section (#hub-board-section: sport tabs, toolbar, rows, By game) on /, /lol and /sports, and the LoL / sports boards.
   Runs after shell.js in the same bundle, only on a v3 page (ScoutV3 is defined). Keep everything inside this IIFE: a syntax
   error here would stop the whole bundle (tests/test_ui_v3_gate.py parses every bundle file). Use the page's existing data and
   controls only (no mock data, no new API).

   What it adds (display only; every node the hub draws stays where it is, and nothing focusable is cloned):
   - the lit sport band behind the hub's own title (#hub-title): the sport's scene, cleaned to one soft tint (as the approved A mocks),
     and a meta line that mirrors the hub's own count (#hub-count);
   - the sport accent (ScoutV3.setSport) from the hub's pressed sport tab;
   - per row, after each paint: "Book · checked N min ago" built from the line cell's own text and title, the old line ("was")
     as a struck figure, the direction mark, the hit-rate ink (60%+ / 40-59% / under 40%, from the cell's own rate) and the
     "+N more props" wording on the hub's own toggle (its aria-label is unchanged);
   - the legend for those inks, built from the table's own header labels and the Edge header's own explanation.
   The hub repaints #hub-rows with innerHTML on every change, so the work re-runs from a MutationObserver (child list only). */
(function () {
  'use strict';
  if (!window.ScoutV3) return;
  var V = window.ScoutV3, root = document.documentElement;
  // A presentation hint only. Never change member access or navigation.
  if (/(?:^|\s)PropGraderApp\/1\.0(?:\s|$)/.test(navigator.userAgent))
    root.setAttribute('data-pg-iphone', '');
  var PAGE_SPORT = root.dataset.scSport || 'cs2';
  /* the band scene per sport (approved A mocks, build_boards.BAND_SCENE): CS2 Nuke as an elevation, the rest as a floor plane */
  var BAND = {cs2: ['nuke', 'elev'], lol: ['rift-blue', 'plane'], nba: ['nba', 'plane'], nfl: ['nfl', 'plane'], soccer: ['soccer', 'plane'], tennis: ['tennis-hard', 'plane']};
  var bandN = 0;

  function $(id) { return document.getElementById(id); }

  /* Stake, slips and Lines differ all follow the records accepted by loadBoard.
     No network hook, duplicate body decode, or old response racing a new price. */
  var RECS = Object.create(null), batches = new Map();
  /* audit-1215 #12: a book tab's own rows (Sleeper / Dabble ..., the hub's book-board read, batch "extra:...") are indexed apart and
     read by rowRecord only, so a graded row shows the stake its card prints; slips and Lines differ keep reading RECS */
  var XRECS = Object.create(null);
  /* board-first-1222: rows drawn from the short first copy (detail.early) are read by rowRecord only: slips and Lines differ wait for the board */
  var ERECS = Object.create(null);
  var recKey = function (r) { return [r.sport, r.offer.platform, r.offer.offer_id].join('|'); };
  V.acceptBoard = function (sport, records, early) {
    var was = batches.get(sport), prior = was && was.records, into = early ? ERECS : String(sport).indexOf('extra:') === 0 ? XRECS : RECS;
    if (was && prior === records) return;
    if (prior) prior.forEach(function (row) { delete was.into[recKey(row)]; });
    batches.set(sport, {records: records, into: into});
    if (records) records.forEach(function (row) { into[recKey(row)] = row; });
    soon();
    if (!early) document.dispatchEvent(new CustomEvent('scout-v3-recs'));
  };
  V.rowRecord = function (tr) {
    var k = tr.getAttribute('data-record'), r = RECS[k] || XRECS[k] || ERECS[k], rev = tr.getAttribute('data-offer-rev');
    return !r || (rev && rev !== String(r.offer.revision)) ? null : r;
  };

  /* the row's stake, as the card's decision strip states it (upgrade-hub.js decisionHtml): Grader's side, a number of units, on a line
     the app offers on both sides with Grader's side offered, not a view-only book. A sports line with a side but no published letter
     ("No grade yet") reads as the sub-threshold rule the other sports use: Lean Over / Lean Under, Stake 0U. */
  function leanOnly(r) {
    var s = r && r.scout;
    /* Codex decision 4 (2026-12-03): never a Lean on a side the app does not offer (os-3 offer_fact / the offer's own side) */
    if (s && ((s.offer_fact && s.offer_fact.actionable === false) || (r.offer && r.offer[s.side] && r.offer[s.side].offered === false))) return false;
    return !!(s && (s.side === 'over' || s.side === 'under') && !s.grade && s.hold && s.hold.short === 'No grade yet' && !r.extra);
  }
  function stakeOf(r, tr) {
    var s = r && r.scout, size = window.scoutSize;
    if (size && size.on()) { var u = s ? size.of(r) : null; return u == null || tr && tr.querySelector('.h-one-sided, .h-not-offered') ? null : String(u); }   /* everystake-0101 */
    if (!s || !s.side || (r.extra && !r.extra.graded)) return null;   /* dfs-1: a graded Sleeper / Dabble row carries its stake */
    if (tr && tr.querySelector('.h-scout-nf, .h-one-sided, .h-not-offered')) return null;
    if ((s.stake_basis === 'board' || s.stake_until != null) && (s.no_stake || !Number.isFinite(s.stake_until)
          || s.stake_until * 1000 <= (window.scoutNow ? window.scoutNow() : Date.now()))) return '0';
    if (leanOnly(r)) return typeof s.units === 'number' && isFinite(s.units) ? String(s.units) : '0';   /* ua-1: its Lean stake */
    return typeof s.units === 'number' && isFinite(s.units) ? String(s.units) : null;
  }
  /* for the slip legs (slips.js): the same records and the same stake rule */
  V.boardRecs = function () { return RECS; };
  V.stakeOf = stakeOf;
  V.leanOnly = leanOnly;
  // This is display provenance only. Callers must first apply their existing
  // expiry, selected side and entry checks to the amount being shown.
  V.stakeLabel = function (s, amount) {
    if (window.scoutSize && window.scoutSize.on()) return 'Stake';
    if (!s || !(Number(amount) > 0) || s.units_model !== 0) return 'Stake';
    return s.stake_basis === 'board' ? 'Board' : 'Guide';
  };
  // A single response on the selected control. A board refresh, removal or
  // rejected slip action should never look like a fresh save.
  function confirmAction(action, id, detail) {
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches || !window.CSS || !CSS.escape) return;
    var box = $(detail ? 'hub-detail' : 'hub-rows');
    var selector = action === 'watch' ? '.h-star[aria-pressed="true"]' : '.h-add.is-on';
    var button = box && box.querySelector(selector + '[data-id="' + CSS.escape(id) + '"]');
    if (!button || !button.animate || button.disabled) return;
    // Keep the touch target fixed. Only the drawn star or check gets a spring.
    if (button.closest('tr.pg-card') && window.KeyframeEffect && 'pseudoElement' in KeyframeEffect.prototype) {
      button.animate([{transform:'scale(.8)'},{transform:'scale(1.14)',offset:.54},{transform:'scale(1)'}],
        {pseudoElement:'::after',duration:290,easing:'cubic-bezier(.22,.75,.3,1)'});
    } else {
      button.animate([{filter:'brightness(1)'},{filter:'brightness(1.22)'},{filter:'brightness(1)'}],{duration:240});
    }
  }
  if (window.scoutCardUI) {
    window.scoutCardUI.stakeLabel = V.stakeLabel;
    window.scoutCardUI.confirmAction = confirmAction;
  }
  function paintStake(tr) {
    var r = V.rowRecord(tr), g = tr.querySelector('.h-scout-grade');
    if (!g) return;
    if (!r) {
      var old = g.querySelector('.sc-stake');
      if (old) old.remove();
      return;
    }
    var st = stakeOf(r, tr), have = g.querySelector('.sc-stake');
    /* the soccer / tennis models publish the word "Lean" as their grade: the row spells the side out, as everywhere else
       ("Lean Over" / "Lean Under"). Wording only: the record's grade is untouched */
    var sd = r.scout && r.scout.side;
    if ((sd === 'over' || sd === 'under') && /^lean$/i.test(String(r.scout.grade || '').trim())) {
      g.querySelectorAll('.h-grade').forEach(function (c) {
        if (/^lean$/i.test(c.textContent.trim())) { c.textContent = 'Lean ' + (sd === 'over' ? 'Over' : 'Under'); c.classList.add('sc-lean-word'); }
      });
    }
    if (leanOnly(r)) {
      var hold = g.querySelector('.h-hold-why');
      if (hold) hold.classList.add('sc-bd-hide');
      if (!g.querySelector('.sc-lean')) {
        var ln = document.createElement('span');
        ln.className = 'h-grade-text sc-lean';
        ln.textContent = 'Lean ' + (r.scout.side === 'over' ? 'Over' : 'Under');
        g.insertBefore(ln, g.firstChild);
      }
    }
    if (st == null) { if (have) have.remove(); return; }
    var html = V.stakeLabel(r.scout, st) + ' <b>' + V.esc(st) + 'U</b>';
    if (!have) { have = document.createElement('small'); have.className = 'sc-stake'; g.appendChild(have); }
    if (have.innerHTML !== html) have.innerHTML = html;
  }

  /* the band keeps only the drawing's linework in one tint (currentColor): no ground box, rulers, construction dashes, mass fill,
     mist band or lamp orb (the same cleaning as the approved mock, build_boards.band_art); ids made unique per copy */
  function bandSvg(s) {
    var k = 'scb' + (++bandN);
    return s.replace(/<rect width="800" height="200" fill="url\(#[\w-]+-(bg|lt|bl|gp)\)"\/>/g, '')
      .replace(/<rect (y="193" )?width="800" height="7"[^>]*\/>/g, '')
      .replace(/<rect y="122" width="800" height="78"[^>]*\/>/g, '')
      .replace(/<path d="[^"]*" fill="[^"]*" fill-opacity="\.05"\/>/g, '')
      .replace(/<path d="[^"]*"[^>]*stroke-dasharray="[^"]*"[^>]*\/>/g, '')
      .replace(/<path d="[^"]*"[^>]*mask="url\(#[\w-]+-m\)"\/>/g, '')
      .replace(/<circle [^>]*\/>/g, '')
      .replace(/stroke="hsl\([^)]*\)"/g, 'stroke="currentColor"')
      .replace(/id="([^"]+)"/g, 'id="$1' + k + '"').replace(/url\(#([^)]+)\)/g, 'url(#$1' + k + ')').replace(/href="#([^"]+)"/g, 'href="#$1' + k + '"')
      .replace('preserveAspectRatio="xMinYMid slice"', 'preserveAspectRatio="xMaxYMid meet"');
  }

  /* ---------------------------------------------------------------- band + sport accent */
  var shownBand = '';
  function currentSport() {
    var b = document.querySelector('#hub-sports [data-hub="sport"][aria-pressed="true"]');
    var s = b ? b.getAttribute('data-id') : 'all';
    return BAND[s] ? s : 'all';
  }
  function paintBand() {
    var top = document.querySelector('#u-hub .h-top');
    if (!top) return;
    var s = currentSport(), band = s === 'all' ? PAGE_SPORT : s;
    var hubEl = $('u-hub'); if (hubEl) hubEl.classList.toggle('sc-one-sport', s !== 'all');
    if (!BAND[band]) band = 'cs2';
    V.setSport(band);
    if (!top.classList.contains('sc-bd-band')) {
      top.classList.add('sc-lit', 'sc-bd-band');
      var art = document.createElement('div');
      art.className = 'sc-lit__art sc-bd-art';
      art.setAttribute('aria-hidden', 'true');
      top.insertBefore(art, top.firstChild);
      var meta = document.createElement('p');
      meta.className = 'sc-lit__meta sc-bd-meta';
      meta.setAttribute('aria-live', 'polite');   /* the board's count, shown once (the toolbar copy, #hub-count, is visually hidden) */
      var h = $('hub-title');
      if (h && h.parentNode) h.parentNode.appendChild(meta);
    }
    if (shownBand === band) return;
    shownBand = band;
    var el = top.querySelector('.sc-bd-art'), pick = BAND[band];
    el.className = 'sc-lit__art sc-bd-art is-' + pick[1];
    V.art(pick[0]).then(function (svg) {
      if (shownBand !== band || !/^<svg[\s>]/.test(svg)) return;
      el.innerHTML = bandSvg(svg);
    }).catch(function () { el.innerHTML = ''; });   /* no art is a plain band, never an error */
  }
  function paintMeta() {
    var m = document.querySelector('#u-hub .sc-bd-meta'), c = $('hub-count');
    if (m && c && m.textContent !== c.textContent) m.textContent = c.textContent;
  }


  /* ---------------------------------------------------------------- rows */
  var AGE = /^(.*?)\s·\s(now|—|\d+m|\d+h)(?:\s·\swas\s(.+))?$/;
  function checked(a) {
    if (a === 'now') return 'checked just now';
    if (a === '—') return '';
    var m = /^(\d+)([mh])$/.exec(a);
    return m ? 'checked ' + m[1] + (m[2] === 'm' ? ' min' : ' h') + ' ago' : '';
  }
  function decorateLine(td) {
    var b = td.querySelector(':scope>b'), small = td.querySelector(':scope>small');
    if (!b || !small || td.querySelector('.sc-seen')) return;
    var t = small.textContent.replace(/\s+/g, ' ').trim(), m = AGE.exec(t);
    if (!m) return;
    /* the app's full name from the cell's own title ("Underdog · Grader last read this line ..."), less the line kind tag */
    var title = small.getAttribute('title') || '', label = title.split(' · ')[0] || m[1];
    var kind = b.querySelector('em');
    if (kind && kind.textContent && label.slice(-kind.textContent.length - 1) === ' ' + kind.textContent) label = label.slice(0, -kind.textContent.length - 1);
    var was = m[3] || (small.querySelector('.h-was') ? small.querySelector('.h-was').textContent.replace(/^was\s*/, '') : '');
    if (was) {
      var s = document.createElement('s');
      s.className = 'sc-was';
      s.title = 'The line moved from ' + was;
      s.textContent = was;
      b.appendChild(s);
    }
    var seen = document.createElement('span');
    seen.className = 'sc-seen';
    seen.setAttribute('aria-hidden', 'true');   /* the hub's own cell text (kept, visually hidden) stays the accessible copy */
    var c = checked(m[2]), px = [];
    /* one price is one unit ("Over -108", a no-break space): the phone meta wraps between prices, never between a side and its number */
    td.querySelectorAll(':scope>small.h-book-price-summary').forEach(function (x) { px.push(x.textContent.trim().replace(/\s+/g, ' ')); });
    var book = (td.parentNode.getAttribute('data-record') || '').split('|')[1];
    var logo = V.bookLogo?.(book) || '';
    seen.innerHTML = '<b>' + logo + V.esc(label) + '</b>' + (c ? '<i> · </i><span>' + V.esc(c) + '</span>' : '') +
      (px.length ? '<span class="sc-seen-px"> · ' + V.esc(px.join(' · ')) + '</span>' : '');
    b.insertAdjacentElement('afterend', seen);
    small.classList.add('sc-bd-orig');
  }
  /* speed-1222: the hub keeps a row whose only change is the age of its last read and updates its own cell text in place
     (upgrade-hub.js putRows, event scout-row-age); the "checked N min ago" copy printed here follows that text, same wording */
  function tickLine(tr) {
    var td = tr && tr.querySelector && tr.querySelector('td.h-c-line');
    var small = td && td.querySelector(':scope>small'), seen = td && td.querySelector(':scope>.sc-seen');
    if (!small || !seen) return;
    var m = AGE.exec(small.textContent.replace(/\s+/g, ' ').trim()), c = m ? checked(m[2]) : '';
    var sp = seen.querySelector(':scope>span:not(.sc-seen-px)');
    if (c && sp) { if (sp.textContent !== c) sp.textContent = c; return; }
    /* another shape (no time before, or none now): build the line's copy again from the cell's own text */
    seen.remove(); small.classList.remove('sc-bd-orig');
    var s = td.querySelector(':scope>b>s.sc-was'); if (s) s.remove();
    decorateLine(td);
  }
  document.addEventListener('scout-row-age', function (e) {
    var rows = e.detail && e.detail.rows;
    if (rows && rows.length) for (var i = 0; i < rows.length; i++) { try { tickLine(rows[i]); } catch (x) { /* the hub's own text stays right */ } }
  });
  function decorateHits(tr) {
    tr.querySelectorAll('.h-hit').forEach(function (h) {
      var r = parseFloat(h.style.getPropertyValue('--hit'));
      if (isFinite(r)) h.classList.add(r >= 0.6 ? 'sc-hit-g' : r >= 0.4 ? 'sc-hit-m' : 'sc-hit-p');
      var f = /^(\d+)\/(\d+)$/.exec(h.textContent.trim());
      if (f && h.classList.contains('h-hit-n')) h.innerHTML = '<b>' + f[1] + '</b><em>/' + f[2] + '</em>';
    });
  }
  function decorateRow(tr) {
    if (tr.getAttribute('data-sc') === '1') return;
    tr.setAttribute('data-sc', '1');
    // Preserve a full-width name and role when a portrait shares a narrow row.
    var playerName = tr.querySelector('.h-c-player .h-player b');
    if (playerName && playerName.textContent.trim().length > 12) tr.classList.add('sc-long-player');
    var line = tr.querySelector('td.h-c-line');
    if (line) decorateLine(line);
    var d = tr.querySelector('.h-direction>b');
    if (d && /^[↗↘]\s/.test(d.textContent)) {
      var up = d.textContent.charAt(0) === '↗';
      d.innerHTML = '<i class="sc-dir" aria-hidden="true">' + (up ? '▲' : '▼') + '</i>' + V.esc(d.textContent.slice(2));
    }
    var t = tr.querySelector('.h-prop-toggle');
    if (t) {
      var m = /^([+−])(\d+)$/.exec(t.textContent.trim());
      if (m && m[1] !== '+') t.textContent = 'Hide ' + (m[2] === '1' ? 'prop' : 'props');
      else if (m) t.innerHTML = m[1] + m[2] + '<span class="sc-w-more"> more</span> ' + (m[2] === '1' ? 'prop' : 'props');
    }
    decorateHits(tr);
  }
  function paintLegend() {
    var host = document.querySelector('#hub-board-section .h-table-title');
    if (!host) return;
    var lg = $('sc-bd-legend');
    if (CARDS && DESK && !DESK.matches) return cardLegend(host, lg);
    var labels = [].map.call(document.querySelectorAll('#hub-table thead .h-strip-th .h-th-l'), function (x) { return x.textContent.trim(); });
    var sided = !!document.querySelector('#hub-rows .h-hit[class*="sc-hit-"]');
    if (!labels.length || !sided) { if (lg) lg.hidden = true; return; }
    var edge = document.querySelector('#hub-table thead th.h-c-edge');
    var et = edge ? (edge.getAttribute('title') || '') : '';
    var research = !!host.parentElement.querySelector('.rx-bar');
    var small = research ? 'Past hits on Grader’s side at this line' : V.esc(labels.join(' · ')) + ': past games on Grader’s side';
    var html = '<span class="sc-lg-long">' + V.esc(labels.join(' · ')) + ': games that went Grader’s side at this line</span>' +
      '<span class="sc-lg-short">' + small + '</span>' +
      '<span class="sc-key"><i class="g" aria-hidden="true"></i>60%+ <i aria-hidden="true"></i>40–59% <i class="p" aria-hidden="true"></i>under 40%</span>' +
      (et ? '<span class="sc-lg-edge" title="' + V.esc(et) + '">Edge: ' + V.esc(et.replace(/^(?:Grader|Scout) chance/, 'Grader chance (model estimate)')) + '</span>' : '');
    if (et && research) {
      var content = html.slice(html.indexOf('<span class="sc-lg-edge"'));
      html = html.slice(0, html.length-content.length) + '<details class="rx-edge-note"><summary>How edge works</summary>'+content+'</details>';
    }
    if (!lg) {
      lg = document.createElement('div');
      lg.id = 'sc-bd-legend';
      lg.className = 'sc-bd-legend';
      host.insertAdjacentElement('afterend', lg);
    }
    lg.hidden = false;
    if (lg.getAttribute('data-h') !== html) { lg.innerHTML = html; lg.setAttribute('data-h', html); }
  }
  /* cards-1223: how to read a phone card - its edge bar and its recent-games bars - under the tools button */
  function cardLegend(host, lg) {
    var any = !!document.querySelector('#hub-rows>.pg-card');
    if (!any) { if (lg) lg.hidden = true; return; }
    var edge = document.querySelector('#hub-table thead th.h-c-edge'), et = edge ? edge.getAttribute('title') || '' : '';
    var html = '<p>Letter and chance: Grader’s own. Edge: how far that chance is above what one pick has to win. Books: the sportsbooks’ chance for the same side.</p>' +
      '<p class="sc-key"><i class="g" aria-hidden="true"></i>60%+ <i aria-hidden="true"></i>40–59% <i class="p" aria-hidden="true"></i>under 40% of past games on Grader’s side at this line</p>' +
      (et ? '<details class="rx-edge-note"><summary>How edge works</summary><span class="sc-lg-edge">' + V.esc(et.replace(/^(?:Grader|Scout) chance/, 'Grader chance (model estimate)')) + '</span></details>' : '');
    if (!lg) {
      lg = document.createElement('div');
      lg.id = 'sc-bd-legend';
      lg.className = 'sc-bd-legend';
      host.insertAdjacentElement('afterend', lg);
    }
    lg.hidden = false;
    if (lg.getAttribute('data-h') !== html) { lg.innerHTML = html; lg.setAttribute('data-h', html); }
  }
  /* cards-1223: the phone board's head is two rows - sports and apps, then the views with Build, Refine and the tools button. Everything
     else (app pills, sort, quick filters, saved views, refresh, what loaded, how to read a card) opens under the tools button. Laid out
     in cards-1223.css; here only the apps button changes its place, and goes back above 1100px. */
  var CARDS = root.dataset.pgCards === '1';
  var SORT_WORD = {edge: 'Edge', medge: 'Market', chance: 'Chance', start: 'Start', l5: 'L5', l10: 'L10', l20: 'L20', h2h: 'H2H', season: 'Season', line: 'Line', player: 'Name', hit: 'Past'};
  function phoneHead(board, toggle, sort) {
    var on = !!DESK && !DESK.matches && !board.hasAttribute('data-af-frame'), apps = document.querySelector('#u-hub .rx-book-list'), bar = board.querySelector('.rx-bar'), h = $('hub-title');
    if (apps && bar && on && apps.parentNode !== board) bar.before(apps);          /* the app's own head keeps it in its top bar (app-frame.js) */
    if (apps && !on && apps.parentNode === board && h && h.parentNode) h.parentNode.after(apps);
    if (bar && toggle.previousElementSibling !== bar) bar.after(toggle);
    var games = !!board.querySelector('.h-viewmode [data-id="games"][aria-pressed="true"]'), word = games ? 'Games' : SORT_WORD[sort.value] || 'Sort';
    var label = toggle.querySelector('span');                                      /* the first one: the app adds its own after it */
    if (label.textContent !== word) label.textContent = word;
    var say = 'Board tools. ' + (games ? 'Grouped by game' : 'Sorted by ' + sort.selectedOptions[0].textContent);
    if (toggle.getAttribute('aria-label') !== say) toggle.setAttribute('aria-label', say);
  }
  function phoneTools() {
    var board = $('hub-board-section'), sort = $('hub-sort');
    if (!root.hasAttribute('data-pg-iphone') && !(CARDS && (DESK && !DESK.matches || board && board.querySelector('.pg-board-tools')))) return;
    if (!board || !sort || !sort.selectedOptions.length) return;
    var title = board.querySelector('.h-table-title');
    if (!title) return;
    var toggle = board.querySelector('.pg-board-tools');
    if (!toggle) {
      toggle = document.createElement('button');
      toggle.className = 'pg-board-tools';
      toggle.type = 'button';
      toggle.setAttribute('aria-expanded','false');
      board.setAttribute('data-tools-shut','');
      toggle.innerHTML = CARDS ? '<svg viewBox="0 0 20 20" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 4v12M3 13l3 3 3-3M14 16V4M11 7l3-3 3 3"/></svg><span></span>' : '<span></span><strong>Board tools</strong>';
      toggle.addEventListener('click',function () {
        toggle.setAttribute('aria-expanded',toggle.getAttribute('aria-expanded') === 'true' ? 'false' : 'true');
        board.toggleAttribute('data-tools-shut', toggle.getAttribute('aria-expanded') !== 'true');
        if (CARDS) board.dataset.pgTools = toggle.getAttribute('aria-expanded') === 'true' ? 'open' : '';
      });
      title.before(toggle);
      board.addEventListener('change',function (e) { if (e.target.id === 'hub-sort') phoneTools(); });
    }
    if (CARDS) return phoneHead(board, toggle, sort);
    /* the research bar is put in front of the title too: whichever came first, this row sits under it, against the title */
    if (toggle.nextElementSibling !== title) title.before(toggle);
    var active = board.querySelector('.h-viewmode [aria-pressed=true]');
    var label = (active && active.dataset.id === 'games' ? 'By game · ' : '') + sort.selectedOptions[0].textContent;
    if (toggle.firstChild.textContent !== label) toggle.firstChild.textContent = label;
  }
  function paintRows() {
    /* cards-1223: the phone card (.pg-card) comes from the hub complete - its stake, counts and labels are already in it */
    var rows = document.querySelectorAll('#hub-rows>tr[data-record]:not([data-sc="1"]):not(.pg-card)');
    for (var i = 0; i < rows.length; i++) { try { decorateRow(rows[i]); } catch (e) { /* one odd row keeps the hub's own look */ } }
    var all = document.querySelectorAll('#hub-rows>tr[data-record]:not(.pg-card)');
    for (var j = 0; j < all.length; j++) { try { paintStake(all[j]); } catch (e) { /* the hub's own cell stays */ } }
    paintLegend();
    paintMeta();
    phoneTools();
    fitFooters();
  }
  /* ft-1209: a phone / tablet card whose line 4 (meta beside Compare, +N props, watch, add) cannot fit on one line takes the two-line
     footer (.sc-foot2: meta, then the controls under it). The controls never shrink below their width (board.css ft-1209), so such
     a row is wider than itself; rows that fit keep the one-line footer. Clear all, one layout, read all, write all. */
  function fitFooters(every) {
    if (!DESK || DESK.matches) return;
    var all = document.querySelectorAll('#hub-rows>tr[data-record]:not(.pg-card)'), wide = [];
    /* speed-1217: a row is measured once; a resize or the fonts arriving measures every row again. A row that kept its node kept its
       width, so a refresh that changed two rows lays out for two */
    if (FAST && every !== true) {
      all = [].filter.call(all, function (tr) { return !tr.__fit; });
      if (!all.length) return;
    }
    if (FAST) for (var f = 0; f < all.length; f++) all[f].__fit = true;
    // Phones always separate the book from actions. Below 360 the
    // overflow check still selects a third row for extra-wide controls.
    if (window.matchMedia && window.matchMedia('(min-width:360px) and (max-width:640px)').matches) {
      for (var n = 0; n < all.length; n++) all[n].classList.add('sc-foot2');
      return;
    }
    for (var i = 0; i < all.length; i++) all[i].classList.remove('sc-foot2');
    for (var j = 0; j < all.length; j++) wide.push(all[j].scrollWidth > all[j].clientWidth + 1);
    for (var k = 0; k < all.length; k++) if (wide[k]) all[k].classList.add('sc-foot2');
  }

  /* ---------------------------------------------------------------- phone search: the header's search button opens the hub's own box.
     recents-1224: with the box open and empty, this member's last five finished searches stand under it: one row that scrolls sideways on a
     phone (its place in the board's head: cards-1223.css), a small drop-down over the page on a computer. A search is finished when it was
     submitted, when a line under it was pressed, or when three letters or more stood for 1.5 s. Kept on this device per member, as the bell's. */
  function wireSearch(hub) {
    var sec = $('hub-board-section'), q = $('hub-q');
    if (!sec || !q) return;
    var REC_KEY = 'pg_recent_q_v2:', member = '', standing = 0, down = false, late = null;
    function key() {
      try { member = member || window.GraderBell().member || ''; } catch (_) { /* the hub is not ready */ }
      return member ? REC_KEY + member : '';
    }
    function readRec() {
      try {
        var k = key(), raw = k ? JSON.parse(localStorage.getItem(k) || '[]') : [];
        return Array.isArray(raw) ? raw.filter(function (s) { return typeof s === 'string' && s.trim().length >= 2; }).slice(0, 5) : [];
      } catch (_) { return []; }
    }
    function clearRec() { try { if (key()) localStorage.removeItem(key()); } catch (_) { /* storage blocked: nothing was kept */ } }
    /* a longer search takes the place of the beginning of it; words that only stood there never put back a part of a kept one (half deleted) */
    function saveRec(val, stood) {
      var t = String(val || '').replace(/\s+/g, ' ').trim().slice(0, 40), low = t.toLowerCase(), had = readRec();
      if (t.length < (stood ? 3 : 2) || !key()) return;
      if (stood && had.some(function (x) { x = x.toLowerCase(); return x !== low && x.indexOf(low) === 0; })) return;
      had = [t].concat(had.filter(function (x) { return low.indexOf(x.toLowerCase()) !== 0; })).slice(0, 5);
      try { localStorage.setItem(key(), JSON.stringify(had)); } catch (_) { /* storage blocked or full */ }
    }
    var host = q.closest('.h-search') || q.parentNode, tray = sec.querySelector('.sc-bd-recent');
    if (!tray && host && host.parentNode) {
      tray = document.createElement('div');
      tray.className = 'sc-bd-recent';
      tray.setAttribute('role', 'group');
      tray.setAttribute('aria-label', 'Recent searches');
      tray.hidden = true;
      host.insertAdjacentElement('afterend', tray);
    }
    function paintRec() {
      if (!tray) return;
      var items = document.activeElement === q && !q.value.trim() ? readRec() : [];
      if (!items.length) { tray.hidden = true; return; }
      tray.innerHTML = '<span class="sc-bd-recent-lbl">Recent</span><div class="sc-bd-recent-row">' +
        items.map(function (s) {
          return '<button type="button" class="sc-bd-recent-chip" data-rq="' + V.esc(s) + '"><span>' + V.esc(s) + '</span></button>';
        }).join('') +
        '</div><button type="button" class="sc-bd-recent-clr" data-rq-clear="1" aria-label="Clear recent searches">Clear</button>';
      tray.style.left = tray.style.top = '';
      if (DESK && DESK.matches) { tray.style.left = host.offsetLeft + 'px'; tray.style.top = host.offsetTop + host.offsetHeight + 8 + 'px'; }
      tray.hidden = false;
    }
    /* the field was left: the strip goes, and an empty field on a phone. Both hold their place until the press that left it is over,
       so what is under the finger does not move away from it */
    function shut() {
      late = null;
      var on = document.activeElement;
      if (on === q || tray && tray.contains(on)) return;
      if (tray) tray.hidden = true;
      if (!q.value) sec.classList.remove('sc-bd-search');
    }
    function settle() { setTimeout(function () { if (late) late(); }, 0); }      /* (0: by then the focus is where it goes, and the click is over) */
    function left() { late = shut; if (!down) settle(); }
    window.addEventListener('mousedown', function () { down = true; }, true);
    ['mouseup', 'dragend', 'blur'].forEach(function (k) {
      window.addEventListener(k, function (e) {
        if (k === 'blur' && e.target !== window) return;
        down = false;
        settle();
      }, true);
    });
    if (tray) {
      tray.addEventListener('mousedown', function (e) { e.preventDefault(); });
      tray.addEventListener('focusout', left);
      tray.addEventListener('keydown', function (e) {
        if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); q.focus(); }
      });
      tray.addEventListener('click', function (e) {
        if (e.target.closest('[data-rq-clear]')) { clearRec(); tray.hidden = true; q.focus(); return; }
        var chip = e.target.closest('[data-rq]');
        if (!chip) return;
        q.value = chip.getAttribute('data-rq') || '';
        saveRec(q.value);
        sec.classList.add('sc-bd-search');
        tray.hidden = true;
        q.dispatchEvent(new Event('input', {bubbles: true}));
        if (DESK && DESK.matches) q.focus(); else q.blur();      /* a phone's keyboard goes: the lines are under it */
      });
    }
    window.addEventListener('click', function (e) {
      var t = e.target;
      if (!t.closest) return;
      if (q.value && t.closest('#hub-rows>tr[data-record]')) saveRec(q.value);
      /* Sign out (account.js asks first in the app): this member's searches leave the device with it */
      else if (t.closest('a[href="/auth/logout"]')) setTimeout(function () { if (!e.defaultPrevented) clearRec(); }, 0);
    }, true);
    document.addEventListener('click', function (e) {
      if (!e.target.closest || !e.target.closest('.sc-v3-bar [data-v3="search"]')) return;
      var tools = sec.querySelector('.pg-board-tools[aria-expanded="true"]');
      if (tools) tools.click();                       /* the open tools stand under the head: the field came out below them, under the keyboard */
      late = null;                                    /* pressed while the field was open: it stays */
      sec.classList.add('sc-bd-search');
    }, true);
    q.addEventListener('focus', paintRec);
    q.addEventListener('input', function () {
      paintRec();
      clearTimeout(standing);
      var v = q.value;
      if (v.trim().length >= 3) standing = setTimeout(function () { if (q.value === v) saveRec(v, true); }, 1500);
    });
    q.addEventListener('keydown', function (e) { if (e.key === 'Enter' && !e.isComposing) saveRec(q.value); });
    q.addEventListener('blur', left);
  }


  /* ---------------------------------------------------------------- polish2 (2026-11-20)
     - desktop rows: an initials avatar where the hub draws no face (CS2 / LoL / soccer / tennis; NBA / NFL keep the hub's face), as
       mock 11; the phone shows none (mock 06, CSS);
     - the slip rail (the hub's own .h-slip) starts closed, as mocks 11 / B: it opens by itself only when the slip holds picks on a
       1440+ screen; the member's own Hide / Show slip press always wins until the slip is emptied. Pressed through the hub's own
       #hub-focus button, so the hub's state stays the source of truth;
     - the add-to-slip note gets a check and an Undo (it presses the same row's own add button again, which takes the pick off) and
       goes away when the view changes (sport tab, List / By game, another section). */
  function avatars() {
    document.querySelectorAll('#hub-rows>tr[data-record]>td.h-c-player').forEach(function (td) {
      if (td.querySelector('.h-face, .sc-bd-av') || td.parentNode.classList.contains('pg-card')) return;
      var b = td.querySelector('.h-player b'), n = b ? b.textContent.trim() : '';
      if (!n) return;
      var av = document.createElement('span');
      av.className = 'sc-bd-av';
      av.setAttribute('aria-hidden', 'true');
      av.textContent = n.charAt(0).toUpperCase();
      td.insertBefore(av, td.firstChild);
    });
  }
  var railUser = false, railBusy = false;
  function slipN() { var c = $('hub-slip-count'); return c ? parseInt(c.textContent, 10) || 0 : 0; }
  /* speed-1217: reading window.innerWidth lays the page out; the width only changes on a resize */
  var FAST = window.scoutFast === true, vwSeen = 0;
  function viewWidth() { return FAST ? (vwSeen || (vwSeen = window.innerWidth)) : window.innerWidth; }
  window.addEventListener('resize', function () { vwSeen = 0; });
  function railAuto() {
    var hub = $('u-hub'), btn = $('hub-focus');
    if (!hub || !btn) return;
    var n = slipN();
    if (!FAST || hub.classList.contains('sc-slip-empty') !== (n === 0)) hub.classList.toggle('sc-slip-empty', n === 0);
    if (n === 0) railUser = false;
    var vw = viewWidth();
    if (vw < 1025 || hub.classList.contains('h-studio-mode') || railUser) return;
    var want = n > 0 && vw >= 1440, open = !hub.classList.contains('h-focus-board');
    if (open !== want) { railBusy = true; try { btn.click(); } finally { railBusy = false; } }
  }
  document.addEventListener('click', function (e) {
    if (!railBusy && e.target.closest && e.target.closest('#hub-focus')) railUser = true;
  }, true);
  var lastAdd = null;
  document.addEventListener('click', function (e) {
    var b = e.target.closest && e.target.closest('#hub-rows .h-add, #hub-rows [data-hub="add"]');
    if (b) lastAdd = b.getAttribute('data-id');
  }, true);
  function toastUndo() {
    var t = document.getElementById('u-toast');
    if (!t || !t.classList.contains('on')) return;
    var txt = t.textContent || '';
    var added = /^Added .+ to your slip\./.test(txt);
    t.classList.toggle('sc-added', added);
    if (!added || t.querySelector('.u-toast-undo') || !lastAdd) return;
    var id = lastAdd, u = document.createElement('button');
    var find = function () { var all = document.querySelectorAll('#hub-rows [data-hub="add"]'); for (var i = 0; i < all.length; i++) if (all[i].getAttribute('data-id') === id) return all[i]; return null; };
    if (!find()) return;
    u.type = 'button'; u.className = 'u-toast-undo sc-undo'; u.textContent = 'Undo';
    u.addEventListener('click', function () { t.classList.remove('on'); var b = find(); if (b) b.click(); });
    t.appendChild(document.createTextNode(' ')); t.appendChild(u);
  }
  function hideToast() { var t = document.getElementById('u-toast'); if (t) t.classList.remove('on'); }
  document.addEventListener('click', function (e) {
    if (e.target.closest && e.target.closest('#hub-sports [data-hub="sport"], .h-viewmode button, [data-hub="section"], [data-v3-nav]')) hideToast();
    // Entering Ask is navigation too. Retire the previous add confirmation
    // before it can cover a question. Leave warnings and the slip intact.
    else if (e.target.closest && e.target.closest('[data-hub="ask-card"], [data-v3p-tab="ask"], #hub-ask')) {
      var t = document.getElementById('u-toast');
      if (t && t.classList.contains('on') && /^Added .+ to your slip\./.test(t.textContent || '')) hideToast();
    }
  }, true);
  window.addEventListener('hashchange', hideToast);
  function wireP2() {
    var t = document.getElementById('u-toast');
    if (t && !t.getAttribute('data-sc-p2')) {
      t.setAttribute('data-sc-p2', '1');
      new MutationObserver(function () { try { toastUndo(); } catch (e) {} }).observe(t, {childList: true, characterData: true, subtree: true, attributes: true, attributeFilter: ['class']});
    }
    var c = $('hub-slip-count');
    if (c && !c.getAttribute('data-sc-p2')) {
      c.setAttribute('data-sc-p2', '1');
      new MutationObserver(function () { try { railAuto(); } catch (e) {} }).observe(c, {childList: true, characterData: true, subtree: true});
      window.addEventListener('resize', function () { try { railAuto(); } catch (e) {} });
    }
  }

  /* ---------------------------------------------------------------- qa-boards (2026-11-20): browser Back closes the desktop card
     The v3 card fills the page on desktop too, but the hub gives it a history entry only on a phone (its desktop card was a side
     panel). So on a 1101px+ screen Back left the board's address behind and the full-page card stayed up. Here the desktop card gets
     the phone's rule: one entry at the same address when it opens; Back closes it (through the card's own close control); closing it
     any other way takes that entry back off, so Back then leaves as before. Our own popstate never reaches the hub's router. */
  var DESK = window.matchMedia ? window.matchMedia('(min-width:1101px)') : {matches: false};
  var cardEntry = null, cardSkip = false;
  function cardUp() { var c = $('hub-card'); return !!(c && !c.hidden); }
  function cardWatch() {
    var c = $('hub-card');
    if (!c || c.getAttribute('data-sc-hist')) return;
    c.setAttribute('data-sc-hist', '1');
    new MutationObserver(function () {
      try {
        if (cardUp()) {
          if (!cardEntry && DESK.matches && !(history.state && history.state.hubCard)) {
            /* a marker left on this entry (a reload with the card up, or Back onto it after leaving for another page) is adopted as
               this card's entry, so Back still closes it; otherwise the card gets its own entry */
            if (!(history.state && history.state.scV3Card)) history.pushState({scV3Card: 1}, '', location.href);
            cardEntry = location.href;
          }
        } else if (cardEntry) {
          var here = cardEntry === location.href && history.state && history.state.scV3Card;
          cardEntry = null;
          if (here) { cardSkip = true; history.back(); }
          else if (history.state && history.state.scV3Card) { try { history.replaceState(null, '', location.href); } catch (e) { /* blocked */ } }
        }
      } catch (e) { /* history blocked: the card's own Back still closes it */ }
    }).observe(c, {attributes: true, attributeFilter: ['hidden']});
  }
  window.addEventListener('popstate', function (e) {
    if (cardSkip) { cardSkip = false; e.stopImmediatePropagation(); return; }          /* our entry, taken off after a close */
    if (cardEntry && cardUp() && !(e.state && e.state.scV3Card)) {
      cardEntry = null;
      e.stopImmediatePropagation();
      var x = document.querySelector('#hub-card [data-hub="card-close"]');
      if (x) x.click();
    }
  }, true);

  /* ---------------------------------------------------------------- section 7 polish (2026-11-30)
     - Filters: Market and Side (and League where the hub shows it) stay first; Minimum grade and the quick toggles (Lines differ,
       Watchlist, and Fresh only / Starting soon / Moved lines where the hub has them) move, as the same nodes with their ids and
       listeners, behind one "More filters" disclosure. It opens by itself while any of them is on, and otherwise keeps the member's
       last open / closed choice (this browser only). The shell's Edge strip still presses #hub-diff / #hub-movedOnly by id.
     - First load: while the hub says it is loading the boards and no row is painted, six skeleton rows (no digits) stand in under its
       own text; they go the moment the hub paints rows or its empty reason. No request is added. */
  var MORE_KEY = 'scout-v3-more-filters';
  function moreState() { try { return localStorage.getItem(MORE_KEY) === '1'; } catch (e) { return false; } }
  function moreOn() {
    var g = $('hub-minGrade'), gl = g && g.closest('label');
    var n = (g && gl && !gl.hidden && g.value && g.value !== 'all') ? 1 : 0;
    document.querySelectorAll('#hub-filter-pop .sc-more-filters .h-quick button[aria-pressed="true"]').forEach(function () { n++; });
    return n;
  }
  function syncMore() {
    var d = document.querySelector('#hub-filter-pop .sc-more-filters');
    if (!d) return;
    var n = moreOn(), c = d.querySelector('.sc-more-n');
    if (c) c.textContent = n ? String(n) : '';
    if (n && !d.open) d.open = true;
  }
  function moreFilters() {
    var pop = $('hub-filter-pop');
    if (!pop || pop.querySelector('.sc-more-filters')) return;
    var g = $('hub-minGrade'), gl = g && g.closest('label'), quick = pop.querySelector('.h-quick');
    if (!gl && !quick) return;
    var d = document.createElement('details');
    d.className = 'sc-more-filters';
    d.innerHTML = '<summary>More filters <span class="sc-more-n h-count-badge"></span></summary><div class="sc-more-body"></div>';
    var body = d.querySelector('.sc-more-body');
    if (gl) body.appendChild(gl);
    if (quick) body.appendChild(quick);
    var foot = pop.querySelector('.h-pop-foot');
    pop.insertBefore(d, foot || null);
    d.open = moreState();
    /* the member's own open / close (a click, or Enter / Space on the summary, which clicks it); an automatic open is not a choice
       (toggle events coalesce, so they cannot tell the two apart). The listener runs before the browser toggles the details, so the
       stored choice is the state it is about to take, written at once (a reload right after the click keeps it) */
    d.querySelector('summary').addEventListener('click', function (ev) {
      if (ev.defaultPrevented) return;
      try { localStorage.setItem(MORE_KEY, d.open ? '0' : '1'); } catch (e) { /* private window: this visit only */ }
    });
    new MutationObserver(syncMore).observe(pop, {subtree: true, attributes: true, attributeFilter: ['aria-pressed', 'hidden']});
    if (g) g.addEventListener('change', syncMore);
    var tog = $('hub-filters-toggle');
    if (tog) new MutationObserver(syncMore).observe(tog, {attributes: true, attributeFilter: ['aria-expanded']});
    syncMore();
  }
  function skeleton() {
    var e = $('hub-empty');
    if (!e) return;
    var loading = !e.hidden && /^Loading/.test((e.textContent || '').trim()) && !document.querySelector('#hub-rows>tr[data-record]');
    var sk = $('sc-bd-skel');
    e.classList.toggle('sc-bd-loading', loading);
    if (!loading) { if (sk) sk.remove(); return; }
    if (sk) return;
    sk = document.createElement('div');
    sk.id = 'sc-bd-skel';
    var cards = CARDS && DESK && !DESK.matches, rows = '';      /* phone and tablet: the cards' own shape and place, so nothing moves when they come */
    sk.className = 'sc-skel ' + (cards ? 'sc-bd-cards' : 'sc-bd-skel');
    sk.setAttribute('aria-hidden', 'true');
    if (cards) for (var c = 0; c < 6; c++) {
      var figures = '<div class="k-f"><i class="sc-sk"></i><i class="sc-sk"></i><i class="sc-sk"></i><i class="sc-sk"></i></div>';
      rows += '<div class="k"><div class="k-h"><i class="sc-sk"></i><b><i class="sc-sk"></i><i class="sc-sk"></i></b><b><i class="sc-sk"></i><i class="sc-sk"></i></b></div>' + figures + figures + '<div class="k-b"><i class="sc-sk"></i></div></div>';
    }
    else for (var i = 0; i < 6; i++) rows += '<div class="sc-skrow"><span class="sc-sk c"></span><span><span class="sc-sk" style="width:55%"></span><span class="sc-sk w2" style="margin-top:8px;height:10px"></span></span><span class="sc-sk"></span><span class="sc-sk"></span></div>';
    sk.innerHTML = rows;
    e.insertAdjacentElement('afterend', sk);
  }
  function wirePolish() {
    try { moreFilters(); } catch (e) { /* the hub's own pop-over stays as it is */ }
    var e = $('hub-empty');
    if (e && !e.getAttribute('data-sc-sk')) {
      e.setAttribute('data-sc-sk', '1');
      new MutationObserver(function () { try { skeleton(); } catch (x) {} }).observe(e, {childList: true, characterData: true, subtree: true, attributes: true, attributeFilter: ['hidden']});
    }
    try { skeleton(); } catch (x) { /* the hub's own loading text stays */ }
  }

  var queued = 0;
  function run() {
    queued = 0;
    try { paintBand(); paintRows(); } catch (e) { /* keep the hub's own board */ }
    try { avatars(); wireP2(); railAuto(); cardWatch(); } catch (e) { /* the hub's own look */ }
    try { wirePolish(); } catch (e) { /* the hub's own look */ }
  }
  function soon() { if (!queued) queued = requestAnimationFrame(run); }

  document.addEventListener('scout-board-committed', function (e) {
    var d = e.detail;
    if (d && typeof d.sport === 'string' && (d.records === null || d.records instanceof Map))
      V.acceptBoard(d.sport, d.records, d.early === true);
  });
  document.dispatchEvent(new CustomEvent('scout-board-subscribed'));
  V.onHub(function (hub) {
    var hook = function () {
      var rows = $('hub-rows'), sports = $('hub-sports'), count = $('hub-count');
      if (!rows || !sports) return false;
      // Count-only refreshes change the subtitle, not every player. Row changes,
      // accepted revisions and new active sports still use the full render path.
      var mo = new MutationObserver(function (changes) {
        if (!FAST || changes.some(function (change) {
          return change.target === rows || change.target === head || change.type === 'attributes';
        })) { soon(); return; }
        if (queued) return;
        if (changes.some(function (change) { return sports.contains(change.target); })) paintBand();
        paintMeta();
      });
      mo.observe(rows, {childList: true});
      mo.observe(sports, {childList: true, subtree: true, attributes: true, attributeFilter: ['aria-pressed']});
      if (count) mo.observe(count, {childList: true, characterData: true, subtree: true});
      var head = $('hub-table') && $('hub-table').tHead;
      if (head) mo.observe(head, {childList: true});
      wireSearch(hub);
      var fitQ = 0, refit = function () { if (!fitQ) fitQ = requestAnimationFrame(function () { fitQ = 0; try { fitFooters(true); } catch (e) { /* one-line footer */ } }); };
      window.addEventListener('resize', refit);
      if (document.fonts && document.fonts.ready) document.fonts.ready.then(refit);
      if (FAST && document.fonts && document.fonts.addEventListener) document.fonts.addEventListener('loadingdone', refit);   /* speed-1217: a font that lands later changes every width */
      run();
      return true;
    };
    try { wirePolish(); } catch (e) { /* the hub's own look */ }
    if (!hook()) {
      var tries = 0, t = setInterval(function () { if (hook() || ++tries > 100) clearInterval(t); }, 100);
    }
  });
})();
