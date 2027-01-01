"""Player tab markers stay whole when only a few pixels of a tab are in view."""
from pathlib import Path

import pytest


def test_partial_tab_markers():
    sync = pytest.importorskip("playwright.sync_api")
    base = Path(__file__).resolve().parents[1] / "web" / "v3"
    source = (base / "player.js").read_text(encoding="utf8")
    start = source.index("  function edges3(")
    end = source.index("  function tabSeen3(", start)
    with sync.sync_playwright() as api:
        try:
            browser = api.chromium.launch(args=["--disable-gpu"])
        except sync.Error as exc:
            if "Executable doesn't exist" in str(exc):
                pytest.skip("Chromium is not installed")
            raise
        try:
            for width, scale in ((320, 1), (390, .75)):
                page = browser.new_page(viewport={"width": width, "height": 650})
                page.set_default_timeout(4000)
                page.set_content(f"""<html data-ui-v3><body style="zoom:{scale}">
                   <div id="u-hub"><div id="hub-detail" class="v3p-l3">
                    <div class="v3p-tabs3" style="width:210px">
                      <div class="v3p-tabs3__in"></div>
                    </div>
                   </div></div></body></html>""")
                page.add_style_tag(path=str(base / "player3.css"))
                page.add_script_tag(content="function cardsOn(){return true;}\n" + source[start:end])
                page.evaluate("""() => {
                    const r = window.rail = document.querySelector('.v3p-tabs3__in');
                    for (const name of ['Results','Maps','Setting','Matchup','Role','Odds','Stats']) {
                      const b=document.createElement('button');
                      b.dataset.v3pTab=b.textContent=name;
                      b.style.cssText='width:80px;box-sizing:border-box';
                      b.setAttribute('aria-selected','false'); r.appendChild(b);
                    }
                    tabPicker3(r.parentElement);
                    window.moveToTab = (i, n, side) => {
                      const b=window.probe=r.children[i];
                      const x=b.getBoundingClientRect(), railRect=r.getBoundingClientRect();
                      const k=x.width/b.offsetWidth;
                      r.scrollLeft += (side==='left' ? (x.right-railRect.left)/k-n :
                                                        (x.left-railRect.right)/k+n);
                    };
                }""")
                assert page.locator("option").count() == 7
                for i, side, marker in ((2, "left", "back"), (4, "right", "more")):
                    for px, edge in ((4, "sliver"), (40, marker), (78, ""), (4, "sliver")):
                        page.evaluate("a=>moveToTab(...a)", [i, px, side])
                        page.wait_for_function(
                            "edge => (probe.dataset.tabEdge||'') === edge && "
                            "(getComputedStyle(probe).opacity==='0') === (edge==='sliver')", arg=edge)
                    page.evaluate("probe.setAttribute('aria-selected','true')")
                    assert page.evaluate("getComputedStyle(probe).opacity") == "1"
                    page.evaluate("probe.setAttribute('aria-selected','false')")
                    page.evaluate("probe.focus({preventScroll:true})")
                    assert page.evaluate("probe.matches(':focus-visible') && getComputedStyle(probe).opacity === '1'")
                    page.evaluate("probe.blur()")
                page.close()
        finally:
            browser.close()
