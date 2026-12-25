/* The tour's last step: the plan is picked on the same line the calls were made on. On the site one button goes to our pay page (or to Whop);
   in the app app.js puts its own buttons under it. */
const Last = (() => {
  'use strict';
  let T;
  const plan = () => T.D.plans.find(p => p.key === T.S.plan) || T.D.plans[0];
  const per = p => p.text.replace(p.price, '').trim();     // "a month", in the registry's own words
  const dollars = p => { const m = /\$([\d,]+(?:\.\d{1,2})?)/.exec(String(p && p.price || '')); return m ? parseFloat(m[1].replace(/,/g, '')) : NaN; };
  function yearlySave(plans) {
    const mo = plans.find(p => p.key === 'monthly'), yr = plans.find(p => p.key === 'yearly');
    const m = dollars(mo), y = dollars(yr), d = Math.round(12 * m - y);
    return Number.isFinite(d) && d > 0 ? 'Save $' + d : '';
  }
  function checkout(p, to = p.url) {                       // Whop's own page, or `to`. The ad's own utm tags go on to it, nothing else does
    const tags = new URLSearchParams([...new URLSearchParams(location.search)].filter(([k]) => /^utm_(source|medium|campaign|term|content)$/.test(k))).toString();
    return tags ? to + (to.includes('?') ? '&' : '?') + tags : to;
  }
  const tag = () => T.setKnob('', plan().text);
  return {
    enter: 'Get the live board',
    plan, checkout,
    gives: () => ['Prop Grader plus the 1Time Esports plays.', '1Time Esports plays', true],       // what a plan on Whop holds; app.js has its own words beside Apple's offer
    start(t) {
      T = t;
      const {S, D} = T, has = k => D.plans.some(p => p.key === k), want = new URLSearchParams(location.search).get('plan');
      if (!T.saved && has(want)) S.plan = want;            // /tour?plan=yearly#plan opens here, on that plan
      if (!T.saved && location.hash === '#plan') S.step = T.LAST;
      if (!has(S.plan)) S.plan = (D.plans.find(p => p.key === (D.pick || 'weekly')) || D.plans[0]).key;
    },
    show() {
      const {D, S, F, esc, icon, logo} = T, q = D.quote, [score, reviews, read] = D.store, n = D.plans.length, [sub, plays, rated, moves = 'Line-move alerts'] = Last.gives();
      const save = yearlySave(D.plans);
      T.talk('That was a replay.', 'Get today’s board.', sub);
      F.stops = n; F.stop = D.plans.findIndex(p => p.key === S.plan);
      T.rails.innerHTML = '<div role="radiogroup" aria-label="Membership plans">' + D.plans.map((p, i) => '<button type="button" class="stop" role="radio" data-act="plan" data-id="' + esc(p.key) + '" aria-checked="' + (p.key === S.plan) + '" aria-label="' + esc(p.label + ', ' + p.text + (p.key === 'yearly' && save ? ', ' + save : '')) + '" style="left:' + (i * 100 / n).toFixed(2) + '%"><b>' + esc(p.label) + (p.key === 'yearly' && save ? '<em class="save">' + esc(save) + '</em>' : '') + '</b><span>' + esc(p.price) + '</span><small>' + esc(per(p)) + '</small></button>').join('') + '</div>';
      tag();
      T.mode('plan');
      T.more.innerHTML = '<ul class="gets">' + [D.sports.length + ' sports', D.apps.length + ' apps and books', 'Auto-build, ' + D.modes.length + ' ways', moves, 'Ask Genie why', plays].filter(Boolean).map((t, i) => '<li class="in" style="--i:' + (2 + i) + '">' + icon('ok') + '<span>' + esc(t) + '</span></li>').join('') + '</ul>' +
        '<div class="where"><p class="names in" style="--i:8">' + D.sports.map(s => esc(T.SPORT[s] || s)).join('\u00a0· ') + '</p>' +
        '<div class="logos in" style="--i:8" aria-hidden="true">' + D.apps.map(a => logo(a[0])).join('') + '</div></div>' +
        (score && rated ? '<figure class="voice in" style="--i:9">' + (q ? '<blockquote>“' + esc(q.text) + '”</blockquote><figcaption>' + esc(q.by) + '</figcaption>' : '') +
          '<p>' + icon('star') + '<span><b>' + esc(score) + '</b> · ' + esc(reviews) + ' reviews on Whop</span><small>1Time Esports store, read ' + esc(read) + '</small></p></figure>' : '');
      Last.dock();
    },
    dock() {
      const p = plan();
      T.foot({cta: 'Join for ' + p.text, href: checkout(p, p.pay || p.url),
        fine: '<p class="fine">' + T.esc(p.terms) + ' Checkout on Whop (1Time Esports).<br><a href="/privacy">Privacy</a> <a href="/terms">Terms</a> <a href="/contact">Support</a></p>'});
    },
    acts: {
      plan(id) {
        const {S, D, F} = T, i = D.plans.findIndex(p => p.key === id), way = i - F.stop;
        S.plan = id; F.stop = i; T.buzz(8);
        T.rails.querySelectorAll('.stop').forEach(b => b.setAttribute('aria-checked', String(b.dataset.id === id)));
        tag(); T.place(); T.pluck(way ? 1500 : 700, F.W * (i + .5) / F.stops); Last.dock(); T.store();
      }},
  };
})();
