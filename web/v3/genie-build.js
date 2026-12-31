/* v3 genie-build.js - one field at the top of Auto-build: "Tell Genie what to build" (launch part genieall).
   Runs after shell.js and slips.js in the member bundle. Everything it does goes through window.GraderGenie (web/upgrade-hub.js): read()
   understands the words, build() sets the builder's own controls and runs its own Generate. No line, grade or chance is read here, and
   nothing is put on the member's slip. Keep everything inside this IIFE: a syntax error here would stop the whole bundle. */
(function () {
  'use strict';
  if (!window.ScoutV3) return;
  var V = window.ScoutV3, esc = V.esc;
  var S = {seq: 0, busy: false, building: false, told: false, own: '', put: ''};  /* told: what the words still hold was said. own: the member's number of slips before the words set it to put */
  function on() { return / genieall /.test(' ' + (document.documentElement.getAttribute('data-launch') || '') + ' '); }
  function $(id) { return document.getElementById(id); }
  function quoted(list) { return list.map(function (x) { return '\u201c' + x + '\u201d'; }).join(', '); }
  /* three requests that work on this member's own boards: each names the sport with the most matches that can fill it on its app */
  function examples() {
    var G = window.GraderGenie, form = $('hub-generation-book'), app = form && form.value || 'prizepicks';
    var s = [].slice.call(document.querySelectorAll('#hub-generation-sports > label:not(.sb-sport-empty) input')).map(function (i) {
      var n = i.parentNode.querySelector('span');
      return {id: i.value, name: n && n.firstChild && n.firstChild.nodeType === 3 ? n.firstChild.nodeValue.trim() : ''};      /* not the count of open lines behind it */
    }).filter(function (x) { return x.name; });
    function best(platform, side, other) {
      var list = s.map(function (x) { return {name: x.name, n: G.room(x.id, platform, side)}; }).sort(function (x, y) { return y.n - x.n; });
      var next = list.filter(function (x) { return x.name !== other && x.n >= 6; })[0];                                 /* another sport for variety, when it has plenty */
      return ((other && next) || list[0] || {name: ''}).name;
    }
    var a = best(app, 'under'), c = best(app, 'any'), b = best('underdog', 'any', a);
    return ['3-pick ' + a + ' Flex, unders only', 'Highest chance 2-pick ' + c, '4-pick ' + b + ' slip on Underdog'].map(function (t) { return t.replace(/ +/g, ' ').trim(); });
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
  function build(d, tok) {
    var G = window.GraderGenie, c = Object.assign({}, d.command), form = $('hub-generation-slips');
    var own = S.own && form.value === S.put ? S.own : form.value, rest = G.words(Object.assign({}, c, {slips: 0}), d.found);
    c.slips = c.slips || Number(own);                                                /* "slips" without a number: the member's own, not that of the request before */
    var line = G.words(c, d.found) + (rest ? '' : ' \u00b7 With the settings below');
    S.building = true; S.rest = null;
    show(line, false, 'Building\u2026');
    return Promise.resolve(G.build(c, d.found, d.lost, true)).then(function (x) {
      if ($('gb-q').value.trim() !== S.text) G.drop();                                /* other words by now */
      S.own = form.value !== own ? own : ''; S.put = form.value;
      if (tok === S.seq) show(line, (x && x.ok ? '<button type="button" class="gb-chip" data-gb-see>See the slips</button>' : '') +
        (S.own ? '<button type="button" class="gb-chip" data-gb-undo>Undo: back to ' + esc(S.own) + (S.own === '1' ? ' slip' : ' slips') + '</button>' : ''), x && x.said, true);
    });
  }
  function settle(work, tok) {
    work.catch(function () { if (tok === S.seq) show('Answers are not available right now. Try again.', true); }).then(function () { if (tok === S.seq) { S.building = false; busy(false); } });
  }
  /* a setting below was changed by hand: the last answer's line is not about it any more. What no control shows (names, a letter, an hour) stays in
     for Generate slips while the words stand in the field, and is said */
  function formUsed(e) {
    if (!S.building && e && e.target && e.target.id === 'hub-generation-slips') S.own = '';                    /* the member's own choice now */
    var back = document.querySelector('#gb-out [data-gb-back]');
    if (back) back.remove();                                                                                    /* "Back to 8 slips." is about the change before this one */
    if (S.busy || S.told || !(back || document.querySelector('#gb-out .gb-line'))) return;
    var held = window.GraderGenie.held();
    S.rest = null; S.seq++; S.told = !!held;
    show(held ? held.charAt(0).toUpperCase() + held.slice(1) + ': Generate slips still keeps to that. Change the words above to drop it.' : '', !held);
  }
  function run(text, allow) {
    var G = window.GraderGenie, box = $('gb-q'), t = String(text || '').trim();
    if (!G || S.busy) return;
    if (!t) { show('Say what to build first, or try one of these.', true); return; }
    if (window.matchMedia && window.matchMedia('(pointer: coarse)').matches) box.blur();          /* the keyboard would lie over the answer */
    var tok = ++S.seq, at = $('gb-out').contains(document.activeElement);
    busy(true); S.told = false; S.text = t; G.drop();
    show('Reading your request\u2026', false);
    if (at) { $('gb-out').tabIndex = -1; $('gb-out').style.outline = 'none'; $('gb-out').focus({preventScroll: true}); }      /* the example just pressed is gone: the keyboard goes on from here */
    settle(Promise.resolve(G.read('build', t, allow)).then(function (d) {
      if (tok !== S.seq) return;
      if (d.error) return show(d.error, true);
      if (d.ask) {
        var out = $('gb-out');
        return G.permission(out, function (yes) { out.innerHTML = ''; run(t, yes); });
      }
      if (d.many.length) return show(G.many(d.many) + ' Nothing was built.', true);
      if (d.missing.length && !d.unknown.length && d.known && d.lost.length === d.missing.length) {      /* a left-out name we cannot find: said first; the member's tap builds without it */
        S.rest = d;
        return show('No player or team called ' + quoted(d.missing) + ' was found, so nothing would be left out. Check the spelling, or build without that part.', '<button type="button" class="gb-chip" data-gb-rest>Build anyway</button>');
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
    f.innerHTML = '<div class="gb-row"><svg class="gb-mark" width="24" height="24" aria-hidden="true" focusable="false" viewBox="0 0 24 24" fill="currentColor"><path d="M10 2c1.2 7.4 2.2 8.7 10 10-7.8 1.3-8.8 2.6-10 10C8.8 14.6 7.8 13.3 0 12 7.8 10.7 8.8 9.4 10 2zM19 0c.6 3.6 1.2 4 5 5-3.8.7-4.2 1.2-5 5-.8-3.8-1.2-4.3-5-5 3.8-1 4.4-1.4 5-5z"/></svg><input id="gb-q" type="text" maxlength="300" autocomplete="off" enterkeyhint="go" placeholder="Tell Genie what to build" aria-label="Tell Genie what to build">' +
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
      if (e.target.closest('[data-gb-undo]')) {                                      /* the number of slips as it stood in the form; what was built stays */
        var n = $('hub-generation-slips');
        if (!S.own || !n) return;
        var own = S.own;
        n.value = own; n.dispatchEvent(new Event('change', {bubbles: true}));
        $('gb-out').tabIndex = -1; $('gb-out').style.outline = 'none'; $('gb-out').focus({preventScroll: true});
        var now = S.seq, say = document.querySelector('#gb-out [role=status]');
        setTimeout(function () {                                                      /* words put into a message area that already stands there are read aloud */
          if (now === S.seq && say.isConnected) say.insertAdjacentHTML('afterbegin', '<p class="gb-line" data-gb-back>Back to ' + esc(own) + (own === '1' ? ' slip.' : ' slips.') + '</p>');
        }, 60);
        return;
      }
      if (rest && S.rest) { busy(true); settle(build(S.rest, ++S.seq), S.seq); return; }
      if (!b) return;
      $('gb-q').value = b.getAttribute('data-gb');
      run($('gb-q').value);
    });
    f.addEventListener('input', function () {                    /* other words: an answer still on its way is not theirs; a build that runs goes on */
      if (S.building) return;
      S.seq++; busy(false); S.told = false; window.GraderGenie.drop();
      if ($('gb-out').querySelector('.gb-line') || !$('gb-out').querySelector('.gb-chips')) { S.rest = null; show('', true); }
    });
    f.addEventListener('change', function (e) { e.stopPropagation(); });       /* the form below takes a change here for one of its settings */
    gen.addEventListener('change', formUsed);
    window.addEventListener('grader:words-dropped', function (e) { S.seq++; S.told = true; show(e.detail, true); });      /* One game, Starting soon and the like build their own way */
    /* sports can join the board after the page is drawn */
    var box = $('hub-generation-sports');
    if (box && window.MutationObserver) new MutationObserver(function (list) {
      var c = document.querySelector('#gb-out .gb-chips');
      if (c && !S.busy && !c.querySelector('[data-gb-rest],[data-gb-see],[data-gb-undo]') && list.some(function (m) { return m.addedNodes.length && m.target === box; })) c.outerHTML = chips();
    }).observe(box, {childList: true});
    return true;
  }
  V.onHub(function () {
    var n = 0;
    (function again() { if (!mount() && on() && n++ < 40) setTimeout(again, 250); })();
  });
})();
