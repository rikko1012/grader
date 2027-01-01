"""Current salary pools without a legal roster still have useful projection coverage."""
import pytest
from tests.test_dfs_auto_0101_browser import local, check_size, snap
from tests.test_dfs_dual_0101_browser import publish, sites, settle, SLOTS, SITE
from tests.test_upgrade_browser import env  # noqa: F401


@pytest.mark.parametrize("engine,width", [("webkit",320), ("chromium",1340)])
def test_unfillable_salary_pool_still_opens_exact_projected_breakdown(tmp_path,env,monkeypatch,engine,width):
    board = publish(tmp_path,monkeypatch,"cap","partial")
    with local(env,monkeypatch,engine,width,board) as (p,requests):
        panel = p.locator(".pgq")
        panel.locator("h3",has_text="Projected leaders").wait_for()
        p.wait_for_function("() => !document.querySelector('.pgq-total')")
        settle(p)
        assert sites(requests) == ["auto","fanduel"]
        assert not p.locator(SLOTS).count()
        assert not p.locator("[data-desk=save-csv]").count()
        assert not p.locator(".pgq-total").count()
        assert p.locator(SITE.format("draftkings")).get_attribute("aria-pressed") == "true"
        assert p.locator(".pgq-player").count()==5
        if width > 1190:
            assert p.locator(".pgq-player").evaluate_all("nodes=>new Set(nodes.map(n=>n.offsetTop)).size") == 1
        else:
            assert p.locator(".pgd-floating [data-desk=solve]").count()==0
        check_size(p)
        snap(p,f"leaders-over-cap-{width}")
        player=panel.locator(".pgq-player").first
        name=player.locator("strong").inner_text()
        player.click()
        p.locator(".pgd-focus:visible",has_text=name).wait_for()
        check_size(p)
        assert not p.locator("[data-desk=save-csv]").count()
