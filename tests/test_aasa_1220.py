"""aasa-1220: the iPhone app's Associated Domains file.

Apple's CDN fetches https://<host>/.well-known/apple-app-site-association and needs a direct 200 with JSON - no redirect,
no sign-in, no cookie. The file is static and identical on propsgrader.com and cs2-scout.onrender.com: webcredentials for the
app's HTTPS sign-in callback, and applinks only for a shared prop line ("/" carrying all six keys) - never /auth, /api or admin.
"""
import http.client
import json
import threading
from http.server import ThreadingHTTPServer

import pytest

import server
import whop_auth

APP = "8F6KMHYFSY.com.propsgrader.ios"
KEYS = ("sport", "player", "stat", "period", "book", "line")


@pytest.fixture
def port(monkeypatch):
    monkeypatch.setattr(whop_auth, "enabled", lambda: True)            # signed-out member gating on, as in production
    monkeypatch.setattr(whop_auth, "has_access", lambda *a, **k: False)
    monkeypatch.setenv("SESSION_SECRET", "aasa-1220-secret")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1]
    httpd.shutdown()


def ask(port, method, path, headers):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    c.request(method, path, headers=headers)
    r = c.getresponse()
    body = r.read()
    c.close()
    return r.status, {k.lower(): v for k, v in r.getheaders()}, body


def test_file_shape_is_exact():
    doc = json.loads((server.WEB / ".well-known" / "apple-app-site-association").read_text(encoding="utf-8"))
    assert doc["webcredentials"] == {"apps": [APP]}
    details = doc["applinks"]["details"]
    assert len(details) == 1 and details[0]["appIDs"] == [APP]
    comps = details[0]["components"]
    assert len(comps) == 1 and comps[0]["/"] == "/"                     # only the shared-line root, no "/*"
    assert comps[0]["?"] == {k: "?*" for k in KEYS}                      # all six keys required, each non-empty
    assert set(doc) == {"applinks", "webcredentials"}
    assert "/auth" not in json.dumps(doc)                                # no OAuth callback app link


@pytest.mark.parametrize("host", ["propsgrader.com", "cs2-scout.onrender.com"])
@pytest.mark.parametrize("seo", ["1", "0"])
def test_served_public_200_json_on_both_hosts(port, monkeypatch, host, seo):
    monkeypatch.setenv("SCOUT_SEO", seo)
    want = (server.WEB / ".well-known" / "apple-app-site-association").read_bytes()
    st, h, body = ask(port, "GET", server.AASA_PATH, {"Host": host, "Accept-Encoding": "gzip"})
    assert st == 200 and h["content-type"] == "application/json"
    assert body == want and len(body) < 128 * 1024 and "content-encoding" not in h   # raw bytes, not gzip
    assert "location" not in h and "set-cookie" not in h
    assert h["cache-control"] == "public, max-age=3600"
    st, h, body = ask(port, "HEAD", server.AASA_PATH, {"Host": host})
    assert st == 200 and body == b"" and h["content-type"] == "application/json"


def test_other_well_known_paths_unchanged(port):
    st, _, _ = ask(port, "GET", "/apple-app-site-association", {"Host": "propsgrader.com"})
    assert st != 200                                                     # only the .well-known path is served
