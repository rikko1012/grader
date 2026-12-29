"""Local member board and price comparisons. Only served, decorative book marks."""
from urllib.parse import urlsplit

import pytest

from tests.test_upgrade_browser import browser, env, no_h_scroll  # noqa: F401
from tests.test_exchange_filters_1221_browser import attach, choose
from tests.test_iphone_welcome_member_browser import APPS, ROW, phone, settled, shot  # noqa: F401
from tests.test_research_consensus_browser import _paired_board
from tests.test_research_views_browser import select_view

MARK = "i.pg-book-logo[aria-hidden=true]"
PICKER = "dialog[open] .rx-book-menu"
PATH = "/#/board?sport=nba"
LOGOS = "/book-logos/v1/"


def local_marks(p, env, requests):
    assert requests and all(url.startswith(env.url + LOGOS) for url in requests)
    assert p.locator(MARK).evaluate_all("""els=>els.length && els.every(el=>{
      const s=getComputedStyle(el);
      return s.pointerEvents==='none'&&!el.textContent&&
        s.backgroundImage==='url("'+location.origin+'/book-logos/v1/'+el.dataset.book+'")';
    })""")
    assert not p.errors
    no_h_scroll(p)


@pytest.mark.parametrize("width,theme", [(320, "light"), (360, "dark"), (390, "light"),
                                         (430, "dark"), (1440, "dark")])
def test_marks_stay_with_the_exact_book_and_line(phone, env, width, theme):
    requests = []

    def setup(page):
        page.add_init_script(f"localStorage.setItem('scout-theme','{theme}')")
        page.route("**/api/upgrade/board?sport=nba*", lambda route: _paired_board(route))
        page.on("request", lambda req: requests.append(req.url) if LOGOS in req.url else None)

    p = phone(PATH, width=width, setup=setup)
    settled(p, "nba")
    p.wait_for_selector(ROW + " .sc-seen " + MARK)
    for key, label in (("prizepicks", "PrizePicks"), ("underdog", "Underdog")):
        tab = p.locator(APPS + f'[data-id="{key}"]')
        assert tab.locator(MARK).get_attribute("data-book") == key
        assert tab.evaluate("b=>b.scrollWidth<=b.clientWidth+1"), (width, tab.inner_text())
    assert p.locator(ROW).evaluate_all("""rows=>rows.length && rows.every(row=>{
      const b=row.querySelector('.sc-seen b'), mark=b.querySelector('i.pg-book-logo');
      const id=row.dataset.record.split('|')[1];
      return mark.dataset.book===id && b.textContent.toLowerCase()===id &&
             mark.getBoundingClientRect().width>=12 && b.scrollWidth<=b.clientWidth+1
    })""")
    if width == 1440:
        rail = p.locator(ROW).first.locator(".rx-inline button")
        assert rail.count() == 2
        assert rail.evaluate_all("""els=>els.every(e=>e.querySelector('i.pg-book-logo').dataset.book
          === e.dataset.id.split('|')[1] && e.scrollWidth<=e.clientWidth+1)""")
    local_marks(p, env, requests)
    shot(p, f"book-board-{theme}-{width}")
    p.locator(".rx-book-list").click()
    p.wait_for_selector(PICKER + ' [data-rid=prizepicks] .rx-ready')
    p.wait_for_selector(PICKER + ' [data-rid=underdog] .rx-ready')
    assert not p.locator(PICKER + " [data-rid=all] " + MARK).count()
    assert not p.locator("#hub-sports " + MARK).count()
    menu = p.locator(PICKER + " [data-rid=underdog]")
    assert menu.locator("strong").inner_text() == "Underdog"
    assert menu.locator(".rx-book-mark").text_content() == "UD"
    assert menu.locator(".rx-ready").evaluate("""el=>getComputedStyle(el).opacity==='1' &&
        el.getBoundingClientRect().width>=30 &&
        el.getBoundingClientRect().right < el.closest('button').querySelector('strong').getBoundingClientRect().left""")
    shot(p, f"book-picker-{theme}-{width}")
    menu.click()
    assert p.locator(".rx-book-list " + MARK).get_attribute("data-book") == "underdog"
    assert "UD" in p.locator(".rx-book-list").inner_text()
    p.locator(".rx-book-list").click()
    p.locator("dialog[open] [data-rx=manage]").click()
    selected = p.locator("dialog[open] .rx-applist label:has(input[value=underdog])")
    assert selected.locator(MARK).get_attribute("data-book") == "underdog"
    assert selected.inner_text() == "Underdog"
    p.keyboard.press("Escape")
    choose(p, "all")
    select_view(p, "gaps")
    p.wait_for_selector(".rx-pair .rx-price " + MARK)
    assert p.locator(".rx-pair .rx-price " + MARK).evaluate_all(
        "els=>els.map(el=>el.dataset.book)") == ["prizepicks", "underdog"]
    p.locator(".rx-more-quotes").first.click()
    offers = p.locator("dialog[open] .rx-drawer .rx-offer")
    assert offers.evaluate_all("""els=>els.map(el=>[el.querySelector('i.pg-book-logo').dataset.book,
      el.firstElementChild.textContent,el.querySelector('b').textContent,
      el.scrollWidth<=el.clientWidth+1])""") == [
        ["prizepicks", "PrizePicks", "15.5", True], ["underdog", "Underdog", "16.5", True]]
    local_marks(p, env, requests)
    shot(p, f"book-prices-{theme}-{width}")
    assert not p.writes


@pytest.mark.parametrize("width", [320, 1280])
def test_original_card_price_labels_still_open_the_exact_offer(phone, width):
    p = phone("/#all-sports", width=width)
    p.locator(ROW + " .h-player").first.click()
    p.locator('#hub-detail [role=tab][data-id=lines]').click()
    lines = p.locator('#hub-detail .h-line-shop [data-hub=detail-line]')
    lines.first.wait_for()
    assert lines.evaluate_all("""els=>els.length && els.every(b=>{
      const mark=b.querySelector('i.pg-book-logo'), id=b.dataset.id.split('|')[1];
      return mark&&mark.dataset.book===id&&mark.getBoundingClientRect().width>=12&&
        b.querySelector('span').textContent.trim()&&b.querySelector('b').textContent.trim();
    })""")
    assert "Seen" in p.locator("#hub-detail .h-line-shop thead").first.inner_text()
    shot(p, f"book-card-{width}")
    assert not p.errors
    no_h_scroll(p)


def test_exchange_logos_show_prices_and_keep_initials_if_images_fail(phone, env):
    attach(env)
    blocked = []

    def deny(route):
        blocked.append(urlsplit(route.request.url).path)
        route.abort()

    p = phone(PATH, width=320, setup=lambda page: page.route("**/book-logos/**", deny))
    settled(p, "nba")
    p.locator(".rx-book-list").click()
    pm = p.locator(PICKER + " [data-rid=polymarket]")
    pm.wait_for()
    assert pm.locator(".rx-book-mark").inner_text() == "PM"
    assert pm.locator("strong").inner_text() == "Polymarket"
    assert p.locator(PICKER + " [data-rid=kalshi] .rx-book-mark").inner_text() == "KA"
    assert pm.locator(MARK).evaluate("e=>getComputedStyle(e).opacity==='0'")
    pm.click()
    p.wait_for_selector(ROW + " .sc-seen-px:visible")
    row = p.locator(ROW).first
    assert row.locator(".sc-seen " + MARK).get_attribute("data-book") == "polymarket"
    assert all(v in row.inner_text() for v in ("Polymarket", "53¢", "56¢"))
    assert LOGOS+"polymarket" in blocked and LOGOS+"kalshi" in blocked
    assert not p.errors and not p.writes
    no_h_scroll(p)


def test_research_rollback_requests_no_marks(phone):
    requests = []
    p = phone(PATH, enabled=False, setup=lambda page: page.on(
        "request", lambda req: requests.append(req.url) if LOGOS in req.url else None))
    p.wait_for_selector(ROW + " .sc-seen")
    assert p.locator(ROW + " .sc-seen b").first.text_content()
    assert not p.locator(".pg-book-logo").count()
    assert not requests and not p.errors


@pytest.mark.parametrize("layout", ["1", "3"])
def test_at_320_the_selected_line_is_clear_of_the_price_and_book_picker(phone, monkeypatch, layout):
    monkeypatch.setenv("SCOUT_CARD_LAYOUT", layout)
    p = phone("/#/board?sport=lol", width=320)
    settled(p, "lol")
    p.locator(ROW + " .h-player").first.click()
    p.wait_for_selector("#hub-detail #hub-card-line")
    p.wait_for_selector(".v3p-sel3 h4" if layout == "3" else ".v3p-pick .sc-pick__chance b")
    p.evaluate("document.fonts.ready")
    shot(p, "book-line-320-layout-" + layout)
    assert p.locator("#hub-detail").evaluate("""(box,layout)=>{
      const q=s=>box.querySelector(s), rect=s=>{
        const r=document.createRange(); r.selectNodeContents(q(s)); return r.getBoundingClientRect();
      };
      const apart=(a,b)=>a.right<=b.left||b.right<=a.left||a.bottom<=b.top||b.bottom<=a.top;
      const picker=q('#hub-card-line'), pick=picker.getBoundingClientRect();
      const line=rect(layout==='3'?'.v3p-sel3 h4':'.v3p-line>.v3p-lh b');
      return box.classList.contains('v3p-l3')===(layout==='3')&&
        !!picker.selectedOptions[0].textContent&&line.width>0&&pick.width>0&&
        pick.left>=0&&pick.right<=innerWidth+1&&apart(line,pick)&&
        (layout==='3'||apart(rect('.sc-pick__side b'),rect('.sc-pick__chance b')));
    }""", layout)
    assert not p.errors
    no_h_scroll(p)


def test_large_sportsbook_count_does_not_cover_its_icon_or_label(phone, monkeypatch):
    monkeypatch.setenv("SCOUT_BOOK_FANDUEL", "1")

    def setup(p):
        p.route("**/api/upgrade/book-lines*", lambda route: route.fulfill(json={
            "books": {"fanduel": {"nba": 12345}}}))

    p = phone(PATH, width=375, setup=setup)
    settled(p, "nba")
    tab = p.locator(APPS + "[data-id=fanduel]")
    tab.wait_for()
    tab.scroll_into_view_if_needed()
    assert tab.locator(MARK).get_attribute("data-book") == "fanduel"
    assert "FD" in tab.inner_text()
    assert tab.evaluate("b=>b.scrollWidth<=b.clientWidth+1"), tab.inner_text()
    p.locator(".rx-book-list").click()
    item = p.locator(PICKER + " [data-rid=fanduel]")
    item.locator(".rx-ready").wait_for()
    assert item.locator("strong").inner_text() == "FanDuel"
    assert item.locator("small").inner_text() == "12,345"
    assert not p.errors
    no_h_scroll(p)
