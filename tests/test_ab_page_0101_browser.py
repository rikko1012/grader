"""ab-page-0101 in a real phone page, with the offered-price switches on as live: Auto-build -> the slip opened -> Track -> My picks, on picks
the price check alone put at 0U. The server made these slips before and the page dropped every one. V3_SHOTS=<folder> keeps the pictures."""
import re

import pytest

import grade_every
from tests.test_ab_letters_0101 import flip, live  # noqa: F401
from tests.test_every_track_1223 import mine
from tests.test_every_track_1223_browser import env  # noqa: F401
from tests.test_every_track_sports_1223 import every  # noqa: F401
from tests.test_gen_board_letters_1224 import put, rows
from tests.test_gen_board_letters_1224_browser import nba  # noqa: F401
from tests.test_gen_sports_1223_browser import build, gen, studio, tick  # noqa: F401
from tests.test_ui_v3_browser import v3_page, shot
from tests.test_upgrade_browser import OWNER, browser, no_h_scroll  # noqa: F401
from tests.test_upgrade_browser import env as page_env  # noqa: F401
from tests.test_workspace_newsports_1211 import ns  # noqa: F401

PHONE = {"width": 402, "height": 778}


def made_and_tracked(p, fx, sports, name):
    studio(p, fx)
    tick(p, *sports)
    said = build(p)
    assert "slips generated and rechecked" in said and not said.startswith("0 "), said
    assert not p.locator(".h-batch-state").inner_text().startswith("Needs"), p.locator(".h-batch-state").inner_text()
    assert p.locator("#hub-generated [data-hub=use-generated]").count() > 0
    for card in p.locator("#hub-generated .h-generated-card").all()[:1]:       # a slip total well under its picks multiplied says why, and only then
        text = card.inner_text()
        hit = re.search(r"All-hit chance\s+([\d.]+)%", text)
        legs = [float(x) for x in re.findall(r"(?m)^([\d.]+)%$", text.split("All-hit chance")[1])][-2:] if hit else []
        if hit and len(legs) == 2:
            gap = legs[0] * legs[1] / 100 - float(hit.group(1))
            if abs(gap - 3) > .2:
                assert card.locator(".h-allhit-why").count() == (1 if gap > 3 else 0), (gap, text)
    no_h_scroll(p)
    shot(p, f"abp-made-{name}")
    p.locator("#hub-generated [data-hub=use-generated]").first.click()
    p.locator("[role=tab][data-hub=studio-tab][data-id=slip]").click()
    p.wait_for_selector("#hub-studio-body .u-entry.ready", timeout=20000)
    shot(p, f"abp-slip-{name}")
    p.locator('#hub-studio-body [data-u="track"]').first.click()
    p.wait_for_selector("#hub-studio-body .u-note.good", timeout=20000)
    got = mine(fx, OWNER)["receipts"]
    assert len(got) >= 2 and all(v["sport"] in sports and v["grade"] for v in got), got
    return got


def test_an_nba_letter_the_price_check_put_at_0u_is_built_opened_and_tracked(browser, nba, live, monkeypatch):  # noqa: F811
    put(nba, rows(own=6, p=.56))
    flip(monkeypatch, "1")
    c, p = v3_page(browser, nba, monkeypatch, "slips", PHONE, "dark")
    try:
        got = made_and_tracked(p, nba, ["nba"], "nba")
        assert all(v["units"] == 0 for v in got), got                       # the board's own 0U, nothing invented
        assert not p.errors
    finally:
        c.close()
        grade_every.reset()


def test_newer_sports_with_a_board_stake_are_built_opened_and_tracked(browser, gen, live, monkeypatch):  # noqa: F811
    flip(monkeypatch, "1")
    c, p = v3_page(browser, gen, monkeypatch, "slips", PHONE, "dark")
    try:
        made_and_tracked(p, gen, ["nhl", "cfb"], "nhl-cfb")
        assert not p.errors
    finally:
        c.close()
