"""An accepted single-line link must never outlive the game on a phone.

Use the member UI, local fixtures and a controlled acknowledgement. No book
is contacted, and the scheduled record intentionally survives the cutoff.
"""
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler

import pytest

import server
from tests.test_app_frame_1222_browser import APP, SAFARI, webkit  # noqa: F401
from tests.test_cards_1223_browser import record
from tests.test_edge_1224_browser import phone  # noqa: F401
from tests.test_upgrade_browser import env  # noqa: F401

ROW = '#hub-rows [data-record="nba|underdog|o11"]'
OTHER = '#hub-rows [data-record="nba|prizepicks|o12"]'
OPEN = '#hub-detail [data-hub=open-line]'
MODAL = '#u-book-line[open]'
URL = 'https://app.underdogsports.com/pick-em/higher-lower/all/home'


def board(phone, monkeypatch, ua=APP, earlier_lock=False, closed=False, delay_card=False):
    monkeypatch.setattr(server, 'PP_OPEN_LINK', True)
    monkeypatch.setenv('SCOUT_BOARD_FIRST', '0')
    monkeypatch.setenv('SCOUT_BOOKS_ON_CARDS', '0')
    start = datetime.now(timezone.utc).replace(microsecond=0)
    end, later = start + timedelta(seconds=60), start + timedelta(seconds=120)
    device = timedelta(minutes=7)
    clock = [end if closed else start]
    monkeypatch.setattr(BaseHTTPRequestHandler, 'date_time_string',
                        lambda self, timestamp=None: format_datetime(clock[0], usegmt=True))
    target = record(11, "Early Guard", app='underdog',
                    event=dict(start_utc=(later if earlier_lock else end).isoformat(),
                               lock_utc=(end if earlier_lock else later).isoformat()))
    other = record(12, "Later Guard", event=dict(id="next"))
    monkeypatch.setattr("tests.test_cards_1223_browser.board", lambda: [target, other])
    calls = []

    def setup(p):
        p.clock.set_fixed_time(clock[0] + device)
        # The device and server clocks advance together only on lock().
        # Keep elapsed time in that same fixture, including the seven
        # minute device skew and the original Date on a late reply.
        p.add_init_script("""
            const lineClockOrigin = Date.now();
            Object.defineProperty(performance, 'now', {
                configurable: true, value: () => Date.now() - lineClockOrigin
            });
        """)
        p.add_init_script("Object.defineProperty(navigator, 'connection', {value:{saveData:true}})")
        p.route('**/api/upgrade/line?*', lambda r: calls.append(r) if delay_card else
                r.fulfill(json=dict(record=target, history={}, books=[])))
        p.route('**/api/upgrade/book-line', lambda r: calls.append(r))

    p = phone((ua, 390, 844), setup=setup, wait=None)
    p.locator(OTHER).wait_for()
    if not closed:
        p.locator(ROW + ' .h-player').tap()
        p.locator(OPEN).wait_for()
        add = p.locator('#hub-detail [data-hub=detail-add]')
        if delay_card:
            # The reply is held by the test. An early Add must stay impossible.
            assert add.is_disabled()
        else:
            # The book link can paint before the line request finishes.
            # Wait for the confirmed state, including on a slow WebKit runner.
            from playwright.sync_api import expect
            expect(add).to_be_enabled(timeout=3000)
    assert p.evaluate('scoutNow()') == int(clock[0].timestamp() * 1000)

    def lock():
        clock[0] = end
        p.clock.set_fixed_time(end + device)
        assert p.evaluate('scoutNow()') == int(end.timestamp() * 1000)

    def answer():
        # The reply was sent while the line was live. Delivery can be delayed.
        with p.expect_response('**/api/upgrade/line?*' if delay_card else '**/api/upgrade/book-line'):
            payload = dict(record=target, history={}, books=[]) if delay_card else {'url': URL}
            calls[-1].fulfill(json=payload, headers={'Date': format_datetime(start, usegmt=True)})

    return p, calls, lock, answer


def test_first_paint_skips_a_started_game_even_if_scheduled_and_ok(phone, monkeypatch):  # noqa: F811
    p, calls, _, _ = board(phone, monkeypatch, closed=True)
    assert p.locator(ROW).count() == 0 and not calls and not p.errors


def test_card_cannot_post_or_add_at_start_before_the_next_paint(phone, monkeypatch):  # noqa: F811
    p, calls, lock, _ = board(phone, monkeypatch)
    lock()
    p.evaluate("""() => {document.querySelector('#hub-detail [data-hub=detail-add]').click();
                         document.querySelector('#hub-detail [data-hub=open-line]')?.click()}""")
    p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    p.locator(ROW).wait_for(state='detached')
    assert p.locator('#hub-card').is_hidden()
    assert p.locator(OTHER).is_visible()
    assert '0' in p.locator('.sc-v3-tabs [data-v3-nav=slips]').inner_text()
    assert not calls and not p.errors


def test_pending_link_cannot_reopen_a_locked_card_after_cached_return(phone, monkeypatch):  # noqa: F811
    p, calls, lock, answer = board(phone, monkeypatch, earlier_lock=True)
    with p.expect_request('**/api/upgrade/book-line'):
        p.locator(OPEN).tap()
    lock()
    p.evaluate("window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}))")
    p.locator(ROW).wait_for(state='detached')
    assert p.locator('#hub-card').is_hidden()
    answer()
    p.wait_for_function("document.querySelector('#u-book-line[open]') || /closed/.test(document.querySelector('#u-toast').innerText)")
    assert p.locator(MODAL).count() == 0 and p.locator(ROW).count() == 0
    assert p.evaluate('scoutNow()') == p.evaluate('Date.now() - 420000')
    assert p.locator(OTHER).is_visible() and len(calls) == 1 and not p.errors


def test_delayed_player_response_cannot_rewind_the_board_clock(phone, monkeypatch):  # noqa: F811
    p, calls, lock, answer = board(phone, monkeypatch, delay_card=True)
    lock()
    at = p.evaluate('scoutNow()')
    answer()
    p.locator('#hub-card').wait_for(state='hidden')
    assert p.evaluate('scoutNow()') == at
    p.evaluate("window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}))")
    p.locator(ROW).wait_for(state='detached')
    assert p.locator(OTHER).is_visible() and len(calls) == 1 and not p.errors


@pytest.mark.parametrize('wake', ['restore', 'copy', 'follow'])
def test_open_link_and_copy_expire_without_a_new_board(phone, monkeypatch, wake):  # noqa: F811
    p, calls, lock, answer = board(phone, monkeypatch, ua=SAFARI)
    with p.expect_request('**/api/upgrade/book-line'):
        p.locator(OPEN).tap()
    answer()
    link = p.locator(MODAL + ' a')
    link.wait_for()
    assert link.get_attribute('href') == URL
    lock()
    if wake == 'restore':
        p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    elif wake == 'copy':
        p.evaluate("""() => {
          Object.defineProperty(navigator,'clipboard',{value:{writeText:async()=>{window.copied=true}}});
          document.querySelector('#u-book-line .u-btn:is(button)').click();
        }""")
        assert not p.evaluate('!!window.copied')
    else:
        # Observe the click before preventing any possible external navigation.
        assert link.evaluate("""a => {
          let followed = false;
          a.addEventListener('click', e => {followed = true; e.preventDefault()});
          a.click(); return !followed;
        }""")
    assert p.locator(MODAL).count() == 0 and not p.locator('#u-book-line a[href]').count()
    assert len(calls) == 1 and not p.errors


@pytest.mark.parametrize('ua', [APP, SAFARI], ids=['app', 'safari'])
def test_only_a_live_confirmed_line_enables_add(phone, monkeypatch, ua):  # noqa: F811
    from playwright.sync_api import expect

    p, calls, lock, answer = board(phone, monkeypatch, ua=ua, delay_card=True)
    add = p.locator('#hub-detail [data-hub=detail-add]')
    assert len(calls) == 1 and add.is_disabled()
    answer()
    expect(add).to_be_enabled(timeout=3000)
    assert len(calls) == 1 and not p.errors
    lock()
    p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    p.locator(ROW).wait_for(state='detached')
    assert p.locator('#hub-card').is_hidden() and not p.errors
