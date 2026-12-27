"""os-l1 on the page for soccer, whose rows can carry a held-back chance: the letter shows and no number gives that chance away."""
import pytest

from tests import test_workspace_newsports_1211_browser as nb
from tests.test_every_track_1223 import get
from tests.test_every_track_1223_browser import DESK, PHONE, browser, env, every, exp, page_env  # noqa: F401
from tests.test_one_sided_letter_1227_browser import SAID, card_says, shot


@pytest.fixture(autouse=True)
def todays_design(monkeypatch):
    monkeypatch.setenv("SCOUT_UI_V3", "1")


@pytest.mark.parametrize("held", [True, False], ids=["held", "open"])
@pytest.mark.parametrize("size", [PHONE, DESK], ids=["phone", "desktop"])
def test_a_soccer_row_shows_the_letter_and_never_a_held_back_number(browser, exp, every, monkeypatch, size, held):  # noqa: F811
    """The row as the server sends it (tests/test_one_sided_letter_1227.py): the model's own Under chance is too extreme to print, so neither
    it nor the sold side's, which would give it away, is on the board."""
    status, doc = get(exp, "board?sport=soccer")
    assert status == 200
    r = doc["records"][0]
    r["offer"].update(over=dict(r["offer"]["over"], offered=True), under=dict(r["offer"]["under"], offered=False))
    r["scout"].pop("personal_side", None)
    r["scout"].update(side="over", grade="D", units=0, units_model=0, p_side=.093 if held else .28, p_over=.093 if held else .28, p_under=None if held else .72, hold=None, no_stake="model_zero",
                      stake_reason=SAID, offer_fact=dict(kind="model_side_not_offered", actionable=False, text="Only Over offered", model_side="under",
                                                         **(dict(label="Model: Under · only Over offered", chance_withheld=True) if held else
                                                            dict(label="Model: Under 72.0% · only Over offered", model_p=.72))))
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
        text = " ".join(row.inner_text().replace("↘", "").split()).casefold()
        name = f"soccer-{size['width']}-{'held' if held else 'open'}"
        shot(page, name + "-board")
        assert ("model: under only over offered" if held else "model: under 72.0% only over offered") in text and row.locator(".h-grade").all_inner_texts() == ["D"], text
        assert not any(n in text for n in ("9.3%", "90.7%", "9%", "91%")), text
        row.locator(".h-player").first.click()
        page.locator("#hub-decision .v3p-sk b").wait_for(state="attached", timeout=15000)
        page.wait_for_timeout(500)
        if held:
            card = " ".join(page.locator("#hub-card").inner_text().split())
            assert "Over D" in card and not any(n in card for n in ("9.3%", "90.7%")), card[:900]
        else:
            for side, got in card_says(page, name).items():
                assert (got["bad"], got["grade"], got["stake"], got["tag"]) == ([], "Over D", "0U", 0), (side, got)
        assert not page.errors
    finally:
        c.close()
