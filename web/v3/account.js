/* v3 account.js - owned by page group D (account, help, sign-in states, nav extras).
   Scope: member-side account / help / paywall / signed-in states inside the member pages.
   Runs after shell.js in the same bundle, only on a v3 page (ScoutV3 is defined). Keep everything inside this IIFE: a syntax
   error here would stop the whole bundle (tests/test_ui_v3_gate.py parses every bundle file). Use the page's existing data and
   controls only (no mock data, no new API).

   Tools is the account and preferences screen in v3 (D mock "Account and preferences"). The hub's sidebar - which carries its
   Sign out link - is hidden under the v3 header, so Tools gets one Account card at the top: "Signed in with Whop", the name the
   hub itself shows (its own Sign out link's "Signed in as ..." title or its account menu), and the same /auth/logout link.
   The hub rewrites #hub-tools-body each time Tools opens; an observer puts the card back. Nothing else is added. */
(function () {
  'use strict';
  var V = window.ScoutV3;
  if (!V) return;

  function who(hub) {
    var a = hub.querySelector('.h-signout[title]'), t = a && a.getAttribute('title') || '';
    if (/^Signed in as /.test(t)) return t.slice(13).trim();
    var s = hub.querySelector('.h-account summary span'), n = s && s.textContent.trim();
    return n && n !== 'Account' ? n : '';
  }

  /* launch-1225 4.4 (mark "cancel"): the plan is changed or cancelled from here, two taps after More. A Whop member goes to Whop's own page
     (pay.py MEMBERSHIPS), an Apple member to Apple's; the installed app opens both outside itself. No price and no date: we do not hold them. */
  var CANCEL = (' ' + (document.documentElement.dataset.launch || '') + ' ').indexOf(' cancel ') >= 0;
  var short = window.matchMedia('(max-width:920px)');          /* the width in account.css: there it stands after Sign out, for the eye and for a screen reader */
  function put(a) { var out = a.parentNode.querySelector('a[href="/auth/logout"]'); a.parentNode.insertBefore(a, short.matches ? out.nextSibling : out); }
  if (CANCEL && short.addEventListener) short.addEventListener('change', function () { var a = document.querySelector('#hub-tools-body .v3-plan'); if (a) put(a); });
  function plan(sec, href) {
    var a = document.createElement('a');
    a.className = 'v3-plan'; a.href = href; a.target = '_blank'; a.rel = 'noopener'; a.textContent = 'Change or cancel plan';
    sec.appendChild(a);
    put(a);
  }

  /* the iPhone app is in the App Store (mark "store"): a row of its own under Account for a member who has this page open in a browser, never
     inside the app itself and not on Android. The same sign-in opens it there. */
  var ROOT = document.documentElement;
  var APP = (' ' + (ROOT.dataset.launch || '') + ' ').indexOf(' store ') >= 0 && !/Android/.test(navigator.userAgent) && !ROOT.hasAttribute('data-pg-iphone');
  function getApp(sec) {
    var row = document.createElement('section');
    row.className = 'v3-getapp';
    row.setAttribute('aria-labelledby', 'v3-getapp-t');
    row.innerHTML = '<div><h2 id="v3-getapp-t">Prop Grader for iPhone</h2><p>Sign in with the same account.</p></div>' +
      '<a href="https://apps.apple.com/us/app/prop-grader/id6849933534" target="_blank" rel="noopener">Open the App Store</a>';
    sec.insertAdjacentElement('afterend', row);
  }

  function card(hub) {
    var body = hub.querySelector('#hub-tools-body');
    if (!body || body.querySelector('.v3-acct')) return;
    var name = who(hub), sec = document.createElement('section');
    sec.className = 'v3-acct';
    sec.setAttribute('aria-labelledby', 'v3-acct-t');
    sec.innerHTML = '<div><h2 id="v3-acct-t">Account</h2><b>Signed in with Whop' + (name ? ' · ' + V.esc(name) : '') + '</b>' +
      '<p>Your membership, billing and cancelling live in your Whop account.</p></div><a href="/auth/logout">Sign out</a>';
    if (hub.dataset.billing === 'demo') {
      sec.querySelector('b').textContent = 'Prop Grader Demo';
      sec.querySelector('p').textContent = 'Picks and slips stay in this demo account. No subscription is attached.';
    } else if (hub.dataset.billing === 'apple') {
      sec.querySelector('b').textContent = 'Subscribed through Apple';
      var help = sec.querySelector('p');
      help.textContent = 'Change or cancel it in your iPhone\'s Settings: tap your name, then Subscriptions.';
      var channel = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.pgPurchase;
      if (channel && typeof channel.postMessage === 'function') {
        var manage = document.createElement('button');
        manage.type = 'button';
        manage.textContent = CANCEL ? 'Change or cancel plan' : 'Manage subscription';
        manage.addEventListener('click', function (e) { if (e.isTrusted) try { channel.postMessage({ action: 'manage' }); } catch (err) { manage.remove(); } });
        help.parentElement.appendChild(manage);
      } else if (CANCEL) plan(sec, 'https://apps.apple.com/account/subscriptions');
    } else if (CANCEL) plan(sec, 'https://whop.com/@me/settings/memberships');
    body.insertBefore(sec, body.firstChild);
    if (APP && !body.querySelector('.v3-getapp')) getApp(sec);
  }

  /* journey 2026-11-30 (owner brief section 8): a Sign in / Check again link on a member page (the CS2 gate, the LoL and sports gates)
     returns to this exact page after Whop sign-in, hash included: /auth/login?next=<path+query+hash>. The server checks the value
     (reviews.safe_next: the app's own pages only) and ignores anything else. Rewritten at the moment of the click, so it is always the
     current address. */
  document.addEventListener('click', function (e) {
    var a = e.target.closest && e.target.closest('a[href="/auth/login"]');
    if (!a) return;
    var here = location.pathname + location.search + location.hash;
    if (here !== '/' && here.length <= 600) a.setAttribute('href', '/auth/login?next=' + encodeURIComponent(here));
  }, true);
  /* signin-1224: Sign out is the first thing on the app's Tools page and one tap ended the sign-in; the way back is Whop's whole sign-in
     again (owner, Dec 24). In the app it asks first; the shell draws the question as the phone's own alert. */
  // Android handles a tapped demo logout with its own confirmation dialog.
  var nativeDemoLogout = /(?:^|\s)PropGraderAndroid\/1\.1(?:\s|$)/.test(navigator.userAgent);
  if (document.documentElement.hasAttribute('data-app-feel')) document.addEventListener('click', function (e) {
    var a = e.target.closest && e.target.closest('a[href="/auth/logout"]');
    if (a && document.querySelector('#u-hub[data-billing="demo"]')) {
      if (nativeDemoLogout) return;
      if (!window.confirm('Sign out of Prop Grader Demo? Use the demo sign-in to return.')) {
        e.preventDefault();
        e.stopPropagation();
      }
      return;
    }
    if (a && !window.confirm('Sign out on this phone? ' + (document.querySelector('#u-hub[data-billing="apple"]') ?
      'Your Apple subscription stays active, so the app can open your board again next time.' : 'You will need to sign in with Whop again.'))) { e.preventDefault(); e.stopPropagation(); }
  }, true);
  /* a signed-in visitor without access (never paid, or a membership that ended) reads one more line on the gate: how to get back in */
  function renewLine(g) {
    if (!g || g.hidden || g.querySelector('.v3-renew') || !g.querySelector('a[href="/auth/logout"]')) return;
    var p = document.createElement('div');
    p.className = 'small v3-renew';
    p.textContent = 'Membership ended? Renew it on Whop, then press Check again.';
    var up = g.querySelector('a.go');
    (up || g.querySelector('h3')).insertAdjacentElement('afterend', p);
  }
  var gate = document.getElementById('gate');
  if (gate && window.MutationObserver) {
    renewLine(gate);
    new MutationObserver(function () { try { renewLine(gate); } catch (e) { /* keep the gate as it is */ } }).observe(gate, { childList: true, attributes: true, attributeFilter: ['hidden'] });
  }

  V.onHub(function (hub) {
    var run = function () { try { card(hub); } catch (e) { if (window.console) console.error(e); } };
    run();
    var body = hub.querySelector('#hub-tools-body');          // only the Tools body: the board's own re-renders never reach this
    if (window.MutationObserver) new MutationObserver(run).observe(body || hub, { childList: true, subtree: !body });
  });
})();
