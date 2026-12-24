/* The pay page. Whop's own form is asked for here and on no other page. Nobody is ever stuck: the link to the same plan on Whop's page is in
   the HTML from the start, and it takes the form's place when the form is blocked, fails, or is not ready after eight seconds.
   What a buyer types stays in Whop's frames; this script never sees it. Every option name below is in Whop's docs (elements 1.10.0). */
(() => {
  'use strict';
  const SRC = 'https://cdn.whop.com/elements/amber/elements.js', WAIT = 8000;
  const D = JSON.parse(document.getElementById('pg-pay-data').textContent), $ = s => document.querySelector(s);
  const UTM = {utm_source: 'utmSource', utm_medium: 'utmMedium', utm_campaign: 'utmCampaign', utm_term: 'utmTerm', utm_content: 'utmContent'};
  const tags = [...new URLSearchParams(location.search)].filter(([k, v]) => UTM[k] && v);     // the ad's own utm tags go on, nothing else does
  const FIELDS = ['AddressFieldInput', 'AddressFieldSelect', 'AddressSearchInput', 'CheckoutPhoneVerificationInput', 'CheckoutPromoInput',
    'CheckoutRequirementInput', 'PaymentFieldInput', 'TaxIdInput', 'TaxIdTypeSelect', 'VerificationInput'];
  const SLIM = matchMedia('(max-width:359px)').matches;               // six pixels less a side there, or the card logos sit on the last digit of the example
  const LOOK = {                                                      // our card, our fields, our button
    theme: {appearance: 'dark', accentColor: 'sky', grayColor: 'slate'},
    variables: {'--radius': '12px'},
    classes: {
      ...Object.fromEntries(FIELDS.map(n => ['whop-' + n, {fontSize: '16px'}])),                                                      // smaller letters in a field and an iPhone zooms in on it
      'whop-CheckoutDetails': {boxShadow: 'inset 0 0 0 1000px #14171c', padding: SLIM ? '12px 14px 0' : '12px 20px 0', gap: '0px'},      // laid over the plan's own colour on Whop (yearly is bright green), which no class can change
      'whop-CheckoutCollection': {backgroundColor: 'transparent', padding: SLIM ? '8px 10px 18px' : '8px 16px 18px'},
      'whop-CheckoutSummary': {gap: '0px'},
      'whop-CheckoutSummaryHead': {alignItems: 'center', minHeight: '44px'},
      'whop-CheckoutSeller': {display: 'none'},                       // named again beside the button, with its terms
      'whop-CheckoutSellerLogo': {display: 'none'},
      'whop-CheckoutItem': {display: 'none'},
      'whop-CheckoutItemHeadline': {display: 'none'},
      'whop-CheckoutDetailsToggle': {fontSize: '13px', color: '#72c6ff', textDecoration: 'none', fontWeight: '600', minHeight: '44px'},
      'whop-CheckoutPrice': {display: 'block', width: '50%', paddingTop: '0px', marginTop: '-44px', minHeight: '44px'},                // Whop's total stays in sight (tax or a code can change it), on the row of its own button
      'whop-CheckoutTotal': {width: '100%', textAlign: 'left', fontSize: '20px', lineHeight: '25px'},
      'whop-CheckoutPriceContext': {display: 'block', textAlign: 'left', fontSize: '12.5px', lineHeight: '17px', color: '#a3adbb'},
      'whop-EmailInput': {fontSize: '16px', backgroundColor: '#1c2026', borderRadius: '12px'},
      // A buyer Whop knows: "Welcome back" with "Not you?", or the code from their email. Whop writes these at 12 pixels; they are what tells
      // somebody whose card is about to pay. (EmailNotYou is in the form's own list of names, read Dec 23, 2026, and not yet in Whop's docs.)
      ...Object.fromEntries(['EmailNotYou', 'EmailSignOut', 'EmailSignIn'].map(n => ['whop-' + n, {color: '#72c6ff', fontSize: '14px', fontWeight: '600', minHeight: '44px'}])),
      'whop-EmailCodeHint': {fontSize: '14px', lineHeight: '20px', color: '#cbd4e0'},
      'whop-EmailSignInError': {fontSize: '13px', lineHeight: '18px'},
      'whop-PaymentMethods': {backgroundColor: 'transparent', borderRadius: '14px'},
      'whop-CardFieldGroup': {backgroundColor: '#1c2026', borderRadius: '12px'},
      'whop-AddressGroup': {backgroundColor: '#1c2026', borderRadius: '12px'},
      'whop-CheckoutPayButton': {backgroundColor: '#5cb1ff', color: '#071019', borderRadius: '14px', fontWeight: '700', boxShadow: 'inset 0 1px 0 rgba(255,255,255,.5), 0 10px 26px rgba(50,140,255,.2)'},
    },
  };
  /* Which ad brought a buyer is known by the Whop Pixel's visitor id. On our own address that id lives in the pixel's cookie; this page is on
     another address, so our plan button sent it along (landing_v3.PIXEL_PAY). It goes where the pixel looks for it and out of the address bar.
     Nobody is followed who asks not to be, and never in the app. (No element of this page may have the id "whop": a browser then answers
     window.whop with it, and Whop's script takes that for its pixel and loads none.) */
  const quiet = Boolean(navigator.globalPrivacyControl || navigator.doNotTrack === '1' || window.doNotTrack === '1'), pixel = D.pixel === true && !quiet;
  const here = new URL(location.href), visitor = here.searchParams.get('wuid');
  if (visitor !== null) {
    here.searchParams.delete('wuid');
    history.replaceState(history.state, '', here);
    if (pixel && /^wuid_[\w-]{1,128}$/.test(visitor)) try {
      document.cookie = '_wuid=' + visitor + '; path=/; max-age=63072000; SameSite=Lax' + (location.protocol === 'https:' ? '; Secure' : '');
      localStorage.setItem('_wuid', visitor);
    } catch { /* storage is blocked: the pixel starts with a new visitor */ }
  }
  const say = text => { $('#say').textContent = text; };
  let plan = D.plans.find(p => p.key === D.plan), run = 0, whop, checkout, script, timer, pause;

  function state(name) {
    document.body.dataset.state = name;
    $('#card').setAttribute('aria-busy', String(name === 'wait'));
  }
  function paint() {                                                  // the picked plan: its stop on the line, its tag, its links
    $('#plans').dataset.plan = plan.key;
    $('#price').textContent = plan.tag;
    $('#due b').textContent = plan.price;
    for (const a of document.querySelectorAll('#plans a')) a.dataset.plan === plan.key ? a.setAttribute('aria-current', 'true') : a.removeAttribute('aria-current');
    const t = new URLSearchParams(tags).toString();
    for (const a of document.querySelectorAll('[data-whop]')) a.href = t ? plan.url + (plan.url.includes('?') ? '&' : '?') + t : plan.url;
  }
  function shut() {
    clearTimeout(timer); clearTimeout(pause);
    try { checkout && checkout.destroy(); } catch { /* a form that broke has nothing left to close */ }
    checkout = null;
    $('#whops-form').replaceChildren();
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
      const bad = () => { script = null; s.remove(); no(new Error('no form')); };      // the next try asks again
      s.onerror = bad;
      s.onload = () => window.WhopElements ? ok() : bad();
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
      whop = whop || window.WhopElements({appearance: LOOK, skipPixel: !pixel});
      checkout = whop.checkout.create({plan: plan.plan, returnUrl: back.href, attribution: from, onComplete: r => now() && done(r)});
      const box = $('#whops-form').appendChild(document.createElement('div'));
      checkout.create('checkout', {
        onReady: () => { if (now() && document.body.dataset.state !== 'done') { clearTimeout(timer); state('form'); say('Payment form ready.'); } },
        onError: () => { if (now() && document.body.dataset.state !== 'done') stuck(false); },
      }).mount(box);
    }).catch(() => now() && stuck(false));
  }
  function end(panel) {                                               // the form is over: one of the three panels the server wrote takes its place
    clearTimeout(timer);
    state('done'); say('');                                           // the heading is read out instead
    $('#buy').hidden = true;
    for (const m of ['#in', '#bank', '#ask']) $(m).hidden = m !== panel;
    scrollTo(0, 0);
    $(panel + ' h1').focus({preventScroll: true});
  }
  function done(r) {                                                  // words only: Whop itself says who has paid when they sign in
    if (!r || r.result !== 'payment') return;
    note('pgPaid');
    end('#in');
  }
  /* "Paid" and "has been in the form" are kept in this tab for an hour, as a time and nothing else. Every address of this page asks for them
     first, with whatever plan and however it was opened: after a payment nobody finds an empty form to pay twice. The entry in the history
     holds the same time, for a browser that lets us store nothing. */
  const KEEP = 36e5;
  function note(name) {
    const at = Date.now();
    history.replaceState({...history.state, [name]: at}, '');
    try { sessionStorage.setItem(name, at); } catch { /* then this entry alone knows */ }
  }
  function noted(name) {
    let at = (history.state || {})[name];
    try { at = sessionStorage.getItem(name) || at; } catch { /* as above */ }
    return Math.abs(Date.now() - at) < KEEP;
  }
  function forget() {                                                 // they say it was not paid, or Whop said so: the form may open again
    const u = new URL(location.href);
    u.hash = '';
    history.replaceState(null, '', u);
    try { sessionStorage.removeItem('pgTried'); } catch { /* as above */ }
  }

  /* Inside our iPhone app a bank's own page cannot open: Whop's script asks for it with location.assign, and the app drops that. So the
     address goes onto a button of ours, because a real tap on a link of ours opens the phone's browser. (iOS 26.2 and later; for every
     version the line under the form offers to start again in the browser.) The event's own userInitiated is no help here: it can be true for both. */
  if (D.place === 'app' && window.navigation) {
    let tapped = 0;
    document.addEventListener('click', e => { const a = e.target.closest('a'); if (a && a.origin !== location.origin) tapped = Date.now(); }, true);
    navigation.addEventListener('navigate', e => {
      const to = new URL(e.destination.url);
      if (Date.now() - tapped < 1000 || to.protocol !== 'https:' || to.origin === location.origin) return;
      e.preventDefault();
      $('#bank .cta').href = to.href;
      end('#bank');
    });
  }

  $('#plans').addEventListener('click', e => {
    const a = e.target.closest('a[data-plan]');
    if (!a || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    if (a.dataset.plan === plan.key) return;
    plan = D.plans.find(p => p.key === a.dataset.plan);
    const u = new URL(location.href);
    u.searchParams.set('plan', plan.key);
    history.replaceState(history.state, '', u);                       // a reload keeps the plan that was picked, and what happened here before
    run++; paint(); shut(); state('wait');
    pause = setTimeout(open, 300);                                    // three quick taps open one form, not three
  });
  $('#again').addEventListener('click', open);
  $('#back').addEventListener('click', e => { if (history.length > 1) { e.preventDefault(); history.back(); } });      // where they came from, at the place they left it
  new IntersectionObserver(([e]) => document.body.toggleAttribute('data-tag', e.intersectionRatio === 1), {threshold: [0, 1]}).observe($('#price'));   // the line at the foot rests while the tag itself is in sight
  const over = () => {                                                // Join is the last 110 pixels of the card; the strip is at the top while the two would meet
    const end = $('#card').getBoundingClientRect().bottom;
    document.body.toggleAttribute('data-join', end - 110 < innerHeight && end > innerHeight - 48);
  };
  addEventListener('scroll', over, {passive: true});
  addEventListener('resize', over);
  new ResizeObserver(over).observe($('#card'));
  /* Every load of this page is a new checkout at Whop, and Whop has no sign for "a payment is running". So once a buyer has been in the form,
     leaving it (a reload, the phone closing the page, a bank's page and Back) brings the question first, never a silent second form. */
  addEventListener('blur', () => setTimeout(() => {
    if (document.body.dataset.state === 'form' && $('#whops-form').contains(document.activeElement)) note('pgTried');
  }));
  $('#ask .alt').addEventListener('click', e => {
    e.preventDefault();
    forget();
    $('#ask').hidden = true; $('#buy').hidden = false;
    open();
  });
  if (location.hash === '#form') forget();                            // "Try again" and "Back to the form" of /pay/done: that question has been answered
  paint();
  noted('pgPaid') ? end('#in') : noted('pgTried') ? end('#ask') : open();
})();
