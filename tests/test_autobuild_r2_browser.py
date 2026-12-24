"""Auto-build R2 (2026-11-30) in a real browser on fixture data (v3 interface; 390x844 and 1280x900): the eligibility explanation
(stage counts and exactly what is short), the member market filter combined with the other settings, repeated-player exposure,
Flex / Power wording, and the generator's keyboard order and error copy on a phone. AB_SHOTS=<folder> keeps screenshots (fixture)."""
import re
from urllib.parse import parse_qs, urlparse

import pytest

from tests.test_autobuild_saved_status_browser import GEN_DONE, generate, shot
from tests.test_ui_v3_browser import v3_page, PHONE, DESK
from tests.test_upgrade_browser import browser, env, context, no_h_scroll  # noqa: F401


def _set(p, sel, value):
    p.evaluate("([id,v])=>{const s=document.getElementById(id);s.value=v;s.dispatchEvent(new Event('change',{bubbles:true}))}", [sel, value])


def _open_build(p, env):
    p.goto(env.url + "/#/slips?tab=build")
    p.wait_for_selector('[role=tab][data-hub=studio-tab][data-id=build][aria-selected=true]')


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_batch_explains_eligible_legs_and_exposure(browser, env, monkeypatch, size, theme):
    c, p = v3_page(browser, env, monkeypatch, "slips", size, theme)
    try:
        studio = generate(p, env)
        stages = studio["pool"]["stages"]
        assert stages[0]["key"] == "source" and stages[-1]["kept"] == studio["pool"]["eligible"]["legs"]
        p.locator('#hub-generated .h-batch-about > summary').click()                            # launch 2.11: what explains a batch is behind one line
        el = p.locator('#hub-generated .h-elig')
        assert el.count() == 1 and el.get_attribute('open') is None               # a full batch: folded
        e = studio["pool"]["eligible"]
        assert el.locator('summary').inner_text().startswith(f"{e['legs']} eligible leg")
        el.locator('summary').click()
        assert el.locator('.h-elig-stages li').first.inner_text().startswith("Offered on PrizePicks")
        exp = p.locator('#hub-generated .h-batch-exposure').inner_text()
        assert "more than one slip" in exp and re.search(r"All-hit chance at generation runs [\d.]+% to [\d.]+%", exp)
        no_h_scroll(p)
        el.scroll_into_view_if_needed()
        shot(p, f"after-eligibility-{theme}")
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_shortage_names_what_is_short_and_how_many_more(browser, env, monkeypatch, size):
    c, p = v3_page(browser, env, monkeypatch, "slips", size, "dark")
    try:
        _open_build(p, env)
        p.locator('#hub-generation-sports input[value=lol]').uncheck()
        _set(p, 'hub-generation-slips', '12')
        _set(p, 'hub-generation-repeats', 'none')
        p.locator('#hub-generate').click()
        p.wait_for_function(GEN_DONE, timeout=30000)
        short = p.locator('#hub-generated .h-elig[open] .h-elig-short')
        assert short.count() == 1, p.locator('#hub-generation-status').inner_text()
        t = short.inner_text()
        assert re.search(r"12 slips of 2 picks without repeated props need 24 different props; \d+ (is|are) eligible on PrizePicks\. \d+ more props? (is|are) needed", t), t
        no_h_scroll(p)
        p.locator('#hub-generated .h-elig').scroll_into_view_if_needed()
        shot(p, "after-shortage-explained")
        assert not p.errors, p.errors
    finally:
        c.close()


def test_market_filter_combines_with_side_and_is_sent(browser, env, monkeypatch):
    c, p = v3_page(browser, env, monkeypatch, "slips", PHONE, "dark")
    try:
        _open_build(p, env)
        for s in ("lol", "nba", "nfl"):
            p.locator(f'#hub-generation-sports input[value={s}]').uncheck()
        p.locator('#hub-studio-section .h-generation-more > summary').click()
        p.wait_for_selector('#hub-generation-markets-list input[type=checkbox]', timeout=15000)
        boxes = p.locator('#hub-generation-markets-list input[type=checkbox]')
        values = [boxes.nth(i).get_attribute('value') for i in range(boxes.count())]
        assert "cs2:kills" in values and all(v.startswith("cs2:") for v in values)
        for v in values:
            if v != "cs2:kills":
                p.locator(f'#hub-generation-markets-list input[value="{v}"]').uncheck()
        _set(p, 'hub-generation-side', 'under')
        p.locator('#hub-generation-markets').scroll_into_view_if_needed()
        shot(p, "after-markets-list")
        assert re.search(r"\d+ markets? left out$", p.locator('#hub-generation-summary').text_content()) or len(values) == 1
        assert p.locator('#hub-generation-filter-count').text_content() == ("2 active" if len(values) > 1 else "1 active")
        asked = []
        p.on("request", lambda r: asked.append(r.url) if "/api/upgrade/generate?" in r.url else None)
        _set(p, 'hub-generation-slips', '2')
        p.locator('#hub-generate').click()
        p.wait_for_function(GEN_DONE, timeout=30000)
        q = parse_qs(urlparse(asked[0]).query)
        if len(values) > 1:
            assert q["stats"] == ["cs2:kills"]
        assert q["side"] == ["under"] and q["platform"] == ["prizepicks"] and q["sports"] == ["cs2"]
        # the fixture board holds kills Unders from one match only: no slip, and the panel under the result says exactly why
        assert p.locator('#hub-generated .h-generated-card').count() == 0
        why = p.locator('#hub-generation-why .h-elig[open]')
        assert why.count() == 1, p.locator('#hub-generation-status').inner_text()
        t = why.inner_text()
        assert "outside your Over / Under choice" in t
        assert re.search(r"A 2-pick slip needs 2 different matches; the eligible legs on PrizePicks come from 1\. 1 more match with an eligible leg is needed\.", t), t
        assert "Unders only" in p.locator('#hub-generation-status').inner_text()
        shot(p, "after-market-filter")
        assert not p.errors, p.errors
    finally:
        c.close()


def test_flex_and_power_wording_separates_frequency_from_return(browser, env, monkeypatch):
    c, p = v3_page(browser, env, monkeypatch, "slips", DESK, "dark")
    try:
        _open_build(p, env)
        help_ = p.locator('#hub-generation-type-help').text_content()
        assert "Power pays only when every pick hits" in help_ and "so it pays more often" in help_
        assert "paying more often is not a higher expected return" in help_
        _set(p, 'hub-generation-book', 'underdog')
        assert "Standard pays only when every pick hits" in p.locator('#hub-generation-type-help').text_content()
        for bad in ("may ", "likely", "probably", "guarantee"):
            assert bad not in help_.lower()
        p.locator('#hub-generation-type-help').scroll_into_view_if_needed()
        shot(p, "after-flex-power-help")
        assert not p.errors, p.errors
    finally:
        c.close()


def test_phone_generator_keyboard_order_and_error_copy(browser, env, monkeypatch):
    c, p = v3_page(browser, env, monkeypatch, "slips", PHONE, "dark")
    try:
        _open_build(p, env)
        # every control of the form comes before Generate in the tab order, and Generate before the batch
        order = p.evaluate("""()=>{const all=[...document.querySelectorAll('#hub-studio-section [data-studio-panel=build] :is(button,select,input,summary,a[href])')]
          .filter(e=>!e.disabled&&e.offsetParent!==null&&e.tabIndex>=0);return all.map(e=>e.id||e.dataset.hub||e.tagName)}""")
        g = order.index("hub-generate")
        assert g > 0 and any("generation" in x or x in ("INPUT", "SELECT", "SUMMARY", "BUTTON") for x in order[:g])
        for v in p.evaluate("[...document.querySelectorAll('#hub-generation-sports input:checked')].map(x=>x.value)"):
            p.locator(f'#hub-generation-sports input[value={v}]').uncheck()
        p.locator('#hub-generate').focus()
        p.keyboard.press("Enter")
        p.wait_for_function("document.getElementById('hub-generation-status').textContent.length>0", timeout=10000)
        assert p.locator('#hub-generation-status').text_content() == "Choose at least one sport."
        assert p.evaluate("document.activeElement.id") == "hub-generate"                   # focus stays where the member is
        p.locator('#hub-generation-sports input[value=cs2]').check()
        p.locator('#hub-studio-section .h-generation-more > summary').click()
        p.wait_for_selector('#hub-generation-markets-list input[type=checkbox]', timeout=15000)
        for v in p.evaluate("[...document.querySelectorAll('#hub-generation-markets-list input:checked')].map(x=>x.value)"):
            p.locator(f'#hub-generation-markets-list input[value="{v}"]').uncheck()
        p.locator('#hub-generate').click()
        p.wait_for_function("document.getElementById('hub-generation-status').textContent.includes('market')", timeout=10000)
        assert p.locator('#hub-generation-status').text_content() == "Choose at least one market under More filters."
        no_h_scroll(p)
        shot(p, "after-generator-error-copy")
        assert not p.errors, p.errors
    finally:
        c.close()


def test_fresh_batch_keeps_the_saved_market_filter(browser, env, monkeypatch):
    """Generate a fresh batch reruns with the saved batch's markets too (they live on the batch, not in this page's memory)."""
    from datetime import datetime, timedelta, timezone
    from tests.test_autobuild_saved_status_browser import head_state, iso, reopen, save_studio
    c, p = v3_page(browser, env, monkeypatch, "slips", PHONE, "dark")
    try:
        studio = generate(p, env)
        past = iso(datetime.now(timezone.utc) - timedelta(hours=2))
        for s in studio["slips"]:
            for l in s["legs"]:
                l["start_utc"] = past
        studio["options"]["stats"] = ["cs2:kills"]
        studio["options"]["sports"] = ["cs2"]
        save_studio(p, studio)
        reopen(p, env)
        assert head_state(p) == "Historical"
        assert "Markets: Kills" in p.locator('#hub-generated .h-batch-head p').text_content()   # inside the folded historical batch
        asked = []
        p.on("request", lambda r: asked.append(r.url) if "/api/upgrade/generate?" in r.url else None)
        p.locator('#hub-generated .h-batch-status [data-hub=fresh-batch]').click()
        p.wait_for_function("!document.querySelector('#hub-generate').disabled && document.querySelector('#hub-generation-status').textContent.length>0",
                            timeout=30000)
        q = parse_qs(urlparse(asked[0]).query)
        assert q.get("stats") == ["cs2:kills"] and q["sports"] == ["cs2"], asked[0]
        assert not p.errors, p.errors
    finally:
        c.close()
