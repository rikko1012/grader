"""board-instant 1222, the three parts together and nothing standing in: the page head asks for the first page, board_first.py answers
it with the picture addresses, upgrade.js / upgrade-hub.js draw it, faces.js has the pictures in the rows, and the full board follows."""
import json
import time

import pytest

import board_first as bf
import server
from tests.test_ui_v3_faces_browser import flags, seed_pictures  # noqa: F401
from tests.test_upgrade_browser import env, sync_api  # noqa: F401
import whop_auth

PHONE = {"width": 402, "height": 874}
LOG = """(() => { const L = window.__log = [], t = () => Math.round(performance.now());
  const d = Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, 'src');
  Object.defineProperty(HTMLImageElement.prototype, 'src', {...d, set(v) { if (/^\\/img\\/p\\//.test(v)) L.push(['ask', t()]); d.set.call(this, v); }});
  document.addEventListener('scout-board-committed', e => e.detail.records && e.detail.records.size && L.push([e.detail.early ? 'early' : 'full', e.detail.sport]));
  new MutationObserver(l => { for (const m of l) if (m.target.id === 'hub-rows' && m.addedNodes.length) { const x = ['rows', -1]; L.push(x);
    Promise.resolve().then(() => { x[1] = document.querySelectorAll('#hub-rows .v3f-img.is-in').length; }); } }).observe(document, {childList: true, subtree: true}); })();"""
ROWS = """[...document.querySelectorAll('#hub-rows tr[data-record]')].map(r => [r.dataset.record, [...r.cells].map(c => c.innerText.replace(/\\s+/g, ' ').trim()).join(' | '),
  [...r.querySelectorAll('.v3f-img,.v3f-badge')].map(i => i.getAttribute('src'))])"""


@pytest.fixture(scope="module", params=["chromium", "webkit"])
def browser(request):
    with sync_api.sync_playwright() as pw:
        try:
            b = getattr(pw, request.param).launch()
        except sync_api.Error as e:
            pytest.skip(f"{request.param} missing: {e}")
        yield b
        b.close()


@pytest.fixture
def whole(env, monkeypatch, tmp_path):  # noqa: F811
    for k, v in (("SCOUT_UPGRADE", "1"), ("SCOUT_UI_V3", "1"), ("SPORTS_UI", "1"), ("UI_NEXT", "0"), ("SCOUT_CARD_LAYOUT", "3"), ("SCOUT_FAST_PAGES", "1")):
        monkeypatch.setenv(k, v)
    for k in ("SCOUT_HEAD_FIRST", "SCOUT_BOARD_FIRST", "SCOUT_FACES_FIRST", "SCOUT_SPORTS_IDLE"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(whop_auth, "cookie_valid", lambda v: bool(v and v.startswith("good-")))
    seed_pictures(monkeypatch, tmp_path)
    server._UPGRADE_MEMO.clear()
    bf.reset()
    yield env
    bf.reset()
    server._UPGRADE_MEMO.clear()


def wait_pack(sport):
    """Other members have the board open: its first page, pictures included, is in hand."""
    import img_index
    import workspace_api as wa
    img_index.index(server, sport)
    t0 = time.time()
    while time.time() - t0 < 20:
        e = bf.get(server, sport)
        if e and (json.loads(e["raw"])["first"].get("pics") or not bf.faces_on()):
            return json.loads(e["raw"])
        bf._SEEN.clear()
        wa._first_board(server, sport)
        time.sleep(.1)
    raise AssertionError(bf.STATS)


def opened(browser, env, path, hold=True):  # noqa: F811
    c = browser.new_context(viewport=PHONE, has_touch=True, device_scale_factor=2)
    c.add_cookies([{"name": whop_auth.COOKIE, "value": "good-whole", "url": env.url}])
    c.route("https://**/*", lambda r: r.abort())
    c.add_init_script("try{localStorage.setItem('scout-tour-v1','seen')}catch(e){}\n" + LOG)
    p = c.new_page()
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    p.held = []
    if hold:                                            # the big answer is late, as on a phone: what is on screen before it is the first page
        p.route("**/api/upgrade/board?sport=nba", lambda r: p.held.append(r))
    p.goto(env.url + path)
    return c, p


def test_the_first_page_with_its_faces_is_on_screen_before_the_full_board(browser, whole):
    doc = wait_pack("nba")
    assert doc["first"]["pics"]["p"]
    c, p = opened(browser, whole, "/#/board?sport=nba")
    try:
        p.wait_for_function("document.querySelectorAll('#hub-rows tr[data-record]').length", timeout=20000)
        p.wait_for_function("document.querySelectorAll('#hub-rows .v3f-img.is-in').length")
        log = p.evaluate("__log")
        assert p.held and ["early", "nba"] in log and ["full", "nba"] not in log
        names = [x[0] for x in log]
        assert names.index("ask") < names.index("rows")             # the pictures were asked for before a row was there
        p.wait_for_timeout(300)
        early = p.evaluate(ROWS)
        p.evaluate("document.querySelectorAll('#hub-rows tr[data-record]').forEach((r, i) => { r.__k = i; }); window.__h = document.querySelector('#hub-rows').getBoundingClientRect().height")
        for r in p.held:
            r.continue_()
        p.wait_for_function("__log.some(x => x[0] === 'full' && x[1] === 'nba')")
        p.wait_for_timeout(600)
        assert p.evaluate(ROWS) == early                            # the same rows, words, faces and marks
        assert p.evaluate("[...document.querySelectorAll('#hub-rows tr[data-record]')].every((r, i) => r.__k === i)")
        assert p.evaluate("document.querySelector('#hub-rows').getBoundingClientRect().height - __h") == 0
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("name", ["SCOUT_BOARD_FIRST", "SCOUT_FACES_FIRST", "SCOUT_HEAD_FIRST", "SCOUT_SPORTS_IDLE", "SCOUT_FAST_PAGES"])
def test_every_switch_off_ends_on_the_same_board(browser, whole, monkeypatch, name):
    def shown():
        server._UPGRADE_MEMO.clear()
        c, p = opened(browser, whole, "/#/board?sport=nba", hold=False)
        try:
            p.wait_for_function("__log.some(x => x[0] === 'full' && x[1] === 'nba') && document.querySelectorAll('#hub-rows .v3f-img.is-in').length", timeout=20000)
            p.wait_for_timeout(700)
            assert not p.errors, p.errors
            return p.evaluate(ROWS), p.evaluate("__log.some(x => x[0] === 'early')"), p.evaluate("window.scoutFlags || null")
        finally:
            c.close()
    wait_pack("nba")
    rows, early, was = shown()
    assert was == {"first": 1, "faces": 1, "idle": 1}
    monkeypatch.setenv(name, "0")
    bf.reset()
    if name not in ("SCOUT_BOARD_FIRST",):
        doc = wait_pack("nba")
        assert bool(doc["first"].get("pics")) == (name != "SCOUT_FACES_FIRST")
    off = shown()
    assert off[0] == rows
    assert off[2] == {"SCOUT_BOARD_FIRST": {"first": 0, "faces": 1, "idle": 1}, "SCOUT_FACES_FIRST": {"first": 1, "faces": 0, "idle": 1},
                      "SCOUT_SPORTS_IDLE": {"first": 1, "faces": 1, "idle": 0}, "SCOUT_HEAD_FIRST": was, "SCOUT_FAST_PAGES": None}[name]
    if name in ("SCOUT_BOARD_FIRST", "SCOUT_FAST_PAGES"):
        assert not off[1]
