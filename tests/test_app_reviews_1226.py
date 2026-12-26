"""The store's reviews are readable from the iPhone cover and the plan screen."""
import pytest

import legal
import seo
import start_v2
from tests.test_app_tour_1223 import bought, dock, env, kit, phone, sells, site  # noqa: F401


def read_reviews(p, parent, *, escape):
    trigger = p.locator(parent + " [data-act=reviews]")
    assert trigger.is_visible() and p.locator("[data-act=reviews]:visible").count() == 1
    assert trigger.evaluate("""button => {
        const r = button.getBoundingClientRect();
        return r.left >= 0 && r.right <= innerWidth && r.top >= 0 && r.bottom <= innerHeight &&
            button.contains(document.elementFromPoint(r.left + r.width/2, r.top + r.height/2));
    }""")
    if escape:
        trigger.press("Enter")
    else:
        trigger.tap()
    dialog = p.locator("dialog.whop-reviews[open]")
    assert dialog.is_visible()
    assert dialog.evaluate("""d => {
        const r = d.getBoundingClientRect();
        return r.left >= 0 && r.right <= innerWidth && r.top >= 0 && r.bottom <= innerHeight &&
            d.scrollWidth <= d.clientWidth + 1 && document.documentElement.scrollWidth <= innerWidth;
    }""")
    text = " ".join(dialog.inner_text().split()).casefold()
    for value in ("1Time Esports", "Whop", *seo.WHOP_RATING):
        assert value.casefold() in text, value
    # The rating belongs to the store. Its name must be readable on screen.
    assert dialog.get_by_text("1Time Esports").evaluate_all("""labels => labels.some(label => {
        const r = label.getBoundingClientRect();
        return label.checkVisibility({opacityProperty: true}) && r.width >= 44 && r.height >= 11 &&
            r.left >= 0 && r.right <= innerWidth && r.top >= 0 && r.bottom <= innerHeight;
    })""")
    for quote, _, site_review in start_v2.QUOTES:
        assert (quote.casefold() in text) == (not site_review), quote
    assert not dialog.locator("[data-act=apple], [data-act=restore], [data-out]").count()
    if escape:
        p.keyboard.press("Escape")
        p.wait_for_selector("[data-act=reviews]:focus")
    else:
        dialog.locator("[data-reviews-close]").tap()
    assert not dialog.is_visible()


@pytest.mark.parametrize("size", [(320, 568), (393, 790)])
def test_store_reviews_do_not_change_the_plan_or_start_checkout(phone, site, sells, size):
    make, show = phone
    p = show(make(size, shell="apple", direct=True))
    requests = []
    p.on("request", lambda r: requests.append(r.url) if r.resource_type not in ("font", "image") else None)
    # A cached tour cannot check whether an on-site reviewer withdrew consent.
    payload = p.locator("#pg-tour-data").text_content()
    assert all(quote not in payload for quote, _, source in start_v2.QUOTES if source)
    read_reviews(p, "#dock", escape=False)
    p.locator("#skip").tap()
    p.locator("#dock [data-act=apple]").wait_for()
    p.locator("#rails [data-id=yearly]").tap()
    chosen = p.locator("#rails [aria-checked=true]")
    assert chosen.get_attribute("data-id") == "yearly"
    before = dock(p)
    frame = p.locator("#tour[data-neat] .frame")
    end = frame.evaluate("f => { f.scrollTop = f.scrollHeight; return f.scrollTop; }")
    assert end > 0
    footer = frame.locator(".plan-footer")
    assert footer.locator("blockquote").inner_text().strip("“”") in {
        q for q, _, site_review in start_v2.QUOTES if not site_review
    }
    read_reviews(p, ".plan-footer", escape=True)
    assert frame.evaluate("f => f.scrollTop") == end
    assert chosen.get_attribute("data-id") == "yearly" and dock(p) == before
    assert not requests and not site.asked and not p.context.away and not bought(p)
    assert p.evaluate("__sent.every(([,m]) => ['prices', 'haptic'].includes(m.action))")


@pytest.mark.parametrize("size", [(320, 568), (393, 790)])
def test_cover_information_is_readable_and_leaves_the_replay_intact(phone, site, size):
    make, show = phone
    p = show(make(size, shell="lab"))
    trigger = "#top [data-act=tourInfo]"
    before = p.evaluate("history.state")
    p.locator(trigger).tap()
    dialog = p.locator("dialog.tour-info[open]")
    assert dialog.is_visible()
    assert dialog.locator(".opinions p").inner_html() == legal.PLAY_NOTICE
    links = dialog.locator("nav a")
    assert links.evaluate_all("a => a.map(link => link.getAttribute('href'))") == ["/privacy", "/terms", "/contact"]
    assert dialog.evaluate("""d => {
        const box = d.getBoundingClientRect();
        return box.left >= 0 && box.right <= innerWidth && box.top >= 0 && box.bottom <= innerHeight &&
            d.scrollWidth <= d.clientWidth + 1 && [...d.querySelectorAll('nav a, button')].every(el => {
                const r = el.getBoundingClientRect();
                return r.height >= 43.5 && el.contains(document.elementFromPoint(r.left + r.width/2, r.top + r.height/2));
            });
    }""")
    p.keyboard.press("Escape")
    p.wait_for_selector(trigger + ":focus")
    assert not dialog.is_visible() and p.evaluate("history.state") == before
    assert not p.context.away and not site.asked and not bought(p)


def test_public_tour_and_its_plans_have_no_app_review_button(phone, site):
    make, _ = phone
    p = make().new_page()
    assert p.goto(site.base + "/tour").status == 200
    reviews = p.locator("[data-act=reviews], dialog.whop-reviews, [data-act=tourInfo], dialog.tour-info, .plan-try")
    assert reviews.count() == 0
    # On the public tour the plan shortcut appears after the first reveal.
    p.locator(".half.over").tap()
    p.locator("#dock [data-act=next]").tap()
    p.locator("#skip").tap()
    p.wait_for_selector("#tour[data-scene='4']")
    assert reviews.count() == 0
