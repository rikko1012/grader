"""No network. Exercise the real JSON and shared encoding paths at the final write."""
import gzip
import json
from types import SimpleNamespace

import pytest

import server
import workspace_api
from offer_contracts import android_member

ANDROID = "Mozilla/5.0 (Linux; Android 14) PropGraderAndroid/1.1"
IPHONE = "Mozilla/5.0 (iPhone) PropGraderIOS/1.1"
URL = "https://app.prizepicks.com/entry-slip"


def handler(path, ua=ANDROID, **headers):
    h = object.__new__(server.Handler)
    h.path, h.command = path, "GET"
    h.headers = {"User-Agent": ua, **headers}
    h._note_person = lambda code: None
    h._write_response = lambda code, data, ctype, hdr: setattr(h, "reply", (code, data, hdr))
    return h


def answer(path, doc, ua=ANDROID):
    h = handler(path, ua)
    h.send(200, doc)
    return json.loads(h.reply[1])


@pytest.mark.parametrize("ua", [IPHONE, "", "Chrome/123 (Android)", ANDROID + "0", "XPropGraderAndroid/1.1"])
def test_only_the_shipped_android_product_token(ua):
    doc = {"features": {"book_links": True}}
    assert answer("/api/upgrade/me", doc, ua) == doc
    assert answer("/api/upgrade/me", doc) == {"features": {"book_links": False}}
    assert answer("/auth/me", {"pp_open_link": True}) == {"pp_open_link": False}
    assert answer("/api/sports/token", {"pp_open_link": True}) == {"pp_open_link": False}


@pytest.mark.parametrize("endpoint", ["recheck", "track", "generate", "generate-view", "auto-slips",
                                      "ev-slips", "market-slips", "slip-advice"])
def test_generated_rechecked_and_ev_still_have_evidence(endpoint):
    path = "/api/upgrade/" + endpoint + "?open=1"
    evidence = {"ok": True, "ev": {"open": 2.1, "p": .53}, "trackable": True,
                "copy_text": "Smith over 15.5 points", "offer": {"line": 15.5}}
    entry = dict(evidence, open={"url": URL, "label": "Open", "legs": [URL]}, action="open-generated")
    doc = {"entries": {"prizepicks": entry}, "rows": [{"entry": entry, "book_links": True}]}
    raw = json.dumps(doc)
    visible = dict(evidence, open=None, action=None)
    assert answer(path, doc) == {"entries": {"prizepicks": visible}, "rows": [{"entry": visible, "book_links": False}]}
    assert answer(path, doc, IPHONE) == doc
    assert raw == json.dumps(doc)
    assert answer("/preview/workspace/api/" + endpoint, doc) == answer(path, doc)


def test_open_line_directly_refused_and_body_consumed(monkeypatch):
    read = []
    monkeypatch.setattr(workspace_api, "_read_json", lambda *args: read.append(True))
    srv = SimpleNamespace(PP_OPEN_LINK=True)
    h = handler("/api/upgrade/book-line")
    workspace_api.post_book_line(h, srv, {}, None, False, "book-line", 0)
    assert read == [True] and h.reply[0] == 404 and srv.PP_OPEN_LINK
    h = handler(h.path, IPHONE)
    workspace_api.post_book_line(h, srv, {}, None, False, "book-line", 0)
    assert h.reply[0] == 400


@pytest.mark.parametrize("path", ["/api/slip_studio/verify", "/api/slip_studio/tails",
                                  "/api/slip_studio/batch", "/api/slip_log", "/api/lol/board",
                                  "/api/board", "/api/grade", "/api/upgrade/onetime-room"])
def test_legacy_and_room_actions_removed_without_losing_research(path):
    research = {"n": 2, "player": "Smith", "line": 1.5, "side": "over", "action": "copy",
                "copy_text": "Smith over 1.5", "link": {"player_id": "7"}}
    fields = {"ud_app_link": URL, "pp_projection_id": "123"} if path in android_member._CLASSIC else {
        "tail": {"url": URL, "n": 2, "until": 12}, "tail_url": URL, "pp_url": URL,
        "legs_open": [URL, None, URL], "open_url": URL}
    row = dict(research, **fields)
    assert answer(path, {"items": [row]}) == {"items": [dict(research, **dict.fromkeys(fields))]}
    assert answer(path, row, IPHONE) == row


def test_moneylines_and_book_comparison():
    row = {"thunderpick": {"url": "https://thunderpick.io/match/2314", "odds_a": 1.94},
           "platforms": {"kalshi": {"url": "https://kalshi.com/markets/abc", "p": .53},
                         "polymarket": {"url": "https://polymarket.com/event/test", "p": .47}},
           "article": {"url": "https://news.example/report"}}
    expected = {"thunderpick": {"odds_a": 1.94, "url": None},
                "platforms": {"kalshi": {"p": .53, "url": None}, "polymarket": {"p": .47, "url": None}},
                "article": row["article"]}
    assert answer("/api/moneylines", [row]) == [expected]
    assert answer("/api/moneyline-games?league=nba", [row]) == [expected]
    assert answer("/api/upgrade/card-lines", {"lines": [{"link": URL, "track": True}]}) == {"lines": [{"track": True, "link": None}]}


@pytest.mark.parametrize("coding", ["gzip", "br"])
def test_shared_desktop_precompression_and_conditional_replies_are_isolated(monkeypatch, coding):
    if coding == "br" and server.brotli is None:
        pytest.skip("brotli not installed")
    monkeypatch.setattr(server, "fast_pages_on", lambda: True)
    doc = {"rows": [{"link": URL, "stat": "Points", "samples": [1] * 2400}]}
    raw = json.dumps(doc, separators=(",", ":")).encode()
    key = ("android-test", coding)
    made = server.encoded_br(key, raw, "application/json") if coding == "br" else None
    unpack = gzip.decompress if coding == "gzip" else server.brotli.decompress

    def get(ua, etag=""):
        h = handler("/api/upgrade/card-lines", ua, **{"Accept-Encoding": coding, "If-None-Match": etag})
        h.send_shared(key, 200, raw, made=made)
        status, data, hdr = h.reply
        assert status == 304 or hdr["Content-Encoding"] == coding
        return status, json.loads(unpack(data)) if status == 200 else None, hdr["ETag"]

    first, web, web_tag = get("Chrome")
    assert first == 200 and web == doc
    status, app, app_tag = get(ANDROID, web_tag)
    assert status == 200 and app_tag != web_tag and app["rows"][0]["link"] is None
    assert app["rows"][0]["samples"] == doc["rows"][0]["samples"]
    assert get(ANDROID, app_tag)[0] == 304
    assert get(IPHONE, app_tag) == (200, doc, web_tag)
    assert get("Chrome", web_tag)[0] == 304
    assert json.loads(raw) == doc


@pytest.mark.parametrize("route", ["board", "line", "lines", "sport-lines", "book-board", "book-lines",
                                   "more-props", "market-edge", "market-column", "market-tools", "pickem-ev"])
def test_upgrade_inventories_return_without_touching_the_body(route):
    marker = object()  # Deliberately not iterable or bytes. No read, decode, scan, or copy permitted.
    assert android_member.response("/api/upgrade/" + route + "?sport=nba", marker) is marker
    assert android_member.response("/preview/workspace/api/" + route, marker) is marker
    assert android_member.response("/.well-known/assetlinks.json", marker) is marker


def test_large_legacy_board_and_entry_never_decode_a_full_response(monkeypatch):
    research = {"note": '"open":{"url":"a"}', "open": {"price": 1.9}, "link": {"player_id": "A"}}
    plain = json.dumps({"detail": "a" * 2000000, **research, "ud_app_link": URL}).encode()
    order = json.dumps({"legs": [research], "open": {"label": "x}y", "url": URL, "legs": [None, URL]}}).encode()
    with monkeypatch.context() as m:
        m.setattr(json, "loads", lambda *a, **kw: pytest.fail("decoded the inventory"))
        clean = android_member.response("/api/lol/board", plain)
        order_clean = android_member.response("/api/upgrade/recheck", order)
    assert json.loads(clean) == {**json.loads(plain), "ud_app_link": None}
    assert json.loads(order_clean) == {"legs": [research], "open": None}
