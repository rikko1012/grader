"""app-start-1231 (owner, Dec 31 2026: the app shows a black screen for about a second at its start). WebKit keeps a new page off the screen for as
long as its <body> is hidden, whatever stands in it (LocalFrameView::checkAndDispatchDidReachVisuallyNonEmptyState). The loading veil hid the
body until the whole board was ready, so the app's first frame (app-first.html) was in the page and never on the glass. first-contentful-paint
is held back by the same rule; the veil lifts by itself after 8 s, so when it came matters, not only that it came."""
import time

import pytest

from tests.test_app_frame_1222_browser import webkit  # noqa: F401
from tests.test_app_native_1223_browser import FRAME, PAINTED, hold, phone  # noqa: F401
from tests.test_upgrade_browser import env  # noqa: F401

FIRST = "performance.getEntriesByName('first-contentful-paint')[0].startTime"
VEIL = """new MutationObserver((_, o) => { const r = document.documentElement; if (!r) return;
  if (r.classList.contains('scout-boot')) window.__on = true; else if (window.__on && !window.__off) { window.__off = performance.now(); o.disconnect(); } })
  .observe(document, {subtree: true, childList: true, attributes: true, attributeFilter: ['class']});"""


@pytest.mark.parametrize("path", ["/#/board?sport=nfl", "/#/board?sport=cs2", "/#/slips?tab=build"])
def test_the_first_frame_is_on_the_glass_while_everything_is_still_on_its_way(phone, path):
    p = phone(path, setup=hold, wait=None, until="commit")
    p.wait_for_function(PAINTED)
    first, veiled = p.evaluate(f"[{FIRST}, document.documentElement.classList.contains('scout-boot')]")
    print("first paint", path, round(first), "ms, veil on:", veiled)
    assert veiled and first < 4000
    assert p.evaluate(FRAME)["covers"]
    # the page being built under it stays unseen, as before
    seen = p.evaluate("""() => [...document.body.children].filter(n => n.id !== 'af-first' && getComputedStyle(n).visibility !== 'hidden').map(n => n.tagName + '#' + n.id)""")
    assert seen == []


def test_the_first_frame_comes_before_the_page_is_ready(phone):
    def slow(p):
        p.add_init_script(VEIL)

        def late(route):                                                      # a quick phone line: everything at once, the scripts a little later
            time.sleep(.15)
            route.fallback()
        p.route("**/*.js*", late)
    p = phone("/#/board?sport=nfl", setup=slow)
    p.wait_for_function(f"window.__off && {PAINTED}")
    first, off = p.evaluate(f"[{FIRST}, window.__off]")
    print("first paint", round(first), "ms, page ready", round(off), "ms")
    assert first < off
    assert not p.errors
