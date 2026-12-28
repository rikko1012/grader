"""A price-driven estimate on a pinned iPhone card ends with the paired ask."""
import grade_every as g
from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_exchange_pair_deadline_1228 import NOW, body, pair, read, single, timestamp
from tests.test_price_form_1228_browser import render
from tests.test_upgrade_browser import no_h_scroll


def test_pair_retires_on_the_open_card_and_board(phone, monkeypatch):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    app, quote = single(2, "prizepicks", 1), pair("nba", age=260)
    for r in (app, quote):
        r["event"].update(id="nba:espn:701", id_kind="canonical", teams=["NYK","BOS"], label="BOS at NYK",
                          lock_utc=timestamp(NOW+7200), start_utc=timestamp(NOW+7200))
        r["player"].update(id="nba:player:espn:101",key="nbaplayerespn101",name="Example Player",
                           team="NYK",opponent="BOS",role="SG")
        r["market"].update(stat_label="Steals", period_label="Full game")
        r["scout"].update(read_rev="read-1", no_stake="model_zero", units=0., units_model=0.)
        r.update(research_only=True, slip_ok=False)
    app["offer"]["under"]["offered"] = True
    app["offer"].update(seen_at=timestamp(NOW-10),revision_kind="exact",platform_label="PrizePicks")
    app["history"].update(scope="full_game",recent=[],l5=None,l10=None)
    shown = read(g.build("nba", body(app, quote), now=NOW)[0])["o2"]
    assert shown["scout"]["ap"] == "books" and shown["scout"]["exchange_until"] == NOW+40
    chance = f"{shown['scout']['p_side']*100:.1f}%"
    doc = dict(record=shown, books=[], history=dict(series=[], scope="full_game"))
    p = render(phone, monkeypatch, shown, doc, int(NOW*1000), 320)
    row = p.locator('#hub-rows tr[data-record]').filter(has_text="Example Player").first
    row.wait_for(timeout=7000)
    assert chance in row.inner_text()
    for selector in (".h-player", ".pc-name", ".h-c-player"):
        if row.locator(selector).first.is_visible():
            row.locator(selector).first.tap()
            break
    else:
        row.tap()
    card = p.locator("#hub-decision")
    card.wait_for()
    p.evaluate("t => window.afterDeadline(t)", (NOW+40)*1000-1)
    assert chance in card.inner_text()
    p.evaluate("t => window.afterDeadline(t)", (NOW+40)*1000)
    p.wait_for_function("s=>!document.querySelector('#hub-decision').innerText.includes(s)", arg=chance)
    assert chance not in row.inner_text()
    assert card.is_visible() and not card.locator("button.h-dec-add").count()
    no_h_scroll(p)
    assert not p.errors
