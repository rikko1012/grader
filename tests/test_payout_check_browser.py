"""The local payout check cannot turn a user-entered multiplier into an offer."""
import os
from pathlib import Path

import pytest
from tests.test_research_hub_browser import book, hub, saved_state
from tests.test_slip_header_v2_browser import build_pair
from tests.test_upgrade_browser import browser, context, ctx, env, no_h_scroll  # noqa: F401


def capture(p, name):
    if os.getenv("SCORE_RENDER_DIR"):
        p.screenshot(path=str(Path(os.environ["SCORE_RENDER_DIR"]) / f"payout-{name}.png"))


def open_pair(ctx, env, monkeypatch, app, width, on=True):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_SLIP_HEADER_V2", "1")
    monkeypatch.setenv("SCOUT_ENTRY_CHECK", str(int(on)))
    p = hub(ctx, env)
    build_pair(p, env, {"width": width, "height": 720 if width <= 320 else 844}, app)
    p.wait_for_selector("#hub-studio-body .u-entry.ready", timeout=20000)
    return p


@pytest.mark.parametrize("app,width", [("underdog", 390), ("prizepicks", 320), ("prizepicks", 1280)])
def test_member_quote_is_local_and_disposable(ctx, env, monkeypatch, app, width):
    p = open_pair(ctx, env, monkeypatch, app, width)
    p.evaluate("theme => document.documentElement.dataset.theme=theme", "light" if width == 320 else "dark")
    op = p.locator("#hub-studio-body .u-quote-open").first
    entry = p.locator("#hub-studio-body .u-entry.ready").first
    # Avatar initials load asynchronously. Compare the decisions and all entry
    # terms without depending on the timing of a cosmetic image fallback.
    def terms():
        return entry.locator(".u-leg-pick, .u-leg-meta, .u-entry-foot").all_text_contents()
    before = terms()
    assert len(before) >= 3
    sent = []
    p.on("request", lambda r: sent.append((r.url, r.post_data)) if r.method == "POST" else None)
    op.click()
    d = p.get_by_role("dialog", name="Check a payout")
    source = d.get_by_label("Total payout for 2 of 2 correct")
    for invalid in ["1", "$3.5", "-1", "1e5", "3.5.0", "2x2", "Infinity", "0", "+124", "3.2 <strong>"]:
        source.fill(invalid)
        assert source.get_attribute("aria-invalid") == "true"
        assert d.locator(".u-quote-target").count() == 0
    source.fill(" 3,5× ")
    result = d.get_by_role("status")
    assert "53.5%" in result.inner_text() and "28.6%" in result.inner_text()
    source.fill("3")
    assert "57.7%" in result.inner_text() and "33.3%" in result.inner_text()
    source.fill("2.7816")
    assert source.evaluate("s => getComputedStyle(s).backgroundColor === 'rgba(0, 0, 0, 0)'")
    assert "60.0%" in result.inner_text()
    assert not [r for r in sent if "2.7816" in str(r)]
    assert not p.evaluate("JSON.stringify(localStorage).includes('2.7816')")
    assert d.evaluate("d => d.scrollWidth <= d.clientWidth")
    capture(p,str(width))
    assert terms() == before
    p.keyboard.press("Escape")
    d.wait_for(state="detached")
    op.click()
    assert source.input_value() == ""
    source.fill("3")
    p.evaluate("""() => document.querySelector('#hub-studio-body [data-u=etype][data-id$=":flex"]').click()""")
    d.wait_for(state="detached")
    assert not p.locator("#hub-studio-body .u-quote-open").count()
    no_h_scroll(p)
    assert not p.errors


def test_rollback_has_no_calculator(ctx, env, monkeypatch):
    p = open_pair(ctx, env, monkeypatch, "underdog", 390, False)
    assert not p.locator(".u-quote-open").count()
    assert not p.errors


def test_fixed_ladder_requires_confirmation_and_all_partial_payouts(ctx, env, monkeypatch):
    from tests.test_launch_slip_browser import more_rows
    from tests.workspace_fixture import row
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_ENTRY_CHECK", "1")
    more_rows(env, row("pp:7621", "prizepicks", "zenith", "Stand", "Oak", 20.5, "More", .62, 911, env.rows[-1]["start"]))
    p = hub(ctx, env)
    p.locator("#hub-sports [data-id=cs2]").click()
    book(p, "prizepicks")
    for name in ("vargo","orlo","zenith"):
        p.locator("#hub-q").fill(name)
        p.locator("#hub-rows .h-add:not([disabled])").first.click()
    saved_state(p, lambda doc: len((doc.get("slip") or {}).get("legs", [])) == 3)
    p.set_viewport_size({"width": 375, "height": 720})
    p.goto(env.url+"/#slips")
    p.evaluate("document.documentElement.dataset.theme='dark'")
    p.locator('#hub-studio-body [data-u=etype][data-id="prizepicks:flex"]').first.click()
    p.locator("#hub-studio-body .u-entry.ready .u-quote-open").first.click()
    d = p.get_by_role("dialog", name="Check a payout")
    fields = d.locator("[inputmode=decimal]")
    toggle = d.get_by_role("checkbox")
    assert not fields.first.is_visible()
    toggle.check()
    fields.first.fill("5")
    fields.nth(1).fill("1")
    assert not d.locator(".u-quote-target").count()
    fields.nth(2).fill("2")
    assert "lower tier" in d.get_by_role("status").inner_text()
    fields.nth(2).fill("0")
    # 5p^3 + 3p^2(1-p) = 1 at 50%.
    assert "50.0%" in d.get_by_role("status").inner_text()
    assert d.evaluate("d=>d.scrollWidth <= d.clientWidth")
    capture(p, "fixed")
    toggle.uncheck()
    assert not d.locator(".u-quote-target").count()
    toggle.check()
    assert all(x.input_value()=="" for x in fields.all())
    d.get_by_role("button",name="Close payout check").click()
    d.wait_for(state="detached")
    assert not p.errors
