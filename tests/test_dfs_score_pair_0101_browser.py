"""Two scoring systems on one research player. No second fetch or contest switch."""
import json
import time

import pytest

from tests.test_desk_hub_1231_browser import sample
from tests.test_dfs_auto_0101_browser import check_size, local, snap
from tests.test_dfs_dual_0101_browser import REFRESH, assert_lineup, publish, settle
from tests.test_upgrade_browser import env  # noqa: F401


@pytest.mark.parametrize("engine,width,dark", [("chromium", 1440, True), ("webkit", 320, False), ("webkit", 390, True)])
def test_same_player_two_sites_then_withdraw(env, monkeypatch, engine, width, dark):
    raw, _ = sample(int(time.time()) - 5)
    board = json.loads(raw)
    monkeypatch.delenv("SCOUT_DFS_SLATE_DIR", raising=False)
    with local(env, monkeypatch, engine, width, board, dark=dark) as (p, requests):
        rows = p.locator(".pgq-player")
        rows.first.wait_for()
        name = rows.first.locator("strong").inner_text()
        rows.first.click()
        sheet = p.locator(".pgd-focus")
        assert name in sheet.inner_text()
        pair = sheet.locator(".pgd-scores")
        assert pair.count() == 1
        trigger = pair.locator("summary")
        previous = len([r for r in requests if r[1] == "/api/upgrade/desk"])
        trigger.press("Enter") if engine == "chromium" else trigger.click()
        assert pair.get_attribute("open") is not None
        assert pair.locator("thead th").all_text_contents() == ["Stat", "DraftKings", "FanDuel"]
        assert pair.locator("tfoot td").all_text_contents() == ["37.25", "38.00"]
        assert pair.locator('tbody tr', has_text="Steals").locator("td").all_text_contents() == ["2.00", "3.00"]
        assert pair.locator('tbody tr', has_text="Turnovers").locator("td").all_text_contents() == ["-1.00", "-2.00"]
        assert "Steals · FanDuel adds 1 more point." in pair.inner_text()
        assert not pair.locator("button,a,input").count()
        assert len([r for r in requests if r[1] == "/api/upgrade/desk"]) == previous
        assert p.locator('[data-desk=site][data-key=draftkings]').get_attribute("aria-pressed") == "true"
        assert not pair.evaluate("el => [el,...el.querySelectorAll('th,td,summary')].some(n=>n.scrollWidth>n.clientWidth+1)")
        check_size(p)
        style = pair.locator('tbody th').first.evaluate("""el => {
          const s = getComputedStyle(el);
          return [s.backgroundColor, s.textTransform, s.position, parseFloat(s.fontSize)];
        }""")
        assert style[:3] == ["rgba(0, 0, 0, 0)", "none", "static"] and style[3] >= 12
        pair.evaluate("e => e.scrollIntoView({block:'center'})")
        settle(p)
        snap(p, f"sites-{width}")
        if width < 600:
            p.locator(".pgd-sheet-top [data-desk=hide]").click()
        p.locator("[data-desk=site][data-key=fanduel]").click()
        rows.first.click()
        if pair.get_attribute("open") is None:
            trigger.click()
        assert pair.locator("tfoot td").all_text_contents() == ["37.25", "38.00"]
        assert name in sheet.inner_text()
        assert p.locator('[data-desk=site][data-key=fanduel]').get_attribute("aria-pressed") == "true"
        if width < 600:
            p.locator(".pgd-sheet-top [data-desk=hide]").click()
        board["records"] = []
        p.locator(REFRESH).click()
        p.locator(".pgq").wait_for(state="detached")
        assert not p.locator(".pgd-scores").count()
        assert not any(m == "POST" and path.endswith("/desk") for m, path, *_ in requests)


def test_no_cross_site_comparison_on_contest_salaries(tmp_path, env, monkeypatch):
    board = publish(tmp_path, monkeypatch, "ok")
    with local(env, monkeypatch, "chromium", 1340, board) as (p, requests):
        assert_lineup(p, "draftkings", 8)
        p.locator(".pgq-player").first.click()
        assert p.locator(".pgd-focus .pgd-component").count()
        assert not p.locator(".pgd-scores").count()
