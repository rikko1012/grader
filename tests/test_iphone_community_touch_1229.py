"""The installed app scales CSS pixels. Measure actual Community targets in points."""
import pytest

from tests.test_app_frame_1222_browser import app, env, still, webkit  # noqa: F401
from tests.test_community_slips_1223_browser import seed, site  # noqa: F401
from tests.test_iphone_grade_touch_1227 import target
from tests.test_ui_v3_board_browser import ROW


def reachable(control):
    # The card can be taller than the landscape screen. A member must be able
    # to reach each action above the fixed bottom bar, including the last row.
    control.evaluate("n => n.scrollIntoView({block:'center', behavior:'instant'})")
    pos = target(control)
    assert min(pos["size"]) >= 44 and pos["whole"], pos
    return pos


@pytest.mark.parametrize("w,h,theme", [(320, 568, "light"), (375, 667, "dark"), (390, 844, "light"),
                                      (568, 320, "dark"), (667, 375, "light")])
def test_community_taps_at_app_scale(webkit, app, site, monkeypatch, w, h, theme):  # noqa: F811
    create = webkit.new_context
    monkeypatch.setattr(webkit, "new_context", lambda **kw: create(is_mobile=True, device_scale_factor=2, **kw))
    sid = seed(site, "anna", "vargo", "orlo")
    p = app(w=w, h=h, path="/#all-sports", theme=theme, wait=False)
    p.wait_for_selector(ROW)
    p.wait_for_function("document.documentElement.hasAttribute('data-fe-fit') && !document.querySelector('#hub-sports [data-reserving]')")
    assert p.evaluate("visualViewport.scale") == pytest.approx(.75, abs=.01)
    assert p.locator(".sc-v3-tabs").is_visible()
    still(p)
    tab = target(p.locator(".rx-tabs [data-rid=community]"))
    p.touchscreen.tap(tab["x"], tab["y"])
    card = p.locator(f".cs-feed .cs-card[data-slip='{sid}']")
    card.wait_for()
    still(p)
    for view in ("new", "liked"):
        reachable(p.locator(f".cs-chip[data-v='{view}']"))
    for action in ("menu", "copy", "add"):
        reachable(card.locator(f"[data-cs='{action}']"))
    assert card.locator("[data-cs=leg]").count() == 2
    for leg in card.locator("[data-cs=leg]").all():
        reachable(leg)
    # Just inside the right edge of Like, next to Copy link.
    pos = reachable(card.locator("[data-cs=like]"))
    p.touchscreen.tap(pos["x"] + 20, pos["y"])
    card.locator("[data-cs=like][aria-pressed=true]").wait_for()

    # Simulate larger type without changing page scale. Keep long names,
    # updated like counts, game time and the slip action in their own columns.
    issues = card.evaluate("""card => {
        const q = s => card.querySelector(s);
        q('.cs-who strong').textContent = 'Alexandria-Montgomery';
        q('.cs-line strong').textContent = 'Alexander-Walker Montgomery III';
        const when = q('.cs-starts>span').lastChild;
        when.textContent = 'Tomorrow 12:02 AM';
        const labels = [...card.querySelectorAll('.cs-who strong,.cs-meta,.cs-line strong,.cs-est,.cs-pick,.cs-stake,.cs-like,.cs-starts,.cs-add>span')];
        labels.map(n => [n, parseFloat(getComputedStyle(n).fontSize)]).forEach(([n,s]) => n.style.fontSize = (1.25*s) + 'px');
        const bad = [], edge = card.getBoundingClientRect();
        const day = document.createRange();
        day.setStart(when, 0);
        day.setEnd(when, 'Tomorrow'.length);
        if (day.getClientRects().length !== 1) bad.push('Day split midword');
        for (const row of card.querySelectorAll('.cs-top,.cs-row,.cs-acts')) {
            let prev;
            for (const n of row.children) {
                const r = n.getBoundingClientRect();
                if (r.left < edge.left || r.right > edge.right || n.scrollWidth > n.clientWidth + 1 ||
                    (prev && r.top < prev.bottom - 1 && r.left < prev.right - 1)) bad.push([n.className, n.textContent]);
                prev = r;
            }
        }
        return bad;
    }""")
    assert not issues, issues
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    reachable(card.locator("[data-cs=add]"))
    pos = reachable(card.locator("[data-cs=menu]"))
    p.touchscreen.tap(pos["x"], pos["y"] + 20)
    p.wait_for_selector("dialog.cs-sheet [data-reason=spam]")
    assert not p.errors
