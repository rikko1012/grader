/* v3 notify.js - notify-1227 (owner 2026-12-27: "People should be able to turn notifications on and get notified on board drops etc notified on
   starred players notified on if a prop hit etc"). Part of the member bundle while SCOUT_NOTIFY=1 (ui_v3.NOTIFY_PARTS); notify.py does the rest.

   One block "Notifications": on Account & tools under the Account card and first on Alerts. One main switch, a switch for each kind, quiet at
   night, "Send a test". Where messages arrive: this phone or browser when window.scoutPush can (notify-device.js), else the member's Whop
   account (features.notify.whop of /me). With neither the block is not on the page at all. The bell's panel has the way here and, for somebody
   who has not switched it on, one line that goes away for good with its x. The phone's own question comes only after a tap on our switch. */
(function () {
  'use strict';
  var V = window.ScoutV3, D = document, API = '/api/upgrade/notify', HINT = 'scout-notify-hint';
  if (!V || window.scoutNotify) return;

  var KINDS = [
    ['drops', 'New lines on the board', 'When an app puts up a batch of lines in your sports'],
    ['starred', 'Starred players', 'When a player you starred gets a line or it moves'],
    ['results', 'My picks', 'When a pick or slip you track is settled'],
    ['saved', 'Saved filters', 'When a new line matches one of your saved filters'],
    ['potd', 'Pick of the Day', 'When the pick of the day is out']
  ];
  var S = {doc: null, sure: null, want: null, busy: false, saves: 0, next: null, asked: false, say: '', bad: false, dev: null, nodes: {}};
  var GEAR = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h10M18 7h2M4 17h2M10 17h10"/><circle cx="16" cy="7" r="2"/><circle cx="8" cy="17" r="2"/></svg>';

  function feature() {
    try { var me = window.GraderMe && window.GraderMe(); return me && me.features && me.features.notify || null; } catch (e) { return null; }
  }
  function can() { try { return window.scoutPush && window.scoutPush.can() || null; } catch (e) { return null; } }
  function shown() { var f = feature(); return !!f && !!(f.whop || can()); }
  function isOn() { var f = feature(); return S.doc ? S.doc.on : S.want != null ? S.want : !!(f && f.on); }
  function zone() { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || null; } catch (e) { return null; } }

  function call(body) {
    return fetch(API, body ? {method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)} : {credentials: 'same-origin'})
      .then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (d) {
          if (!r.ok) throw new Error(d.error || 'That did not work. Try again in a moment.');
          return d;
        });
      }, function () { throw new Error('No connection. Try again in a moment.'); });
  }
  function device() {                                   /* this phone or browser: on / off / blocked, null when it cannot */
    if (!can()) { S.dev = null; return Promise.resolve(null); }
    return Promise.resolve(window.scoutPush.state()).then(function (s) { S.dev = s; return s; }, function () { return null; });
  }
  function load() {
    if (S.asked) return;
    S.asked = true;
    var saves = S.saves;
    Promise.all([call(), device()]).then(function (a) {
      if (!S.busy && S.saves === saves) S.doc = S.sure = a[0];
      else if (!S.sure) S.sure = a[0];                  /* something was saved meanwhile: that answer is newer than this one */
      paint();
    }, function (e) { S.asked = false; tell(e.message, true); });
  }
  function tell(text, bad) { S.say = text || ''; S.bad = !!bad; paint(); }

  /* a choice shows at once and goes back when it could not be saved; what is tapped meanwhile is saved right after */
  function mix(a, b) {
    var out = JSON.parse(JSON.stringify(a || {}));
    Object.keys(b).forEach(function (k) { if (k === 'kinds') out.kinds = mix(out.kinds, b.kinds); else out[k] = b[k]; });
    return out;
  }
  function save(change, done) {
    if (S.doc) S.doc = mix(S.doc, change); else if ('on' in change) S.want = change.on;
    S.say = '';
    if (S.busy) { S.next = mix(S.next, change); paint(); return; }
    var z = zone();
    if (z) change = mix(change, {tz: z});
    S.busy = true; paint();
    call(change).then(function (d) {
      var more = S.next;
      S.busy = false; S.saves++; S.next = null; S.want = null; S.doc = S.sure = d;
      if (more) save(more, done); else tell(done || '');
    }, function (e) { S.busy = false; S.next = null; S.want = null; S.doc = S.sure; tell(e.message, true); });
  }
  var BLOCKED = 'Notifications are blocked for Prop Grader on this device. Allow them in its settings, then switch this on.';
  function ask() {                                      /* only from a tap: the phone's own question */
    return Promise.resolve(window.scoutPush.on()).then(function (s) { S.dev = s; return s; }, function () { S.dev = 'off'; return 'off'; });
  }
  function turn(on) {
    var f = feature() || {};
    if (!on) {
      if (can()) Promise.resolve(window.scoutPush.off()).then(function () { S.dev = 'off'; paint(); }, function () { /* the switch itself stops every message */ });
      save({on: false});
      return;
    }
    if (!can()) { save({on: true}); return; }
    ask().then(function (s) {
      if (s === 'on' || f.whop) save({on: true}, s === 'blocked' ? 'This device blocks them, so they go to your Whop account.' : '');
      else tell(s === 'blocked' ? BLOCKED : 'Not switched on. Tap again and choose Allow.', true);
    });
  }

  function sw(name, on, label) {
    return '<button type="button" class="sc-nt__sw" role="switch" aria-checked="' + !!on + '" aria-label="' + V.esc(label) + '" data-nt="' + name + '"><i></i></button>';
  }
  function row(name, title, line, on, wait) {
    return '<div class="sc-nt__row"><div><b>' + V.esc(title) + '</b><small>' + V.esc(line) + '</small></div>' + (wait ? '' : sw(name, on, title)) + '</div>';
  }
  function where() {
    if (S.dev === 'on') return can() === 'app' ? 'They arrive on this phone.' : 'They arrive in this browser, also when Prop Grader is closed.';
    if (S.doc && S.doc.device) return 'They arrive in the browser you switched them on in.';
    return (feature() || {}).whop ? 'They arrive in the Whop app, on the account you signed in with.' : '';
  }
  function html() {
    var on = isOn(), d = S.doc, out = '<div class="sc-nt__top"><div><h2>Notifications</h2><p>' +
      V.esc(on ? where() : 'New lines, your starred players and whether your picks hit, even when Prop Grader is closed.') + '</p></div>' + sw('main', on, 'Notifications') + '</div>';
    if (on) {
      out += '<div class="sc-nt__rows">' + KINDS.map(function (k) { return row(k[0], k[1], k[2], d && d.kinds[k[0]], !d); }).join('') +
        row('quiet', 'Quiet at night', '10 PM to 8 AM. Results wait until the morning', d && d.quiet, !d) + '</div>' +
        '<div class="sc-nt__end"><button type="button" data-nt="test"' + (d ? '' : ' disabled') + '>Send a test</button>' +
        (S.dev === 'off' ? '<button type="button" data-nt="here">Get them on this ' + (can() === 'app' ? 'phone' : 'device') + '</button>' : '') + '</div>';
    }
    return out + '<p class="sc-nt__say" role="status"></p>';
  }
  /* The same rows with other choices are changed where they stand: a finger already on its way still meets its switch, and the knob slides. */
  function draw(n) {
    var on = isOn(), d = S.doc, shape = [on, !!d, S.dev === 'off'].join();
    if (n._shape !== shape) {
      var had = n.contains(D.activeElement) && D.activeElement.getAttribute('data-nt');
      n.innerHTML = html(); n._shape = shape;
      if (had) { var again = n.querySelector('[data-nt="' + had + '"]'); if (again) again.focus({preventScroll: true}); }
    }
    [].forEach.call(n.querySelectorAll('[role=switch]'), function (b) {
      var k = b.getAttribute('data-nt'), v = String(!!(k === 'main' ? on : k === 'quiet' ? d && d.quiet : d && d.kinds[k]));
      if (b.getAttribute('aria-checked') !== v) b.setAttribute('aria-checked', v);
    });
    var p = n.querySelector('.sc-nt__top p'), text = on ? where() : p.textContent, say = n.querySelector('.sc-nt__say');
    if (p.textContent !== text) p.textContent = text;
    if (say.textContent !== S.say) say.textContent = S.say;
    say.classList.toggle('is-bad', S.bad);
  }
  function press(e) {
    var b = e.target.closest('[data-nt]'), k = b && b.getAttribute('data-nt');
    if (!b || b.disabled) return;
    var want = b.getAttribute('aria-checked') !== 'true';
    if (k === 'main') turn(want);
    else if (k === 'quiet') save({quiet: want});
    else if (k === 'here') ask().then(function (s) { tell(s === 'on' ? 'They arrive here from now on.' : s === 'blocked' ? BLOCKED : '', s === 'blocked'); });
    else if (k === 'test') {
      if (S.busy) return;
      S.busy = true; tell('Sending...');
      var over = function (text, bad) { var more = S.next; S.busy = false; S.next = null; if (more) save(more, text); else tell(text, bad); };
      call({test: true}).then(function (d) { over(d.way === 'whop' ? 'Sent. Look in the Whop app.' : 'Sent. It arrives in a few seconds.'); }, function (x) { over(x.message, true); });
    } else { var c = {kinds: {}}; c.kinds[k] = want; save(c); }
  }

  function place(id) {
    var body = D.getElementById(id), n = S.nodes[id];
    if (!body) return;
    if (!shown()) { if (n) n.remove(); return; }
    if (id === 'hub-tools-body' && !body.children.length) return;        /* the page fills it when it opens */
    if (!n) {
      n = S.nodes[id] = D.createElement('section');
      n.className = 'sc-nt'; n.setAttribute('aria-label', 'Notifications');
      n.addEventListener('click', press);
    }
    if (n.parentNode !== body) {
      var a = id === 'hub-tools-body' && (body.querySelector('.v3-getapp') || body.querySelector('.v3-acct'));
      body.insertBefore(n, a ? a.nextSibling : body.firstChild);
    }
    draw(n);
    if (isOn() && n.offsetParent) load();
  }

  /* ------------------------------------------------------------------ the bell's panel: the way to the settings, and one line for somebody who has it off */
  function hinted() { try { return localStorage.getItem(HINT) === '1'; } catch (e) { return true; } }
  function bell() {
    var p = D.getElementById('sc-bell');
    if (!p) return;
    if (!p.__nt) {
      p.__nt = true;
      new MutationObserver(bell).observe(p, {attributes: true, attributeFilter: ['hidden']});
      p.addEventListener('click', function (e) {
        var b = e.target.closest('[data-nt-bell]'), k = b && b.getAttribute('data-nt-bell');
        if (!b) return;
        if (k !== 'on') { try { localStorage.setItem(HINT, '1'); } catch (x) { /* it shows again next time */ } }
        if (k === 'x') { bell(); return; }
        if (k === 'on') turn(true);
        if (window.scoutBell) window.scoutBell.close();
        location.hash = '#/alerts';
      });
    }
    var head = p.querySelector('.sc-bell__head'), gear = head.querySelector('[data-nt-bell="set"]'), line = p.querySelector('.sc-nt-hint'), ok = shown(), want = ok && !isOn() && !hinted();
    if (ok && !gear) head.querySelector('.sc-bell__x').insertAdjacentHTML('beforebegin', '<button type="button" class="sc-bell__x" data-nt-bell="set" aria-label="Notification settings">' + GEAR + '</button>');
    if (!ok && gear) gear.remove();
    if (want && !line) head.insertAdjacentHTML('afterend', '<div class="sc-nt-hint"><p>Get told when a line moves or your pick hits.</p><button type="button" data-nt-bell="on">Turn on</button>' +
      '<button type="button" class="sc-bell__x" data-nt-bell="x" aria-label="Do not show this again">' + head.querySelector('[data-bell=close] svg').outerHTML + '</button></div>');
    if (!want && line) line.remove();
  }

  function paint() {
    try { place('hub-tools-body'); place('hub-alerts-body'); bell(); } catch (e) { if (window.console) console.error(e); }
  }
  V.onHub(function () {
    ['hub-tools-body', 'hub-alerts-body'].forEach(function (id) {
      var body = D.getElementById(id);                  /* the hub writes both pages anew: the block is put back, with what it said */
      if (body && window.MutationObserver) new MutationObserver(function () { if (!S.nodes[id] || S.nodes[id].parentNode !== body) paint(); }).observe(body, {childList: true});
    });
    paint();
    var f = feature(), z = zone();                      /* a trip: the nights follow the phone's own clock */
    if (f && f.on && z && z !== f.tz) call({tz: z}).catch(function () { /* the next visit says it again */ });
  });
  /* the panel of the bell is made at its first opening */
  if (window.MutationObserver) { var mo = new MutationObserver(function () { if (D.getElementById('sc-bell')) { mo.disconnect(); bell(); } }); mo.observe(D.body, {childList: true}); }
  /* back from the phone's settings: what this device allows may have changed */
  D.addEventListener('visibilitychange', function () { if (D.visibilityState === 'visible' && S.asked && can()) device().then(paint); });
  window.scoutNotify = {paint: paint, shown: shown, open: function () { location.hash = '#/alerts'; }};
})();
