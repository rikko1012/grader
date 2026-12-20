"""Both price refresh views identify it clearly and cannot add a draft."""
import pytest

from tests import test_expansion_main_board as base
from tests.test_price_projection_web import refresh

browser, ctx, env, expansion = base.browser, base.ctx, base.env, base.expansion
expect, open_page, no_h_scroll = base.expect, base.open_page, base.no_h_scroll


@pytest.mark.parametrize("size", [base.DESK, base.PHONE])
def test_price_refresh_explains_the_wait_without_a_phantom_pick(ctx, env, expansion, size, monkeypatch):
    with monkeypatch.context() as only:
        _, _, doc, _ = refresh(only, "soccer")
        # Keep the real member bootstrap, replacing only the source data.
        expansion["soccer"] = doc
    p = open_page(ctx, env, "/#scout/board?sport=soccer", size)
    board = p.locator("#hub-rows")
    expect(board).to_contain_text("Verified Player", timeout=30000)
    expect(board).to_contain_text("Model estimate")
    board.locator(".h-player", has_text="Verified Player").first.click()
    detail = p.locator("#hub-detail")
    expect(detail).to_contain_text("No grade for this line", timeout=15000)
    expect(detail).to_contain_text("3.7")
    expect(detail).not_to_contain_text("tracking is not connected")
    expect(detail.locator('[data-hub="detail-add"]:enabled')).to_have_count(0)
    no_h_scroll(p)
