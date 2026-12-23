/* The pay page. Whop's own form is asked for here and on no other page. Nobody is ever stuck: the link to the same plan on Whop's page is in
   the HTML from the start, and it takes the form's place when the form is blocked, fails, or is not ready after eight seconds.
   What a buyer types stays in Whop's frames; this script never sees it. Every option name below is in Whop's docs (elements 1.10.0). */
(() => {
  'use strict';
  const SRC = 'https://cdn.whop.com/elements/amber/elements.js', WAIT = 8000;
  const D = JSON.parse(document.getElementById('pg-pay-data').textContent), $ = s => document.querySelector(s);
  const UTM = {utm_source: 'utmSource', utm_medium: 'utmMedium', utm_campaign: 'utmCampaign', utm_term: 'utmTerm', utm_content: 'utmContent'};
  const tags = [...new URLSearchParams(location.search)].filter(([k, v]) => UTM[k] && v);     // the ad's own utm tags go on, nothing else does
  const LOOK = {
    theme: {appearance: 'dark', accentColor: 'sky', grayColor: 'slate'},
    variables: {'--radius': '12px'},
  };
  const say = text => { $('#say').textContent = text; };
  let plan = D.plans.find(p => p.key === D.plan), run = 0, whop, checkout, script, timer, pause;

  function state(name) {
    document.body.dataset.state = name;
    $('#card').setAttribute('aria-busy', String(name === 'wait'));
  }
  function paint() {                                                  // the picked plan: its stop on the line, its tag, its links
    $('#plans').dataset.plan = plan.key;
    $('#price').textContent = plan.tag;
    for (const a of document.querySelectorAll('#plans a')) a.dataset.plan === plan.key ? a.setAttribute('aria-current', 'true') : a.removeAttribute('aria-current');
    const t = new URLSearchParams(tags).toString();
    for (const a of document.querySelectorAll('[data-whop]')) a.href = t ? plan.url + (plan.url.includes('?') ? '&' : '?') + t : plan.url;
  }
  function shut() {
    clearTimeout(timer); clearTimeout(pause);
    try { checkout && checkout.destroy(); } catch { /* a form that broke has nothing left to close */ }
    checkout = null;
    $('#whop').replaceChildren();
  }
  function stuck(slow) {
    clearTimeout(timer);
    $('#why').textContent = slow ? 'The form is slow to open.' : 'The form did not open.';
    state('stuck');
    say($('#why').textContent + ' ' + $('#finish').textContent);
  }
  function load() {
    return script || (script = new Promise((ok, no) => {
      const s = document.createElement('script');
      s.src = SRC; s.async = true; s.setAttribute('data-whop-elements', '');
      s.onload = ok;
      s.onerror = () => { script = null; s.remove(); no(new Error('blocked')); };
      document.head.append(s);
    }));
  }
  function open() {
    const mine = ++run, now = () => mine === run;
    shut(); state('wait');
    timer = setTimeout(() => now() && stuck(true), WAIT);
    load().then(() => {
      if (!now()) return;
      const back = new URL('/pay/done', location.origin), from = {source: D.place === 'site' ? 'propsgrader-site' : 'propsgrader-app'};
      back.searchParams.set('plan', plan.key);
      if (D.place !== 'site') back.searchParams.set('from', 'app');
      for (const [k, v] of tags) from[UTM[k]] = v;
      whop = whop || window.WhopElements({appearance: LOOK, skipPixel: true});
      checkout = whop.checkout.create({plan: plan.plan, returnUrl: back.href, attribution: from, onComplete: r => now() && done(r)});
      const box = $('#whop').appendChild(document.createElement('div'));
      checkout.create('checkout', {
        onReady: () => { if (now() && document.body.dataset.state !== 'done') { clearTimeout(timer); state('form'); say('Payment form ready.'); } },
        onError: () => { if (now() && document.body.dataset.state !== 'done') stuck(false); },
      }).mount(box);
    }).catch(() => now() && stuck(false));
  }
  function done(r) {                                                  // words only: Whop itself says who has paid when they sign in
    if (!r || r.result !== 'payment') return;
    clearTimeout(timer);
    state('done');
    $('#buy').hidden = true; $('#in').hidden = false;
    scrollTo(0, 0);
    $('#in h1').focus({preventScroll: true});
  }

  $('#plans').addEventListener('click', e => {
    const a = e.target.closest('a[data-plan]');
    if (!a || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    if (a.dataset.plan === plan.key) return;
    plan = D.plans.find(p => p.key === a.dataset.plan);
    const u = new URL(location.href);
    u.searchParams.set('plan', plan.key);
    history.replaceState(null, '', u);                                // a reload keeps the plan that was picked
    run++; paint(); shut(); state('wait');
    pause = setTimeout(open, 300);                                    // three quick taps open one form, not three
  });
  $('#again').addEventListener('click', open);
  paint();
  open();
})();
