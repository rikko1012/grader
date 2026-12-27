"""os-l1 on the page for soccer, whose rows can carry a held-back chance: the letter shows and no number gives that chance away."""
import pytest

from tests import test_workspace_newsports_1211_browser as nb
from tests.test_every_track_1223 import get
from tests.test_every_track_1223_browser import DESK, PHONE, browser, env, every, exp, page_env  # noqa: F401
from tests.test_one_sided_letter_1227_browser import SAID, shot


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1440"])
def test_a_soccer_row_with_a_held_back_chance_shows_the_letter_and_no_number(browser, exp, every, monkeypatch, size):  # noqa: F811
    """The row as the server sends it (tests/test_one_sided_letter_1227.py): the model's own Under chance is too extreme to print, so neither
    it nor the sold side's, which would give it away, is on the board."""
    status, doc = get(exp, "board?sport=soccer")
    assert status == 200
    r = doc["records"][0]
    r["offer"].update(over=dict(r["offer"]["over"], offered=True), under=dict(r["offer"]["under"], offered=False))
    r["scout"].pop("personal_side", None)
    r["scout"].update(side="over", grade="D", units=0, units_model=0, p_side=.093, p_over=.093, p_under=None, hold=None, no_stake="model_zero",
                      stake_reason=SAID, offer_fact=dict(kind="model_side_not_offered", actionable=False, text="Only Over offered", model_side="under",
                                                         label="Model: Under · only Over offered", chance_withheld=True))
    r.update(slip_ok=False, research_only=True)
    plain = nb.context

    def routed(*a):
        c = plain(*a)
        c.route("**/api/upgrade/board?sport=soccer*", lambda route: route.fulfill(json=doc))
        return c

    monkeypatch.setattr(nb, "context", routed)
    c, page = nb.open_board(browser, exp, size, "soccer")
    try:
        row = page.locator("#hub-table tr[data-record]").filter(has_text=r["player"]["name"]).first
        row.wait_for(timeout=10000)
        text = " ".join(row.inner_text().split()).casefold()
        shot(page, f"soccer-board-{size['width']}")
        assert "model: under only over offered" in text and row.locator(".h-grade").all_inner_texts() == ["D"], text
        assert not any(n in text for n in ("9.3%", "90.7%", "9%", "91%")), text
        assert not page.errors
    finally:
        c.close()
