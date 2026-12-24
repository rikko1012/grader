"""gen-2 in a real browser: an NBA board whose own letters are held back, the letters members see on it, Auto-build -> My slip -> Track ->
My picks with the board's grade, chance and stake. V3_SHOTS=<folder> keeps the pictures."""
import pytest

from tests.test_every_track_1223 import mine, setup
from tests.test_every_track_1223_browser import env  # noqa: F401
from tests.test_gen_board_letters_1224 import put, rows
from tests.test_gen_sports_1223_browser import build, studio, tick
from tests.test_ui_v3_browser import v3_page, shot
from tests.test_upgrade_browser import OWNER, browser, no_h_scroll  # noqa: F401
from tests.test_upgrade_browser import env as page_env  # noqa: F401


@pytest.fixture
def nba(env, monkeypatch):  # noqa: F811
    import grade_every
    import league_ready
    league_ready.reset()
    setup(env, monkeypatch)
    env.src = {"books": []}
    monkeypatch.setenv("SLIP_QUALITY_V2", "1")
    put(env, rows(8, own=0))
    yield env
    grade_every.reset()


@pytest.mark.parametrize("w,h", [(390, 763), (1440, 900)])
def test_a_made_nba_slip_is_opened_and_tracked_with_the_boards_numbers(browser, nba, monkeypatch, w, h):  # noqa: F811
    c, p = v3_page(browser, nba, monkeypatch, "slips", {"width": w, "height": h}, "dark")
    try:
        studio(p, nba)
        tick(p, "nba")
        said = build(p)
        assert "slips generated and rechecked" in said, said
        assert not p.locator(".h-batch-state").inner_text().startswith("Needs")
        made = p.locator("#hub-generated").inner_text()
        assert "Stake " in made and "0U" not in made.replace("0.5U", "") and "Too few" not in made and "excluded" not in made, made
        no_h_scroll(p)
        shot(p, f"gen2-made-{w}")
        p.locator("#hub-generated [data-hub=use-generated]").first.click()
        p.locator("[role=tab][data-hub=studio-tab][data-id=slip]").click()
        p.wait_for_selector("#hub-studio-body .u-entry.ready", timeout=20000)
        shot(p, f"gen2-slip-{w}")
        p.locator('#hub-studio-body [data-u="track"]').first.click()
        p.wait_for_selector("#hub-studio-body .u-note.good", timeout=20000)
        got = mine(nba, OWNER)["receipts"]
        assert got and all(v["sport"] == "nba" and v["grade"] in ("A", "B") and v["units"] > 0 and v["displayed_p"] for v in got), got
        assert not p.errors
    finally:
        c.close()
