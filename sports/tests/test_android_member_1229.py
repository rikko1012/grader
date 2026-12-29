"""Legacy sports API runs separately from the primary web process."""
import gzip
import json

import pytest

from sports import service


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_validated_research_does_not_launch_an_entry(method):
    url = "https://app.prizepicks.com/entry-slip"
    base = {"ok": True, "current": [{"line": 7.5, "offer_id": "a"}], "action": "copy",
            "copy_text": "Smith over 7.5 rebounds", "research": [1] * 1500}
    doc = dict(base, open_url=url, pp_link=url, legs_open=[url])
    raw = json.dumps(doc).encode()

    def answer(agent, conditional=""):
        h = object.__new__(service.Handler)
        h._member_ok, h.command, h.path = True, method, "/api/sports/slips/validate"
        h.headers = {"User-Agent": agent, "Accept-Encoding": "gzip", "If-None-Match": conditional}
        h._send_raw = lambda code, body, ctype, hdr, cache: (code, body, hdr)
        code, body, headers = h._send(200, raw)
        if headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
        return code, json.loads(body) if body else None, headers.get("ETag")

    ios, app = "iPhone", "Mozilla/5.0 PropGraderAndroid/1.1"
    first, web, web_tag = answer(ios)
    assert first == 200 and web == doc
    status, member, tag = answer(app, web_tag)
    assert status == 200 and member == dict(base, open_url=None, pp_link=None, legs_open=None)
    if method == "GET":
        assert tag and tag != web_tag and answer(app, tag)[0] == 304
    assert answer(ios, tag) == (200, doc, web_tag)
    assert json.loads(raw) == doc
