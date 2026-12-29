"""The history label stays distinct from the current draw on the board and card."""
from datetime import datetime, timedelta, timezone

import pytest

import workspace_expansion as web
from offer_contracts import expansion_context, tennis_challenger_log as log
from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_expansion_main_board import expansion  # noqa: F401
from tests.test_tennis_dynamic_links_1226 import offer
from tests.test_ui_v3_board_browser import ROW


@pytest.mark.parametrize("width,available", [(390, True), (1300, True), (390, False)])
def test_itf_history_scope_in_member_view(phone, expansion, monkeypatch, width, available):
    now = datetime.now(timezone.utc)
    seen, start = now.isoformat(), (now + timedelta(hours=1)).isoformat()
    o = dict(offer("underdog"), player="Alex First", opponent="Andre Second",
             player_id="tennis:underdog:aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
             tour=None, competition="ITF (M)", scope="set1", label="1st Set Games Won", line=4.5,
             match="First vs Second", offer_id="one", revision="r", start=start, observed_at=seen,
             sides={"over": {"multiplier": 1.0}, "under": {"multiplier": 1.0}})
    facts = dict(scope="set1", games=[], identity=None, checked_at=seen, fixture_binding=expansion_context.binding(o))
    if available:
        me, other = "atp:player:365scores:10", "atp:player:365scores:11"
        monkeypatch.setitem(log._PLAYERS, o["player_id"], (o["player"], me))
        eid = "atp:365scores:atp_challenger:500:1"
        g = dict(event_id=eid, value=6, source="365scores", opponent="Past Rival",
                 date=(now - timedelta(days=1)).isoformat(), known_at=seen)
        facts["athlete_log"] = dict(athlete=me, competition=log.LEVEL, binding=facts["fixture_binding"],
                                    as_of=seen, games=[g], first_sets={eid: [other, [6, 6], [4, 2], 12, seen]})
    expansion["tennis"] = dict(sport="tennis", offers=[o], research_at=seen, built_at=seen,
                               research={web._key(o): facts}, sources={"underdog": dict(ok=True, checked_at=seen)})
    monkeypatch.setenv("SCOUT_RESEARCH_SAMPLES_1226", "1")
    p = phone(w=width, h=820, theme="dark", path="/#/board?sport=tennis", wait=None)
    row = p.locator(ROW).filter(has_text=o["player"]).first
    row.wait_for(state="visible")
    if available:
        row.locator('[title*="ATP Challenger first sets only."]').first.wait_for(state="attached")
        if width < 1000:
            assert "Challenger" in row.inner_text()
    row.locator(".h-player").first.click()
    detail = p.locator("#hub-detail")
    expected = log.NOTE if available else "No verified first-set results"
    detail.get_by_text(expected, exact=False).first.wait_for(state="visible")
    assert not p.errors
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
