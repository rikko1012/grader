"""A contract's display deadline and action do not change with the selected book."""
from copy import deepcopy

import pytest

from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_exchange_filters_1221_browser import choose
from tests.test_grade_donor_clock_1228_browser import sample
from tests.test_grade_every_1223 import NOW
from tests.test_grade_price_sources_1226 import timestamp
from tests.test_price_form_1228_browser import render
from tests.test_upgrade_browser import no_h_scroll


def listing(app):
    r = sample(1, app, .65, 7200)
    r.update(key="nba.nba:espn:701.nbaplayerespn101.points.full_game.10.5", research_only=True, slip_ok=False)
    r["scout"].update(units=0., units_model=0., model_version="sm-1", grade="Lean")
    o = r["offer"]
    del o["expires_at"]
    o.update(seen_at=timestamp(NOW), platform_label="Polymarket" if app == "polymarket" else "Kalshi")
    o["over"].update(ask=.58, price=None)
    o["under"].update(ask=.47, price=None)
    return r


def show(phone, monkeypatch, r, w):
    doc = dict(record=r, forecast=deepcopy(r["scout"]), books=[], history=dict(series=[], scope="full_game"))
    p = render(phone, monkeypatch, r, doc, int((NOW+10)*1000), w)
    root = p.locator(f'#hub-rows tr[data-record^="nba|{r["offer"]["platform"]}|"]')
    root.first.wait_for(timeout=10000)
    return p, root


def tick(p, elapsed):
    p.evaluate("ms => window.afterDeadline(ms)", round((NOW + elapsed) * 1000))


@pytest.mark.parametrize("book,w", [("polymarket", 390), ("kalshi", 320)])
def test_contract_does_not_come_back_on_all(book, w, phone, monkeypatch):
    p, rows = show(phone, monkeypatch, listing(book), w)
    only = rows.first
    assert only.locator(".h-add-info").count() == 1
    assert "58¢" in only.inner_text()
    assert "Prior ask" not in only.inner_text()
    choose(p, book)
    tick(p, 299.999)
    assert "Prior ask" not in only.inner_text()
    tick(p, 300)
    only.get_by_text("Prior ask", exact=False).first.wait_for(timeout=5000)
    assert "58¢" in only.inner_text()
    no_h_scroll(p)
    tick(p, 899.999)
    assert rows.count() == 1 and only.locator(".h-add-info").count() == 1
    tick(p, 900)
    only.wait_for(state="detached", timeout=5000)
    tick(p, 1801)
    assert rows.count() == 0 and not p.errors


@pytest.mark.parametrize("book,cutoff,earlier", [
    ("polymarket", 900, "normal"), ("kalshi", 420, "ask"), ("polymarket", 451, "age")
])
def test_expire_contract_while_detail_open_on_all(book, cutoff, earlier, phone, monkeypatch):
    r = listing(book)
    if earlier == "ask":
        r["offer"]["over"]["expires_at"] = timestamp(NOW + cutoff)
    if earlier == "age":
        r["offer"]["age_s"] = 900-cutoff
    p, rows = show(phone, monkeypatch, r, 390)
    rows.first.locator(".h-add-info").tap()
    card = p.locator("#hub-decision")
    card.wait_for(timeout=5000)
    assert not card.locator(".h-dec-add,.h-dec-alt").count()
    tick(p, cutoff-.001)
    assert card.is_visible()
    assert "Earlier ask" in card.inner_text()
    tick(p, cutoff)
    card.wait_for(state="hidden", timeout=5000)
    assert not rows.count() and not p.errors


def test_prior_exchange_ask_retires_inside_prizepicks_card(phone, monkeypatch):
    from tests import test_price_form_1228_browser as fixture
    pp = listing("prizepicks")
    pp["offer"].update(offer_id="pp0", platform_label="PrizePicks", line=11.5)
    pp["key"] = pp["key"].removesuffix("10.5") + "11.5"
    for side in ("over", "under"):
        del pp["offer"][side]["ask"]
    pm = listing("polymarket")
    board = fixture.board_of

    def with_peer(rows, **kw):
        return board([*rows, pm] if rows else [], **kw)

    monkeypatch.setattr(fixture, "board_of", with_peer)
    p, rows = show(phone, monkeypatch, pp, 390)
    rows.first.locator(".h-player:visible,.pc-name:visible,.h-c-player:visible").first.tap()
    detail = p.locator("#hub-decision")
    detail.wait_for(timeout=5000)
    p.locator('#hub-detail [data-v3p-tab="lines"]').tap()
    card = p.locator("#hub-card")
    peer = card.locator('#hub-card-line option[value*="polymarket"]')
    buttons = card.locator('[data-hub="detail-line"][data-id*="polymarket"]')
    buttons.first.wait_for(state="attached", timeout=5000)
    tick(p, 899.999)
    assert peer.count() and "Polymarket" in card.inner_text()
    old = buttons.first.element_handle()
    tick(p, 900)
    peer.first.wait_for(state="detached", timeout=4000)
    assert not buttons.count() and "Polymarket" not in card.inner_text()
    old.evaluate("b => b.click()")
    assert detail.is_visible() and "PrizePicks" in detail.inner_text()
    assert not p.errors
