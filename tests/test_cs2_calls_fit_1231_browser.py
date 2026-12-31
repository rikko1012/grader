"""Past calls at the installed iPhone viewport scale, using the real card and local fixtures."""
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_calls_pending_1231_browser import archive


def _check_fit(panel):
    errors = panel.evaluate("""root => {
        const scale = visualViewport.scale, errors = [], box = root.getBoundingClientRect();
        for (const e of [root,...root.querySelectorAll('*')]) {
            const r = e.getBoundingClientRect(), style = getComputedStyle(e);
            if (!r.width || !r.height || e.matches('option') || style.visibility === 'hidden') continue;
            const id = e.className || e.localName;
            if (e.matches('select,button,a') && Math.min(r.height,r.width)*scale < 44)
                errors.push([id,'touch',r.width*scale,r.height*scale]);
            if (e.matches('select') || [...e.childNodes].some(t=>t.nodeType===3 && t.textContent.trim())) {
                const size = parseFloat(style.fontSize)*scale;
                if (size < 11) errors.push([id,'text',e.textContent.slice(0,24),size]);
            }
            if (e.clientWidth && e.scrollWidth > e.clientWidth+1)
                errors.push([id,'overflow',e.clientWidth,e.scrollWidth]);
            if (r.left < box.left-1 || r.right > box.right+1)
                errors.push([id,'edge',r.left,r.right]);
        }
        return errors;
    }""")
    assert not errors, errors[:12]


def _tap(page, control):
    # WebKit's touchscreen uses screen points, not the wider CSS viewport.
    hit, x, y = control.evaluate("""async e => {
        e.scrollIntoView({block:'center',behavior:'instant'});
        await new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)));
        const r=e.getBoundingClientRect(), k=visualViewport.scale, x=r.x+r.width/2, y=r.y+r.height/2;
        return [e.contains(document.elementFromPoint(x,y)), x*k, y*k];
    }""")
    assert hit, (x, y)
    page.touchscreen.tap(x, y)


@pytest.mark.parametrize("width", [320, 375, 390, 430])
def test_cs2_calls_fit_installed_scale(phone, webkit, env, monkeypatch, width):
    monkeypatch.setenv("SCOUT_ARCHIVE_1220", "1")
    monkeypatch.setenv("SCOUT_WB_CALLS", "1")
    monkeypatch.setenv("SCOUT_CARDS_READY", "0")
    monkeypatch.setenv("SCOUT_APP_SCALE", "0.75")
    create = webkit.new_context
    monkeypatch.setattr(webkit, "new_context", lambda **kw: create(is_mobile=True, device_scale_factor=2, **kw))
    packets, saved, requests = {}, [], []
    for pid, r in enumerate((r for r in env.rows if r["nick"] == "vargo"), 70001):
        packet = packets[r["id"]] = archive(r)
        call = packet["calls"][0]
        call["pick_id"] = pid
        saved.append(dict(id=f"saved-{pid}", pick_id=pid, sport="cs2", platform=call["book"],
                          player_id=call["player_id"], nick=r["nick"], line_type=call["line_type"],
                          prop=call["stat"], scope=call["scope"], side=call["call"]["side"], line=call["line"],
                          tracked_at=call["logged_at"], start_utc=call["start"], match_slug=call["match"],
                          opponent="Tracked opponent", final=call["actual"], status="hit"))
        packet["calls"].extend(dict(call, match=f"hltv-{7100000+i}", opponent="Longer Opponent Name",
                                    pick_id=80000+i, start=f"2023-01-{i:02}T18:00:00Z",
                                    logged_at=f"2023-01-{i:02}T17:00:00Z") for i in range(1, 8))

    def handle(route):
        q = parse_qs(urlsplit(route.request.url).query)
        if q.get("tab") != ["calls"]:
            return route.fulfill(json={"available": False})
        requests.append(q)
        if len(requests) == 1:
            return route.fulfill(status=503, json={"error": "unavailable"})
        route.fulfill(json=packets[q["id"][0]])

    def setup(page):
        page.route("**/api/upgrade/archive?*", handle)
        page.route("**/api/upgrade/mine", lambda route: route.fulfill(json=dict(
            member=route.request.headers["x-upgrade-member"], receipts=saved, slips=[], rev=1)))

    p = phone("/#/board?sport=cs2", w=width, h=568 if width == 320 else 844, setup=setup)
    assert abs(p.evaluate("visualViewport.scale") - .75) < .01
    p.locator('#hub-rows tr[data-record^="cs2|"]').filter(has_text="vargo").first.locator(".h-player").first.click()
    box = p.locator('html[data-pg-iphone][data-fe-fit] #hub-detail[data-v3sport="cs2"]')
    box.locator(".v3p-picker3 select").select_option("history")
    panel = box.locator(".rc-panel")
    retry = panel.get_by_role("button", name="Retry", exact=True)
    retry.wait_for()
    p.evaluate("document.fonts.ready.then(()=>true)")
    _check_fit(panel)
    _tap(p, retry)
    panel.get_by_role("button", name="Calls · 8").wait_for()
    panel.locator(".rc-summary").wait_for()
    panel.locator(".rc-yours").wait_for()
    _check_fit(panel)
    panel.locator("[data-rc-sort]").select_option("line/1")
    _tap(p, panel.locator("[data-rc-action=more]"))
    panel.locator("tbody .rc-who").nth(7).wait_for()
    assert panel.locator("tbody .rc-who").count() == 8
    _tap(p, panel.get_by_role("button", name="My picks · 1"))
    panel.get_by_text("vs Tracked opponent", exact=True).wait_for()
    _check_fit(panel)
    assert requests == [requests[0]] * 2 and not p.errors, p.errors
