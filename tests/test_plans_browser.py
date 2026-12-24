"""The plan picker in a real browser (owner 2026-11-30: "Also add more subscription options to the site", then the same day "7
subscription plans are not needed 3 tops"): the live story landing's pricing section (#pricing: Weekly, Monthly, Yearly as checkout
cards, Monthly marked, then what every plan includes) and the signed-in non-member gates (the plan list under 'Join Monthly on Whop'), at
390 px and 1280 px, dark and light. No free trial and no other plan anywhere, no horizontal scroll, no clipped card text, plain links
that work with scripts off. PLANS_SHOTS=<folder> keeps screenshots. Updated for "3 tops": the seven-plan / trial pins are now three."""
import os
import re
from pathlib import Path

import pytest

import plans
import whop_auth
from tests.test_landing_v3 import srv, seed, board  # noqa: F401
from tests.test_landing_features import page, live  # noqa: F401
from tests.test_upgrade_browser import browser, env, no_h_scroll  # noqa: F401
from tests.test_ui_v3_landing_browser import member_page

PHONE, DESK = {"width": 390, "height": 844}, {"width": 1280, "height": 900}
APP_PAGE = "exp_W6a3m1Ps4dxbCG"       # the Whop member app page (whop_auth.JOIN_URL): Renew only, never a gate's join link (review 2026-11-30)
PAY = ["/pay?plan=weekly", "/pay?plan=monthly", "/pay?plan=yearly"]     # where a plan button leads since 2026-12-23 (plans.button_url)
THREE = ("weekly", "monthly", "yearly")                       # owner 2026-11-30: "3 tops"
SHOTS = Path(os.environ.get("PLANS_SHOTS") or "")
CLIPPED = """(sel) => { const out = [];
  for (const card of document.querySelectorAll(sel)) {
    const r = card.getBoundingClientRect();
    if (r.width < 1) out.push('hidden: ' + card.textContent.trim().slice(0, 30));
    for (const e of card.querySelectorAll('*')) {
      if (e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).overflow !== 'visible') out.push('clipped: ' + e.textContent.trim().slice(0, 30));
      const b = e.getBoundingClientRect();
      if (b.width > 0 && (b.right > r.right + 1 || b.left < r.left - 1)) out.push('outside: ' + e.textContent.trim().slice(0, 30));
    }
  }
  return out; }"""


def shot(p, name, locator=None):
    if SHOTS.parts:
        SHOTS.mkdir(parents=True, exist_ok=True)
        p.wait_for_timeout(200)
        (locator or p).screenshot(path=str(SHOTS / f"{name}.png"), **({} if locator else {"full_page": True}))


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_story_landing_pricing_lists_the_three_plans(browser, live, size, theme):
    c = browser.new_context(viewport=size, reduced_motion="reduce", color_scheme=theme)
    c.route("https://fonts.*/**", lambda r: r.abort())
    p = c.new_page()
    errs = []
    p.on("pageerror", lambda e: errs.append(str(e)))
    try:
        p.goto(live, wait_until="load")
        sec = p.locator("#pricing")
        sec.scroll_into_view_if_needed()
        cards = p.locator("#plans a.pk-c")
        assert cards.count() == 3
        hrefs = [cards.nth(i).get_attribute("href") for i in range(3)]
        assert hrefs == [plans.button_url(k) for k in THREE] and hrefs[2] == PAY[2]              # `live` gives Weekly and Monthly a link of their own: that one stays
        names = [cards.nth(i).locator(".pk-n").inner_text() for i in range(3)]
        assert names == ["Weekly", "Monthly", "Yearly"]
        for i in range(3):
            assert cards.nth(i).is_visible() and cards.nth(i).bounding_box()["height"] >= 44
        assert "$9.99" in cards.nth(0).inner_text() and "$24.99" in cards.nth(1).inner_text() and "$249.99" in cards.nth(2).inner_text()
        text = p.locator("body").inner_text().lower()
        assert "free" not in text.replace("free for your", "") and "trial" not in text and "$500" not in text and "$69.99" not in text
        # Monthly is the marked card and the Join buttons open it; what every plan includes follows the cards
        assert p.locator("#plans a.pk-c.ft").count() == 1 and p.locator("#plans a.pk-c.ft .pk-n").inner_text() == "Monthly"
        assert hrefs[1] == p.locator("#hero-cta, .hx-page a.btn").first.get_attribute("href")
        # the cards come first in reading order (phones: above the list; desktop: the list sits beside the heading, the cards span below)
        assert p.evaluate("!!(document.querySelector('#plans').compareDocumentPosition(document.querySelector('#plan')) & Node.DOCUMENT_POSITION_FOLLOWING)")
        if size is PHONE:
            assert p.evaluate("document.querySelector('#plans').getBoundingClientRect().top < document.querySelector('#plan').getBoundingClientRect().top")
        assert p.evaluate(CLIPPED, "#plans a.pk-c") == []
        no_h_scroll(p)
        assert p.evaluate("document.documentElement.scrollWidth") <= size["width"]
        if size is PHONE:   # one column on a phone, never narrower than the card text
            assert len({round(cards.nth(i).bounding_box()["x"]) for i in range(3)}) == 1
        else:
            assert len({round(cards.nth(i).bounding_box()["x"]) for i in range(3)}) == 3
        # the screenshot only: sticky / fixed bars (nav, phone dock) are taken out of the way so the section shows whole
        p.evaluate("document.querySelectorAll('body *').forEach(e => { const q = getComputedStyle(e).position;"
                   " if (q === 'sticky' || q === 'fixed') e.style.visibility = 'hidden'; })")
        shot(p, f"landing-pricing-{size['width']}-{theme}", sec)
        assert not errs, errs
    finally:
        c.close()


def test_story_landing_plans_work_with_scripts_off(browser, live):
    c = browser.new_context(viewport=PHONE, java_script_enabled=False)
    p = c.new_page()
    try:
        p.goto(live, wait_until="load")
        links = p.locator("#plans a.pk-c")
        assert links.count() == 3 and links.first.is_visible()
        assert p.locator('a[href="#plans"]').count() == 2               # the hero's "All plans" and the final "See every plan"
    finally:
        c.close()


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_gate_lists_the_three_plans_for_a_signed_in_non_member(browser, env, monkeypatch, size, theme):
    c, p = member_page(browser, env, monkeypatch, "/", size, theme, "#gate:not([hidden]) .plan-opts a.plan-o", member=False)
    try:
        p.wait_for_timeout(300)
        g = p.locator("#gate")
        opts = g.locator(".plan-opts a.plan-o")
        assert opts.count() == 3
        assert [opts.nth(i).locator("b").inner_text() for i in range(3)] == ["Weekly", "Monthly", "Yearly"]
        assert [opts.nth(i).get_attribute("href") for i in range(3)] == PAY
        assert "free" not in g.inner_text().lower() and "trial" not in g.inner_text().lower()
        assert g.locator(".plan-opts a.plan-o.ft").count() == 1 and "$24.99" in g.locator(".plan-opts a.plan-o.ft").inner_text()
        # Release 2's renew line anchors on the first a.go and needs the logout link: both stay, plan links are not .go
        assert g.locator("a.go").count() <= 1 and g.locator("a.plan-o.go").count() == 0
        assert g.locator('a[href="/auth/logout"]').count() == 1
        assert g.locator("a.go").count() == 1 and g.locator("a.go").get_attribute("href") == PAY[1]
        assert g.locator("a.go").inner_text() == "Join Monthly on Whop"
        assert g.locator(f'a[href*="{APP_PAGE}"]').count() == 0
        if g.locator("a.go").count():
            assert p.evaluate("(() => { const g = document.getElementById('gate'); const a = g.querySelector('a.go'), o = g.querySelector('.plan-opts');"
                              " return !!(a.compareDocumentPosition(o) & Node.DOCUMENT_POSITION_FOLLOWING); })()")
        for i in range(3):
            assert opts.nth(i).is_visible() and opts.nth(i).bounding_box()["height"] >= 44
        assert p.evaluate(CLIPPED, "#gate a.plan-o") == []
        no_h_scroll(p)
        shot(p, f"gate-noaccess-{size['width']}-{theme}")
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_gate_first_says_who_is_signed_in_and_how_another_email_gets_in(browser, env, monkeypatch, size):
    """Paid with one email, signed in to Whop with another: the first thing on this page was three plans to buy."""
    c, p = member_page(browser, env, monkeypatch, "/", size, "dark", "#gate:not([hidden]) h3", member=False)
    try:
        p.wait_for_timeout(300)
        g, said = p.locator("#gate"), lambda: " ".join(p.locator("#gate .gate-who").inner_text().split())
        other = "Paid with another email? Sign out at whop.com, then sign in here with that one."
        assert said() == "Signed in as Tester. " + other
        links = g.locator(".gate-who a")
        assert [a.get_attribute("href") for a in links.all()] == ["https://whop.com/", "/auth/login"] and all(a.bounding_box()["height"] >= 44 for a in links.all())
        at = lambda what: g.locator(what).first.bounding_box()["y"]                                       # noqa: E731
        assert at("h3") < at(".gate-who") < at("a.go") < at(".plan-opts")
        no_h_scroll(p)
        shot(p, f"gate-other-{size['width']}")
        p.evaluate("showGate({signed_in: true, name: '<img src=x onerror=alert(1)>', plans: []})")
        assert said() == "Signed in as <img src=x onerror=alert(1)>. " + other and g.locator("img").count() == 0
        p.evaluate("showGate({signed_in: true, plans: []})")                                              # the 401 answers carry no name
        assert said() == other
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_gate_after_a_failed_payment_leads_to_the_card_and_sells_no_second_plan(browser, env, monkeypatch, size):
    monkeypatch.setattr(whop_auth, "past_due", lambda user: True)
    c, p = member_page(browser, env, monkeypatch, "/", size, "dark", "#gate:not([hidden]) h3", member=False)
    try:
        p.wait_for_timeout(300)
        g = p.locator("#gate")
        assert g.locator("h3").inner_text() == "Your last payment did not go through"
        assert g.get_by_text("Update your card on Whop. Your board opens here by itself once the payment is through.").is_visible()
        assert [(a.inner_text(), a.get_attribute("href")) for a in g.locator("a.go").all()] == [("Update your card on Whop", "https://whop.com/@me/settings/memberships")]
        assert g.locator("a.go").bounding_box()["height"] >= 44 and g.locator(".plan-opts").count() == 0 and "Join" not in g.locator("a").all_inner_texts()
        assert g.locator('a[href*="checkout"]').count() == 0 and g.locator('a[href="/auth/logout"]').count() == 1
        assert "Membership ended" not in g.inner_text() and g.locator(".gate-who").is_visible()
        no_h_scroll(p)
        shot(p, f"gate-pastdue-{size['width']}")
        assert not p.errors, p.errors
    finally:
        c.close()


def test_gate_without_a_plan_list_is_unchanged(browser, env, monkeypatch):
    """An older answer without 'plans' (or PLANS_HIDE hiding them all): the gate draws exactly what it drew before."""
    monkeypatch.setenv("PLANS_HIDE", ",".join(plans.KEYS))
    c, p = member_page(browser, env, monkeypatch, "/", PHONE, "dark", "#gate:not([hidden]) h3", member=False)
    try:
        p.wait_for_timeout(300)
        assert p.locator("#gate .plan-opts").count() == 0
        assert p.locator("#gate").get_by_text("Signed up just now? Check again").is_visible()
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("variant", ["rollback", "classic"])
@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_other_landing_variants_list_the_three_plans(browser, live, monkeypatch, size, variant):
    """The SCOUT_LANDING_STORY=0 rollback page and the classic page (SCOUT_UI_V3=0) carry the same plan cards, no horizontal scroll."""
    import landing_v3
    import server
    if variant == "rollback":
        monkeypatch.setenv("SCOUT_LANDING_STORY", "0")
    else:
        monkeypatch.setenv("SCOUT_UI_V3", "0")
        monkeypatch.setattr(server, "_LANDING", {"raw": None, "url": None, "data": b""})
    landing_v3.reset()
    c = browser.new_context(viewport=size, reduced_motion="reduce")
    c.route("https://fonts.*/**", lambda r: r.abort())
    p = c.new_page()
    try:
        p.goto(live, wait_until="load")
        cards = p.locator("#plans a.pk-c")
        n = 3
        assert cards.count() == n and "trial" not in p.locator("body").inner_text().lower()
        cards.first.scroll_into_view_if_needed()
        for i in range(n):
            assert cards.nth(i).is_visible() and cards.nth(i).get_attribute("href") == plans.button_url(THREE[i])
        assert p.evaluate(CLIPPED, "#plans a.pk-c") == []
        no_h_scroll(p)
        shot(p, f"{variant}-pricing-{size['width']}", p.locator("#plans"))
    finally:
        c.close()
        landing_v3.reset()


@pytest.mark.parametrize("path,ready", [
    ("/lol", ".gate .plan-opts a.plan-o"),                 # the LoL gate
    ("/sports", ".sw-gate .sw-plans a.sw-plan"),            # the sports shell gate (esports /auth/me)
    ("/reviews", "#write-body .rv-plans a.rv-plan"),        # the reviews join box
], ids=["lol", "sports", "reviews"])
@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_other_gates_list_the_three_plans(browser, env, monkeypatch, path, ready, size):
    import server
    monkeypatch.setattr(server, "lol_public", lambda: True)
    c, p = member_page(browser, env, monkeypatch, path, size, "dark", ready, member=False) if path == "/lol" else (None, None)
    if path != "/lol":                                      # the sports and reviews pages do not load the v3 shell: open them directly
        from tests.test_upgrade_browser import context
        import whop_auth
        monkeypatch.setenv("SCOUT_UI_V3", "1")
        monkeypatch.setattr(whop_auth, "session", lambda v: {"user": v[5:], "name": "Tester", "ok": False} if v and v.startswith("good-") else None)
        c = context(browser, env, size)
        p = c.new_page()
        p.errors = []
        p.on("pageerror", lambda e: p.errors.append(str(e)))
        p.goto(env.url + path)
        p.wait_for_selector(ready, timeout=30000)
    try:
        links = p.locator(ready)
        assert links.count() == 3
        join = {"/lol": ".gate a", "/sports": ".sw-gate a.sw-btn", "/reviews": "#write-body a.btn"}[path]
        join = p.locator(join, has_text="Get membership" if path == "/sports" else "Join on Whop")
        assert join.count() == 1 and join.get_attribute("href") == PAY[1], path
        assert p.locator(f'a[href*="{APP_PAGE}"]').count() == 0, path
        assert [links.nth(i).get_attribute("href") for i in range(3)] == PAY
        assert not any(w in links.nth(i).inner_text().lower() for i in range(3) for w in ("free", "trial"))
        for i in range(3):
            box = links.nth(i).bounding_box()
            assert links.nth(i).is_visible() and box["height"] >= 44
        # styled as cards (block boxes, no underline), not as the inline underlined links around them
        assert p.evaluate("(s) => { const a = document.querySelector(s), st = getComputedStyle(a);"
                          " return st.display === 'flex' && !st.textDecorationLine.includes('underline'); }", ready)
        assert p.evaluate(CLIPPED, ready) == []
        no_h_scroll(p)
        shot(p, f"gate-{path.strip('/')}-{size['width']}")
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_see_every_plan_lands_below_the_sticky_nav(browser, live, size):
    c = browser.new_context(viewport=size, reduced_motion="reduce")
    c.route("https://fonts.*/**", lambda r: r.abort())
    p = c.new_page()
    try:
        p.goto(live, wait_until="load")
        for link in ("All plans", "See every plan"):
            p.evaluate("window.scrollTo(0, 0)")
            p.locator('a[href="#plans"]', has_text=link).click()
            p.wait_for_timeout(300)
            top = p.evaluate("document.querySelector('#plans').getBoundingClientRect().top")
            nav = p.evaluate("Math.max(...[...document.querySelectorAll('header, nav, .nav')].filter(e => getComputedStyle(e).position === 'sticky' || getComputedStyle(e).position === 'fixed').map(e => e.getBoundingClientRect().bottom), 0)")
            assert nav <= top < size["height"] / 2, (link, nav, top)
    finally:
        c.close()


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_v3_moneylines_notice_lists_the_three_plans_for_a_signed_in_non_member(browser, env, monkeypatch, size, theme):
    """The v3 Moneylines view: a members-only 401 for a signed-in non-member carries the plan list (server members_only body), and the
    notice draws it under 'Join on Whop' as one checkout link per plan, in registry order."""
    from tests.test_ui_v3_moneylines_states_browser import open_page
    c, p, f = open_page(browser, env, monkeypatch, size, theme=theme)
    try:
        p.wait_for_selector(".v3x-division[aria-label=CS2] .v3x-ml", timeout=30000)
        body = {"error": "members_only", "signed_in": True, "upgrade": "https://whop.com/1timeesports/exp_W6a3m1Ps4dxbCG/app/",
                "join": plans.join_url(), "join_pay": plans.pay_url("monthly"), "plans": plans.public_list()}
        for pat in ("**/api/moneyline-games?*", "**/api/moneylines"):   # registered last, so these answer first
            c.route(pat, lambda r: r.fulfill(status=401, json=body))
        p.locator("[data-v3x=ml-refresh]").click()
        p.wait_for_selector("#v3-ml-section .v3x-auth", timeout=10000)
        note = p.locator("#v3-ml-section .v3x-auth")
        assert "This Whop account does not include the Grader" in note.inner_text()
        assert note.locator("a", has_text="Join on Whop").get_attribute("href") == PAY[1]      # never the app page ('upgrade')
        assert note.locator(f'a[href*="{APP_PAGE}"]').count() == 0
        links = note.locator(".v3x-plans a")
        assert links.count() == 3
        assert [links.nth(i).get_attribute("href") for i in range(3)] == PAY
        for i, pl in enumerate(plans.visible()):
            assert links.nth(i).inner_text().startswith(pl.label + ": " + plans.price_text(pl)), (i, links.nth(i).inner_text())
            assert links.nth(i).is_visible() and links.nth(i).bounding_box()["height"] >= 44
        assert [links.nth(i).inner_text() for i in range(3)] == ["Weekly: $9.99 a week", "Monthly: $24.99 a month",
                                                                  "Yearly: $249.99 a year"]
        assert p.evaluate(CLIPPED, "#v3-ml-section .v3x-plans") == []
        no_h_scroll(p)
        shot(p, f"gate-v3-moneylines-{size['width']}-{theme}")
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("path,sel", [
    ("/", "#gate:not([hidden]) a"),
    ("/lol", ".gate a"),
    ("/sports", ".sw-gate a.sw-btn"),
], ids=["cs2", "lol", "sports"])
def test_signed_out_gates_join_link_opens_the_monthly_checkout(browser, env, monkeypatch, path, sel):
    """Review 2026-11-30: on the signed-out gates the join link was the Whop app page (whop_auth.upgrade_url); it is the Monthly
    checkout now (/auth/me 'join'), and nothing on the gate links the app page. A signed-out visitor is normally sent to the landing
    page, so the page is opened with a non-member session and its /auth/me answered with the server's own signed-out answer (fetched from the
    real Handler without a cookie): the session ended while the page was open."""
    import json
    import urllib.request
    import server
    import whop_auth
    from tests.test_upgrade_browser import context
    monkeypatch.setattr(server, "lol_public", lambda: True)
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    # a non-member session gets the gated pages (a member gets the hub without a gate); /auth/me then says signed out
    monkeypatch.setattr(whop_auth, "session", lambda v: {"user": v[5:], "name": "Tester", "ok": False} if v and v.startswith("good-") else None)
    with urllib.request.urlopen(env.url + "/auth/me", timeout=30) as r:
        signed_out = json.loads(r.read())
    assert signed_out["signed_in"] is False and signed_out["required"] is True and signed_out["join"] == plans.join_url()
    c = context(browser, env, PHONE)
    c.route("**/auth/me", lambda r: r.fulfill(status=200, json=signed_out))
    p = c.new_page()
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    try:
        p.goto(env.url + path)
        text = "Get membership" if path == "/sports" else "Join on Whop"
        p.wait_for_selector(sel + ":has-text('" + text + "')", timeout=30000)
        join = p.locator(sel, has_text=text)
        assert join.count() == 1 and join.get_attribute("href") == PAY[1], path
        assert p.locator(f'a[href*="{APP_PAGE}"]').count() == 0, path
        assert not p.errors, p.errors
    finally:
        c.close()
