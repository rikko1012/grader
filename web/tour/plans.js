/* The tour's last step on the site: the plan is picked on the same line the calls were made on, and one button goes to the Whop checkout. */
const Last = (() => {
  'use strict';
  const UNIT = {weekly: ['a week', '/wk'], monthly: ['a month', '/mo'], yearly: ['a year', '/yr']};
  let T;
  const plan = () => T.D.plans.find(p => p.key === T.S.plan) || T.D.plans[0];
  const per = (p, i) => (UNIT[p.key] || ['', ''])[i];
  function checkout(p) {                                  // the ad's own utm tags go on to the checkout, nothing else does
    const tags = new URLSearchParams([...new URLSearchParams(location.search)].filter(([k]) => /^utm_(source|medium|campaign|term|content)$/.test(k))).toString();
    return tags ? p.url + (p.url.includes('?') ? '&' : '?') + tags : p.url;
  }
  function dock() {
    const p = plan();
    T.foot({cta: 'Join for ' + p.price + ' ' + per(p, 0), href: checkout(p),
      fine: '<p class="fine">Checkout on Whop (1Time Esports). Cancel any time.<br><a href="/privacy">Privacy</a> <a href="/terms">Terms</a> <a href="/contact">Support</a></p>'});
  }
  return {
    enter: 'Get the live board',
    start(t) { T = t; if (!T.D.plans.some(p => p.key === T.S.plan)) T.S.plan = (T.D.plans.find(p => p.key === 'weekly') || T.D.plans[0]).key; },
    show() {
      const {D, S, F, esc, icon, logo} = T, q = D.quotes[0], [score, reviews] = D.store;
      T.talk('Now do it live.', 'Pick your plan.', 'One membership. Every sport and app below.');
      F.stops = D.plans.length; F.stop = D.plans.findIndex(p => p.key === S.plan);
      T.rails.innerHTML = '<div role="radiogroup" aria-label="Membership plans">' + D.plans.map((p, i) => '<button type="button" class="stop" role="radio" data-act="plan" data-id="' + esc(p.key) + '" aria-checked="' + (p.key === S.plan) + '" style="left:' + (i * 100 / D.plans.length).toFixed(2) + '%"><b>' + esc(p.label) + '</b><span>' + esc(p.price) + '</span><small>' + esc(p.weekly ? p.weekly + ' a week' : 'billed weekly') + '</small></button>').join('') + '</div>';
      T.setKnob('', plan().price + per(plan(), 1));
      T.mode('plan');
      T.more.innerHTML = '<ul class="gets">' + [D.sports.length + ' sports', D.apps.length + ' apps and books', 'Auto-Build, ' + D.modes.length + ' ways', 'Line-move alerts', 'Genie on any line', '1Time Esports plays'].map((t, i) => '<li class="in" style="--i:' + (2 + i) + '">' + icon('ok') + '<span>' + esc(t) + '</span></li>').join('') + '</ul>' +
        '<div class="where"><p class="names in" style="--i:8">' + D.sports.map(s => esc(T.SPORT[s] || s)).join('\u00a0· ') + '</p>' +
        '<div class="logos in" style="--i:8" aria-hidden="true">' + D.apps.map(a => logo(a[0])).join('') + '</div></div>' +
        (q && score ? '<figure class="voice in" style="--i:9"><blockquote>“' + esc(q.text) + '”</blockquote><figcaption>' + esc(q.by) + '</figcaption><p>' + icon('star') + '<b>' + esc(score) + '</b> from ' + esc(reviews) + ' reviews</p></figure>' : '');
      dock();
    },
    acts: {
      plan(id) {
        const {S, D, F} = T, i = D.plans.findIndex(p => p.key === id), way = i - F.stop;
        S.plan = id; F.stop = i;
        T.rails.querySelectorAll('.stop').forEach(b => b.setAttribute('aria-checked', String(b.dataset.id === id)));
        T.setKnob('', plan().price + per(plan(), 1)); T.place(); T.pluck(way ? 1500 : 700, F.W * (i + .5) / F.stops); dock(); T.store();
      }},
  };
})();
