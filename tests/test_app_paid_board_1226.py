"""The in-app board must still open if the first membership reply never finishes."""

import pytest

from tests.test_app_checkout_1225 import inactive_apple_account, pause_reply, paused_checkout
from tests.test_app_journey_1225 import (BOARD, QUICK, bought, cookie, kit, phone, plan, say, sells, site, tapped, whop)  # noqa: F401
from tests.test_upgrade_gate import env  # noqa: F401


@pytest.mark.parametrize('where', ['connection', 'body'])
def test_paid_board_retries_a_hung_check_with_no_second_order(plan, where):
    p = plan(once=QUICK)
    tapped(p)
    calls, logout = [], []
    p.on('request', lambda req: logout.append(True) if '/auth/logout' in req.url else None)

    def check(r):
        calls.append(r)
        if len(calls) > 1 or where == 'body':
            r.fulfill(content_type='application/json', body='{"member":true}')
        # Otherwise neither headers nor a body will arrive for this request.

    p.route('**/auth/me', check)
    # Keep the signal on the real fetch. Also simulate headers arriving, then a
    # JSON body that never settles even after the network has been cancelled.
    p.evaluate("""where => {
      const oldFetch = window.fetch;
      let first;
      window.fetch = async (path, opts) => {
        if(path !== '/auth/me') return oldFetch(path, opts);
        if(first === undefined) {
          first = opts.signal || null;
          const r = await oldFetch(path, opts);
          return where === 'body' ? {ok:true, json:()=>new Promise(()=>{})} : r;
        }
        sessionStorage.setItem('order', JSON.stringify({
          aborted:first?.aborted === true,
          orders:__sent.filter(([n,m]) => n === 'buy' && m.action !== 'prices').map(([,m]) => m.action)
        }));
        return oldFetch(path, opts);
      };
    }""", where)
    with p.expect_event('load', timeout=6500):
        say(p, 'opening')
    assert p.url.endswith(BOARD) and not p.locator('#opened').count()
    assert p.evaluate("JSON.parse(sessionStorage.getItem('order'))") == {'aborted': True, 'orders': ['subscribe']}
    assert len(calls) == 2 and not logout and not p.context.away


def test_leave_and_resume_drops_old_membership_even_if_it_eventually_answers(plan):
    p = plan(once=QUICK)
    tapped(p)
    p.evaluate("""() => {
      const original = window.fetch;
      window.probes = [];
      window.fetch = (path, opts) => path !== '/auth/me' ? original(path, opts)
          : new Promise(done => probes.push({signal:opts.signal, send:(member, ok=true) => done({ok, json:async()=>({member})})}));
    }""")
    say(p, 'opening')
    p.wait_for_function('probes.length === 1')
    p.evaluate("""() => {
      Object.defineProperty(document, 'hidden', {value:true, configurable:true});
      document.dispatchEvent(new Event('visibilitychange'));
      window.dispatchEvent(new PageTransitionEvent('pagehide',{persisted:true}));
      probes[0].send(true);
    }""")
    assert p.evaluate('probes[0].signal.aborted')
    p.wait_for_timeout(650)
    assert p.evaluate('probes.length') == 1 and p.locator('#opened .cta').is_visible()
    p.evaluate("""() => {
      delete document.hidden;
      window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}));
      document.dispatchEvent(new Event('visibilitychange'));
    }""")
    p.wait_for_function('probes.length >= 2')
    # Some phones report both events on the same return. Issue just one check.
    assert p.evaluate('probes.length') == 2 and not p.evaluate('probes[1].signal.aborted')
    p.evaluate('probes[1].send(true,false)')
    p.wait_for_function('probes.length === 3')
    assert p.locator('#opened .cta').is_enabled()
    assert [m['action'] for m in bought(p)] == ['subscribe']
    with p.expect_event('load'):
        p.evaluate('probes[2].send(true)')
    assert p.url.endswith(BOARD) and not p.context.away


def test_stale_response_cannot_open_a_different_session_after_failure(plan):
    p = plan(once=QUICK)
    tapped(p)
    p.evaluate("""() => {
      const real = window.fetch;
      window.fetch = (path, opts) => path !== '/auth/me' ? real(path, opts) :
        new Promise(done => {
          window.probe = opts.signal;
          window.finish = () => done({ok:true,json:async()=>({member:true})});
        });
    }""")
    say(p, 'opening')
    p.wait_for_function('window.finish !== undefined')
    say(p, 'failed', 'Apple access has not connected yet.')
    assert p.evaluate('probe.aborted')
    p.evaluate('finish()')
    p.wait_for_timeout(800)
    assert not p.url.endswith(BOARD) and not p.locator('#opened').count()
    assert p.locator('#dock .cta').inner_text() == 'Open my board'
    assert [m['action'] for m in bought(p)] == ['subscribe'] and not p.context.away


def test_paid_session_rechecks_on_reconnect_and_rejects_unverified_replies(plan):
    p = plan(once=QUICK)
    tapped(p)
    p.evaluate("""() => {
      const original = window.fetch;
      window.probes = [];
      window.fetch = (path, opts) => path !== '/auth/me' ? original(path, opts)
          : new Promise(done => probes.push({signal:opts.signal, send:(member, redirected=false) =>
            done({ok:true, redirected, json:async()=>({member})})}));
    }""")
    say(p, 'opening')
    p.wait_for_function('probes.length === 1')
    p.evaluate("dispatchEvent(new Event('offline'))")
    assert p.evaluate("probes[0].signal.aborted")
    assert p.locator('#opened .cta').is_enabled()
    p.evaluate("""() => {
      dispatchEvent(new Event('online'));
      dispatchEvent(new Event('online'));
      probes[1].send(true,true);
    }""")
    p.wait_for_function("probes.length === 3")
    p.evaluate("probes[2].send('false')")
    p.wait_for_function("probes.length === 4")
    assert p.locator('#opened .cta').is_visible() and [m['action'] for m in bought(p)] == ['subscribe']
    with p.expect_event('load'):
        p.evaluate('probes[3].send(true)')
    assert p.url.endswith(BOARD) and not p.context.away


@pytest.mark.parametrize("change_plan", [False, True])
def test_price_redraw_does_not_drop_restore_but_moving_away_does(phone, sells, whop, change_plan):
    import whop_auth
    session = cookie(False, "user_restore_refresh")
    p = paused_checkout(phone, session)
    pause_reply(p, '/auth/apple/check')
    restore = p.locator('#dock [data-act=restore]')
    restore.tap()
    p.wait_for_function("typeof window.releaseReply === 'function'")
    p.clock.run_for(400)
    p.evaluate("pgPrices({monthly: '$16.99', yearly: '$169.99'})")
    assert restore.is_disabled() and restore.inner_text() == 'One moment'
    if change_plan:
        p.locator('[data-act=plan][data-id=yearly]').tap()
    p.clock.run_for(600)
    p.evaluate("releaseReply()")
    if change_plan:
        p.wait_for_load_state("networkidle")
        assert not bought(p) and not whop_auth.session_ended(session) and restore.is_enabled()
    else:
        p.wait_for_function("__sent.some(([n, m]) => n === 'buy' && m.action === 'restore')")
        assert [m['action'] for m in bought(p)] == ['restore']
        assert whop_auth.session_ended(session)
    assert not p.context.away


def test_fast_negative_reply_preserves_the_retry_delay_on_double_resume(phone, sells):
    p = paused_checkout(phone, None)
    tapped(p)
    p.evaluate("""() => {
      window.reads = 0;
      const old = window.fetch;
      window.fetch = (path, opts) => {
        if (path !== '/auth/me') return old(path,opts);
        reads++;
        return Promise.resolve(new Response('{"member":false}'));
      };
    }""")
    say(p, 'opening')
    p.clock.run_for(7000)
    p.evaluate("dispatchEvent(new PageTransitionEvent('pageshow', {persisted:true}))")
    p.clock.run_for(100)
    p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    p.clock.run_for(4800)
    assert p.evaluate("reads") == 1
    p.clock.run_for(150)
    assert p.evaluate("reads") == 2
    assert [m['action'] for m in bought(p)] == ['subscribe']


def test_background_membership_cannot_replace_the_apple_confirmation(phone, sells, monkeypatch):
    p = paused_checkout(phone, inactive_apple_account(monkeypatch))
    assert p.evaluate("document.documentElement.dataset.account") == 'apple-ended'
    p.evaluate("""() => {
      const get = window.fetch;
      window.pending = [];
      window.fetch = (path, opts) => path !== '/auth/me' ? get(path, opts) :
        new Promise(done => pending.push({signal:opts.signal, finish:()=>done(new Response('{"member":true}'))}));
      document.dispatchEvent(new Event('visibilitychange'));
    }""")
    assert p.evaluate("pending.length") == 1
    tapped(p)
    say(p, "confirm")
    assert p.evaluate("pending[0].signal.aborted")
    p.evaluate("pending[0].finish()")
    p.clock.run_for(21000)
    assert p.evaluate("pending.length") == 1
    assert p.locator('[data-on=confirm]').count() == 1
    assert [m['action'] for m in bought(p)] == ['subscribe']
    say(p, "cancelled")
    p.clock.run_for(20000)
    assert p.evaluate("pending.length") == 2
    assert not p.context.away


def test_sign_in_stops_idle_apple_checks_until_the_login_result(phone, sells, whop):
    p = paused_checkout(phone, cookie(False, "user_switch"))
    p.locator("#signin").tap()
    p.evaluate("""() => {
      const get = window.fetch;
      window.probes = [];
      window.fetch = (path,opts) => {
        if (!['/auth/me','/auth/apple/check'].includes(path)) return get(path, opts);
        return new Promise(done => probes.push({path, signal:opts.signal, done}));
      };
      document.dispatchEvent(new Event('visibilitychange'));
    }""")
    p.clock.run_for(300)
    assert p.evaluate("probes.map(p=>p.path)") == ["/auth/apple/check"]
    p.locator('#whop').tap()
    assert p.evaluate('probes[0].signal.aborted')
    p.evaluate('probes[0].done(new Response(\'{"member":true}\'))')
    p.clock.run_for(22000)
    assert p.evaluate('probes.filter(p=>p.path==="/auth/apple/check").length') == 1
    assert not bought(p) and not p.context.away


@pytest.mark.parametrize('event', ["document.dispatchEvent(new Event('visibilitychange'))",
                                   "dispatchEvent(new PageTransitionEvent('pageshow', {persisted:true}))"])
def test_completed_sign_in_returns_inside_the_duplicate_tap_guard(phone, site, event):
    make, show = phone
    ctx = make(session=cookie(False, 'user_quick_login'))
    ctx.clock.install()
    p = show(ctx)
    with p.expect_response("**/auth/login?*"):
        p.locator('#whop').tap()
    assert p.locator('#whop').get_attribute('aria-busy') == 'true'
    site.access['user_quick_login'] = True
    try:
        with p.expect_event('load'):
            p.evaluate(event)
        assert not p.locator('#in').count()
        # The signed-in board requests its own fonts after the local reload.
        assert [u for u in ctx.away if not u.startswith('https://fonts.googleapis.com/')] == [
            '/auth/login?next=%2F%23%2Fboard']
    finally:
        site.access.pop('user_quick_login', None)
