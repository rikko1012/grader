"""A probability band stays tied to the forecast side and cannot imply a playable slip."""
import pytest
from tests.test_workspace_newsports_1211_browser import (  # noqa: F401
    browser, env, ns, offer, publish, open_board, SW, no_h_scroll, shot,
)


@pytest.mark.parametrize("width", [320, 390, 1280])
def test_wnba_model_band_in_board_and_card(browser, env, ns, monkeypatch, width):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_MODEL_BANDS", "1")
    monkeypatch.setenv(SW["wnba"], "1")
    publish(ns, monkeypatch, "wnba", [offer(line=13.5, player="Sam Reyes")], p_over=0.64)
    c, page = open_board(browser, env, {"width": width, "height": 844}, "wnba")
    try:
        row = page.locator("#hub-table tr[data-record]").filter(has_text="Sam Reyes").first
        band = row.locator(".h-model-band")
        band.wait_for(timeout=5000)
        assert band.locator("b").inner_text() == "A-"
        assert "model estimate" in band.inner_text().lower()
        assert not row.locator(".h-grade").count()
        no_h_scroll(page)
        if width < 640:
            boxes = row.evaluate("""r => {
                const box = s => r.querySelector(s).getBoundingClientRect();
                const proj = box('.h-c-proj'), grade = box('.h-model-band b');
                return [box('.sc-seen').bottom <= box('.h-c-add').top + 1,
                        proj.height <= 26, Math.abs(grade.y - box('.sc-stake').y) < 10,
                        proj.right < grade.left];
            }""")
            assert all(boxes), boxes
        shot(page, f"model-board-{width}")
        info = row.locator("button.h-add").first
        assert "Info" in (info.text_content() + (info.get_attribute("title") or ""))
        info.click()
        card = page.locator("#hub-decision")
        card.locator(".h-model-band").wait_for(timeout=6000)
        assert card.locator(".h-model-band b").inner_text() == "A-"
        assert "Stake 0U" in card.locator(".h-dec-stake").text_content()
        assert not card.locator("button.h-dec-add").count()
        no_h_scroll(page)
        shot(page, f"model-card-{width}")
        card.locator("button[data-hub=history-side][data-id=under]").click()
        card.locator(".h-model-band").wait_for(state="detached", timeout=3000)
        assert not card.locator(".h-dec-stake").count()
        assert not page.errors
    finally:
        c.close()
