"""Research rows must display both the sample window and Over-Under counts."""
import pytest

from tests.test_ui_v3_board_browser import browser, env, open_board  # noqa: F401


@pytest.mark.parametrize("current", [True, False], ids=["member", "classic"])
def test_soccer_form_labels(browser, env, monkeypatch, current):
    import workspace_expansion as adapter
    import workspace_sports
    from tests.test_expansion_main_board import source

    monkeypatch.setenv("SCOUT_SOCCER_ENABLED", "1")
    monkeypatch.setenv("SCOUT_TENNIS_ENABLED", "1")
    monkeypatch.setenv("SCOUT_CARDS_1223", "1" if current else "0")
    original = workspace_sports.call
    docs = {s: source(s) for s in adapter.SPORTS}
    monkeypatch.setattr(workspace_sports, "call", lambda srv, path, query=None, **kw: (docs[query["sport"]], None)
                        if path == "/api/sports/expansion/board" else original(srv, path, query, **kw))
    c, p = open_board(browser, env, monkeypatch, "/#all-sports", {"width": 320, "height": 844}, "dark")
    try:
        p.locator("#hub-sports [data-hub=sport][data-id=soccer]").click()
        strip = p.locator("#hub-rows>tr[data-record^=soccer] .h-c-hits:visible").first
        strip.wait_for(state="visible")
        p.evaluate("document.fonts.ready")
        bad = {}
        for width in (320, 360, 390, 430, 768):
            p.set_viewport_size({"width": width, "height": 844})
            p.wait_for_timeout(300)
            cells = strip.evaluate("""strip => Array.from(strip.querySelectorAll('.h-strip-cell,.pc-w'))
                .map(e => [e.dataset.label || e.querySelector('small').textContent, e.clientWidth, e.scrollWidth])""")
            # Source contains 20 games and no head-to-head or season sample.
            # The modern card omits empty cells. Classic can hide just those
            # two on narrow screens. Every real sample must remain readable.
            assert [label for label, w, _ in cells if w and label.startswith("L")] == [
                "L5 O-U", "L10 O-U", "L20 O-U"], cells
            assert len(cells) == (3 if current else 5), cells
            assert all("O-U" in label and (client > 0 or width < 640 and label in ("SZN O-U", "H2H O-U"))
                       for label, client, _ in cells), cells
            if any(scroll > client + 1 for _, client, scroll in cells):
                bad[width] = cells
        assert not bad, bad
    finally:
        c.close()
