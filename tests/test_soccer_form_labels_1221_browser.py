"""Research rows must display both the sample window and Over-Under counts."""
import pytest

from tests.test_ui_v3_board_browser import browser, env, open_board  # noqa: F401


@pytest.mark.usefixtures("old_card")
def test_soccer_form_labels(browser, env, monkeypatch):
    import workspace_expansion as adapter
    import workspace_sports
    from tests.test_expansion_main_board import source

    monkeypatch.setenv("SCOUT_SOCCER_ENABLED", "1")
    monkeypatch.setenv("SCOUT_TENNIS_ENABLED", "1")
    original = workspace_sports.call
    docs = {s: source(s) for s in adapter.SPORTS}
    monkeypatch.setattr(workspace_sports, "call", lambda srv, path, query=None, **kw: (docs[query["sport"]], None)
                        if path == "/api/sports/expansion/board" else original(srv, path, query, **kw))
    c, p = open_board(browser, env, monkeypatch, "/#all-sports", {"width": 320, "height": 844}, "dark")
    try:
        p.locator("#hub-sports [data-hub=sport][data-id=soccer]").click()
        strip = p.locator("#hub-rows>tr[data-record^=soccer] .h-strip").first
        strip.wait_for(state="visible")
        p.evaluate("document.fonts.ready")
        bad = {}
        for width in (320, 360, 390, 430, 768):
            p.set_viewport_size({"width": width, "height": 844})
            p.wait_for_timeout(300)
            cells = strip.evaluate("""strip => Array.from(strip.querySelectorAll('.h-strip-cell'))
                .map(e => [e.dataset.label, e.clientWidth, e.scrollWidth])""")
            assert len(cells) == 5 and all("O-U" in label and client > 0 for label, client, _ in cells), cells
            if any(scroll > client + 1 for _, client, scroll in cells):
                bad[width] = cells
        assert not bad, bad
    finally:
        c.close()
