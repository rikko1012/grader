"""The DFS filter represents games with players shown in this view."""
import json
import time

import pytest

from tests.test_board_first_1222 import line
from tests.test_desk_hub_1231_browser import sample
from tests.test_dfs_auto_0101_browser import check_size, local
from tests.test_dfs_dual_0101_browser import REFRESH, settle
from tests.test_upgrade_browser import env  # noqa: F401


@pytest.mark.parametrize("engine,width", [("chromium", 1340), ("webkit", 320)])
def test_games_match_visible_projection_pool_and_survive_a_refresh(env, monkeypatch, engine, width):
    monkeypatch.delenv("SCOUT_DFS_SLATE_DIR", raising=False)
    now = int(time.time())
    board = json.loads(sample(now)[0])
    def extra(i, game, kind, teams, stat="points"):
        return line(i, now, game=game, event__id_kind=kind, event__label=" @ ".join(teams),
                    player__team=teams[0], player__opponent=teams[1], player__role="X",
                    player__id=f"nba:player:espn:{100+i}", stat=stat, period="full_game", ln=12.5,
                    scout__projection=13, book="fanduel", offer__offer_id=f"extra-{i}-{stat}",
                    offer__revision="1", offer__over={"offered": True, "price": 2.0},
                    offer__under={"offered": True, "price": 1.8})
    board["records"].extend([
        extra(20, "combo:123", "provider", ["ATL", "BOS"]),
        extra(21, "other", "canonical", ["NYK", "DAL"]),  # only points, no usable score
        extra(22, "partial", "canonical", ["CHA", "BKN"]),
        extra(22, "partial", "canonical", ["CHA", "BKN"], "assists"),
    ])
    with local(env, monkeypatch, engine, width, board) as (p, requests):
        games = p.locator('[data-field="gameOnly"]')
        def options(control):
            return control.locator("option").evaluate_all("a=>a.map(x=>x.value)")
        assert set(options(games)) == {"", "game0", "game1", "partial"}
        for value, count in [("game1", 5), ("game0", 5), ("partial", 1)]:
            games.select_option(value)
            assert p.locator(".pgd-pool-player").count() == count
            assert p.locator(".pgd-pool-player.is-selected").count() == 1
            if width > 900:
                name = p.locator(".pgd-pool-player.is-selected .pgd-person b").inner_text()
                assert name in p.locator(".pgd-focus").inner_text()
        pos = p.locator('[data-field="position"]')
        pos.select_option("X")
        # This game and its only position disappear, but the other games remain.
        board["records"] = [r for r in board["records"] if r["event"]["id"] != "partial"]
        p.locator(REFRESH).click()
        p.locator(REFRESH).wait_for()
        settle(p)
        assert set(options(games)) == {"", "game0", "game1"}
        assert "X" not in options(pos)
        assert games.input_value() == pos.input_value() == ""
        assert p.locator(".pgd-pool-player").count() == 10
        assert p.locator(".pgd-pool-player.is-selected").count() == 1
        assert not p.locator("[data-desk=copy],[data-desk=save-csv]").count()
        check_size(p)
        assert not any(m == "POST" and path.endswith("/desk") for m, path, *_ in requests)
