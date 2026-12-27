"""Phone board and player card keep the published grade and explain its allocation."""
import re
import time
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_board_first_1222 import board_of, stamp
from tests.test_cards_1223_browser import record


def _serve(page, row):
    page.add_init_script("""window.advanceTo = at => {
        const t = Date.now() + at - window.scoutNow();
        Date.now = () => t;
        document.dispatchEvent(new Event("visibilitychange"));
    }""")
    def serve(route):
        url = urlsplit(route.request.url)
        if url.hostname not in ("127.0.0.1", "localhost"):
            return route.abort()
        if url.path == "/api/upgrade/me":
            res = route.fetch()
            me = res.json()
            me["sports"] = {"nba": True}
            me["features"].update(draft_terms=True, every_track=True, gen_board=True)
            return route.fulfill(response=res, json=me)
        if url.path == "/api/upgrade/board":
            return route.fulfill(content_type="application/json", body=board_of([row], board_at=stamp(time.time())))
        if url.path == "/api/upgrade/line":
            assert parse_qs(url.query)["id"] == [row["offer"]["offer_id"]]
            return route.fulfill(json={"record": row, "history": {"series": []}})
        if url.path in ("/api/upgrade/board-first", "/api/upgrade/lines"):
            return route.fulfill(status=404, json={})
        if url.path.startswith("/img/"):
            return route.fulfill(json={"p": {}, "n": {}, "tn": {}})
        return route.fallback()

    page.route("**/*", serve)


@pytest.mark.parametrize("width,hold,grade,reason", [
    (320, "no_edge", "Lean", "The book price leaves no edge. Stake 0U."),
    (390, "push_basis", "Lean", "The grade depends on excluding pushes. Stake 0U."),
    (430, "grade_only", "B", "This grade is for research only. Stake 0U."),
    (320, None, "B", "Board stake 0.5U. The sport model assigned 0U."),
], ids=["no-edge", "excluding-pushes", "grade-only", "board-stake"])
def test_phone_stake_explanation_follows_the_offered_side(phone, monkeypatch, width, hold, grade, reason):
    monkeypatch.setenv("SCOUT_BOARD_FIRST", "0")
    amount = "0U" if hold else "0.5U"
    scout = dict(units_model=0, stake_reason=reason)
    if grade == "B":
        scout["ga"] = "ga-1"
    if hold:
        scout["no_stake"] = hold
    else:
        scout["stake_basis"] = "board"
        scout["stake_until"] = int(time.time()) + 50
    push = hold == "push_basis"
    if push:
        scout.update(p_under=.42, p_push=.08, chance_basis="excl_push",
                     shown=dict(basis="excl_push", p_side=.5435, p_over=.5435, p_under=.4565, p_push=.08))
    row = record(1, "Marlon Reyes", grade=grade, line=22 if push else 22.5, p=.5 if push else .602,
                 units=0 if hold else .5, scout=scout, slip_ok=not hold, research_only=bool(hold))
    page = phone("/#/board?sport=nba", w=width, setup=lambda p: _serve(p, row))
    card = page.locator('#hub-rows>tr.pg-card[data-record="nba|prizepicks|o1"]')
    card.wait_for()
    chance, label = ("54.4%" if push else "60.2%"), ("Lean Over" if grade == "Lean" else grade)
    seal = card.locator(".pc-seal")
    badge = seal.locator(".pc-stake b")
    letter = seal.locator(".h-grade, .h-model-band > b")
    assert badge.is_visible() and badge.inner_text() == amount
    assert letter.is_visible() and letter.inner_text() == label
    assert chance in seal.inner_text()
    assert badge.evaluate("""e => {
      const b = e.getBoundingClientRect(), cell = e.closest('td').getBoundingClientRect();
      return b.width > 0 && b.height >= 10 && b.left >= cell.left && b.right <= cell.right + 1;
    }""")
    card.locator(".h-player").tap()
    decision = page.locator("#hub-decision")
    units = decision.locator(".v3p-sk > b")
    units.wait_for()
    assert units.inner_text() == amount
    assert decision.locator(".h-dec-chance > b").inner_text() == chance
    assert decision.locator(".h-dec-pick").inner_text().strip() == label
    note = decision.locator(".h-allocation")
    assert note.is_visible() and note.inner_text() == reason, decision.inner_text()
    page.wait_for_function("() => Math.abs(document.getElementById('hub-detail').getBoundingClientRect().left) < 1")      # the card slides in for a quarter of a second
    assert note.evaluate("""el => {
      const b = el.getBoundingClientRect();
      return el.scrollWidth <= el.clientWidth + 1 && b.left >= -1 && b.right <= innerWidth + 1;
    }""")
    if hold:
        assert not re.search(r"\b(?:[1-9]\d*(?:\.\d+)?|0\.\d+)U\b", decision.inner_text())
    decision.locator('[data-hub="history-side"][data-id="under"]').tap()
    assert not note.count() and units.inner_text() == "—"
    decision.locator('[data-hub="history-side"][data-id="over"]').tap()
    assert note.inner_text() == reason and units.inner_text() == amount
    if not hold:
        page.wait_for_load_state("networkidle")
        page.evaluate("t => advanceTo(t)", scout["stake_until"] * 1000 - 1)
        assert units.inner_text() == "0.5U" and badge.inner_text() == "0.5U"
        page.evaluate("t => advanceTo(t)", scout["stake_until"] * 1000)
        assert units.inner_text() == "0U" and badge.inner_text() == "0U"
        assert "expired" in note.inner_text() and "0.5U" not in decision.inner_text()
        assert chance in seal.inner_text() and label in letter.inner_text()
    assert not page.errors
