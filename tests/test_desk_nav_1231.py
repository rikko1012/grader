"""The v3 More sheet exposes each member desk exactly once under Research."""
import pytest

from tests.test_tools_nba_browser import DESK, PHONE, browser, env, go  # noqa: F401

DEST = {"markets": "Market Desk", "dfs": "DFS lineups"}
MORE = "#sc-v3-more"
RESEARCH = MORE + ' [role=group][aria-label="Research"]'


def open_more(p):
    p.locator("[data-v3=more]:visible").first.click()
    p.locator(RESEARCH).wait_for(state="visible")


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["phone", "desktop"])
def test_one_native_destination_with_its_own_icon(go, size):  # noqa: F811
    p = go("/#/tools", size)
    p.wait_for_selector("#hub-tools-body .h-tool-grid")
    # Multiple links to an individual panel must leave the main link intact.
    p.evaluate("""() => {
      const original = document.querySelector('#hub-more [href="/#/tools?v3=markets"]');
      const copy = original.cloneNode(true);
      copy.href='/#/tools?v3=markets&panel=pickem&lg=nba';
      original.parentNode.appendChild(copy);
    }""")
    open_more(p)
    for key, label in DEST.items():
        assert p.locator(MORE).get_by_text(label, exact=True).count() == 1
        button = p.locator(RESEARCH + f" [data-v3-more-key={key}]")
        assert button.count() == 1 and button.inner_text().strip() == label
        assert button.locator("svg").count() == 1
        assert button.evaluate("""(b,k) => {
            const div = document.createElement('div');
            div.innerHTML = ScoutV3.ICON[k];
            return b.querySelector('svg').isEqualNode(div.firstChild);
        }""", key)
        assert p.locator(f'#hub-tools-body a[href="/#/tools?v3={key}"]').count() == 1
    p.keyboard.press("Escape")
    assert p.locator(MORE).is_hidden()


@pytest.mark.parametrize("enabled", [True, False])
def test_direct_recovery_links_only_with_new_tools(go, monkeypatch, enabled):  # noqa: F811
    monkeypatch.setenv("SCOUT_TOOLS_NEW", "1" if enabled else "0")
    p = go("/#/board")
    p.context.route("**/upgrade/hub.js*", lambda r: r.abort())
    p.reload()
    p.wait_for_selector("[data-v3=more]", state="attached")
    assert p.locator("#u-hub").count() == 0
    p.evaluate("document.querySelector('[data-v3=more]').click()")
    p.locator(RESEARCH).wait_for(state="attached")
    for key, label in DEST.items():
        assert p.locator(MORE).get_by_text(label, exact=True).count() == int(enabled)
        assert p.locator(f'{MORE} a[href*="view=classic#{key}"]').count() == 0
        if enabled:
            link = p.locator(f'{RESEARCH} a[href="/#/tools?v3={key}"]')
            assert link.count() == 1 and label in link.text_content()
            assert link.locator("svg").count() == 1
            assert not link.get_attribute("target")


def test_existing_hub_does_not_advertise_an_unavailable_tool(go, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SCOUT_TOOLS_NEW", "0")
    p = go("/#/tools")
    p.wait_for_selector("#hub-tools-body .h-tool-grid")
    open_more(p)
    for key, label in DEST.items():
        assert p.locator(f'[href*="v3={key}"]').count() == 0
        assert p.locator(MORE).get_by_text(label, exact=True).count() == 0
