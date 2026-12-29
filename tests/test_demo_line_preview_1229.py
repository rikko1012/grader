"""Demo issue reports can be previewed without ever sending a member report."""
import pytest
import whop_auth
import workspace_api
from tests.test_board_parity_browser import board, parity_on, flags  # noqa: F401
from tests.test_upgrade_browser import browser, ctx, env, no_h_scroll  # noqa: F401


@pytest.mark.parametrize("width,enabled", [(320, True), (390, False), (1280, True)])
def test_private_preview(ctx, env, monkeypatch, width, enabled):
    if enabled:
        parity_on(monkeypatch)
    monkeypatch.setattr(whop_auth, "session", lambda raw: dict(
        user="demo_" + "a"*32, ok=True, name="Prop Grader Demo",
        billing_provider="demo", reviewer=True) if raw else None)
    workspace_api.reset()
    calls = []
    ctx.on("request", lambda r: calls.append(r.url) if "report-problem" in r.url else None)
    p = board(ctx, env, {"width":width, "height":760})
    p.locator("#hub-q").fill("vargo")
    p.locator("#hub-rows .h-player").first.click()
    p.wait_for_selector("#hub-detail [data-hub=detail-add]", timeout=15000)
    step = p.locator("#hub-detail [data-hub=report-open]")
    if not enabled:
        assert not step.count() and not p.locator("#hub-report-dialog").count()
        return
    step.click()
    dlg = p.locator("#hub-report-dialog")
    assert "Private demo" in dlg.inner_text()
    reason, note = p.locator("#hub-report-reason"), p.locator("#hub-report-note")
    reason.select_option("stats")
    note.fill("<b>Check form</b>")
    dlg.get_by_text("Preview report", exact=True).click()
    assert "Wrong past results" in dlg.locator("[role=status]").inner_text()
    assert "<b>Check form</b>" in dlg.locator("[role=status]").inner_text()
    assert not dlg.locator("[role=status] b").count()
    note.fill("Other result")
    assert dlg.locator("[role=status]").inner_text()==""
    dlg.get_by_text("Preview report", exact=True).click()
    dlg.get_by_text("Done", exact=True).click()
    dlg.wait_for(state="hidden")
    step.click()
    assert note.input_value()=="" and not dlg.locator("[role=status]").inner_text()
    dlg.get_by_text("Cancel", exact=True).click()
    assert not calls and not p.errors
    no_h_scroll(p)
