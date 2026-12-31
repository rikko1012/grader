"""cut-1231, the page: a board with lines taken out ("partial") is asked for again soon, also after "nothing new", until the complete one is
there. The rule is the same for every sport. All requests use the local fixture."""
import json
import time
from urllib.parse import parse_qs, urlsplit

from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_board_first_1222 import board_of, line, stamp


def test_a_short_board_asks_again_until_the_complete_one_is_there(phone, monkeypatch):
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
                if len(calls) == 2:
                    return route.fulfill(status=200, headers={"ETag": '"short"', "X-Same": "1"}, body="")
                rows = [line(n, time.time(), "nba", ln=n + .5) for n in ((4,) if len(calls) == 1 else (4, 7))]
                tag = '"short"' if len(calls) == 1 else '"whole"'
            body = json.loads(board_of(rows, sport, board_at=stamp(time.time())))
            if sport == "nba" and len(calls) == 1:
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
        p.route("**/api/upgrade/**", serve)

    p = phone(path="/#/board?sport=nba", setup=setup, wait=None, until="domcontentloaded")
    p.wait_for_function("document.querySelector('#hub-rows tr[data-record]')?.innerText.includes('4.5')", timeout=20000)
    p.wait_for_function("[...document.querySelectorAll('#hub-rows tr[data-record]')].some(r => r.innerText.includes('7.5'))", timeout=25000)
    print("asked again after", [round(b - a, 1) for a, b in zip(calls, calls[1:])], tags)
    assert len(calls) == 3 and calls[1] - calls[0] < 7 and calls[2] - calls[1] < 15
    assert tags[1] == tags[2] == '"short"'
    assert not p.errors
