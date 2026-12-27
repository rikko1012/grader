"""Product-page handoff on the public home page. No browser redirect and no trip to Apple until a visitor chooses it."""
import hashlib
from pathlib import Path
import os

import pytest

import landing_multi3 as landing
from tests.test_landing_multi3_browser import base, open_, srv  # noqa: F401
from tests.test_landing_1223_browser import site  # noqa: F401

pw = pytest.importorskip("playwright.sync_api")


@pytest.fixture(params=["webkit", "chromium"], scope="module")
def engine(request):
    with pw.sync_playwright() as session:
        browser = getattr(session, request.param).launch()
        yield browser
        browser.close()


def capture(page, name):
    if dest := os.environ.get('PG_HOME_PROOF'):
        path = Path(dest) / f"{page.context.browser.browser_type.name}-{name}.jpg"
        path.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=path, quality=91)


@pytest.mark.parametrize("width,height", [(320, 568), (360, 780), (375, 667), (390, 844), (402, 874), (768, 1024), (1061, 780), (1280, 810), (1440, 900)])
def test_store_header(engine, site, width, height):
    phone = width < 700
    ctx, page = open_(engine, site, {"width": width, "height": height}, is_mobile=phone, has_touch=phone, reduced_motion="reduce")
    try:
        page.evaluate('document.fonts.ready')
        button = page.locator('.nav-cta .ios-link')
        qr = page.locator('.ios-scan')
        assert page.locator('meta[name="apple-itunes-app"]').get_attribute("content") == "app-id=6849933534"
        assert button.get_attribute('href') == 'https://apps.apple.com/us/app/prop-grader/id6849933534'
        assert button.locator('img').evaluate('e => e.naturalWidth > 110 && e.getBoundingClientRect().height >= 40')
        assert 'app-id=' not in page.url
        assert qr.is_visible() != phone
        assert page.locator('.nav-cta .tl').get_attribute('href') == '/auth/login'
        assert page.locator('.hero-t .try a').get_attribute('href') == '/tour'
        assert page.locator('#hero-cta .btn').get_attribute('href') != landing.STORE_URL
        assert page.locator('#a10').get_by_text("App Store").get_attribute('href') == landing.STORE_URL
        assert 'existing account' in page.locator('#a10').text_content()
        def check():
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            bad = page.evaluate("""() => {
              const boxes=[...document.querySelectorAll('.nav a,.nav button')].filter(el => el.getBoundingClientRect().width && getComputedStyle(el).visibility !== 'hidden')
                .map(el=>[el.className, el.getBoundingClientRect()]).sort((a,b)=>a[1].x-b[1].x);
              return boxes.filter(([n,r],i)=> r.x < -1 || r.right>innerWidth+1 || r.top < -1 || r.height<43.99 || r.bottom>80 || (i>0 && r.left<boxes[i-1][1].right-0.75)).map(([n,r])=>[n,r.x,r.right,r.height])
            }""")
            assert not bad, bad
        capture(page, width)
        check()
        if not phone:
            qr.click()
            pop = page.get_by_role('dialog', name='Download on iPhone')
            assert pop.is_visible() and pop.locator('.ios-qr').evaluate("e=>e.complete && e.naturalWidth>150")
            assert pop.bounding_box()['x'] >= 0
            capture(page, f"{width}-scan")
            page.keyboard.press("Escape")
            assert not pop.is_visible()
            qr.click()
            page.get_by_role('button', name='Close QR code').click()
            assert not pop.is_visible()
        page.evaluate("document.querySelector('#board').scrollIntoView({behavior:'instant'})")
        page.wait_for_function("document.documentElement.classList.contains('hero-past')",timeout=4500)
        check()
        page.wait_for_timeout(320)   # let the sticky web action settle
        capture(page, f"{width}-after")
        target = page.locator(".nav-cta .btn-nav" if width>1060 else "#dock .btn")
        assert target.is_visible() and target.get_attribute("href") == page.locator("#hero-cta .btn").get_attribute("href")
        assert target.bounding_box()["y"] + target.bounding_box()["height"] <= height + 1
        assert button.is_visible()
        assert not page.errs and not page.bad
        assert page.hosts == {'127.0.0.1'}
    finally:
        ctx.close()


def test_unaltered_apple_badge_and_qr():
    badge, qr = landing._STORE_ASSETS[-2:]
    # Apple provides this artwork on developer.apple.com/assets/elements/badges/download-on-the-app-store.svg
    h = hashlib.sha256(badge.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    assert h == 'a26fc5b38380272c92e9019a2eb8b45542a66814b3e2b203772db8904b9fb99f'
    assert qr.read_bytes().startswith(b'\x89PNG\r\n')
    cv2 = pytest.importorskip("cv2")
    assert cv2.QRCodeDetector().detectAndDecode(cv2.imread(str(qr)))[0] == landing.STORE_URL
