"""Hold the first real local Genie response while switching the selected offer."""
import pytest

from tests.test_launch_board_browser import FLAGS, ROW
from tests.test_upgrade_browser import PHONE, browser, cs2_board, ctx, env, open_genie, open_page  # noqa: F401

HOLD_FIRST = """
const nativeFetch = window.fetch.bind(window);
window.fetch = async (...args) => {
  const response = await nativeFetch(...args);
  if (new URL(response.url).pathname === '/api/upgrade/genie' && !window.firstReply) {
    window.firstReply = await response.clone().json();
    await new Promise(resolve => { window.releaseAnswer = resolve; });
  }
  return response;
};
"""


@pytest.mark.parametrize("hub", [True, False], ids=["card-side", "drawer-line"])
def test_a_late_answer_is_discarded_and_the_new_selection_answers(ctx, env, monkeypatch, hub):  # noqa: F811
    monkeypatch.setenv("SCOUT_GENIE", "1")
    monkeypatch.setenv("SCOUT_GENIE_AI", "0")
    ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(env.url + "/") else r.abort())
    ctx.add_init_script(HOLD_FIRST)
    ctx.add_init_script("localStorage.setItem('scout-tour-v1', 'seen')")
    if hub:
        for flag in FLAGS:
            monkeypatch.setenv(flag, "1")
        monkeypatch.setenv("SCOUT_CARD_LAYOUT", "3")
        p = open_page(ctx, env, "/#/board?sport=cs2", PHONE)
        p.locator(ROW).filter(has_text="vargo").first.locator(".h-player").click()
        p.locator("#hub-detail .v3p-tabs3 [data-v3p-tab=ask]").click()
        switch = '#hub-decision .h-side-toggle button[aria-pressed=false]'
        root = "#hub-ask"
    else:
        p = cs2_board(ctx, env, PHONE)
        open_genie(p)
        switch = "#u-drawer .u-lines [data-u=pline][aria-pressed=false]"
        root = "#u-ask"
    p.set_default_timeout(7000)
    sent = []
    p.on("request", lambda r: sent.append(r.post_data_json) if r.url.endswith("/api/upgrade/genie") else None)
    question, answer = p.locator(root + "-q"), p.locator(root + "-out")
    question.fill("What is the projection?")
    question.press("Enter")
    p.wait_for_function("!!window.releaseAnswer")
    first = p.evaluate("window.firstReply")
    assert first.get("sentences"), first
    assert p.locator(root + ' [type=submit][aria-disabled=true]').count() == 1
    p.locator(switch).first.click()
    p.wait_for_selector(root + " [type=submit]:not([aria-disabled=true])")
    p.evaluate("() => { window.releaseAnswer(); return new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))); }")
    assert answer.inner_text().strip() == "" and not answer.locator(".u-skel").count()
    assert question.input_value() == ""
    question.fill("How often did this line hit?")
    with p.expect_response("**/api/upgrade/genie") as fresh:
        question.press("Enter")
    result = fresh.value.json()
    assert result.get("sentences"), result
    p.wait_for_selector(root + "-out p")
    assert len(sent) == 2 and "context" not in sent[1]
    field = "side" if hub else "id"
    assert sent[0][field] != sent[1][field]
    assert "of the last" in answer.inner_text() or "recent results" in answer.inner_text()
    assert not p.errors
