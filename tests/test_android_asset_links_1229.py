"""The Android sign-in browser verifies the member origin before handing back a code."""
from contextlib import closing
import http.client
import json
import threading
from http.server import ThreadingHTTPServer

import pytest
import server
import whop_auth

HOST = "cs2-scout.onrender.com"
URL = "/.well-known/assetlinks.json"
PLAY = "66:BB:57:2B:97:B4:01:6D:BE:66:6A:83:CF:2A:14:2A:F1:F7:6E:50:8D:5A:73:F3:B0:B8:D6:5C:E0:A0:F6:14"
UPLOAD = "6C:B3:C8:48:39:9D:F3:44:DF:CE:F5:7C:D2:C8:FC:74:CB:AA:17:DD:BF:63:B3:B7:62:A4:37:C5:DE:44:93:8B"


@pytest.fixture
def read(monkeypatch):
    monkeypatch.setattr(whop_auth, "enabled", lambda: True)
    monkeypatch.setattr(whop_auth, "session", lambda *_: pytest.fail("public endpoint touched membership"))
    monkeypatch.delenv("SCOUT_PLAY_CERT_SHA256", raising=False)
    with ThreadingHTTPServer(("127.0.0.1", 0), server.Handler) as httpd:
        threading.Thread(target=lambda: httpd.serve_forever(0.01), daemon=True).start()

        def get(host=HOST, method="GET", path=URL):
            with closing(http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=10)) as client:
                client.request(method, path, headers={"Host": host, "Accept-Encoding": "gzip"})
                result = client.getresponse()
                return result.status, dict((k.lower(), v) for k, v in result.getheaders()), result.read()
        try:
            yield get
        finally:
            httpd.shutdown()


@pytest.mark.parametrize("host", [HOST, HOST.upper()+":443"])
def test_native_callback_identity(read, host):
    status, headers, body = read(host)
    assert status == 200 and headers["content-type"] == "application/json"
    assert headers["cache-control"] == "public, max-age=300"
    assert {"location", "set-cookie", "content-encoding"}.isdisjoint(headers)
    assert json.loads(body) == [{"relation": ["delegate_permission/common.handle_all_urls"],
                                "target": {"namespace": "android_app", "package_name": "com.propsgrader.android",
                                           "sha256_cert_fingerprints": [PLAY, UPLOAD]}}]
    st, head, empty = read(host, "HEAD")
    assert st == 200 and empty == b"" and int(head["content-length"]) == len(body)


def test_environment_cannot_enroll_an_extra_certificate(read, monkeypatch):
    monkeypatch.setenv("SCOUT_PLAY_CERT_SHA256", ":".join(["AB"] * 32))
    assert json.loads(read()[2])[0]["target"]["sha256_cert_fingerprints"] == [PLAY, UPLOAD]


@pytest.mark.parametrize("host", ["propsgrader.com", HOST+".example", HOST+":8443"])
def test_unrelated_hosts_are_never_enrolled(read, host):
    assert read(host)[0] == 404
