"""Startup asks only for routes the rendered page can use. Optional reads may fail without leaving streams open."""
import pytest

from tests.test_board_first_phone_1222_browser import engine, play  # noqa: F401
from tests.test_upgrade_browser import PHONE, context, env, open_page  # noqa: F401

ME = "/api/upgrade/me"
BOARD = "/api/upgrade/board"
PREVIEW = "/api/upgrade/board-first?sport=cs2"
INDEX = "/img/index/cs2.json"


@pytest.mark.parametrize("v3,first,error", [(False, True, None), (False, False, None), (True, False, None),
                                              (True, True, None), (True, True, 404), (True, True, 503)])
def test_preloads_match_the_page_and_release_unused_errors(engine, env, monkeypatch, v3, first, error):
    for name, on in (("SCOUT_UI_V3", v3), ("SCOUT_BOARD_FIRST", first), ("SCOUT_FAST_PAGES", True), ("SCOUT_HEAD_FIRST", True)):
        monkeypatch.setenv(name, str(int(on)))
    monkeypatch.setattr("league_ready._feeds_due", lambda srv: False)
    ctx = context(engine, env, PHONE)
    ctx.route("**/*", lambda route: route.continue_() if route.request.url.startswith(env.url + "/") else route.abort())
    ctx.route("**/img/index/*.json", lambda route: route.fulfill(status=error or 200, json={"p": {}, "n": {}}))
    if error:
        ctx.route("**/api/upgrade/board-first?*", lambda route: route.fulfill(status=error, json={"error": "unavailable"}))
    # Keep a reference to each real Response. Never read or clone it here, even on error.
    ctx.add_init_script("""{
      const send=window.fetch.bind(window);
      window.startup=[];
      window.fetch=(url,options)=>{
        const result=send(url,options);
        if(['/api/upgrade/me','/api/upgrade/board','/api/upgrade/board-first?sport=cs2','/img/index/cs2.json'].includes(url)){
          const item={url,early:!document.body,low:options?.priority==='low'};
          startup.push(item);
          result.then(r=>item.answer=r,()=>{});
        }
        return result;
      };
    }""")
    try:
        p = open_page(ctx, env, "/#/board?sport=cs2")
        p.wait_for_selector('#hub-rows tr[data-record^="cs2|"] .h-player', timeout=15000)
        p.wait_for_function("startup.length && startup.every(x=>x.answer?.bodyUsed)", timeout=5000)
        assert p.evaluate("document.documentElement.hasAttribute('data-ui-v3')") is v3
        want = [ME] + ([PREVIEW] if first and v3 else []) + [BOARD] + ([INDEX] if v3 else [])
        assert p.evaluate("startup.map(x=>[x.url,x.early,x.low])") == [[path, True, path in (BOARD, INDEX)] for path in want]
        assert p.evaluate("startup.map(x=>x.answer.status)") == [error if error and path in (PREVIEW, INDEX) else 200 for path in want]
        assert not p.errors
    finally:
        ctx.close()
