"""A user can choose a replacement CSV while the previous solve finishes."""
import time

import pytest
from tests.test_dfs_auto_0101_browser import local
from tests.test_dfs_export_1231_browser import fixture
from tests.test_upgrade_browser import env  # noqa: F401


@pytest.mark.parametrize("engine,width", [("chromium", 1440), ("webkit", 390)])
def test_picker_survives_a_solver_redraw_only_for_the_same_import(env, monkeypatch, engine, width):
    monkeypatch.delenv("SCOUT_DFS_SLATE_DIR", raising=False)
    board, raw = fixture(int(time.time()) // 60 * 60)
    csv = {"name": "salary.csv", "mimeType": "text/csv", "buffer": raw}
    with local(env, monkeypatch, engine, width, board) as (page, requests):
        page.locator(".pgd-dfs-head [data-desk=import]").click()
        page.locator('[data-field=file]').set_input_files(csv)
        page.locator("[data-desk=slot]").first.wait_for(state="attached")
        page.locator(".pgd-dfs-head [data-desk=import]").click()
        field = page.locator('.pgd-import input[data-field="file"]')
        field.wait_for(state="attached")
        original = field.element_handle()
        # The native chooser still owns this exact input while the solver and
        # summary redraw the surrounding page. It cannot find a newer element.
        same = page.evaluate("""() => {
          const file=document.querySelector('.pgd-import input[data-field=file]');
          const solve=document.querySelector('.pgd-focus [data-desk=solve]');
          if (!solve || solve.disabled) throw Error('Expected a ready build');
          solve.click();
          return file.isConnected && file===document.querySelector('.pgd-import input[data-field=file]');
        }""")
        assert same
        page.wait_for_function("!!document.querySelector('.pgd-focus [data-desk=solve]:enabled')")
        assert original.evaluate("el=>el.isConnected && !el.disabled")
        before = sum(m == 'POST' and path.endswith('/desk') for m, path, *_ in requests)
        with page.expect_response(lambda r: "/api/upgrade/desk?" in r.url and r.request.method == "POST") as received:
            original.set_input_files(csv)
        assert received.value.status == 200
        field.wait_for(state="detached")
        assert sum(m == 'POST' and path.endswith('/desk') for m, path, *_ in requests) == before+1
        # A manual solve can bring up the mobile lineup detail behind the chooser.
        # Dismiss it before using the import control in the page beneath.
        close = page.locator(".pgd-sheet-top [data-desk=hide]")
        if close.is_visible():
            close.click()
        page.locator(".pgd-dfs-head [data-desk=import]").click()
        current = field.element_handle()
        assert current.evaluate("el=>el.files.length===0")
        page.locator(".pgd-import [data-desk=import]").click()
        assert not current.evaluate("el=>el.isConnected")
