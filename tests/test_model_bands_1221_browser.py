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
        assert "model estimate" in (band.inner_text() + (band.get_attribute("title") or "")).lower()        # the phone card (cards-1223) shows the letter alone
        assert not row.locator(".h-grade").count()
        no_h_scroll(page)
        if width < 640:
            boxes = row.evaluate("""r => {
                const box = s => r.querySelector(s).getBoundingClientRect();
                const letter = box('.h-model-band b'), stake = box('.pc-stake'), name = box('.pc-name');
                return [letter.width > 0, letter.right <= stake.left, name.bottom <= letter.top, name.bottom <= stake.top];
            }""")
            assert all(boxes), boxes
        # repair-1222: on the board the chip is drawn exactly like a grade chip of the same letter, in both themes, and
        # every letter reads at 4.5:1 or better on its own badge (the amber C once measured 1.8:1 in light theme)
        look = page.evaluate("""() => {
            const cell = document.querySelector('#hub-table tr[data-record] .h-model-band').parentElement, root = document.documentElement, was = root.dataset.theme;
            const ctx = Object.assign(document.createElement('canvas'), {width: 1, height: 1}).getContext('2d', {willReadFrequently: true});
            const flat = list => { ctx.clearRect(0, 0, 1, 1); list.forEach(c => { ctx.fillStyle = c; ctx.fillRect(0, 0, 1, 1); }); return [...ctx.getImageData(0, 0, 1, 1).data].slice(0, 3); };
            const lum = c => { const [r, g, b] = c.map(v => { v /= 255; return v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; }); return .2126 * r + .7152 * g + .0722 * b; };
            const read = e => { const s = getComputedStyle(e), under = []; for (let a = e; a; a = a.parentElement) under.unshift(getComputedStyle(a).backgroundColor);
                const x = lum(flat(under)), y = lum(flat([...under, s.color]));
                return {look: [s.color, s.backgroundColor, s.boxShadow, s.borderColor, s.borderWidth, s.borderRadius, s.font, s.height, s.padding], ratio: (Math.max(x, y) + .05) / (Math.min(x, y) + .05)}; };
            const out = [];
            for (const theme of ['dark', 'light']) { root.dataset.theme = theme;
                for (const k of ['a', 'b', 'c']) {
                    const grade = Object.assign(document.createElement('span'), {className: 'h-grade h-grade-' + k, textContent: k.toUpperCase()});
                    const band = Object.assign(document.createElement('span'), {className: 'h-model-band', innerHTML: '<b class="h-band-' + k + '">' + k.toUpperCase() + '</b>'});
                    cell.append(grade, band); out.push([theme, k, read(grade), read(band.firstChild)]); grade.remove(); band.remove(); } }
            root.dataset.theme = was; return out; }""")
        assert band.locator("b").get_attribute("class") == "h-band-a"
        for theme, letter, grade, model in look:
            assert grade["look"] == model["look"], (theme, letter)
            assert grade["ratio"] >= 4.5, (theme, letter, grade)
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
