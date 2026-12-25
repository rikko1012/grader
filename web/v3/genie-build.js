/* v3 genie-build.js - one field at the top of Auto-build: "Tell Genie what to build" (launch part genieall).
   Runs after shell.js and slips.js in the member bundle. Everything it does goes through window.GraderGenie (web/upgrade-hub.js): read()
   understands the words, build() sets the builder's own controls and runs its own Generate. No line, grade or chance is read here, and
   nothing is put on the member's slip. Keep everything inside this IIFE: a syntax error here would stop the whole bundle. */
(function () {
  'use strict';
  if (!window.ScoutV3) return;
  var V = window.ScoutV3, esc = V.esc;
  var S = {seq: 0, busy: false, building: false};
  function on() { return / genieall /.test(' ' + (document.documentElement.getAttribute('data-launch') || '') + ' '); }
  function $(id) { return document.getElementById(id); }
  function quoted(list) { return list.map(function (x) { return '\u201c' + x + '\u201d'; }).join(', '); }
  /* three requests that work on this member's own boards */
  function examples() {
    var s = [].slice.call(document.querySelectorAll('#hub-generation-sports > label:not(.sb-sport-empty) input')).map(function (i) {
      var n = i.parentNode.querySelector('span');
      return n && n.firstChild && n.firstChild.nodeType === 3 ? n.firstChild.nodeValue.trim() : '';      /* not the count of open lines behind it */
    }).filter(Boolean), a = s[0] || '', b = s[1] || a;
    return ['3-pick ' + a + ' Flex, unders only', 'Highest chance 2-pick ' + a, '4-pick ' + b + ' slip on Underdog'].map(function (t) { return t.replace(/ +/g, ' ').trim(); });
  }
  function chips(first) {
    return '<div class="gb-chips" role="group" aria-label="Examples">' + (first || '') + examples().map(function (t) {
      return '<button type="button" class="gb-chip" data-gb="' + esc(t) + '">' + esc(t) + '</button>';
    }).join('') + '</div>';
  }
  /* what stands under the field: a line of words, the examples, or both */
  function show(line, withChips, more, alone) {
    var box = $('gb-out');
    if (!box) return;
    box.innerHTML = '<div role="status" aria-live="polite">' + (line ? '<p class="gb-line">' + esc(line) + '</p>' : '') + (more ? '<p class="gb-more">' + esc(more) + '</p>' : '') + '</div>' + (withChips ? alone ? '<div class="gb-chips">' + withChips + '</div>' : chips(withChips === true ? '' : withChips) : '');
  }
  function busy(yes) {
    var b = $('gb-go');
    S.busy = yes;
    if (yes) b.setAttribute('aria-disabled', 'true'); else b.removeAttribute('aria-disabled');
  }
  /* "no Lakers" on a day without them: nothing to leave out. Said first; the member's tap builds the rest */
  function onlyLeftOut(t, missing) {
    var low = t.toLowerCase();
    return missing.every(function (m) { return new RegExp('\\b(no|not|without|except|minus)( (the|any))? ' + m.toLowerCase().replace(/[^a-z0-9 ]/g, '.') + '(?![a-z0-9])').test(low); });
  }
  function build(d, tok) {
    var G = window.GraderGenie, line = G.words(d.command, d.found) || 'With the settings below';
    S.building = true; S.rest = null;
    show(line, false, 'Building\u2026');
    return Promise.resolve(G.build(d.command, d.found)).then(function (x) {
      if (tok === S.seq) show(line, x && x.ok ? '<button type="button" class="gb-chip" data-gb-see>See the slips</button>' : false, x && x.said, true);
    });
  }
  function settle(work, tok) {
    work.catch(function () { if (tok === S.seq) show('Answers are not available right now. Try again.', true); }).then(function () { if (tok === S.seq) { S.building = false; busy(false); } });
  }
  function run(text, allow) {
    var G = window.GraderGenie, box = $('gb-q'), t = String(text || '').trim();
    if (!G || S.busy) return;
    if (!t) { show('Say what to build first, or try one of these.', true); return; }
    if (window.matchMedia && window.matchMedia('(pointer: coarse)').matches) box.blur();          /* the keyboard would lie over the answer */
    var tok = ++S.seq;
    busy(true);
    show('Reading your request\u2026', false);
    settle(Promise.resolve(G.read('build', t, allow)).then(function (d) {
      if (tok !== S.seq) return;
      if (d.error) return show(d.error, true);
      if (d.ask) {
        var out = $('gb-out');
        return G.permission(out, function (yes) { out.innerHTML = ''; run(t, yes); });
      }
      if (d.missing.length && !d.unknown.length && d.known && onlyLeftOut(t, d.missing)) {
        S.rest = d;
        return show(quoted(d.missing) + (d.missing.length === 1 ? ' is' : ' are') + ' not on the board right now, so there is nothing to leave out.', '<button type="button" class="gb-chip" data-gb-rest>Build the rest</button>');
      }
      if (d.missing.length && d.idle && d.idle.length === d.missing.length) return show('No ' + d.idle.join(' or ') + ' lines on the board right now, so nothing was built.', true);
      if (d.missing.length) return show('Not on the board right now: ' + quoted(d.missing) + '. Check the spelling, or try one of these.', true);
      if (d.unknown.length) return show('Auto-build cannot do ' + quoted(d.unknown) + ' from here, so nothing was built. Try one of these.', true);
      if (!d.known && !d.found.length) return show('Not sure what to build for that. Try one of these.', true);
      return build(d, tok);
    }), tok);
  }
  function mount() {
    var gen = document.querySelector('#hub-studio-section .h-generator');
    if (!gen || !window.GraderGenie || !on()) return false;
    if ($('gb-ask')) return true;
    var f = document.createElement('form');
    f.id = 'gb-ask'; f.className = 'gb-ask'; f.noValidate = true;
    f.innerHTML = '<div class="gb-row"><input id="gb-q" type="text" maxlength="300" autocomplete="off" enterkeyhint="go" placeholder="Tell Genie what to build" aria-label="Tell Genie what to build">' +
      '<button type="submit" id="gb-go">Build</button></div><div id="gb-out"></div>';
    gen.insertBefore(f, gen.firstChild);
    show('', true);
    f.addEventListener('submit', function (e) { e.preventDefault(); run($('gb-q').value); });
    f.addEventListener('click', function (e) {
      var rest = e.target.closest('[data-gb-rest]'), b = e.target.closest('[data-gb]');
      if (S.busy) return;
      if (e.target.closest('[data-gb-see]')) {
        var first = document.querySelector('#hub-generated .h-batch-head') || $('hub-generated');
        if (first) first.scrollIntoView({block: 'start'});
        return;
      }
      if (rest && S.rest) { busy(true); settle(build(S.rest, ++S.seq), S.seq); return; }
      if (!b) return;
      $('gb-q').value = b.getAttribute('data-gb');
      run($('gb-q').value);
    });
    f.addEventListener('input', function () {                    /* other words: an answer still on its way is not theirs; a build that runs goes on */
      if (S.building) return;
      S.seq++; busy(false);
      if ($('gb-out').querySelector('.gb-line') || !$('gb-out').querySelector('.gb-chips')) { S.rest = null; show('', true); }
    });
    f.addEventListener('change', function (e) { e.stopPropagation(); });       /* the form below takes a change here for one of its settings */
    /* sports can join the board after the page is drawn */
    var box = $('hub-generation-sports');
    if (box && window.MutationObserver) new MutationObserver(function (list) {
      var c = document.querySelector('#gb-out .gb-chips');
      if (c && !S.busy && !c.querySelector('[data-gb-rest],[data-gb-see]') && list.some(function (m) { return m.addedNodes.length && m.target === box; })) c.outerHTML = chips();
    }).observe(box, {childList: true});
    return true;
  }
  V.onHub(function () {
    var n = 0;
    (function again() { if (!mount() && on() && n++ < 40) setTimeout(again, 250); })();
  });
})();
