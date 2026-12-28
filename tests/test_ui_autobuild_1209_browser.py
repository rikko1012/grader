"""ui-1209 (2026-12-09) in a real browser on fixture data (v3, 390x844 and 1280x900): with SCOUT_AUTOBUILD_1209 / SCOUT_BOARD_1209 on,
generated legs show the board's own letter (or Lean wording) and stake, the batch shows its Over / Under split, a short batch offers
the setting that fills it and one click builds it; the board gets one-tap quick filters. With the flags off (the default) none of it
is drawn. No grading change: the legs' sides and chances are the server's, unchanged."""
import re

import pytest

from tests.test_autobuild_saved_status_browser import GEN_DONE, generate
from tests.test_ui_v3_browser import v3_page, PHONE, DESK
from tests.test_upgrade_browser import browser, env, context, no_h_scroll  # noqa: F401

BANNED = re.compile(r"unconfirmed|beta|experimental|hit rate|No bet", re.I)


def _set(p, sel, value):
    p.evaluate("([id,v])=>{const s=document.getElementById(id);s.value=v;s.dispatchEvent(new Event('change',{bubbles:true}))}", [sel, value])


def _flags(monkeypatch, on):
    for k in ("SCOUT_AUTOBUILD_1209", "SCOUT_BOARD_1209"):
        if on:
            monkeypatch.setenv(k, "1")
        else:
            monkeypatch.setenv(k, "0")          # default is ON since ui-1209-on: =0 is the rollback


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_generated_legs_show_letter_stake_and_side_split(browser, env, monkeypatch, size):
    _flags(monkeypatch, True)
    c, p = v3_page(browser, env, monkeypatch, "slips", size, "dark")
    try:
        studio = generate(p, env, slips=2)
        legs = [l for s in studio["slips"] for l in s["legs"]]
        p.locator('#hub-generated .h-batch-about > summary').click()                            # launch 2.11: what explains a batch is behind one line
        mix = p.locator('#hub-generated .h-gen-mix')
        assert mix.count() == 1
        u = sum(1 for l in legs if l["side"] == "under")
        assert mix.locator('.h-gen-u').inner_text().strip() == f"{u} Under"
        assert mix.locator('.h-gen-o').inner_text().strip() == f"{len(legs) - u} Over"
        reads = p.locator('#hub-generated .h-generated-card li .h-gen-read')
        assert reads.count() >= 1
        for i in range(reads.count()):
            t = reads.nth(i).inner_text()
            assert re.search(r"Stake \d+(\.\d+)?U", t), t
            assert not BANNED.search(t), t
            assert reads.nth(i).locator('.sc-grade').count() == 1
        for sel in ('.h-gen-mix', '.h-gen-read', '.h-gen-fix'):                # the new pieces only (older copy is not this change)
            for t in p.locator('#hub-generated ' + sel).all_inner_texts():
                assert not BANNED.search(t), t
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_short_batch_offers_a_fix_and_one_click_builds_it(browser, env, monkeypatch, size):
    _flags(monkeypatch, True)
    c, p = v3_page(browser, env, monkeypatch, "slips", size, "dark")
    try:
        p.goto(env.url + "/#/slips?tab=build")
        p.wait_for_selector('[role=tab][data-hub=studio-tab][data-id=build][aria-selected=true]')
        p.locator('#hub-generation-sports input[value=lol]').uncheck()
        _set(p, 'hub-generation-slips', '12')
        _set(p, 'hub-generation-repeats', 'none')
        p.locator('#hub-generate').click()
        p.wait_for_function(GEN_DONE, timeout=30000)
        acts = p.locator('#hub-generated .h-elig[open] [data-hub="gen-fix"]')
        ids = [acts.nth(i).get_attribute('data-id') for i in range(acts.count())]
        assert 'repeats:allow' in ids, (ids, p.locator('#hub-generation-status').inner_text())
        before = p.locator('#hub-generated .h-generated-card').count()
        p.locator('#hub-generated [data-hub="gen-fix"][data-id="repeats:allow"]').click()
        p.wait_for_function("document.getElementById('hub-generation-repeats').value==='allow'")
        p.wait_for_function(GEN_DONE + " && document.querySelectorAll('#hub-generated .h-generated-card').length>" + str(before), timeout=30000)
        assert p.locator('#hub-generated .h-generated-card').count() > before   # the click built a fuller batch (the fixture tops out below 12)
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_board_quick_filters_press_the_hub_filters(browser, env, monkeypatch, size):
    _flags(monkeypatch, True)
    monkeypatch.setenv("SCOUT_WORKSPACE_V2", "1")          # as live: the hub's Starts within 1h / Line moved filters exist
    c, p = v3_page(browser, env, monkeypatch, "board", size, "dark")
    try:
        if size is PHONE:
            p.locator(".pg-board-tools").click()
            assert p.locator(".pg-board-tools").get_attribute("aria-expanded") == "true"
        p.wait_for_selector('#hub-quick9 button', timeout=30000)
        moved = p.locator('#hub-quick9 [data-id="movedOnly"]')
        assert moved.count() == 1 and moved.get_attribute('aria-pressed') == 'false'
        n = int(re.search(r"(\d+) lines?", moved.get_attribute('aria-label')).group(1))
        moved.click()
        p.wait_for_function("document.querySelector('#hub-quick9 [data-id=movedOnly]').getAttribute('aria-pressed')==='true'")
        if n:
            assert re.search(rf"\b{n} lines?\b", p.locator('#hub-count').inner_text()), p.locator('#hub-count').inner_text()
        p.locator('#hub-quick9 [data-id="movedOnly"]').click()
        p.wait_for_function("document.querySelector('#hub-quick9 [data-id=movedOnly]').getAttribute('aria-pressed')==='false'")
        grade = p.locator('#hub-quick9 [data-id="grade"]')
        if grade.count():
            g = int(re.search(r"(\d+) lines?", grade.get_attribute('aria-label')).group(1))
            grade.click()
            p.wait_for_function("document.getElementById('hub-minGrade').value==='A-'")     # the hub's own select follows
            if g:
                assert re.search(rf"\b{g} lines?\b", p.locator('#hub-count').inner_text()), p.locator('#hub-count').inner_text()
            p.locator('#hub-quick9 [data-id="grade"]').click()
            p.wait_for_function("document.getElementById('hub-minGrade').value==='all'")
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()


def test_flags_off_draw_nothing_new(browser, env, monkeypatch):
    _flags(monkeypatch, False)
    c, p = v3_page(browser, env, monkeypatch, "slips", DESK, "dark")
    try:
        generate(p, env, slips=2)
        for sel in ('.h-gen-mix', '.h-gen-read', '.h-gen-fix', '.h-gen-n', '.h-bump'):
            assert p.locator(sel).count() == 0, sel
        p.goto(env.url + "/#/board")
        p.wait_for_selector('#hub-rows tr', timeout=30000)
        assert p.locator('#hub-quick9').count() == 0 and p.locator('#hub-rows .h-bump').count() == 0
        assert not p.errors, p.errors
    finally:
        c.close()
