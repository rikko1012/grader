"""Check both Compare selects with the hub's shared form styles loaded."""
from tests.test_player_splits_browser import browser, env, open_fixture, switches  # noqa: F401


def test_comparison_selects_follow_card_theme(browser, env, monkeypatch):
    c, p = open_fixture(browser, env, monkeypatch, theme="light", sport="nba", mode="details")
    try:
        p.wait_for_function("document.querySelector('.v3s-count')?.textContent.includes('of 24')")
        p.locator('.pgs-quick [data-study-go="conditions"]').click()
        metric = p.locator('[data-study-change="metric"]')
        metric.select_option("home")
        assert metric.locator("option:checked").inner_text() == "Venue"
        metric.select_option("minutes")
        selects = p.locator("#hub-detail .pgs-select select")
        assert selects.count() == 2
        p.emulate_media(color_scheme="light")
        for theme in ("light", "dark", None):
            p.evaluate("""theme => {
                if (theme) document.documentElement.dataset.theme = theme;
                else document.documentElement.removeAttribute('data-theme');
            }""", theme)
            ratios = selects.evaluate_all(r"""nodes => {
                const luminance = rgb => rgb.match(/\d+/g).slice(0,3).map(Number)
                    .map(v => v / 255).map(v => v <= 0.04045 ? v/12.92 : ((v+0.055)/1.055)**2.4)
                    .reduce((sum,v,i) => sum + v * [0.2126,0.7152,0.0722][i], 0);
                return nodes.map(n => {
                    const s = getComputedStyle(n), a = luminance(s.color), b = luminance(s.backgroundColor);
                    return (Math.max(a,b)+0.05) / (Math.min(a,b)+0.05);
                });
            }""")
            assert min(ratios) >= 4.5, (theme, ratios)
    finally:
        c.close()
