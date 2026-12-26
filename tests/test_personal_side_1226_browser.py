"""Check personal-only soccer and tennis estimates on the member's current draft and receipt."""
import pytest

from tests.test_every_track_1223_browser import (PHONE, against, browser, env, every, exp, page_env, rows_of, way)  # noqa: F401
from tests import test_ui_v3_browser as ui


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
def test_checked_personal_display_on_drafts(browser, exp, every, sport, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SCOUT_DRAFT_TERMS", "1")
    regular = ui.context

    def local(*args):
        ctx = regular(*args)
        ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(exp.url + "/") else r.abort())
        return ctx

    monkeypatch.setattr(ui, "context", local)
    against(exp, sport, 0)
    row = next(r for r in rows_of(exp, sport) if r["scout"].get("personal_side"))
    assert row["research_only"] and row["slip_ok"] is False and row["scout"]["p_side"] == .4

    def settle():
        exp.exp["settle"][f"fc-{sport}-0"] = {"line": 2.5, "actual": 4, "known_at": "2026-12-24T01:00:00Z", "review_id": "r1"}
        return 4
    way(browser, exp, monkeypatch, sport, row, PHONE, settle, from_card=True)
