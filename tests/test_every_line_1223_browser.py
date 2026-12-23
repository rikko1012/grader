"""every-line-1223 in a browser: a soccer prop with a goblin and two demons shows on the board and on the card, on a phone and a desktop."""
import os
from pathlib import Path

import pytest

expect = pytest.importorskip('playwright.sync_api').expect

import grade_every
from tests.test_expansion_main_board import expansion  # noqa: F401
from tests.test_upgrade_browser import DESK, PHONE, browser, ctx, env, no_h_scroll, open_page  # noqa: F401


@pytest.mark.parametrize('size', [DESK, PHONE])
def test_goblins_and_demons_show_on_the_board_and_the_card(ctx, env, expansion, size, tmp_path, monkeypatch):
    monkeypatch.setenv('SCOUT_GRADE_EVERY', '1'); monkeypatch.setenv('SCOUT_GRADE_EVERY_WAIT', '1')
    grade_every.reset()
    d = expansion['soccer']; o = d['offers'][0]
    d['offers'] = [o]
    prop = {k: v for k, v in o.items() if k not in ('sport', 'platform', 'offer_id', 'line', 'variant', 'sides', 'revision', 'observed_at')}
    d['alternates'] = {'at': o['observed_at'], 'lines': 3, 'props': [{'o': prop, 'l': [
        ['g1', 0.5, 'goblin', 1, 'r' * 16], ['d1', 4.5, 'demon', 1, 'r' * 16], ['d2', 7.5, 'demon', 1, 'r' * 16]]}]}
    p = open_page(ctx, env, '/#scout/board?sport=soccer', size)
    p.wait_for_selector('#hub-rows .h-player', timeout=30000)
    shots = Path(os.environ.get('UPGRADE_SHOTS') or tmp_path); shots.mkdir(parents=True, exist_ok=True)
    p.screenshot(path=str(shots / f'every-line-board-{size["width"]}.png'))
    p.locator('#hub-rows').get_by_text('+3 lines').first.click()          # one row per prop; its lines open under it
    p.wait_for_selector('#hub-rows .h-ladder-table tbody tr', timeout=10000)
    lines = p.locator('#hub-rows .h-ladder-table tbody tr').all_inner_texts()
    p.screenshot(path=str(shots / f'every-line-lines-{size["width"]}.png'))
    assert len(lines) == 4 and sum('Demon' in x or 'DEMON' in x for x in lines) == 2 and sum('oblin' in x or 'GOBLIN' in x for x in lines) == 1
    assert all('Over' in x or 'Under' in x or 'OVER' in x or 'UNDER' in x for x in lines)
    no_h_scroll(p)
    p.locator('#hub-rows .h-player', has_text='Verified Player').first.click()
    p.wait_for_selector('#hub-detail .h-history-panel', timeout=20000)
    text = p.locator('#hub-detail').inner_text() + ' '.join(p.locator('#hub-detail option').all_inner_texts())
    p.screenshot(path=str(shots / f'every-line-card-{size["width"]}.png'))
    assert 'emon' in text and 'oblin' in text and '7.5' in text
    no_h_scroll(p)
