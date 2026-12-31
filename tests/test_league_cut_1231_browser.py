"""cut-1231 / narrow-1231, the page: a board with lines taken out ("partial") is asked for once more, 45 to 60 s later for NBA / NFL and 20 to
35 s for the other leagues, and then not again before the ordinary timer, also when nothing new came. The times of every league are in
test_board_nowait_1231 (the same code, run by node); here the real page, with that one wait ten times shorter. Only the local fixture."""
import json
import time
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_board_first_1222 import board_of, line, stamp


@pytest.mark.parametrize("second", ["whole", "nothing new", "short again"])
def test_a_short_board_is_asked_for_once_more_and_never_in_a_loop(phone, monkeypatch, second):
    monkeypatch.setenv("SCOUT_BOARD_FIRST", "1")
    monkeypatch.setenv("SCOUT_FAST_PAGES", "1")
    calls, tags = [], []

    def serve(route):
        url = urlsplit(route.request.url)
        key = url.path.split("/api/upgrade/")[-1]
        sport = parse_qs(url.query).get("sport", ["cs2"])[0]
        if key == "me":
            doc = route.fetch().json()
            doc["sports"] = {"cs2": True, "nba": True}
            doc["features"]["new_sports"] = {}
            return route.fulfill(json=doc)
        if key == "board-first":
            return route.fulfill(json={"sport": sport, "first": None})
        if key == "board":
            rows, tag = [], '"x"'
            if sport == "nba":
                calls.append(time.monotonic())
                tags.append(route.request.headers.get("if-none-match"))
                if len(calls) == 2 and second == "nothing new":
                    return route.fulfill(status=200, headers={"ETag": '"short"', "X-Same": "1"}, body="")
                rows = [line(n, time.time(), "nba", ln=n + .5) for n in ((4,) if len(calls) == 1 or second != "whole" else (4, 7))]
                tag = '"whole"' if len(rows) == 2 else f'"short{len(calls)}"' if second == "short again" else '"short"'
            body = json.loads(board_of(rows, sport, board_at=stamp(time.time())))
            if sport == "nba" and len(rows) == 1:
                body = {"partial": 1, **body}
            return route.fulfill(content_type="application/json", headers={"ETag": tag}, body=json.dumps(body))
        if key == "market-edge":
            return route.fulfill(json={"sport": sport, "as_of": stamp(time.time() - 1), "props": {}, "rows": {}})
        if key == "sport-lines":
            return route.fulfill(json={"sport": sport, "books": ["underdog"] if sport == "nba" else []})
        if key == "hits":
            return route.fulfill(json={"rows": {}, "complete": True})
        if key in ("state", "bell", "mine", "alert-delivery"):
            return route.fallback()
        return route.fulfill(status=404, json={})

    def setup(p):
        # The browser tool cannot answer 304 itself: the page's own fetch gets one where the fixture says "same".
        p.add_init_script("""(() => { const f = window.fetch.bind(window); window.fetch = async (...a) => { const r = await f(...a);
            return r.headers.get("x-same") ? new Response(null, {status: 304, headers: {ETag: r.headers.get("etag")}}) : r; }; })()""")
        p.add_init_script("""(() => { const t = window.setTimeout.bind(window); window.asks = []; window.setTimeout = (f, ms, ...a) => {
            const one = ms >= 45000 && ms < 60000 && String(f).includes("partial"); if (one) window.asks.push(ms); return t(f, one ? ms / 10 : ms, ...a); }; })()""")
        p.route("**/api/upgrade/**", serve)

    p = phone(path="/#/board?sport=nba", setup=setup, wait=None, until="domcontentloaded")
    p.wait_for_function("document.querySelector('#hub-rows tr[data-record]')?.innerText.includes('4.5')", timeout=20000)
    if second == "whole":
        p.wait_for_function("[...document.querySelectorAll('#hub-rows tr[data-record]')].some(r => r.innerText.includes('7.5'))", timeout=25000)
    p.wait_for_timeout(14000)                                 # before this change: again after 4, 12 and 25 s
    print("asked again after", [round(b - a, 1) for a, b in zip(calls, calls[1:])], tags, p.evaluate("window.asks"))
    assert len(calls) == 2 and 3 < calls[1] - calls[0] < 9 and tags[1] and len(p.evaluate("window.asks")) == 1
    assert not p.errors
