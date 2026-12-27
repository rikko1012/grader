"""gen-2 in a real browser: an NBA board whose own letters are held back, the letters members see on it, Auto-build -> My slip -> Track ->
My picks with the board's grade, chance and stake. V3_SHOTS=<folder> keeps the pictures."""
import pytest

from tests.test_every_track_1223 import mine, setup
from tests.test_every_track_1223_browser import env  # noqa: F401
from tests.test_gen_board_letters_1224 import OWN, put, rows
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


@pytest.mark.parametrize("w,h,own", [(390, 763, None), (1440, 900, None), (390, 763, dict(ga="ga-1"))])
def test_a_made_nba_slip_is_opened_and_tracked_with_the_boards_numbers(browser, nba, monkeypatch, w, h, own):  # noqa: F811
    if own and own.get("ga"):
        # The archived display-only example has explicit empty samples.
        # Verify legacy receipts under rollback and check the current UI separately.
        monkeypatch.setenv("SCOUT_ZERO_UNSUPPORTED_HISTORY", "0")
        monkeypatch.setenv("SCOUT_UNITS_ALL", "0")
    if own:                                                          # the sport's own A, opened without a stake of its own
        put(nba, rows(8, x=dict(OWN, pl=.72, **own)))
    c, p = v3_page(browser, nba, monkeypatch, "slips", {"width": w, "height": h}, "dark")
    try:
        studio(p, nba)
        tick(p, "nba")
        said = build(p)
        assert "slips generated and rechecked" in said, said
        assert not p.locator(".h-batch-state").inner_text().startswith("Needs")
        made = p.locator("#hub-generated").inner_text()
        assert "Too few" not in made and "excluded" not in made, made
        amounts = p.locator("#hub-generated .h-gen-stake").all_inner_texts()
        assert amounts and all(("Board stake " if own else "Stake ") in label and not label.endswith(" 0U") for label in amounts), amounts
        if own:
            assert "0U for this entry" in made, made
        no_h_scroll(p)
        shot(p, f"gen2-made-{w}")
        p.locator("#hub-generated [data-hub=use-generated]").first.click()
        p.locator("[role=tab][data-hub=studio-tab][data-id=slip]").click()
        p.wait_for_selector("#hub-studio-body .u-entry.ready", timeout=20000)
        if own:
            p.wait_for_function("()=>{const x=[...document.querySelectorAll('#hub-studio-body .u-leg .sb-stake')];return x.length===2&&x.every(e=>e.textContent.trim()==='Board stake 1U')}",
                                timeout=20000)                       # slips.js draws it a frame after the pick
        shot(p, f"gen2-slip-{w}-{next(iter(own or {}), 'held')}")
        p.locator('#hub-studio-body [data-u="track"]').first.click()
        p.wait_for_selector("#hub-studio-body .u-note.good", timeout=20000)
        got = mine(nba, OWNER)["receipts"]
        assert got and all(v["sport"] == "nba" and v["grade"] in ("A", "B") and v["units"] > 0 and v["displayed_p"] for v in got), got
        assert not p.errors
    finally:
        c.close()


@pytest.mark.parametrize("own,guard", [
    (dict(ga="ga-1"), "1"), (dict(pe=False), "1"), (dict(pb=True), "1"),
    (dict(pe=False), "0"), (dict(pb=True), "0"),
])
def test_phone_respects_missing_history_and_offer_holds(browser, nba, monkeypatch, own, guard):
    # A high letter cannot clear an explicit price or push hold, even on
    # the older history policy that can display a separate board allocation.
    monkeypatch.setenv("SCOUT_ZERO_UNSUPPORTED_HISTORY", guard)
    put(nba, rows(8, x=dict(OWN, pl=.72, **own)))
    c, p = v3_page(browser, nba, monkeypatch, "slips", {"width":390, "height":763}, "dark")
    try:
        studio(p, nba)
        tick(p, "nba")
        assert "No eligible legs" in build(p)
        assert p.locator("#hub-generated [data-hub=use-generated]").count() == 0
        assert not mine(nba, OWNER)["receipts"]
        no_h_scroll(p)
        assert not p.errors
    finally:
        c.close()
