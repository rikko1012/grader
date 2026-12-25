/* What the iPhone app adds to the tour. It comes after plans.js, before tour.js, and only into the app's page (tour_v2.app_page).
   - the opening screen (step -1): the same line; every pull on its tag brings the next saved prop, which then takes its grade;
   - the way in: one button that leaves for Whop. Nothing here gives anybody a session, and no name or address is kept on the phone;
   - the plan step: /pay if the server says that page is there, with Whop's page in the phone's browser as the suggested way under it (alone without /pay), then Apple if the server and the shell
     both have it. The shell keeps every link to propsgrader.com inside the app, so a link to our own site could not open the browser: Whop's
     can. Whoever comes back from it finds the sign-in on top;
   - the shell's own calls (haptics, Line Lab, Apple). Each goes out only if its handler is there, so the page never waits for one. */
(() => {
  'use strict';
  const page = document.documentElement, $ = id => document.getElementById(id), site = {start: Last.start}, KEY = 'pgDoor';
  const OUT = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7.500 16.500 16.500 7.500M9 7.500h7.500V15"/></svg>';
  const LOGIN = '/auth/login?next=%2F%23%2Fboard', BOARD = '/#/board?welcome=1&sports=&apps=&focus=board';
  const MARK = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 7v6M12 17v.1"/><circle cx="12" cy="12" r="9"/></svg>';
  const NOTE = {                                           // our own words for the codes the server can send back; never text from the address
    expired: ['That sign-in ran out of time.', 'It has to be finished within 15 minutes. Please continue again.'],
    whop: ['Whop could not finish the sign-in.', 'Nothing changed on your account. Please continue again.'],
    no_account: ['Whop did not say which account that was.', 'Please continue again. If it happens twice, use the help link below.'],
    failed: ['The sign-in did not go through.', 'Wait a minute, then continue again. If it happens twice, use the help link below.']};
  let T, S, D, now = null, words = null, timers = [], opening = false, touched = false, rounds = 0, mine = false, from = null, fresh = 0, ready = false;

  // ---- the shell
  const shell = name => { try { const h = window.webkit.messageHandlers[name]; return typeof h.postMessage === 'function' ? h : null; } catch (e) { return null; } };
  const send = (name, message) => { try { shell(name).postMessage(message); return true; } catch (e) { return false; } };
  const tick = (kind, ms) => { if (Array.isArray(ms)) setTimeout(() => send('propGraderResearch', {action: 'haptic', kind: 'medium'}), ms[1]); else send('propGraderResearch', {action: 'haptic', kind: kind || 'light'}); };
  // Apple: only if the server can check a purchase AND the installed app has Apple's payment sheet. Weekly is sold on Whop only.
  // Restoring needs no price and no offer: whoever has subscribed comes back as long as the server can check it.
  const APPLE = ['monthly', 'yearly'], sheet = () => window.top === window && Boolean(shell('pgPurchase')), apple = () => D.purchases === true && sheet(), restores = () => D.restore === true && sheet();
  const HOUR = 36e5, noted = name => { try { return Date.now() - sessionStorage.getItem(name) < HOUR; } catch (e) { return false; } };      // kept by our pay page (web/pay/pay.js)
  // In our own pay form a moment ago, or paid in it: no second offer. Whoever only went out to Whop's page (S.out) keeps Apple's button beside the
  // sign-in: most of them come back without paying, and a signed-in Whop account that did pay is asked about again before Apple's sheet opens
  // (buy). Somebody who is not signed in cannot be asked about: only the order of the buttons, sign-in first, keeps them from paying twice.
  const paying = () => noted('pgTried') || noted('pgPaid');
  let priced = false;                                       // the App Store has said its own prices
  // Apple sells Prop Grader alone, for less; a plan on Whop holds the 1Time Esports plays too (owner, Dec 25). So the line shows Apple's price
  // only while Apple's button is under it, and Whop's own button always names Whop's price.
  const selling = () => apple() && priced && !paying();
  function tags() {
    const on = selling(); let moved = false;
    D.plans.forEach(p => { if (!p.apple) return; const [text, price] = on ? p.apple : [p.whop, p.asks]; moved = moved || p.price !== price; p.text = text; p.price = price; });
    return moved;
  }
  // One slow or failed answer must not leave the screen without Apple's button: asked again on the plan step, on coming back and a few times
  // in between. Never sooner than six seconds, because the app drops the question under way when a new one comes.
  let quoted = -1e9;
  function quote() {
    const at = performance.now();
    if (priced || !apple() || at - quoted < 6000) return;
    quoted = at; send('pgPurchase', {action: 'prices'});
  }
  function prices(said) {                                   // the shell's answer to {action: 'prices'}: {monthly: '$…', yearly: '$…'}, as the App Store writes them
    if (!said || typeof said !== 'object' || !apple()) return;
    const good = v => typeof v === 'string' && /[0-9]/.test(v) && v.length <= 16;
    if (!APPLE.every(k => good(said[k]) || !D.plans.some(p => p.key === k))) return;
    D.plans.forEach(p => { if (APPLE.includes(p.key)) { p.whop = p.whop || p.text; p.asks = p.asks || p.price; p.apple = [p.whop.replace(p.asks, () => said[p.key]), said[p.key]]; } });
    priced = true; tags();
    if (S.step === T.LAST) redraw();
  }
  function redraw() {                                       // new prices under somebody who is choosing with a keyboard: they stay on the plan they were on
    const at = document.activeElement, id = T.rails.contains(at) && at.dataset.id;
    Last.show();
    if (id) T.rails.querySelector('[data-id="' + id + '"]').focus({preventScroll: true});
  }
  // Signed in with a Whop account that has no plan: the app takes a purchase only without that sign-in. It is given up after Whop's own "no" of
  // this moment and never on a guess: they may have paid there a second ago. So the answer is fetched ahead, while the plans are on the
  // screen, and again after every way out of it. The app forgets a tap after two seconds, so nothing is sent later than that.
  const GOOD = 30000, LIMIT = 1600, none = () => page.dataset.account === 'none', offering = () => none() && S.step === T.LAST && selling();
  let sure = 0, turn = 0, asking = null, leaving = null, busy = false;
  function check() {
    if (asking && asking.turn === turn) return asking;
    const at = performance.now(), mine = turn, now = fetch('/auth/apple/check', {cache: 'no-store'}).then(r => r.ok ? r.json() : null).catch(() => null).then(a => {
      if (asking === now) asking = null;
      if (a && (a.member || a.past_due)) location.reload();      // paid there meanwhile, or Whop is still trying their card: never a second plan
      else if (a && a.clear && mine === turn) sure = at;
      return a;
    });
    now.turn = mine;
    return asking = now;
  }
  function returned() { turn++; sure = 0; if (!document.hidden && offering()) check(); }
  function signOut() {
    return leaving || (leaving = fetch('/auth/logout', {redirect: 'manual', cache: 'no-store'}).then(r => r.type === 'opaqueredirect').catch(() => false).then(gone => {
      leaving = null;
      if (gone) delete page.dataset.account;
      return gone;
    }));
  }
  let line0 = '', back = 0;
  function tell(words) {                                    // one line, where a line stands already. That line (a way to pay or to sign in) comes back
    if (S.in) { $('note').innerHTML = MARK + '<div><b>' + words + '</b></div>'; return; }
    const line = T.dock.querySelector(':scope > .have');
    if (!line) return;
    if (line.getAttribute('role') !== 'alert') line0 = line.outerHTML;
    line.outerHTML = '<p class="have" role="alert">' + words + '</p>';
    clearTimeout(back);
    back = setTimeout(() => { const said = T.dock.querySelector(':scope > .have[role="alert"]'); if (said) said.outerHTML = line0; }, 6000);
  }
  async function buy(action, b) {                           // the app's own sheet does the rest: price, period, terms, Apple's confirmation, then the board
    if (busy) return;
    if (none()) {
      const t0 = performance.now(), words = b.innerHTML, within = (ms, ask) => Promise.race([ask, new Promise(r => setTimeout(r, Math.max(0, t0 + ms - performance.now())))]);
      let said = '';
      busy = b.disabled = true; b.textContent = 'One moment';
      if (!sure || t0 - sure > GOOD) { sure = 0; const a = await within(1000, check()); if (a && (a.member || a.past_due)) return; }
      if (!sure) said = 'Could not check your membership. Tap again.';
      else if (!await within(LIMIT, signOut())) said = 'That took too long. Tap again.';
      busy = b.disabled = false; b.innerHTML = words;
      if (said) { tell(said); return; }
    }
    if (S.in) $('note').innerHTML = '';
    if (!send('pgPurchase', {action, plan: Last.plan().key, next: BOARD})) { delete page.dataset.restore; if (S.step === T.LAST) dock(); }
  }

  // ---- the opening screen
  const later = (ms, f) => timers.push(setTimeout(f, ms));
  const calmDown = () => { timers.forEach(clearTimeout); timers = []; };
  function door() {
    const {h1, sub, dock, rails, stage, clean} = T;
    calmDown(); stage('door'); clean(); rails.innerHTML = '';
    if (h1.innerHTML !== words[0]) { h1.innerHTML = words[0]; sub.innerHTML = words[1]; dock.innerHTML = words[2]; }
    take(S.door % D.door.length, opening && !S.in);
    opening = false;
  }
  function take(i, play) {                                 // one saved prop: its ten games leave the line, then the grade lands on the side it takes
    const {F, root, field, who, legend, one, letter, Side} = T, p = D.door[i], l = p.lines.find(x => x.app === p.app), won = field.querySelector('.vd');
    play = play && !T.calm; calmDown(); S.door = i; now = {p, l, out: play ? 0 : 10};
    F.p = p; F.app = p.app; F.line = l.line;
    T.person(p, p.app); T.sides(p, l.line);
    who.querySelector('.who-t small').textContent = p.team + ' vs ' + p.opp + ' · ' + (T.SPORT[p.sport] || p.sport);
    T.setKnob(p.app, one(l.line));
    if (!play) field.dataset.take = '';
    legend.innerHTML = '<span>Projection <b>' + one(p.proj) + '</b> · ' + Side(l.side) + ' in <b>' + p.hist.l10[l.side] + ' of the last 10</b></span>';
    won.firstChild.classList.remove('on');
    const box = won.firstChild, fill = () => {
      won.dataset.side = l.side;
      box.innerHTML = letter(l.g) + '<div><b><span>' + one(l.p) + '</span>%<em>chance</em></b><small><i class="' + (l.side === 'over' ? 'o' : '') + '">' + Side(l.side) + ' ' + one(l.line) + '</i> ' + T.esc(p.stat.toLowerCase()) + (p.per === 'Full game' ? '' : ', ' + T.esc(p.per).toLowerCase()) + '</small></div>';
    };
    const land = quiet => {
      fill(); field.dataset.take = l.side; root.dataset.lit = l.g === 'Lean' ? 'lean' : l.side; field.classList.add('has-legend'); box.offsetWidth; box.classList.add('on');
      if (quiet) return;
      T.settle(won.querySelector('b span'), won.querySelector('.g')); T.pluck(l.side === 'over' ? -900 : 900, F.kx.x);
      if (touched) { tick('light', [0, 200]); T.speak(p.name + ', ' + p.stat + ' ' + one(l.line) + '. ' + Side(l.side) + ', ' + one(l.p) + '%, ' + (l.g === 'Lean' ? 'Lean' : 'grade ' + l.g)); }
      if (!touched && ++rounds < D.door.length) later(3600, () => { if (S.step < 0 && !S.in && !document.hidden) take((i + 1) % D.door.length, true); });
    };
    T.mode('door');
    if (!play) { land(true); return; }
    root.dataset.lit = field.dataset.take = ''; field.classList.remove('has-legend');
    const at = opening ? 560 : 330;
    for (let k = 1; k <= 10; k++) later(at + k * 42, () => { now.out = k; T.place(); T.pluck(k <= over(now) ? -150 : 150, T.beads[k - 1].x.to); });
    later(at + 650, () => land(false));
  }
  const over = n => n.l.side === 'over' ? n.p.hist.l10.over : 10 - n.p.hist.l10.under;
  function next() {
    touched = true; tick('light'); T.pluck(1500, T.F.W / 2);
    take((S.door + 1) % D.door.length, true); T.store();
  }
  function rest(pad, kw) {                                 // where the line, its tag and the ten games belong on the opening screen
    const {F, to, beads, field} = T, {W, H} = F, tight = H < 260, y = Math.round(H * (tight ? .45 : .475)), off = tight ? 26 : 40, n = over(now);
    const pitch = Math.min(tight ? 21 : 27, (W - 2 * pad - 24) / 9), gap = kw + 21, step = Math.min(27, (W / 2 - gap - 18) / 4);
    if (Math.abs(F.b.x) < 1) F.bx = W / 2;
    to(F.y, y); to(F.kx, W / 2); to(F.pr, 0);
    beads.forEach((b, i) => {
      const up = i < n, m = up ? n : 10 - n, j = up ? i : i - n, k = i < 5 ? i - 5 : i - 4, out = i < now.out;
      b.on = 1; b.out = 0; b.of = ''; b.el.textContent = ''; b.el.className = 'bead' + (out ? up ? ' over' : ' under' : '');
      to(b.x, out ? W / 2 + (j - (m - 1) / 2) * pitch : W / 2 + Math.sign(k) * (gap + (Math.abs(k) - 1) * step));
      to(b.r, out ? up ? -off : off : 0); to(b.s, out ? tight ? 54 : 66 : 38);
    });
    field.style.setProperty('--ly', y + 'px'); field.style.setProperty('--far', off + (tight ? 13 : 24) + 'px');
  }

  // ---- the way in
  const today = () => new Date().toISOString().slice(0, 10);
  const known = () => 'known' in page.dataset;
  function slide(quick) {                                  // the sign-in screen comes in over the page it was asked for on, and leaves the same way
    const box = $('in'), on = S.in;
    if (quick) page.dataset.quick = '';
    if (on) box.style.setProperty('--line', Math.round(T.F.T + T.F.y.to) + 'px');       // both screens have their line at one height, so it runs on from one to the other
    page.dataset.open = on ? 'in' : ''; box.inert = !on; T.root.querySelector('.frame').inert = on; box.dataset.from = S.step < 0 ? 'door' : 'tour';
    if (quick) { box.offsetWidth; requestAnimationFrame(() => requestAnimationFrame(() => { delete page.dataset.quick; })); }
    if (on) { calmDown(); touched = true; twang(); }
    else $('note').innerHTML = '';
  }
  function twang() {                                       // our own mark sits on the line like a tag: it is put down once, and the line gives
    const path = $('in').querySelector('.wire path'), icon = $('in').querySelector('.wire img');
    let x = T.calm ? 0 : 46, v = 0, t0 = performance.now();
    (function f(t) {
      for (let dt = Math.min(.04, Math.max(0, (t - t0) / 1000)); dt > 0; dt -= .004) { v += (-520 * x - 13 * v) * .004; x += v * .004; }
      t0 = t;
      if (Math.abs(x) < .15 && Math.abs(v) < 2) x = 0;
      const W = innerWidth, m = W / 2, b = Math.round(x * 100) / 100, q = W / 6;
      path.setAttribute('d', 'M0 0C' + q + ' 0 ' + (m - q) + ' ' + b + ' ' + m + ' ' + b + 'S' + (W - q) + ' 0 ' + W + ' 0'); icon.style.transform = 'translate3d(0,' + b + 'px,0)';
      if (x && S.in) requestAnimationFrame(f);
    })(t0);
  }
  function openIn() {
    if (S.in) return;
    from = document.activeElement; T.store(); S.in = true;
    history.pushState({pgTour: JSON.parse(JSON.stringify(S)), inside: true}, '');
    slide(); $('in-title').focus({preventScroll: true});
  }
  function leave() {
    if (history.state && history.state.inside) { mine = true; history.back(); return; }
    S.in = false; T.store(); slide();
  }
  function away(step, back) {                               // from the sign-in screen into the tour. back: the back button returns to that screen
    T.store(); S.in = false; S.step = step;
    if (back) history.pushState({pgTour: JSON.parse(JSON.stringify(S)), inside: true}, ''); else T.store();
    T.show(); T.h1.focus({preventScroll: true});
  }
  function remember() {                                    // a yes and a day, so the app opens here next time. Taken back if this very page is touched again
    if (!known()) fresh = performance.now();               // (Whop's window was closed): after a real sign-in this page is gone
    try { localStorage.setItem(KEY, JSON.stringify({in: 1, on: today()})); } catch (e) { /* storage is blocked: the opening screen it is */ }
  }
  // The site is away for up to a minute while a new version starts, and the app's own sign-in gives up at its first unanswered call. So the
  // button asks first, waits as long as it takes, and only then hands over.
  let entering = 0;
  async function signIn(a) {
    if (entering) return;
    const run = entering = Date.now(), words = a.innerHTML, end = run + 90000;
    const free = () => { if (entering === run) { entering = 0; a.innerHTML = words; a.removeAttribute('aria-busy'); } };
    const up = async () => { const stop = new AbortController(), t = setTimeout(() => stop.abort(), 6000); try { return (await fetch('/auth/me', {cache: 'no-store', signal: stop.signal})).ok; } catch (e) { return false; } finally { clearTimeout(t); } };
    a.setAttribute('aria-busy', 'true');
    const slow = setTimeout(() => { if (entering === run) a.textContent = 'Opening sign in'; }, 350);
    let ok = await up();
    while (!ok && Date.now() < end) { await new Promise(r => setTimeout(r, 2000)); ok = await up(); }
    clearTimeout(slow);
    if (!ok) { free(); tell('Prop Grader is not answering. Check your connection, then tap again.'); return; }
    setTimeout(free, 2500);                                // the shell opens its own sheet over this page, which is still here when that closes
    remember();
    location.assign(a.getAttribute('href'));
  }
  function forget() { if (fresh && performance.now() - fresh > 1200) { fresh = 0; try { localStorage.removeItem(KEY); } catch (e) { /* nothing was kept */ } } }

  // ---- the plan step
  function dock() {
    quote(); if (tags()) return redraw();                         // Apple's offer came or went: the prices on the line go with it, and show() ends here again
    const {esc} = T, p = Last.plan(), here = '/pay?plan=' + encodeURIComponent(p.key) + '&amp;from=app', been = S.out === p.key, sells = selling();
    const whop = look => '<a class="' + look + '" data-out href="' + esc(Last.checkout(p)) + '">Pay on Whop in your browser' + OUT + '</a>';
    const restore = '<button type="button" data-act="restore">Restore purchases</button>', has = '<a class="have" data-login href="' + LOGIN + '">Already paid? <b>Sign in</b></a>',
      links = '<nav class="links" aria-label="Legal"><a href="/privacy">Privacy</a><a href="/terms">Terms</a><a href="/contact">Support</a></nav>';
    if (due()) {                                           // Apple is still trying their card: no plan to buy twice, so none to choose and no price of Whop's
      T.rails.innerHTML = ''; T.F.stops = 1; T.F.stop = 0; T.setKnob('', 'Prop Grader'); T.place();
      T.dock.innerHTML = '<div class="acts"><button type="button" class="cta" data-act="manage">Open my Apple subscription</button></div>' + has +
        '<p class="fine">Apple could not take your last payment. Check your payment method in Settings, your name, Subscriptions. Your board opens here by itself once the payment is through.</p>' + links;
      return;
    }
    if (sells && APPLE.includes(p.key)) {
      if (offering() && !sure && !asking) check();
      const buys = look => '<button type="button" class="' + look + '" data-act="apple">Subscribe with Apple</button>';
      T.dock.innerHTML = (been ? '<div class="acts"><a class="cta" data-login href="' + LOGIN + '">I paid, sign me in</a>' + buys('alt') + '</div>' +       // back from Whop: the sign-in on top, Apple's button under it
        '<a class="have" data-out href="' + esc(Last.checkout(p)) + '">Or <b>pay on Whop</b> for ' + esc(p.whop) + OUT + '</a>' : '<div class="acts">' + buys('cta') +
        '<a class="alt plus" data-out href="' + esc(Last.checkout(p)) + '"><span><b>Pay on Whop, get the 1Time Esports plays too</b><small>' + esc(p.whop) + ', outside the app</small></span>' + OUT + '</a></div>' + has) +
        '<p class="fine">' + esc(p.text) + ' through Apple for Prop Grader. Renews every ' + (p.key === 'yearly' ? 'year' : 'month') +
        ' until you cancel, at least 24 hours before it ends, in Settings, your name, Subscriptions.</p>' + links.replace('</nav>', restore + '</nav>');
      return;
    }
    T.dock.innerHTML = '<div class="acts">' + (been ? '<a class="cta" data-login href="' + LOGIN + '">I paid, sign me in</a>' + whop('alt') : D.pay ? '<a class="cta" href="' + here + '">Pay here in the app</a>' +
      '<a class="have" data-out href="' + esc(Last.checkout(p)) + '">Suggested: <b>pay on Whop in your browser</b>' + OUT + '</a>' : whop('cta')) +
      '</div>' + (!been ? has + (restores() ? '<button type="button" class="have" data-act="restore">Subscribed through Apple? <b>Restore purchases</b></button>' : '') : D.pay ? '<a class="have" href="' + here + '">Not yet? <b>Pay here in the app</b></a>' : '') +
      '<p class="fine">' + esc(p.whop || p.text) + '. ' + esc(p.terms) + '</p>' + links;
  }

  const whole = Last.gives, MOVES = 'Line moves', due = () => page.dataset.account === 'apple-due';       // no "alerts" beside Apple's plan: its members get no notifications
  Object.assign(Last, {
    gives: () => due() ? ['Your plan through Apple is Prop Grader.', '', false, MOVES] : selling() ? ['Pay outside the app and you get the 1Time Esports plays too.', '1Time plays, on Whop', false, MOVES] : [...whole().slice(0, 2), !apple()],      // the rating is the Whop store's, not Apple's plan's
    door, dock, tick, modes: {door: rest}, pulls: {door: next},
    start(t) {
      T = t; ({S, D} = t); site.start(t);
      words = [T.h1.innerHTML, T.sub.innerHTML, T.dock.innerHTML];
      if (restores()) page.dataset.restore = '';
      quote(); [10, 25, 60].forEach(s => setTimeout(quote, s * 1000));     // the offer waits for the answer: no price from the App Store, no offer
      const code = (/^\?signin_error=([a-z_]+)$/.exec(location.search) || [])[1], say = Object.prototype.hasOwnProperty.call(NOTE, code) ? NOTE[code] : null;
      if (!T.saved) S.in = 'account' in page.dataset || known() || Boolean(code);
      if (S.in && say && !('account' in page.dataset)) $('note').innerHTML = MARK + '<div><b>' + say[0] + '</b><p>' + say[1] + '</p></div>';
      T.field.insertAdjacentHTML('beforeend', '<div class="vd" aria-hidden="true"><div></div></div><p class="pull">Replay. Pull the tag for the next one.</p><button type="button" class="again" data-act="again" aria-label="Show the next saved prop"></button>');
      T.F.rider = T.field.querySelector('.vd');
      opening = !T.saved && !T.calm && !S.in;
      T.root.addEventListener('click', e => {
        const a = e.target.closest('a[data-login], a[data-out]');
        if (!a) return;
        tick('light');
        if ('out' in a.dataset) { S.out = Last.plan().key; T.store(); } else { e.preventDefault(); openIn(); }       // kept with the page: the phone may close it while the browser is in front
      });
      const back = () => { returned(); if (!document.hidden) quote(); if (!document.hidden && (S.out || apple()) && S.step === T.LAST) dock(); };
      document.addEventListener('visibilitychange', back);
      addEventListener('pageshow', e => { if (e.persisted) back(); });       // from our pay page, which this same view shows
      $('whop').addEventListener('click', e => { e.preventDefault(); tick('light'); signIn($('whop')); });
      addEventListener('pointerdown', forget, true);
      addEventListener('keydown', e => { if (e.key === 'Escape' && S.in) leave(); });
      if ('account' in page.dataset) {                     // they may be paying right now: the board opens as soon as Whop says so (today's gate does the same)
        const ask = () => { if (document.hidden || !('account' in page.dataset)) return; if (offering()) check(); else fetch('/auth/me', {cache: 'no-store'}).then(r => r.json()).then(s => { if (s.member) location.reload(); }).catch(() => {}); };
        setInterval(ask, 20000); document.addEventListener('visibilitychange', ask);
      }
    },
    shown(quiet) {
      if (!ready || S.in !== (page.dataset.open === 'in')) slide(Boolean(quiet));
      ready = true;
      if (S.step >= 0) calmDown();
    },
    back(was) {                                            // only the sign-in screen came or went: the page under it stays as it is
      if (was.in === S.in || was.step !== S.step) return false;
      slide(!mine); mine = false;
      if (!S.in && from && from.isConnected) from.focus({preventScroll: true});
      return true;
    },
    beside: () => T.HERO.days && window.top === window && shell('propGraderResearch') ? '<button type="button" class="alt" data-act="lab">Line Lab</button>' : ''});
  Object.assign(Last.acts, {
    start() { tick('light'); if (S.in) away(0); else T.go(0); },
    offers() { tick('light'); away(T.LAST, true); },
    again: next, leave,
    lab(_, b, e) {                                         // the app's own native Line Lab, with this very line and its ten games in it
      const {HERO, F, one, appName} = T;
      if (!e.isTrusted) return;
      tick('light');
      if (!send('propGraderResearch', {action: 'lab', study: {title: HERO.name + ' · ' + HERO.stat, subtitle: appName(F.app) + ' ' + one(F.line) + ' · ' + HERO.team + ' vs ' + HERO.opp, target: F.line,
        samples: HERO.vals.map((value, i) => ({label: HERO.days[i], value})), historyNote: 'Line replay'}})) b.remove();
    },
    apple(_, b, e) { if (e.isTrusted) buy('subscribe', b); },
    restore(_, b, e) { if (e.isTrusted) buy('restore', b); },
    manage(_, b, e) { if (e.isTrusted && !send('pgPurchase', {action: 'manage'})) b.remove(); }});
  window.pgPrices = prices;
})();
