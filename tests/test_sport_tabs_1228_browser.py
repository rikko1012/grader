"""Phone sports strip in WebKit with the real UI and local-only inventory."""
import re
import time
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_board_first_1222 import board_of, line, stamp
from tests.test_ui_v3_board_browser import ROW

GAMES = ('nba', 'nfl', 'soccer', 'cbb', 'cfb', 'nhl', 'cs2', 'dota')
STRIP = '#hub-sports'
SHEET = 'dialog[open] .rx-sports-menu [data-rx=chooseSport]'


@pytest.fixture
def slate(phone, monkeypatch):  # noqa: F811
    monkeypatch.setenv('SCOUT_BOARD_FIRST', '0')
    monkeypatch.setenv('SCOUT_MY_SPORTS', '1')
    now = time.time()
    data = {s: [line(i, now, s)] for i, s in enumerate(GAMES, 1)}

    def serve(route):
        url = urlsplit(route.request.url)
        key = url.path.rsplit('/', 1)[-1]
        sport = parse_qs(url.query).get('sport', ['cs2'])[0]
        if key == 'me':
            me = route.fetch().json()
            me['sports'] = dict.fromkeys(data, True)
            me['features']['new_sports'] = {s: s.upper() for s in ('cbb', 'cfb', 'nhl')}
            return route.fulfill(json=me)
        if key == 'sport-lines' and sport in data:
            return route.fulfill(json={'sport': sport, 'books': ['underdog'] if data[sport] else []})
        if key == 'board' and sport in data:
            return route.fulfill(content_type='application/json', body=board_of(data[sport], sport, board_at=stamp(now)))
        route.fallback()

    def launch(sport='nhl', width=320):
        def setup(p):
            p.route(re.compile(r'/api/upgrade/(?:me|board|sport-lines)(?:[?]|$)'), serve)
        p = phone(path='/#/board?sport=' + sport, w=width, h=844, setup=setup, wait=None)
        p.locator(ROW if data[sport] else '#hub-empty .h-empty-title').first.wait_for()
        p.wait_for_selector('#hub-sports[aria-busy=false] [aria-pressed=true]')
        return p
    return launch, data


# The strip fades 8 px on the left, 14 on the right. Check the label, the
# whole button and its actual tap target. Page overflow alone misses clipping.
POSITION = """() => {
  const bar = document.querySelector('#hub-sports'), on = bar.querySelector('[aria-pressed=true]');
  if (!on || !on.getClientRects().length) return null;
  const range = document.createRange();
  range.selectNodeContents(on.firstChild);
  const r = range.getBoundingClientRect(), b = on.getBoundingClientRect(), strip = bar.getBoundingClientRect();
  const hit = document.elementFromPoint(b.left + b.width/2, b.top + b.height/2);
  const clear = bar.classList.contains('h-sports-mine') || (r.left >= strip.left+7 && r.right <= strip.right-13);
  return {id:on.dataset.id, left:b.left-strip.left, right:strip.right-b.right, clear, tap:on.contains(hit),
          fits:b.width>0 && b.left>=strip.left-1 && b.right<=strip.right+1 && clear && on.contains(hit)};
}"""


def selected(p, sport):
    p.wait_for_function("s => {const x = (" + POSITION + ")(); return x?.id === s && x.fits}", arg=sport)
    assert not p.errors


@pytest.mark.parametrize('sport', ['nhl', 'cbb'])
def test_selected_label_visible_on_first_narrow_paint(slate, sport):
    launch, _ = slate
    p = launch(sport, 390)
    selected(p, sport)
    # Measure in the first width-change delivery. The next frame can be
    # delayed while WebKit finishes building the rest of a large board.
    p.evaluate("""() => {
      const bar = document.querySelector('#hub-sports'), old = bar.clientWidth;
      const observer = new ResizeObserver(() => {
        if (bar.clientWidth >= old) return;
        observer.disconnect();
        queueMicrotask(() => {window.firstNarrow = (""" + POSITION + """)()});
      });
      observer.observe(bar);
    }""")
    p.set_viewport_size({'width': 320, 'height': 844})
    p.wait_for_function('window.firstNarrow')
    first = p.evaluate('window.firstNarrow')
    assert first['id'] == sport and first['fits'], first
    for width in (390, 812, 320):
        p.set_viewport_size({'width': width, 'height': 844})
        selected(p, sport)


def choose(p, name):
    p.locator('.rx-sport-list').tap()
    ids = p.locator(SHEET).evaluate_all("nodes => nodes.map(b => b.dataset.rid)")
    assert sorted(ids) == sorted(('all', *GAMES))
    p.locator(f'{SHEET}[data-rid="{name}"]').tap()
    selected(p, name)
    p.locator(f'{ROW}[data-record^="{name}|"]').first.wait_for()


def refresh(p, sport):
    with p.expect_response('**/api/upgrade/board?sport=' + sport + '*'):
        p.locator('#u-hub .h-refresh').first.dispatch_event('click')
    p.locator('#u-hub .h-refresh[aria-busy=false]').first.wait_for(state='attached')


def test_startup_taps_refresh_and_member_scroll(slate):
    launch, data = slate
    p = launch()
    selected(p, 'nhl')
    p.locator('#hub-sports [data-id=cfb]').tap()
    selected(p, 'cfb')
    for name in ('dota', 'nba', 'nhl'):
        choose(p, name)
    data['nhl'].append(line(100, time.time(), 'nhl'))
    refresh(p, 'nhl')
    p.locator(ROW).nth(1).wait_for()
    selected(p, 'nhl')
    # A manual swipe to the start stays put across a count-only refresh.
    p.locator(STRIP).evaluate('bar => bar.scrollLeft = 0')
    data['nhl'].pop()
    refresh(p, 'nhl')
    p.locator(ROW).nth(1).wait_for(state='detached')
    assert p.locator(STRIP).evaluate('bar => bar.scrollLeft') == 0
    p.locator('#hub-sports [data-id=all]').tap()
    selected(p, 'all')
    assert not p.errors


def test_clipped_sport_labels_are_quiet_and_swipe_back_into_use(slate):
    launch, _ = slate
    p = launch('nhl', 390)
    selected(p, 'nhl')
    # Leave half of NBA at the left edge. A partial label must not take
    # taps, and its space must still be there when the user swipes back.
    tab = p.locator(STRIP + ' [data-id=nba]')
    tab.evaluate("""el => {
      const bar = el.parentElement, box = el.getBoundingClientRect();
      bar.scrollLeft += box.left - bar.getBoundingClientRect().left + box.width / 2;
    }""")
    p.wait_for_function("""() => {
      const el = document.querySelector('#hub-sports [data-id=nba]');
      const s = getComputedStyle(el);
      return s.opacity === '0' && s.pointerEvents === 'none' && el.offsetWidth > 0;
    }""")
    p.locator(STRIP).evaluate('bar => bar.scrollLeft = 0')
    p.wait_for_function("""() => {
      const s = getComputedStyle(document.querySelector('#hub-sports [data-id=nba]'));
      return s.opacity === '1' && s.pointerEvents !== 'none';
    }""")
    tab.tap()
    selected(p, 'nba')


def test_favorites_leave_hidden_sports_available_in_picker(slate):
    launch, _ = slate
    p = launch()
    selected(p, 'nhl')
    p.locator('.rx-sport-list').tap()
    p.locator('dialog[open] .my-open').tap()
    for s in ('nba', 'nfl', 'nhl'):
        p.locator(f'dialog.my-sheet [data-my=pick][data-id="{s}"]').tap()
    p.locator('dialog.my-sheet [data-my=save]').tap()
    p.locator('#hub-sports.h-sports-mine').wait_for()
    assert p.locator('#hub-sports [data-id=dota]').is_hidden()
    choose(p, 'dota')
    choose(p, 'cs2')
    p.set_viewport_size({'width': 390, 'height': 844})
    selected(p, 'cs2')


def test_empty_selected_sport_recovers_in_place(slate):
    launch, data = slate
    nhl = data['nhl']
    data['nhl'] = []
    p = launch()
    selected(p, 'nhl')
    assert 'No NHL lines right now' in p.locator('#hub-empty').inner_text()
    data['nhl'] = nhl
    refresh(p, 'nhl')
    p.locator(f'{ROW}[data-record^="nhl|"]').first.wait_for()
    selected(p, 'nhl')
    assert p.locator('#hub-empty').is_hidden()
    assert p.locator('.rx-sport-list').get_attribute('aria-label') == 'Choose a sport, 8 sports with lines'


def test_empty_current_sport_is_listed_but_not_counted_as_having_lines(slate):
    launch, data = slate
    data['nhl'] = []
    p = launch()
    selected(p, 'nhl')
    picker = p.locator('.rx-sport-list')
    assert picker.inner_text().strip() == '7 sports'
    assert picker.get_attribute('aria-label') == 'Choose a sport, 7 sports with lines'
    picker.tap()
    option = p.locator(SHEET + '[data-rid=nhl]')
    assert option.get_attribute('aria-pressed') == 'true'
    assert 'No lines' in option.inner_text()
    assert '7 sports with lines' in p.locator('dialog[open] .rx-sports-menu p').inner_text()
    p.locator(SHEET + '[data-rid=all]').tap()
    selected(p, 'all')
    p.locator(ROW).first.wait_for()
    assert p.locator('#hub-sports [data-id=nhl]').count() == 0


@pytest.mark.parametrize('resolution', ['empty', 'unavailable', 'chosen', 'disabled', 'recheck filled', 'recheck empty', 'recheck shared'])
def test_explicit_link_waits_for_approved_sport_and_respects_a_tap(phone, monkeypatch, resolution):  # noqa: F811
    monkeypatch.setenv('SCOUT_BOARD_FIRST', '0')
    now = time.time()
    calls = []
    again = resolution.startswith('recheck')          # listed nothing minutes ago and read again behind /me: not pending, but named

    def setup(p):
        # Use a controlled discovery turn. The initial speculative board
        # request cannot create a new league or authorize a selection.
        p.add_init_script("""const schedule = window.setTimeout;
          window.setTimeout = (fn, ms, ...args) => {
            if (ms === 4100 && !window.discover) {window.discover = fn; return -501;}
            return schedule(fn, ms, ...args);
          };""")

        def serve(route):
            url = urlsplit(route.request.url)
            key = url.path.rsplit('/', 1)[-1]
            sport = parse_qs(url.query).get('sport', ['cs2'])[0]
            if key == 'me':
                calls.append(key)
                me = route.fetch().json()
                ready = len(calls) > 1
                allow = ready and resolution not in ('unavailable', 'recheck empty', 'recheck shared')
                me['sports'] = {'nba': True, 'nfl': True, 'mlb': allow}
                me['features'].update(sport_discovery=True, discovery_pending=not ready and resolution != 'disabled' and not again,
                                      new_sports={'mlb': 'MLB'} if allow else {}, **({'sport_recheck': ['mlb']} if again and not allow else {}))
                return route.fulfill(json=me)
            if key == 'sport-lines':
                return route.fulfill(json={'sport': sport, 'books': [] if sport == 'mlb' else ['underdog']})
            data = [] if sport == 'mlb' else [line(1, now, sport)]
            return route.fulfill(content_type='application/json', body=board_of(data, sport, board_at=stamp(now)))

        p.route(re.compile(r'/api/upgrade/(?:me|board|sport-lines)(?:[?]|$)'), serve)

    shared = resolution == 'recheck shared'
    p = phone(path='/?sport=mlb&player=made-up&stat=hits&period=full&book=underdog&line=1.5' if shared else '/#/board?sport=mlb&view=props', w=320, h=844, setup=setup)
    selected(p, 'all')
    assert p.locator('#hub-sports [data-id=mlb]').count() == 0
    if resolution == 'disabled':
        assert 'MLB is unavailable' in p.locator('#u-toast').text_content()
        assert p.evaluate('location.hash') == '#/board?sport=all&view=props'
        assert len(calls) == 1 and not p.errors
        return
    assert shared or 'Checking MLB' in p.locator('#u-toast').text_content()
    if resolution == 'chosen':
        p.locator('#hub-sports [data-id=nfl]').tap()
        selected(p, 'nfl')
    with p.expect_response('**/api/upgrade/me'):
        p.evaluate("() => { const now = Date.now; Date.now = () => now() + 5000; window.discover(); }")
    if resolution in ('empty', 'recheck filled'):
        p.locator('#hub-empty .h-empty-title').filter(has_text='No MLB lines right now').wait_for()
        selected(p, 'mlb')
        assert p.locator('.rx-sport-list').inner_text().strip() == '2 sports'
        assert 'sport=mlb' in p.url
    elif shared:
        p.wait_for_function("/This prop is no longer on the board. The board shows the current lines/.test(document.getElementById('u-toast')?.textContent||'')")
        selected(p, 'all')
    elif resolution in ('unavailable', 'recheck empty'):
        p.wait_for_function("location.hash === '#/board?sport=all&view=props'")
        assert 'MLB is unavailable' in p.locator('#u-toast').text_content()
        assert p.locator('#hub-sports [data-id=mlb]').count() == 0
        selected(p, 'all')
    else:
        selected(p, 'nfl')
    assert len(calls) == 2 and not p.errors
