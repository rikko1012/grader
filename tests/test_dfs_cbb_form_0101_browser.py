"""CBB history-only defense input in a signed-in, offline member session."""

import json
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

import workspace_desk
import workspace_desk_slates as slates
import workspace_newsports as expansion
from tests import test_upgrade_browser as shell
from tests.test_board_first_1222 import stamp
from tests.test_dfs_export_1231_browser import fixture
from tests.test_upgrade_browser import context, env, sync_api  # noqa: F401


@pytest.fixture(autouse=True)
def _only_cbb(monkeypatch):
    # This test supplies its own CBB board and no other sport. Avoid creating
    # the unrelated LoL history database when starting the local member host.
    monkeypatch.setattr(shell, "Lol", lambda folder: SimpleNamespace(dir=folder, close=lambda: None))


def test_form_component_provenance_replacement_and_expiry(env, tmp_path, monkeypatch):
    for name, value in (("SCOUT_UI_V3", "1"), ("SCOUT_TOOLS_NEW", "1"),
                        ("SCOUT_BOARD_FIRST", "0"), (expansion.switch_name("cbb"), "1")):
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(expansion, "inventory", lambda srv, names, budget=1.5, again=None: (set(names), False))
    monkeypatch.setattr(workspace_desk, "_READS", {})
    now = int(time.time()) // 60 * 60
    payload, salary = fixture(now)
    path = tmp_path / "cbb-draftkings.csv"
    path.write_bytes(salary.replace(b"\nPG,", b"\nG,"))
    monkeypatch.setenv("SCOUT_DFS_SLATE_DIR", str(tmp_path.resolve()))
    assert slates.read("cbb", "draftkings", time.time()).get("available")
    board = json.loads(payload)
    board["sport"] = "cbb"
    for r in board["records"]:
        r["sport"] = "cbb"
        r["event"].update(id="cbb:espn:345", teams=["DEN", "MIN"])
        key = r["player"]["id"].replace("nba:player:", "cbb:")
        r["player"].update(id=key, key=key, role="G")
        r["offer"].update(revision_kind="exact", platform_label="Underdog", expires_at=stamp(now+280))
        r["scout"].update(model_version="ns-base-3")
        r["history"].update(scope="full_game")
    held = next(r for r in board["records"]
                if r["player"]["name"] == "Player 3" and r["market"]["stat"] == "blocks")
    through = stamp(now-86400*4)[:10]
    held["market"]["line_type"] = "demon"
    held["history"]["l20"] = {"n": 13, "over": 6, "under": 7, "push": 0}
    held["offer"].update(platform="prizepicks", platform_label="PrizePicks",
                         under={"offered": False}, over={"offered": True}, line=.5)
    held.update(research_only=True, view_only=True, price_ladder_only=True, slip_ok=False,
                inventory_until=now+250,
                scout={"hold": {"code": "std_line"}, "validation": {"kind": "research"},
                       "read_rev": "no-forecast", "units": 0, "units_model": 0},
                point_estimate={"model": "history-p1", "projection": 1.04, "n": 13, "through": through})

    def local(route):
        url = route.request.url
        if not url.startswith(env.url + "/"):
            return route.abort()
        u = urlsplit(url)
        sport = parse_qs(u.query).get("sport", ["cs2"])[0]
        if u.path == "/api/upgrade/board":
            return route.fulfill(json=board if sport == "cbb" else {"sport": sport, "records": []})
        if u.path in ("/api/upgrade/game-books", "/api/upgrade/desk-prices"):
            return route.fulfill(json={"sport": sport, "games": [], "groups": [], "v": 1})
        return route.continue_()

    with sync_api.sync_playwright() as pw, pw.webkit.launch() as browser:
        ctx = context(browser, env, {"width": 1340, "height": 840})
        ctx.route("**/*", local)
        ctx.add_init_script("try{localStorage.setItem('scout-tour-v1','seen')}catch{}")
        p = ctx.new_page()
        p.set_default_navigation_timeout(30000)
        p.set_default_timeout(15000)
        errors = []
        p.on("pageerror", lambda err: errors.append(str(err)))
        p.goto(env.url + "/#/tools?v3=dfs&lg=cbb", wait_until="domcontentloaded")
        get = p.locator
        slots = get("[data-desk=slot]")
        save = get("[data-desk=save-csv]")
        refresh = get(".pgd-header [data-desk=refresh]:enabled")

        def refresh_board():
            with p.expect_response(lambda r: "/api/upgrade/board?sport=cbb" in r.url):
                refresh.click()
            refresh.wait_for()

        save.wait_for(state="attached")
        assert slots.count() == 6
        get("[data-desk=auto-solve]").click()
        slots.filter(has_text="Player 3").click()
        component = get(".pgd-component").filter(has_text="Weighted form")
        text = component.inner_text()
        assert "13 games" in text and through in text and "2.08" in text
        assert "Line " not in text and "PrizePicks" not in text
        get("[data-desk=right-pane][data-key=lineup]").click()
        # A clock-only replay retains the result. An exact-revision replacement
        # invalidates even at the same numeric mean, with rebuilding paused.
        refresh_board()
        assert slots.count() == 6
        held["offer"]["revision"] = "new-exact-version"
        refresh_board()
        assert slots.count() == 0 and save.count() == 0
        get("[data-desk=solve]:visible").first.click()
        save.wait_for(state="attached")
        # A history cutoff can precede the price lock. Exercise the same
        # clock/event path used when resuming after a phone screen wakes.
        held["history_until"] = int(time.time()) + 18
        refresh_board()
        assert slots.count() == 6
        p.evaluate("""() => {
          const prior=Date.now;
          Date.now=()=>prior()+20000;
          document.dispatchEvent(new Event('visibilitychange'));
        }""")
        save.wait_for(state="detached")
        assert not slots.count()
        get("[data-desk=athlete]").filter(has_text="Player 3").click()
        assert not component.count()
        assert "Partial" in get(".pgd-focus").inner_text()
        assert not errors
        ctx.close()
