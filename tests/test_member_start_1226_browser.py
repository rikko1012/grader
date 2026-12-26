"""One cold league on an otherwise empty phone board. All requests use the local fixture."""
import math
import time
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_board_first_1222 import board_of, line, stamp


@pytest.mark.parametrize("selected", ["nba", "all"])
def test_cold_board_waits_for_the_first_retry_after_then_recovers(phone, monkeypatch, selected):
    monkeypatch.setenv("SCOUT_BOARD_FIRST", "1")
    monkeypatch.setenv("SCOUT_FAST_PAGES", "1")
    calls = []

    def serve(route):
        url = urlsplit(route.request.url)
        key = url.path.split("/api/upgrade/")[-1]
        sport = parse_qs(url.query).get("sport", ["cs2"])[0]
        if key == "me":
            doc = route.fetch().json()
            doc["sports"] = {"cs2": True, "nba": True, "soccer": True, "nfl": True}
            doc["features"]["new_sports"] = {}
            return route.fulfill(json=doc)
        if key == "board-first":
            return route.fulfill(json={"sport": sport, "first": None})
        if key == "board":
            rows = []
            if sport == "nba":
                calls.append(time.monotonic())
                elapsed = calls[-1] - calls[0]
                if elapsed < 9.15:
                    return route.fulfill(status=503, headers={"Retry-After": str(math.ceil(10 - elapsed))},
                                         json={"error": "board_starting"})
                if len(calls) == 5:
                    return route.fulfill(status=503, headers={"Retry-After": "4"}, json={"error": "board_starting"})
                if len(calls) <= 3 or len(calls) == 6:
                    rows = [line(4, time.time(), ln=10.5 if len(calls) == 2 else 12.5, offer__revision=len(calls))]
            return route.fulfill(content_type="application/json", body=board_of(rows, sport, board_at=stamp(time.time())))
        if key == "market-edge":
            return route.fulfill(json={"sport": sport, "as_of": stamp(time.time() - 1), "props": {}, "rows": {}})
        if key == "sport-lines":
            return route.fulfill(json={"sport": sport, "books": ["underdog"] if sport == "nba" else []})
        if key == "hits":
            return route.fulfill(json={"rows": {}, "complete": True})
        if key in ("state", "bell", "mine", "alert-delivery"):
            return route.fallback()
        return route.fulfill(status=404, json={})

    p = phone(path="/#/board?sport=" + selected, setup=lambda p: p.route("**/api/upgrade/**", serve),
              wait=None, until="domcontentloaded")
    p.wait_for_function("document.querySelector('#hub-count')?.textContent.includes('Loading')")
    for _ in range(100):
        if calls:
            break
        p.wait_for_timeout(50)
    assert calls
    refresh = p.locator("#u-hub .h-refresh").first
    p.evaluate("() => { document.dispatchEvent(new Event('visibilitychange')); window.dispatchEvent(new Event('online')); }")
    refresh.evaluate("button => button.click()")
    p.wait_for_timeout(max(0, round(1000 * (calls[0] + 9.25 - time.monotonic()))))
    assert len(calls) == 1
    assert "Loading" in p.locator("#hub-count").text_content()
    assert "Loading" in p.locator("#hub-empty").text_content()
    assert "0 players" not in p.locator("body").inner_text()
    p.wait_for_function("document.querySelector('#hub-rows tr[data-record]')?.innerText.includes('10.5')")
    assert len(calls) == 2 and calls[1] - calls[0] >= 9.99
    refresh.evaluate("button => button.click()")
    p.wait_for_function("document.querySelector('#hub-rows tr[data-record]')?.innerText.includes('12.5')")
    assert len(calls) == 3
    refresh.evaluate("button => button.click()")
    p.wait_for_function("document.querySelector('#hub-count')?.textContent.includes('0 lines')")
    assert len(calls) == 4
    assert not p.locator("#hub-rows tr[data-record]").count()
    assert "Loading" not in p.locator("#hub-empty").text_content()
    if selected == "all":
        # The last good response really was empty. Its cached zero cannot answer a new busy read.
        refresh.evaluate("button => button.click()")
        p.wait_for_timeout(1600)
        assert len(calls) == 5
        assert "Loading" in p.locator("#hub-count").text_content()
        assert "Loading" in p.locator("#hub-empty").text_content()
        p.wait_for_function("document.querySelector('#hub-rows tr[data-record]')?.innerText.includes('12.5')")
        assert len(calls) == 6 and calls[5] - calls[4] >= 3.99
    assert not p.errors
