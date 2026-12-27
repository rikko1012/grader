/* What the iPhone app adds to the tour. It comes after plans.js, before tour.js, and only into the app's page (tour_v2.app_page).
   - the opening screen (step -1): the same line; every pull on its tag brings the next saved prop, which then takes its grade;
   - the way in: one button that leaves for Whop. Nothing here gives anybody a session, and no name or address is kept on the phone;
   - the plan step: Apple's plan first if the server and the shell both have it, at the App Store's own price, with Whop's page in the phone's browser under it. Without
     Apple: /pay if the server says that page is there, and Whop's page as the suggested way under it.
   - paying with Apple: an app that sets window.pgDirect opens Apple's payment sheet itself and tells window.pgPurchase how that goes. The button says it,
     and a paid plan gets the screen that opens the board. Any other app opens its own purchase sheet over this page, which stays as it is. The shell
     keeps every link to propsgrader.com inside the app, so a link to our own site could not open the browser: Whop's can. Whoever comes back from it finds the sign-in on top;
   - the shell's own calls (haptics, Line Lab, Apple). Each goes out only if its handler is there, so the page never waits for one. */
(() => {
  'use strict';
  const page = document.documentElement, $ = id => document.getElementById(id), site = {start: Last.start}, KEY = 'pgDoor';
  const OUT = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7.500 16.500 16.500 7.500M9 7.500h7.500V15"/></svg>';
  const LOGIN = '/auth/login?next=%2F%23%2Fboard', BOARD = '/#/board?welcome=1&sports=&apps=&focus=board';
  const RESTORE_AFTER_SIGN_OUT = 'Sign out to restore Apple purchases';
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
  const HOUR = 36e5, noted = name => { try { return Math.abs(Date.now() - sessionStorage.getItem(name)) < HOUR; } catch (e) { return false; } };      // kept by our pay page (web/pay/pay.js)
  // In our own pay form a moment ago, or paid in it: no second offer. Whoever only went out to Whop's page (S.out) keeps Apple's button beside the
  // sign-in: most of them come back without paying, and a signed-in Whop account that did pay is asked about again before Apple's sheet opens
  // (buy). Somebody who is not signed in cannot be asked about: only the order of the buttons, sign-in first, keeps them from paying twice.
  // A completed Whop form only suppresses another checkout. Sign-in is
  // still required to verify access. Simply visiting the form is different.
  const recentWhop = () => noted('pgPaid');
  const paying = () => noted('pgTried') || recentWhop();
  let priced = false;                                       // the App Store has said its own prices
  // Apple sells Prop Grader alone, for less; a plan on Whop holds the 1Time Esports plays too (owner, Dec 25). So the line shows Apple's price
  // only while Apple's button is under it, and Whop's own button always names Whop's price.
  // While the App Store's answer is on its way (WAIT from the first look at the plans) Apple's plans stand there without a price: Whop's price is
  // never seen as Apple's. After that it is the step without Apple, with a way to Apple's own sheet that names no price, until the answer comes.
  // D.listed (tour_v2.py APPLE_PRICES): what Apple charges is known here, so Apple's plans stand first with their prices and a button that works from the
  // first moment, however long the App Store takes, and nothing swaps under the finger (owner, Dec 26). The rest of this is for a page without it.
  const WAIT = 5000; let late = false, waits = 0, shown = '', listed = false;
  const offer = () => !apple() || paying() || paid() || due() ? '' : priced || listed ? 'price' : late && !held() ? '' : 'wait';
  function tags() {
    const on = offer(), moved = on !== shown;
    shown = on;
    D.plans.forEach(p => {
      const own = APPLE.includes(p.key);
      [p.text, p.price] = on && own ? on === 'price' ? p.apple : [p.label, ''] : [p.whop, p.asks];
      p.note = on === 'price' && p.key === 'yearly' ? spread(p.price) : on && !own ? 'on Whop' : '';
    });
    return moved;
  }
  // The App Store's price of a year over its twelve months, written as the App Store writes it: rounded up to the cent, and only if that writing
  // leaves no doubt. The year's own price stays the big one. Never for a price of Whop's (plans.py per_month_text).
  function spread(price) {
    const m = /^(\D*)(\d{1,3}(?:[.,\s\u2019']?\d{3})*)([.,])(\d\d)(\D*)$/.exec(price);
    if (!m) return '';
    const cents = Math.ceil((Number(m[2].replace(/\D/g, '')) * 100 + Number(m[4])) / 12), mark = (/\D/.exec(m[2]) || [''])[0];      // its thousands mark stays as well
    return m[1] + String(Math.floor(cents / 100)).replace(/\B(?=(\d{3})+$)/g, mark) + m[3] + String(cents % 100).padStart(2, '0') + m[5] + ' a month';
  }
  // One slow or failed answer must not leave the screen without Apple's button: asked again on the plan step, on coming back and a few times
  // in between. Never sooner than six seconds, because the app drops the question under way when a new one comes.
  // StoreKit's product cache lasts 30 minutes. Leave time for its checks and count suspended time too.
  const PRICE_LIFE = 29 * 60000;
  const elapsed = (at, wall) => Math.max(performance.now() - at, Date.now() - wall);
  let quoted = -1e9, requested = 0, priceAt = 0, priceWall = 0;
  const old = () => priced && (Date.now() < priceWall || elapsed(priceAt, priceWall) >= PRICE_LIFE), stale = () => !listed && old();
  function quote(now) {
    if (!apple() || document.hidden || ordering() || paid() || priced && !old() ||
        now !== true && Date.now() >= requested && elapsed(quoted, requested) < 6000) return;
    quoted = performance.now(); requested = Date.now();
    if (priced) {
      // Keep the selection steady but disable the stale offer. If the store stays silent, use the
      // existing unquoted path to Apple's own sheet, which shows the terms before confirmation.
      clearTimeout(waits);
      waits = setTimeout(() => {
        waits = 0;
        if (!old()) return;
        priced = false; late = true;
        if (S.step === T.LAST && !ordering() && !listed) dock();
      }, WAIT);
    }
    send('pgPurchase', {action: 'prices'});
  }
  function prices(said) {                                   // the shell's answer to {action: 'prices'}: {monthly: '$…', yearly: '$…'}, as the App Store writes them
    if (!said || typeof said !== 'object' || !apple()) return;
    const good = v => typeof v === 'string' && /\p{Decimal_Number}/u.test(v) && v.length <= 24 && !/[\x00-\x1f<>]/.test(v);
    if (!APPLE.every(k => good(said[k]) || !D.plans.some(p => p.key === k))) return;
    const same = listed && shown === 'price' && D.plans.every(p => !APPLE.includes(p.key) || p.price === said[p.key]);
    asks(said);
    clearTimeout(waits); waits = 0; late = false;
    // A reply queued behind an app suspension must not start a new half hour on its own.
    priceAt = quoted; priceWall = requested; priced = true; tags();
    busy?.quoted?.();
    if (S.step === T.LAST && !same) redraw();                 // the same prices as on the screen: the button is not replaced under a finger
  }
  function asks(said) { D.plans.forEach(p => { if (APPLE.includes(p.key)) p.apple = [p.whop.replace(p.asks, () => said[p.key]), said[p.key]]; }); }
  function redraw() {                                       // new prices under somebody who is choosing with a keyboard: they stay on the plan they were on
    const at = document.activeElement, id = T.rails.contains(at) && at.dataset.id;
    Last.show();
    if (id) T.rails.querySelector('[data-id="' + id + '"]')?.focus({preventScroll: true});
  }
  // Signed in with a Whop account that has no plan: the app takes a purchase only without that sign-in. It is given up after Whop's own "no" of
  // this moment and never on a guess: they may have paid there a second ago. A background check can open the board, but only an
  // answer requested by this tap can authorize leaving the account. The app forgets a tap after two seconds.
  // Both checks allow time for a paid answer. Neither extends the phone's purchase gesture.
  const LIMIT = 1800, CHECK = 20000;
  const none = () => page.dataset.account === 'none', offering = () => none() && S.step === T.LAST && apple() && !paying() && !paid();
  let observed = -1, turn = 0, asking = null, busy = null, misses = 0;
  // The fetch may stall even after the server received it. Never let a late response update
  // the page or clear the account after this operation timed out or lost the foreground.
  async function request(task, path, timeout) {
    const signal = task.signal;
    if (signal.aborted) return null;
    let stop;
    const cancelled = new Promise(resolve => { stop = () => resolve(null); signal.addEventListener('abort', stop); });
    const timer = setTimeout(() => task.abort(), timeout);
    try {
      const reply = path === '/auth/logout'
        ? fetch(path, {signal, redirect: 'manual', cache: 'no-store'}).then(r => r.type === 'opaqueredirect')
        : fetch(path, {signal, cache: 'no-store'}).then(r => r.ok && !r.redirected ? r.json() : null);
      return await Promise.race([reply, cancelled]);
    } catch (e) { return null; }
    finally { clearTimeout(timer); signal.removeEventListener('abort', stop); }
  }
  function stopCheck() {
    stopStatus();
    if (!asking) return;
    clearTimeout(asking.timer); asking.abort(); asking = null;
  }
  function check() {
    if (asking || entering || ordering() || busy && !busy.signal.aborted || document.hidden || !offering()) return;
    stopStatus();
    // Whop serializes queries for the same user. Give an immediate tap priority over a background refresh.
    const task = asking = new AbortController();
    task.timer = setTimeout(async () => {
      const a = !document.hidden && offering() ? await request(task, '/auth/apple/check', CHECK) : null;
      if (asking !== task) return;
      asking = null;
      if (document.hidden || !offering()) return;
      if (a && (a.member || a.past_due)) { turn++; location.reload(); }
      else if (a && a.clear) observed = turn;
    }, 250);
  }
  function interrupt() { turn++; stopCheck(); busy?.abort(); }
  function stopStaleTap() {
    // A different plan or screen gets its own tap. If logout has already gone to the
    // server let it finish, then check the screen again before doing anything else.
    if (busy && !busy.leaving && busy.stale()) interrupt();
  }
  function returned() { interrupt(); if (!document.hidden && offering()) check(); }
  let hint = '', back = 0;
  // The checkout can scroll. Inserting or clearing a connection message
  // must not slide a different action under a finger already on a button.
  function actionTop() {
    if (!T.root.hasAttribute('data-neat') || S.in) return;
    return T.dock.querySelector('.acts')?.getBoundingClientRect().top;
  }
  function keepActions(y) {
    const top = actionTop();
    if (top == null || y == null) return;
    const page = T.root.querySelector('.frame');
    page.scrollTop += top - y;
  }
  function tell(words) {                                    // for a few seconds, over the buttons: every way to pay, to restore and to sign in stays where it is
    if (S.in) { $('note').innerHTML = MARK + '<div><b>' + words + '</b></div>'; return; }
    if (S.step !== T.LAST) return;
    const y = actionTop();
    clearTimeout(back); hint = words; dock();
    keepActions(y);
    // A press may have started before the message disappears. Keep its original button until release.
    back = setTimeout(() => {
      if (hint !== words) return;
      hint = '';
      if (S.step !== T.LAST || fault) return;
      const notice = T.dock.querySelector('.told[role=alert]'), text = notice?.querySelector('p');
      if (text?.textContent !== words) return;
      const y = actionTop(), status = paymentStatus(held());
      if (status) { notice.setAttribute('role', 'status'); text.textContent = status; }
      else notice.remove();
      quote(); fit(); T.place();
      keepActions(y);
    }, 6000);
  }
  // Restore and the older app's purchase sheet have no completion callback. Protect the
  // handoff across redraws, then release only our own buttons without replaying a tap.
  let sheetWait = false;
  function sheetButtons(wait) {
    sheetWait = wait;
    const buttons = '#dock :is([data-act=apple],[data-act=ask],[data-act=restore]):enabled, #in [data-act=restore]:enabled';
    for (const b of document.querySelectorAll(wait ? buttons : '[data-sheet-wait]')) {
      b.disabled = wait;
      b.toggleAttribute('data-sheet-wait', wait);
    }
  }
  async function buy(action, b) {                           // the app's own sheet does the rest: price, period, terms, Apple's confirmation, then the board
    const t0 = performance.now(), wall = Date.now(), age = () => elapsed(t0, wall);
    if (sheetWait && !b.closest('#opened')) return;
    if (busy || document.hidden || t0 < deaf || action === 'subscribe' && (phase in SAYS || shown === 'wait' || b.hasAttribute('aria-disabled'))) return;
    // A previously rendered Subscribe tap can arrive after a purchase callback.
    // Management and Restore stay available while Apple's order is unresolved.
    if (action === 'subscribe' && (stale() || recentWhop() || due() || whopDue() || paid() || has('Took') || has('Due'))) {
      if (S.step === T.LAST) dock();
      return;
    }
    if (action === 'restore') cancelSignIn();
    // Even if a plan change hid the last message, its timer must not rebuild the button under this tap.
    clearTimeout(back);
    if (hint) {
      hint = '';
      if (!fault) T.dock.querySelector('.told')?.remove();
    }
    const {plan, step, out} = S, inside = S.in, price = Last.plan().price, channel = shown, order = held(), mine = turn;
    let abandoned = false;
    const elsewhere = () => abandoned || mine !== turn || document.hidden || S.step !== step || S.in !== inside || S.plan !== plan || S.out !== out ||
      (action === 'subscribe' && (!b.isConnected || S.in || shown !== channel || Last.plan().price !== price ||
       stale() || paid() || held() !== order || paying() || phase in SAYS));
    const unquoted = action === 'subscribe' && !priced && !listed, signedIn = none();
    if (signedIn || unquoted) {
      // Immediately after leaving for another window there may be a payment to reconcile.
      // If the return check is unsettled, keep the account when the gesture is about to expire.
      const deadline = turn && observed !== turn && asking ? LIMIT - 100 : CHECK;
      stopCheck();
      const task = busy = new AbortController();
      // A preview is a new intent, even if it closes before this check returns.
      // Finish an already-sent sign-out so the account stays in sync, never its old Apple tap.
      task.abandon = () => { abandoned = true; if (!task.leaving) task.abort(); };
      let words = b.innerHTML;
      // Price updates rebuild the dock. A restore has no price; keep its
      // original tap and deadline only on this same screen and plan.
      if (action === 'restore' && T.dock.contains(b)) task.rebind = () => {
        if (b.isConnected || elsewhere() || task.signal.aborted) return;
        const next = T.dock.querySelector('[data-act=restore]');
        if (!next) return;
        words = next.innerHTML; next.textContent = b.textContent;
        next.disabled = true; b = next;
      };
      task.stale = () => elsewhere() || !b.isConnected;
      b.disabled = true; b.textContent = 'One moment';
      if (signedIn) task.progress = setTimeout(() => {
        if (!task.signal.aborted && !task.stale() && !task.leaving) b.textContent = 'Checking Whop';
      }, 900);
      let said = '';
      try {
        if (signedIn) observed = turn;
        const membership = signedIn ? request(task, '/auth/apple/check', deadline) : null;
        if (unquoted) {
          // Wait only for this tap. A fresh price or an interruption means starting over.
          const come = new Promise(resolve => {
            task.quoted = () => resolve(true);
            task.signal.addEventListener('abort', task.quoted, {once: true});
            task.timer = setTimeout(() => resolve(false), 900);
          });
          quote(true);
          if (await come || elsewhere()) return;
        }
        if (membership) {
          const a = await membership;
          if (elsewhere() || !none()) return;
          if (a && (a.member || a.past_due)) { turn++; location.reload(); return; }
          if (!a || a.clear !== true || a.member !== false || age() >= deadline) {
            said = ++misses > 1 ? 'No answer from Whop. Try again in a minute.' : 'Could not check your membership. Tap again.';
          } else if (!sheet() || age() >= LIMIT && (paid() || paying() || held() || !b.isConnected)) {
            said = 'Could not check your membership. Tap again.';
          } else {
            // A valid, slow answer can finish sign-out on this screen. Never save a denial for another tap.
            misses = 0; task.leaving = true;
            const gone = await request(task, '/auth/logout', 1600);
            if (mine !== turn || !none()) return;
            if (gone) delete page.dataset.account;
            else said = 'That took too long. Tap again.';
          }
        }
      } finally {
        clearTimeout(task.progress); clearTimeout(task.timer); task.abort(); busy = null; b.disabled = false; b.innerHTML = words;
      }
      if (elsewhere()) return;
      if (said) { tell(said); return; }
    }
    if (elsewhere()) return;
    if (age() >= LIMIT) {
      tell(action === 'restore' ? 'Tap Restore purchases again to continue with Apple.' : 'Tap Subscribe again to continue with Apple.');
      return;
    }
    if (S.in) { cancelSignIn(); $('note').innerHTML = ''; }
    // Apple's payment sheet opens straight from here only where Apple's price and terms stand beside the button. Without them the app finds nobody
    // to answer to, and opens its own sheet, which has both.
    const straight = action === 'subscribe' && direct() && shown === 'price';
    if (action === 'subscribe' && direct()) window.pgPurchase = straight ? purchase : undefined;
    if (!$('opened')) stopCheck();
    const command = {action, plan: APPLE.includes(plan) ? plan : 'monthly', next: BOARD};
    // Each new page starts its counter at one. Late responses must not reuse that first tap.
    if (straight && window.pgPurchaseAck === 1) command.attempt = window.crypto?.randomUUID?.() ||
      'tour-' + (performance.timeOrigin || Date.now()) + '-' + (++attemptCount);
    if (!send('pgPurchase', command)) { delete page.dataset.restore; if (S.step === T.LAST) dock(); return; }
    if (straight) {
      directTap = {plan, price, attempt: command.attempt};
      ordered = plan; quiet(); turnTo('asked');
    }
    else if (!b.closest('#opened')) {
      sheetButtons(true);
      setTimeout(() => sheetButtons(false), 1500);
    }
  }

  // ---- Apple's payment sheet, opened by the app itself. It says how that goes: 'checking', 'confirm' (its sheet is up), 'opening' (paid),
  // 'pending' (someone has to approve it), 'cancelled' (closed by the person) and 'failed' with one sentence. Whatever is missed, the page finds back by itself.
  const direct = () => D.direct === true && window.pgDirect === 1;
  const SAYS = {asked: ['Checking with Apple', 'One moment'], checking: ['Checking with Apple', 'One moment'], confirm: ['Confirm with Apple', 'On Apple’s own sheet'], pending: ['Waiting for approval', 'Nothing is charged before that']};
  const AGAIN = {asked: 5000, checking: 32000};             // no further word by then: the button is there again. Apple refuses to sell a running plan twice
  // What Apple said last about an order, kept across a new start of the app: 'Paid' = the way to the board, for an hour and
  // not once the server knows that this plan has ended. For a day: 'Open' = someone has to approve
  // it (Apple keeps that for 24 hours: support.apple.com/105055); 'Took' = Apple took it, but its record could not be read; 'Due' = Apple is still trying to take an
  // earlier payment. With these three there is no way to pay on Whop as well, whatever plan is on and also while Apple's offer is off: that
  // could be a second payment. Only "paid" ends them, never the end of another try. The phone keeps the time and the plan.
  const MARKS = {}, DAY = 26 * HOUR;
  const mark = name => { let kept = ''; try { kept = localStorage.getItem('pgApple' + name) || ''; } catch (e) { /* storage is blocked: this page still knows */ } return (MARKS[name] || kept).split(' '); };      // '1766700000000 yearly'
  const has = (name, long = DAY) => Math.abs(Date.now() - Number(mark(name)[0])) < long;
  const keep = (name, on) => { MARKS[name] = on ? Date.now() + ' ' + ordered : ''; try { if (on) localStorage.setItem('pgApple' + name, MARKS[name]); else localStorage.removeItem('pgApple' + name); } catch (e) { /* the same */ } };
  const paid = () => (Boolean(MARKS.Paid) || !['apple-ended', 'apple-due', 'due'].includes(page.dataset.account)) && has('Paid', HOUR);
  const held = () => ['Took', 'Due', 'Open'].find(k => has(k)) || '';
  let phase = '', since = 0, guard = 0, fault = '', shut = false, mute = false, twice = '', up = false, ordered = '', deaf = 0;
  // New shells honor a refusal before Apple's sheet opens. Earlier shells need
  // to stay on the checking screen until a reply or the existing timeout.
  let directTap = null, confirmedTap = null, attemptCount = 0;
  const beforeSheet = () => directTap && !directTap.confirmed;
  const ordering = () => ['asked', 'checking', 'confirm', 'opening'].includes(phase);
  const quiet = () => { fault = hint = twice = ''; shut = mute = false; };
  function turnTo(to) {
    clearTimeout(guard); phase = to; since = performance.now();
    // Starting Whop sign-in stops the native purchase. A late Apple reply can also arrive while sign-in is waiting.
    const on = ordering();
    if (on) cancelSignIn();
    T.root.querySelectorAll('[data-login], #whop').forEach(a => { a.inert = on; });
    T.root.querySelectorAll('#top [data-act=back]').forEach(b => { b.inert = Boolean(beforeSheet() && !directTap.attempt); });
    if (AGAIN[to]) guard = setTimeout(() => {
      if (beforeSheet()) directTap = null;
      turnTo(''); tell('Nothing opened? Tap again.');
    }, AGAIN[to]);
    if (S.step === T.LAST) dock();
  }
  const closed = () => 'Apple hasn’t confirmed a payment. You can try again' + (restores() ? ', or tap Restore if you already paid.' : '.');      // closed on purpose or refused, and it can still come: we never say that nothing was bought
  // Another tap while Apple still owes its answer to the first. Nobody knows yet whether that one was paid, and the app sells no second one meanwhile.
  const MUTE = 'Apple hasn’t answered yet, so we can’t tell if you were charged. Your board opens by itself once Apple confirms your plan. If nothing happens, close the app and open it again.';
  // Paying on Whop as well could then be a second payment: a tap on it is asked about first, here in its place. `twice` is the address that was tapped.
  const TWICE = 'Apple may still charge you for the plan you just tapped. Pay on Whop only if you are sure it did not go through.';
  const open = () => up && !paid();
  function purchase(m) {
    const to = m && typeof m === 'object' ? m.state : '';
    if (!['checking', 'confirm', 'opening', 'pending', 'cancelled', 'failed'].includes(to)) return;
    // Reject only a superseded sale or its price fallback. A previous attempt
    // cannot borrow a new tap. Paid, pending and failed results always get through.
    const first = confirmedTap?.attempt, other = to === 'cancelled' && up && Boolean(first) && m.attempt !== first;
    const counts = up && !directTap && to === 'cancelled' && Boolean(first) && m.attempt === first || other && !m.attempt && directTap?.confirmed;      // Apple's own answer after all, or the app's to Restore
    if (!counts && ['checking', 'confirm', 'cancelled'].includes(to)) {
      if ((m.attempt || directTap?.attempt) && m.attempt !== directTap?.attempt) return false;
      if (beforeSheet() && directTap.attempt && (directTap.left || S.step !== T.LAST ||
          S.in || S.plan !== directTap.plan || Last.plan().price !== directTap.price)) {
        directTap = null;
        if (ordering()) turnTo('');
        return false;
      }
    }
    if (to === 'confirm' && directTap) { directTap.confirmed = true; confirmedTap = directTap; }
    // A newer tap can still be waiting for a busy reply when Apple's earlier order arrives.
    // Keep its own renewal terms and explicit retry together. A stale wait cannot undo approval.
    if (to === 'pending' && paid()) return true;
    if ((to === 'pending' || to === 'opening') && m.attempt && m.attempt === confirmedTap?.attempt) ordered = confirmedTap.plan;
    if (to !== 'checking' && to !== 'confirm') directTap = null;
    if (busy) interrupt();      // a late reply from an earlier order supersedes a tap still waiting on Whop
    if (to === 'opening') { ['Open', 'Took', 'Due'].forEach(k => keep(k, false)); keep('Paid', true); quiet(); turnTo(to); enter(); return; }
    shutIn(); quiet();
    if (to === 'failed') {
      fault = String(typeof m.text === 'string' && m.text.trim() || 'Apple did not finish this. If you were charged, tap Restore purchases.').slice(0, 220);
      if (!paid()) { if (/Restore purchases/.test(fault)) keep('Took', true); else if (/last payment/.test(fault)) keep('Due', true); }
    }
    if (to === 'pending') keep('Open', true);
    // Apple's sheet was up, or an order still stands: whether anything was bought is not known here, so the app's last sentence about that is left out.
    if (up || held()) fault = fault.replace(/\s*Nothing (new )?was bought\.$/, '');
    mute = other && !held(); shut = to === 'cancelled' && up && !other && !held(); up = to === 'confirm' || up && (to === 'checking' || other) || to === 'failed' && /hasn’t answered yet/.test(fault);
    turnTo(to === 'checking' || to === 'confirm' ? to : '');
    if (fault) { tick('light'); if (S.step !== T.LAST) T.speak(fault); }
    else if (shut || mute) T.speak(mute ? MUTE : closed());
    else if (to in SAYS) T.speak(SAYS[to].join('. '));
  }
  // Apple's sheet lies over this page: a finger that reaches the page says that it is gone, also if nobody told us. Not in the first seconds: the app
  // says 'confirm' a moment before the sheet can be seen.
  function touch() { if (phase === 'confirm' && performance.now() - since > 6000) { deaf = performance.now() + 500; turnTo(''); } }
  const two = ([a, b]) => '<span><b>' + T.esc(a) + '</b><small>' + T.esc(b) + '</small></span>';
  function buys(look) {                                     // Apple's button: the price and its period, or what is going on
    const p = Last.plan(), wait = shown === 'wait', waits = !(phase in SAYS) && has('Open'), on = SAYS[phase] || waits && SAYS.pending || wait && ['Getting Apple’s price', 'One moment'];
    const updating = !on && stale();
    return '<button type="button" class="' + look + ' two" data-act="apple"' + (on ? ' aria-disabled="true" data-on="' + (phase || (waits ? 'pending' : 'wait')) + '"' :
      updating ? ' aria-disabled="true" data-on="wait" aria-label="Updating Apple’s price"' : '') + '>' +
      (on ? two(on) : '<b>' + T.esc((fault || shut ? 'Try again for ' : 'Subscribe for ') + p.text) + '</b>') + '</button>';
  }

  // ---- paid: the tag lands on the line, and the board opens. The app puts the board over this screen; if that takes long, there is a button
  let slow = 0, retry = 0, statusTask = null;
  function enter() {
    if ($('opened')) return;
    stopCheck(); cancelSignIn();
    const box = document.createElement('section'), {root, icon} = T;
    box.id = 'opened'; box.setAttribute('role', 'dialog'); box.setAttribute('aria-labelledby', 'opened-t');
    box.innerHTML = '<div class="light" aria-hidden="true"><i></i><i></i></div><div class="wire" aria-hidden="true"><svg><path/></svg><p>' + '<i></i>'.repeat(10) + '</p><span class="tag"><span class="g A">' + icon('ok') + '</span></span></div>' +
      '<div class="hello"><h2 id="opened-t" tabindex="-1">You’re in.</h2><p>Opening today’s board.</p></div><div class="go"></div>';
    root.append(box); root.querySelector('.frame').inert = $('in').inert = true;
    twang(box.querySelector('.wire path'), box.querySelector('.tag'), () => box.isConnected);
    $('opened-t').focus({preventScroll: true}); tick('medium', [0, 220]);
    slow = setTimeout(() => {
      box.querySelector('p:not(.wire p)').textContent = 'Your plan is active. The board needs a little longer.';
      box.querySelector('.go').innerHTML = '<button type="button" class="cta" data-act="restore">Open my board</button><p class="fine">This does not charge you again.</p>';
      look();
    }, 8000);
  }
  function stopStatus() {
    clearTimeout(retry); retry = 0;
    statusTask?.abort(); statusTask = null;
  }
  function look() {
    const box = $('opened');
    if (box && !retry) readStatus(box);
  }
  // The phone may finish signing in while this page is still visible. Poll
  // just the session, never the order. Stop on exit, including a suspended tab.
  // An idle account and the paid overlay share a single request slot.
  async function readStatus(box) {
    if (statusTask || document.hidden || (!box && (busy || asking || entering || ordering() || sheetWait || $('opened')))) return;
    const task = statusTask = new AbortController(), account = page.dataset.account;
    const result = await request(task, '/auth/me', box ? 8000 : CHECK);
    if (task !== statusTask) return;
    statusTask = null;
    if (document.hidden || account !== page.dataset.account || box !== $('opened') ||
        (!box && (ordering() || sheetWait || busy || entering))) return;
    if (result?.member === true) {
      if (box) history.replaceState(null, '', BOARD);
      location.reload();
    } else if (box) retry = setTimeout(() => { retry = 0; look(); }, 5000);
  }
  function shutIn() {
    clearTimeout(slow);
    if (!$('opened')) return;
    stopStatus();
    $('opened').remove(); T.root.querySelector('.frame').inert = S.in; $('in').inert = !S.in;
  }

  // ---- the opening screen
  const later = (ms, f) => timers.push(setTimeout(f, ms));
  const calmDown = () => { timers.forEach(clearTimeout); timers = []; };
  function door() {
    const {h1, sub, dock, rails, stage, clean} = T;
    calmDown(); stage('door'); clean(); rails.innerHTML = '';
    if (h1.innerHTML !== words[0]) { h1.innerHTML = words[0]; sub.innerHTML = words[1]; dock.innerHTML = words[2]; }
    T.dock.querySelector('[data-act=auto]').hidden = !D.modes.some(m => m.legs.length);
    T.dock.querySelector('[data-act=compare]').hidden = !T.HERO.vals || T.HERO.lines.length < 2;
    if (Last.cover?.()) { opening = false; return; }
    take(S.door % D.door.length, opening && !S.in);
    opening = false;
  }
  function take(i, play) {                                 // one saved prop: its ten games leave the line, then the grade lands on the side it takes
    const {F, root, field, who, legend, one, letter, Side} = T, p = D.door[i], l = p.lines.find(x => x.app === p.app), won = field.querySelector('.vd');
    play = play && !T.calm; calmDown(); S.door = i; now = {p, l, out: play ? 0 : 10};
    F.p = p; F.app = p.app; F.line = l.line;
    T.person(p, p.app); T.sides(p, l.line);
    who.querySelector('.who-r b').textContent = p.stat;
    who.querySelector('.who-t small').textContent = p.team + ' vs ' + p.opp + ' · ' + (T.SPORT[p.sport] || p.sport);
    who.insertAdjacentHTML('beforeend', '<button type="button" data-act="again" class="advance" aria-label="Next player, ' + (i + 1) + ' of ' + D.door.length + '">' + T.icon('next') + '</button>');
    T.setKnob(p.app, one(l.line));
    if (!play) field.dataset.take = '';
    Last.evidence(p, l);
    won.firstChild.classList.remove('on');
    const box = won.firstChild, fill = () => {
      won.dataset.side = l.side;
      box.innerHTML = letter(l.g) + '<div><b><span>' + one(l.p) + '</span>%</b><em>model chance</em><small><i class="' + (l.side === 'over' ? 'o' : '') + '">' + Side(l.side) + ' ' + one(l.line) + '</i> ' + T.esc(p.stat.toLowerCase()) + (p.per === 'Full game' ? '' : ', ' + T.esc(p.per).toLowerCase()) + '</small></div>';
    };
    const land = quiet => {
      fill(); field.dataset.take = l.side; root.dataset.lit = l.g === 'Lean' ? 'lean' : l.side; field.classList.add('has-legend'); box.offsetWidth; box.classList.add('on');
      if (touched) T.speak(p.name + ', ' + p.stat + ' ' + one(l.line) + '. ' + Side(l.side) + ', ' + one(l.p) + '%, ' + (l.g === 'Lean' ? 'Lean' : 'grade ' + l.g));
      if (quiet) return;
      T.settle(won.querySelector('b span'), won.querySelector('.g')); T.pluck(l.side === 'over' ? -900 : 900, F.kx.x);
      if (touched) tick('light', [0, 200]);
      if (!touched && ++rounds < D.door.length) later(4600, () => { if (S.step < 0 && !S.in && !document.hidden && !touched) take((i + 1) % D.door.length, true); });
    };
    T.mode('door');
    if (!play) { land(true); return; }
    root.dataset.lit = field.dataset.take = ''; field.classList.remove('has-legend');
    const at = opening ? 150 : 40;
    for (let k = 1; k <= 10; k++) later(at + k * 32, () => { now.out = k; T.place(); T.pluck(k <= over(now) ? -110 : 110, T.beads[k - 1].x.to); });
    later(at + 420, () => land(false));
  }
  const over = n => n.l.side === 'over' ? n.p.hist.l10.over : 10 - n.p.hist.l10.under;
  function next() {
    const advance = document.activeElement?.matches('#who .advance');
    touched = true; tick('light'); T.pluck(1500, T.F.W / 2);
    take((S.door + 1) % D.door.length, true); T.store();
    if (advance) T.who.querySelector('.advance')?.focus({preventScroll: true});
  }
  function rest(pad, kw) {                                 // where the line, its tag and the ten games belong on the opening screen
    const {F, to, beads, field} = T, {W, H} = F, tight = H < 260, y = Math.round((H - (H >= 235 ? 44 : 0)) / 2), off = tight ? 26 : 37, n = over(now);
    const pitch = Math.min(tight ? 21 : 27, (W - 2 * pad - 24) / 9), gap = kw + 21, step = Math.min(27, (W / 2 - gap - 18) / 4);
    if (Math.abs(F.b.x) < 1) F.bx = W / 2;
    to(F.y, y); to(F.kx, W / 2); to(F.pr, 0);
    beads.forEach((b, i) => {
      const up = i < n, m = up ? n : 10 - n, j = up ? i : i - n, k = i < 5 ? i - 5 : i - 4, out = i < now.out;
      b.on = 1; b.out = 0; b.of = ''; b.el.textContent = ''; b.el.className = 'bead' + (out ? up ? ' over' : ' under' : '');
      to(b.x, out ? W / 2 + (j - (m - 1) / 2) * pitch : W / 2 + Math.sign(k) * (gap + (Math.abs(k) - 1) * step));
      to(b.r, out ? up ? -off : off : 0); to(b.s, out ? tight ? 54 : 66 : 38);
    });
    field.style.setProperty('--ly', y + 'px'); field.style.setProperty('--far', off + (tight ? 12 : 20) + 'px');
  }

  // ---- the way in
  const today = () => new Date().toISOString().slice(0, 10);
  const known = () => 'known' in page.dataset;
  function slide(quick) {                                  // the sign-in screen comes in over the page it was asked for on, and leaves the same way
    const box = $('in'), on = S.in;
    stopStaleTap();
    if (quick) page.dataset.quick = '';
    if (on) box.style.setProperty('--line', Math.round(T.F.T + T.F.y.to) + 'px');       // both screens have their line at one height, so it runs on from one to the other
    page.dataset.open = on ? 'in' : ''; box.inert = !on; T.root.querySelector('.frame').inert = on; box.dataset.from = S.step < 0 ? 'door' : 'tour';
    if (quick) { box.offsetWidth; requestAnimationFrame(() => requestAnimationFrame(() => { delete page.dataset.quick; })); }
    if (on) { calmDown(); touched = true; twang(box.querySelector('.wire path'), box.querySelector('.wire img'), () => S.in); }
    else { cancelSignIn(); $('note').innerHTML = ''; }
  }
  function twang(path, icon, on) {                         // what sits on the line like a tag is put down once, and the line gives
    let x = T.calm ? 0 : 46, v = 0, t0 = performance.now();
    (function f(t) {
      for (let dt = Math.min(.04, Math.max(0, (t - t0) / 1000)); dt > 0; dt -= .004) { v += (-520 * x - 13 * v) * .004; x += v * .004; }
      t0 = t;
      if (Math.abs(x) < .15 && Math.abs(v) < 2) x = 0;
      const W = innerWidth, m = W / 2, b = Math.round(x * 100) / 100, q = W / 6;
      path.setAttribute('d', 'M0 0C' + q + ' 0 ' + (m - q) + ' ' + b + ' ' + m + ' ' + b + 'S' + (W - q) + ' 0 ' + W + ' 0'); icon.style.transform = 'translate3d(0,' + b + 'px,0)';
      if (x && on()) requestAnimationFrame(f);
    })(t0);
  }
  function openIn() {
    if (S.in || ordering()) return;
    from = document.activeElement; T.store(); S.in = true;
    history.pushState({pgTour: JSON.parse(JSON.stringify(S)), inside: true}, '');
    slide(); $('in-title').focus({preventScroll: true});
  }
  function leave() {
    cancelSignIn();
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
  let entering = null;
  function cancelSignIn() { if (entering) entering(); }
  async function signIn(a) {
    if (entering || !S.in || busy?.leaving || ordering()) return;
    stopCheck();
    if (busy) interrupt();
    const words = a.innerHTML, end = Date.now() + 90000;
    let stop;
    const free = () => {
      if (entering !== free) return;
      entering = null; stop?.abort(); a.innerHTML = words; a.removeAttribute('aria-busy');
    };
    entering = free;
    const current = () => entering === free && S.in;
    const up = async () => { stop = new AbortController(); const t = setTimeout(() => stop.abort(), 6000); try { return (await fetch('/auth/me', {cache: 'no-store', signal: stop.signal})).ok; } catch (e) { return false; } finally { clearTimeout(t); } };
    a.setAttribute('aria-busy', 'true');
    const slow = setTimeout(() => { if (current()) a.textContent = 'Opening sign in'; }, 350);
    let ok = await up();
    while (!ok && current() && Date.now() < end) { await new Promise(r => setTimeout(r, 2000)); if (current()) ok = await up(); }
    clearTimeout(slow);
    if (!current()) return;
    if (!ok) { free(); tell('Prop Grader is not answering. Check your connection, then tap again.'); return; }
    free.sent = true;
    setTimeout(free, 2500);                                // the shell opens its own sheet over this page, which is still here when that closes
    remember();
    location.assign(a.getAttribute('href'));
  }
  function forget() { if (fresh && performance.now() - fresh > 1200) { fresh = 0; try { localStorage.removeItem(KEY); } catch (e) { /* nothing was kept */ } } }

  // ---- the plan step
  function dock() {
    quote(); if (tags() || !T.rails.firstChild && !alone()) return redraw();      // Apple's offer came or went, or the plans may be chosen again: show() draws the line anew and ends here
    if (shown === 'wait' && !waits) waits = setTimeout(() => { late = true; if (S.step === T.LAST && !(phase in SAYS)) dock(); }, WAIT);
    const at = document.activeElement, held = T.dock.contains(at) && at.dataset.act === 'apple';
    const prior = fault && !T.dock.querySelector('.told[role=alert]') ? actionTop() : null;
    lay(); busy?.rebind?.(); fit(); stopStaleTap();
    if (sheetWait) sheetButtons(true);
    T.rails.querySelectorAll('[role=radio]').forEach(b => { b.tabIndex = b.getAttribute('aria-checked') === 'true' ? 0 : -1; });
    const on = ordering();                                  // the dock replaces its sign-in link whenever it redraws
    T.rails.inert = on; T.dock.querySelectorAll('[data-login], .plus, .have, .alt[data-act], .two:not([data-act]), .links').forEach(x => { x.inert = on; });
    T.lockPreview?.(on || !neat());
    T.place();                                             // a word more or less at the buttons moves the line, and the light goes with it
    if (prior != null) {
      keepActions(prior);
      const retry = T.dock.querySelector('.acts .cta');
      if (retry) retry.scrollIntoView({block:'nearest',behavior:'instant'});
    }
    if (held) { const b = T.dock.querySelector('[data-act=apple]'); if (b) b.focus({preventScroll: true}); }
  }
  // Move among the currently offered plans. Only the separate checkout button buys.
  function planKeys(e) {
    if (e.altKey || e.ctrlKey || e.metaKey || ordering() || S.step !== T.LAST || !e.target.matches('[role=radio]')) return;
    const choices = Array.from(T.rails.querySelectorAll('[role=radio]')).filter(b => b.offsetWidth && !b.disabled);
    const i = choices.indexOf(e.target), n = choices.length;
    if (i < 0) return;
    let index;
    switch (e.key) {
      case 'ArrowLeft': case 'ArrowUp': index = (i + n - 1) % n; break;
      case 'ArrowRight': case 'ArrowDown': index = (i + 1) % n; break;
      case 'Home': index = 0; break;
      case 'End': index = n - 1; break;
      default: return;
    }
    e.preventDefault();
    const id = choices[index].dataset.id;
    if (id !== S.plan) Last.acts.plan(id);
    // On explicit key navigation, reveal the whole new price on short screens.
    // Background price refreshes keep their previous position in redraw().
    const selected = T.rails.querySelector('[role=radio][aria-checked=true]');
    selected?.focus({preventScroll:true});
    selected?.scrollIntoView({block:'nearest',inline:'nearest',behavior:'instant'});
  }
  // Choosing a plan in the app: one headline, three gains, a card for each plan, one button (owner, Dec 25: "the pay page looks messy"). The line with
  // the tag on it stays where nothing is to be chosen. Beside Apple's plans the one Apple does not sell has no card, unless it was tapped before.
  const neat = () => S.step === T.LAST && !alone();
  let drawn;
  function cards() {
    drawn = neat();
    T.root.toggleAttribute('data-neat', drawn);
    line();
    if (!neat()) return;
    T.rails.querySelectorAll('.stop').forEach(b => { b.style.left = ''; if (shown && !APPLE.includes(b.dataset.id) && b.dataset.id !== S.plan) b.remove(); });
    const marks = ['<path d="M3 7h10m5 0h3M3 17h4m5 0h9"/><circle cx="15" cy="7" r="2.5"/><circle cx="9" cy="17" r="2.5"/>',
      '<path d="m2 8 10-5 10 5-10 5-10-5Zm1 5 9 4 9-4m-18 4 9 4 9-4"/>',
      '<path d="M10 3c1 7 2 8 9 9-7 1-8 2-9 9-1-7-2-8-8-9 6-1 7-2 8-9Zm9 0v4m-2-2h4"/>'];
    const used = D.modes.find(m => S.mode === m.id)?.app || S.app ||
      (S.study === 'cs2' ? S.duelBook || 'prizepicks' : S.study === 'nfl' ? S.book || 'underdog' : 'prizepicks');
    const apps = D.apps.map(a => a[0]);
    const featured = [...new Set([used,'prizepicks','underdog','draftkings','fanduel',...apps])]
      .filter(id => apps.includes(id) && D.logos.includes(id)).slice(0,4);
    const strip = featured.length ? '<span class="plan-apps" role="img" aria-label="' +
      T.esc(featured.map(T.appName).join(', ')) + '">' + featured.map(T.logo).join('') + '</span>' : '';
    const scope = D.sports.length + (D.sports.length === 1 ? ' sport' : ' sports') + ' · ' +
      apps.length + (apps.length === 1 ? ' platform' : ' platforms');
    const preview = Last.recap() || peek();
    const gain = (text, i, act) => {
      const body = T.icon('', marks[i]) + '<span>' + T.esc(text) + '</span>';
      return '<li>' + (act ? '<button type="button" class="plan-try" data-act="' + act + '" aria-haspopup="dialog">' +
        body + (i ? '' : strip) + T.icon('', '<path d="m9 6 6 6-6 6"/>') + '</button>' : body) + '</li>';
    };
    T.more.innerHTML = '<ul class="gets">' + gain(scope,0,'coverage') +
      gain('Auto-build full slips in one tap',1,D.modes.some(m => m.legs.length) ? 'planBuild' : '') +
      gain('Ask Genie about the board or any player',2,'question') + '</ul>' +
      (preview ? '<section class="plan-proof" aria-label="From your tour">' + preview + '</section>' : '');
    T.planFooter?.();
    fit(); T.place();
  }
  // The product itself over the three gains: a few rows of the tour's saved board, one for each sport, drawn as the board draws them.
  function peek() {
    const rows = [], line = p => p.lines.find(x => x.app === p.app) || {};
    for (const [sport, side] of [['nba', 'under'], ['nfl', 'over'], ['nhl', 'over']]) {      // an ordinary mix of sides and letters: never the board's highest chances in a row
      const mine = (D.board || []).filter(p => p.sport === sport && /^[AB]/.test(line(p).g) && line(p).p < 70 && (D.faces.includes(sport + ':' + p.name) || D.face[p.name])), p = mine.find(x => line(x).side === side) || mine[0];
      if (p) rows.push(T.row(p, line(p)));
    }
    return rows.length ? '<div class="peek" role="img" aria-label="Board replay"><div class="phead"><b>Replay</b>' + T.COLS + '</div><div class="rows">' + rows.join('') + '</div></div>' : '';
  }
  const alone = () => paid() || due() || whopDue() || recentWhop() || held();      // nothing to choose here: a plan that is paid, or one that waits for its payment or an approval
  function paymentStatus(why) {
    const then = restores() ? ' If it does not, tap Restore purchases.' : '';
    return paid() ? '' : why === 'Open' ? 'Someone has to approve this purchase first. Then your board opens here.' + then : why === 'Took' ? 'Apple may have taken your order. Look it up first: tap Restore purchases. That does not charge you.' :
      why === 'Due' ? 'Apple is still trying to take your last payment. Check your payment method with Apple.' : mute ? MUTE : shut ? closed() : '';
  }
  // A weekly Whop plan can stay selected even after StoreKit prices arrive.
  const throughApple = plan => Boolean(shown) && APPLE.includes(plan.key);
  const planCaption = plan => throughApple(plan) ? 'Prop Grader Pro, billed by Apple.' : 'Prop Grader plus the 1Time Esports plays.';
  function lay() {
    if (S.step === T.LAST && drawn !== neat()) return cards();      // an order waits, or no longer does: the words and the list change with the buttons
    const why = held(), about = D.plans.find(x => why && APPLE.includes(x.key) && x.key === mark(why)[1]);      // the plan that was ordered, also if another one was tapped since or the app started anew
    if (about) S.plan = about.key; else if (why && !APPLE.includes(S.plan)) S.plan = (D.plans.find(x => APPLE.includes(x.key)) || Last.plan()).key;
    const {esc} = T, p = Last.plan(), here = '/pay?plan=' + encodeURIComponent(p.key) + '&amp;from=app', been = S.out === p.key, sells = Boolean(shown);
    const whop = look => '<a class="' + look + '" data-out href="' + esc(Last.checkout(p)) + '">Pay on Whop in your browser' + OUT + '</a>';
    const plus = '<a class="plus" data-out href="' + esc(Last.checkout(p)) + '"><b>Prop Grader + 1Time Esports plays</b><small>Pay on Whop, ' + esc(p.whop) + OUT + '</small></a>';
    const restore = '<button type="button" data-act="restore">Restore purchases</button>', signs = '<a class="have" data-login href="' + LOGIN + '">Already paid? <b>Sign in</b></a>',
      links = '<nav class="links" aria-label="Legal"><a href="/privacy">Privacy</a><a href="/terms">Terms</a><a href="/contact">Support</a></nav>',
      row = restores() ? '<div class="have pair"><a data-login href="' + LOGIN + '">Already paid? <b>Sign in</b></a>' + restore + '</div>' : signs;
    const foot = links.replace('<a href="/privacy">', (restores() ? restore : '') + '<a href="/privacy">');      // Sign in stands at the top
    const alert = fault || hint, words = alert || paymentStatus(why);
    const note = words ? '<div class="told" role="' + (alert ? 'alert' : 'status') + '">' + MARK + '<p>' + esc(words) + '</p></div>' : '';
    const terms = '<p class="fine">Prop Grader Pro' + (p.price ? ', ' + esc(p.text) : '') + '. Renews through Apple every ' + (p.key === 'yearly' ? 'year' : 'month') + ' until you cancel in Settings, at least 24 hours before.</p>';
    if (alone()) { T.rails.innerHTML = ''; T.F.stops = 1; T.F.stop = 0; T.setKnob('', why && sells ? p.text : 'Prop Grader'); T.place(); }
    if (paid()) {                                          // paid with Apple a moment ago and still here: the board, and nothing to buy
      T.dock.innerHTML = note + '<div class="acts"><button type="button" class="cta" data-act="restore">' + (/Restore purchases/.test(fault) ? 'Restore purchases' : 'Open my board') + '</button></div><p class="fine">Your plan is paid through Apple. This opens your board and does not charge you again.</p>' + links;
      return;
    }
    if (due()) {                                           // Apple is still trying their card: no plan to buy twice, so none to choose and no price of Whop's
      T.dock.innerHTML = note + '<div class="acts"><button type="button" class="cta" data-act="manage">Open my Apple subscription</button></div>' + signs +
        '<p class="fine">Apple could not take your last payment. Check your payment method in Settings, your name, Subscriptions. Your board opens here by itself once the payment is through.</p>' + links;
      return;
    }
    if (whopDue()) {                                       // the same on Whop: the card there first, no second plan
      const account = restores() ? '<div class="have pair"><a data-login href="' + LOGIN + '">Sign in</a><button type="button" data-act="restore">' + RESTORE_AFTER_SIGN_OUT + '</button></div>' : signs;
      T.dock.innerHTML = note + '<div class="acts"><a class="cta" href="' + esc($('in').querySelector('.cta.due').href) + '">Update your card on Whop</a></div>' + account +
        '<p class="fine">Your board opens here by itself once the payment is through.</p>' + links;
      return;
    }
    if (recentWhop()) {
      T.dock.innerHTML = note + '<div class="acts"><a class="cta" data-login href="' + LOGIN + '">Sign in to open my board</a></div>' +
        '<p class="fine">Use the Whop account from checkout. Signing in won’t charge you again.</p>' + foot;
      return;
    }
    if (why) {                                             // this one order first: no other plan beside it, and no way to pay on Whop as well
      const asks = why === 'Open' && about && shown === 'price' && !(phase in SAYS), first = why === 'Took' ? '<button type="button" class="cta" data-act="restore">Restore purchases</button>' : why === 'Due' ? '<button type="button" class="cta" data-act="manage">Open my Apple subscription</button>' : '';
      T.dock.innerHTML = note + '<div class="acts">' + (first || buys('cta')) + '</div>' + (why === 'Took' ? signs : row) +
        (asks ? '<button type="button" class="have" data-act="ask">Was it declined? <b>Ask again</b></button>' : '') + (sells && !first ? terms : '') + links;      // Apple tells nobody that a request was declined
      return;
    }
    if (twice && open()) {
      T.dock.innerHTML = '<div class="told" role="alert">' + MARK + '<p id="twice">' + TWICE + '</p></div><div class="acts" role="group" aria-labelledby="twice"><button type="button" class="cta" data-act="wait">Wait for Apple</button>' +
        '<a class="alt" data-sure' + (twice.startsWith('/pay?') ? ' href="' + esc(twice) + '">Pay on Whop' : ' data-out href="' + esc(twice) + '">Pay on Whop' + OUT) + '</a></div>' + links;
      return;
    }
    // Changing tabs updates the buttons without rebuilding the heading.
    const caption = T.sub.firstElementChild;
    if (neat() && caption && caption.textContent !== planCaption(p)) caption.textContent = planCaption(p);
    if (throughApple(p)) {
      if (offering() && observed !== turn && !asking) check();
      T.dock.innerHTML = note + '<div class="acts">' + (been ? '<a class="cta" data-login href="' + LOGIN + '">I paid, sign me in</a>' + buys('alt') : buys('cta')) + (neat() ? terms + plus + '</div>' : plus + '</div>' + terms) + foot;       // back from Whop: the sign-in on top, Apple's button under it
      return;
    }
    const other = D.plans.find(x => x.key === 'monthly' && APPLE.includes(x.key)) || D.plans.find(x => APPLE.includes(x.key));
    const lead = been || !other ? '' : sells ? '<button type="button" class="have" data-act="plan" data-id="' + other.key + '">Or <b>' + esc(other.label) + ' through Apple' + (other.price ? ' for ' + esc(other.price) : '') + '</b></button>' :
      late && apple() && !paying() ? '<button type="button" class="have" data-act="apple">Or <b>Prop Grader alone, through Apple</b></button>' : '';
    T.dock.innerHTML = note + '<div class="acts">' + (been ? '<a class="cta" data-login href="' + LOGIN + '">I paid, sign me in</a>' + (sells ? plus : whop('alt')) : D.pay ? '<a class="cta" href="' + here + '">Pay here in the app</a>' +
      '<a class="have" data-out href="' + esc(Last.checkout(p)) + '">Suggested: <b>pay on Whop in your browser</b>' + OUT + '</a>' : sells ? '<a class="cta two" data-out href="' + esc(Last.checkout(p)) + '">' + two(['Pay on Whop for ' + p.whop, 'In your browser, with the 1Time Esports plays']) + OUT + '</a>' : whop('cta')) +
      '</div>' + (!been ? lead : D.pay ? '<a class="have" href="' + here + '">Not yet? <b>Pay here in the app</b></a>' : '') +
      '<p class="fine">' + esc(p.whop || p.text) + '. ' + esc(p.terms) + '</p>' + foot;
  }
  // The available offers scroll as one page. Limit the fixed-height treatment
  // to transaction states where there is no plan to choose.
  function fit() {
    const {more, rails, F} = T;
    if (F.big || S.step !== T.LAST) return;
    const cards = neat();
    if (!cards) {
      const rows = [...more.querySelectorAll('.gets li')], blocks = [more.querySelector('.voice'), more.querySelector('.logos'), more.querySelector('.names')].filter(Boolean);
      for (let i = rows.length - 1 - (rows.length + 1) % 2; i >= 0; i -= 2) blocks.push(rows.slice(i, i + 2));
      [...more.children, ...blocks.flat()].forEach(e => { e.style.display = ''; });
      const full = () => [...more.children].reduce((sum, e) => sum + (e.offsetHeight ? e.offsetHeight + 6 : 0), 0) > more.clientHeight - parseFloat(getComputedStyle(more).paddingTop);
      for (const b of blocks) { if (!full()) break; [b].flat().forEach(e => { e.style.display = 'none'; }); }
    }
    [...rails.querySelectorAll(cards ? '.stop em' : '.stop span, .stop em'), ...T.dock.querySelectorAll('.two b, .plus b, .have[data-act]')].forEach(e => {
      e.style.fontSize = e.style.visibility = '';
      const button = e.closest('.two, .plus'), arrow = button && button.querySelector('svg'), room = button ? button.clientWidth - 20 - (arrow && arrow.clientWidth ? 30 : 0) : e.clientWidth - (e.tagName === 'BUTTON' ? 0 : 4);
      const ink = () => { const g = document.createRange(); g.selectNodeContents(e); return g.getBoundingClientRect().width; };
      if (ink() > room) e.style.fontSize = Math.max(11, Math.floor(parseFloat(getComputedStyle(e).fontSize) * room / ink() * 2) / 2) + 'px';
      if (e.tagName === 'EM' && ink() > room + 3) e.style.visibility = 'hidden';
    });
  }

  const pick = Last.acts.plan, line = Last.show, whole = Last.gives, MOVES = 'Line moves', due = () => page.dataset.account === 'apple-due', whopDue = () => page.dataset.account === 'due';       // no "alerts" beside Apple's plan: its members get no notifications
  Object.assign(Last, {
    gives() {
      if (due() || paid()) return ['Your plan through Apple is Prop Grader.', paid() ? 'Track your picks' : '', false, MOVES];
      if (!whopDue() && recentWhop()) return ['Sign in to verify your membership.', '', false, MOVES];
      if (neat()) return [planCaption(Last.plan()), '', false, MOVES];
      if (shown || held()) return ['The side, the chance and the letter.', 'Track your picks', false, MOVES];
      return [...whole().slice(0, 2), !apple()];
    },
    title() {
      if (paid()) return ['You’re in.', 'Open today’s board.'];
      if (due()) return ['Apple could not take', 'your last payment.'];
      if (whopDue()) return ['Your last payment', 'did not go through.'];
      if (recentWhop()) return ['Checkout complete.', ''];
      if (neat()) return ['Get today’s board.', ''];
      return [Object.keys(S.calls).length ? 'That was a replay.' : 'Player props, graded.', 'Get today’s board.'];
    },
    enter: 'Get today’s board',
    door, dock, tick, show: cards, modes: {door: rest}, pulls: {door: next},
    start(t) {
      T = t; ({S, D} = t); site.start(t);
      window.pgLineCompare?.(t);
      window.pgReplay?.(t);
      window.pgCover?.(t);
      t.previewOpened = () => busy?.abandon();
      window.pgAskTour?.(t);
      window.pgFlow?.(t);
      T.rails.addEventListener('keydown', planKeys);
      const mark = T.root.querySelector('#top .brand img')?.cloneNode(false);
      if (mark) {
        const name = document.createElement('div');
        name.className = 'prohead';
        name.append(mark, 'Prop Grader');
        T.root.querySelector('#top').append(name);
      }
      words = [T.h1.innerHTML, T.sub.innerHTML, T.dock.innerHTML];
      if (restores()) {
        page.dataset.restore = '';
        if (whopDue()) $('in').querySelector('[data-act="restore"]').textContent = RESTORE_AFTER_SIGN_OUT;
      }
      D.plans.forEach(p => { p.whop = p.text; p.asks = p.price; });
      if (direct()) window.pgPurchase = purchase;
      if (D.listed && APPLE.every(k => D.listed[k] || !D.plans.some(p => p.key === k))) { asks(D.listed); listed = true; }
      if ((!T.saved || listed && !S.out) && apple() && !APPLE.includes(S.plan)) S.plan = (D.plans.find(p => APPLE.includes(p.key)) || Last.plan()).key;      // it opens on a plan with Apple's button
      tags();
      quote(); [10, 25, 60].forEach(s => setTimeout(quote, s * 1000));     // the offer waits for the answer: no price from the App Store, no offer
      const code = (/^\?signin_error=([a-z_]+)$/.exec(location.search) || [])[1], say = Object.prototype.hasOwnProperty.call(NOTE, code) ? NOTE[code] : null;
      if (!T.saved) S.in = 'account' in page.dataset || known() || Boolean(code);
      if (S.in && say && !('account' in page.dataset)) $('note').innerHTML = MARK + '<div><b>' + say[0] + '</b><p>' + say[1] + '</p></div>';
      T.field.insertAdjacentHTML('beforeend', '<div class="vd"><div></div></div><button type="button" class="again" data-act="again" aria-label="Show the next prop"></button>');
      T.F.rider = T.field.querySelector('.vd');
    T.field.addEventListener('pointerdown', () => { if (S.step < 0) touched = true; });
      T.who.addEventListener('focusin', () => { if (S.step < 0) touched = true; });
      T.field.addEventListener('focusin', () => { if (S.step < 0) touched = true; });
      new ResizeObserver(fit).observe(T.more);
      opening = !T.saved && !T.calm && !S.in;
      T.root.addEventListener('click', e => {
        // A slow checkout or support link may leave the tour onscreen past the Apple grace period.
        if (e.target.closest('a[href]')) busy?.abandon();
        // A restored page can still have the old link under the user's finger.
        if (e.target.closest('a[data-out], a[href^="/pay?"]') && recentWhop()) {
          e.preventDefault();
          if (S.step === T.LAST) dock();
          return;
        }
        const whop = open() && e.target.closest('a[data-out], a[href^="/pay?"]');
        if (whop && T.dock.contains(whop) && !('sure' in whop.dataset)) {
          e.preventDefault(); tick('light');
          quiet(); twice = whop.getAttribute('href'); dock();
          T.speak(TWICE); T.dock.querySelector('[data-act=wait]')?.focus({preventScroll: true});
          return;
        }
        if (whop) twice = '';
        const a = e.target.closest('a[data-login], a[data-out]');
        if (!a) return;
        tick('light');
        if ('out' in a.dataset) { S.out = Last.plan().key; T.store(); stopStaleTap(); } else { e.preventDefault(); openIn(); }       // kept with the page: the phone may close it while the browser is in front
      });
      const back = () => {
        if (!document.hidden && $('opened')) return look();
        // Whop can return before the duplicate-tap guard expires. Recheck the
        // account immediately, but keep a sign-in still waiting for the server.
        if (!document.hidden && entering?.sent) cancelSignIn();
        returned();
        if (!document.hidden) quote();
        if (!document.hidden && S.step === T.LAST && (S.out || apple() || D.pay || drawn !== neat())) dock();
      };
      document.addEventListener('visibilitychange', back);
      addEventListener('pagehide', interrupt);
      addEventListener('offline', stopStatus);
      addEventListener('online', look);
      addEventListener('pageshow', e => { if (e.persisted) back(); });       // from our pay page, which this same view shows
      $('whop').addEventListener('click', e => { e.preventDefault(); tick('light'); signIn($('whop')); });
      addEventListener('pointerdown', forget, true); addEventListener('pointerdown', touch, true);
      addEventListener('keydown', e => { if (e.key === 'Escape' && S.in) leave(); });
      if ('account' in page.dataset) {                     // they may be paying right now: the board opens as soon as Whop says so (today's gate does the same)
        const ask = () => {
          if (busy || document.hidden || !('account' in page.dataset)) return;
          if (offering()) return check();
          readStatus(null);
        };
        setInterval(ask, 20000); document.addEventListener('visibilitychange', ask);
        addEventListener('pageshow', e => { if (e.persisted) ask(); });
        addEventListener('online', ask);
      }
    },
    shown(quiet) {
      stopStaleTap();
      if (!ready || S.in !== (page.dataset.open === 'in')) slide(Boolean(quiet));
      ready = true;
      if (S.step !== T.LAST) {
        twice = '';
        if (beforeSheet() && directTap.attempt) { directTap.left = true; T.rails.inert = false; }
        T.root.removeAttribute('data-neat');
      }
      Last.afterScene();
      if (S.step >= 0) calmDown();
    },
    back(was) {                                            // only the sign-in screen came or went: the page under it stays as it is
      if (beforeSheet() && was.step === T.LAST && !was.in && (S.in || S.step !== T.LAST)) {
        if (!directTap.attempt) { // A same-document swipe is invisible to the old native page ticket.
          Object.assign(S, was);
          history.pushState({pgTour: {...S}, inside: true}, '');
          return true;
        }
        directTap.left = true;
      }
      if (was.in === S.in || was.step !== S.step) return false;
      slide(!mine); mine = false;
      if (!S.in && from && from.isConnected) from.focus({preventScroll: true});
      return true;
    },
    beside: () => T.HERO.days && window.top === window && shell('propGraderResearch') ? '<button type="button" class="alt" data-act="lab">Line Lab</button>' : ''});
  Object.assign(Last.acts, {
    players() {
      S.players = true; S.door = 0; touched = false; rounds = 0; opening = !T.calm;
      T.store(); T.show();
      T.root.querySelector('.back-poster').focus({preventScroll: true});
    },
    start() { tick('light'); if (S.in) away(0); else T.go(0); },
    offers() { tick('light'); away(T.LAST, true); },
    again: next, leave,
    lab(_, b, e) {                                         // the app's own native Line Lab, with this very line and its ten games in it
      const {HERO, F, one, appName} = T;
      if (!e.isTrusted) return;
      tick('light');
      if (!send('propGraderResearch', {action: 'lab', study: {title: HERO.name + ' · ' + HERO.stat, subtitle: appName(F.app) + ' ' + one(F.line) + ' · ' + HERO.team + ' vs ' + HERO.opp, target: F.line,
        samples: HERO.vals.map((value, i) => ({label: 'Game ' + (i + 1), value})), historyNote: 'Replay'}})) b.remove();
    },
    plan(id) { if (!(phase in SAYS)) quiet(); pick(id); },
    apple(_, b, e) { if (e.isTrusted) buy('subscribe', b); },
    wait() { tick('light'); quiet(); mute = open(); dock(); },
    ask(_, b, e) { if (e.isTrusted) buy('subscribe', b); },
    restore(_, b, e) {
      if (!e.isTrusted || b.hasAttribute('aria-disabled')) return;
      if (whopDue()) {
        // The app requires a signed-out session for Apple Restore. Only a navigation resets its sign-in state.
        if (!restores() || busy || ordering()) return;
        cancelSignIn();
        if (window.confirm('Sign out on this phone? This won’t cancel your Whop membership. To restore Apple purchases, choose Restore purchases on the sign-in screen.')) location.assign('/auth/logout');
        return;
      }
      buy('restore', b);
      if (!b.closest('#opened')) return;                   // the app may still be at it, and then a tap on this gets no answer from it: the button gives one
      const said = b.textContent;
      b.setAttribute('aria-disabled', 'true'); b.textContent = 'One moment';
      setTimeout(() => { b.removeAttribute('aria-disabled'); b.textContent = said; }, 4000);
    },
    manage(_, b, e) { if (e.isTrusted && !send('pgPurchase', {action: 'manage'})) b.remove(); }});
  window.pgPrices = prices;
})();
