"""Player editions and plan handoff. All network calls stay on the test server."""
import hashlib
import json
from pathlib import Path

import pytest

from tests.test_app_tour_1223 import clean, env, get, kit, phone, sells, site, waits  # noqa: F401


def test_cover_reuses_the_book_sprite_and_preloads_only_its_own_assets(site):
    body = get(site)[2]
    sprite = (Path(__file__).parents[1] / "web" / "tour" / "logos.webp").read_bytes()
    name = "/iphone/tour-logos-" + hashlib.sha256(sprite).hexdigest()[:10] + ".webp"
    assert body.count(name.encode()) == 2
    status, headers, served = get(site, name)
    assert status == 200 and headers.get_content_type() == "image/webp" and served == sprite
    assert headers["Cache-Control"] == "private, no-cache" and "Set-Cookie" not in headers
    again, _, payload = get(site, name, **{"If-None-Match": headers["ETag"]})
    assert again == 304 and payload == b""


@pytest.mark.parametrize("moving", [True, False])
def test_the_whole_card_is_tappable_and_dragging_does_not_open_it(phone, moving):
    make, show = phone
    p = show(make((393, 790), shell="lab", moving=moving))
    arena = p.locator("#cover .arena")
    box = arena.bounding_box()
    x, y = box["x"] + box["width"] * .75, box["y"] + box["height"] * .4

    def drag(to):
        p.mouse.move(x, y)
        p.mouse.down()
        p.mouse.move(to, y + 4, steps=7)
        assert bool(arena.evaluate("e=>e.style.transform")) == moving
        p.mouse.up()
        p.wait_for_function("!document.querySelector('#cover .arena').getAnimations().length")
        assert not arena.evaluate("e=>e.style.transform")
        assert p.locator("#cover .inspect").count() == 0

    drag(x - 16)  # short drag returns to its own cover
    assert p.locator("#cover").get_attribute("data-sport") == "nba"
    for sport in ("nfl", "cs2", "nba"):
        drag(x - 222)
        assert p.locator("#cover").get_attribute("data-sport") == sport
    p.touchscreen.tap(x, y)
    p.wait_for_selector("#cover .inspect")
    assert "Kyrie Irving" in p.locator("#cover .inspect").inner_text()
    assert not p.context.away


@pytest.mark.parametrize("size", [(320, 568), (360, 764), (390, 790), (430, 839)])
def test_enabled_books_and_the_correct_billing_route_are_shown_together(phone, sells, size):
    make, show = phone
    p = show(make(size, shell="apple", direct=True))
    p.locator("#cover [data-id=nfl]").tap()
    p.locator("#cover .card-grade").tap()
    p.locator("#skip").tap()
    p.wait_for_selector("#dock [data-act=apple]")
    data = json.loads(p.locator("#pg-tour-data").text_content())
    strip = p.locator(".plan-apps")
    assert strip.is_visible()
    names = strip.get_attribute("aria-label").split(", ")
    assert names[0] == "Underdog"
    assert set(names).issubset({name for key, name in data["apps"] if key in data["logos"]})
    assert strip.evaluate("""e => {
        const row = e.closest("li").getBoundingClientRect(), a = e.getBoundingClientRect();
        const b = e.previousElementSibling.getBoundingClientRect();
        return a.left >= b.right && a.right <= row.right + 1;
    }""")
    assert "Prop Grader Pro, billed by Apple." in p.locator("#head").inner_text()
    assert "Prop Grader + 1Time Esports plays" in p.locator("#dock .plus").inner_text()
    assert "Pay on Whop" in p.locator("#dock .plus").inner_text()
    for id_, amount in (("yearly", "$249.99"), ("monthly", "$24.99")):
        p.locator(f'#rails [data-id="{id_}"]').tap()
        assert amount in p.locator("#dock [data-act=apple]").inner_text()
        assert amount in p.locator("#dock .fine").inner_text()
        clean(p)
    assert not p.context.away and not p.evaluate("__sent.some(([k,m]) => k==='buy' && m.action!=='prices')")


def test_auto_build_receipt_stays_exact_for_each_mode(phone):
    make, show = phone
    p = show(make((390, 790), shell="lab"))
    p.locator("#cover .card-grade").tap()
    p.locator(".continue-study").tap()
    data = json.loads(p.locator("#pg-tour-data").text_content())
    # This fixture deliberately has history only for exact matches on the board.
    proof_index = {"top": 0, "around": 2, "soon": 0, "mixed": 1}
    for mode in (m for m in data["modes"] if m["legs"]):
        p.locator(f'.modes [data-id="{mode["id"]}"]').tap()
        path = p.locator(".build-path")
        for i, leg in enumerate(mode["legs"]):
            row = p.locator(f'#slip [data-act=leg][data-id="{i}"]')
            if row.get_attribute("aria-expanded") != "true":
                row.tap()
            assert path.is_visible()
            caption = p.locator("#head p").inner_text()
            if i == proof_index[mode["id"]]:
                assert "Projection" in caption
            if "Projection" in caption:
                assert path.locator('b').all_text_contents() == [
                    f"{mode['seen']:,}", f"{mode['fit']:,}", str(len(mode["legs"]))]
                assert not path.locator(".build-split").count()
            else:
                assert f"{mode['seen']:,} lines checked. {mode['fit']:,} fit this build." in caption
                counts = [sum(l["side"] == side for l in mode["legs"]) for side in ("under", "over")]
                assert path.locator("b").all_text_contents() == list(map(str, counts))
                assert path.locator(".build-split i").count() == len(mode["legs"])
                assert path.locator(".build-split .up").count() == counts[1]
            assert path.bounding_box()["y"] + path.bounding_box()["height"] <= p.locator("#dock").bounding_box()["y"]
            assert path.evaluate("p => p.scrollWidth <= p.clientWidth + 1")
    assert not p.context.away


@pytest.mark.usefixtures("waits")
@pytest.mark.parametrize("in_app", [True, False])
def test_selected_plan_stays_in_step_with_late_prices_and_taps(phone, sells, monkeypatch, in_app):
    import tour_v2
    monkeypatch.setattr(tour_v2, "pay_on", lambda: in_app)
    make, show = phone
    p = show(make((393, 790), state={"step": 4, "plan": "weekly"}, shell="priceless", direct=True))
    head = p.locator("#head")
    apple = "Prop Grader Pro, billed by Apple."
    bundle = "Prop Grader plus the 1Time Esports plays."

    def check(key):
        assert p.locator("#rails .stop[aria-checked=true]").get_attribute("data-id") == key
        if key == "weekly":
            assert bundle in head.inner_text() and apple not in head.inner_text()
            if in_app:
                assert p.locator("#dock .cta").get_attribute("href") == "/pay?plan=weekly&from=app"
                assert "Whop" in p.locator("#dock .have[data-out]").inner_text()
            else:
                assert "Pay on Whop for $9.99 a week" in p.locator("#dock .cta[data-out]").inner_text()
            assert not p.locator("#dock .cta[data-act=apple]").count()
        else:
            assert apple in head.inner_text() and bundle not in head.inner_text()
            assert "Subscribe" in p.locator("#dock .cta[data-act=apple]").inner_text()
        clean(p)

    check("weekly")
    p.evaluate("pgPrices({monthly: '$19.99', yearly: '$199.99'})")
    check("weekly")
    for key in ("monthly", "weekly", "yearly"):
        p.locator(f'#rails .stop[data-id="{key}"]').tap()
        check(key)
    assert not p.context.away and not p.evaluate("__sent.some(([k,m]) => k==='buy' && m.action!=='prices')")


def test_replay_headline_distinguishes_the_sample_from_the_full_count(phone):
    make, show = phone
    p = show(make((390, 790), state={"step": 3}, shell="lab"))
    headline = p.locator("#head").inner_text()
    assert "A sample from " in headline and " graded lines." in headline
    clean(p)
