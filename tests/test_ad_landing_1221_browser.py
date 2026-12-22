"""Browser & compliance regression suite for main (/) and ad (/start, /research) landing pages (2026-12-21)."""
import threading
from http.server import ThreadingHTTPServer

import pytest
sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright

import landing_v3
import seo
import server
from tests.test_ad_page_1218 import WORDS
from tests.test_landing_multi import _flags
from tests.test_landing_multi3 import everything_on
from tests.test_landing_v3 import board, seed, srv  # noqa: F401
from tests.test_landing_words import hits


@pytest.mark.parametrize("vw,vh", [(390, 844), (1280, 800)])
def test_start_ad_page_message_match_utm_forwarding_breakdown_and_dock(monkeypatch, vw, vh):
    monkeypatch.setenv("SCOUT_SEO", "1")
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_START_PAGE", "1")
    monkeypatch.setenv("SCOUT_WHOP_PIXEL", "0")
    seo._CACHE.clear()

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    errors = []
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page(viewport={"width": vw, "height": vh})
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
            resp = page.goto(
                f"http://127.0.0.1:{port}/start?sp=nfl&utm_source=meta&utm_campaign=nfl_q4&ref=ad1",
                wait_until="load",
            )
            assert resp.status == 200
            assert page.locator("body").get_attribute("data-sp") == "nfl"
            assert page.locator("#st-t-nfl").get_attribute("aria-selected") == "true"

            # Zero horizontal overflow
            overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
            assert overflow <= 0

            # Mobile sticky dock hides at top before scrolling
            if vw <= 700:
                assert "off" in (page.locator(".dock").get_attribute("class") or "")

            # UTM attribution forwarded to all Whop checkout links
            hrefs = page.evaluate(
                "Array.from(document.querySelectorAll('a[href^=\"https://whop.com/\"]')).map(a => a.href)"
            )
            assert len(hrefs) == 4
            for h in hrefs:
                assert "utm_source=meta" in h and "utm_campaign=nfl_q4" in h and "ref=ad1" in h

            # Expand a saved-row breakdown and verify compliance wording
            first_summary = page.locator("#st-p-nfl .why-d summary").first
            first_summary.click()
            breakdown = page.locator("#st-p-nfl .why-d p").first.inner_text()
            assert "Estimate is" in breakdown
            assert not WORDS.search(breakdown), breakdown
            assert hits(breakdown) == [], breakdown

            # Full rendered text compliance check
            body_text = page.locator("body").inner_text()
            assert not WORDS.search(body_text), WORDS.search(body_text)
            assert hits(body_text) == [], hits(body_text)

            # Mobile sticky dock shows mid-page and hides again at final CTA
            if vw <= 700:
                page.evaluate("window.scrollTo(0, document.getElementById('get-h').getBoundingClientRect().top + window.scrollY)")
                page.wait_for_function("!document.querySelector('.dock').classList.contains('off')", timeout=3000)
                page.locator("#fin-join").scroll_into_view_if_needed()
                page.wait_for_function("document.querySelector('.dock').classList.contains('off')", timeout=3000)

            browser.close()
        assert errors == []
    finally:
        httpd.shutdown()
        seo._CACHE.clear()


@pytest.mark.parametrize("vw,vh", [(390, 844), (1440, 900)])
def test_main_landing_page_utm_forwarding_deep_links_and_mid_ctas(srv, monkeypatch, vw, vh):  # noqa: F811
    monkeypatch.setenv("SCOUT_LANDING_STORY", "1")
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_WHOP_PIXEL", "0")
    for k in ("SCOUT_LANDING_FEATURES", "SCOUT_LANDING_HERO", "SCOUT_LANDING_PRO", "SCOUT_LANDING_AD"):
        monkeypatch.delenv(k, raising=False)
    for k in ("SCOUT_SOCCER_ENABLED", "SCOUT_TENNIS_ENABLED"):
        monkeypatch.setenv(k, "1")
    _flags(monkeypatch, SCOUT_LANDING_MULTI2="1", SCOUT_LANDING_MULTI3="1")
    everything_on(monkeypatch)
    seed(srv, monkeypatch, board())
    landing_v3.reset()

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    errors = []
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page(viewport={"width": vw, "height": vh})
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
            resp = page.goto(
                f"http://127.0.0.1:{port}/?sp=nfl&build=top&utm_source=meta&utm_campaign=main_q4&ref=ad2",
                wait_until="load",
            )
            assert resp.status == 200
            assert page.locator("#ht-t-nfl").get_attribute("aria-selected") == "true"
            assert page.locator("#bd-t-nfl").get_attribute("aria-selected") == "true"
            assert page.locator("#cd-t-nfl").get_attribute("aria-selected") == "true"
            assert page.locator("#sp-t-nfl").get_attribute("aria-selected") == "true"
            assert page.locator('.ab-b[data-b="top"]').get_attribute("aria-pressed") == "true"
            assert page.locator("#ht-p-nfl .ht-r").count() >= 3
            page.locator("#ht-p-nfl .ht-r").nth(1).click()
            assert page.locator("#ht-p-nfl .ht-r").nth(1).get_attribute("aria-pressed") == "true"
            assert page.locator(".mid-cta .btn").is_visible()
            assert page.locator(".why-cta .btn").is_visible()

            hrefs = page.evaluate(
                "Array.from(document.querySelectorAll('a[href*=\"whop.com/checkout/\"]')).map(a => a.href)"
            )
            assert len(hrefs) >= 6
            for h in hrefs:
                assert "utm_source=meta" in h and "utm_campaign=main_q4" in h and "ref=ad2" in h

            overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
            assert overflow <= 0
            browser.close()
        assert errors == []
    finally:
        httpd.shutdown()
        landing_v3.reset()
