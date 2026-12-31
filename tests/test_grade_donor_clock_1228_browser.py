"""Open boards and cards retire a borrowed read even if the selected offer is unchanged."""
from copy import deepcopy

import grade_every as g
from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_grade_every_1223 import NOW, body, hist, read, row
from tests.test_grade_price_sources_1226 import timestamp
from tests.test_price_form_1228_browser import render
from tests.test_upgrade_browser import no_h_scroll


def sample(n, app, p, expiry):
    r = row(n, app=app, history=hist(14, 6, 14.5),
            scout=dict(read_rev="same-read", side="over", grade="A" if p > .7 else "B", hold=None, units=1., units_model=1.,
                       projection=13.4, p_over=p, p_under=1-p, p_side=p, p_push=0., chance_basis="incl_push"))
    r["event"].update(id="nba:espn:701", id_kind="canonical", teams=["NYK", "BOS"], label="BOS at NYK",
                      lock_utc=timestamp(NOW+7200), start_utc=timestamp(NOW+7200))
    r["player"].update(id="nba:player:espn:101", key="nbaplayerespn101", name="Example Player",
                       team="NYK", opponent="BOS", role="SG")
    r["market"].update(stat_label="Points", period_label="Full game")
    r["history"].update(scope="full_game", recent=[], l5=None, l10=None)
    r["offer"].update(seen_at=timestamp(NOW-10), revision="same", revision_kind="exact", expires_at=timestamp(NOW+expiry))
    return r


def open_read(phone, monkeypatch, shown, now):
    detail = dict(record=shown, forecast=deepcopy(shown["scout"]), books=[], history=dict(series=[], scope="full_game"))
    page = render(phone, monkeypatch, shown, detail, int(now*1000), 320)
    line = page.locator('#hub-rows tr[data-record]').filter(has_text="Example Player").first
    line.wait_for(timeout=7000)
    for selector in (".h-player", ".pc-name", ".h-c-player"):
        if line.locator(selector).first.is_visible():
            line.locator(selector).first.tap()
            break
    else:
        line.tap()
    card = page.locator("#hub-decision")
    card.wait_for()
    return page, line, card, detail


def retired(page, line, card):
    for place in (line, card):
        text = place.inner_text()
        assert "Estimate expired" in text
        assert "74.3%" not in text and "1U" not in text and "A" not in text.splitlines()
    assert "13.4" not in page.locator("#hub-detail").inner_text()
    assert not card.locator('[data-hub="build-around"]').count()
    assert card.is_visible()
    no_h_scroll(page)
    assert not page.errors


def test_same_offer_can_lose_and_recover_an_independent_chance(phone, monkeypatch):
    for key in ("SCOUT_GRADE_EVERY", "SCOUT_ONE_CHANCE", "SCOUT_STD_LINE"):
        monkeypatch.setenv(key, "1")
    source = sample(1, "prizepicks", .743, 40)
    native = sample(2, "underdog", .615, 600)
    shown = read(g.build("nba", body(source, native), now=NOW)[0])["o2"]
    assert shown["scout"]["donor_until"] == NOW+40 and shown["scout"]["p_side"] == .743
    page, line, card, detail = open_read(phone, monkeypatch, shown, NOW)
    end = (NOW+40)*1000
    page.evaluate("t => afterDeadline(t)", end-1)
    for place in (line, card):
        assert "74.3%" in place.inner_text() and "1U" in place.inner_text()
    page.evaluate("t => afterDeadline(t)", end)
    retired(page, line, card)
    # The source disappears, the target's own revision, read and price are unchanged.
    shown.update(deepcopy(native))
    detail["forecast"] = deepcopy(native["scout"])
    page.evaluate("""document.querySelector('#u-hub .h-refresh[data-hub="refresh"]').click()""")
    page.wait_for_function("() => document.querySelector('#hub-decision')?.innerText.includes('61.5%')", timeout=6500)
    # a new read reaches the board under a phone's open card when the member rests, or as the card closes (test_card_smooth_1231_browser.py)
    line.filter(has_text="61.5%").wait_for(state="attached", timeout=6500)
    assert "74.3%" not in card.inner_text()
    no_h_scroll(page)
    assert not page.errors


def test_late_response_does_not_reuse_the_longer_quote_clock(phone, monkeypatch):
    shown = sample(2, "underdog", .743, 600)
    shown["scout"].update(donor_until=NOW+40, exchange_until=NOW+180)
    page, line, card, _ = open_read(phone, monkeypatch, shown, NOW+40)
    retired(page, line, card)


def test_nested_market_quote_expires_while_its_only_offer_is_still_current(phone, monkeypatch):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    target = sample(1, "prizepicks", .68, 600)
    target["scout"] = row()["scout"]
    target["history"] = {"scope": "full_game", "recent": [], "l5": None, "l10": None, "l20": None}
    target["market_chance"] = dict(p_over=.70, p_under=.30, sources=3,
                                   seen_at=timestamp(NOW-5), expires_at=timestamp(NOW+40))
    shown = read(g.build("nba", body(target), now=NOW)[0])["o1"]
    sc = shown["scout"]
    assert sc["ap"] == "books" and sc["donor_until"] == NOW+40 and not sc["units"]
    page, line, card, _ = open_read(phone, monkeypatch, shown, NOW)
    chance = f'{100*sc["p_side"]:.1f}%'
    page.evaluate("t => afterDeadline(t)", (NOW+40)*1000-1)
    assert chance in line.inner_text() and chance in card.inner_text()
    page.evaluate("t => afterDeadline(t)", (NOW+40)*1000)
    page.wait_for_function("s => !document.querySelector('#hub-decision').innerText.includes(s)", arg=chance)
    for item in (line, card):
        assert chance not in item.inner_text() and "Estimate expired" in item.inner_text()
    assert card.is_visible() and not card.locator('[data-hub="build-around"]').count()
    no_h_scroll(page)
    assert not page.errors
